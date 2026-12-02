"""Edition → a printable PDF (output/editions/DATE.pdf), for paper or a reMarkable.

Settings: `paper.pdf: letter | a5 | off` (default letter). Rendered by WeasyPrint, which needs Pango at runtime
(Debian: `libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0`; macOS: `brew install pango`). Without it, a
local Chrome or Chromium is used if one is installed; failing both, the PDF is skipped with a warning and the
rest of the edition is unaffected.
"""

from __future__ import annotations

import contextlib
import io
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from jinja2 import Environment

from .models import Edition

log = logging.getLogger(__name__)
FONTS = Path(__file__).parent / "fonts"
SIZES = ("letter", "a5")
_OFF = {"off", "false", "no", "none", "0", ""}
_CHROMES = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium")


def pdf_size(cfg: dict[str, Any]) -> str:
    """"letter", "a5" or "off". YAML reads a bare `off` as False, so that counts as off too."""
    value = (cfg.get("paper") or {}).get("pdf", "letter")
    if value is False or value is None:
        return "off"
    value = str(value).strip().lower()
    if value in _OFF:
        return "off"
    return value if value in SIZES else "letter"


def css_string(s: str) -> str:
    """A CSS string literal for @page content (the paper's name, the date)."""
    s = str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("<", "")
    return f'"{s}"'


def write_pdf(cfg: dict[str, Any], env: Environment, ed: Edition, ctx: dict[str, Any], path: Path) -> Path | None:
    size = pdf_size(cfg)
    if size == "off":
        path.unlink(missing_ok=True)  # a stale PDF would still be linked from the feeds
        return None
    html = env.get_template("print.html").render(**ctx, size=size, fonts=FONTS.as_uri())
    try:
        _weasyprint(html, path.parent, path)
        return path
    except (ImportError, OSError) as e:  # WeasyPrint or its Pango libraries are missing
        chrome = _find_chrome()
        if not chrome:
            log.warning("PDF skipped: WeasyPrint can't run here (%s). Install Pango, or set paper.pdf: off.", e)
            path.unlink(missing_ok=True)
            return None
        try:
            _chrome(chrome, html, path)
            return path
        except Exception as e2:  # noqa: BLE001 - the PDF never breaks the edition
            log.warning("PDF skipped: %s", e2)
    except Exception as e:  # noqa: BLE001
        log.warning("PDF skipped: %s: %s", type(e).__name__, e)
    path.unlink(missing_ok=True)
    return None


def _weasyprint(html: str, base: Path, path: Path) -> None:
    # Imported late: loading it needs Pango. Without it, WeasyPrint prints a long help text on stdout;
    # the caller's warning says the same in one line.
    with contextlib.redirect_stdout(io.StringIO()):
        from weasyprint import HTML

    tmp = path.with_suffix(".pdf.tmp")
    HTML(string=html, base_url=str(base) + "/").write_pdf(str(tmp))
    tmp.replace(path)


def _find_chrome() -> str | None:
    if os.environ.get("CHROME_BIN"):
        return os.environ["CHROME_BIN"]
    for name in _CHROMES:
        found = shutil.which(name) or (name if os.path.isabs(name) and os.path.exists(name) else None)
        if found:
            return found
    return None


def _chrome(chrome: str, html: str, path: Path) -> None:
    """Fallback for machines without Pango (a Mac without Homebrew's pango): headless Chrome prints the same
    HTML. Running headers, page numbers and page sizes follow the same @page rules."""
    path = path.resolve()
    src = path.parent / f".{path.stem}.print.html"  # next to the images, so relative paths resolve
    tmp = path.with_suffix(".pdf.tmp")
    src.write_text(html)
    try:
        subprocess.run([chrome, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                        f"--print-to-pdf={tmp}", src.as_uri()],
                       check=True, capture_output=True, timeout=120)
        if not tmp.exists() or tmp.stat().st_size == 0:
            raise RuntimeError("Chrome produced no PDF")
        tmp.replace(path)
    finally:
        src.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)
