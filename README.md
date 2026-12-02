# kindle-update

A daily newspaper for your e-reader, written by AI agents that read your MCP servers.

```
sections (data/paper.db) ──► one agent per section ──► MCP servers (homeserver, GitHub, …) + builtin weather/RSS
                                   │
                                   ▼
                   front-page editor writes headline + "Today at a glance"
                                   │
                                   ▼
   output/  editions/DATE.html · editions/DATE.epub · feed.xml (RSS) · opds.xml (OPDS) · index.html
                                   │
                                   └──► optional Send-to-Kindle email
```

## Quick start

```sh
uv sync
cp .env.example .env              # set LLM_BASE_URL / LLM_API_KEY / LLM_MODEL (any OpenAI-compatible endpoint)
uv run kindle-update tools        # check which MCP servers connect and what tools they expose
uv run kindle-update build        # research, write and render today's edition
uv run kindle-update serve        # paper at http://localhost:8080, settings at /settings/
```

## Where your data lives

Everything you write or configure (settings, sections, pages, the travel itinerary, built editions, generator state
and the version history) lives in one SQLite file, **`data/paper.db`**. Secrets stay in `.env`; settings refer to
them as `${VAR}`. `output/` only holds rendered files and can be rebuilt with `kindle-update render`.

- **First start**: if the database is empty, it imports an existing `config.yaml`, `sections/`, `data/editions/`,
  `data/state/` and the old `data/history.git` (history included). Those files are left in place but no longer read.
  With nothing to import, a new paper starts from the examples in `src/kindle_update/seed/`.
- **Backup**: `kindle-update export DIR` writes everything out as plain files (YAML/Markdown/JSON, history as
  `data/history.jsonl`); `GET /api/export` returns the same as a zip. Or copy `data/paper.db` while the server is stopped.
- **Restore**: `kindle-update import-files DIR` loads an export (or the old file layout) into an empty database;
  add `--replace` to wipe the current one first.

## Settings UI

`kindle-update serve` also hosts a React control room at **`/settings/`**:

- **Preview**: build today's edition, watch the agent log live, and view it as the e-reader (EPUB styling) or web version
  at Kindle / Paperwhite / phone sizes. Download the EPUB or send it to your Kindle.
- **Sections**: the paper's pages (My Day, Work, The News, Sports…) and their sections. Each section is either a
  **generator** (plain Python, 0 tokens: weather, phantom, sports, news) or an **AI agent** with its own brief,
  instructions, tool checklist and optional model. **Design with AI** drafts a section from a sentence ("Eagles and
  Arsenal scores"), **Edit with AI** changes one, **Suggest ideas** proposes new ones. **Run section** re-runs just
  that one and shows it beside the editor.
- **AI model**: one searchable picker over your endpoint's models; picking one tests that it can call tools.
- **Sources**: MCP servers and every tool they offer, with checkboxes for what agents may use.
- **Paper & delivery**: title, timezone, base URL, Send-to-Kindle SMTP.
- **History**: every change autosaves and is versioned (batched, with AI-written commit messages); view diffs and
  restore any section, page list or settings file to an earlier version.

**Travel**: a weekly calendar scan finds where you'll be (flights, hotels, trips) and lists it for you to confirm,
fix or ignore; weather follows it. **Ask**: chat with an editor agent that changes the paper for you.

**MCP**: the paper is itself an MCP server, so Claude (or any MCP client) can read and edit it:

```sh
claude mcp add --transport http daily-brief http://<server>:8080/mcp/      # add --header "Authorization: Bearer …" if ADMIN_TOKEN is set
# or locally over stdio:  kindle-update mcp
```

`serve` also runs the schedule from `config.yaml` (`schedule.build`, `schedule.travel_scan`), so no cron is needed.

Models can be split by job (AI model tab): reporters, front-page editor, section designer, and a small/cheap model
for chores like commit messages. Pages and sections can pick their own model too.

Values written as `${VAR}` in the settings are edited in `.env` (secrets are write-only); saving keeps the YAML's
comments. If the server is reachable beyond your LAN, set `ADMIN_TOKEN` in `.env` to lock the `/api` (the paper and
feeds stay public for e-readers).

The UI's source is in `web/`. Build it once with `cd web && npm install && npm run build` (output goes to
`src/kindle_update/webui/dist`). For UI development, run `kindle-update serve` and `npm run dev` (Vite on :5173 proxies
to :8080).

