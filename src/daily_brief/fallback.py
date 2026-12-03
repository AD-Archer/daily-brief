"""Backup models: which model to try next when one fails, and who hears about it.

Settings (ordered lists of model ids on the same endpoint):

  llm:
    fallbacks:
      reporter: [model-b, model-c]   # per role (reporter, editor, designer, utility)
      default: [model-d]             # tried after the role's own list, for every role

With nothing configured, the reporter and designer roles fall back to models that passed the tool-calling test in
the AI model tab (data/cache/model_tests.json), fastest first, as a last resort.

A model that fails is skipped for a while (`DOWN_SECONDS`), so a build doesn't wait on the same dead model for
every section. `agent.chat()` does the retrying; this module only decides.
"""

from __future__ import annotations

import contextvars
import json
import time
from pathlib import Path
from typing import Any, Callable

import httpx
from openai import APIConnectionError, APIStatusError, APITimeoutError

AUTO_ROLES = ("reporter", "designer", "researcher")
AUTO_MAX = 3
DOWN_SECONDS = {"hard": 15 * 60, "soft": 2 * 60}

_cfg: dict[str, Any] = {}  # the settings last loaded by config.load_config()
_down: dict[str, tuple[float, str]] = {}  # model -> (until, reason)
# Where failovers outside run_agent go during a build (pipeline sets it): a callable taking the event.
sink: contextvars.ContextVar[Callable[[dict[str, Any]], None] | None] = contextvars.ContextVar("failover_sink",
                                                                                               default=None)


def configure(cfg: dict[str, Any]) -> None:
    global _cfg
    _cfg = cfg


def _list(v: Any) -> list[str]:
    if isinstance(v, str):
        return [x.strip() for x in v.split(",") if x.strip()]
    return [str(x).strip() for x in (v or []) if str(x).strip()]


def tested_models(project_root: str | Path | None, needs_tools: bool = True) -> list[str]:
    """Models that passed the AI-model-tab test (tool calling, when needed), fastest first."""
    if not project_root:
        return []
    try:
        tests = json.loads((Path(project_root) / "data" / "cache" / "model_tests.json").read_text())
    except (OSError, json.JSONDecodeError):
        return []
    ok = [(t.get("latency_ms") or 1e9, m) for m, t in tests.items()
          if isinstance(t, dict) and t.get("ok") and (t.get("tool_calling") or not needs_tools)]
    return [m for _, m in sorted(ok)]


def fallback_models(cfg: dict[str, Any], role: str | None, primary: str, needs_tools: bool = True) -> list[str]:
    """The backups for a role, in order, without the primary model."""
    fb = (cfg.get("llm") or {}).get("fallbacks") or {}
    if isinstance(fb, (list, str)):
        fb = {"default": fb}
    chain = (_list(fb.get(role)) if role else []) + _list(fb.get("default"))
    if not chain and (role in AUTO_ROLES):
        chain = tested_models(cfg.get("_root"), needs_tools)[:AUTO_MAX + 1]
    return [m for m in dict.fromkeys(chain) if m != primary]


def candidates(primary: str, role: str | None, needs_tools: bool = False) -> list[str]:
    return [primary, *fallback_models(_cfg, role, primary, needs_tools)]


def failover_reason(e: BaseException) -> str | None:
    """A short reason if another model might succeed where this one failed, else None (e.g. a bad API key)."""
    text = str(e).lower()
    if isinstance(e, APITimeoutError) or isinstance(e, (TimeoutError, httpx.TimeoutException)):
        return "timed out"
    if isinstance(e, APIConnectionError):
        return "connection failed"
    if isinstance(e, APIStatusError):
        code = e.status_code
        if code == 429:
            return "HTTP 429 rate limited"
        if code == 402:
            return "HTTP 402 out of credits"
        if code >= 500:
            return f"HTTP {code} server error"
        if code in (404, 400, 403, 422) and _tools_refused(text):
            return "no tool calling"
        if code == 404 or (code == 400 and _unknown_model(text)):
            return "model not found"
        if code == 408:
            return "timed out"
    return None


def _tools_refused(text: str) -> bool:
    return "tool" in text and any(w in text for w in ("not support", "unsupported", "no endpoints", "does not support",
                                                       "not available", "not enabled"))


def _unknown_model(text: str) -> bool:
    return "model" in text and any(w in text for w in ("not found", "does not exist", "unknown model", "invalid model",
                                                       "not a valid model", "no such model"))


def mark_down(model: str, reason: str, e: BaseException | None = None) -> None:
    hard = reason in ("model not found", "no tool calling", "HTTP 402 out of credits")
    _down[model] = (time.time() + DOWN_SECONDS["hard" if hard else "soft"], reason)


def down_reason(model: str) -> str | None:
    until, why = _down.get(model, (0.0, ""))
    if until > time.time():
        return why
    _down.pop(model, None)
    return None


def reset() -> None:
    _down.clear()


def describe(ev: dict[str, Any], short: bool = False) -> str:
    """'gpt-x failed (HTTP 429 rate limited); answered by gemini-y'."""
    failed = ev.get("failed") or []
    first_why = failed[0][1] if failed else "failed"
    others = [m for m, _ in failed[1:]]
    tail = f"answered by {ev.get('answered')}" + (f" (after {', '.join(others)} also failed)" if others else "")
    if short:
        return f"{first_why}; {tail}"
    return f"{ev.get('requested')} failed ({first_why}); {tail}"


def report(ev: dict[str, Any], on_failover: Callable[[dict[str, Any]], None] | None = None) -> None:
    """Tell the caller (or the current build) and the alerts that a backup model answered."""
    target = on_failover or sink.get()
    if target:
        try:
            target(ev)
        except Exception:  # noqa: BLE001 - reporting must never break a call that succeeded
            pass
    else:
        print(f"[models] {describe(ev)}" + (f" [{ev['role']}]" if ev.get("role") else ""), flush=True)
    from .alerts import model_failover

    model_failover(_cfg, ev)
