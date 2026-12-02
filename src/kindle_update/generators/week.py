"""Your week in numbers: last week (Mon-Sun) against the week before, from your MCP tools. No AI.

Run it on Mondays (`days: [mon]`). Each source is optional: one that fails or isn't connected is left out.
- GitHub (`github_server`): pull requests merged and opened, PRs you reviewed, commits
- Phantom (`phantom_server`): ships in, decisions (approved / rejected / changes requested), yours, and the review
  queue at the end of each week (from the phantom section's saved snapshots), with a chart of decisions per day
- Money (sure tools on `money_server`): income and spending, and where most of it went
- Hack Club (hackstats on `hackclub_server`): weighted projects per week
"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import date, timedelta
from typing import Any

from .. import charts
from ..models import Card
from . import GeneratorContext
from .phantom import DECISIONS, day_actions

NAME = "week"
DESCRIPTION = ("Monday numbers: last week against the week before (GitHub, Phantom reviews and queue, money in and out, "
               "Hack Club weighted projects), with a chart. No AI.")
DEFAULT_OPTIONS: dict[str, Any] = {
    "github_server": "github",
    "github_login": "",  # empty: whoever the GitHub token belongs to
    "phantom_server": "homeserver",
    "money_server": "homeserver",
    "hackclub_server": "homeserver",
    "chart": True,
}
OPTIONS_SCHEMA = [
    {"key": "github_server", "label": "MCP server with GitHub search", "type": "server"},
    {"key": "github_login", "label": "GitHub login (empty: the token's owner)", "type": "text"},
    {"key": "phantom_server", "label": "MCP server with the Phantom tools", "type": "server"},
    {"key": "money_server", "label": "MCP server with the sure finance tools", "type": "server"},
    {"key": "hackclub_server", "label": "MCP server with the Hack Club stats tools", "type": "server"},
    {"key": "chart", "label": "Chart of Phantom decisions per day", "type": "bool"},
]


def weeks(today: date) -> tuple[date, date, date, date]:
    """(last Monday-Sunday, the week before): last week is the most recent full Monday-Sunday week."""
    this_monday = today - timedelta(days=today.weekday())
    a = this_monday - timedelta(days=7)
    return a, a + timedelta(days=6), a - timedelta(days=7), a - timedelta(days=1)


def money(s: str | float | int | None) -> float:
    """"$1,234.50" / "-$12.00" -> float."""
    if s is None:
        return 0.0
    if isinstance(s, (int, float)):
        return float(s)
    t = str(s).replace("$", "").replace(",", "").strip()
    try:
        return float(t)
    except ValueError:
        return 0.0


def change(now: float, before: float, unit: str = "", invert: bool = False) -> str:
    """"+12" / "-3" / "same"; with unit "$" money style; never colour-coded."""
    d = now - before
    if abs(d) < 0.5:
        return "same"
    s = charts.fmt_num(abs(round(d)), unit)
    return ("+" if d > 0 else "-") + s


async def _github(ctx: GeneratorContext, opts: dict[str, Any], a: date, b: date, pa: date, pb: date) -> list[tuple]:
    srv = opts["github_server"]
    login = opts.get("github_login") or (await ctx.tool("get_me", {}, server=srv)).get("login")
    if not login:
        return []

    async def count(tool: str, q: str) -> int:
        r = await ctx.tool(tool, {"query": q, "perPage": 1}, server=srv)
        return int(r.get("total_count") or 0)

    def rng(x: date, y: date) -> str:
        return f"{x.isoformat()}..{y.isoformat()}"

    q = {
        "PRs merged": ("search_pull_requests", "is:pr is:merged author:{u} merged:{r}"),
        "PRs opened": ("search_pull_requests", "is:pr author:{u} created:{r}"),
        "PRs you reviewed": ("search_pull_requests", "is:pr reviewed-by:{u} -author:{u} updated:{r}"),
        "Commits": ("search_commits", "author:{u} committer-date:{r}"),
    }
    rows = []
    for label, (tool, tmpl) in q.items():
        try:
            # One at a time: GitHub's search API rate-limits parallel queries.
            now = await count(tool, tmpl.format(u=login, r=rng(a, b)))
            await asyncio.sleep(1)
            before = await count(tool, tmpl.format(u=login, r=rng(pa, pb)))
            await asyncio.sleep(1)
        except Exception as e:  # noqa: BLE001
            ctx.log(f"    week: GitHub {label}: {e}")
            continue
        rows.append(("GitHub", label, now, before, ""))
    return rows


def _queue_at(history: dict[str, Any], d: date) -> int | None:
    """The phantom section's queue snapshot for the morning after `d` (end of that day), or the nearest before."""
    keys = sorted(k for k in history if k <= (d + timedelta(days=1)).isoformat() and "review" in history[k])
    if not keys or (d + timedelta(days=1)) - date.fromisoformat(keys[-1]) > timedelta(days=3):
        return None
    return history[keys[-1]]["review"]


