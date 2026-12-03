"""Load the settings (from data/paper.db, + .env), expanding ${VAR} and ${VAR:-default}.

`config.yaml` is only read once, as the first-run import into the database; its folder is the project root.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

_ENV_RE = re.compile(r"\$\{([A-Za-z0-9_]+)(?::-([^}]*))?\}")


def _expand(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV_RE.sub(lambda m: os.environ.get(m.group(1)) or (m.group(2) or ""), value)
    if isinstance(value, list):
        return [_expand(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    return value


def _github_token_fallback() -> None:
    """Reuse the GitHub CLI login if GITHUB_TOKEN isn't set."""
    if os.environ.get("GITHUB_TOKEN") or not shutil.which("gh"):
        return
    try:
        tok = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=5).stdout.strip()
        if tok:
            os.environ["GITHUB_TOKEN"] = tok
    except Exception:
        pass


def load_config(path: str | Path = "config.yaml") -> dict[str, Any]:
    from .store import open_store

    path = Path(path).resolve()
    root = path.parent
    load_dotenv(root / ".env", override=True)  # .env is the source of truth (the settings UI edits it)
    _github_token_fallback()
    text = open_store(root, config_file=path).config_text() or ""
    cfg = _expand(yaml.safe_load(text) or {})
    cfg["_root"] = str(root)
    from .fallback import configure

    configure(cfg)  # agent.chat() picks backup models from the latest settings
    return cfg


ROLES = {
    "reporter": "Writes AI sections (unless a page or section picks its own)",
    "editor": "Writes the front page: headline and 'Today at a glance'",
    "designer": "The section designer (Design / Edit with AI)",
    "utility": "Small jobs: history commit messages, feed picks and summaries, the travel scan",
    "researcher": "The research bot: overnight tasks that find leads (sponsors, venues, catering, donors)",
}


def role_model(cfg: dict[str, Any], role: str) -> str | None:
    """The model for a job: llm.roles.<role>, else the default llm.model."""
    llm = cfg.get("llm") or {}
    return ((llm.get("roles") or {}).get(role) or llm.get("model") or None)


def root(cfg: dict[str, Any]) -> Path:
    return Path(cfg["_root"])
