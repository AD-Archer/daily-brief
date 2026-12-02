"""Database snapshots with SQLite's online backup API: data/backups/paper-YYYY-MM-DD.db, rotated, restorable.

Safe while the server runs: the backup API copies a consistent snapshot even with other connections open.
Rotation keeps the newest `daily` snapshots plus the newest snapshot of each of the last `weekly` ISO weeks.
Restoring first snapshots the current database (paper-YYYY-MM-DD-HHMMSS-pre-restore.db), and keeps the job
trigger tokens as they are now, so a restore can't bring back a token you revoked.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .store import Store

DAILY_RE = re.compile(r"^paper-(\d{4}-\d{2}-\d{2})\.db$")
ANY_RE = re.compile(r"^paper-(\d{4}-\d{2}-\d{2})(?:-(\d{6}))?(?:-([a-z-]+))?\.db$")
KEEP_DAILY, KEEP_WEEKLY, KEEP_PRE_RESTORE = 14, 8, 5


def backup_dir(project_root: Path) -> Path:
    return Path(project_root) / "data" / "backups"


def snapshot(db_file: Path, dest: Path) -> Path:
    """Write a consistent copy of db_file to dest (replacing it) with the online backup API."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".db.part")
    tmp.unlink(missing_ok=True)
    src = sqlite3.connect(db_file, timeout=30)
    try:
        out = sqlite3.connect(tmp)
        try:
            src.backup(out)
            out.execute("PRAGMA journal_mode=DELETE")  # one self-contained file, no -wal/-shm beside it
        finally:
            out.close()
    finally:
        src.close()
    tmp.replace(dest)
    return dest


def backup_now(db_file: Path, folder: Path, today: date | None = None) -> Path:
    """Today's snapshot (a second run on the same day replaces it)."""
    return snapshot(db_file, folder / f"paper-{(today or date.today()).isoformat()}.db")


def rotate(folder: Path, daily: int = KEEP_DAILY, weekly: int = KEEP_WEEKLY,
           pre_restore: int = KEEP_PRE_RESTORE) -> list[str]:
    """Delete snapshots outside the retention policy. Returns the deleted file names."""
    if not folder.is_dir():
        return []
    dailies = sorted((DAILY_RE.match(p.name).group(1), p) for p in folder.iterdir() if DAILY_RE.match(p.name))
    keep = {p for _, p in dailies[-daily:]} if daily else set()
    weeks: dict[tuple[int, int], Path] = {}
    for d, p in dailies:  # oldest → newest, so each week ends up with its newest snapshot
        weeks[date.fromisoformat(d).isocalendar()[:2]] = p
    for wk in sorted(weeks)[-weekly:] if weekly else []:
        keep.add(weeks[wk])
    deleted = [p for _, p in dailies if p not in keep]
    pre = sorted(p for p in folder.iterdir() if p.name.endswith("-pre-restore.db"))
    deleted += pre[:-pre_restore] if pre_restore else pre
    for p in deleted:
        p.unlink(missing_ok=True)
    return [p.name for p in deleted]


def list_backups(folder: Path) -> list[dict[str, Any]]:
    """Newest first: {name, date, kind, size, modified}. kind: daily | weekly | pre-restore | other."""
    if not folder.is_dir():
        return []
    files = sorted((p for p in folder.iterdir() if ANY_RE.match(p.name)), key=lambda p: p.name, reverse=True)
    dailies = sorted(p.name for p in files if DAILY_RE.match(p.name))
    recent = set(dailies[-KEEP_DAILY:])
    out = []
    for p in files:
        m = ANY_RE.match(p.name)
        kind = ("pre-restore" if p.name.endswith("-pre-restore.db") else
                "daily" if p.name in recent else "weekly" if DAILY_RE.match(p.name) else "other")
        st = p.stat()
        out.append({"name": p.name, "date": m.group(1), "kind": kind, "size": st.st_size,
                    "modified": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")})
    return out


def resolve(folder: Path, name: str) -> Path:
    """A backup file by name; refuses anything that isn't a plain snapshot name in the folder."""
    if not ANY_RE.match(name or "") or "/" in name or "\\" in name:
        raise ValueError("Not a backup name.")
    p = folder / name
    if not p.is_file():
        raise ValueError(f"No backup called {name}.")
    return p


def check(path: Path) -> int:
    """Validate a snapshot; returns its schema version."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        ok = con.execute("PRAGMA quick_check").fetchone()[0]
        if ok != "ok":
            raise ValueError(f"{path.name} is damaged: {ok}")
        try:
            return con.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]
        except sqlite3.DatabaseError as e:
            raise ValueError(f"{path.name} isn't a paper database.") from e
    finally:
        con.close()


def restore(store: Store, backup: Path) -> dict[str, Any]:
    """Replace the live database's content with a snapshot. Snapshots the current database first."""
    version = check(backup)
    folder = backup.parent
    safety = snapshot(store.path, folder / f"paper-{datetime.now():%Y-%m-%d-%H%M%S}-pre-restore.db")
    tokens = store.export_job_tokens()
    src = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(store.path, timeout=30)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    Store(store.path)  # bring an older snapshot's schema up to date (and back to WAL mode)
    store.replace_job_tokens(tokens)
    store.interrupt_job_runs()  # runs that were going when the snapshot was taken
    rotate(folder)
    return {"restored": backup.name, "schema_version": version, "safety_backup": safety.name}
