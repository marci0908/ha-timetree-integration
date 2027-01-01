"""Poll TimeTree for calendars and events."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import logging
from typing import Any

from homeassistant.components.calendar import CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    TimeTreeAuthError,
    TimeTreeCalendarNotFoundError,
    TimeTreeClient,
    TimeTreeError,
    TimeTreeRateLimitError,
)
from .const import (
    CONF_SCAN_INTERVAL_MINUTES,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
)
from .events import TimeTreeEvent, next_events, parse_events

_LOGGER = logging.getLogger(__name__)

# Enough to keep the entity state right until the next poll.
UPCOMING_EVENTS = 50

type TimeTreeConfigEntry = ConfigEntry[TimeTreeCoordinator]


@dataclass(frozen=True, slots=True)
class CalendarData:
    """One calendar and its events."""

    name: str
    events: list[TimeTreeEvent]
    upcoming: list[CalendarEvent]


class TimeTreeCoordinator(DataUpdateCoordinator[dict[int, CalendarData]]):
    """Fetch all calendars of one TimeTree account."""

    config_entry: TimeTreeConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: TimeTreeConfigEntry, client: TimeTreeClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                minutes=entry.options.get(
                    CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES
                )
            ),
        )
        self.client = client

    async def _async_update_data(self) -> dict[int, CalendarData]:
        """Fetch every calendar completely."""
        raw: dict[int, tuple[str, list[dict[str, Any]]]] = {}
        try:
            for calendar in await self.client.async_get_calendars():
                try:
                    events = await self.client.async_get_events(calendar.id)
                except TimeTreeCalendarNotFoundError:
                    # Left or deleted since the calendar list was read
                    continue
                raw[calendar.id] = (calendar.name, events)
        except TimeTreeAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except TimeTreeRateLimitError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="rate_limited",
                retry_after=err.retry_after,
            ) from err
        except TimeTreeError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        return await self.hass.async_add_executor_job(_build_data, raw)


def _build_data(
    raw: dict[int, tuple[str, list[dict[str, Any]]]],
) -> dict[int, CalendarData]:
    now = dt_util.now()
    data = {}
    for calendar_id, (name, raw_events) in raw.items():
        events = parse_events(raw_events)
        data[calendar_id] = CalendarData(
            name, events, next_events(events, now, UPCOMING_EVENTS)
        )
    return data
