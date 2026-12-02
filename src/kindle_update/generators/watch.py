"""Tonight's watch: one film and one new episode from your own library, with runtime and a reason. No AI.

Uses the arr tools (Radarr/Sonarr/media server via arr-mcp): new episodes that arrived this week, and well-rated films
on disk. With a media server connected, only unwatched films are picked; without one, a film suggested in the
last `repeat_after_days` is never suggested again. Runtimes come from Wikidata (films, by IMDb id) and TVmaze
(series), both keyless.

On weekdays it prints only when the evening is free (no timed calendar event between `evening_from` and 23:00),
unless `weekday_evenings` is off; on weekends it always prints.
"""

from __future__ import annotations

import asyncio
import random
import re
from datetime import date, datetime, timedelta
from typing import Any

from ..conditions import is_weekend
from ..models import Card
from . import GeneratorContext

NAME = "watch"
DESCRIPTION = "Tonight's watch: a film and a new episode from your library, with runtime and why. Weekends and free evenings. No AI."
DEFAULT_OPTIONS: dict[str, Any] = {
    "server": "homeserver",
    "min_rating": 7.0,  # IMDb rating for films
    "repeat_after_days": 60,  # don't suggest the same film again within this many days
    "weekday_evenings": True,  # on weekdays, only when the calendar is free in the evening
    "evening_from": 17,
    "skip_calendars": ["NBA", "Sure Bills"],
}
OPTIONS_SCHEMA = [
    {"key": "server", "label": "MCP server with the arr tools", "type": "server"},
    {"key": "min_rating", "label": "Lowest IMDb rating for a film", "type": "number", "min": 0, "max": 10},
    {"key": "repeat_after_days", "label": "Don't repeat a film for (days)", "type": "number", "min": 1},
    {"key": "weekday_evenings", "label": "On weekdays, only when the evening is free", "type": "bool"},
    {"key": "evening_from", "label": "Evening starts at (hour)", "type": "number", "min": 12, "max": 22},
    {"key": "skip_calendars", "label": "Calendars to ignore", "type": "tags"},
]
_UNTRUSTED = re.compile(r"<<untrusted:[^>]*>>(.*?)<</>>", re.S)


def clean(s: Any) -> str:
    """arr-mcp wraps text from the services as <<untrusted:…>>text<</>>; keep the text."""
    return _UNTRUSTED.sub(r"\1", str(s or "")).strip()


async def evening_busy(ctx: GeneratorContext, opts: dict[str, Any]) -> list[str]:
    """Titles of timed events tonight (from `evening_from` to midnight)."""
    from .weather import _events, _parse_dt

    start = ctx.now.replace(hour=int(opts["evening_from"]), minute=0, second=0, microsecond=0)
    end = ctx.now.replace(hour=23, minute=59, second=0, microsecond=0)
    events = await _events(ctx, start, end)
    busy = []
    for e in events:
        s, en = _parse_dt(str(e.get("start", "")), ctx.now.tzinfo), _parse_dt(str(e.get("end", "")), ctx.now.tzinfo)
        if not s or not en or len(str(e.get("start", ""))) == 10 or en - s >= timedelta(hours=20):
            continue
        if s < end and en > start:
            busy.append(str(e.get("summary") or "busy"))
    return busy


WIKIDATA = "https://www.wikidata.org/w/api.php"
SKIP_SHOW_TYPES = {"Talk Show", "News", "Game Show", "Sports", "Panel Show"}


def _cache(ctx: GeneratorContext) -> tuple[Any, dict[str, Any]]:
    import json

    path = ctx.cache_dir / "runtimes.json"
    try:
        return path, json.loads(path.read_text())
    except (OSError, ValueError):
        return path, {}


def _cache_put(path: Any, data: dict[str, Any]) -> None:
    import json

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
    except OSError:
        pass