def _phantom_history(ctx: GeneratorContext) -> dict[str, Any]:
    store = ctx.state.store
    for slug, meta, _ in store.list_sections():
        if meta.get("generator") == "phantom":
            return store.get_state(f"section.{slug}")
    return {}


async def _phantom(ctx: GeneratorContext, opts: dict[str, Any], a: date, b: date, pa: date, pb: date):
    srv = opts["phantom_server"]
    days = [pa + timedelta(days=i) for i in range(14)]
    gate = asyncio.Semaphore(4)

    async def one(d: date) -> tuple[Counter, bool]:
        async with gate:
            return await day_actions(_on(ctx, srv), d.isoformat())

    per_day = await asyncio.gather(*(one(d) for d in days))
    decided = [sum(c.get(x, 0) for x in DECISIONS) for c, _ in per_day]
    capped = any(cap for _, cap in per_day)
    shipped = [c.get("submission.shipped", 0) for c, _ in per_day]
    rows = [("Phantom", "Ships in", sum(shipped[7:]), sum(shipped[:7]), "+" if capped else ""),
            ("Phantom", "Decisions", sum(decided[7:]), sum(decided[:7]), "+" if capped else "")]
    try:
        me = (await ctx.tool("phantom_whoami", server=srv)).get("operator", {}).get("name")
        if me:
            async def mine(x: date, y: date) -> tuple[int, bool]:
                r = await ctx.tool("phantom_search_audit", {"action": "submission", "actor": me, "from": x.isoformat(),
                                                            "to": y.isoformat(), "limit": 100}, server=srv)
                return sum(1 for e in r.get("events", []) if e.get("action") in DECISIONS), bool(r.get("more"))
            (m1, c1), (m0, c0) = await asyncio.gather(mine(a, b), mine(pa, pb))
            rows.append(("Phantom", "Your decisions", m1, m0, "+" if c1 or c0 else ""))
    except Exception as e:  # noqa: BLE001
        ctx.log(f"    week: Phantom whoami: {e}")
    hist = _phantom_history(ctx)
    q1, q0 = _queue_at(hist, b), _queue_at(hist, pb)
    if q1 is not None and q0 is not None:
        rows.append(("Phantom", "Review queue at week's end", q1, q0, ""))
    return rows, days, decided


def _on(ctx: GeneratorContext, server: str) -> GeneratorContext:
    """A view of ctx whose tool() defaults to another server (phantom helpers call ctx.tool without one)."""
    from dataclasses import replace

    return replace(ctx, options={**ctx.options, "server": server})


async def _money(ctx: GeneratorContext, opts: dict[str, Any], a: date, b: date) -> tuple[list[tuple], list[str]]:
    r = await ctx.tool("sure_get_income_statement", {"start_date": a.isoformat(), "end_date": b.isoformat(),
                                                     "compare_previous_period": True}, server=opts["money_server"])
    prev = r.get("previous_period") or {}
    inc, exp = money((r.get("income") or {}).get("total")), money((r.get("expense") or {}).get("total"))
    rows = [("Money", "Money in", inc, money(prev.get("income")), "$"),
            ("Money", "Money out", exp, money(prev.get("expenses")), "$")]
    cats = sorted(((c.get("name"), money(c.get("total"))) for c in (r.get("expense") or {}).get("by_category", [])),
                  key=lambda x: -x[1])
    top = [f"{n} {charts.fmt_num(round(v), '$')}" for n, v in cats if v >= 1][:3]
    return rows, top


