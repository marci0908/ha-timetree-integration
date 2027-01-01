"""Test the integration inside Home Assistant against a fake TimeTree server."""

from datetime import timedelta

from aiohttp import web
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.timetree.const import DOMAIN
from custom_components.timetree.diagnostics import async_get_config_entry_diagnostics

from .conftest import EMAIL, PASSWORD, make_event, ms

ENTITY = "calendar.timetree_familie"


@pytest.fixture(autouse=True)
async def _setup(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2027-01-04 08:30:00+00:00")


async def start(hass, entry):
    """Set up the entry."""
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def poll(hass, freezer, minutes=6):
    """Let time pass so that the next poll happens."""
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_state_and_live_changes(hass, timetree, entry, freezer) -> None:
    """Added, changed and deleted events and calendars show up on the next poll."""
    timetree.pages[1] = [[make_event("a")]]
    await start(hass, entry)
    state = hass.states.get(ENTITY)
    assert state.state == "on"
    assert state.attributes["message"] == "Event a"
    # The deactivated calendar is left out.
    assert len(hass.states.async_entity_ids("calendar")) == 1

    timetree.pages[1] = [[make_event("a", title="Neu", updated_at=2)]]
    timetree.calendars.append({"id": 3, "name": "Arbeit"})
    timetree.pages[3] = [[]]
    await poll(hass, freezer)
    assert hass.states.get(ENTITY).attributes["message"] == "Neu"
    assert hass.states.get("calendar.timetree_arbeit").state == "off"

    timetree.pages[1] = [[]]
    timetree.calendars.pop()
    await poll(hass, freezer)
    assert hass.states.get(ENTITY).state == "off"
    assert hass.states.get("calendar.timetree_arbeit").state == "unavailable"
    assert timetree.logins == 1

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_paging_and_calendar_api(hass, timetree, entry, hass_client) -> None:
    """All pages are read, the newest version wins, and the frontend gets them."""
    timetree.pages[1] = [
        [
            make_event("a", title="Neu", updated_at=9),
            make_event("gone", deactivated_at=3),
        ],
        [
            make_event("a", title="Alt", updated_at=1),
            make_event("b", recurrences=["RRULE:FREQ=DAILY;COUNT=2"]),
        ],
        [make_event("c", all_day=True, start_timezone="UTC", end_timezone="UTC")],
    ]
    await start(hass, entry)
    client = await hass_client()
    response = await client.get(
        f"/api/calendars/{ENTITY}?start=2027-01-04T00:00:00Z&end=2027-01-10T00:00:00Z"
    )
    events = await response.json()
    assert [event["summary"] for event in events] == [
        "Event c",
        "Neu",
        "Event b",
        "Event b",
    ]
    assert events[0]["start"] == {"date": "2027-01-04"}
    assert events[1]["start"] == {"dateTime": "2027-01-04T09:00:00+01:00"}


async def test_expired_session(hass, timetree, entry, freezer) -> None:
    """An expired session is renewed without the user noticing."""
    await start(hass, entry)
    timetree.session += 1
    await poll(hass, freezer)
    assert timetree.logins == 2
    assert hass.states.get(ENTITY).state == "off"


async def test_no_login_loop(hass, timetree, entry, freezer) -> None:
    """If TimeTree rejects even new sessions, sign in once per poll at most."""
    await start(hass, entry)
    timetree.always_reject_session = True
    await poll(hass, freezer)
    assert timetree.logins == 2
    assert hass.states.get(ENTITY).state == "unavailable"


@pytest.mark.parametrize(
    "failure",
    [
        web.Response(status=500),
        web.Response(status=200, text="<html>"),
        web.Response(status=200, text='{"changed": true}'),
    ],
)
async def test_outage_and_recovery(hass, timetree, entry, freezer, failure) -> None:
    """Failures make the calendar unavailable until TimeTree works again."""
    await start(hass, entry)
    timetree.fail = failure
    await poll(hass, freezer)
    assert hass.states.get(ENTITY).state == "unavailable"
    timetree.fail = None
    await poll(hass, freezer)
    assert hass.states.get(ENTITY).state == "off"


async def test_rate_limit_waits(hass, timetree, entry, freezer) -> None:
    """Retry-After is honored."""
    await start(hass, entry)
    timetree.fail = web.Response(status=429, headers={"Retry-After": "1800"})
    await poll(hass, freezer)
    timetree.fail = None
    await poll(hass, freezer, 20)
    assert hass.states.get(ENTITY).state == "unavailable"
    await poll(hass, freezer, 15)
    assert hass.states.get(ENTITY).state == "off"


async def test_changed_password(hass, timetree, entry, freezer) -> None:
    """A rejected password starts reauthentication and stops further sign-ins."""
    await start(hass, entry)
    timetree.password = "new"
    timetree.session += 1
    await poll(hass, freezer)
    await poll(hass, freezer)
    assert timetree.logins == 2

    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == SOURCE_REAUTH
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"password": "wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"password": "new"}
    )
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.data["password"] == "new"
    assert hass.states.get(ENTITY).state == "off"


async def test_setup_flow(hass, timetree, hass_client) -> None:
    """Set up through the same HTTP interface the frontend uses."""
    assert await async_setup_component(hass, "config", {})
    client = await hass_client()

    async def post(path, data):
        return await (await client.post(path, json=data)).json()

    url = "/api/config/config_entries/flow"
    form = await post(url, {"handler": DOMAIN})
    assert [field["name"] for field in form["data_schema"]] == ["email", "password"]
    step = f"{url}/{form['flow_id']}"

    result = await post(step, {"email": EMAIL, "password": "wrong"})
    assert result["errors"] == {"base": "invalid_auth"}
    timetree.login_error = (400, -495)
    result = await post(step, {"email": EMAIL, "password": PASSWORD})
    assert result["errors"] == {"base": "rate_limited"}
    timetree.login_error = (503, 0)
    result = await post(step, {"email": EMAIL, "password": PASSWORD})
    assert result["errors"] == {"base": "cannot_connect"}
    timetree.login_error = None
    result = await post(step, {"email": f" {EMAIL} ", "password": PASSWORD})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert entry.state is ConfigEntryState.LOADED

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
        data={"email": EMAIL.upper(), "password": PASSWORD},
    )
    assert result["reason"] == "already_configured"

    options = "/api/config/config_entries/options/flow"
    form = await post(options, {"handler": entry.entry_id})
    result = await post(f"{options}/{form['flow_id']}", {"scan_interval_minutes": 15})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.runtime_data.update_interval == timedelta(minutes=15)


async def test_diagnostics_hold_no_private_data(hass, timetree, entry) -> None:
    """Diagnostics can be shared."""
    timetree.pages[1] = [
        [make_event("a", start_at=ms(2027, 1, 4), recurrences=["RRULE:FREQ=DAILY"])]
    ]
    await start(hass, entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["calendars"][0]["rules"] == {"FREQ=DAILY": 1}
    for private in ("Event a", "Familie", EMAIL, PASSWORD):
        assert private not in str(diagnostics)
