import sqlite3
from datetime import date, timedelta

import pytest

from kindle_update import db_backups
from kindle_update.store import Store


def touch_dailies(folder, start: date, days: int):
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(days):
        (folder / f"paper-{(start + timedelta(days=i)).isoformat()}.db").write_bytes(b"x")


def test_rotation_keeps_14_daily_and_8_weekly(tmp_path):
    folder = tmp_path / "b"
    start = date(2026, 6, 1)  # a Monday
    touch_dailies(folder, start, 120)
    (folder / "notes.txt").write_text("not a backup")
    deleted = db_backups.rotate(folder)
    kept = sorted(p.name for p in folder.glob("paper-*.db"))
    last = start + timedelta(days=119)
    recent = {f"paper-{(last - timedelta(days=i)).isoformat()}.db" for i in range(14)}
    assert recent <= set(kept)
    weekly = set(kept) - recent
    # 8 weeks in all (the newest ones overlap the dailies), each represented by its newest snapshot
    weeks = {date.fromisoformat(n[6:16]).isocalendar()[:2] for n in kept}
    assert len(weeks) == 8 and len(weekly) == 5  # dailies span 3 ISO weeks
    for n in weekly:
        assert date.fromisoformat(n[6:16]).weekday() == 6  # Sundays: the newest of each full week
    assert len(kept) + len(deleted) == 120
    assert (folder / "notes.txt").exists()
    assert db_backups.rotate(folder) == []  # stable


def test_rotation_with_few_backups_deletes_nothing(tmp_path):
    folder = tmp_path / "b"
    touch_dailies(folder, date(2026, 12, 1), 5)
    assert db_backups.rotate(folder) == []


def test_pre_restore_snapshots_are_capped(tmp_path):
    folder = tmp_path / "b"
    folder.mkdir()
    for i in range(8):
        (folder / f"paper-2026-12-0{i + 1}-12000{i}-pre-restore.db").write_bytes(b"x")
    db_backups.rotate(folder)
    assert len(list(folder.glob("*-pre-restore.db"))) == 5


def test_backup_and_restore_round_trip(tmp_path):
    store = Store(tmp_path / "data" / "paper.db")
    store.set_config_text("paper:\n  title: Before\n")
    folder = tmp_path / "data" / "backups"
    running = store.start_job_run("backup", "api")  # in the snapshot as running
    snap = db_backups.backup_now(store.path, folder, date(2026, 12, 1))
    assert snap.name == "paper-2026-12-01.db" and db_backups.check(snap) == store.schema_version()
    assert sorted(p.name for p in folder.iterdir()) == ["paper-2026-12-01.db"]  # no -wal/-shm files

    store.set_config_text("paper:\n  title: After\n")
    tid = store.add_job_token("phone", "hash-new", "kut_abcd…")
    info = db_backups.restore(store, snap)
    assert store.config_text() == "paper:\n  title: Before\n"
    assert info["safety_backup"].endswith("-pre-restore.db")
    safety = folder / info["safety_backup"]
    assert "After" in Store(safety).config_text()
    # tokens are kept as they are now, not as they were in the snapshot
    assert [t["id"] for t in store.job_tokens()] == [tid]
    assert store.job_run(running)["status"] == "interrupted"
    assert sqlite3.connect(store.path).execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    names = [b["name"] for b in db_backups.list_backups(folder)]
    assert "paper-2026-12-01.db" in names and info["safety_backup"] in names


def test_restore_refuses_bad_names_and_files(tmp_path):
    folder = tmp_path / "b"
    folder.mkdir()
    with pytest.raises(ValueError):
        db_backups.resolve(folder, "../paper.db")
    with pytest.raises(ValueError):
        db_backups.resolve(folder, "paper-2026-12-01.db")  # missing
    bad = folder / "paper-2026-12-01.db"
    bad.write_bytes(b"not sqlite at all, just bytes" * 100)
    with pytest.raises(Exception):
        db_backups.check(bad)
