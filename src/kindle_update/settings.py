"""Read/write config.yaml (comment-preserving), .env values, and section files for the web UI."""

from __future__ import annotations

import os
import re
import shutil
from io import StringIO
from pathlib import Path
from typing import Any

import yaml
from dotenv import dotenv_values, set_key
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

ENV_REF = re.compile(r"\$\{([A-Za-z0-9_]+)(?::-([^}]*))?\}")
SECRET_RE = re.compile(r"KEY|TOKEN|PASSWORD|SECRET", re.I)
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def is_secret(var: str) -> bool:
    return bool(SECRET_RE.search(var))


class SettingsStore:
    def __init__(self, root: Path, config_path: Path):
        self.root = root
        self.config_path = config_path
        self.env_path = root / ".env"
        self.sections_dir = root / "sections"
        self._yaml = YAML()
        self._yaml.preserve_quotes = True
        self._yaml.width = 120

    # --- config.yaml ----------------------------------------------------------------

    def _load_doc(self) -> CommentedMap:
        if not self.config_path.exists():
            shutil.copy(self.root / "config.example.yaml", self.config_path)
        return self._yaml.load(self.config_path.read_text()) or CommentedMap()

    def read(self) -> dict[str, Any]:
        """Raw (unexpanded) config + every ${VAR} it references, with secrets masked."""
        raw = yaml.safe_load(self.config_path.read_text() if self.config_path.exists()
                             else (self.root / "config.example.yaml").read_text()) or {}
        return {"config": raw, "env": self._env_info(raw), "version": self.version()}

    def version(self) -> str:
        """Changes whenever config.yaml changes on disk (used to refuse stale saves)."""
        return str(self.config_path.stat().st_mtime_ns) if self.config_path.exists() else "0"

    def write(self, config: dict[str, Any] | None, env: dict[str, str] | None) -> None:
        if config is not None:
            doc = self._load_doc()
            _merge(doc, config)
            buf = StringIO()
            self._yaml.dump(doc, buf)
            self.config_path.write_text(buf.getvalue())
        for var, value in (env or {}).items():
            if not re.fullmatch(r"[A-Za-z0-9_]+", var):
                continue
            if not self.env_path.exists():
                self.env_path.touch(mode=0o600)
            set_key(str(self.env_path), var, value, quote_mode="never")
            os.environ[var] = value

    def _env_info(self, raw: Any) -> dict[str, dict[str, Any]]:
        file_vals = dotenv_values(self.env_path) if self.env_path.exists() else {}
        refs: dict[str, str | None] = {}

        def walk(v: Any) -> None:
            if isinstance(v, str):
                for m in ENV_REF.finditer(v):
                    refs.setdefault(m.group(1), m.group(2))
            elif isinstance(v, dict):
                for x in v.values():
                    walk(x)
            elif isinstance(v, list):
                for x in v:
                    walk(x)

        walk(raw)
        info = {}
        for var, default in refs.items():
            value = os.environ.get(var) or file_vals.get(var) or ""
            secret = is_secret(var)
            info[var] = {
                "set": bool(value),
                "secret": secret,
                "value": "" if secret else value,
                "hint": (value[:3] + "…" + value[-4:]) if secret and len(value) > 10 else "",
                "default": default,
                "source": "env" if var in os.environ and var not in file_vals else ".env",
            }
        return info

    # --- sections -------------------------------------------------------------------

    def list_sections(self) -> list[dict[str, Any]]:
        out = []
        for p in sorted(self.sections_dir.glob("*.md")):
            if p.name.startswith(("_", ".")):
                continue
            meta, body = _split(p.read_text())
            options = meta.pop("options", None)
            out.append({"slug": p.stem, "meta": meta, "prompt": body, "options": options or {},
                        "options_yaml": yaml.safe_dump(options, sort_keys=False, allow_unicode=True) if options else ""})
        return sorted(out, key=lambda s: (int(s["meta"].get("order", 50)), s["slug"]))

    def save_section(self, slug: str, meta: dict[str, Any], prompt: str, rename_from: str | None = None,
                     options_yaml: str | None = None, options: dict[str, Any] | None = None) -> None:
        if not SLUG_RE.match(slug):
            raise ValueError("Section file name must be lowercase letters, digits, - or _")
        meta = {k: v for k, v in meta.items() if v not in (None, "", []) and k != "options"}
        if options is not None:
            if options:
                meta["options"] = options
        elif options_yaml and options_yaml.strip():
            try:
                options = yaml.safe_load(options_yaml)
            except yaml.YAMLError as e:
                raise ValueError(f"Options are not valid YAML: {e}") from e
            if not isinstance(options, dict):
                raise ValueError("Options must be a YAML mapping (key: value lines).")
            meta["options"] = options
        text = "---\n" + yaml.safe_dump(meta, sort_keys=False, allow_unicode=True) + "---\n" + prompt.strip() + "\n"
        (self.sections_dir / f"{slug}.md").write_text(text)
        if rename_from and rename_from != slug:
            old = self.sections_dir / f"{rename_from}.md"
            if old.exists():
                old.unlink()

    def save_pages(self, pages: list[dict[str, Any]]) -> list[dict[str, str]]:
        """Write sections/pages.yaml. Sections on a page that no longer exists move to the first page."""
        clean, seen = [], set()
        for p in pages:
            pid = re.sub(r"[^a-z0-9-]", "-", str(p.get("id", "")).lower()).strip("-")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            clean.append({"id": pid, "title": str(p.get("title") or pid).strip(),
                          **({"model": str(p["model"])} if p.get("model") else {})})
        if not clean:
            raise ValueError("The paper needs at least one page.")
        text = "# The paper's pages, in reading order. Each section picks one with `page: <id>`.\n"
        (self.sections_dir / "pages.yaml").write_text(text + yaml.safe_dump(clean, sort_keys=False, allow_unicode=True))
        for s in self.list_sections():
            if s["meta"].get("page") not in seen:
                meta = {**s["meta"], "page": clean[0]["id"]}
                self.save_section(s["slug"], meta, s["prompt"], None, s["options_yaml"])
        return clean

    def delete_section(self, slug: str) -> None:
        if not SLUG_RE.match(slug):
            raise ValueError("bad slug")
        p = self.sections_dir / f"{slug}.md"
        if p.exists():
            p.unlink()


def _split(text: str) -> tuple[dict[str, Any], str]:
    if text.startswith("---"):
        _, fm, body = text.split("---", 2)
        return yaml.safe_load(fm) or {}, body.strip()
    return {}, text.strip()


def _merge(doc: Any, new: Any) -> Any:
    """Recursively apply `new` onto a ruamel doc so untouched keys keep their comments."""
    if isinstance(doc, CommentedMap) and isinstance(new, dict):
        for k in [k for k in doc if k not in new]:
            del doc[k]
        for k, v in new.items():
            if k in doc and isinstance(doc[k], (CommentedMap, CommentedSeq)) and isinstance(v, (dict, list)):
                doc[k] = _merge(doc[k], v)
            elif doc.get(k) != v:
                doc[k] = v
        return doc
    if isinstance(doc, CommentedSeq) and isinstance(new, list):
        if list(doc) == new:
            return doc
        seq = CommentedSeq(new)
        if doc.fa.flow_style():
            seq.fa.set_flow_style()
        return seq
    return new
