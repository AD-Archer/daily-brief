import asyncio
import shutil
import subprocess

import pytest

from kindle_update.backup import export_files, first_run, import_files
from kindle_update.history import AutoCommitter, ContentHistory
from kindle_update.settings import SettingsStore
from kindle_update.store import Store, StaleWrite, open_store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "paper.db")


def test_migrations_are_recorded_once(tmp_path):
    s = Store(tmp_path / "paper.db")
    v = s.schema_version()
    assert v >= 1
    assert Store(tmp_path / "paper.db").schema_version() == v


def test_sections_and_documents(store):
    store.put_section("10-a", {"title": "A", "order": 10}, "brief\n")
    store.put_section("20-b", {"title": "B"}, "b")
    store.put_section("21-b", {"title": "B"}, "b", rename_from="20-b")
    assert [s for s, _, _ in store.list_sections()] == ["10-a", "21-b"]
    assert store.get_section("10-a") == ({"title": "A", "order": 10}, "brief")
    store.set_doc("pages", [{"id": "day", "title": "My Day"}])
    assert store.get_doc("pages") == [{"id": "day", "title": "My Day"}]
    assert store.get_doc("missing", {}) == {}


def test_config_revision_guards_stale_writes(store):
    assert store.config_revision() == 0
    assert store.set_config_text("a: 1\n") == 1
    assert store.set_config_text("a: 2\n", expected_revision=1) == 2
    with pytest.raises(StaleWrite):
        store.set_config_text("a: 3\n", expected_revision=1)
    assert store.config_text() == "a: 2\n"


def test_editions_and_state(store):
    store.save_edition({"date": "2026-01-01", "cards": []})
    store.save_edition({"date": "2026-01-02", "cards": [1]})
    assert store.get_edition()["date"] == "2026-01-02"
    assert store.get_edition("2026-01-01")["cards"] == []
    assert store.get_edition("1999-01-01") is None
    assert [e["date"] for e in store.list_editions(1)] == ["2026-01-02"]
    store.set_state("section.x", {"n": 1})
    assert store.get_state("section.x") == {"n": 1}
    assert store.get_state("nope") == {}


def test_settings_store_keeps_comments_and_versions(tmp_path):
    (tmp_path / "config.yaml").write_text("# top\npaper:\n  title: Old  # the name\n")
    st = SettingsStore(tmp_path, tmp_path / "config.yaml")
    data = st.read()
    assert data["config"] == {"paper": {"title": "Old"}}
    st.write({"paper": {"title": "New"}}, None, data["version"])
    assert "# the name" in st.db.config_text() and "New" in st.db.config_text()
    with pytest.raises(StaleWrite):
        st.write({"paper": {"title": "Again"}}, None, data["version"])
    (tmp_path / "config.yaml").write_text("paper: {title: ignored}\n")  # only read on first run
    assert st.read()["config"]["paper"]["title"] == "New"


def test_history_batches_diffs_and_restores(store):
    h = ContentHistory(store)
    store.set_config_text("a: 1\n")
    store.put_section("45-sports", {"title": "Sports"}, "one")
    h.ensure()
    first = h.log()[0]
    assert first["subject"] == "Start history"
    assert {f["path"]: f["status"] for f in first["files"]} == {"config.yaml": "A", "sections/45-sports.md": "A"}

    store.put_section("45-sports", {"title": "Sports"}, "two")
    store.set_config_text("a: 2\n")
    assert h.staged_files() == ["config.yaml", "sections/45-sports.md"]
    cid = h.commit("Change things\n\n- more")
    assert cid and h.stage() == "" and h.commit("nothing") is None
    top = h.log()[0]
    assert (top["short"], top["subject"], top["body"]) == (cid, "Change things", "- more")
    diff = h.show(top["commit"], "sections/45-sports.md")
    assert "-one" in diff and "+two" in diff and "config.yaml" not in diff
    assert len(h.log(path="sections/45-sports.md")) == 2

    store.delete_section("45-sports")
    h.commit("Delete sports")
    assert h.log()[0]["files"] == [{"status": "D", "path": "sections/45-sports.md"}]
    h.restore(first["commit"][:7], "sections/45-sports.md")
    assert store.get_section("45-sports") == ({"title": "Sports"}, "one")
    store.put_section("99-new", {"title": "New"}, "x")
    h.restore(first["commit"], "sections/99-new.md")  # didn't exist then: removed
    assert store.get_section("99-new") is None
    with pytest.raises(ValueError):
        h.restore(first["commit"], "../secrets")
    with pytest.raises(ValueError):
        h.restore("ffffffff", "config.yaml")


def test_autocommitter_batches_saves(store):
    asyncio.run(_autocommitter(store))


