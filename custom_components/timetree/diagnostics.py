"""Diagnostics that help to follow changes in TimeTree's API.

They hold counts and recurrence rules only: no titles, notes, places, names or
account data, so that they can be attached to a public issue.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import TimeTreeConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: TimeTreeConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for an account."""
    coordinator = entry.runtime_data
    return {
        "last_update_success": coordinator.last_update_success,
        "update_interval": str(coordinator.update_interval),
        "calendars": [
            {
                "events": len(data.events),
                "all_day": sum(event.all_day for event in data.events),
                "upcoming": len(data.upcoming),
                "rules": dict(Counter(e.rrule for e in data.events if e.rrule)),
            }
            for data in coordinator.data.values()
        ],
    }
