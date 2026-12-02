from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from kindle_update.schedule import ScheduleError, last_due, next_run, occurrences, parse

NY = ZoneInfo("America/New_York")
DUB = ZoneInfo("Europe/Dublin")
MON = date(2026, 11, 30)  # a Monday


def week(text: str) -> dict[str, list[str]]:
    s = parse(text)
    return {(MON + timedelta(days=i)).strftime("%a"): [f"{t:%H:%M}" for t in s.times_on(MON + timedelta(days=i))]
            for i in range(7)}


@pytest.mark.parametrize("text", ["", "off", "Off", "never", "none", "disabled", "manual", "  OFF  ", "-"])
def test_off(text):
    s = parse(text)
    assert s.off and s.describe() == "Off"
    assert next_run(s, datetime(2026, 12, 2, tzinfo=NY), lambda d: NY) is None


def test_legacy_formats():
    assert week("06:30")["Mon"] == ["06:30"] and week("06:30")["Sun"] == ["06:30"]
    w = week("sun 18:00")
    assert w["Sun"] == ["18:00"] and w["Mon"] == []


@pytest.mark.parametrize("text,days", [
    ("weekdays 6:30", ["Mon", "Tue", "Wed", "Thu", "Fri"]),
    ("every weekday at 6:30", ["Mon", "Tue", "Wed", "Thu", "Fri"]),
    ("mon-fri 6:30", ["Mon", "Tue", "Wed", "Thu", "Fri"]),
    ("Monday to Friday at 6:30", ["Mon", "Tue", "Wed", "Thu", "Fri"]),
    ("tue through thu 6:30", ["Tue", "Wed", "Thu"]),
    ("fri-mon 6:30", ["Mon", "Fri", "Sat", "Sun"]),
    ("weekends 6:30", ["Sat", "Sun"]),
    ("mon, wed and fri at 6:30", ["Mon", "Wed", "Fri"]),
    ("Mon/Wed/Fri 6:30", ["Mon", "Wed", "Fri"]),
    ("every day at 6:30 except sundays", ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]),
    ("daily 6:30 but not saturday or sunday", ["Mon", "Tue", "Wed", "Thu", "Fri"]),
    ("6:30 on weekdays", ["Mon", "Tue", "Wed", "Thu", "Fri"]),
    ("Sundays 6:30", ["Sun"]),
    ("tues and thurs 6:30", ["Tue", "Thu"]),
])
def test_weekday_sets(text, days):
    w = week(text)
    assert [d for d, t in w.items() if t] == days
    assert all(t == ["06:30"] for t in w.values() if t)


@pytest.mark.parametrize("text,expected", [
    ("6:30", "06:30"), ("06:30", "06:30"), ("6.30", "06:30"), ("6h30", "06:30"), ("6", "06:00"), ("at 6", "06:00"),
    ("6am", "06:00"), ("6 am", "06:00"), ("6:30pm", "18:30"), ("6:30 p.m.", "18:30"), ("12am", "00:00"),
    ("12pm", "12:00"), ("noon", "12:00"), ("midnight", "00:00"), ("18:00", "18:00"), ("23:59", "23:59"),
    ("7 o'clock", "07:00"),
])
def test_times(text, expected):
    assert week(text)["Wed"] == [expected]


def test_most_specific_rule_wins():
    w = week("every day at 6:30, sundays 9:00")
    assert w["Sun"] == ["09:00"] and w["Mon"] == ["06:30"] and w["Sat"] == ["06:30"]
    w = week("weekdays 6:30, fri 7:15; weekends at 9")
    assert w["Fri"] == ["07:15"] and w["Thu"] == ["06:30"] and w["Sat"] == ["09:00"]
    w = week("weekdays at 6:30 and weekends at 9")
    assert w["Mon"] == ["06:30"] and w["Sun"] == ["09:00"]


def test_several_times_per_day():
    w = week("weekdays 6:30 and 18:00")
    assert w["Tue"] == ["06:30", "18:00"] and w["Sat"] == []
    assert week("6:30, 12:00, 18:00")["Sat"] == ["06:30", "12:00", "18:00"]


def test_intervals():
    assert week("every 6 hours")["Mon"] == ["00:00", "06:00", "12:00", "18:00"]
    assert week("every two hours")["Mon"][:3] == ["00:00", "02:00", "04:00"]
    assert len(week("hourly")["Mon"]) == 24
    assert len(week("every hour")["Mon"]) == 24
    assert week("every 30 minutes on sundays")["Sun"][:3] == ["00:00", "00:30", "01:00"]
    with pytest.raises(ScheduleError):
        parse("every 2 minutes")


