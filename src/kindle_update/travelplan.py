"""Travel-aware scheduling from the reviewed itinerary.

- While you're away, schedule times mean local time where you are (the stay's place, geocoded with the weather
  generator's cached Open-Meteo lookup, which includes the timezone).
- On a day with a departing flight, the morning build runs at least `LEAD` before departure when that is earlier
  than its normal time. On a travel day (a departure, or the first day of a stay) you wake up where you were the
  day before, so that day uses that place's timezone.

Flight departure times come from the travel scan (`flights` in the itinerary); a stay can also carry a `depart`
time ("2026-12-03T17:30") that you added yourself.
"""

from __future__ import annotations

import time as _time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import itinerary
from .config import root

LEAD = timedelta(minutes=90)
CONNECTION = timedelta(hours=12)  # a flight leaving within this long after landing is a connection
_misses: dict[str, float] = {}  # places that didn't geocode, retried after an hour


@dataclass
class TravelPlan:
    home_tz: ZoneInfo
    stays: list[dict[str, Any]] = field(default_factory=list)  # reviewed, not dismissed
    departures: list[datetime] = field(default_factory=list)  # tz-aware
    place_tz: dict[str, str] = field(default_factory=dict)  # place -> IANA timezone
    lead: timedelta = LEAD

    def place_on(self, d: date) -> str | None:
        hit = itinerary.place_on({"stays": self.stays}, d)
        return hit[0] if hit else None

    def _zone(self, place: str | None) -> ZoneInfo:
        name = self.place_tz.get(place or "")
        try:
            return ZoneInfo(name) if name else self.home_tz
        except (ZoneInfoNotFoundError, ValueError):
            return self.home_tz

    def departures_on(self, d: date) -> list[datetime]:
        return sorted(dep for dep in self.departures if dep.astimezone(self._morning_zone(d)).date() == d)

    def _morning_zone(self, d: date) -> ZoneInfo:
        return self._zone(self.place_on(d - timedelta(days=1)))

    def tz_for(self, d: date) -> tzinfo:
        """The timezone schedule times mean on a local date. On a travel day (the first day of a stay, or a day
        with a departure) that's where you wake up: the previous day's place."""
        here, before = self.place_on(d), self.place_on(d - timedelta(days=1))
        if (here and here != before) or any(dep.astimezone(self._zone(before)).date() == d for dep in self.departures):
            return self._zone(before)
        return self._zone(here)

    def adjust_build(self, d: date, dts: list[datetime]) -> list[datetime]:
        """Move the day's first build earlier so it lands at least `lead` before the first departure."""
        deps = self.departures_on(d)
        if not deps or not dts:
            return dts
        latest_ok = deps[0] - self.lead
        if latest_ok < dts[0]:
            dts = [latest_ok.astimezone(dts[0].tzinfo), *dts[1:]]
        return sorted(dts)

    def today(self, now: datetime) -> dict[str, Any]:
        d = now.astimezone(self.home_tz).date()
        tz = self.tz_for(d)
        d = now.astimezone(tz).date()
        tz = self.tz_for(d)
        place = self.place_on(d)
        return {
            "date": d.isoformat(),
            "effective_timezone": getattr(tz, "key", str(tz)),
            "home_timezone": self.home_tz.key,
            "away": getattr(tz, "key", "") != self.home_tz.key or bool(place),
            "place": place,
            "departures_today": [dep.astimezone(tz).isoformat(timespec="minutes") for dep in self.departures_on(d)],
        }


def _parse(s: Any, tz: ZoneInfo) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=tz)


def plan_from(data: dict[str, Any], home_tz: ZoneInfo, place_tz: dict[str, str] | None = None) -> TravelPlan:
    """A plan from an itinerary document (no network)."""
    stays = [s for s in data.get("stays", []) if s.get("status") != "dismissed"]
    dismissed = [s.get("source", "") for s in data.get("stays", []) if s.get("status") == "dismissed"]
    deps = []
    legs = sorted(((_parse(f.get("dep"), home_tz), _parse(f.get("arr"), home_tz), f.get("summary") or "")
                   for f in data.get("flights", []) or []), key=lambda x: x[0] or datetime.min.replace(tzinfo=home_tz))
    prev_arr = None
    for dep, arr, summary in legs:
        if not dep:
            continue
        connection = prev_arr is not None and timedelta(0) <= dep - prev_arr < CONNECTION
        prev_arr = arr or dep
        if connection:  # you're mid-journey: only the first leg's departure matters
            continue
        if summary and any(src.startswith(summary) for src in dismissed if src):
            continue
        deps.append(dep)
    for s in stays:
        if s.get("depart"):
            dep = _parse(s["depart"], home_tz)
            if dep:
                deps.append(dep)
    return TravelPlan(home_tz, stays, sorted(set(deps)), dict(place_tz or {}))


async def load_plan(cfg: dict[str, Any], now: datetime | None = None, http=None) -> TravelPlan:
    """The plan for the coming weeks, geocoding the places you'll be (cached in data/cache/geocode.json)."""
    from .generators.weather import _geocode
    from .images import new_http

    home_tz = ZoneInfo((cfg.get("paper") or {}).get("timezone", "UTC"))
    now = now or datetime.now(home_tz)
    plan = plan_from(itinerary.load(root(cfg)), home_tz)
    lo, hi = (now.date() - timedelta(days=3)).isoformat(), (now.date() + timedelta(days=60)).isoformat()
    places = {s["place"] for s in plan.stays if s.get("place") and s.get("to", "") >= lo and s.get("from", "") <= hi}
    todo = [p for p in places if _time.time() - _misses.get(p, 0) > 3600]
    if not todo:
        return plan
    own = http is None
    client = new_http() if own else http
    try:
        ctx = SimpleNamespace(cache_dir=root(cfg) / "data" / "cache", http=client)
        for p in todo:
            try:
                g = await _geocode(ctx, p)
            except Exception:  # noqa: BLE001 - offline: fall back to the home timezone
                g = None
            if g and g.get("timezone"):
                plan.place_tz[p] = g["timezone"]
            else:
                _misses[p] = _time.time()
    finally:
        if own:
            await client.aclose()
    return plan
