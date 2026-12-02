"""kindle-update CLI.

  kindle-update build [--only work,world] [--send] [--fresh]
                                                     research + write + render today's edition
  kindle-update render [--date YYYY-MM-DD]           re-render a saved edition (no AI calls)
  kindle-update tools                                connect to MCP servers and list their tools
  kindle-update serve [--port 8080]                  serve the paper + settings UI (/settings/)
  kindle-update send [--date YYYY-MM-DD]             email an edition's EPUB to your Kindle
  kindle-update export DIR                           write all content, settings and history out as plain files
  kindle-update import-files [DIR] [--replace]       load plain files (an export, or the old layout) into the database
  kindle-update add-recipes [NAME...] [--list]       add ready-made sections (trip briefing, meeting prep, puzzles...)

Everything lives in data/paper.db next to the config path's folder (the project root).
"""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from .config import load_config
from .render import load_edition, render_edition


def main(argv: list[str] | None = None) -> None:
    import logging

    logging.getLogger("mcp").setLevel(logging.ERROR)  # e.g. harmless "Session termination failed: 202"
    p = argparse.ArgumentParser(prog="kindle-update", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-c", "--config", default="config.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--only", help="comma-separated section slugs (file names without .md)")
    b.add_argument("--send", action="store_true", help="also email the EPUB to your Kindle")
    b.add_argument("--fresh", action="store_true", help="rewrite every AI section (don't reuse unchanged ones)")
    r = sub.add_parser("render")
    r.add_argument("--date")
    sub.add_parser("tools")
    sub.add_parser("mcp", help="run the newspaper MCP server over stdio")
    sub.add_parser("scan-travel", help="scan the calendar for trips now")
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8080)
    s.add_argument("--host", default="0.0.0.0")
    d = sub.add_parser("send")
    d.add_argument("--date")
    e = sub.add_parser("export", help="write everything out as plain files (a backup)")
    e.add_argument("dir")
    i = sub.add_parser("import-files", help="load plain files into the database")
    i.add_argument("dir", nargs="?", default=None, help="folder with config.yaml, sections/, data/ (default: project root)")
    i.add_argument("--replace", action="store_true", help="wipe what the database holds first")
    ar = sub.add_parser("add-recipes", help="add ready-made sections that are missing (never overwrites)")
    ar.add_argument("names", nargs="*", help="recipe names (default: all)")
    ar.add_argument("--list", action="store_true", help="list the recipes and whether the paper has them")
    args = p.parse_args(argv)

    if args.cmd == "add-recipes":
        _add_recipes(Path(args.config).resolve(), args.names, args.list)
        return
    if args.cmd == "import-files":
        _import_files(Path(args.config).resolve(), args.dir, args.replace)
        return
    cfg = load_config(args.config)

    if args.cmd == "build":
        from .pipeline import build_edition

        only = [x.strip() for x in args.only.split(",")] if args.only else None
        asyncio.run(build_edition(cfg, only, args.send, fresh=args.fresh))

    elif args.cmd == "render":
        out = render_edition(cfg, load_edition(cfg, args.date))
        print(f"{out['html']}\n{out['epub']}")

    elif args.cmd == "mcp":
        _stdio_mcp(Path(args.config).resolve())

    elif args.cmd == "scan-travel":
        from .travel import scan

        r = asyncio.run(scan(cfg))
        for st in r["stays"]:
            print(f"{st['from']} → {st['to']}  {st['place']}  [{st['status']}]  {st.get('source', '')}")

    elif args.cmd == "tools":
        asyncio.run(_list_tools(cfg))

    elif args.cmd == "serve":
        _serve(args.config, args.host, args.port)

    elif args.cmd == "send":
        _send(cfg, args.date)

    elif args.cmd == "export":
        from .backup import export_files
        from .store import open_store

        try:
            n = export_files(open_store(Path(cfg["_root"])), Path(args.dir))
        except ValueError as err:
            raise SystemExit(str(err)) from err
        print(f"Exported {n['items']} items, {n['editions']} editions, {n['state']} state entries and "
              f"{n['history']} history entries to {args.dir}")


