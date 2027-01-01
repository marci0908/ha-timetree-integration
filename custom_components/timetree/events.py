"""Turn TimeTree events into Home Assistant calendar events.

Nothing here does I/O on the network, but expanding recurring events and loading
time zones is slow enough that it must run in the executor.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
import heapq
from itertools import islice
import logging
from typing import Any
from zoneinfo import ZoneInfo

from dateutil.rrule import rrulestr
from homeassistant.components.calendar import CalendarEvent
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
ONE_DAY = timedelta(days=1)
CATEGORY_MEMO = 2
TYPE_BIRTHDAY = 1


@dataclass(frozen=True, slots=True)
class TimeTreeEvent:
    """A single event or a whole series.

    `start` is naive wall-clock time in `zone`, because a weekly event at 9:00
    stays at 9:00 when daylight saving time begins or ends. For all-day events it
    is midnight, and `zone` is unused.
    """

    uid: str
    summary: str
    description: str | None
    location: str | None
    all_day: bool
    start: datetime
    duration: timedelta
    zone: tzinfo
    rrule: str | None
    excluded: frozenset[datetime]
    excluded_days: frozenset[date]
    extra: tuple[datetime, ...]

    def occurrences(self, after: datetime) -> Iterator[CalendarEvent]:
        """Yield occurrences that end after the given time, in order."""
        for start in self._starts(after):
            event = self._occurrence(start)
            if event.end_datetime_local > after or (
                # Events without a duration, such as reminders
                event.start_datetime_local == event.end_datetime_local == after
            ):
                yield event

    def _starts(self, after: datetime) -> Iterator[datetime]:
        """Yield wall-clock starts, skipping most that are long over."""
        if self.rrule is None:
            starts: Iterable[datetime] = iter((self.start,))
        else:
            # Two days of slack cover any time zone and daylight saving offset.
            earliest = after.astimezone(UTC).replace(tzinfo=None)
            earliest -= self.duration + 2 * ONE_DAY
            starts = rrulestr(self.rrule, dtstart=self.start).xafter(earliest)
        previous = None
        for start in heapq.merge(starts, self.extra):
            if (
                start != previous
                and start not in self.excluded
                and start.date() not in self.excluded_days
            ):
                yield start
            previous = start

    def _occurrence(self, start: datetime) -> CalendarEvent:
        """Build the calendar event for one occurrence."""
        first: date
        last: date
        if self.all_day:
            first = start.date()
            last = first + self.duration
        else:
            # Going through UTC keeps the true duration across clock changes.
            first_utc = start.replace(tzinfo=self.zone).astimezone(UTC)
            first = dt_util.as_local(first_utc)
            last = dt_util.as_local(first_utc + self.duration)
        return CalendarEvent(
            start=first,
            end=last,
            summary=self.summary,
            description=self.description,
            location=self.location,
            uid=self.uid,
            recurrence_id=(
                start.strftime("%Y%m%d" if self.all_day else "%Y%m%dT%H%M%S")
                if self.rrule
                else None
            ),
            rrule=self.rrule,
        )


def parse_events(raw_events: Iterable[dict[str, Any]]) -> list[TimeTreeEvent]:
    """Parse events, leaving out memos and anything that cannot be understood."""
    events = []
    for raw in raw_events:
        # Memos have no date the user chose.
        if raw.get("category") == CATEGORY_MEMO:
            continue
        try:
            events.append(_parse_event(raw))
        except (
            ArithmeticError,
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
        ) as err:
            # Identify the event without writing its private content to the log.
            _LOGGER.warning(
                "Skipping TimeTree event %s, which could not be read (%s)",
                raw.get("uuid"),
                type(err).__name__,
            )
    return events


def events_between(
    events: Iterable[TimeTreeEvent], start: datetime, end: datetime
) -> list[CalendarEvent]:
    """Return all occurrences that overlap the given range, in order."""
    found = []
    for event in events:
        for occurrence in event.occurrences(start):
            if occurrence.start_datetime_local >= end:
                break
            found.append(occurrence)
    return sorted(found, key=_sort_key)


def next_events(
    events: Iterable[TimeTreeEvent], now: datetime, limit: int
) -> list[CalendarEvent]:
    """Return the occurrences that are active now or come next, in order."""
    merged = heapq.merge(*(e.occurrences(now) for e in events), key=_sort_key)
    return list(islice(merged, limit))


def _sort_key(event: CalendarEvent) -> datetime:
    return event.start_datetime_local


def _parse_event(raw: dict[str, Any]) -> TimeTreeEvent:
    all_day = bool(raw.get("all_day"))
    zone = _zone(raw.get("start_timezone"), all_day)
    start_utc = _from_timestamp(raw["start_at"])
    end_at = raw.get("end_at")
    end_utc = start_utc if end_at is None else _from_timestamp(end_at)

    start = _to_wall_clock(start_utc, zone)
    if all_day:
        end_zone = _zone(raw.get("end_timezone"), all_day)
        start = datetime.combine(start, time())
        last_day = datetime.combine(_to_wall_clock(end_utc, end_zone), time())
        # TimeTree stores the last day itself, Home Assistant wants the day after.
        duration = last_day - start + ONE_DAY
    else:
        duration = end_utc - start_utc
    if duration < timedelta():
        raise ValueError("Event ends before it starts")

    rrule: str | None = None
    excluded: set[datetime] = set()
    excluded_days: set[date] = set()
    extra: set[datetime] = set()
    for line in raw.get("recurrences") or []:
        if not isinstance(line, str):
            continue
        prefix, _, value = line.strip().partition(":")
        name, *params = prefix.upper().split(";")
        if name == "RRULE":
            rrule = _normalize_rule(value, zone, all_day)
        elif name in ("EXDATE", "RDATE"):
            line_zone = zone
            for param in params:
                if param.startswith("TZID="):
                    # Zone names are case-sensitive, so read the original text.
                    tzid = prefix[prefix.upper().index("TZID=") + 5 :]
                    line_zone = ZoneInfo(tzid.split(";")[0].strip('"'))
            for item in filter(None, value.split(",")):
                moment = _parse_ical_time(item, line_zone, zone)
                if all_day:
                    moment = datetime.combine(moment, time())
                if name == "RDATE":
                    extra.add(
                        datetime.combine(moment, start.time())
                        if "T" not in item.upper()
                        else moment
                    )
                elif "T" in item.upper():
                    excluded.add(moment)
                else:
                    excluded_days.add(moment.date())
    if rrule is None and raw.get("type") == TYPE_BIRTHDAY:
        rrule = "FREQ=YEARLY"
    if rrule is not None:
        # Raise now, not each time the series is expanded.
        rrulestr(rrule, dtstart=start)

    note = (raw.get("note") or "").strip()
    url = (raw.get("url") or "").strip()
    return TimeTreeEvent(
        uid=str(raw.get("uuid") or raw["id"]),
        summary=raw.get("title") or "",
        description="\n\n".join(filter(None, (note, url))) or None,
        location=raw.get("location") or None,
        all_day=all_day,
        start=start,
        duration=duration,
        zone=zone,
        rrule=rrule,
        excluded=frozenset(excluded),
        excluded_days=frozenset(excluded_days),
        extra=tuple(sorted(extra)),
    )


def _from_timestamp(milliseconds: int) -> datetime:
    # Unlike datetime.fromtimestamp, this also works before 1970 everywhere.
    return EPOCH + timedelta(milliseconds=milliseconds)


def _to_wall_clock(moment: datetime, zone: tzinfo) -> datetime:
    return moment.astimezone(zone).replace(tzinfo=None)


def _zone(name: str | None, all_day: bool) -> tzinfo:
    """Return the event's time zone. All-day events are stored in UTC by default."""
    if name:
        try:
            return ZoneInfo(name)
        except KeyError, ValueError, OSError:
            _LOGGER.debug("Unknown time zone %s", name)
    return UTC if all_day else dt_util.get_default_time_zone()


def _parse_ical_time(value: str, source: tzinfo, target: tzinfo) -> datetime:
    """Parse an iCalendar date or date-time into wall-clock time in `target`."""
    value = value.strip().upper()
    if "T" not in value:
        return datetime.strptime(value, "%Y%m%d")
    if value.endswith("Z"):
        source = UTC
    moment = datetime.strptime(value.removesuffix("Z"), "%Y%m%dT%H%M%S")
    return _to_wall_clock(moment.replace(tzinfo=source), target)


def _normalize_rule(value: str, zone: tzinfo, all_day: bool) -> str:
    """Rewrite UNTIL as wall-clock time, as the series is expanded in that."""
    parts = []
    for part in value.strip().strip(";").split(";"):
        key, _, content = part.partition("=")
        if key.upper() == "UNTIL":
            until = _parse_ical_time(content, zone, zone)
            if all_day or "T" not in content.upper():
                # A date means that the series includes this whole day.
                until = datetime.combine(until, time(23, 59, 59))
            content = f"{until:%Y%m%dT%H%M%S}"
        parts.append(f"{key}={content}")
    return ";".join(parts)
