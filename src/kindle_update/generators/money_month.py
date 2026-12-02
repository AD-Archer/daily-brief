"""Monthly money check from the sure finance tools: last month's budget, a subscriptions audit and anything unusual.
No AI. Run it on the 1st (`when: {day_of_month: [1]}`).

Amounts are rounded to whole dollars and account numbers never printed (digit runs in names are masked).
"""

from __future__ import annotations

import asyncio
import re
from datetime import date, timedelta
from typing import Any

from .. import charts
from ..models import Card
from . import GeneratorContext
from .week import money

NAME = "money_month"
DESCRIPTION = "First of the month: last month's budget result with a spend-vs-budget chart, a subscriptions audit and unusual items. No AI."
DEFAULT_OPTIONS: dict[str, Any] = {
    "server": "homeserver",
    "chart_categories": 8,  # most categories in the chart
    "insight_types": ["spending_anomaly", "cash_flow_warning", "savings_rate_change", "bank_fees",
                      "subscription_audit", "budget_at_risk", "bill_not_covered", "loan_payment_change",
                      "net_worth_milestone"],
}
OPTIONS_SCHEMA = [
    {"key": "server", "label": "MCP server with the sure tools", "type": "server"},
    {"key": "chart_categories", "label": "Categories in the chart", "type": "number", "min": 3, "max": 15},
    {"key": "insight_types", "label": "Kinds of insights to print", "type": "tags"},
]
_MONEY = re.compile(r"-?\$-?[\d,]+(?:\.\d+)?")
_ACCOUNT = re.compile(r"(?:[*xX#]|\.{2,3}|\bending in )\s?\d{4,}\b|(?<![\d$.,\-])\d{6,}(?![\d,.\-])")


def dollars(v: float) -> str:
    return f"-${abs(v):,.0f}" if v < 0 else f"${v:,.0f}"


def tidy(text: str) -> str:
    """Round every $ amount to whole dollars and mask long digit runs (account numbers)."""
    text = _MONEY.sub(lambda m: dollars(money(m.group(0).replace("$-", "-$"))), str(text or ""))
    return _ACCOUNT.sub("", text).replace("  ", " ").replace(" )", ")").strip()


def _day(iso: Any) -> str:
    try:
        d = date.fromisoformat(str(iso)[:10])
    except ValueError:
        return str(iso or "")
    return f"{d:%b} {d.day}"


def last_month(today: date) -> date:
    return (today.replace(day=1) - timedelta(days=1)).replace(day=1)


def budget_rows(cats: list[dict[str, Any]]) -> list[tuple[str, float, float | None]]:
    """(name, spent, budget or None when unbudgeted) for categories with any activity, excluding income."""
    rows = []
    for c in cats:
        if str(c.get("name", "")).lower() in ("income", "transfers & debt payments"):
            continue
        spent, budget = money(c.get("actual")), money(c.get("budgeted"))
        if spent <= 0 and budget <= 0:
            continue
        rows.append((str(c.get("name")), spent, budget if budget > 0 else None))
    rows.sort(key=lambda r: -max(r[1], r[2] or 0))
    return rows


