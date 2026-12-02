# kindle-update

A daily newspaper for your e-reader, written by AI agents that read your MCP servers.

```
sections (data/paper.db) ──► one agent per section ──► MCP servers (homeserver, GitHub, …) + builtin weather/RSS
                                   │
                                   ▼
                   front-page editor writes headline + "Today at a glance"
                                   │
                                   ▼
   output/  editions/DATE.html · DATE.epub · DATE.pdf · DATE.cover.jpg · feed.xml (RSS) · opds.xml (OPDS) · index.html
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
- **Backup**: the server snapshots the database every night (the `backup` job, default `every day at 3:00`) to
  `data/backups/paper-YYYY-MM-DD.db` with SQLite's online backup, keeping 14 daily and 8 weekly snapshots.
  `GET /api/backups` lists them, `POST /api/backups` takes one now. `kindle-update export DIR` writes everything out
  as plain files (YAML/Markdown/JSON, history as `data/history.jsonl`); `GET /api/export` returns the same as a zip,
  and the `export` job writes one to `data/backups/exports/`.
- **Restore**: `POST /api/backups/restore {"name": "paper-2026-12-01.db"}` swaps in a snapshot while the server
  runs (the current database is snapshotted first as `…-pre-restore.db`; job tokens stay as they are now).
  `kindle-update import-files DIR` loads an export (or the old file layout) into an empty database; add `--replace`
  to wipe the current one first.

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

Models can be split by job (AI model tab): reporters, front-page editor, section designer, and a small/cheap model
for chores like commit messages. Pages and sections can pick their own model too.

Values written as `${VAR}` in the settings are edited in `.env` (secrets are write-only); saving keeps the YAML's
comments.

## Running it: jobs, schedules, alerts

`serve` runs everything on its own schedule, so no cron is needed. Each job has a plain-English schedule under
`schedule:` in the settings (`PUT /api/jobs/<job>/schedule {"schedule": "..."}` checks and saves one):

```yaml
schedule:
  build: "weekdays 6:30, weekends 8:00"   # the morning paper (sent to the Kindle when delivery is on)
  travel_scan: "sun 18:00"
  backup: "every day at 3:00"              # the default when not set
  send: "off"
  export: "1st of the month 8:00"
```

Understood: `06:30`, `6:30pm`, `noon`, `every day at 6:30`, `weekdays`, `weekends`, `mon-fri`, `mon, wed and fri`,
`every day at 6:30 except sundays`, `1st of the month`, `the 1st and 15th`, `last day of the month`,
`first monday of the month`, `every 6 hours`, `hourly`, `off`. When two parts cover the same day, the more specific
one wins: `every day at 6:30, sundays 9:00` builds at 9:00 on Sundays. `POST /api/jobs/schedule/preview
{"job": "build", "schedule": "..."}` shows what a schedule means and its next runs.

**Travel-aware**: the build follows the reviewed itinerary. While you're away, times are local to where you are
(the place's timezone comes from the weather generator's Open-Meteo geocoding). On a day you fly, the build runs at
least 90 minutes before the first departure if that's earlier than usual (connections don't count). `GET /api/jobs`
shows each job's schedule, last and next run, and `travel.effective_timezone` for today.

**Jobs** (`GET /api/jobs`, runs at `GET /api/jobs/runs`): `build`, `sections` (`only=slug,slug`), `send`,
`travel_scan`, `backup`, `export`. Every run is recorded with its trigger (schedule, ui, api, mcp), status, log tail
and error. Start one from anywhere with a **job token** (separate from the admin token; create one with
`POST /api/jobs/tokens {"name": "iPhone", "jobs": ["build"]}`, it's shown once; list with `GET /api/jobs/tokens`,
revoke with `DELETE /api/jobs/tokens/<id>`):

```sh
curl -X POST -H "Authorization: Bearer kut_…" "http://<server>:8080/api/jobs/build/run?wait=30"
# a one-tap bookmark / iOS Shortcut ("Get contents of URL"); add &format=json for JSON, &wait=20 to wait for it
http://<server>:8080/run/build?token=kut_…
http://<server>:8080/run/sections?only=45-sports&token=kut_…
```

A job token also works for the clipping link and KOReader highlights below (scope names `clippings`, `highlights`).

**Backup models**: when a model fails with an error another model could avoid (5xx, 429, 402, timeouts, unknown
model, no tool support), the next one in its role's list answers instead. The build log and the section's notes
say which model answered.

```yaml
llm:
  fallbacks:
    reporter: [openai/gpt-5-mini, google/gemini-2.5-flash]
    default: [openai/gpt-5-mini]          # after the role's own list, for every role
```

With nothing set, reporters and the designer fall back to models that passed the tool-calling test in the AI model tab.

**Alerts** via [ntfy](https://ntfy.sh) (off until a URL is set; `POST /api/alerts/test` sends a test):

```yaml
alerts:
  ntfy:
    url: ${NTFY_URL}            # e.g. https://ntfy.sh/your-private-topic, set in .env
    token: ${NTFY_TOKEN}        # optional, for protected topics
    on_failure: true            # a build or another job failed
    on_source_offline: true     # an MCP server was unreachable during a build (once a day per server)
    on_model_failover: true     # a backup model had to answer
    on_ready: true              # "The Daily Brief is ready" with the headline
