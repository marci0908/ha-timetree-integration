"""Test turning TimeTree events into calendar events."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from homeassistant.util import dt as dt_util
import pytest

from custom_components.timetree.events import events_between, next_events, parse_events

from .conftest import make_event, ms

BERLIN = ZoneInfo("Europe/Berlin")


@pytest.fixture(autouse=True)
def _berlin():
    previous = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(BERLIN)
    yield
    dt_util.set_default_time_zone(previous)


def starts(raw, first, last):
    """Return the local starts of all occurrences between two days."""
    found = events_between(
        parse_events(raw),
        datetime(*first, tzinfo=BERLIN),
        datetime(*last, tzinfo=BERLIN),
    )
    return [e.start if e.all_day else e.start.replace(tzinfo=None) for e in found]


def test_single_event() -> None:
    """Fields and times are carried over."""
    raw = make_event("a", note="Hallo", url="https://example.com", location="Zoo")
    (event,) = events_between(
        parse_events([raw]),
        datetime(2027, 1, 4, tzinfo=BERLIN),
        datetime(2027, 1, 5, tzinfo=BERLIN),
    )
    assert event.start == datetime(2027, 1, 4, 9, tzinfo=BERLIN)
    assert event.end == datetime(2027, 1, 4, 10, tzinfo=BERLIN)
    assert (event.summary, event.location) == ("Event a", "Zoo")
    assert event.description == "Hallo\n\nhttps://example.com"
    assert event.uid == "a"


def test_range_limits() -> None:
    """An event that only touches the range is not part of it."""
    raw = [make_event("a")]
    assert starts(raw, (2027, 1, 4, 10), (2027, 1, 5)) == []
    assert starts(raw, (2027, 1, 1), (2027, 1, 4, 9)) == []
    assert len(starts(raw, (2027, 1, 4, 9, 59), (2027, 1, 4, 10))) == 1


@pytest.mark.parametrize("zone", ["UTC", "Europe/Berlin", "Asia/Tokyo", None])
def test_all_day(zone: str | None) -> None:
    """TimeTree's last day is included, whatever zone the event is stored in."""
    offset = (
        timedelta(0) if zone is None else ZoneInfo(zone).utcoffset(datetime(2027, 1, 4))
    )
    shift = int(offset.total_seconds() * 1000)
    raw = make_event(
        "a",
        all_day=True,
        start_at=ms(2027, 1, 4) - shift,
        end_at=ms(2027, 1, 6) - shift,
        start_timezone=zone,
        end_timezone=zone,
    )
    (event,) = events_between(
        parse_events([raw]),
        datetime(2027, 1, 6, 12, tzinfo=BERLIN),
        datetime(2027, 1, 7, tzinfo=BERLIN),
    )
    assert (event.start, event.end) == (date(2027, 1, 4), date(2027, 1, 7))
    assert starts([raw], (2027, 1, 7), (2027, 1, 8)) == []


def test_weekly_keeps_local_time_across_dst() -> None:
    """A weekly event at 9:00 stays at 9:00 in summer."""
    raw = make_event("a", recurrences=["RRULE:FREQ=WEEKLY;BYDAY=MO"])
    assert starts([raw], (2027, 3, 20), (2027, 4, 1)) == [
        datetime(2027, 3, 22, 9),
        datetime(2027, 3, 29, 9),
    ]


def test_event_in_other_zone() -> None:
    """A series follows its own time zone, not Home Assistant's."""
    raw = make_event(
        "a",
        start_at=ms(2027, 1, 4, 14),
        end_at=ms(2027, 1, 4, 15),
        start_timezone="America/New_York",
        recurrences=["RRULE:FREQ=WEEKLY"],
    )
    # New York changes its clocks two weeks before Berlin.
    assert starts([raw], (2027, 3, 8), (2027, 3, 30)) == [
        datetime(2027, 3, 8, 15),
        datetime(2027, 3, 15, 14),
        datetime(2027, 3, 22, 14),
        datetime(2027, 3, 29, 15),
    ]


