"""Read/write the settings (comment-preserving YAML in the store), .env values, and sections for the web UI."""

from __future__ import annotations

import json
import os
import re
from io import StringIO
from pathlib import Path
from typing import Any

import yaml
from dotenv import dotenv_values, set_key
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from .store import StaleWrite, open_store

ENV_REF = re.compile(r"\$\{([A-Za-z0-9_]+)(?::-([^}]*))?\}")
SECRET_RE = re.compile(r"KEY|TOKEN|PASSWORD|SECRET", re.I)
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def is_secret(var: str) -> bool:
    return bool(SECRET_RE.search(var))


from ruamel.yaml.scalarstring import DoubleQuotedScalarString

_YAML_BOOL_WORDS = {"off", "on", "yes", "no", "true", "false", "y", "n"}

class SettingsStore:
    def __init__(self, root: Path, config_path: Path | None = None):
        self.root = root
        self.config_path = config_path  # only used for the first-run import
        self.env_path = root / ".env"
        self.db = open_store(root, config_file=config_path)
        self._yaml = YAML()
        self._yaml.preserve_quotes = True
        self._yaml.width = 120

    # --- settings (YAML document in the store) ----------------------------------------

    def _load_doc(self) -> CommentedMap:
        return self._yaml.load(self.db.config_text() or "") or CommentedMap()

    def read(self) -> dict[str, Any]:
        """Raw (unexpanded) config + every ${VAR} it references, with secrets masked."""
        raw = yaml.safe_load(self.db.config_text() or "") or {}
        return {"config": raw, "env": self._env_info(raw), "version": self.version()}

    def version(self) -> str:
        """Changes whenever the settings are saved (used to refuse stale saves)."""
        return str(self.db.config_revision())

    def write(self, config: dict[str, Any] | None, env: dict[str, str] | None,
              expected_version: str | None = None) -> None:
        """Save settings and .env values. With expected_version, raises StaleWrite if someone saved in between."""
        if config is not None:
            doc = self._load_doc()
            _merge(doc, config)
            buf = StringIO()
            self._yaml.dump(doc, buf)
            expected = int(expected_version) if expected_version and expected_version.isdigit() else None
            if expected_version and expected is None:
                raise StaleWrite("unknown version")
            self.db.set_config_text(buf.getvalue(), expected)
        for var, value in (env or {}).items():
            if not re.fullmatch(r"[A-Za-z0-9_]+", var):
                continue
            if not self.env_path.exists():
                self.env_path.touch(mode=0o600)
            set_key(str(self.env_path), var, value, quote_mode="never")
            os.environ[var] = value

    def set_value(self, keys: list[str], value: Any) -> None:
        """Set one nested setting (e.g. ["schedule", "build"]), keeping everything else and its comments.
        A value of None removes the key."""
        doc = self._load_doc()
        node = doc
        for k in keys[:-1]:
            if not isinstance(node.get(k), CommentedMap):
                node[k] = CommentedMap()
            node = node[k]
        if value is None:
            node.pop(keys[-1], None)
        else:
            if isinstance(value, str) and value.strip().lower() in _YAML_BOOL_WORDS:
                value = DoubleQuotedScalarString(value)  # keep "off"/"no" text, not a boolean
            node[keys[-1]] = value
        buf = StringIO()
        self._yaml.dump(doc, buf)
        self.db.set_config_text(buf.getvalue())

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
        for slug, meta, body in self.db.list_sections():
            options = meta.pop("options", None)
            out.append({"slug": slug, "meta": meta, "prompt": body, "options": options or {},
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
        # JSON-safe (e.g. a date in the options becomes text), like everything in the store.
        self.db.put_section(slug, json.loads(json.dumps(meta, default=str)), prompt.strip(), rename_from)

    def save_pages(self, pages: list[dict[str, Any]]) -> list[dict[str, str]]:
        """Replace the page list. Sections on a page that no longer exists move to the first page."""
        clean, seen = [], set()
        for p in pages:
            pid = re.sub(r"[^a-z0-9-]", "-", str(p.get("id", "")).lower()).strip("-")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            page = {"id": pid, "title": str(p.get("title") or pid).strip(),
                    **({"model": str(p["model"])} if p.get("model") else {})}
            for key in ("days", "lead_on"):  # "weekdays" | "weekends" | ["sat", …]; see conditions.py
                if p.get(key) not in (None, "", [], "daily"):
                    from .conditions import parse_days

                    parse_days(p[key])  # raises ValueError for unknown days
                    page[key] = p[key]
            clean.append(page)
        if not clean:
            raise ValueError("The paper needs at least one page.")
        self.db.set_doc("pages", clean)
        for s in self.list_sections():
            if s["meta"].get("page") not in seen:
                meta = {**s["meta"], "page": clean[0]["id"]}
                self.save_section(s["slug"], meta, s["prompt"], None, s["options_yaml"])
        return clean

    def delete_section(self, slug: str) -> None:
        if not SLUG_RE.match(slug):
            raise ValueError("bad slug")
        self.db.delete_section(slug)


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
