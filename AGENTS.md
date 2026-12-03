# Notes for AI agents working on this repo

This project is meant to be extended by AI. Most changes should be **config or prompt edits, not code**.

## Architecture (src/daily_brief/)
- `store.py`: all content and settings in SQLite, `data/paper.db` (stdlib sqlite3, WAL, `schema_migrations` table;
  add schema changes by appending to `MIGRATIONS`). Tables: documents (config YAML text with comments; pages and
  itinerary JSON), sections (front matter JSON + brief), editions (keyed by id: the date for the day's first build,
  `<date>-v<n>` for later ones; `Edition.version`/`.id`, `next_edition_version`), feed_items (the feed reader), state (generator/scheduler JSON), changesets +
  changes (history), section_runs (per build and section: health + reuse data), clippings, highlights. Write
  migrations with `IF NOT EXISTS` so they survive being reordered in a merge. `open_store(root)` is cached per project and runs the first-run import. Never write content files.
- `backup.py`: first-run import of the old files (config.yaml, sections/, data/editions, data/state, replaying
  data/history.git), seeding from `seed/` on a fresh install, and `export`/`import-files` (plain files, history as
  data/history.jsonl). `GET /api/export` zips an export.
- `config.py`: loads the settings from the store + `.env`; `${VAR}` / `${VAR:-default}` expansion; `gh auth token`
  fallback for GITHUB_TOKEN. The `-c config.yaml` path only locates the project root (and is the first-run import).
- `mcp_hub.py`: connects every `mcp_servers` entry (stdio / streamable HTTP / SSE) in its own task; exposes tools as
  OpenAI function tools named `<server>__<tool>`. A server that fails is recorded in `hub.errors`, never fatal.
  Uses MCP Python SDK **2.x** (`streamable_http_client`, `input_schema`, `is_error`, `structured_content`).
- `generators/`: zero-token sections in plain Python (`weather`, `phantom`, `sports`, `news`, `clippings`, `trip`,
  `week`, `money_month`, `watch`, `events`, `research`, `puzzle` (bundled `words.txt`, `quotes.txt`; cards of kind `puzzle`
  print as a centred block), `comics`, `feeds`). A module defines
  NAME, DESCRIPTION, DEFAULT_OPTIONS and `async build(ctx) -> list[Card]`; ctx can call MCP tools directly
  (`ctx.tool(...)`), fetch images and keep day-over-day state. `ctx.edition` is the id of the edition being built (rebuilding it keeps the id; use it,
  not the date, to remember what was printed) and `ctx.cfg` the full settings. User generators go in `<project>/generators/`.
  **Prefer a generator over an AI section whenever the data is structured.**
- `charts.py`: Pillow line/bar/horizontal-bar charts for e-ink (greyscale JPEG, 600px, no meaning by colour). A
  generator saves one with `ctx.images.save(data)` (`img/chart-<hash>.jpg`) and puts it on a card's `image`.
  `ImageStore.from_url(url, crop=False)` keeps tall images whole (comic strips).
- `recipes.py`: ready-made section definitions with their pages; `daily-brief add-recipes` and the paper MCP's
  `list_recipes`/`add_recipe` add missing ones (never over an existing slug, or a section with the same `recipe:`).
- `history.py`: content version control in the store (never `.env`). Items keep virtual paths like the old files
  (`config.yaml`, `sections/45-sports.md`, `sections/pages.yaml`, `sections/itinerary.yaml`); each change set stores
  before/after text and diffs are made with difflib. The web app autosaves and `AutoCommitter` batches everything
  changed since the last change set after 20s of quiet, with a message written by the `utility` model.
  API: `/api/history`, `/api/history/<id>`, `/api/history/restore`.
- Model roles (`config.role_model`): `llm.roles.{reporter,editor,designer,utility}` fall back to `llm.model`. A
  section's model resolves as section `model:` → its page's `model:` → reporter role → default.
- Generators declare `OPTIONS_SCHEMA` (field types: text, number, bool, select, tags, list, places, teams, server,
  date) so the UI can render a form; keep it in sync with DEFAULT_OPTIONS when adding options.
- `paper_mcp.py`: the newspaper's own MCP server (read_paper, list/get/update/create/delete_section, set_pages,
  run_sections, get_itinerary, update_stay, scan_travel, list_history, restore_version, list_recipes, add_recipe,
  list_feeds, subscribe_feed, unsubscribe_feed, import_opml…). Served at `/mcp/` by
  `serve` and over stdio by `daily-brief mcp`. The in-app Ask chat (`/api/chat`) uses the same tools in-process,
  so add capabilities there once. Sync tools run in worker threads: use the thread-safe `on_change` hook.
- `feeds.py`: the built-in RSS reader. Subscriptions are the `feeds` option of the section using the `feeds`
  generator; items go to `feed_items` with the edition that printed them (`printed_in`), so nothing prints twice.
  `pick` (utility model) chooses whole articles and summaries against the section's `interests`; `summarize` writes
  summaries from the article text only. Builtin tools `feed_unread`/`feed_article`/`mark_feed_read`; paper MCP
  `list_feeds`/`subscribe_feed`/`unsubscribe_feed`/`import_opml`.
