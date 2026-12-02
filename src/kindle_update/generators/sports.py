"""Scores, schedules and headlines for the teams you follow, from ESPN's public JSON. No LLM, no API key.

Options: `teams` is a list of {league, team}; team can be a full name, short name or abbreviation ("Arsenal",
"Sixers", "PHI"). `headlines: N` adds the top N league headlines for EACH league you follow (stories about your
teams first). Leagues: nba, wnba, ncaab, nfl, ncaaf, mlb, nhl, mls, epl, laliga, bundesliga, seriea, ucl.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from typing import Any

from ..models import Card
from . import GeneratorContext

NAME = "sports"
DESCRIPTION = "Your teams' last result, next game (time + TV) and record, plus league headlines, from ESPN. No AI."
DEFAULT_OPTIONS: dict[str, Any] = {
    "teams": [{"league": "nba", "team": "Philadelphia 76ers"}],
    "headlines": 3,  # league headlines per league you follow (0 = none)
    "photos": True,
    "record_chart": True,  # a small chart of each team's season (games over .500)
}

LEAGUES = {
    "nba": ("basketball", "nba"), "wnba": ("basketball", "wnba"), "ncaab": ("basketball", "mens-college-basketball"),
    "nfl": ("football", "nfl"), "ncaaf": ("football", "college-football"), "mlb": ("baseball", "mlb"),
    "nhl": ("hockey", "nhl"), "mls": ("soccer", "usa.1"), "epl": ("soccer", "eng.1"), "laliga": ("soccer", "esp.1"),
    "bundesliga": ("soccer", "ger.1"), "seriea": ("soccer", "ita.1"), "ucl": ("soccer", "uefa.champions"),
}
LEAGUE_NAMES = {
    "nba": "NBA", "wnba": "WNBA", "ncaab": "College basketball", "nfl": "NFL", "ncaaf": "College football",
    "mlb": "MLB", "nhl": "NHL", "mls": "MLS", "epl": "Premier League", "laliga": "La Liga",
    "bundesliga": "Bundesliga", "seriea": "Serie A", "ucl": "Champions League",
}
OPTIONS_SCHEMA = [
    {"key": "teams", "label": "Favorite teams", "type": "teams"},
    {"key": "headlines", "label": "Headlines per league", "type": "number", "min": 0, "max": 10,
     "help": "Top league stories, about your teams first."},
    {"key": "photos", "label": "Photo on the top headline", "type": "bool"},
    {"key": "record_chart", "label": "Season chart (games over .500)", "type": "bool"},
]
BASE = "https://site.api.espn.com/apis/site/v2/sports"


async def _get(ctx: GeneratorContext, path: str, **params: Any) -> dict[str, Any]:
    r = await ctx.http.get(f"{BASE}/{path}", params=params)
    r.raise_for_status()
    return r.json()


async def list_teams(http: Any, cache_dir: Any, league: str) -> list[dict[str, Any]]:
    """Every team in a league (cached a week): id, names, abbreviation, logo."""
    import time as _time

    cache = cache_dir / f"espn_teams2_{league}.json"
    try:
        if _time.time() - cache.stat().st_mtime < 7 * 86400:
            return json.loads(cache.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    sport, lg = LEAGUES[league]
    r = await http.get(f"{BASE}/{sport}/{lg}/teams", params={"limit": 1000})
    r.raise_for_status()
    data = r.json()
    raw = [t["team"] for s in data.get("sports", []) for lg_ in s.get("leagues", []) for t in lg_.get("teams", [])]
    teams = [{**{k: t.get(k) for k in ("id", "abbreviation", "displayName", "shortDisplayName", "name", "nickname",
                                        "location")},
              "logo": (t.get("logos") or [{}])[0].get("href", "")} for t in raw]
    teams.sort(key=lambda t: t.get("displayName") or "")
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(teams))
    return teams


async def _team_id(ctx: GeneratorContext, league: str, query: str) -> dict[str, Any] | None:
    """Resolve "Philadelphia 76ers" / "Sixers" / "PHI" to ESPN's team record (cached)."""
    teams = [{k: v for k, v in t.items() if k != "logo"} for t in await list_teams(ctx.http, ctx.cache_dir, league)]
    q = query.lower().strip()
    for t in teams:  # exact first
        if q in {str(v).lower() for v in t.values() if v}:
            return t
    return next((t for t in teams if q in f"{t.get('displayName', '')} {t.get('nickname', '')}".lower()), None)