```

## Security

`/api` and `/mcp` need `Authorization: Bearer <ADMIN_TOKEN>`. If `.env` has no `ADMIN_TOKEN` on first start, the
server makes one and writes it there (it only says that it did, and where; the editor asks for it once). For a
server only you can reach, `ADMIN_TOKEN=off` turns the check off; the server then warns in its log (and in
`security.warning` from `GET /api/settings` and `/api/jobs`) if it listens beyond localhost or a private network.
The paper, `/editions`, the feeds and `GET /api/health` stay public, so e-readers and health checks work.

## Docker

```sh
docker compose up -d --build                         # http://<host>:8080/  (editor at /settings/)
docker compose exec paper grep ADMIN_TOKEN /paper/.env   # the generated admin token
```

The image builds the editor with Node, then installs the app with uv into a slim Python image and runs as a non-root
user on port 8080. Everything the paper keeps (`data/paper.db`, `data/backups/`, `output/` and `.env`) lives in the
named volume `paper` at `/paper`. Set `TZ` and the `LLM_*` values in `docker-compose.yml` (or a `.env` next to it);
values saved in the editor go to `/paper/.env` and win over those. The health check calls `/api/health`.

The UI's source is in `web/`. Build it once with `cd web && npm install && npm run build` (output goes to
`src/kindle_update/webui/dist`). For UI development, run `kindle-update serve` and `npm run dev` (Vite on :5173 proxies
to :8080).

On the e-reader:
- **KOReader**: add an OPDS catalog pointing at `http://<server>:8080/opds.xml`, or use the RSS feed `feed.xml`.
- **Kindle (stock)**: `kindle-update build --send` emails the EPUB to your `@kindle.com` address
  (add the SMTP sender to Amazon's *Approved Personal Document E-mail List*). Scheduled builds send it
  automatically when delivery is on.

- **Kobo / Boox**: the EPUB is EPUB 3 with an EPUB 2 NCX and guide, a cover page and `dc:date`, and passes
  `epubcheck`; copy it over USB, or use the OPDS catalog in KOReader or Boox's NeoReader.
- **Print / reMarkable**: each edition is also a PDF (`editions/DATE.pdf`), linked from the paper, the archive and
  both feeds.

### Formats

| Output | Notes |
|--------|-------|
| `DATE.html` | The web edition (laptop and phone). |
| `DATE.epub` | E-readers. Photos are greyscale JPEG; the reader's own font and size win. |
| `DATE.cover.jpg` | The day's front page as a cover (also the OPDS thumbnail). Set in Literata, bundled in `src/kindle_update/fonts/` (SIL OFL). |
| `DATE.pdf` | Printing. `paper.pdf: letter` (default, two columns), `a5`, or `off`. Running header with the paper's name and date, page numbers, a contents list with page numbers. |

`paper.language` (default `en`) sets the EPUB's and PDF's language.

Cards carry a **changed since yesterday** status. A small outlined word before the title says *Updated* or *New*
(*New* only in sections that also have cards from yesterday). Cards unchanged since yesterday fold into an
"Unchanged since yesterday" list at the end of their section (open each one on the web), except must-see cards
(priority 1), which stay in full marked *Unchanged*.

The PDF is made with [WeasyPrint](https://weasyprint.org), which needs Pango at runtime. In a Debian-based image:

```dockerfile
RUN apt-get update && apt-get install -y --no-install-recommends \
      libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 libjpeg62-turbo fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
```

On a Mac, `brew install pango`; without it a local Chrome is used for the PDF instead, and with neither the PDF is
skipped (a warning in the log) and everything else is still built.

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
| Change the look              | `src/kindle_update/templates/` (`style.css` web, `epub.css` e-reader, `print.css` PDF); the cover in `cover.py` |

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
  `http://<server>:8080/api/clippings/add?url=<Shortcut Input>&token=<a job token>` (or the admin token). The article is fetched right
  away and printed in full by a section with `generator: clippings` (options: `max_per_edition`, `max_words`).
- **KOReader highlights**: KOReader's Exporter plugin can send highlights to Readwise, and this server speaks that
  API. KOReader has the Readwise address built in, so point it here once by editing
  `plugins/exporter.koplugin/target/readwise.lua` on the device: replace `https://readwise.io/api/v2/highlights`
  with `http://<server>:8080/api/v2/highlights` (or ship the same change as a user patch in `koreader/patches/`).
  Then in KOReader's Export highlights menu, enable Readwise, set its authorization token (your `ADMIN_TOKEN`, any
  text if none is set) and export. Read them back at `GET /api/highlights`.

Commands: `build [--only work,world] [--send] [--fresh]`, `render [--date]` (re-render without AI), `tools`, `serve`, `send`,
`mcp`, `scan-travel`, `export DIR`, `import-files [DIR] [--replace]`, `add-recipes [NAME...] [--list]`.
