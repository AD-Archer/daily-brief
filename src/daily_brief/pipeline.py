"""build → save → render → (send). Shared by the CLI and the web UI."""

from __future__ import annotations

from typing import Any, Callable

from . import alerts, fallback
from .editor import Newsroom
from .models import Edition
from .render import load_edition, paths, render_edition, save_edition


async def build_edition(cfg: dict[str, Any], only: list[str] | None = None, send: bool = False,
                        log: Callable[[str], None] = print, fresh: bool = False) -> Edition:
    """Build, save and render today's edition; alerts (ntfy) on failure, offline sources and when it's ready."""
    failovers: list[str] = []

    def on_failover(ev: dict[str, Any]) -> None:  # model calls outside a section agent (the front page)
        msg = f"model {fallback.describe(ev)}" + (f" [{ev['role']}]" if ev.get("role") else "")
        log(msg)
        failovers.append(f"Front page: {msg}" if ev.get("role") == "editor" else msg)

    token = fallback.sink.set(on_failover)
    try:
        ed = await _build(cfg, only, send, log, failovers, fresh)
    except (Exception, SystemExit) as e:
        await alerts.job_failed(cfg, "sections" if only else "build", str(e) or type(e).__name__)
        raise
    finally:
        fallback.sink.reset(token)
    await alerts.sources_offline(cfg, ed.notes)
    if not only:
        await alerts.paper_ready(cfg, ed.headline, ed.date)
    return ed


async def _build(cfg: dict[str, Any], only: list[str] | None, send: bool, log: Callable[[str], None],
                 failovers: list[str], fresh: bool = False) -> Edition:
    previous = None
    if only:
        try:
            previous = load_edition(cfg)
        except SystemExit:
            previous = None
    ed = await Newsroom(cfg, log=log).build(only, previous, fresh=fresh)
    if not any(c.kind != "lead" for c in ed.cards):
        for n in ed.notes:
            log(f"note: {n}")
        raise RuntimeError("Every section came back empty or failed, so the previous edition was kept. See notes above.")
    ed.notes = list(dict.fromkeys(ed.notes + failovers))
    save_edition(cfg, ed)
    out = render_edition(cfg, ed)
    log(f"Rendered “{ed.headline}” → {out['epub'].name}")
    for n in ed.notes:
        log(f"note: {n}")
    if send:
        send_latest(cfg, ed.id)
        log("Sent to Kindle.")
    return ed


def send_latest(cfg: dict[str, Any], date: str | None = None) -> str:
    from .deliver import send_to_kindle

    ed = load_edition(cfg, date)
    _, out = paths(cfg)
    label = ed.date + (f" (Edition {ed.version})" if ed.version > 1 else "")
    send_to_kindle(cfg, out / "editions" / f"{ed.id}.epub", f"{ed.title} {label}")
    return ed.id
