"""Section health: what each section did over the last few builds, from the store's section_runs.

Statuses per run: ok (printed cards), empty (ran, nothing to print), failed, skipped (days/when said no),
reused (unchanged since the last run, so its cards were reprinted without calling the model).
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from typing import Any

from .store import Store

SLOW_SECONDS = 120


def summarize(runs: list[dict[str, Any]], slow_seconds: float = SLOW_SECONDS) -> dict[str, Any]:
    """Per-section summary (newest problems first) and a short list of problems in plain words."""
    by_slug: dict[str, list[dict[str, Any]]] = {}
    for r in runs:
        by_slug.setdefault(r["slug"], []).append(r)
    sections, problems = [], []
    for slug, rs in by_slug.items():
        ran = [r for r in rs if r["status"] != "skipped"]
        statuses = Counter(r["status"] for r in rs)
        durations = [float(r.get("duration") or 0) for r in ran if r["status"] != "reused"]
        slow = [r for r in ran if float(r.get("duration") or 0) > slow_seconds]
        sources = Counter()
        for r in rs:
            if r["status"] in ("failed", "empty") and r.get("source"):
                sources.update(s.strip() for s in r["source"].split(",") if s.strip())
            for e in r.get("tool_errors") or []:
                sources[str(e.get("tool", "")).split(".")[0]] += 1
        tokens = sum(int(r.get("prompt_tokens") or 0) + int(r.get("completion_tokens") or 0) for r in rs)
        last = rs[-1]
        failures = [{"date": r["date"], "reason": r.get("reason", ""), "source": r.get("source", "")}
                    for r in rs if r["status"] == "failed"]
        tool_errors = [{"date": r["date"], **e} for r in rs for e in (r.get("tool_errors") or [])]
        title = last.get("title") or slug
        sections.append({
            "slug": slug, "title": title, "kind": last.get("kind", ""),
            "runs": len(rs), "statuses": dict(statuses),
            "last": {k: last.get(k) for k in ("date", "status", "reason", "source", "cards", "duration", "model")},
            "avg_seconds": round(sum(durations) / len(durations), 1) if durations else None,
            "max_seconds": round(max(durations), 1) if durations else None,
            "avg_cards": round(sum(int(r.get("cards") or 0) for r in ran) / len(ran), 1) if ran else None,
            "tokens": tokens or None,
            "slow_runs": len(slow),
            "failures": failures[-5:],
            "tool_errors": tool_errors[-5:],
            "sources_at_fault": dict(sources.most_common()),
        })
        if statuses.get("failed"):
            culprit = f" (source: {failures[-1]['source']})" if failures[-1]["source"] else ""
            problems.append(f"{title} failed {statuses['failed']} of {len(rs)} runs; last: "
                            f"{failures[-1]['reason'][:140]}{culprit}")
        if statuses.get("empty") and statuses["empty"] >= max(2, len(ran) // 2):
            problems.append(f"{title} came back empty in {statuses['empty']} of {len(ran)} runs")
        if slow:
            problems.append(f"{title} was slow in {len(slow)} runs (up to {max(durations):.0f}s)")
        if tool_errors:
            src = ", ".join(sorted({e["tool"] for e in tool_errors}))
            problems.append(f"{title}: {len(tool_errors)} tool errors ({src})")
    order = {"failed": 0, "empty": 1}
    sections.sort(key=lambda s: (order.get(s["last"]["status"], 2), -len(s["failures"]), s["slug"]))
    return {"sections": sections, "problems": problems}


def section_health(store: Store, days: int = 7, today: date | None = None,
                   slow_seconds: float = SLOW_SECONDS) -> dict[str, Any]:
    since = ((today or date.today()) - timedelta(days=max(1, days) - 1)).isoformat()
    runs = store.section_runs(since_date=since)
    return {"days": days, "since": since, "builds": len({r["build_id"] for r in runs}),
            "slow_seconds": slow_seconds, **summarize(runs, slow_seconds)}