async def film_runtime(ctx: GeneratorContext, imdb: str) -> int | None:
    """Minutes for an IMDb id, from Wikidata's API (P2047 duration); cached on disk."""
    if not re.fullmatch(r"tt\d+", imdb or ""):
        return None
    path, cache = _cache(ctx)
    if imdb in cache:
        return cache[imdb]
    try:
        r = await ctx.http.get(WIKIDATA, params={"action": "query", "list": "search", "format": "json",
                                                 "srsearch": f"haswbstatement:P345={imdb}", "srlimit": 1})
        hits = r.json().get("query", {}).get("search", [])
        if not hits:
            return None
        qid = hits[0]["title"]
        r = await ctx.http.get(WIKIDATA, params={"action": "wbgetclaims", "entity": qid, "property": "P2047",
                                                 "format": "json"})
        claims = r.json().get("claims", {}).get("P2047", [])
        amount = claims[0]["mainsnak"]["datavalue"]["value"]["amount"] if claims else None
        minutes = round(float(amount)) if amount else None
    except Exception as e:  # noqa: BLE001
        ctx.log(f"    watch: runtime unavailable for {imdb} ({e})")
        return None
    cache[imdb] = minutes
    _cache_put(path, cache)
    return minutes


async def show_info(ctx: GeneratorContext, series: str) -> dict[str, Any]:
    """TVmaze's record for a series (type, runtime), cached on disk."""
    path, cache = _cache(ctx)
    key = f"show:{series.lower()}"
    if key in cache:
        return cache[key]
    try:
        r = await ctx.http.get("https://api.tvmaze.com/singlesearch/shows", params={"q": series})
        j = r.json() if r.status_code == 200 else {}
    except Exception:  # noqa: BLE001
        return {}
    info = {"type": j.get("type"), "runtime": j.get("averageRuntime") or j.get("runtime")}
    cache[key] = info
    _cache_put(path, cache)
    return info


def _mins(m: int | None) -> str:
    if not m:
        return ""
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


