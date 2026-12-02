"""Plain files in and out of the store: first-run import, seeding a fresh paper, export for backups.

The file layout is the one the project used before the database (and the one `export` writes):

  config.yaml
  sections/NN-name.md, sections/pages.yaml, sections/itinerary.yaml
  data/editions/YYYY-MM-DD.json
  data/state/<key>.json
  data/history.jsonl        (written by export)   or   data/history.git   (the old git-based history)
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

import yaml

from .history import ContentHistory
from .store import (
    CONFIG_PATH, ITINERARY_PATH, PAGES_PATH, SECTION_RE, Store, itinerary_text, now_iso, pages_text,
    parse_section_text, section_text,
)

SEED_DIR = Path(__file__).parent / "seed"
SEED_CONFIG = SEED_DIR / "config.example.yaml"


def _roundtrip(data: Any) -> Any:
    """What the data looks like after a trip through the store's JSON (dates become strings)."""
    return json.loads(json.dumps(data, ensure_ascii=False, default=str))


def canonical_text(path: str, text: str) -> str:
    """The text the store itself would produce for this item, so old history diffs only show real changes."""
    try:
        if path == PAGES_PATH:
            return pages_text(_roundtrip(yaml.safe_load(text) or []))
        if path == ITINERARY_PATH:
            return itinerary_text(_roundtrip(yaml.safe_load(text) or {}))
        if SECTION_RE.match(path):
            meta, body = parse_section_text(text)
            return section_text(_roundtrip(meta), body)
    except (yaml.YAMLError, ValueError):
        pass
    return text


def _tracked(path: str) -> bool:
    return path in (CONFIG_PATH, PAGES_PATH, ITINERARY_PATH) or bool(SECTION_RE.match(path))


def _state_key(stem: str) -> str:
    """Old data/state files were named after the section slug; the store prefixes those keys."""
    return stem if stem == "scheduler" or "." in stem else f"section.{stem}"


def import_files(store: Store, src: Path, config_file: Path | None = None, history: bool = True,
                 log: Callable[[str], None] = print) -> dict[str, int]:
    """Copy whatever exists under `src` into the store. Returns counts per kind."""
    src = Path(src)
    n = {"config": 0, "sections": 0, "pages": 0, "itinerary": 0, "editions": 0, "state": 0, "history": 0}
    cfg = Path(config_file) if config_file else src / "config.yaml"
    if cfg.is_file():
        store.set_config_text(cfg.read_text())
        n["config"] = 1
    sec = src / "sections"
    for p in sorted(sec.glob("*.md")):
        if p.name.startswith(("_", ".")):
            continue
        if not SECTION_RE.match(f"sections/{p.name}"):
            log(f"[import] skipped {p.name}: section names must be lowercase letters, digits, - or _")
            continue
        try:
            meta, body = parse_section_text(p.read_text())
        except (yaml.YAMLError, ValueError) as e:
            log(f"[import] skipped {p.name}: {e}")
            continue
        store.put_section(p.stem, _roundtrip(meta), body)
        n["sections"] += 1
    for name, fname, empty in (("pages", "pages.yaml", []), ("itinerary", "itinerary.yaml", {})):
        if (sec / fname).is_file():
            store.set_doc(name, _roundtrip(yaml.safe_load((sec / fname).read_text()) or empty))
            n[name] = 1
    for p in sorted((src / "data" / "editions").glob("*.json")):
        try:
            store.save_edition(json.loads(p.read_text()))
            n["editions"] += 1
        except (json.JSONDecodeError, KeyError) as e:
            log(f"[import] skipped edition {p.name}: {e}")
    for p in sorted((src / "data" / "state").glob("*.json")):
        try:
            store.set_state(_state_key(p.stem), json.loads(p.read_text()))
            n["state"] += 1
        except json.JSONDecodeError:
            pass
    if history:
        if (src / "data" / "history.jsonl").is_file():
            n["history"] = _import_history_jsonl(store, src / "data" / "history.jsonl")
        elif (src / "data" / "history.git" / "HEAD").exists():
            try:
                n["history"] = _import_history_git(store, src / "data" / "history.git")
            except (OSError, RuntimeError) as e:
                log(f"[import] could not read the old history ({e}); starting a new one")
    return n


def _import_history_jsonl(store: Store, path: Path) -> int:
    count = 0
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        c = json.loads(line)
        store.add_changeset(c["id"], c["subject"], [(f["path"], f.get("before"), f.get("after")) for f in c["changes"]],
                            c.get("body", ""), c.get("date"))
        count += 1
    return count