On the e-reader:
- **KOReader**: add an OPDS catalog pointing at `http://<server>:8080/opds.xml`, or use the RSS feed `feed.xml`.
- **Kindle (stock)**: `kindle-update build --send` emails the EPUB to your `@kindle.com` address
  (add the SMTP sender to Amazon's *Approved Personal Document E-mail List*).

Daily, until it moves into Docker:

```cron
30 6 * * *  cd /path/to/kindle-update && uv run kindle-update build --send >> build.log 2>&1
```

## Making it yours

| You want to…                 | Do this                                                                |
|------------------------------|------------------------------------------------------------------------|
| Add a data source            | Add an MCP server under Sources (`mcp_servers:` in the settings)       |
| Add a section                | Sections tab: **Design with AI**, or the `create_section` MCP tool     |
| Change what a section covers | Edit its prompt in plain English                                       |
| Change tone / priorities     | Edit `llm.instructions` in the settings                                |
| A weekly section             | `days: [mon]` in the section's settings (`weekdays: [mon]` still works) |
| A weekday-only page          | `days: weekdays` on the page; `lead_on: weekends` puts a page first then |
| A section only when relevant | `when: {trip_within_days: 7}` (see below); no tokens spent when false  |
| Always rewrite a section     | `reuse_if_unchanged: false` (or `build --fresh` for one build)         |
| Change the look              | `src/kindle_update/templates/` (`style.css` web, `epub.css` e-reader)  |

### Sections that run only when they matter

```yaml
days: weekdays            # or weekends, or [mon, thu]; pages take `days:` too
when:                     # checked before the section runs; if false it simply isn't in the paper
  any:
    - trip_within_days: 7                         # a stay in the reviewed itinerary (not dismissed)
    - meeting_today: {exclude: ["office hours"]}  # a real meeting today (not all-day, declined, focus or travel)
    - weekday: [sat]
    - day_of_month: [1, -1]                       # -1 = last day of the month
```

The build log says why: `[60-trip] skipped: no trip within 7 days`. Combine with `all:`, `any:` and `not:`.

### Ready-made sections

`kindle-update add-recipes` adds any of these that the paper doesn't have yet (pages are created when missing;
existing sections are never overwritten, so it is safe to run again). `--list` shows them, and names pick some:
`kindle-update add-recipes puzzle comics`. The Ask chat and MCP clients can do the same with `list_recipes` /
`add_recipe`.

| Recipe              | Page               | Runs                          | Written by                          |
|---------------------|--------------------|-------------------------------|-------------------------------------|
| `trip-briefing`     | My Day             | `when: {trip_within_days: 3}` | `trip` generator                    |
| `getting-into-town` | My Day             | `when: {trip_within_days: 3}` | small agent (web search)            |
| `meeting-prep`      | My Day             | `when: {meeting_today: ...}`  | agent (calendar, GitHub, web)       |
| `week-in-numbers`   | Work               | `days: [mon]`                 | `week` generator, with a chart      |
| `monthly-money`     | My Day             | `when: {day_of_month: [1]}`   | `money_month` generator, with chart |
| `tonights-watch`    | Life               | weekends and free evenings    | `watch` generator                   |
| `local-events`      | Life               | every day                     | `events` generator                  |
| `week-in-review`    | The Week in Review | `days: [sun]` (page leads)    | agent (past editions, calendar)     |
| `puzzle`            | Back Page          | every day                     | `puzzle` generator                  |
| `comics`            | Back Page          | every day                     | `comics` generator                  |

Phantom (review queue over 30 days) and sports (games over .500) also print small greyscale charts.

### Saving tokens and watching sections

An AI section whose settings haven't changed first replays its last run's tool calls (no model); if every result is
the same, yesterday's cards are reprinted. `GET /api/health/sections?days=7` shows, per section, how runs went
(ok, empty, failed, skipped, reused), card counts, timings, tokens and which source was at fault. Each card also
carries `status: new | updated | same` compared with the previous edition.

AI sections can search the web without a key: the built-in `web_search` and `fetch_page` tools. `read_editions`
gives them past papers and `get_itinerary` the reviewed travel plans.

### Read later and highlights

- **Save an article** for the next paper: `POST /api/clippings` with `{"url": "...", "note": "optional"}`, or from an
  iOS Shortcut (share sheet, "Get contents of URL"):
  `http://<server>:8080/api/clippings/add?url=<Shortcut Input>&token=<ADMIN_TOKEN>`. The article is fetched right
  away and printed in full by a section with `generator: clippings` (options: `max_per_edition`, `max_words`).
- **KOReader highlights**: KOReader's Exporter plugin can send highlights to Readwise, and this server speaks that
  API. KOReader has the Readwise address built in, so point it here once by editing
  `plugins/exporter.koplugin/target/readwise.lua` on the device: replace `https://readwise.io/api/v2/highlights`
  with `http://<server>:8080/api/v2/highlights` (or ship the same change as a user patch in `koreader/patches/`).
  Then in KOReader's Export highlights menu, enable Readwise, set its authorization token (your `ADMIN_TOKEN`, any
  text if none is set) and export. Read them back at `GET /api/highlights`.

Commands: `build [--only work,world] [--send] [--fresh]`, `render [--date]` (re-render without AI), `tools`, `serve`, `send`,
`mcp`, `scan-travel`, `export DIR`, `import-files [DIR] [--replace]`, `add-recipes [NAME...] [--list]`.