async def _films(ctx: GeneratorContext, opts: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    """Candidate films and whether watch state was available."""
    args = {"kind": "movie", "has_file": True, "sort": "rating", "rating_source": "imdb",
            "min_rating": float(opts["min_rating"]), "limit": 200, "detail": "full"}
    try:
        r = await ctx.tool("arr_get_library", {**args, "watched": False})
        return r.get("items", []), True
    except Exception:  # noqa: BLE001 - no media server: no watch state
        r = await ctx.tool("arr_get_library", args)
        return r.get("items", []), False


def pick_film(items: list[dict[str, Any]], seen: dict[str, str], today: date, repeat_days: int) -> dict[str, Any] | None:
    """A good film not suggested recently: favour ones added in the last 90 days, then the best rated; varied by date."""
    cutoff = (today - timedelta(days=repeat_days)).isoformat()
    fresh = [i for i in items if seen.get(str((i.get("ids") or {}).get("imdb") or clean(i.get("title")))) is None
             or seen[str((i.get("ids") or {}).get("imdb") or clean(i.get("title")))] < cutoff]
    if not fresh:
        return None
    recent_cut = (today - timedelta(days=90)).isoformat()
    recent = [i for i in fresh if str((i.get("acquisition") or {}).get("addedAt") or "") >= recent_cut]
    pool = (recent or fresh)[:15]
    return random.Random(today.toordinal()).choice(pool)


def film_reason(f: dict[str, Any], today: date) -> str:
    r = f.get("ratings") or {}
    genres = [clean(g).lower() for g in (f.get("genres") or [])][:2]
    bits = []
    if r.get("imdb"):
        bits.append(f"IMDb {r['imdb']:g}")
    if r.get("rottenTomatoes"):
        bits.append(f"{r['rottenTomatoes']}% on Rotten Tomatoes")
    kind = " and ".join(genres) or "film"
    if f.get("year"):
        kind += f" from {f['year']}"
    out = kind[0].upper() + kind[1:] + (f"; {', '.join(bits)}." if bits else ".")
    added = str((f.get("acquisition") or {}).get("addedAt") or "")[:10]
    if added and (today - date.fromisoformat(added)).days <= 90:
        d = date.fromisoformat(added)
        out += f" Added to your library {d:%b} {d.day}."
    return out


async def build(ctx: GeneratorContext) -> list[Card]:
    opts = {**DEFAULT_OPTIONS, **(ctx.options or {})}
    today = ctx.now.date()
    free_note = ""
    if not is_weekend(today) and opts.get("weekday_evenings", True):
        try:
            busy = await evening_busy(ctx, opts)
        except Exception as e:  # noqa: BLE001 - can't tell: say nothing rather than guess
            ctx.log(f"    watch: calendar unavailable ({e}); skipping")
            return []
        if busy:
            ctx.log(f"    watch: evening busy ({', '.join(busy[:2])}); nothing to print")
            return []
        free_note = f"Nothing on your calendar after {datetime(2000, 1, 1, int(opts['evening_from'])):%-I %p}."

    state = ctx.state.load()
    seen: dict[str, str] = state.get("suggested", {})
    cards: list[Card] = []

    # --- a new episode -------------------------------------------------------------------------------
    try:
        cal = await ctx.tool("arr_get_calendar", {"kind": "series", "days_back": 7, "days_ahead": 0, "limit": 100})
        eps = [e for e in cal.get("items", []) if e.get("hasFile") and e.get("seriesTitle")]
    except Exception as e:  # noqa: BLE001
        ctx.notes.append(f"Tonight's watch: arr calendar unavailable ({e})")
        eps = []
    if eps:
        by_series: dict[str, list[dict[str, Any]]] = {}
        for e in eps:
            by_series.setdefault(clean(e["seriesTitle"]), []).append(e)
        # The series with the most new episodes waiting, newest first among equals; skip one suggested yesterday.
        ranked = sorted(by_series.items(), key=lambda kv: (len(kv[1]), max(x.get("date", "") for x in kv[1])),
                        reverse=True)
        yday = (today - timedelta(days=1)).isoformat()
        ranked = [(n, i) for n, i in ranked if seen.get(f"series:{n}") != yday] or ranked
        infos = await asyncio.gather(*(show_info(ctx, n) for n, _ in ranked[:6]))
        # Scripted shows first: a talk or news show isn't much of an evening.
        choice = next(((n, i, inf) for (n, i), inf in zip(ranked, infos) if inf.get("type") not in SKIP_SHOW_TYPES), None)
        name, items, info = choice or (*ranked[0], infos[0] if infos else {})
        items.sort(key=lambda x: (x.get("season", 0), x.get("episode", 0)))
        first = items[0]
        rt = info.get("runtime")
        aired = datetime.fromisoformat(first["date"].replace("Z", "+00:00")).astimezone(ctx.now.tzinfo)
        n = len(items)
        title = f"{name}, S{first.get('season', 0):02d}E{first.get('episode', 0):02d}" + (f" ({_mins(rt)})" if rt else "")
        reason = (f"\"{clean(first.get('title'))}\" aired {aired:%A}" + (f", one of {n} new episodes this week" if n > 1 else "")
                  + "; it's on disk now.")
        cards.append(Card(section=ctx.section, priority=2, title=title, body=reason))
        seen[f"series:{name}"] = today.isoformat()

    # --- a film --------------------------------------------------------------------------------------------
    try:
        films, watch_state = await _films(ctx, opts)
    except Exception as e:  # noqa: BLE001
        ctx.notes.append(f"Tonight's watch: library unavailable ({e})")
        films, watch_state = [], False
    f = pick_film(films, seen, today, int(opts["repeat_after_days"]))
    if f:
        imdb = str((f.get("ids") or {}).get("imdb") or "")
        rt = await film_runtime(ctx, imdb)
        name = clean(f.get("title"))
        title = f"{name} ({f.get('year')})" + (f", {_mins(rt)}" if rt else "")
        body = film_reason(f, today)
        if rt and rt > 140:
            body += " A long one: start early."
        cards.append(Card(section=ctx.section, priority=2, title=title, body=body,
                          link=f"https://www.imdb.com/title/{imdb}/" if imdb else ""))
        seen[imdb or name] = today.isoformat()

    keep = (today - timedelta(days=max(int(opts["repeat_after_days"]), 7))).isoformat()
    ctx.state.save({"suggested": {k: v for k, v in seen.items() if v >= keep}})
    if free_note and cards:
        cards[0].body = f"{free_note} {cards[0].body}"
    return cards
