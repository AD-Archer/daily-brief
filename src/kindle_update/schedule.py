"""Schedules written in plain English, e.g. "weekdays 6:30", "every day at 6:30, sundays 9:00", "sun 18:00",
"1st of the month 8:00", "every 6 hours", "off".

Grammar (case-insensitive, punctuation-tolerant):
  schedule  := "off" | clause ( [","|";"|"and"] clause )*
  clause    := days? times | times days?             (days default to every day)
  days      := "every day" | "daily" | "weekdays" | "weekends" | day names / ranges ("mon-fri", "monday to thursday")
               | month days ("1st of the month", "the 1st and 15th", "last day of the month", "monthly")
               [ "except" day names ]
  times     := time ( ["and"|","] time )* | "hourly" | "every N hours" | "every N minutes"
  time      := "6", "6:30", "06:30", "6.30", "6am", "6:30 pm", "18:00", "noon", "midnight"

When several clauses cover the same day, the most specific one wins: a day of the month beats named weekdays, and
fewer named weekdays beat more ("every day 6:30, sundays 9:00" runs at 9:00 on Sundays, 6:30 otherwise).
Times are wall-clock times in whatever timezone applies on that day (see `occurrences`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Callable, Iterable

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_DAY_WORDS: dict[str, int] = {}
for _i, _full in enumerate(["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]):
    for _w in {_full, _full + "s", _full[:3], _full[:3] + "s", _full[:3] + "."}:
        _DAY_WORDS[_w] = _i
_DAY_WORDS.update({"tues": 1, "weds": 2, "thur": 3, "thurs": 3, "tu": 1, "th": 3})

_ORDINAL_WORDS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9,
    "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15,
    "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19, "twentieth": 20, "thirtieth": 30,
}
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "eight": 8, "twelve": 12}
OFF_WORDS = {"off", "never", "none", "disabled", "disable", "no", "manual", "manually", "-"}
LAST = -1  # "last day of the month"

# Words that carry no meaning here.
_FILLER = {"at", "on", "the", "of", "month", "months", "each", "and", "&", "also", "in", "a", "every", "run", "runs",
           "o'clock", "oclock", "or", "h", "hrs", "local", "time", "day", "days"}


class ScheduleError(ValueError):
    """The text could not be understood; the message says what and where."""


@dataclass(frozen=True)
class Rule:
    weekdays: frozenset[int] = frozenset(range(7))  # 0 = Monday
    monthdays: frozenset[int] = frozenset()  # 1..31, or LAST; when set, weekdays narrow it further only if named
    times: tuple[time, ...] = ()

    def matches(self, d: date) -> bool:
        if self.monthdays:
            last = (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            if not (d.day in self.monthdays or (LAST in self.monthdays and d == last)):
                return False
        return d.weekday() in self.weekdays

    @property
    def specificity(self) -> int:
        """Smaller = more specific. Month days beat weekdays."""
        return len(self.weekdays) if not self.monthdays else -100 + len(self.monthdays)


@dataclass(frozen=True)
class Schedule:
    text: str
    rules: tuple[Rule, ...] = ()

    @property
    def off(self) -> bool:
        return not self.rules

    def times_on(self, d: date) -> list[time]:
        """The wall-clock times due on a date, earliest first."""
        hits = [r for r in self.rules if r.matches(d)]
        if not hits:
            return []
        best = min(r.specificity for r in hits)
        return sorted({t for r in hits if r.specificity == best for t in r.times})

    def describe(self) -> str:
        if self.off:
            return "Off"
        return "; ".join(_describe_rule(r) for r in self.rules)


@dataclass
class _Clause:
    weekdays: set[int] = field(default_factory=set)
    excluded: set[int] = field(default_factory=set)
    monthdays: set[int] = field(default_factory=set)
    times: list[time] = field(default_factory=list)
    has_days: bool = False

    def rule(self) -> Rule:
        wd = set(self.weekdays) if self.weekdays else set(range(7))
        wd -= self.excluded
        if not wd:
            raise ScheduleError("That leaves no days to run on.")
        return Rule(frozenset(wd), frozenset(self.monthdays), tuple(sorted(set(self.times))))


_TOKEN_RE = re.compile(r"""
    (?P<time>\b\d{1,2}(?:[:.h]\d{2})\s*(?:a\.?m\.?|p\.?m\.?)?(?![\w:])
        |\b\d{1,2}\s*(?:a\.?m\.?|p\.?m\.?)(?!\w))
  | (?P<ordinal>\b\d{1,2}(?:st|nd|rd|th)\b)
  | (?P<number>\b\d{1,3}\b)
  | (?P<range>-|–|—|\bto\b|\bthrough\b|\bthru\b|\btill\b|\buntil\b)
  | (?P<sep>[,;/+]|\bthen\b|\bplus\b)
  | (?P<word>[a-z][a-z'.]*)
  | (?P<junk>\S)
""", re.X)


def _parse_time(tok: str) -> time:
    m = re.fullmatch(r"(\d{1,2})(?:[:.h](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?", tok.strip())
    if not m:
        raise ScheduleError(f"Can't read the time '{tok}'.")
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    ampm = (m.group(3) or "").replace(".", "")
    if ampm:
        if not 1 <= h <= 12:
            raise ScheduleError(f"'{tok}' isn't a valid time.")
        h = (h % 12) + (12 if ampm == "pm" else 0)
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        raise ScheduleError(f"'{tok}' isn't a valid time (use 0:00 to 23:59).")
    return time(h, mi)


def parse(text: str | None) -> Schedule:
    """Parse a plain-English schedule. Raises ScheduleError with a readable message."""
    raw = (text or "").strip()
    low = raw.lower().replace("’", "'")
    if not low or low in OFF_WORDS or re.fullmatch(r"(turned\s+)?off|not\s+scheduled|never\s+run", low):
        return Schedule(raw)
    toks = [(m.lastgroup, m.group(m.lastgroup)) for m in _TOKEN_RE.finditer(low)]

    clauses: list[_Clause] = []
    cur = _Clause()
    mode = "include"  # or "except"
    pending_every = False  # saw "every" and a number may follow ("every 6 hours")
    i = 0

    def close() -> None:
        nonlocal cur, mode
        if cur.times or cur.has_days:
            clauses.append(cur)
        cur, mode = _Clause(), "include"

    def add_days(days: Iterable[int]) -> None:
        nonlocal cur
        days = set(days)
        if mode == "except":
            cur.excluded |= days
            return
        if cur.times and cur.has_days:  # "weekdays 6:30 sat 9" → a new clause starts
            close()
        cur.weekdays |= days
        cur.has_days = True

    def add_monthday(n: int) -> None:
        nonlocal cur
        if n != LAST and not 1 <= n <= 31:
            raise ScheduleError(f"There's no day {n} in a month.")
        if cur.times and cur.has_days:
            close()
        cur.monthdays.add(n)
        cur.has_days = True

    def add_time(t: time) -> None:
        cur.times.append(t)

    def nth_weekday(n: int) -> bool:
        """'first monday (of the month)': days 1-7 that are a Monday. True if it consumed the weekday."""
        nk, nv = peek()
        if nk != "word" or nv.strip(".'") not in _DAY_WORDS or not 1 <= n <= 5:
            return False
        if cur.times and cur.has_days:
            close()
        cur.monthdays.update(range(7 * (n - 1) + 1, min(7 * n, 31) + 1))
        cur.weekdays.add(_DAY_WORDS[nv.strip(".'")])
        cur.has_days = True
        return True

    def peek(k: int = 1) -> tuple[str | None, str]:
        return toks[i + k] if i + k < len(toks) else (None, "")

    while i < len(toks):
        kind, val = toks[i]
        if kind == "junk":
            raise ScheduleError(f"Unexpected '{val}'.")
        if kind == "sep":
            if cur.times:
                close()
            i += 1
            continue
        if kind == "time":
            add_time(_parse_time(val))
            i += 1
            continue
        if kind == "ordinal":
            n = int(re.match(r"\d+", val).group())
            if nth_weekday(n):
                i += 2
                continue
            add_monthday(n)
            i += 1
            continue
        if kind == "number":
            n = int(val)
            nk, nv = peek()
            if pending_every or nv in ("hours", "hour", "hrs", "hr", "minutes", "minute", "mins", "min"):
                i = _interval(n, nv, cur, i) + 1
                pending_every = False
                continue
            if nv in ("am", "pm", "a.m.", "p.m."):
                add_time(_parse_time(f"{n}{nv}"))
                i += 2
                continue
            if 0 <= n <= 23:
                add_time(time(n, 0))
                i += 1
                continue
            raise ScheduleError(f"'{val}' isn't a time. Write times like 6:30 or 18:00.")
        if kind == "range":
            raise ScheduleError(f"'{val}' needs a day before and after it, like mon-fri.")
        # words
        w = val.strip(".'")
        if w in _DAY_WORDS:
            start = _DAY_WORDS[w]
            nk, nv = peek()
            ak, av = peek(2)
            if nk == "range" and ak == "word" and av.strip(".'") in _DAY_WORDS:
                end = _DAY_WORDS[av.strip(".'")]
                add_days((start + k) % 7 for k in range(((end - start) % 7) + 1))
                i += 3
            else:
                add_days([start])
                i += 1
            continue
        if w in ("daily", "everyday") or (w == "day" and i > 0 and toks[i - 1][1] in ("every", "each")):
            add_days(range(7))
        elif w in ("weekdays", "weekday", "workdays", "workday", "weekdays.") or (w == "business" and peek()[1] == "days"):
            add_days(range(5))
            if w == "business":
                i += 1
        elif w in ("weekends", "weekend"):
            add_days([5, 6])
        elif w in ("monthly",):
            add_monthday(1)
        elif w == "last" and peek()[1] in ("day", "days"):
            add_monthday(LAST)
            i += 1
        elif w in _ORDINAL_WORDS:
            if nth_weekday(_ORDINAL_WORDS[w]):
                i += 1
            else:
                add_monthday(_ORDINAL_WORDS[w])
        elif w in ("noon", "midday"):
            add_time(time(12, 0))
        elif w == "midnight":
            add_time(time(0, 0))
        elif w in ("hourly",):
            _interval(1, "hours", cur, i - 1)
        elif w in ("except", "but", "excluding", "not", "without", "skip", "skipping"):
            mode = "except"
        elif w == "every" and (peek()[0] == "number" or peek()[1] in _NUMBER_WORDS):
            pending_every = True
            if peek()[1] in _NUMBER_WORDS:
                i = _interval(_NUMBER_WORDS[peek()[1]], peek(2)[1], cur, i + 1) + 1
                pending_every = False
                continue
        elif w in ("every", "each") and peek()[1] in ("hour",):
            _interval(1, "hours", cur, i)
            i += 1
        elif w in ("am", "pm", "a.m.", "p.m.", "a.m", "p.m"):
            raise ScheduleError(f"'{val}' needs a time right before it, like 6:30 pm.")
        elif w in ("morning", "evening", "night", "afternoon"):
            raise ScheduleError(f"Say an exact time instead of '{w}', like 6:30.")
        elif w in ("weekly", "week"):
            raise ScheduleError("Say which day, like 'sun 18:00'.")
        elif w in _FILLER or w in ("hours", "hour", "minutes", "minute"):
            pass
        else:
            raise ScheduleError(f"Don't know '{val}'. Try something like 'weekdays 6:30' or 'sun 18:00'.")
        i += 1

    close()
    if not clauses:
        raise ScheduleError("No time given. Try 'every day at 6:30'.")
    rules = []
    for c in clauses:
        if not c.times:
            raise ScheduleError(f"Missing a time for {_describe_days(c.rule())}. Try adding 'at 6:30'.")
        rules.append(c.rule())
    return Schedule(raw, tuple(rules))


def _interval(n: int, unit: str, cur: _Clause, i: int) -> int:
    """'every N hours/minutes' → a list of times from midnight. Returns the index of the unit token."""
    unit = unit.strip(".")
    if unit.startswith(("hour", "hr")):
        if not 1 <= n <= 24:
            raise ScheduleError("Every N hours needs N from 1 to 24.")
        cur.times += [time(h, 0) for h in range(0, 24, n)]
    elif unit.startswith(("min",)):
        if not 5 <= n <= 720:
            raise ScheduleError("Every N minutes needs N from 5 to 720.")
        cur.times += [time(m // 60, m % 60) for m in range(0, 24 * 60, n)]
    else:
        raise ScheduleError("Say 'every N hours' or 'every N minutes'.")
    return i + 1


def _fmt_time(t: time) -> str:
    return f"{t.hour}:{t.minute:02d}"


def _describe_days(r: Rule) -> str:
    parts = []
    if r.monthdays:
        md = ["the last day" if d == LAST else _ordinal(d) for d in sorted(r.monthdays, key=lambda x: (x == LAST, x))]
        parts.append((" and ".join(md) if len(md) <= 2 else ", ".join(md[:-1]) + " and " + md[-1]) + " of the month")
        if len(r.weekdays) == 7:
            return parts[0]
    wd = sorted(r.weekdays)
    if len(wd) == 7:
        s = "every day"
    elif wd == [0, 1, 2, 3, 4]:
        s = "weekdays"
    elif wd == [5, 6]:
        s = "weekends"
    elif len(wd) >= 3 and wd == list(range(wd[0], wd[-1] + 1)):
        s = f"{DAY_NAMES[wd[0]]} to {DAY_NAMES[wd[-1]]}"
    else:
        s = ", ".join(DAY_NAMES[d] + "s" for d in wd)
    return f"{parts[0]} ({s} only)" if parts else s


def _describe_rule(r: Rule) -> str:
    days = _describe_days(r)
    mins = [t.hour * 60 + t.minute for t in r.times]
    step = mins[1] - mins[0] if len(mins) > 2 else 0
    if step and mins[0] == 0 and all(b - a == step for a, b in zip(mins, mins[1:])) and step * len(mins) == 1440:
        when = "every hour" if step == 60 else f"every {step // 60} hours" if step % 60 == 0 else f"every {step} minutes"
    else:
        ts = [_fmt_time(t) for t in r.times]
        when = "at " + (ts[0] if len(ts) == 1 else ", ".join(ts[:-1]) + " and " + ts[-1])
    return f"{days[0].upper()}{days[1:]} {when}"


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


# --- turning a schedule into datetimes ---------------------------------------------------------------------

TzFor = Callable[[date], tzinfo]
Adjust = Callable[[date, list[datetime]], list[datetime]]


def occurrences(sched: Schedule, start: date, end: date, tz_for: TzFor, adjust: Adjust | None = None) -> list[datetime]:
    """Every due time for the local dates start..end (inclusive), each date in its own timezone (tz_for), sorted.

    `adjust(date, times)` may move a day's times (e.g. earlier before a flight)."""
    out: list[datetime] = []
    d = start
    while d <= end:
        times = sched.times_on(d)
        if times:
            tz = tz_for(d)
            dts = [datetime.combine(d, t, tzinfo=tz) for t in times]
            if adjust:
                dts = adjust(d, dts)
            out += dts
        d += timedelta(days=1)
    return sorted(out)


def next_run(sched: Schedule, now: datetime, tz_for: TzFor, adjust: Adjust | None = None,
             horizon_days: int = 400) -> datetime | None:
    """The first due time strictly after `now` (tz-aware), or None."""
    if sched.off:
        return None
    day = now.date() - timedelta(days=1)
    step = 31
    while (day - now.date()).days <= horizon_days:
        for dt in occurrences(sched, day, day + timedelta(days=step - 1), tz_for, adjust):
            if dt > now:
                return dt
        day += timedelta(days=step)
    return None


def last_due(sched: Schedule, now: datetime, tz_for: TzFor, adjust: Adjust | None = None,
             lookback_days: int = 2) -> datetime | None:
    """The most recent due time at or before `now`, looking back a couple of days."""
    if sched.off:
        return None
    past = [dt for dt in occurrences(sched, now.date() - timedelta(days=lookback_days), now.date() + timedelta(days=1),
                                     tz_for, adjust) if dt <= now]
    return past[-1] if past else None