def test_month_days():
    s = parse("1st of the month 8:00")
    assert s.times_on(date(2026, 12, 1)) == [time(8, 0)] and s.times_on(date(2026, 12, 2)) == []
    s = parse("the 1st and 15th at 8")
    assert s.times_on(date(2027, 1, 15)) == [time(8, 0)]
    s = parse("last day of the month at 23:00")
    assert s.times_on(date(2027, 2, 28)) == [time(23, 0)] and s.times_on(date(2027, 2, 27)) == []
    assert s.times_on(date(2028, 2, 29)) == [time(23, 0)]
    s = parse("monthly at 8")
    assert s.times_on(date(2027, 3, 1)) == [time(8, 0)]
    s = parse("first monday of the month 9:00")
    assert s.times_on(date(2026, 12, 7)) == [time(9, 0)] and s.times_on(date(2026, 12, 14)) == []
    s = parse("every day 6:30, 1st of the month 8:00")
    assert s.times_on(date(2026, 12, 1)) == [time(8, 0)] and s.times_on(date(2026, 12, 2)) == [time(6, 30)]


@pytest.mark.parametrize("text", [
    "sometimes", "weekdays", "6:30 tomorrow", "25:00", "6:75", "13pm", "every 30 hours", "in the morning",
    "weekly", "the 32nd at 8", "mon-", "6:30 @ home",
])
def test_errors_are_readable(text):
    with pytest.raises(ScheduleError) as e:
        parse(text)
    assert str(e.value) and len(str(e.value)) < 140


@pytest.mark.parametrize("text,desc", [
    ("weekdays 6:30", "Weekdays at 6:30"),
    ("06:30", "Every day at 6:30"),
    ("every day at 6:30, sundays 9:00", "Every day at 6:30; Sundays at 9:00"),
    ("1st of the month 8:00", "1st of the month at 8:00"),
    ("every 6 hours", "Every day every 6 hours"),
    ("mon-thu 7", "Monday to Thursday at 7:00"),
])
def test_describe(text, desc):
    assert parse(text).describe() == desc


def test_next_and_last_run():
    s = parse("weekdays 6:30")
    now = datetime(2026, 12, 4, 7, 0, tzinfo=NY)  # Friday after the run
    assert next_run(s, now, lambda d: NY) == datetime(2026, 12, 7, 6, 30, tzinfo=NY)
    assert last_due(s, now, lambda d: NY) == datetime(2026, 12, 4, 6, 30, tzinfo=NY)
    assert last_due(s, datetime(2026, 12, 5, 12, tzinfo=NY), lambda d: NY) == datetime(2026, 12, 4, 6, 30, tzinfo=NY)
    assert next_run(parse("1st of the month 8:00"), now, lambda d: NY) == datetime(2027, 1, 1, 8, tzinfo=NY)
    feb29 = next_run(parse("29th 8:00"), datetime(2027, 3, 1, tzinfo=NY), lambda d: NY)
    assert feb29 == datetime(2027, 3, 29, 8, tzinfo=NY)


def test_per_day_timezone_and_adjust():
    """Abroad, 6:30 means 6:30 where you are; adjust() can move a day's run earlier."""
    s = parse("every day 6:30")
    tz_for = lambda d: DUB if date(2026, 12, 4) <= d <= date(2026, 12, 9) else NY  # noqa: E731
    occ = occurrences(s, date(2026, 12, 3), date(2026, 12, 5), tz_for)
    assert [o.tzinfo for o in occ] == [NY, DUB, DUB]
    assert occ[1].astimezone(timezone.utc).hour == 6  # 6:30 Dublin = 6:30 UTC in winter

    def earlier(d, dts):
        return [min(dts[0], datetime(2026, 12, 3, 5, 0, tzinfo=NY))] + dts[1:] if d == date(2026, 12, 3) else dts

    now = datetime(2026, 12, 3, 1, 0, tzinfo=NY)
    assert next_run(s, now, tz_for, earlier) == datetime(2026, 12, 3, 5, 0, tzinfo=NY)
    assert last_due(s, datetime(2026, 12, 3, 5, 30, tzinfo=NY), tz_for, earlier) == datetime(2026, 12, 3, 5, 0, tzinfo=NY)


def test_dst_gap_still_produces_a_time():
    s = parse("every day 2:30")
    occ = occurrences(s, date(2027, 3, 14), date(2027, 3, 14), lambda d: NY)  # US spring forward
    assert len(occ) == 1