def _fmt_time(iso: str, tz) -> str:
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(tz)
    return f"{dt:%a %b %-d}, {dt:%-I:%M %p}".replace(":00 ", " ")


def _score(c: dict[str, Any]) -> str:
    s = c.get("score")
    return str(s.get("displayValue")) if isinstance(s, dict) else str(s or "")


async def _team_cards(ctx: GeneratorContext, league: str, query: str) -> list[Card]:
    if league not in LEAGUES:
        ctx.notes.append(f"Sports: unknown league '{league}' (use one of {', '.join(LEAGUES)})")
        return []
    team = await _team_id(ctx, league, query)
    if not team:
        ctx.notes.append(f"Sports: couldn't find team '{query}' in {league.upper()}")
        return []
    sport, lg = LEAGUES[league]
    sched, info = await asyncio.gather(
        _get(ctx, f"{sport}/{lg}/teams/{team['id']}/schedule"),
        _get(ctx, f"{sport}/{lg}/teams/{team['id']}"),
    )
    tz = ctx.now.tzinfo
    events = sched.get("events", [])
    done = [e for e in events if e["competitions"][0]["status"]["type"].get("completed")]
    upcoming = [e for e in events if not e["competitions"][0]["status"]["type"].get("completed")]
    name = team.get("shortDisplayName") or team.get("displayName")
    t = info.get("team", {})
    record = t.get("recordSummary") or next((i.get("summary") for i in t.get("record", {}).get("items", [])), "")
    standing = t.get("standingSummary") or ""

    title, body = name, []
    if done:
        c = done[-1]["competitions"][0]
        us = next(x for x in c["competitors"] if x["team"]["id"] == team["id"])
        them = next(x for x in c["competitors"] if x["team"]["id"] != team["id"])
        won = us.get("winner")
        when = datetime.fromisoformat(done[-1]["date"].replace("Z", "+00:00")).astimezone(tz)
        ago = (ctx.now.date() - when.date()).days
        day = "last night" if ago <= 1 else f"{when:%a}"
        where = "vs" if us.get("homeAway") == "home" else "at"
        title = (f"{name} {'beat' if won else 'lost to'} {them['team'].get('shortDisplayName')} "
                 f"{_score(us)}–{_score(them)}")
        body.append(f"{'W' if won else 'L'} {where} {them['team'].get('displayName')}, {day}.")
    if record:
        body.append(f"Record {record}" + (f", {standing}" if standing else "") + ".")
    if upcoming:
        e = upcoming[0]
        c = e["competitions"][0]
        them = next(x for x in c["competitors"] if x["team"]["id"] != team["id"])
        us = next(x for x in c["competitors"] if x["team"]["id"] == team["id"])
        tv = ", ".join(b.get("media", {}).get("shortName", "") for b in c.get("broadcasts", []) if b.get("media"))
        where = "vs" if us.get("homeAway") == "home" else "at"
        body.append(f"**Next: {where} {them['team'].get('displayName')}, {_fmt_time(e['date'], tz)}**"
                    + (f" ({tv})" if tv else "") + ".")
    # Priority: a game today or a result from last night is front-page material.
    soon = upcoming and datetime.fromisoformat(upcoming[0]["date"].replace("Z", "+00:00")).astimezone(tz).date() == ctx.now.date()
    fresh = done and (ctx.now.date() - datetime.fromisoformat(done[-1]["date"].replace("Z", "+00:00")).astimezone(tz).date()).days <= 1
    cards = [Card(section=ctx.section, kind="stat", title=title, body=" ".join(body), priority=1 if (soon or fresh) else 2)]
    if ctx.options.get("record_chart", True):
        trend = record_trend(done, team["id"])
        if len(trend) >= 5:
            cards.append(record_card(ctx, name, trend))
    return cards


