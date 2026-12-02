"""When does a section run, and on which days do pages and sections appear? Evaluated before any tokens are spent.

Days (pages and sections), `days:`
    daily (default) | weekdays | weekends | [mon, wed, fri]
    Sections' older `weekdays: [mon]` means the same as `days: [mon]`.

Conditions (sections), `when:` (a mapping; several keys at once must all hold):
    trip_within_days: 7                 a stay in the reviewed itinerary (not dismissed) overlaps the next 7 days
    meeting_today: true                 a real meeting on today's calendar; or a mapping:
        {exclude: ["office hours"], server: homeserver, calendars: [...], skip_calendars: [...]}
        ignores all-day events, declined/cancelled/free ("transparent") events, focus/blocked/hold time,
        travel ("Flight to …") and titles containing any `exclude` text (case-insensitive)
    weekday: [sat, sun]                 also accepts weekdays / weekends
    day_of_month: [1, 15, -1]           -1 is the last day of the month
    any: [{...}, {...}]                 at least one holds
    all: [{...}, {...}]                 every one holds
    not: {...}                          the inverse

`evaluate` returns (passes, reason), where the reason reads well in the build log: "no trip within 7 days".
"""

from __future__ import annotations

import asyncio
import calendar
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Awaitable, Callable

DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAYS = set(range(5))
WEEKENDS = {5, 6}

# Calendar entries that hold time but aren't meetings.
NOT_A_MEETING = re.compile(
    r"^\s*(declined|cancel+ed|canceled)\b|\b(focus( time)?|deep work|blocked?|busy|hold|out of office|ooo)\b"
    r"|^\s*(flight|train|bus|drive|travel) to\b", re.I)


def parse_days(spec: Any) -> set[int] | None:
    """Weekday numbers (Mon=0) for a `days:` value, or None for every day."""
    if spec in (None, "", [], "daily", "all", "every day", "everyday"):
        return None
    if isinstance(spec, str):
        s = spec.strip().lower()
        if s in ("weekdays", "weekday", "workdays"):
            return set(WEEKDAYS)
        if s in ("weekends", "weekend"):
            return set(WEEKENDS)
        spec = [p for p in re.split(r"[,\s]+", s) if p]
    out: set[int] = set()
    for item in spec:
        s = str(item).strip().lower()
        if s in ("weekdays", "weekday"):
            out |= WEEKDAYS
        elif s in ("weekends", "weekend"):
            out |= WEEKENDS
        elif s[:3] in DAY_NAMES:
            out.add(DAY_NAMES.index(s[:3]))
        else:
            raise ValueError(f"unknown day '{item}' (use mon..sun, weekdays or weekends)")
    return out or None


def describe_days(spec: Any) -> str:
    days = parse_days(spec)
    if days is None:
        return "every day"
    if days == WEEKDAYS:
        return "weekdays"
    if days == WEEKENDS:
        return "weekends"
    return ", ".join(DAY_NAMES[d] for d in sorted(days))


def days_match(spec: Any, d: date) -> bool:
    days = parse_days(spec)
    return days is None or d.weekday() in days


def is_weekend(d: date) -> bool:
    return d.weekday() in WEEKENDS


# --- calendar --------------------------------------------------------------------------------------------------


def _parse_dt(s: Any, tz) -> datetime | None:
    s = str(s or "")
    try:
        if len(s) == 10:
            return datetime.fromisoformat(s).replace(tzinfo=tz)
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(tz)
    except ValueError:
        return None


def _declined(e: dict[str, Any]) -> bool:
    for key in ("status", "partstat", "response", "responseStatus", "participationStatus"):
        if str(e.get(key) or "").lower() in ("cancelled", "canceled", "declined"):
            return True
    if str(e.get("transp") or e.get("transparency") or "").lower() in ("transparent", "free"):
        return True
    for a in e.get("attendees") or []:
        if isinstance(a, dict) and a.get("self") and str(a.get("partstat") or a.get("responseStatus") or "").lower() == "declined":
            return True
    return False


def real_meetings(events: list[dict[str, Any]], day: date, tz, exclude: list[str] | None = None) -> list[dict[str, Any]]:
    """Today's meetings: timed (not all-day), not declined/free/focus time, not matching `exclude`. Deduplicated."""
    excl = [x.lower() for x in (exclude or []) if str(x).strip()]
    seen: set[tuple[str, str]] = set()
    out = []
    for e in events:
        raw_start = str(e.get("start") or "")
        if len(raw_start) == 10 or e.get("allDay") or e.get("all_day"):
            continue
        start, end = _parse_dt(raw_start, tz), _parse_dt(e.get("end"), tz)
        if not start or start.date() != day:
            continue
        if end and end - start >= timedelta(hours=20):  # an all-day block written with times
            continue
        title = str(e.get("summary") or e.get("title") or "")
        if _declined(e) or NOT_A_MEETING.search(title) or any(x in title.lower() for x in excl):
            continue
        key = (str(e.get("uid") or title), start.isoformat())
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    return sorted(out, key=lambda e: str(e.get("start")))


# --- itinerary -------------------------------------------------------------------------------------------------


