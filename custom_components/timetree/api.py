"""Read-only client for TimeTree's unofficial web API.

TimeTree offers no public API. These are the endpoints its own web app uses, as
documented by the timetree-exporter and TimeTree-MCP projects. They can change
at any time, so every response is checked before it is used.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any
import uuid

import aiohttp

_LOGGER = logging.getLogger(__name__)

BASE_URL = "https://timetreeapp.com/api/v1"
HEADERS = {"Content-Type": "application/json", "X-Timetreea": "web/2.1.0/en"}
SESSION_COOKIE = "_session_id"
TIMEOUT = aiohttp.ClientTimeout(total=30)

# TimeTree reports most failures as HTTP 400 with one of these codes in the body.
ERROR_INVALID_CREDENTIALS = -702
ERROR_LOGIN_RATE_LIMITED = -495
ERROR_SESSION_REJECTED = -493
ERROR_CALENDAR_NOT_FOUND = -425

# A page holds about 300 events, so this is far above any real calendar.
MAX_PAGES = 200
DEFAULT_RETRY_AFTER = 300


class TimeTreeError(Exception):
    """TimeTree could not be reached or sent something unexpected."""


class TimeTreeAuthError(TimeTreeError):
    """TimeTree rejected the email address or password."""


class TimeTreeCalendarNotFoundError(TimeTreeError):
    """The calendar no longer exists or is no longer shared with the user."""


class TimeTreeRateLimitError(TimeTreeError):
    """TimeTree asked us to slow down."""

    def __init__(self, retry_after: int = DEFAULT_RETRY_AFTER) -> None:
        """Store how many seconds to wait."""
        super().__init__("Rate limited by TimeTree")
        self.retry_after = retry_after


class _SessionRejectedError(TimeTreeError):
    """The session cookie is no longer valid."""


@dataclass(frozen=True, slots=True)
class TimeTreeCalendar:
    """A calendar the user has access to."""

    id: int
    name: str


class TimeTreeClient:
    """Sign in to TimeTree and read calendars and events."""

    def __init__(
        self, session: aiohttp.ClientSession, email: str, password: str
    ) -> None:
        """Initialize the client."""
        self._session = session
        self._email = email
        self._password = password
        self._session_id: str | None = None

    async def async_login(self) -> None:
        """Sign in and keep the session cookie in memory."""
        self._session_id = None
        _, cookies = await self._async_request(
            "PUT",
            "/auth/email/signin",
            json={
                "uid": self._email,
                "password": self._password,
                "uuid": uuid.uuid4().hex,
            },
        )
        if not (session_id := cookies.get(SESSION_COOKIE)):
            raise TimeTreeError("Sign-in succeeded but returned no session cookie")
        self._session_id = session_id

    async def async_get_calendars(self) -> list[TimeTreeCalendar]:
        """Return all active calendars."""
        data = await self._async_get("/calendars", {"since": 0})
        try:
            return [
                TimeTreeCalendar(int(item["id"]), item.get("name") or str(item["id"]))
                for item in data["calendars"]
                if not item.get("deactivated_at")
            ]
        except (AttributeError, KeyError, TypeError, ValueError) as err:
            raise TimeTreeError("Unexpected calendar list format") from err

    async def async_get_events(self, calendar_id: int) -> list[dict[str, Any]]:
        """Return all active events of a calendar as sent by TimeTree.

        While `chunk` is true, `since` is the cursor for the next page. It is not
        a date, and it may go down as well as up. An incomplete listing would look
        like deleted events, so it is raised as an error instead of returned.
        """
        events: dict[str, dict[str, Any]] = {}
        cursor = 0
        visited = {cursor}
        for _ in range(MAX_PAGES):
            data = await self._async_get(
                f"/calendar/{calendar_id}/events/sync", {"since": cursor}
            )
            try:
                for event in data["events"]:
                    key = event.get("uuid") or event["id"]
                    known = events.get(key)
                    # Pages can overlap. Keep the newest version.
                    if known is None or (event.get("updated_at") or 0) >= (
                        known.get("updated_at") or 0
                    ):
                        events[key] = event
                if not data["chunk"]:
                    return [e for e in events.values() if not e.get("deactivated_at")]
                cursor = int(data["since"])
            except (AttributeError, KeyError, TypeError, ValueError) as err:
                raise TimeTreeError("Unexpected event list format") from err
            if cursor in visited:
                break
            visited.add(cursor)
        raise TimeTreeError("Event list did not end")

    async def _async_get(self, path: str, params: dict[str, int]) -> dict[str, Any]:
        """Read from TimeTree, signing in again once if the session has expired."""
        fresh_login = self._session_id is None
        if fresh_login:
            await self.async_login()
        try:
            data, _ = await self._async_request("GET", path, params=params)
        except _SessionRejectedError:
            if fresh_login:
                raise
            _LOGGER.debug("TimeTree session expired, signing in again")
            await self.async_login()
            data, _ = await self._async_request("GET", path, params=params)
        return data

    async def _async_request(
        self, method: str, path: str, **kwargs: Any
    ) -> tuple[dict[str, Any], dict[str, str]]:
        """Send one request and return its JSON body and cookies.

        Response bodies stay out of logs and errors, as they hold private data.
        """
        headers = dict(HEADERS)
        if self._session_id:
            headers["Cookie"] = f"{SESSION_COOKIE}={self._session_id}"
        try:
            async with self._session.request(
                method, f"{BASE_URL}{path}", headers=headers, timeout=TIMEOUT, **kwargs
            ) as response:
                status = response.status
                try:
                    body = await response.json(content_type=None)
                except ValueError:
                    body = None
                cookies = {name: c.value for name, c in response.cookies.items()}
                retry_after = response.headers.get("Retry-After", "")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise TimeTreeError(
                f"Could not reach TimeTree: {type(err).__name__}"
            ) from err

        if status == 200:
            if not isinstance(body, dict):
                raise TimeTreeError("TimeTree did not answer with a JSON object")
            return body, cookies

        error = body.get("error") if isinstance(body, dict) else None
        code = error.get("code") if isinstance(error, dict) else None
        if status == 429 or code == ERROR_LOGIN_RATE_LIMITED:
            raise TimeTreeRateLimitError(
                int(retry_after) if retry_after.isdecimal() else DEFAULT_RETRY_AFTER
            )
        if status < 500:
            if method == "PUT":
                if status == 401 or code == ERROR_INVALID_CREDENTIALS:
                    raise TimeTreeAuthError("Wrong email address or password")
            elif status == 401 or code == ERROR_SESSION_REJECTED:
                self._session_id = None
                raise _SessionRejectedError("TimeTree rejected the session")
            elif status == 404 or code == ERROR_CALENDAR_NOT_FOUND:
                raise TimeTreeCalendarNotFoundError("Calendar not found")
        raise TimeTreeError(f"TimeTree answered with HTTP {status} (code {code})")
