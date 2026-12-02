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
                                                      "reuse_if_unchanged", "reuse_ignore")}
    return digest({"meta": meta, "brief": brief.strip(), "model": model, **(extra or {})})


# Keys that change on every call without the data changing (stripped before hashing a JSON result). A section can
# add its own with `reuse_ignore: [key, …]`.
VOLATILE_KEYS = {"generated_at", "generatedAt", "fetched_at", "fetchedAt", "retrieved_at", "server_time",
                 "serverTime", "current_time", "request_id", "requestId", "took", "took_ms", "elapsed", "elapsed_ms",
                 "duration_ms", "cached_at", "response_time"}
_VOLATILE_TEXT = re.compile(r"\b(generated|fetched|retrieved)[ _]at\b[\"']?\s*[:=]\s*[\"']?[\w:.+\- ]+", re.I)


def _strip(data: Any, keys: set[str]) -> Any:
    if isinstance(data, dict):
        return {k: _strip(v, keys) for k, v in data.items() if k not in keys}
    if isinstance(data, list):
        return [_strip(v, keys) for v in data]
    return data


def result_digest(result: str, ignore: list[str] | None = None) -> str:
    """Hash of a tool result with volatile fields (timestamps of the response itself) removed."""
    keys = VOLATILE_KEYS | set(ignore or [])
    try:
        return digest(_strip(json.loads(result), keys))
    except (ValueError, TypeError):
        return digest(_VOLATILE_TEXT.sub("", result))


def record(tool_name: str, args: dict[str, Any], result: str, ignore: list[str] | None = None) -> dict[str, Any]:
    return {"tool": tool_name, "args": args, "hash": result_digest(result, ignore),
            "error": result.startswith("TOOL ERROR")}


def dated_args(calls: list[dict[str, Any]]) -> bool:
    return any(DATE_RE.search(json.dumps(c.get("args") or {})) for c in calls)


async def replay(calls: list[dict[str, Any]], call: Callable[[str, dict[str, Any]], Awaitable[str | None]],
                 ignore: list[str] | None = None) -> tuple[bool, str]:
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
        if result_digest(out, ignore) != c.get("hash"):
            return False, f"{c['tool']} returned new data"
    return True, f"{len(calls)} tool result{'s' if len(calls) != 1 else ''} unchanged"
