"""build → save → render → (send). Shared by the CLI and the web UI."""

from __future__ import annotations

from typing import Any, Callable

from .editor import Newsroom
from .models import Edition
from .render import load_edition, paths, render_edition, save_edition


async def build_edition(cfg: dict[str, Any], only: list[str] | None = None, send: bool = False,
                        log: Callable[[str], None] = print, fresh: bool = False) -> Edition:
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
    save_edition(cfg, ed)
    out = render_edition(cfg, ed)
    log(f"Rendered “{ed.headline}” → {out['epub'].name}")
    for n in ed.notes:
        log(f"note: {n}")
    if send:
        send_latest(cfg, ed.date)
        log("Sent to Kindle.")
    return ed


def send_latest(cfg: dict[str, Any], date: str | None = None) -> str:
    from .deliver import send_to_kindle

    ed = load_edition(cfg, date)
    _, out = paths(cfg)
    send_to_kindle(cfg, out / "editions" / f"{ed.date}.epub", f"{ed.title} {ed.date}")
    return ed.date