- `research.py`: the research bot. Standing tasks (`research_tasks`) are worked on by the `research` job (nightly by
  default, `schedule.research`) with the `researcher` model role: web search + page reading (+ any MCP servers the
  task names) and two tools of its own, `known_leads` and `save_lead`. `LeadDesk` only saves a lead when the agent
  opened a page about it this run, and drops an email/phone/contact name that isn't on a page it opened; leads are
  deduplicated per task by website (or name, for directory sites). The `research` generator prints new leads once
  (`printed_in` = edition id); the Research view (`/api/research…`, CSV export) and paper MCP tools
  (`create_research_task`, `list_leads`, `update_lead`, `run_research`…) manage tasks and lead status.
- `travel.py` + `itinerary.py`: weekly calendar scan → the itinerary document in the store (flights parsed exactly, other trips
  via the utility model). Stays are detected/confirmed/edited/dismissed; scans keep the reader's decisions. The
  weather generator prefers the reviewed itinerary over its own calendar guesses.
- `jobs.py`: the job registry (build, sections, send, travel_scan, research, backup, export; hidden restore) and the
  scheduler. Jobs in the same lane never overlap; every run is a `job_runs` row (trigger schedule/ui/api/mcp/cli,
  status, log tail, error, result). Schedules are `schedule.<job>` in plain English, parsed by `schedule.py` (no LLM;
  extend its tests in tests/test_schedule.py when adding phrases). Scheduler state is the `scheduler` state blob.
- `travelplan.py`: the build schedule follows the reviewed itinerary: times are local to the stay's place (geocoded
  timezone), travel days use where you wake up, and the build moves to 90 min before a first-leg departure.
  The travel scan stores `flights` (dep/arr) in the itinerary for this.
- `auth.py`: ADMIN_TOKEN (generated into .env on first start; `off` disables) for /api and /mcp; job tokens
  (`kut_…`, SHA-256 hashed in `job_tokens`) may only start jobs (`POST /api/jobs/<job>/run`, `GET /run/<job>?token=`)
  and use the clipping/highlight intake; any active job token may also read `GET /api/jobs/status` (no logs), which
  the phone control page (`/control?token=…` → `/settings/#control`) polls. `GET /api/health` is public.
- `fallback.py` + `agent.chat()`: per-role backup models (`llm.fallbacks.<role>` then `.default`; else, for reporter
  and designer, models that passed the tool test). Pass `role=` to `chat()`; `run_agent` defaults to "reporter".
  Failovers go to the caller (`on_failover`), else the build's `fallback.sink`, and to `alerts.py` (ntfy).
- `alerts.py`: ntfy alerts (`alerts.ntfy.url`, toggles on_failure / on_source_offline / on_model_failover /
  on_ready), deduplicated. Build alerts are sent from `pipeline.build_edition`, other jobs' failures from jobs.py.
- `db_backups.py`: SQLite online-backup snapshots in data/backups (14 daily + 8 weekly), restore with a
  pre-restore snapshot. `backup.py` is the plain-file import/export.
- `designer.py`: the section designer (one LLM call): drafts/edits a section from a plain request, or suggests ideas,
  using only real tools/generators. Validated before it reaches the UI.
- `builtin_tools.py`: keyless tools (weather via Open-Meteo, RSS, `web_search` via DuckDuckGo's HTML page cached a
  day in data/cache/search, `fetch_page` readable text via trafilatura, `read_editions` past papers as a digest,
  `get_itinerary` the reviewed stays, `feed_unread`/`feed_article`/`mark_feed_read` the feed reader). Server name `builtin`. Keep this tiny:
  anything needing an account belongs in an MCP server.
- `agent.py`: plain tool-calling loop over any OpenAI-compatible `chat.completions` endpoint; `chat()` adds backup models.
- `editor.py`: `Newsroom` runs one agent per section (in parallel), then a front-page pass
  (headline, dek, lead card). Agents must reply with `{"cards": [...]}` JSON.
- `conditions.py`: `days:` (sections and pages: `weekdays` | `weekends` | `[mon, …]`; sections' older `weekdays:`
  means the same) and sections' `when:` (`trip_within_days`, `meeting_today: {exclude: [...]}`, `weekday`,
  `day_of_month`, `any`/`all`/`not`), checked before a section runs, so a false condition costs no tokens. Skipped
  sections leave no trace in the paper, only "[slug] skipped: <reason>" in the build log. Pages can `lead_on:
  weekends` to move to the front those days; the reporter and front-page prompts say whether it is a weekday or the
  weekend. `--only` ignores `days:` but still checks `when:`.