async def _autocommitter(store):

    h = ContentHistory(store)
    store.set_config_text("a: 1\n")
    h.ensure()
    prompts = []

    async def write_message(prompt):
        prompts.append(prompt)
        return "Tune two sections"

    c = AutoCommitter(h, write_message, delay=0.05)
    store.put_section("10-a", {"title": "A"}, "a")
    c.touch()
    store.put_section("20-b", {"title": "B"}, "b")
    c.touch()
    await asyncio.sleep(0.3)
    log = h.log()
    assert len(log) == 2 and log[0]["subject"] == "Tune two sections"
    assert [f["path"] for f in log[0]["files"]] == ["sections/10-a.md", "sections/20-b.md"]
    assert len(prompts) == 1 and "+title: A" in prompts[0]

    async def broken(_):
        raise RuntimeError("no model")

    c = AutoCommitter(h, broken, delay=0)
    store.put_section("10-a", {"title": "A2"}, "a")
    await c.flush()
    assert h.log()[0]["subject"] == "Update 10-a"


def test_fresh_project_is_seeded(tmp_path):
    s = open_store(tmp_path, log=lambda _: None)
    assert s.config_text() and s.list_sections() and s.get_doc("pages")
    assert [c["subject"] for c in ContentHistory(s).log()] == ["Start history"]


def _git(git_dir, work, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                    f"--git-dir={git_dir}", f"--work-tree={work}", *args], check=True, capture_output=True)


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_import_replays_old_git_history_and_round_trips(tmp_path):
    old = tmp_path / "old"
    (old / "sections").mkdir(parents=True)
    git_dir = old / "data" / "history.git"
    git_dir.parent.mkdir()
    _git(git_dir, old, "init", "-q")
    (old / "config.yaml").write_text("paper:\n  title: T\n")
    (old / "sections" / "45-sports.md").write_text("---\ntitle: Sports\noptions: {headlines: 3}\n---\nbrief\n")
    _git(git_dir, old, "add", "-A", "-f")
    _git(git_dir, old, "commit", "-q", "-m", "Start history")
    (old / "sections" / "45-sports.md").write_text("---\ntitle: Sports\noptions: {headlines: 4}\n---\nbrief\n")
    _git(git_dir, old, "commit", "-q", "-am", "More headlines")
    (old / "sections" / "pages.yaml").write_text("- id: day\n  title: My Day\n")  # never committed
    (old / "data" / "editions").mkdir()
    (old / "data" / "editions" / "2026-01-01.json").write_text('{"date": "2026-01-01", "cards": []}')
    (old / "data" / "state").mkdir()
    (old / "data" / "state" / "32-phantom.json").write_text('{"2026-01-01": 1}')

    s = Store(tmp_path / "db" / "paper.db")
    first_run(s, old, log=lambda _: None)
    h = ContentHistory(s)
    subjects = [c["subject"] for c in h.log()]
    assert subjects == ["Import content into the database", "More headlines", "Start history"]
    diff = h.show(h.log()[1]["commit"])
    assert "-  headlines: 3" in diff and "+  headlines: 4" in diff
    assert s.get_state("section.32-phantom") == {"2026-01-01": 1}
    assert s.get_edition()["date"] == "2026-01-01"
    assert (old / "config.yaml").exists()  # old files are left alone

    export_files(s, tmp_path / "export")
    s2 = Store(tmp_path / "db2" / "paper.db")
    n = import_files(s2, tmp_path / "export", log=lambda _: None)
    assert n["history"] == 3 and n["sections"] == 1
    assert s2.snapshot() == s.snapshot()
    assert ContentHistory(s2).log() == h.log()


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_missing_section_files_are_recovered_from_old_history(tmp_path):
    old = tmp_path / "old"
    (old / "sections").mkdir(parents=True)
    git_dir = old / "data" / "history.git"
    git_dir.parent.mkdir()
    _git(git_dir, old, "init", "-q")
    (old / "config.yaml").write_text("paper:\n  title: T\n")
    (old / "sections" / "45-sports.md").write_text("---\ntitle: Sports\n---\nbrief\n")
    (old / "sections" / "pages.yaml").write_text("- id: day\n  title: My Day\n")
    _git(git_dir, old, "add", "-A", "-f")
    _git(git_dir, old, "commit", "-q", "-m", "Start history")
    shutil.rmtree(old / "sections")

    s = Store(tmp_path / "db" / "paper.db")
    first_run(s, old, log=lambda _: None)
    assert [slug for slug, _, _ in s.list_sections()] == ["45-sports"]
    assert s.get_doc("pages") == [{"id": "day", "title": "My Day"}]
    assert [c["subject"] for c in ContentHistory(s).log()] == ["Start history"]
