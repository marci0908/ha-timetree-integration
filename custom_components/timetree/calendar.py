"""Calendar entities for TimeTree."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import TimeTreeConfigEntry, TimeTreeCoordinator
from .events import events_between

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TimeTreeConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add an entity for each calendar, now and when new ones appear."""
    coordinator = entry.runtime_data
    known: set[int] = set()

    @callback
    def add_new_calendars() -> None:
        new = coordinator.data.keys() - known
        known.update(new)
        async_add_entities(TimeTreeCalendarEntity(coordinator, id_) for id_ in new)

    add_new_calendars()
    entry.async_on_unload(coordinator.async_add_listener(add_new_calendars))


class TimeTreeCalendarEntity(CoordinatorEntity[TimeTreeCoordinator], CalendarEntity):
    """A read-only TimeTree calendar."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: TimeTreeCoordinator, calendar_id: int) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._calendar_id = calendar_id
        entry = coordinator.config_entry
        self._attr_name = coordinator.data[calendar_id].name
        self._attr_unique_id = f"{entry.unique_id}_{calendar_id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            entry_type=DeviceEntryType.SERVICE,
            manufacturer="TimeTree",
            name="TimeTree",
        )

    @property
    def available(self) -> bool:
        """Return False once the calendar is gone from TimeTree."""
        return super().available and self._calendar_id in self.coordinator.data

    @property
    def event(self) -> CalendarEvent | None:
        """Return the current or next event."""
        if (data := self.coordinator.data.get(self._calendar_id)) is None:
            return None
        now = dt_util.now()
        return next((e for e in data.upcoming if e.end_datetime_local > now), None)

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Return all events in a time range."""
        if (data := self.coordinator.data.get(self._calendar_id)) is None:
            return []
        return await hass.async_add_executor_job(
            events_between, data.events, start_date, end_date
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        """Follow calendar renames."""
        if data := self.coordinator.data.get(self._calendar_id):
            self._attr_name = data.name
        super()._handle_coordinator_update()
