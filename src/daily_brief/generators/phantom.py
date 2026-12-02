"""Phantom operator report, computed straight from the Phantom MCP tools. No LLM.

- Review queue: size, change since the last edition, age of the oldest waiting projects
- Yesterday: ships in vs. decisions out (approved / rejected / sent back), new projects, hours awarded
- Shop: open/closed, orders to fulfil, the oldest open order, yesterday's orders and grants
- Trend: the review queue over the last `chart_days` days as a chart. The state keeps one snapshot per edition
  (HISTORY_DAYS of them); days before the first snapshot are estimated once from the audit log (ships in minus
  decisions out, walking back from the oldest real count) and marked `estimated`.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .. import charts
from ..models import Card
from . import GeneratorContext

NAME = "phantom"
DESCRIPTION = "Phantom review queue, shop and yesterday's activity, with day-over-day changes and a queue chart. No AI."
DEFAULT_OPTIONS: dict[str, Any] = {
    "server": "homeserver",
    "max_review_scan": 3000,  # projects to page through when counting the review queue
    "stale_days": 14,  # flag reviews waiting longer than this
    "chart_days": 30,  # review queue chart (0 = no chart)
}


OPTIONS_SCHEMA = [
    {"key": "server", "label": "MCP server with the Phantom tools", "type": "server"},
    {"key": "stale_days", "label": "Flag reviews waiting longer than (days)", "type": "number", "min": 1},
    {"key": "max_review_scan", "label": "Most projects to count in the queue", "type": "number", "min": 100},
    {"key": "chart_days", "label": "Days in the review queue chart (0 = none)", "type": "number", "min": 0, "max": 120},
]

HISTORY_DAYS = 120  # snapshots kept in the section's state
INTO_QUEUE = ("submission.shipped", "submission.changes_done")
OUT_OF_QUEUE = ("submission.approved", "submission.rejected", "submission.changes_requested", "submission.withdrawn")
DECISIONS = ("submission.approved", "submission.rejected", "submission.changes_requested")


async def day_actions(ctx: GeneratorContext, day: str) -> tuple[Counter, bool]:
    """Counts of submission.* audit events on one UTC day, and whether any count hit the 100-row cap."""
    r = await ctx.tool("phantom_search_audit", {"action": "submission", "from": day, "to": day, "limit": 100})
    counts = Counter(e["action"] for e in r.get("events", []))
    if not r.get("more"):
        return counts, False
    capped = False
    for action in (*INTO_QUEUE, *OUT_OF_QUEUE):  # busy day: count each action on its own
        r = await ctx.tool("phantom_search_audit", {"action": action, "from": day, "to": day, "limit": 100})
        counts[action] = len(r.get("events", []))
        capped |= bool(r.get("more"))
    return counts, capped


def queue_flow(counts: Counter) -> int:
    """Net change of the review queue on a day: ships in minus decisions and withdrawals out."""
    return sum(counts.get(a, 0) for a in INTO_QUEUE) - sum(counts.get(a, 0) for a in OUT_OF_QUEUE)


async def backfill(ctx: GeneratorContext, history: dict[str, Any], days: int, today: date) -> dict[str, Any]:
    """Estimate queue sizes for days before the oldest real snapshot, from the audit log (once)."""
    real = sorted(d for d, v in history.items() if not v.get("estimated") and "review" in v)
    if not real:
        return history
    oldest = date.fromisoformat(real[0])
    first = today - timedelta(days=days - 1)
    missing = [oldest - timedelta(days=i) for i in range(1, (oldest - first).days + 1)]
    missing = [d for d in missing if d.isoformat() not in history]
    if not missing:
        return history
    gate = asyncio.Semaphore(4)

    async def flow(d: date) -> int | None:
        async with gate:
            try:
                counts, _ = await day_actions(ctx, d.isoformat())
                return queue_flow(counts)
            except Exception as e:  # noqa: BLE001 - a gap in the chart, not a failed section
                ctx.log(f"    phantom backfill {d}: {e}")
                return None

    flows = await asyncio.gather(*(flow(d) for d in missing))
    size = history[real[0]]["review"]
    for d, f in zip(missing, flows):  # newest first: walk back from the oldest real count
        if f is None:
            break
        size -= f
        history[d.isoformat()] = {"review": max(0, size), "estimated": True}
    return history


def queue_chart(history: dict[str, Any], today: date, days: int) -> tuple[bytes, str]:
    """(JPEG, caption) of the review queue over `days` days."""
    span = [today - timedelta(days=days - 1 - i) for i in range(days)]
    vals = [history.get(d.isoformat(), {}).get("review") for d in span]
    step = max(1, days // 4)
    labels = [f"{d:%b} {d.day}" if (days - 1 - i) % step == 0 else "" for i, d in enumerate(span)]
    estimated = any(history.get(d.isoformat(), {}).get("estimated") for d in span)
    note = "Days before the first count are estimated from the audit log." if estimated else ""
    return charts.line_chart(vals, labels, title=f"Review queue, last {days} days", note=note), note


def _age_days(iso: str, now: datetime) -> int:
    try:
        return (now - datetime.fromisoformat(iso.replace("Z", "+00:00"))).days
    except ValueError:
        return 0


def _delta(now: int, before: int | None) -> str:
    """", up 12" / ", down 3" against the previous edition; empty when unchanged or unknown."""
    if before is None or now == before:
        return ""
    return f", {'up' if now > before else 'down'} {abs(now - before)}"


def _days(n: int) -> str:
    return f"{n} day{'s' * (n != 1)}"


def _date(iso: str) -> str:
    try:
        d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso[:10]
    return f"{d:%b} {d.day}"


def _n(count: int, capped: bool) -> str:
    return f"{count}+" if capped else str(count)


async def build(ctx: GeneratorContext) -> list[Card]:
    opts = {**DEFAULT_OPTIONS, **(ctx.options or {})}
    now = datetime.now(timezone.utc)
    yday = (now - timedelta(days=1)).date().isoformat()

    async def audit(prefix: str) -> tuple[Counter, bool]:
        r = await ctx.tool("phantom_search_audit", {"action": prefix, "from": yday, "to": yday, "limit": 100})
        return Counter(e["action"] for e in r.get("events", [])), bool(r.get("more"))

    async def review_queue() -> list[dict[str, Any]]:
        items, offset = [], 0
        while len(items) < opts["max_review_scan"]:
            r = await ctx.tool("phantom_search_projects", {"status": "review", "limit": 100, "offset": offset})
            items += r.get("projects", [])
            if not r.get("more"):
                break
            offset = r.get("nextOffset", offset + 100)
        return items

    (status, orders, review, (proj, proj_cap), (subs, subs_cap), (ords, ords_cap), awards) = await asyncio.gather(
        ctx.tool("phantom_site_status"),
        ctx.tool("phantom_list_orders", {"limit": 100}),
        review_queue(),
        audit("project"),
        audit("submission"),
        audit("order"),
        ctx.tool("phantom_search_ledger", {"type": "submission_award", "from": yday, "to": yday, "limit": 100}),
    )

    # --- state: compare with the last edition before today ---------------------------------
    counts = orders.get("counts", {})
    to_fulfil = counts.get("placed", 0) + counts.get("on_hold", 0)
    snap = {"review": len(review), "to_fulfil": to_fulfil, "unfulfilled": counts.get("unfulfilled", 0),
            "fulfilled": counts.get("fulfilled", 0)}
    history = ctx.state.load()
    today = ctx.now.date().isoformat()
    prev_days = sorted(d for d in history if d < today and not history[d].get("estimated"))
    prev = history[prev_days[-1]] if prev_days else {}
    history[today] = snap
    chart_days = int(opts.get("chart_days") or 0)
    if chart_days:
        history = await backfill(ctx, history, chart_days, ctx.now.date())
    ctx.state.save({d: history[d] for d in sorted(history)[-HISTORY_DAYS:]})

    cards: list[Card] = []

    # --- review queue -------------------------------------------------------------------------
    capped_scan = len(review) >= opts["max_review_scan"]
    oldest = sorted(review, key=lambda p: p.get("createdAt", ""))[:3]
    stale = [p for p in review if _age_days(p.get("createdAt", ""), now) > opts["stale_days"]]
    fraud = sum(1 for p in review if p.get("fraudHold"))
    shipped = subs.get("submission.shipped", 0)
    decided = subs.get("submission.approved", 0) + subs.get("submission.rejected", 0)
    para = [f"Yesterday {_n(shipped, subs_cap)} ships came in and {decided} were decided: "
            f"{subs.get('submission.approved', 0)} approved, {subs.get('submission.rejected', 0)} rejected. "
            f"{subs.get('submission.changes_done', 0)} came back after changes."]
    if shipped > decided * 2 and shipped >= 5:
        para.append("**The queue is growing faster than it's being reviewed.**")
    waits = []
    if stale:
        waits.append(f"{len(stale)} {'has' if len(stale) == 1 else 'have'} waited more than {_days(opts['stale_days'])}")
    if fraud:
        waits.append(f"{fraud} {'is' if fraud == 1 else 'are'} on a fraud hold")
    second = " and ".join(waits) + "." if waits else ""
    if oldest:
        second = f"{second} Waiting longest:".strip()
    body = " ".join(para) + (f"\n\n{second}" if second else "")
    items = [f"No. {p['number']} {p['name']}, {_days(_age_days(p.get('createdAt', ''), now))}" for p in oldest]
    cards.append(Card(
        section=ctx.section, kind="stat", priority=1,
        title=f"Review queue: {_n(len(review), capped_scan)}{_delta(len(review), prev.get('review'))}",
        body=body, items=items,
    ))

    # --- shop ---------------------------------------------------------------------------------
    open_orders = [o for o in orders.get("orders", []) if o.get("state") in ("placed", "on_hold")]
    open_orders.sort(key=lambda o: o.get("placedAt", ""))
    shop = status.get("shop", {})
    closed_msg = (status.get("shopClosedMessage") or "").strip().rstrip(".")
    shop_line = ("The shop is open" if shop.get("open")
                 else "**The shop is closed**" + (f": {closed_msg}" if closed_msg else ""))
    if shop.get("open") and shop.get("closesAt"):
        shop_line += f" until {_date(shop['closesAt'])}"
    if not status.get("launched"):
        shop_line = "**Phantom is not launched.** " + shop_line
    products = Counter(o.get("product", "?") for o in open_orders)
    items = []
    if open_orders:
        o = open_orders[0]
        how = (o.get("fulfilment") or "").replace("_", " ")
        items.append(f"Oldest: {o.get('product')}" + (f" ({how})" if how else "")
                     + f", waiting {_days(_age_days(o.get('placedAt', ''), now))}")
    if products:
        items.append("Open: " + ", ".join(f"{p} ({n})" if n > 1 else p for p, n in products.most_common(5)))
    items.append(f"Yesterday: {_n(ords.get('order.placed', 0), ords_cap)} placed, {ords.get('order.fulfil', 0)} fulfilled, "
                 f"{ords.get('order.grant_issued', 0)} HCB grants issued, {ords.get('order.cancel', 0)} cancelled")
    if counts.get("unfulfilled"):
        items.append(f"{counts['unfulfilled']} marked unfulfilled")
    cards.append(Card(
        section=ctx.section, priority=1 if to_fulfil else 2,
        title=f"{to_fulfil} order{'s' * (to_fulfil != 1)} to fulfil{_delta(to_fulfil, prev.get('to_fulfil'))}",
        body=shop_line + f". {counts.get('fulfilled', 0)} fulfilled all-time"
             + _delta(counts.get("fulfilled", 0), prev.get("fulfilled")) + ".",
        items=items,
    ))

    # --- yesterday's activity ---------------------------------------------------------------------
    entries = awards.get("entries", [])
    hours = sum(float(e.get("hours") or 0) for e in entries)
    cards.append(Card(
        section=ctx.section, kind="brief", priority=3,
        title="Yesterday on Phantom",
        body=(f"{_n(proj.get('project.created', 0), proj_cap)} projects started and "
              f"{proj.get('project.deleted', 0)} deleted. {_n(len(entries), bool(awards.get('more')))} "
              f"award{'s' * (len(entries) != 1)} totalling {hours:g} hour{'s' * (hours != 1)}, and "
              f"{subs.get('submission.withdrawn', 0)} ships withdrawn."),
    ))

    # --- trend ---------------------------------------------------------------------------------------
    if chart_days:
        span = [history[d]["review"] for d in sorted(history)
                if d >= (ctx.now.date() - timedelta(days=chart_days - 1)).isoformat() and "review" in history[d]]
        if len(span) >= 3:
            img, _ = queue_chart(history, ctx.now.date(), chart_days)
            first = span[0]
            change = len(review) - first
            body = (f"{'Up' if change > 0 else 'Down'} {abs(change)} over {chart_days} days." if change
                    else f"Unchanged over {chart_days} days.")
            cards.append(Card(section=ctx.section, priority=3, title="The queue over time", body=body,
                              image=ctx.images.save(img)))
    return cards
