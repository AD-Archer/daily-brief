# Notes for AI agents working on this repo

This project is meant to be extended by AI. Most changes should be **config or prompt edits, not code**.

## Architecture (src/kindle_update/)
- `config.py`: loads `config.yaml` + `.env`; `${VAR}` / `${VAR:-default}` expansion; `gh auth token` fallback for GITHUB_TOKEN.
- `mcp_hub.py`: connects every `mcp_servers` entry (stdio / streamable HTTP / SSE) in its own task; exposes tools as
  OpenAI function tools named `<server>__<tool>`. A server that fails is recorded in `hub.errors`, never fatal.
  Uses MCP Python SDK **2.x** (`streamable_http_client`, `input_schema`, `is_error`, `structured_content`).
- `generators/`: zero-token sections in plain Python (`weather`, `phantom`, `sports`, `news`). A module defines
  NAME, DESCRIPTION, DEFAULT_OPTIONS and `async build(ctx) -> list[Card]`; ctx can call MCP tools directly
  (`ctx.tool(...)`), fetch images and keep day-over-day state. User generators go in `<project>/generators/`.
  **Prefer a generator over an AI section whenever the data is structured.**
- `history.py`: content version control in `data/history.git` (separate from the code repo; tracks `sections/` and
  `config.yaml`, never `.env`). The web app autosaves and `AutoCommitter` batches saves into one commit after 20s of
  quiet, with a message written by the `utility` model. API: `/api/history`, `/api/history/<sha>`, `/api/history/restore`.
- Model roles (`config.role_model`): `llm.roles.{reporter,editor,designer,utility}` fall back to `llm.model`. A
  section's model resolves as section `model:` → its page's `model:` (pages.yaml) → reporter role → default.
- Generators declare `OPTIONS_SCHEMA` (field types: text, number, bool, select, tags, list, places, teams, server,
  date) so the UI can render a form; keep it in sync with DEFAULT_OPTIONS when adding options.
- `paper_mcp.py`: the newspaper's own MCP server (read_paper, list/get/update/create/delete_section, set_pages,
  run_sections, get_itinerary, update_stay, scan_travel, list_history, restore_version…). Served at `/mcp/` by
  `serve` and over stdio by `kindle-update mcp`. The in-app Ask chat (`/api/chat`) uses the same tools in-process,
  so add capabilities there once. Sync tools run in worker threads: use the thread-safe `on_change` hook.
- `travel.py` + `itinerary.py`: weekly calendar scan → `sections/itinerary.yaml` (flights parsed exactly, other trips
  via the utility model). Stays are detected/confirmed/edited/dismissed; scans keep the reader's decisions. The
  weather generator prefers the reviewed itinerary over its own calendar guesses.
- Scheduler (in `web.py`): `schedule.build` ("06:30", daily) and `schedule.travel_scan` ("sun 18:00") in config.
- `designer.py`: the section designer (one LLM call): drafts/edits a section from a plain request, or suggests ideas,
  using only real tools/generators. Validated before it reaches the UI.
- `builtin_tools.py`: keyless tools (weather via Open-Meteo, RSS). Server name `builtin`. Keep this tiny:
  anything needing an account belongs in an MCP server.
- `agent.py`: plain tool-calling loop over any OpenAI-compatible `chat.completions` endpoint.
- `editor.py`: `Newsroom` runs one agent per `sections/*.md` (in parallel), then a front-page pass
  (headline, dek, lead card). Agents must reply with `{"cards": [...]}` JSON.
- `models.py`: `Card` / `Edition`. Renderers only see these.
- `pipeline.py`: build → save → render → send, shared by the CLI and web. `--only` re-runs sections and merges them into
  today's saved edition, then rewrites the front page.
- `web.py`: Starlette app. `/` = static `output/`, `/settings/` = built React UI, `/api/*` = JSON API (settings, sections,
  LLM model list/test, MCP test, build jobs, send). Optional `ADMIN_TOKEN` guards `/api`.
- `settings.py`: comment-preserving config.yaml writes (ruamel), `.env` edits, section file CRUD.
- `web/`: React + Vite + TS editor built on Mantine 7 + Tabler icons (no emoji anywhere, in the UI or the paper).
  Design tokens in `web/src/theme.ts` (proof paper, ink navy, proof red for errors, highlighter yellow only for
  "needs your eyes"); Literata for headings/paper text, Instrument Sans for UI. `npm run build` → `src/kindle_update/webui/dist` (gitignored).
- `render.py` + `templates/`: Jinja → web HTML, EPUB (ebooklib), RSS, OPDS. All output is static in `output/`;
  saved editions are JSON in `data/editions/`.

## Common tasks
- **New data source** → add to `mcp_servers` in config.yaml, then run `uv run kindle-update tools` to verify it connects.
  Use `tools: [...]` to allowlist only what sections need (small models get confused by 50+ tools).
- **Content layout** → `sections/pages.yaml` lists the paper's pages (My Day, Work, The News, Sports); each
  `sections/*.md` picks one with `page:`. A section is either `generator: <name>` + `options:`, or an AI agent with
  `servers:`/`tools:` ("server.tool" names or globs), optional `instructions:` and `model:`.
- **New section** → the Sections tab's "Design with AI", or copy `sections/_template.md`.
- **Test one section cheaply** → `uv run kindle-update build --only 30-work`.
- **Iterate on the look without AI calls** → `uv run kindle-update render`.
- **UI change** → edit `web/src`, then `cd web && npm run build` (typechecks first).

## Rules
- Never put secrets in config.yaml or section files; reference `${ENV_VARS}` that live in `.env`.
- Keep the EPUB CSS e-ink-safe: no flex/grid/columns, greyscale only.
- The agent prompts forbid inventing facts; keep that guarantee when editing prompts.