async def _hackclub(ctx: GeneratorContext, opts: dict[str, Any], today: date, pa: date) -> list[tuple]:
    n = (today - pa).days + 1
    r = await ctx.tool("hackclub_hackstats_me", {"days": n}, server=opts["hackclub_server"])
    series = r.get("wpDays") or []
    if len(series) < 14:
        return []
    # Oldest first, ending today.
    by_day = {today - timedelta(days=len(series) - 1 - i): float(v or 0) for i, v in enumerate(series)}
    last = sum(by_day.get(pa + timedelta(days=7 + i), 0) for i in range(7))
    before = sum(by_day.get(pa + timedelta(days=i), 0) for i in range(7))
    return [("Hack Club", "Weighted projects", round(last, 1), round(before, 1), "")]


def _fmt(v: float, unit: str) -> str:
    if unit == "$":
        return f"${v:,.0f}"
    if unit == "+":
        return f"{v:g}+"
    return f"{v:g}"


async def build(ctx: GeneratorContext) -> list[Card]:
    opts = {**DEFAULT_OPTIONS, **(ctx.options or {})}
    today = ctx.now.date()
    a, b, pa, pb = weeks(today)
    results = await asyncio.gather(
        _github(ctx, opts, a, b, pa, pb), _phantom(ctx, opts, a, b, pa, pb), _money(ctx, opts, a, b),
        _hackclub(ctx, opts, today, pa), return_exceptions=True)
    names = ["GitHub", "Phantom", "Money", "Hack Club"]
    rows: list[tuple] = []
    top: list[str] = []
    chart = None
    for name, r in zip(names, results):
        if isinstance(r, BaseException):
            ctx.log(f"    week: {name} left out: {type(r).__name__}: {r}")
            continue
        if name == "Phantom":
            r, days, decided = r
            chart = (days, decided)
        elif name == "Money":
            r, top = r
        rows += r
    quiet = sorted({g for g, *_ in rows} - {g for g, _, now, before, _ in rows if now or before})
    rows = [r for r in rows if r[2] or r[3]]  # nothing either week: leave the row out
    if not rows:
        return []
    table = ["| | Last week | Week before | Change |", "|---|---|---|---|"]
    group = ""
    for g, label, now, before, unit in rows:
        if g != group:
            table.append(f"| **{g}** | | | |")
            group = g
        u = "$" if unit == "$" else ""
        table.append(f"| {label} | {_fmt(now, unit)} | {_fmt(before, unit)} | {change(float(now), float(before), u)} |")
    body = "\n".join(table)
    if top:
        body += f"\n\nWhere the money went: {', '.join(top)}."
    if quiet:
        body += f"\n\nNothing to count from {' or '.join(quiet)} either week."
    words = {"Decisions": "Phantom decisions", "Money out": "spent", "PRs merged": "PRs merged"}
    highlights = [f"{_fmt(now, unit)} {words[label]}" for _, label, now, _, unit in rows if label in words]
    title = f"Week of {a:%b} {a.day}" + (": " + ", ".join(highlights[:3]) if highlights else "")
    cards = [Card(section=ctx.section, priority=2, title=title, body=body)]
    if opts.get("chart", True) and chart and sum(chart[1]):
        days, decided = chart
        img = charts.bar_chart(decided, [d.strftime("%a")[0] for d in days], highlight=range(7, 14),
                               title="Phantom decisions per day", legend="Grey: the week before. Black: last week.")
        cards.append(Card(section=ctx.section, priority=3, title="Phantom decisions, day by day",
                          body=f"Busiest day last week: {max(zip(decided[7:], days[7:]))[1]:%A}.",
                          image=ctx.images.save(img)))
    return cards