def _import_history_git(store: Store, git_dir: Path) -> int:
    """Replay the old git history, oldest first: one change set per commit with the before/after of each file."""
    def git(*args: str) -> str:
        r = subprocess.run(["git", f"--git-dir={git_dir}", *args], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or f"git {args[0]} failed")
        return r.stdout

    def at(rev: str | None, path: str) -> str | None:
        if not rev:
            return None
        r = subprocess.run(["git", f"--git-dir={git_dir}", "show", f"{rev}:{path}"], capture_output=True, text=True)
        return canonical_text(path, r.stdout) if r.returncode == 0 else None

    count = 0
    for sha in git("rev-list", "--reverse", "--topo-order", "HEAD").split():
        head = git("show", "-s", "--format=%P%x1f%aI%x1f%s%x1f%b", sha)
        parents, date, subject, body = (head.split("\x1f") + ["", "", "", ""])[:4]
        parent = parents.split()[0] if parents.split() else None
        paths = git("diff-tree", "--no-commit-id", "--no-renames", "--name-only", "-r", "--root", sha).split("\n")
        changes = []
        for p in sorted({p for p in paths if p and _tracked(p)}):
            before, after = at(parent, p), at(sha, p)
            if before != after:
                changes.append((p, before, after))
        if changes:
            store.add_changeset(sha, subject.strip() or "Update content", changes, body.strip(), date.strip() or None)
            count += 1
    return count


def seed(store: Store, config: bool = True, sections: bool = True) -> None:
    """Generic starting content for a brand-new paper."""
    if config:
        store.set_config_text(SEED_CONFIG.read_text())
    if sections:
        import_files(store, SEED_DIR, history=False)  # the seed has no config.yaml, only the example


def first_run(store: Store, root: Path, config_file: Path | None = None,
              log: Callable[[str], None] = print) -> None:
    """Fill an empty database: import the old files if there are any, otherwise start from the generic seed."""
    if store.has_content():
        store.set_meta("initialized", now_iso())
        return
    n = import_files(store, root, config_file, log=log)
    if n["history"]:
        # Files gone but their history kept (e.g. sections/ was deleted): bring back the last recorded version.
        have = store.snapshot()
        missing = {p: t for p, t in store.head().items() if p not in have}
        if missing and (not n["config"] or not n["sections"]):
            for path, text in missing.items():
                store.apply(path, text)
            n["config"] = n["config"] or int(CONFIG_PATH in missing)
            n["sections"] = n["sections"] or sum(1 for p in missing if SECTION_RE.match(p))
            log(f"[store] Recovered {len(missing)} items from the old history: " + ", ".join(sorted(missing)))
    seeded = []
    if not n["config"]:
        seed(store, config=True, sections=False)
        seeded.append("settings")
    if not n["sections"]:
        seed(store, config=False, sections=True)
        seeded.append("sections")
    hist = ContentHistory(store)
    if n["history"]:
        hist.commit("Import content into the database")  # anything that was never committed to the old history
    else:
        hist.commit("Start history")
    store.set_meta("initialized", now_iso())
    imported = {k: v for k, v in n.items() if v}
    if imported:
        log(f"[store] Imported into {store.path}: " + ", ".join(f"{k} {v}" for k, v in imported.items()))
    if imported and store.path.parent.parent == Path(root).resolve():
        log("[store] The old files (config.yaml, sections/, data/editions/, data/state/, data/history.git) are no "
            "longer read and can be removed. Back up with `kindle-update export DIR`.")
    if seeded:
        log(f"[store] Started a new paper in {store.path} with example " + " and ".join(seeded) + ".")


def export_files(store: Store, dest: Path) -> dict[str, int]:
    """Write everything out as plain files (re-importable with `kindle-update import-files`)."""
    dest = Path(dest)
    if dest.exists() and any(dest.iterdir()):
        raise ValueError(f"{dest} is not empty")
    snap = store.snapshot()
    for path, text in snap.items():
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    eds = store.list_editions()
    (dest / "data" / "editions").mkdir(parents=True, exist_ok=True)
    for ed in eds:
        (dest / "data" / "editions" / f"{ed['date']}.json").write_text(json.dumps(ed, indent=2, ensure_ascii=False))
    keys = store.state_keys()
    (dest / "data" / "state").mkdir(parents=True, exist_ok=True)
    for key in keys:
        (dest / "data" / "state" / f"{key}.json").write_text(json.dumps(store.get_state(key), indent=2, ensure_ascii=False))
    sets = list(reversed(store.changesets(limit=-1)))
    with (dest / "data" / "history.jsonl").open("w") as f:
        for c in sets:
            f.write(json.dumps({"id": c["id"], "date": c["created_at"], "subject": c["subject"], "body": c["body"],
                                "changes": c["changes"]}, ensure_ascii=False) + "\n")
    return {"items": len(snap), "editions": len(eds), "state": len(keys), "history": len(sets)}


def export_zip(store: Store, zip_base: Path) -> Path:
    """Export to a temporary folder next to `zip_base` and zip it; returns the .zip path."""
    tmp = zip_base.with_name(zip_base.name + "-files")
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        export_files(store, tmp)
        return Path(shutil.make_archive(str(zip_base), "zip", tmp))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
