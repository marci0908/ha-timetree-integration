"""A local stand-in for TimeTree that behaves as the reference projects describe."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from aiohttp import web
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.timetree.const import DOMAIN

EMAIL = "anna@example.com"
PASSWORD = "secret"


def ms(*args: int) -> int:
    """Return a UTC time as TimeTree's millisecond timestamp."""
    return int(datetime(*args, tzinfo=UTC).timestamp() * 1000)


def make_event(uuid: str, **changes: Any) -> dict[str, Any]:
    """Return a raw one-hour event, 9:00 to 10:00 in Berlin on 2027-01-04."""
    return {
        "id": uuid,
        "uuid": uuid,
        "title": f"Event {uuid}",
        "all_day": False,
        "start_at": ms(2027, 1, 4, 8),
        "end_at": ms(2027, 1, 4, 9),
        "start_timezone": "Europe/Berlin",
        "end_timezone": "Europe/Berlin",
        "category": 1,
        "type": 0,
        "recurrences": [],
        "updated_at": 1,
        "deactivated_at": None,
        **changes,
    }


class FakeTimeTree:
    """State of the fake server."""

    def __init__(self) -> None:
        self.password = PASSWORD
        self.calendars: list[dict[str, Any]] = [
            {"id": 1, "name": "Familie"},
            {"id": 2, "name": "Alt", "deactivated_at": 5},
        ]
        # Pages of events per calendar; the cursor counts down as on the real API.
        self.pages: dict[int, list[list[dict[str, Any]]]] = {1: [[]]}
        self.session = 0
        self.logins = 0
        self.login_error: tuple[int, int] | None = None
        self.fail: web.Response | None = None
        self.always_reject_session = False

    def app(self) -> web.Application:
        """Return the web application."""
        app = web.Application()
        app.router.add_put("/auth/email/signin", self._login)
        app.router.add_get("/calendars", self._checked(self._calendars))
        app.router.add_get("/calendar/{id}/events/sync", self._checked(self._events))
        return app

    async def _login(self, request: web.Request) -> web.Response:
        self.logins += 1
        body = await request.json()
        assert request.headers["X-Timetreea"]
        assert len(body["uuid"]) == 32
        if self.login_error:
            status, code = self.login_error
            return web.json_response({"error": {"code": code}}, status=status)
        if body["password"] != self.password:
            return web.json_response({"error": {"code": -702}}, status=400)
        self.session += 1
        response = web.json_response({})
        response.set_cookie("_session_id", f"s{self.session}", httponly=True)
        return response

    def _checked(
        self, handler: Callable[[web.Request], web.Response]
    ) -> Callable[[web.Request], Awaitable[web.Response]]:
        async def handle(request: web.Request) -> web.Response:
            if self.fail is not None:
                return web.Response(
                    status=self.fail.status,
                    text=self.fail.text,
                    headers=self.fail.headers,
                )
            if (
                self.always_reject_session
                or request.cookies.get("_session_id") != f"s{self.session}"
            ):
                return web.json_response({"error": {"code": -493}}, status=400)
            return handler(request)

        return handle

    def _calendars(self, request: web.Request) -> web.Response:
        return web.json_response({"calendars": self.calendars})

    def _events(self, request: web.Request) -> web.Response:
        pages = self.pages.get(int(request.match_info["id"]))
        if pages is None:
            return web.json_response({"error": {"code": -425}}, status=400)
        since = int(request.query["since"])
        index = 0 if since == 0 else 1000 - since
        return web.json_response(
            {
                "events": pages[index],
                "chunk": index < len(pages) - 1,
                "since": 1000 - index - 1,
            }
        )


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load custom_components."""


@pytest.fixture
async def timetree(
    socket_enabled: None, aiohttp_server: Any, monkeypatch: pytest.MonkeyPatch
) -> FakeTimeTree:
    """Run the fake server and point the client to it."""
    fake = FakeTimeTree()
    server = await aiohttp_server(fake.app())
    monkeypatch.setattr(
        "custom_components.timetree.api.BASE_URL", str(server.make_url("")).rstrip("/")
    )
    return fake


@pytest.fixture
def entry() -> MockConfigEntry:
    """Return a config entry for the fake account."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=EMAIL,
        unique_id=EMAIL,
        data={"email": EMAIL, "password": PASSWORD},
    )
