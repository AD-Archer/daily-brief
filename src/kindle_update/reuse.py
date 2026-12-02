"""Reuse an AI section's cards when nothing it read has changed (saves the model call).

Each agent run records the tool calls it made (server, tool, args) and a hash of each result. On the next build,
if the section's config hash is unchanged, those same calls are replayed straight through the MCP hub (no LLM);
when every result hashes the same, the previous cards are printed again.

Safety: a run with no tool calls is never reused (nothing to check). Calls whose arguments name a date are not
replayed on a later day, since they would fetch the old day's data and look unchanged.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Awaitable, Callable

DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}")


def digest(data: Any) -> str:
    text = data if isinstance(data, str) else json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def config_hash(meta: dict[str, Any], brief: str, model: str, extra: dict[str, Any] | None = None) -> str:
    """What decides a section's output besides its tools' data: its settings, brief, model and the paper-wide
    instructions (`extra`). Fields that don't affect the writing are left out."""
    meta = {k: v for k, v in meta.items() if k not in ("enabled", "order", "page", "when", "days", "weekdays",
                                                      "reuse_if_unchanged")}
    return digest({"meta": meta, "brief": brief.strip(), "model": model, **(extra or {})})


def record(tool_name: str, args: dict[str, Any], result: str) -> dict[str, Any]:
    return {"tool": tool_name, "args": args, "hash": digest(result), "error": result.startswith("TOOL ERROR")}


def dated_args(calls: list[dict[str, Any]]) -> bool:
    return any(DATE_RE.search(json.dumps(c.get("args") or {})) for c in calls)


async def replay(calls: list[dict[str, Any]], call: Callable[[str, dict[str, Any]], Awaitable[str | None]]
                 ) -> tuple[bool, str]:
    """Re-run recorded calls in order with `call(tool_name, args)` (None = tool gone). Returns (unchanged, reason)."""
    if not calls:
        return False, "the last run made no tool calls"
    for c in calls:
        if c.get("error"):
            return False, f"{c['tool']} failed last time"
        try:
            out = await call(c["tool"], c.get("args") or {})
        except Exception as e:  # noqa: BLE001
            return False, f"{c['tool']} failed on replay ({type(e).__name__})"
        if out is None:
            return False, f"{c['tool']} is no longer available"
        if out.startswith("TOOL ERROR"):
            return False, f"{c['tool']} failed on replay"
        if digest(out) != c.get("hash"):
            return False, f"{c['tool']} returned new data"
    return True, f"{len(calls)} tool result{'s' if len(calls) != 1 else ''} unchanged"