def trips_within(itinerary: dict[str, Any], today: date, days: int) -> list[dict[str, Any]]:
    """Stays (not dismissed) that overlap today .. today + days."""
    lo, hi = today.isoformat(), (today + timedelta(days=days)).isoformat()
    return [s for s in itinerary.get("stays") or []
            if s.get("status") != "dismissed" and str(s.get("from", "")) <= hi and str(s.get("to") or s.get("from", "")) >= lo]


# --- evaluation ------------------------------------------------------------------------------------------------


EventsFetcher = Callable[[str, list[str] | None, list[str]], Awaitable[list[dict[str, Any]]]]


@dataclass
class ConditionContext:
    now: datetime  # tz-aware, in the paper's timezone
    itinerary: dict[str, Any] = field(default_factory=dict)
    # (server, calendars or None, skip_calendars) -> raw events covering today; None: no calendar available
    fetch_events: EventsFetcher | None = None
    default_server: str = "homeserver"
    default_skip_calendars: list[str] = field(default_factory=list)
    _events: dict[tuple, Any] = field(default_factory=dict)

    async def events(self, server: str, calendars: list[str] | None, skip: list[str]) -> list[dict[str, Any]]:
        key = (server, tuple(calendars or ()), tuple(skip))
        if key not in self._events:  # one fetch per build, shared by every section asking the same thing
            if not self.fetch_events:
                raise RuntimeError("no calendar available")
            self._events[key] = asyncio.ensure_future(self.fetch_events(server, calendars, skip))
        return await self._events[key]


async def evaluate(when: Any, cx: ConditionContext) -> tuple[bool, str]:
    """(passes, reason). An empty condition always passes."""
    if not when:
        return True, ""
    if isinstance(when, list):
        when = {"all": when}
    if not isinstance(when, dict):
        raise ValueError(f"`when` must be a mapping, got {type(when).__name__}")
    results = [await _one(k, v, cx) for k, v in when.items()]
    failed = [r for ok, r in results if not ok]
    if failed:
        return False, "; ".join(failed)
    return True, "; ".join(r for _, r in results if r)


async def _one(key: str, value: Any, cx: ConditionContext) -> tuple[bool, str]:
    today = cx.now.date()
    if key == "any":
        results = [await evaluate(v, cx) for v in (value or [])]
        hit = next((r for ok, r in results if ok), None)
        return (True, hit) if hit is not None else (False, " and ".join(r for _, r in results) or "no condition held")
    if key == "all":
        return await _all(value, cx)
    if key == "not":
        ok, reason = await evaluate(value, cx)
        return (not ok), (f"not ({reason})" if reason else "not")
    if key == "trip_within_days":
        n = int(value)
        trips = trips_within(cx.itinerary, today, n)
        if not trips:
            return False, f"no trip within {n} days"
        t = trips[0]
        return True, f"trip within {n} days: {t.get('place')} from {t.get('from')}"
    if key == "meeting_today":
        if value is False:
            return True, ""
        opts = value if isinstance(value, dict) else {}
        try:
            events = await cx.events(str(opts.get("server") or cx.default_server), opts.get("calendars") or None,
                                     list(opts.get("skip_calendars") or cx.default_skip_calendars))
        except Exception as e:  # noqa: BLE001 - can't tell: don't spend tokens on a guess
            return False, f"calendar unavailable ({e})"
        meetings = real_meetings(events, today, cx.now.tzinfo, opts.get("exclude"))
        if not meetings:
            return False, "no meetings today"
        names = ", ".join(str(m.get("summary") or "")[:40] for m in meetings[:3])
        return True, f"{len(meetings)} meeting{'s' if len(meetings) != 1 else ''} today: {names}"
    if key in ("weekday", "weekdays", "days"):
        if days_match(value, today):
            return True, f"it's {DAY_NAMES[today.weekday()]}"
        return False, f"{DAY_NAMES[today.weekday()]} is not in {describe_days(value)}"
    if key == "day_of_month":
        wanted = value if isinstance(value, list) else [value]
        last = calendar.monthrange(today.year, today.month)[1]
        hits = {int(d) if int(d) > 0 else last + 1 + int(d) for d in wanted}
        if today.day in hits:
            return True, f"day {today.day} of the month"
        return False, f"day {today.day} of the month is not {', '.join(str(d) for d in wanted)}"
    raise ValueError(f"unknown condition '{key}'")


async def _all(value: Any, cx: ConditionContext) -> tuple[bool, str]:
    reasons = []
    for v in value or []:
        ok, reason = await evaluate(v, cx)
        if not ok:
            return False, reason
        reasons.append(reason)
    return True, "; ".join(r for r in reasons if r)


def validate(when: Any) -> None:
    """Raise ValueError for an unknown or malformed condition (for saving sections)."""
    if not when:
        return
    if isinstance(when, list):
        for v in when:
            validate(v)
        return
    if not isinstance(when, dict):
        raise ValueError("`when` must be a mapping")
    for k, v in when.items():
        if k in ("any", "all"):
            if not isinstance(v, list):
                raise ValueError(f"`{k}` takes a list of conditions")
            for x in v:
                validate(x)
        elif k == "not":
            validate(v)
        elif k == "trip_within_days":
            int(v)
        elif k in ("weekday", "weekdays", "days"):
            parse_days(v)
        elif k == "day_of_month":
            [int(x) for x in (v if isinstance(v, list) else [v])]
        elif k != "meeting_today":
            raise ValueError(f"unknown condition '{k}'")