- `reuse.py`: AI sections record their tool calls (name + args) and a hash of each result in `section_runs`. Next
  build, if the section's config hash is unchanged, the calls are replayed through the hub (no LLM); identical results
  → the previous cards are reprinted (health status `reused`). Volatile response fields (`generated_at`…) are ignored;
  add more per section with `reuse_ignore: [key]`. Calls with dates in their args are never replayed on a later day.
  Off per section with `reuse_if_unchanged: false`, globally with `llm.reuse_if_unchanged: false`, per build with
  `build --fresh`.
- `health.py`: `GET /api/health/sections?days=7` summarises `section_runs` (status ok/empty/failed/skipped/reused,
  cards, seconds, model, tool errors, tokens when the endpoint reports usage) per section, with the source at fault.
- `markers.py`: every new card gets `Card.status` = `new` | `updated` | `same` against the previous edition's cards
  under the same section heading (title + text similarity); `""` = not compared (no earlier edition, the lead).
- `intake.py`: read-later clippings (`POST /api/clippings {url, note}`, or `GET /api/clippings/add?url=&token=` for
  share-sheet Shortcuts) are fetched at intake (trafilatura text, og:image) and printed by the `clippings` generator;
  KOReader highlights arrive on a Readwise-compatible `POST /api/v2/highlights` (`Authorization: Token <ADMIN_TOKEN>`),
  listed at `GET /api/highlights`. `TokenAliases` turns those token forms into a Bearer header before the API auth.
- `models.py`: `Card` / `Edition`. Renderers only see these.
- `pipeline.py`: build → save → render → send, shared by the CLI and web. `--only` re-runs sections and merges them into
  today's saved edition, then rewrites the front page.
- `web.py`: Starlette app. `/` = static `output/`, `/settings/` = built React UI, `/api/*` = JSON API (settings, sections,
  LLM model list/test, MCP test, build jobs, send). The operations endpoints (health, jobs, tokens, schedules,
  backups, alerts) sit together in one block. `AdminAuth` guards `/api` and `/mcp` (see auth.py).
- Docker: `Dockerfile` (node build of web/, then python + uv, non-root, project root /paper as a volume) and
  `docker-compose.yml`.
- CI/CD (`.github/workflows/`): `checks.yml` (pytest + typechecked web build) runs for PRs and branches; `release.yml`
  runs on every main push: a new `ghcr.io/<owner>/daily-brief` image (`:latest` too) and a GitHub release with a
  pinned `docker-compose.yml`, versioned as the next patch (bump `pyproject.toml`'s version for a new minor/major).
- `settings.py`: comment-preserving settings writes (ruamel, on the YAML text in the store; `version` is a revision
  counter for stale-write 409s), `.env` edits, section CRUD.
- `web/`: React + Vite + TS editor built on Mantine 7 + Tabler icons (no emoji anywhere, in the UI or the paper).
  Design tokens in `web/src/theme.ts`, rules in `web/DESIGN.md` (paper and ink, ruled: bordered regions, 2/4/6px radii and no pills, ruled lists; off-white desk, slate-blue accent, red only for errors
  and delete, highlighter yellow only for "needs your eyes"); Literata for headings/paper text, Figtree for UI. `npm run build` → `src/daily_brief/webui/dist` (gitignored).
- `render.py` + `templates/`: Jinja → web HTML, EPUB (ebooklib), RSS, OPDS. All output is static in `output/`;
  saved editions are JSON in the store's `editions` table, and output files are named by edition id
  (`2026-12-02.epub`, `2026-12-02-v2.epub`). Uncropped images (`img/full-`, `img/chart-`) get `.photo.full`: whole,
  centred, full width on e-readers. `render.section_view` decides how Card.status prints
  (marks, the folded "Unchanged since yesterday" list); `pdf.py` renders `print.html`/`print.css` with WeasyPrint
  (`paper.pdf: letter|a5|off`); `cover.py` draws the cover in the bundled Literata (`fonts/`, OFL). Validate EPUB
  changes with `epubcheck`.

## Common tasks
- **New data source** → add to `mcp_servers` in the settings, then run `uv run daily-brief tools` to verify it connects.
  Use `tools: [...]` to allowlist only what sections need (small models get confused by 50+ tools).
- **Content layout** → the pages list holds the paper's pages (My Day, Work, The News, Sports); each section picks
  one with `page:`. A section is either `generator: <name>` + `options:`, or an AI agent with
  `servers:`/`tools:` ("server.tool" names or globs), optional `instructions:` and `model:`.
- **New section** → the Sections tab's "Design with AI", or the `create_section` MCP tool.
- **Back up / inspect content as files** → `uv run daily-brief export DIR`; load with `import-files DIR`.
- **Tests** → `uv run pytest`.
- **Test one section cheaply** → `uv run daily-brief build --only 30-work`.
- **Iterate on the look without AI calls** → `uv run daily-brief render`.
- **UI change** → edit `web/src`, then `cd web && npm run build` (typechecks first).

## Rules
- Never put secrets in the settings or sections; reference `${ENV_VARS}` that live in `.env`.
- Keep the EPUB CSS e-ink-safe: no flex/grid/columns, greyscale only.
- The agent prompts forbid inventing facts; keep that guarantee when editing prompts.