def record_trend(done: list[dict[str, Any]], team_id: str) -> list[tuple[str, int]]:
    """[(date, games over .500 after that game)] for completed games, oldest first. Ties count as neither."""
    out, diff = [], 0
    for e in done:
        c = e["competitions"][0]
        us = next((x for x in c["competitors"] if x["team"]["id"] == team_id), None)
        them = next((x for x in c["competitors"] if x["team"]["id"] != team_id), None)
        if not us or not them:
            continue
        if us.get("winner"):
            diff += 1
        elif them.get("winner"):
            diff -= 1
        out.append((e.get("date", "")[:10], diff))
    return out


def record_card(ctx: GeneratorContext, name: str, trend: list[tuple[str, int]]) -> Card:
    from .. import charts

    n = len(trend)
    step = max(1, n // 4)
    labels = [f"G{i + 1}" if (n - 1 - i) % step == 0 else "" for i in range(n)]
    img = charts.line_chart([v for _, v in trend], labels, title=f"{name}: games over .500", zero_line=True)
    last10 = trend[-10:]
    start = trend[-11][1] if n > 10 else 0
    w = sum(1 for (_, a), (_, b) in zip([("", start)] + last10[:-1], last10) if b > a)
    l = sum(1 for (_, a), (_, b) in zip([("", start)] + last10[:-1], last10) if b < a)
    now = trend[-1][1]
    where = f"{abs(now)} game{'s' * (abs(now) != 1)} {'over' if now > 0 else 'under'} .500" if now else "at .500"
    return Card(section=ctx.section, kind="card", priority=3, title=f"{name} season so far",
                body=f"{where.capitalize()} after {n} games, {w}-{l} in the last {len(last10)}.",
                image=ctx.images.save(img))


async def _headlines(ctx: GeneratorContext, league: str, n: int, team_names: list[str]) -> list[Card]:
    sport, lg = LEAGUES[league]
    data = await _get(ctx, f"{sport}/{lg}/news", limit=max(n * 4, 12))
    arts = data.get("articles", [])
    # Prefer stories about your teams, then the rest.
    keys = [k.lower() for k in team_names]
    arts.sort(key=lambda a: not any(k in f"{a.get('headline', '')} {a.get('description', '')}".lower() for k in keys))
    cards = []
    for i, a in enumerate(arts[:n]):
        img = ""
        if i == 0 and ctx.options.get("photos", True) and a.get("images"):
            img = await ctx.images.from_url(a["images"][0].get("url", "")) or ""
        cards.append(Card(section=ctx.section, kind="brief", priority=3, title=a.get("headline", ""),
                          body=a.get("description", ""), link=a.get("links", {}).get("web", {}).get("href", ""),
                          image=img))
    return cards


async def build(ctx: GeneratorContext) -> list[Card]:
    teams = ctx.options.get("teams") or []
    results = await asyncio.gather(*(_team_cards(ctx, str(t.get("league", "")).lower(), str(t.get("team", "")))
                                     for t in teams), return_exceptions=True)
    cards: list[Card] = []
    for t, r in zip(teams, results):
        if isinstance(r, Exception):
            ctx.notes.append(f"Sports: {t.get('team')}: {type(r).__name__}: {r}")
        else:
            cards += r
    n = int(ctx.options.get("headlines", 3) or 0)
    if n:
        leagues = list(dict.fromkeys(str(t.get("league", "")).lower() for t in teams if t.get("league") in LEAGUES))
        names = [str(t.get("team", "")) for t in teams]
        for t in teams:  # also match stories by short names ("76ers", "Sixers"-style nicknames, "PHI")
            found = await _team_id(ctx, str(t.get("league", "")).lower(), str(t.get("team", ""))) \
                if str(t.get("league", "")).lower() in LEAGUES else None
            if found:
                names += [v for k, v in found.items() if k in ("shortDisplayName", "name", "nickname") and v]
        for r in await asyncio.gather(*(_headlines(ctx, lg, n, names) for lg in leagues), return_exceptions=True):
            if not isinstance(r, Exception):
                cards += r
    return cards
