"""The paper's content and settings in one SQLite file: data/paper.db.

What lives here:
  documents   config (YAML text, comments kept), pages and itinerary (JSON)
  sections    one row per section: front matter (JSON) + the brief
  editions    every built edition (Edition.to_dict() JSON)
  state       small JSON blobs: generator day-over-day state, scheduler bookkeeping
  changesets  version history: batches of changes, each with per-path before/after snapshots

History works on "virtual paths" that mirror the old file layout ("config.yaml", "sections/45-sports.md",
"sections/pages.yaml", "sections/itinerary.yaml"), each with a readable text serialization, so diffs read like files.

Every call opens its own short connection (WAL mode, busy timeout), so the store is safe to use from threads and
from several processes at once (the web server and `kindle-update mcp`).
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

import yaml

DB_NAME = "paper.db"

CONFIG_PATH = "config.yaml"
PAGES_PATH = "sections/pages.yaml"
ITINERARY_PATH = "sections/itinerary.yaml"
SECTION_RE = re.compile(r"^sections/([a-z0-9][a-z0-9_-]{0,63})\.md$")

PAGES_HEADER = "# The paper's pages, in reading order. Each section picks one with `page: <id>`.\n"
ITINERARY_HEADER = ("# Where you'll be, from the weekly calendar scan. Review it in the settings UI (Travel).\n"
                    "# status: detected (from the calendar), confirmed, edited (by you), dismissed (ignored).\n")

# Append-only: each entry upgrades the schema by one version.
MIGRATIONS: list[str] = [
    """
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE documents (
        name TEXT PRIMARY KEY,
        body TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 1,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE sections (
        slug TEXT PRIMARY KEY,
        meta TEXT NOT NULL,
        body TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE editions (
        date TEXT PRIMARY KEY,
        data TEXT NOT NULL,
        generated_at TEXT,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE state (key TEXT PRIMARY KEY, data TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE changesets (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        id TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        subject TEXT NOT NULL,
        body TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE changes (
        changeset_seq INTEGER NOT NULL REFERENCES changesets(seq) ON DELETE CASCADE,
        path TEXT NOT NULL,
        before TEXT,
        after TEXT,
        PRIMARY KEY (changeset_seq, path)
    );
    CREATE INDEX changes_by_path ON changes(path, changeset_seq);
    """,
]


class StaleWrite(Exception):
    """The document changed since the caller read it."""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# --- readable serializations (used for history diffs and plain-file export) ---------------------------------


def dump_yaml(data: Any) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def section_text(meta: dict[str, Any], body: str) -> str:
    return "---\n" + dump_yaml(meta) + "---\n" + body.strip() + "\n"


def parse_section_text(text: str) -> tuple[dict[str, Any], str]:
    if text.startswith("---"):
        _, fm, body = text.split("---", 2)
        meta = yaml.safe_load(fm) or {}
        if not isinstance(meta, dict):
            raise ValueError("section front matter must be a mapping")
        return meta, body.strip()
    return {}, text.strip()


def pages_text(pages: list[dict[str, Any]]) -> str:
    return PAGES_HEADER + dump_yaml(pages)


def itinerary_text(data: dict[str, Any]) -> str:
    return ITINERARY_HEADER + dump_yaml(data)


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._tx(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
            done = {r[0] for r in db.execute("SELECT version FROM schema_migrations")}
            for version, sql in enumerate(MIGRATIONS, start=1):
                if version in done:
                    continue
                for stmt in (s.strip() for s in sql.split(";")):
                    if stmt:
                        db.execute(stmt)
                db.execute("INSERT INTO schema_migrations VALUES (?, ?)", (version, now_iso()))
        con = sqlite3.connect(self.path)
        try:
            con.execute("PRAGMA journal_mode=WAL")
        finally:
            con.close()

    @contextmanager
    def _tx(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA synchronous=NORMAL")
            con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield con
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        finally:
            con.close()

    def schema_version(self) -> int:
        with self._tx() as db:
            return db.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]

    # --- meta ------------------------------------------------------------------------------------------------

    def get_meta(self, key: str) -> str | None:
        with self._tx() as db:
            row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._tx(write=True) as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))

    def initialized(self) -> bool:
        return self.get_meta("initialized") is not None

    def has_content(self) -> bool:
        with self._tx() as db:
            return any(db.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone()
                       for t in ("documents", "sections", "editions", "changesets"))

    def clear(self) -> None:
        """Delete all content (used before re-importing a backup)."""
        with self._tx(write=True) as db:
            for t in ("changes", "changesets", "documents", "sections", "editions", "state", "meta"):
                db.execute(f"DELETE FROM {t}")

    # --- config (YAML text, comments preserved) ---------------------------------------------------------------

    def config_text(self) -> str | None:
        with self._tx() as db:
            row = db.execute("SELECT body FROM documents WHERE name = 'config'").fetchone()
        return row[0] if row else None

    def config_revision(self) -> int:
        with self._tx() as db:
            row = db.execute("SELECT revision FROM documents WHERE name = 'config'").fetchone()
        return row[0] if row else 0

    def set_config_text(self, text: str, expected_revision: int | None = None) -> int:
        """Save the config; with expected_revision, refuse (StaleWrite) if someone saved in between."""
        with self._tx(write=True) as db:
            row = db.execute("SELECT revision FROM documents WHERE name = 'config'").fetchone()
            current = row[0] if row else 0
            if expected_revision is not None and expected_revision != current:
                raise StaleWrite("config changed")
            db.execute("INSERT OR REPLACE INTO documents VALUES ('config', ?, ?, ?)", (text, current + 1, now_iso()))
            return current + 1

    # --- JSON documents (pages, itinerary) ---------------------------------------------------------------------

    def get_doc(self, name: str, default: Any = None) -> Any:
        with self._tx() as db:
            row = db.execute("SELECT body FROM documents WHERE name = ?", (name,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_doc(self, name: str, data: Any) -> None:
        with self._tx(write=True) as db:
            db.execute(
                "INSERT INTO documents VALUES (?, ?, 1, ?) ON CONFLICT(name) DO UPDATE SET "
                "body = excluded.body, revision = revision + 1, updated_at = excluded.updated_at",
                (name, _json(data), now_iso()))

    def delete_doc(self, name: str) -> None:
        with self._tx(write=True) as db:
            db.execute("DELETE FROM documents WHERE name = ?", (name,))

    # --- sections ------------------------------------------------------------------------------------------

    def list_sections(self) -> list[tuple[str, dict[str, Any], str]]:
        """(slug, meta, body) for every section, by slug."""
        with self._tx() as db:
            rows = db.execute("SELECT slug, meta, body FROM sections ORDER BY slug").fetchall()
        return [(r["slug"], json.loads(r["meta"]), r["body"]) for r in rows]

    def get_section(self, slug: str) -> tuple[dict[str, Any], str] | None:
        with self._tx() as db:
            r = db.execute("SELECT meta, body FROM sections WHERE slug = ?", (slug,)).fetchone()
        return (json.loads(r["meta"]), r["body"]) if r else None

    def put_section(self, slug: str, meta: dict[str, Any], body: str, rename_from: str | None = None) -> None:
        with self._tx(write=True) as db:
            db.execute("INSERT OR REPLACE INTO sections VALUES (?, ?, ?, ?)", (slug, _json(meta), body.strip(), now_iso()))
            if rename_from and rename_from != slug:
                db.execute("DELETE FROM sections WHERE slug = ?", (rename_from,))

    def delete_section(self, slug: str) -> None:
        with self._tx(write=True) as db:
            db.execute("DELETE FROM sections WHERE slug = ?", (slug,))

    # --- editions ------------------------------------------------------------------------------------------

    def save_edition(self, data: dict[str, Any]) -> None:
        with self._tx(write=True) as db:
            db.execute("INSERT OR REPLACE INTO editions VALUES (?, ?, ?, ?)",
                       (data["date"], _json(data), data.get("generated_at"), now_iso()))

    def get_edition(self, date: str | None = None) -> dict[str, Any] | None:
        """One edition's data (the latest if no date), or None."""
        with self._tx() as db:
            if date:
                r = db.execute("SELECT data FROM editions WHERE date = ?", (date,)).fetchone()
            else:
                r = db.execute("SELECT data FROM editions ORDER BY date DESC LIMIT 1").fetchone()
        return json.loads(r[0]) if r else None

    def list_editions(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Edition data, newest first."""
        with self._tx() as db:
            rows = db.execute("SELECT data FROM editions ORDER BY date DESC LIMIT ?", (limit or -1,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def edition_dates(self) -> list[str]:
        """Dates with an edition, oldest first."""
        with self._tx() as db:
            return [r[0] for r in db.execute("SELECT date FROM editions ORDER BY date")]

    # --- small state blobs ---------------------------------------------------------------------------------

    def get_state(self, key: str) -> dict[str, Any]:
        with self._tx() as db:
            r = db.execute("SELECT data FROM state WHERE key = ?", (key,)).fetchone()
        return json.loads(r[0]) if r else {}

    def set_state(self, key: str, data: dict[str, Any]) -> None:
        with self._tx(write=True) as db:
            db.execute("INSERT OR REPLACE INTO state VALUES (?, ?, ?)", (key, _json(data), now_iso()))

    def state_keys(self) -> list[str]:
        with self._tx() as db:
            return [r[0] for r in db.execute("SELECT key FROM state ORDER BY key")]

    # --- versioned content as readable text, by virtual path ------------------------------------------------

    def snapshot(self) -> dict[str, str]:
        """Every versioned item as {virtual path: text}."""
        out: dict[str, str] = {}
        config = self.config_text()
        if config is not None:
            out[CONFIG_PATH] = config
        for slug, meta, body in self.list_sections():
            out[f"sections/{slug}.md"] = section_text(meta, body)
        pages = self.get_doc("pages")
        if pages is not None:
            out[PAGES_PATH] = pages_text(pages)
        itin = self.get_doc("itinerary")
        if itin is not None:
            out[ITINERARY_PATH] = itinerary_text(itin)
        return out

    def apply(self, path: str, text: str | None) -> None:
        """Set one versioned item from its text form (None deletes it)."""
        if path == CONFIG_PATH:
            if text is None:
                raise ValueError("The settings can't be deleted; restore a version that has them.")
            self.set_config_text(text)
        elif path in (PAGES_PATH, ITINERARY_PATH):
            name = "pages" if path == PAGES_PATH else "itinerary"
            if text is None:
                self.delete_doc(name)
            else:
                data = yaml.safe_load(text)
                self.set_doc(name, data if data is not None else ([] if name == "pages" else {}))
        elif m := SECTION_RE.match(path):
            if text is None:
                self.delete_section(m.group(1))
            else:
                meta, body = parse_section_text(text)
                self.put_section(m.group(1), meta, body)
        else:
            raise ValueError("That file isn't part of the paper's history.")

    # --- history ---------------------------------------------------------------------------------------------

    def head(self) -> dict[str, str]:
        """The last recorded text of every path that exists as of the newest change set."""
        with self._tx() as db:
            rows = db.execute(
                "SELECT c.path, c.after FROM changes c JOIN "
                "(SELECT path, MAX(changeset_seq) AS seq FROM changes GROUP BY path) last "
                "ON c.path = last.path AND c.changeset_seq = last.seq").fetchall()
        return {r["path"]: r["after"] for r in rows if r["after"] is not None}

    def add_changeset(self, cid: str, subject: str, changes: list[tuple[str, str | None, str | None]],
                      body: str = "", created_at: str | None = None) -> str:
        with self._tx(write=True) as db:
            cur = db.execute("INSERT INTO changesets (id, created_at, subject, body) VALUES (?, ?, ?, ?)",
                             (cid, created_at or now_iso(), subject, body))
            db.executemany("INSERT INTO changes VALUES (?, ?, ?, ?)",
                           [(cur.lastrowid, p, before, after) for p, before, after in changes])
        return cid

    def changesets(self, path: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        """Newest first: {seq, id, created_at, subject, body, changes: [{path, before, after}]}."""
        with self._tx() as db:
            if path:
                rows = db.execute(
                    "SELECT * FROM changesets WHERE seq IN (SELECT changeset_seq FROM changes WHERE path = ?) "
                    "ORDER BY seq DESC LIMIT ?", (path, limit)).fetchall()
            else:
                rows = db.execute("SELECT * FROM changesets ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
            out = []
            for r in rows:
                ch = db.execute("SELECT path, before, after FROM changes WHERE changeset_seq = ? ORDER BY path",
                                (r["seq"],)).fetchall()
                out.append({**dict(r), "changes": [dict(c) for c in ch]})
        return out

    def find_changeset(self, cid: str) -> dict[str, Any] | None:
        """A change set by id or unique id prefix (at least 4 characters)."""
        if len(cid) < 4:
            return None
        with self._tx() as db:
            rows = db.execute("SELECT * FROM changesets WHERE id = ? OR id LIKE ? LIMIT 2",
                              (cid, cid.replace("%", "").replace("_", "") + "%")).fetchall()
            exact = [r for r in rows if r["id"] == cid]
            row = exact[0] if exact else (rows[0] if len(rows) == 1 else None)
            if not row:
                return None
            ch = db.execute("SELECT path, before, after FROM changes WHERE changeset_seq = ? ORDER BY path",
                            (row["seq"],)).fetchall()
        return {**dict(row), "changes": [dict(c) for c in ch]}

    def text_at(self, seq: int, path: str) -> str | None:
        """A path's text as of change set `seq` (None if it didn't exist then)."""
        with self._tx() as db:
            r = db.execute("SELECT after FROM changes WHERE path = ? AND changeset_seq <= ? "
                           "ORDER BY changeset_seq DESC LIMIT 1", (path, seq)).fetchone()
        return r[0] if r else None


_stores: dict[Path, Store] = {}
_lock = threading.Lock()


def db_path(project_root: Path) -> Path:
    return Path(project_root).resolve() / "data" / DB_NAME


def open_store(project_root: Path, config_file: Path | None = None, log=print) -> Store:
    """The store for a project (cached). On first use, imports the old files (or seeds a fresh paper)."""
    path = db_path(project_root)
    with _lock:
        store = _stores.get(path)
        if store is None:
            store = Store(path)
            if not store.initialized():
                from .backup import first_run

                first_run(store, Path(project_root).resolve(), config_file, log=log)
            _stores[path] = store
    return store
