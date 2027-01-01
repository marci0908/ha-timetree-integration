"""TimeTree calendars in Home Assistant."""

from __future__ import annotations

import aiohttp
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import TimeTreeClient
from .coordinator import TimeTreeConfigEntry, TimeTreeCoordinator

PLATFORMS = [Platform.CALENDAR]


def create_client(hass: HomeAssistant, email: str, password: str) -> TimeTreeClient:
    """Create a client whose cookies are not shared with other accounts."""
    session = async_create_clientsession(hass, cookie_jar=aiohttp.DummyCookieJar())
    return TimeTreeClient(session, email, password)


async def async_setup_entry(hass: HomeAssistant, entry: TimeTreeConfigEntry) -> bool:
    """Set up one TimeTree account."""
    client = create_client(hass, entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD])
    coordinator = TimeTreeCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TimeTreeConfigEntry) -> bool:
    """Unload a TimeTree account."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
