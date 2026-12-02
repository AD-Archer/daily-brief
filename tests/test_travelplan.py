from datetime import date, datetime
from zoneinfo import ZoneInfo

from kindle_update.schedule import next_run, parse
from kindle_update.travelplan import plan_from

NY, DUB = ZoneInfo("America/New_York"), ZoneInfo("Europe/Dublin")
ITIN = {
    "stays": [
        {"place": "Dublin, Ireland", "from": "2026-12-03", "to": "2026-12-09", "status": "confirmed",
         "source": "Flight to Dublin (UA 228)"},
        {"place": "Paris, France", "from": "2026-12-20", "to": "2026-12-22", "status": "dismissed",
         "source": "Flight to Paris (AF 1)"},
    ],
    "flights": [
        {"dep": "2026-12-03T05:00-05:00", "summary": "Flight to Dublin (UA 228)"},
        {"dep": "2026-12-09T11:15+00:00", "summary": "Flight to Newark (UA 23)"},
        {"dep": "2026-12-20T04:00-05:00", "summary": "Flight to Paris (AF 1)"},  # dismissed stay: ignored
    ],
}


def plan():
    return plan_from(ITIN, NY, {"Dublin, Ireland": "Europe/Dublin"})


def test_timezone_follows_the_itinerary():
    p = plan()
    assert p.tz_for(date(2026, 12, 2)) == NY
    assert p.tz_for(date(2026, 12, 3)) == NY  # departure day: still home in the morning
    assert p.tz_for(date(2026, 12, 5)) == DUB
    assert p.tz_for(date(2026, 12, 9)) == DUB  # flying home from Dublin
    assert p.tz_for(date(2026, 12, 10)) == NY


def test_build_moves_before_a_departure():
    p, s = plan(), parse("every day 6:30")
    # 05:00 departure → build by 03:30 instead of 06:30
    assert next_run(s, datetime(2026, 12, 2, 20, 0, tzinfo=NY), p.tz_for, p.adjust_build) == \
        datetime(2026, 12, 3, 3, 30, tzinfo=NY)
    # In Dublin, 6:30 means 6:30 Dublin time
    assert next_run(s, datetime(2026, 12, 5, 0, 0, tzinfo=DUB), p.tz_for, p.adjust_build) == \
        datetime(2026, 12, 5, 6, 30, tzinfo=DUB)
    # A late departure leaves the normal time alone
    assert next_run(s, datetime(2026, 12, 9, 0, 0, tzinfo=DUB), p.tz_for, p.adjust_build) == \
        datetime(2026, 12, 9, 6, 30, tzinfo=DUB)
    # Flights of dismissed stays don't count
    assert next_run(s, datetime(2026, 12, 20, 0, 0, tzinfo=NY), p.tz_for, p.adjust_build) == \
        datetime(2026, 12, 20, 6, 30, tzinfo=NY)


def test_days_without_a_build_stay_without_one():
    p = plan()
    s = parse("weekends 9:00")  # Dec 3 2026 is a Thursday
    assert next_run(s, datetime(2026, 12, 2, 20, 0, tzinfo=NY), p.tz_for, p.adjust_build) == \
        datetime(2026, 12, 5, 9, 0, tzinfo=DUB)


def test_manual_depart_time_on_a_stay():
    itin = {"stays": [{"place": "Lisbon, Portugal", "from": "2027-02-01", "to": "2027-02-05", "status": "edited",
                       "depart": "2027-02-01T06:00"}]}
    p = plan_from(itin, NY, {"Lisbon, Portugal": "Europe/Lisbon"})
    assert next_run(parse("6:30"), datetime(2027, 1, 31, 22, tzinfo=NY), p.tz_for, p.adjust_build) == \
        datetime(2027, 2, 1, 4, 30, tzinfo=NY)


def test_connecting_legs_do_not_count_as_departures():
    itin = {"stays": [{"place": "Dublin, Ireland", "from": "2026-12-03", "to": "2026-12-09", "status": "confirmed"}],
            "flights": [
                {"dep": "2026-12-02T19:30-05:00", "arr": "2026-12-02T21:25-05:00", "summary": "Flight to Washington"},
                {"dep": "2026-12-02T22:15-05:00", "arr": "2026-12-03T05:20-05:00", "summary": "Flight to Dublin"},
                {"dep": "2026-12-09T08:35-05:00", "arr": "2026-12-09T16:25-05:00", "summary": "Flight to Newark"},
                {"dep": "2026-12-09T21:55-05:00", "arr": "2026-12-09T23:15-05:00", "summary": "Flight to Burlington"},
            ]}
    p = plan_from(itin, NY, {"Dublin, Ireland": "Europe/Dublin"})
    assert [d.isoformat() for d in p.departures] == ["2026-12-02T19:30:00-05:00", "2026-12-09T08:35:00-05:00"]
    s = parse("every day 6:30")
    # Dec 10 is a normal morning at home, not 90 minutes before the Newark connection
    assert next_run(s, datetime(2026, 12, 9, 23, 30, tzinfo=NY), p.tz_for, p.adjust_build) == \
        datetime(2026, 12, 10, 6, 30, tzinfo=NY)


def test_first_day_of_a_stay_without_flight_times_uses_where_you_wake_up():
    itin = {"stays": [{"place": "Lisbon, Portugal", "from": "2027-02-01", "to": "2027-02-05", "status": "confirmed"}]}
    p = plan_from(itin, NY, {"Lisbon, Portugal": "Europe/Lisbon"})
    assert p.tz_for(date(2027, 2, 1)) == NY
    assert p.tz_for(date(2027, 2, 2)) == ZoneInfo("Europe/Lisbon")
    assert p.tz_for(date(2027, 2, 6)) == NY


def test_today_summary():
    p = plan()
    t = p.today(datetime(2026, 12, 5, 12, tzinfo=NY))
    assert t["effective_timezone"] == "Europe/Dublin" and t["away"] and t["place"] == "Dublin, Ireland"
    t = p.today(datetime(2026, 12, 3, 1, tzinfo=NY))
    assert t["effective_timezone"] == "America/New_York" and t["departures_today"] == ["2026-12-03T05:00-05:00"]
    t = p.today(datetime(2026, 12, 15, 9, tzinfo=NY))
    assert t == {"date": "2026-12-15", "effective_timezone": "America/New_York", "home_timezone": "America/New_York",
                 "away": False, "place": None, "departures_today": []}
