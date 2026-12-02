"""Push alerts through ntfy (https://ntfy.sh or a self-hosted server).

Settings (all optional; nothing is sent until a URL is set):

  alerts:
    ntfy:
      url: ${NTFY_URL}          # the topic URL, e.g. https://ntfy.sh/my-paper-8c1f
      token: ${NTFY_TOKEN}      # for protected topics (Bearer token)
      on_failure: true          # a build or another job failed
      on_source_offline: true   # an MCP server was unreachable during a build
      on_model_failover: true   # a model failed and a backup model answered
      on_ready: true            # "paper is ready" with the headline

Repeated alerts about the same thing are held back (see `dedupe_hours`), so a dead server doesn't page you all day.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

TOGGLES = {
    "failure": "on_failure",
    "source_offline": "on_source_offline",
    "model_failover": "on_model_failover",
    "ready": "on_ready",
}
_recent: dict[str, float] = {}  # dedupe key -> last sent (per process)
_background: set[asyncio.Task[Any]] = set()


def ntfy_settings(cfg: dict[str, Any]) -> dict[str, Any]:
    return ((cfg.get("alerts") or {}).get("ntfy") or {}) if isinstance(cfg.get("alerts"), dict) else {}


def enabled(cfg: dict[str, Any], kind: str) -> bool:
    s = ntfy_settings(cfg)
    url = str(s.get("url") or "").strip()
    return url.startswith(("http://", "https://")) and s.get(TOGGLES.get(kind, ""), True) is not False


async def send(cfg: dict[str, Any], title: str, message: str, *, kind: str = "test", priority: int = 3,
               tags: list[str] | None = None, click: str | None = None, dedupe: str | None = None,
               dedupe_hours: float = 6) -> dict[str, Any]:
    """Post one notification. Returns {"sent": bool, ...}; never raises."""
    if kind != "test" and not enabled(cfg, kind):
        return {"sent": False, "reason": "off"}
    s = ntfy_settings(cfg)
    url = str(s.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return {"sent": False, "reason": "no ntfy URL set (alerts.ntfy.url)"}
    if dedupe:
        last = _recent.get(dedupe, 0)
        if time.time() - last < dedupe_hours * 3600:
            return {"sent": False, "reason": "already sent recently"}
    headers = {"Title": _header(title), "Priority": str(priority)}
    if tags:
        headers["Tags"] = ",".join(tags)
    if click:
        headers["Click"] = click
    if s.get("token"):
        headers["Authorization"] = f"Bearer {s['token']}"
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            r = await http.post(url, content=message.encode(), headers=headers)
        if r.status_code >= 400:
            return {"sent": False, "reason": f"ntfy answered HTTP {r.status_code}: {r.text[:200]}"}
    except httpx.HTTPError as e:
        return {"sent": False, "reason": f"{type(e).__name__}: {e}"}
    if dedupe:
        _recent[dedupe] = time.time()
    return {"sent": True}


def fire(cfg: dict[str, Any] | None, title: str, message: str, **kw: Any) -> None:
    """send() in the background from sync or async code; does nothing without a running loop."""
    if not cfg:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(send(cfg, title, message, **kw))
    _background.add(task)
    task.add_done_callback(_background.discard)


def _header(text: str) -> str:
    """HTTP headers must be latin-1; ntfy accepts plain text titles."""
    return text.encode("latin-1", "replace").decode("latin-1")[:200]


# --- the alerts the app sends ------------------------------------------------------------------------------


def _paper_url(cfg: dict[str, Any]) -> str | None:
    base = str((cfg.get("paper") or {}).get("base_url") or "").rstrip("/")
    return base + "/" if base.startswith("http") else None


async def job_failed(cfg: dict[str, Any], job: str, error: str) -> dict[str, Any]:
    return await send(cfg, f"Paper: {job} failed", error[:600] or "Unknown error", kind="failure", priority=4,
                      tags=["warning"], dedupe=f"failure:{job}:{error[:80]}", dedupe_hours=1)


async def paper_ready(cfg: dict[str, Any], headline: str, date: str) -> dict[str, Any]:
    title = (cfg.get("paper") or {}).get("title", "The Daily Brief")
    return await send(cfg, f"{title} is ready", headline or date, kind="ready", priority=2, tags=["newspaper"],
                      click=_paper_url(cfg))


async def sources_offline(cfg: dict[str, Any], notes: list[str]) -> list[dict[str, Any]]:
    """One alert per server reported unavailable in an edition's notes (at most once a day each)."""
    out = []
    for n in notes:
        if n.startswith("MCP server '") and "unavailable" in n:
            server = n.split("'")[1]
            out.append(await send(cfg, f"Source offline: {server}", n[:600], kind="source_offline", priority=3,
                                  tags=["electric_plug"], dedupe=f"offline:{server}", dedupe_hours=20))
    return out


def model_failover(cfg: dict[str, Any] | None, event: dict[str, Any]) -> None:
    """Called by agent.chat() when a backup model answered."""
    failed = ", ".join(f"{m} ({why})" for m, why in event.get("failed", []))
    fire(cfg, "Model failover", f"{failed} failed; {event.get('answered')} answered"
         + (f" ({event['role']})" if event.get("role") else "") + ".", kind="model_failover", priority=3,
         tags=["arrows_counterclockwise"], dedupe=f"failover:{event.get('requested')}", dedupe_hours=6)