def _add_recipes(config_path: Path, names: list[str], list_only: bool) -> None:
    from .history import ContentHistory
    from .recipes import add_recipes, list_recipes
    from .settings import SettingsStore

    settings = SettingsStore(config_path.parent, config_path)
    if list_only:
        for r in list_recipes(settings.list_sections()):
            print(f"{'[added] ' if r['added'] else '        '}{r['name']:18} {r['slug']:22} {r['page']:20} "
                  f"{r['written_by']:12} {r['runs']}")
        return
    history = ContentHistory(settings.db)
    history.ensure()
    try:
        result = add_recipes(settings, names or None)
    except ValueError as err:
        raise SystemExit(str(err)) from err
    if result["added"] and history.stage():
        history.commit("Add recipes: " + ", ".join(result["added"]))
    for page in result["pages_added"]:
        print(f"page added: {page}")
    for slug in result["added"]:
        print(f"added: {slug}")
    for line in result["skipped"]:
        print(f"skipped: {line}")
    if not result["added"]:
        print("Nothing to add.")


def _import_files(config_path: Path, src: str | None, replace: bool) -> None:
    from .backup import first_run
    from .store import Store, db_path

    root = config_path.parent
    src_dir = Path(src).resolve() if src else root
    store = Store(db_path(root))
    if store.has_content():
        if not replace:
            raise SystemExit(f"{store.path} already has content. Pass --replace to wipe it and import {src_dir}.")
        store.clear()
    first_run(store, src_dir, config_path if not src else None)


def _send(cfg, date: str | None) -> None:
    from .pipeline import send_latest

    print(f"Sent {send_latest(cfg, date)} to Kindle.")


async def _list_tools(cfg) -> None:
    from .mcp_hub import MCPHub

    async with MCPHub(cfg.get("mcp_servers")) as hub:
        for server, tools in hub.tools.items():
            print(f"\n{server} ({len(tools)} tools)")
            for t in tools:
                first = (t.description or "").strip().splitlines()[0][:90] if t.description else ""
                print(f"  {t.tool:40} {first}")
        for server, err in hub.errors.items():
            print(f"\n{server}: FAILED: {err}")


def _stdio_mcp(config_path: Path) -> None:
    """The newspaper MCP server over stdio, for Claude Desktop/Code and other MCP clients."""
    from .history import ContentHistory, fallback_message
    from .mcp_hub import MCPHub
    from .paper_mcp import PaperHooks, build_paper_mcp
    from .pipeline import build_edition
    from .travel import scan

    history = ContentHistory(config_path.parent)
    history.ensure()

    def on_change() -> None:
        if history.stage():
            history.commit(fallback_message(history.staged_files()) + " (via MCP)")

    async def start_build(only):
        ed = await build_edition(load_config(config_path), only, log=lambda m: None)
        return f"Built {ed.date}: {ed.headline}"

    async def catalog():
        servers = load_config(config_path).get("mcp_servers") or {}
        async with MCPHub(servers, verbose=False) as hub:
            return {n: {"ok": True, "tools": [{"name": t.tool, "description": t.description} for t in ts]}
                    for n, ts in hub.tools.items()}

    build_paper_mcp(PaperHooks(
        config_path=config_path, on_change=on_change, start_build=start_build,
        build_status=lambda: {"running": False}, tool_catalog=catalog,
        scan_travel=lambda: scan(load_config(config_path)),
    )).run("stdio")


def _serve(config_path: str, host: str, port: int) -> None:
    import uvicorn

    from .web import create_app

    print(f"Paper:    http://{host}:{port}/   (OPDS /opds.xml, RSS /feed.xml)")
    print(f"Settings: http://{host}:{port}/settings/", flush=True)
    uvicorn.run(create_app(Path(config_path), host=host), host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