async def build(ctx: GeneratorContext) -> list[Card]:
    opts = {**DEFAULT_OPTIONS, **(ctx.options or {})}
    month = last_month(ctx.now.date())
    label = f"{month:%B}"
    results = await asyncio.gather(
        ctx.tool("sure_get_budget", {"month": f"{month:%Y-%m}"}),
        ctx.tool("sure_get_bill_audit", {"lookback_months": 2}),
        ctx.tool("sure_get_bills", {}),
        ctx.tool("sure_get_insights", {"limit": 20}),
        return_exceptions=True)
    budget, audit, bills, insights = [None if isinstance(r, BaseException) else r for r in results]
    for name, r in zip(("budget", "bill audit", "bills", "insights"), results):
        if isinstance(r, BaseException):
            ctx.notes.append(f"Monthly money check: {name} unavailable ({r})")
    cards: list[Card] = []

    # --- last month's budget -------------------------------------------------------------------------
    m = next(iter((budget or {}).get("months") or []), None)
    if m and m.get("initialized", True):
        t, inc = m.get("totals") or {}, m.get("income") or {}
        spent, planned = money(t.get("actual_spending")), money(t.get("budgeted_spending"))
        earned, expected = money(inc.get("actual_income")), money(inc.get("expected_income"))
        verdict = (f"{dollars(spent - planned)} over budget" if spent > planned + 0.5
                   else f"{dollars(planned - spent)} under budget")
        rows = budget_rows(m.get("categories") or [])
        over = [(n, s - b) for n, s, b in rows if b and s > b + 0.5]
        unbudgeted = [(n, s) for n, s, b in rows if b is None and s >= 1]
        items = [f"**{n}**: {dollars(o)} over" for n, o in sorted(over, key=lambda x: -x[1])[:4]]
        items += [f"{n}: {dollars(s)} with no budget" for n, s in unbudgeted[:2]]
        body = (f"Spent {dollars(spent)} of {dollars(planned)} budgeted, {verdict}. "
                f"Income {dollars(earned)} against {dollars(expected)} expected; "
                f"{'saved' if earned >= spent else 'short'} {dollars(abs(earned - spent))} on the month.")
        card = Card(section=ctx.section, kind="stat", priority=1, title=f"{label}: {verdict}", body=body, items=items)
        cards.append(card)
        if rows:
            top = rows[: int(opts["chart_categories"])]
            img = charts.hbar_chart(top, title=f"{label}: spent vs budget",
                                    legend="Tick: budget. Hatched: over budget. Dark: no budget set.")
            cards.append(Card(section=ctx.section, priority=2, title=f"Where {label}'s money went",
                              body=f"The {len(top)} biggest categories.", image=ctx.images.save(img)))
    elif m:
        cards.append(Card(section=ctx.section, kind="brief", priority=2, title=f"No budget was set for {label}",
                          body="Set one up in sure to get a month-end comparison."))

    # --- subscriptions audit -----------------------------------------------------------------------
    items: list[str] = []
    if audit:
        def sec(key: str) -> list[dict[str, Any]]:
            return (audit.get(key) or {}).get("items") or []

        for x in sec("price_changes"):
            items.append(tidy(f"**{x.get('name', 'A bill')}** changed price: {x.get('previous_amount', '?')} to "
                              f"{x.get('amount', x.get('new_amount', '?'))}"))
        for x in sec("upcoming_trials"):
            items.append(tidy(f"**{x.get('name', 'A trial')}** converts to paid {x.get('converts_on', x.get('date', 'soon'))}"
                              + (f" at {x['amount']}" if x.get("amount") else "")))
        for x in sec("possible_duplicates"):
            items.append(tidy(f"Possible duplicate: {x.get('name', 'a bill')} ({x.get('amount', '')})"))
        for x in sec("long_overdue"):
            items.append(tidy(f"Overdue a full cycle: {x.get('name', 'a bill')} ({x.get('amount', '')})"))
        for x in sec("dormant"):
            items.append(tidy(f"Paused but still owing: {x.get('name', 'a bill')}"))
        for x in sec("upcoming_renewals"):
            items.append(tidy(f"Renews soon: {x.get('name', 'a bill')} ({x.get('amount', '')})"))
        undeclared = sec("undeclared_candidates")
        if undeclared:
            big = max(undeclared, key=lambda x: money(x.get("average_amount")))
            items.append(tidy(f"{len(undeclared)} repeating charge{'s' * (len(undeclared) != 1)} not set up as bills "
                              f"(largest about {big.get('average_amount')}, last seen {_day(big.get('last_seen'))})"))
        waiting = sec("awaiting_confirmation")
        if waiting:
            items.append(tidy(f"{len(waiting)} detected bill{'s' * (len(waiting) != 1)} waiting for you to confirm: "
                              + ", ".join(str(x.get("name")) for x in waiting[:3])))
    active = [b for b in (bills or {}).get("bills") or [] if b.get("status", "active") == "active"
              and b.get("bill_type") not in ("income", "transfer")]
    monthly = sum(money(b.get("monthly_equivalent") or b.get("amount")) for b in active)
    subs = [b for b in active if b.get("bill_type") == "subscription"]
    if active or items:
        body = (f"{len(active)} active bill{'s' * (len(active) != 1)}, about {dollars(monthly)} a month"
                + (f", {len(subs)} of them subscriptions ({dollars(sum(money(b.get('monthly_equivalent')) for b in subs))})"
                   if subs else "") + ".") if active else ""
        if not items:
            body += " No price changes, trials, duplicates or overdue bills."
        cards.append(Card(section=ctx.section, priority=2, title="Bills and subscriptions check", body=body.strip(),
                          items=items[:8]))

    # --- unusual -------------------------------------------------------------------------------------------
    wanted = set(opts.get("insight_types") or [])
    found = [i for i in (insights or {}).get("insights") or [] if not wanted or i.get("type") in wanted]
    order = {"high": 0, "medium": 1, "low": 2}
    found.sort(key=lambda i: order.get(str(i.get("priority")), 3))
    if found:
        cards.append(Card(section=ctx.section, priority=2, title="Worth a look",
                          items=[tidy(f"**{i.get('title', '')}.** {i.get('body', '')}") for i in found[:5]]))
    return cards
