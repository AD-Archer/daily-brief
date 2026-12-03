"""The paper's content and settings in one SQLite file: data/paper.db.

What lives here:
  documents   config (YAML text, comments kept), pages and itinerary (JSON)
  sections    one row per section: front matter (JSON) + the brief
  editions    every built edition (Edition.to_dict() JSON), keyed by id: the date, or "<date>-v<n>" for a later
              build the same day
  research_tasks / research_leads  the research bot: standing tasks and every lead it found, with your status
  feeds / feed_items  the built-in feed reader: subscriptions and every item seen, with the edition that printed it
  state       small JSON blobs: generator day-over-day state, scheduler bookkeeping
  changesets  version history: batches of changes, each with per-path before/after snapshots
  section_runs  one row per section per build: status, timing, model, tool errors, tokens, and for agent
              sections the tool calls + result hashes and cards (so an unchanged section can be reused)
  clippings   read-later articles sent from the phone, pending until an edition prints them
  highlights  e-reader highlights (KOReader's Readwise exporter posts them here)

History works on "virtual paths" that mirror the old file layout ("config.yaml", "sections/45-sports.md",
"sections/pages.yaml", "sections/itinerary.yaml"), each with a readable text serialization, so diffs read like files.

Every call opens its own short connection (WAL mode, busy timeout), so the store is safe to use from threads and
from several processes at once (the web server and `daily-brief mcp`).
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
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
    # Section runs (health + reuse), read-later clippings and e-reader highlights. Written with IF NOT EXISTS so
    # it is safe whatever slot it lands in when merged with other migrations.
    """
    CREATE TABLE IF NOT EXISTS section_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        build_id TEXT NOT NULL,
        date TEXT NOT NULL,
        slug TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL,
        reason TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT '',
        cards INTEGER NOT NULL DEFAULT 0,
        duration REAL NOT NULL DEFAULT 0,
        model TEXT NOT NULL DEFAULT '',
        tool_errors TEXT NOT NULL DEFAULT '[]',
        prompt_tokens INTEGER,
        completion_tokens INTEGER,
        config_hash TEXT NOT NULL DEFAULT '',
        calls TEXT,
        output TEXT,
        started_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS section_runs_by_slug ON section_runs(slug, id);
    CREATE INDEX IF NOT EXISTS section_runs_by_date ON section_runs(date);
    CREATE TABLE IF NOT EXISTS clippings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        url TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT '',
        site TEXT NOT NULL DEFAULT '',
        text TEXT NOT NULL DEFAULT '',
        image TEXT NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'pending',
        added_at TEXT NOT NULL,
        delivered_on TEXT
    );
    CREATE INDEX IF NOT EXISTS clippings_by_status ON clippings(status, id);
    CREATE TABLE IF NOT EXISTS highlights (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        book_title TEXT NOT NULL DEFAULT '',
        author TEXT NOT NULL DEFAULT '',
        text TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        location TEXT NOT NULL DEFAULT '',
        highlighted_at TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        UNIQUE (book_title, text, location)
    );
    """,
    # Operations: a record of every job run, and hashed tokens for remote job triggers (IF NOT EXISTS, like above).
    """
    CREATE TABLE IF NOT EXISTS job_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job TEXT NOT NULL,
        trigger TEXT NOT NULL,
        params TEXT NOT NULL DEFAULT '{}',
        started_at TEXT NOT NULL,
        finished_at TEXT,
        status TEXT NOT NULL,
        log_tail TEXT NOT NULL DEFAULT '',
        error TEXT,
        result TEXT
    );
    CREATE INDEX IF NOT EXISTS job_runs_by_job ON job_runs(job, id);
    CREATE TABLE IF NOT EXISTS job_tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        token_hash TEXT NOT NULL UNIQUE,
        hint TEXT NOT NULL,
        jobs TEXT,
        created_at TEXT NOT NULL,
        last_used_at TEXT,
        revoked_at TEXT
    );
    """,
    # Edition versions: several builds a day. The key becomes the edition id (the date for version 1, so every
    # existing row and output file keeps its name).
    """
    CREATE TABLE IF NOT EXISTS editions_versioned (
        id TEXT PRIMARY KEY,
        date TEXT NOT NULL,
        version INTEGER NOT NULL DEFAULT 1,
        data TEXT NOT NULL,
        generated_at TEXT,
        updated_at TEXT NOT NULL
    );
    INSERT OR IGNORE INTO editions_versioned (id, date, version, data, generated_at, updated_at)
        SELECT date, date, 1, data, generated_at, updated_at FROM editions;
    DROP TABLE editions;
    ALTER TABLE editions_versioned RENAME TO editions;
    CREATE INDEX IF NOT EXISTS editions_by_date ON editions(date, version);
    """,
    # The built-in feed reader (feeds.py).
    """
    CREATE TABLE IF NOT EXISTS feed_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        feed_url TEXT NOT NULL,
        feed_title TEXT NOT NULL DEFAULT '',
        guid TEXT NOT NULL,
        url TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT '',
        summary TEXT NOT NULL DEFAULT '',
        image TEXT NOT NULL DEFAULT '',
        published TEXT NOT NULL DEFAULT '',
        fetched_at TEXT NOT NULL,
        printed_in TEXT,
        printed_at TEXT,
        UNIQUE (feed_url, guid)
    );
    CREATE INDEX IF NOT EXISTS feed_items_unread ON feed_items(printed_in, published);
    """,
    # The research bot (research.py): standing tasks, and the leads they find.
    """
    CREATE TABLE IF NOT EXISTS research_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        program TEXT NOT NULL DEFAULT '',
        goal TEXT NOT NULL DEFAULT '',
        location TEXT NOT NULL DEFAULT '',
        servers TEXT NOT NULL DEFAULT '[]',
        leads_per_run INTEGER NOT NULL DEFAULT 5,
        max_steps INTEGER NOT NULL DEFAULT 30,
        enabled INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_run_at TEXT,
        last_result TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS research_leads (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL REFERENCES research_tasks(id) ON DELETE CASCADE,
        key TEXT NOT NULL,
        name TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT '',
        url TEXT NOT NULL DEFAULT '',
        location TEXT NOT NULL DEFAULT '',
        contact_name TEXT NOT NULL DEFAULT '',
        email TEXT NOT NULL DEFAULT '',
        phone TEXT NOT NULL DEFAULT '',
        why TEXT NOT NULL DEFAULT '',
        next_step TEXT NOT NULL DEFAULT '',
        sources TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL DEFAULT 'new',
        notes TEXT NOT NULL DEFAULT '',
        found_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        printed_in TEXT,
        UNIQUE (task_id, key)
    );
    CREATE INDEX IF NOT EXISTS research_leads_by_task ON research_leads(task_id, status, id);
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
        version = int(data.get("version") or 1)
        eid = data["date"] if version <= 1 else f"{data['date']}-v{version}"
        with self._tx(write=True) as db:
            db.execute("INSERT OR REPLACE INTO editions (id, date, version, data, generated_at, updated_at) "
                       "VALUES (?, ?, ?, ?, ?, ?)",
                       (eid, data["date"], version, _json(data), data.get("generated_at"), now_iso()))

    def get_edition(self, key: str | None = None) -> dict[str, Any] | None:
        """One edition's data, or None. `key` is a date (its latest version), an id with a version
        ("2026-12-02-v2", "-v1" for the first build), or nothing for the newest edition."""
        with self._tx() as db:
            if not key:
                r = db.execute("SELECT data FROM editions ORDER BY date DESC, version DESC LIMIT 1").fetchone()
            elif m := re.fullmatch(r"(.+)-v(\d+)", key):
                r = db.execute("SELECT data FROM editions WHERE date = ? AND version = ?",
                               (m[1], int(m[2]))).fetchone()
            else:
                r = db.execute("SELECT data FROM editions WHERE date = ? OR id = ? ORDER BY version DESC LIMIT 1",
                               (key, key)).fetchone()
        return json.loads(r[0]) if r else None

    def list_editions(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Edition data, newest first."""
        with self._tx() as db:
            rows = db.execute("SELECT data FROM editions ORDER BY date DESC, version DESC LIMIT ?",
                              (limit or -1,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def edition_dates(self) -> list[str]:
        """Edition ids, oldest first ("2026-12-01", "2026-12-02", "2026-12-02-v2")."""
        with self._tx() as db:
            return [r[0] for r in db.execute("SELECT id FROM editions ORDER BY date, version")]

    def next_edition_version(self, date: str) -> int:
        """The version number a new full build on `date` gets."""
        with self._tx() as db:
            r = db.execute("SELECT MAX(version) FROM editions WHERE date = ?", (date,)).fetchone()
        return int(r[0] or 0) + 1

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

    # --- section runs: per build and section, for health and reuse -------------------------------------------

    RUN_FIELDS = ("build_id", "date", "slug", "title", "kind", "status", "reason", "source", "cards", "duration",
                  "model", "tool_errors", "prompt_tokens", "completion_tokens", "config_hash", "calls", "output",
                  "started_at")

    def add_section_run(self, run: dict[str, Any]) -> int:
        row = dict(run)
        for k in ("tool_errors", "calls", "output"):
            if k in row and row[k] is not None and not isinstance(row[k], str):
                row[k] = _json(row[k])
        row.setdefault("tool_errors", "[]")
        row.setdefault("started_at", now_iso())
        cols = [k for k in self.RUN_FIELDS if k in row]
        with self._tx(write=True) as db:
            cur = db.execute(f"INSERT INTO section_runs ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                             [row[k] for k in cols])
            if row.get("calls") is not None:  # only the newest runs' calls and cards are needed for reuse
                db.execute("UPDATE section_runs SET calls = NULL, output = NULL WHERE slug = ? AND calls IS NOT NULL "
                           "AND id NOT IN (SELECT id FROM section_runs WHERE slug = ? AND calls IS NOT NULL "
                           "ORDER BY id DESC LIMIT 3)", (row["slug"], row["slug"]))
            db.execute("DELETE FROM section_runs WHERE started_at < ?",
                       ((datetime.now().astimezone() - timedelta(days=180)).isoformat(timespec="seconds"),))
            return int(cur.lastrowid or 0)

    @staticmethod
    def _run_row(r: sqlite3.Row) -> dict[str, Any]:
        d = dict(r)
        for k in ("tool_errors", "calls", "output"):
            if d.get(k):
                d[k] = json.loads(d[k])
        return d

    def last_section_run(self, slug: str, statuses: tuple[str, ...] = ("ok", "empty", "reused"),
                         with_calls: bool = True) -> dict[str, Any] | None:
        """The newest run of a section with one of `statuses` (and recorded tool calls), or None."""
        q = f"SELECT * FROM section_runs WHERE slug = ? AND status IN ({', '.join('?' * len(statuses))})"
        if with_calls:
            q += " AND calls IS NOT NULL"
        with self._tx() as db:
            r = db.execute(q + " ORDER BY id DESC LIMIT 1", (slug, *statuses)).fetchone()
        return self._run_row(r) if r else None

    def section_runs(self, since_date: str | None = None, slug: str | None = None) -> list[dict[str, Any]]:
        """Runs (without the bulky calls/output), oldest first."""
        cols = ", ".join(k for k in ("id",) + self.RUN_FIELDS if k not in ("calls", "output"))
        q, args = f"SELECT {cols} FROM section_runs WHERE 1=1", []
        if since_date:
            q += " AND date >= ?"
            args.append(since_date)
        if slug:
            q += " AND slug = ?"
            args.append(slug)
        with self._tx() as db:
            return [self._run_row(r) for r in db.execute(q + " ORDER BY id", args)]

    # --- read-later clippings ------------------------------------------------------------------------------

    def add_clipping(self, url: str, note: str = "", title: str = "", site: str = "", text: str = "",
                     image: str = "", error: str = "") -> int:
        with self._tx(write=True) as db:
            cur = db.execute(
                "INSERT INTO clippings (url, note, title, site, text, image, error, status, added_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)", (url, note, title, site, text, image, error, now_iso()))
            return int(cur.lastrowid or 0)

    def list_clippings(self, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        q, args = "SELECT * FROM clippings", []
        if status:
            q += " WHERE status = ?"
            args.append(status)
        with self._tx() as db:
            return [dict(r) for r in db.execute(q + " ORDER BY id DESC LIMIT ?", (*args, limit))]

    def clippings_for_edition(self, date: str, limit: int) -> list[dict[str, Any]]:
        """What an edition on `date` prints: clippings already delivered that day (so rebuilds keep them), then the
        oldest pending ones."""
        with self._tx() as db:
            rows = db.execute(
                "SELECT * FROM clippings WHERE (status = 'delivered' AND delivered_on = ?) OR status = 'pending' "
                "ORDER BY status = 'pending', id LIMIT ?", (date, limit)).fetchall()
        return [dict(r) for r in rows]

    def update_clipping(self, cid: int, **fields: str) -> None:
        cols = [k for k in fields if k in ("url", "note", "title", "site", "text", "image", "error")]
        if cols:
            with self._tx(write=True) as db:
                db.execute(f"UPDATE clippings SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?",
                           (*(fields[k] for k in cols), cid))

    def delete_clipping(self, cid: int) -> bool:
        with self._tx(write=True) as db:
            return db.execute("DELETE FROM clippings WHERE id = ?", (cid,)).rowcount > 0

    def mark_clippings_delivered(self, ids: list[int], date: str) -> None:
        with self._tx(write=True) as db:
            db.executemany("UPDATE clippings SET status = 'delivered', delivered_on = ? WHERE id = ?",
                           [(date, i) for i in ids])

    # --- research bot (research.py) ---------------------------------------------------------------------------

    _TASK_FIELDS = ("title", "program", "goal", "location", "servers", "leads_per_run", "max_steps", "enabled")

    @staticmethod
    def _task_row(r: sqlite3.Row) -> dict[str, Any]:
        d = dict(r)
        d["servers"] = json.loads(d.get("servers") or "[]")
        d["enabled"] = bool(d["enabled"])
        return d

    def list_research_tasks(self) -> list[dict[str, Any]]:
        with self._tx() as db:
            rows = db.execute(
                "SELECT t.*, (SELECT COUNT(*) FROM research_leads l WHERE l.task_id = t.id) AS leads, "
                "(SELECT COUNT(*) FROM research_leads l WHERE l.task_id = t.id AND l.status = 'new') AS new_leads "
                "FROM research_tasks t ORDER BY t.id").fetchall()
        return [self._task_row(r) for r in rows]

    def get_research_task(self, task_id: int) -> dict[str, Any] | None:
        with self._tx() as db:
            r = db.execute("SELECT * FROM research_tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task_row(r) if r else None

    def save_research_task(self, fields: dict[str, Any], task_id: int | None = None) -> int:
        vals = {k: fields[k] for k in self._TASK_FIELDS if k in fields}
        if "servers" in vals:
            vals["servers"] = json.dumps(list(vals["servers"] or []))
        if "enabled" in vals:
            vals["enabled"] = 1 if vals["enabled"] else 0
        now = now_iso()
        with self._tx(write=True) as db:
            if task_id is None:
                vals.setdefault("title", "Research")
                cols = [*vals, "created_at", "updated_at"]
                cur = db.execute(f"INSERT INTO research_tasks ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                 (*vals.values(), now, now))
                return int(cur.lastrowid or 0)
            if vals:
                db.execute(f"UPDATE research_tasks SET {', '.join(f'{k} = ?' for k in vals)}, updated_at = ? "
                           "WHERE id = ?", (*vals.values(), now, task_id))
            return task_id

    def delete_research_task(self, task_id: int) -> bool:
        with self._tx(write=True) as db:
            db.execute("DELETE FROM research_leads WHERE task_id = ?", (task_id,))
            return db.execute("DELETE FROM research_tasks WHERE id = ?", (task_id,)).rowcount > 0

    def finish_research_run(self, task_id: int, result: str) -> None:
        with self._tx(write=True) as db:
            db.execute("UPDATE research_tasks SET last_run_at = ?, last_result = ? WHERE id = ?",
                       (now_iso(), result[:1000], task_id))

    @staticmethod
    def _lead_row(r: sqlite3.Row) -> dict[str, Any]:
        d = dict(r)
        d["sources"] = json.loads(d.get("sources") or "[]")
        return d

    def add_research_lead(self, task_id: int, lead: dict[str, Any]) -> tuple[int, bool]:
        """Store a lead under its dedupe `key`; returns (id, created). A lead already known is left as it was."""
        cols = ("key", "name", "kind", "url", "location", "contact_name", "email", "phone", "why", "next_step")
        now = now_iso()
        with self._tx(write=True) as db:
            cur = db.execute(
                f"INSERT OR IGNORE INTO research_leads (task_id, {', '.join(cols)}, sources, found_at, updated_at) "
                f"VALUES (?, {', '.join('?' * len(cols))}, ?, ?, ?)",
                (task_id, *(str(lead.get(c) or "") for c in cols), json.dumps(lead.get("sources") or []), now, now))
            if cur.rowcount:
                return int(cur.lastrowid or 0), True
            r = db.execute("SELECT id FROM research_leads WHERE task_id = ? AND key = ?",
                           (task_id, lead["key"])).fetchone()
            return int(r[0]), False

    def list_research_leads(self, task_id: int | None = None, status: str | None = None,
                            limit: int = 500) -> list[dict[str, Any]]:
        q, args = "SELECT * FROM research_leads WHERE 1 = 1", []
        if task_id is not None:
            q += " AND task_id = ?"
            args.append(task_id)
        if status:
            q += " AND status = ?"
            args.append(status)
        with self._tx() as db:
            return [self._lead_row(r) for r in db.execute(q + " ORDER BY id DESC LIMIT ?", (*args, limit))]

    def get_research_lead(self, lead_id: int) -> dict[str, Any] | None:
        with self._tx() as db:
            r = db.execute("SELECT * FROM research_leads WHERE id = ?", (lead_id,)).fetchone()
        return self._lead_row(r) if r else None

    def update_research_lead(self, lead_id: int, **fields: str) -> bool:
        cols = [k for k in fields if k in ("status", "notes", "next_step", "contact_name", "email", "phone")]
        if not cols:
            return False
        with self._tx(write=True) as db:
            return db.execute(f"UPDATE research_leads SET {', '.join(f'{k} = ?' for k in cols)}, updated_at = ? "
                              "WHERE id = ?", (*(str(fields[k]) for k in cols), now_iso(), lead_id)).rowcount > 0

    def leads_for_edition(self, edition: str, limit: int) -> list[dict[str, Any]]:
        """New leads no edition has printed yet, plus those `edition` printed (so a rebuild keeps them)."""
        with self._tx() as db:
            rows = db.execute("SELECT * FROM research_leads WHERE (printed_in IS NULL AND status = 'new') "
                              "OR printed_in = ? ORDER BY task_id, id LIMIT ?", (edition, limit)).fetchall()
        return [self._lead_row(r) for r in rows]

    def mark_leads_printed(self, ids: list[int], edition: str) -> None:
        with self._tx(write=True) as db:
            db.execute("UPDATE research_leads SET printed_in = NULL WHERE printed_in = ?", (edition,))
            db.executemany("UPDATE research_leads SET printed_in = ? WHERE id = ?", [(edition, i) for i in ids])

    # --- feed reader (feeds.py) ------------------------------------------------------------------------------

    def add_feed_items(self, items: list[dict[str, Any]]) -> int:
        """Remember feed items; ones already stored (same feed + guid) are left alone. Returns how many are new."""
        cols = ("feed_url", "feed_title", "guid", "url", "title", "summary", "image", "published")
        now = now_iso()
        with self._tx(write=True) as db:
            before = db.total_changes
            db.executemany(f"INSERT OR IGNORE INTO feed_items ({', '.join(cols)}, fetched_at) "
                           f"VALUES ({', '.join('?' * len(cols))}, ?)",
                           [(*(str(i.get(c) or "") for c in cols), now) for i in items])
            return db.total_changes - before

    def unread_feed_items(self, feeds: list[str] | None = None, since: str = "", limit: int = 200,
                          edition: str = "") -> list[dict[str, Any]]:
        """Items no edition has printed yet (plus those `edition` printed, so rebuilding it can pick them again),
        newest first. `feeds` limits to those feed URLs, `since` to items published at or after that ISO time."""
        q = "SELECT * FROM feed_items WHERE (printed_in IS NULL OR printed_in = ?) AND published >= ?"
        args: list[Any] = [edition, since]
        if feeds is not None:
            q += f" AND feed_url IN ({', '.join('?' * len(feeds))})"
            args += feeds
        with self._tx() as db:
            return [dict(r) for r in db.execute(q + " ORDER BY published DESC, id DESC LIMIT ?", (*args, limit))]

    def get_feed_item(self, item_id: int) -> dict[str, Any] | None:
        with self._tx() as db:
            r = db.execute("SELECT * FROM feed_items WHERE id = ?", (item_id,)).fetchone()
        return dict(r) if r else None

    def mark_feed_items_printed(self, ids: list[int], edition: str) -> None:
        """Record that `edition` printed these items. Items it printed before and doesn't now go back to unread."""
        with self._tx(write=True) as db:
            db.execute("UPDATE feed_items SET printed_in = NULL, printed_at = NULL WHERE printed_in = ?", (edition,))
            db.executemany("UPDATE feed_items SET printed_in = ?, printed_at = ? WHERE id = ?",
                           [(edition, now_iso(), i) for i in ids])

    def mark_feed_items_read(self, ids: list[int]) -> None:
        """Mark items as seen without printing them (from the Ask chat or MCP)."""
        with self._tx(write=True) as db:
            db.executemany("UPDATE feed_items SET printed_in = 'read', printed_at = ? WHERE id = ? "
                           "AND printed_in IS NULL", [(now_iso(), i) for i in ids])

    def prune_feed_items(self, days: int = 90) -> None:
        cutoff = (datetime.now().astimezone() - timedelta(days=days)).isoformat(timespec="seconds")
        with self._tx(write=True) as db:
            db.execute("DELETE FROM feed_items WHERE fetched_at < ?", (cutoff,))

    # --- e-reader highlights ---------------------------------------------------------------------------------

    def add_highlight(self, h: dict[str, Any]) -> tuple[int, bool]:
        """Store one highlight; returns (id, created). The same book + text + location is stored once."""
        vals = {k: str(h.get(k) or "") for k in ("book_title", "author", "text", "note", "location",
                                                  "highlighted_at", "source")}
        with self._tx(write=True) as db:
            cur = db.execute(
                "INSERT OR IGNORE INTO highlights (book_title, author, text, note, location, highlighted_at, source, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (*vals.values(), now_iso()))
            if cur.rowcount:
                return int(cur.lastrowid or 0), True
            r = db.execute("SELECT id FROM highlights WHERE book_title = ? AND text = ? AND location = ?",
                           (vals["book_title"], vals["text"], vals["location"])).fetchone()
            if vals["note"]:  # a note added later in the reader updates the stored highlight
                db.execute("UPDATE highlights SET note = ? WHERE id = ?", (vals["note"], r[0]))
            return int(r[0]), False

    def list_highlights(self, book: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        q, args = "SELECT * FROM highlights", []
        if book:
            q += " WHERE book_title LIKE ?"
            args.append(f"%{book}%")
        with self._tx() as db:
            return [dict(r) for r in db.execute(q + " ORDER BY highlighted_at DESC, id DESC LIMIT ?", (*args, limit))]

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

    # --- operations: job runs and trigger tokens ------------------------------------------------------------

    def start_job_run(self, job: str, trigger: str, params: dict[str, Any] | None = None,
                      status: str = "running") -> int:
        with self._tx(write=True) as db:
            cur = db.execute("INSERT INTO job_runs (job, trigger, params, started_at, status) VALUES (?, ?, ?, ?, ?)",
                             (job, trigger, _json(params or {}), now_iso(), status))
            return int(cur.lastrowid)

    def finish_job_run(self, run_id: int, status: str, log_tail: str = "", error: str | None = None,
                       result: Any = None, keep: int = 1000, job: str | None = None, trigger: str | None = None,
                       started_at: str | None = None) -> None:
        with self._tx(write=True) as db:
            res = None if result is None else _json(result)
            cur = db.execute("UPDATE job_runs SET finished_at = ?, status = ?, log_tail = ?, error = ?, result = ? "
                             "WHERE id = ?", (now_iso(), status, log_tail, error, res, run_id))
            if not cur.rowcount and job:  # the row vanished (a database restore ran): record the run again
                db.execute("INSERT INTO job_runs (job, trigger, params, started_at, finished_at, status, log_tail, "
                           "error, result) VALUES (?, ?, '{}', ?, ?, ?, ?, ?, ?)",
                           (job, trigger or "api", started_at or now_iso(), now_iso(), status, log_tail, error, res))
            db.execute("DELETE FROM job_runs WHERE id <= (SELECT MAX(id) FROM job_runs) - ?", (keep,))

    def interrupt_job_runs(self) -> int:
        """Mark runs left 'running' by a previous process as interrupted."""
        with self._tx(write=True) as db:
            return db.execute("UPDATE job_runs SET status = 'interrupted', finished_at = ? WHERE status = 'running'",
                              (now_iso(),)).rowcount

    @staticmethod
    def _job_run_row(r: sqlite3.Row) -> dict[str, Any]:
        d = dict(r)
        d["params"] = json.loads(d.get("params") or "{}")
        d["result"] = json.loads(d["result"]) if d.get("result") else None
        return d

    def job_runs(self, job: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Newest first."""
        with self._tx() as db:
            if job:
                rows = db.execute("SELECT * FROM job_runs WHERE job = ? ORDER BY id DESC LIMIT ?", (job, limit))
            else:
                rows = db.execute("SELECT * FROM job_runs ORDER BY id DESC LIMIT ?", (limit,))
            return [self._job_run_row(r) for r in rows.fetchall()]

    def job_run(self, run_id: int) -> dict[str, Any] | None:
        with self._tx() as db:
            r = db.execute("SELECT * FROM job_runs WHERE id = ?", (run_id,)).fetchone()
        return self._job_run_row(r) if r else None

    def last_job_runs(self) -> dict[str, dict[str, Any]]:
        """The newest run of every job."""
        with self._tx() as db:
            rows = db.execute("SELECT * FROM job_runs WHERE id IN (SELECT MAX(id) FROM job_runs GROUP BY job)")
            return {r["job"]: self._job_run_row(r) for r in rows.fetchall()}

    def add_job_token(self, name: str, token_hash: str, hint: str, jobs: list[str] | None = None) -> int:
        with self._tx(write=True) as db:
            cur = db.execute("INSERT INTO job_tokens (name, token_hash, hint, jobs, created_at) VALUES (?, ?, ?, ?, ?)",
                             (name, token_hash, hint, _json(jobs) if jobs else None, now_iso()))
            return int(cur.lastrowid)

    def job_tokens(self, include_revoked: bool = False) -> list[dict[str, Any]]:
        """Token metadata (never the hash)."""
        with self._tx() as db:
            rows = db.execute("SELECT id, name, hint, jobs, created_at, last_used_at, revoked_at FROM job_tokens "
                              + ("" if include_revoked else "WHERE revoked_at IS NULL ") + "ORDER BY id").fetchall()
        return [{**dict(r), "jobs": json.loads(r["jobs"]) if r["jobs"] else None} for r in rows]

    def find_job_token(self, token_hash: str) -> dict[str, Any] | None:
        """An active token by hash; records that it was used."""
        with self._tx(write=True) as db:
            r = db.execute("SELECT id, name, hint, jobs FROM job_tokens WHERE token_hash = ? AND revoked_at IS NULL",
                           (token_hash,)).fetchone()
            if not r:
                return None
            db.execute("UPDATE job_tokens SET last_used_at = ? WHERE id = ?", (now_iso(), r["id"]))
        return {**dict(r), "jobs": json.loads(r["jobs"]) if r["jobs"] else None}

    def revoke_job_token(self, token_id: int) -> bool:
        with self._tx(write=True) as db:
            return db.execute("UPDATE job_tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                              (now_iso(), token_id)).rowcount > 0

    def export_job_tokens(self) -> list[dict[str, Any]]:
        """Every token row, hashes included (to carry them across a database restore)."""
        with self._tx() as db:
            return [dict(r) for r in db.execute("SELECT * FROM job_tokens").fetchall()]

    def replace_job_tokens(self, rows: list[dict[str, Any]]) -> None:
        with self._tx(write=True) as db:
            db.execute("DELETE FROM job_tokens")
            for r in rows:
                db.execute("INSERT INTO job_tokens (id, name, token_hash, hint, jobs, created_at, last_used_at, "
                           "revoked_at) VALUES (:id, :name, :token_hash, :hint, :jobs, :created_at, :last_used_at, "
                           ":revoked_at)", r)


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