def test_deleted_and_moved_occurrence() -> None:
    """EXDATE removes an occurrence; a moved one arrives as an event of its own."""
    series = make_event(
        "a",
        recurrences=[
            "RRULE:FREQ=DAILY;COUNT=5",
            "EXDATE:20270105T080000Z,20270107T080000Z",
        ],
    )
    moved = make_event(
        "b", parent_id="a", start_at=ms(2027, 1, 7, 12), end_at=ms(2027, 1, 7, 13)
    )
    assert starts([series, moved], (2027, 1, 1), (2027, 2, 1)) == [
        datetime(2027, 1, 4, 9),
        datetime(2027, 1, 6, 9),
        datetime(2027, 1, 7, 13),
        datetime(2027, 1, 8, 9),
    ]


@pytest.mark.parametrize(
    "line",
    [
        "EXDATE;VALUE=DATE:20270105",
        "EXDATE;TZID=Europe/Berlin:20270105T090000",
        "EXDATE;TZID=America/New_York:20270105T030000",
        "EXDATE:20270105T090000",
    ],
)
def test_exdate_forms(line: str) -> None:
    """Every form iCalendar allows works."""
    raw = make_event("a", recurrences=["RRULE:FREQ=DAILY;COUNT=2", line])
    assert starts([raw], (2027, 1, 1), (2027, 2, 1)) == [datetime(2027, 1, 4, 9)]


@pytest.mark.parametrize(
    ("until", "days"),
    [
        ("20270106", 3),  # "This and future events" deleted: the day is included
        ("20270106T080000Z", 3),
        ("20270106T075959Z", 2),
    ],
)
def test_until(until: str, days: int) -> None:
    """UNTIL ends a series at the right occurrence."""
    raw = make_event("a", recurrences=[f"RRULE:FREQ=DAILY;UNTIL={until}"])
    assert len(starts([raw], (2027, 1, 1), (2027, 2, 1))) == days


def test_all_day_series() -> None:
    """All-day series use dates throughout."""
    raw = make_event(
        "a",
        all_day=True,
        start_at=ms(2027, 1, 4),
        end_at=ms(2027, 1, 4),
        start_timezone="UTC",
        end_timezone="UTC",
        recurrences=[
            "RRULE:FREQ=DAILY;UNTIL=20270107T000000Z",
            "EXDATE:20270105T000000Z",
        ],
    )
    assert starts([raw], (2027, 1, 1), (2027, 2, 1)) == [
        date(2027, 1, 4),
        date(2027, 1, 6),
        date(2027, 1, 7),
    ]


def test_old_birthday() -> None:
    """Dates before 1970 work, and a birthday repeats each year."""
    raw = make_event(
        "a",
        type=1,
        all_day=True,
        start_at=ms(1965, 5, 2),
        end_at=ms(1965, 5, 2),
        start_timezone="UTC",
        end_timezone="UTC",
    )
    assert starts([raw], (2027, 1, 1), (2028, 1, 1)) == [date(2027, 5, 2)]


def test_long_event_in_series() -> None:
    """An occurrence that began before the range is found."""
    raw = make_event("a", end_at=ms(2027, 1, 9, 8), recurrences=["RRULE:FREQ=WEEKLY"])
    assert starts([raw], (2027, 1, 15), (2027, 1, 15, 1)) == [datetime(2027, 1, 11, 9)]


def test_unusable_events_are_skipped(caplog: pytest.LogCaptureFixture) -> None:
    """One bad event neither hides the others nor puts its title in the log."""
    raw = [
        make_event("memo", category=2),
        make_event("rule", title="Geheim", recurrences=["RRULE:FREQ=NEVER"]),
        make_event("empty", title="Geheim", start_at=None),
        make_event("backwards", title="Geheim", end_at=ms(2026, 1, 1)),
        make_event("good"),
    ]
    assert [event.uid for event in parse_events(raw)] == ["good"]
    assert caplog.text.count("Skipping TimeTree event") == 3
    assert "Geheim" not in caplog.text


def test_next_events_are_merged_in_order() -> None:
    """Endless series are merged lazily, and a running event comes first."""
    events = parse_events(
        [
            make_event("daily", recurrences=["RRULE:FREQ=DAILY"]),
            make_event("once", start_at=ms(2027, 1, 5, 7), end_at=ms(2027, 1, 5, 9)),
            make_event("past", start_at=ms(2026, 1, 1), end_at=ms(2026, 1, 2)),
        ]
    )
    upcoming = next_events(events, datetime(2027, 1, 5, 8, 30, tzinfo=UTC), 4)
    assert [event.uid for event in upcoming] == ["once", "daily", "daily", "daily"]
