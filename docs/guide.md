# Guide

The full reference. The [README](../README.md) has the short version.

## Where your data lives

Everything you write or configure (settings, sections, pages, the travel itinerary, built editions, generator state
and the version history) lives in one SQLite file, **`data/paper.db`**. Secrets stay in `.env`; settings refer to
them as `${VAR}`. `output/` only holds rendered files and can be rebuilt with `daily-brief render`.

- **First start**: if the database is empty, it imports an existing `config.yaml`, `sections/`, `data/editions/`,
  `data/state/` and the old `data/history.git` (history included). Those files are left in place but no longer read.
  With nothing to import, a new paper starts from the examples in `src/daily_brief/seed/`.
- **Backup**: the server snapshots the database every night (the `backup` job, default `every day at 3:00`) to
  `data/backups/paper-YYYY-MM-DD.db` with SQLite's online backup, keeping 14 daily and 8 weekly snapshots.
  `GET /api/backups` lists them, `POST /api/backups` takes one now. `daily-brief export DIR` writes everything out
  as plain files (YAML/Markdown/JSON, history as `data/history.jsonl`); `GET /api/export` returns the same as a zip,
  and the `export` job writes one to `data/backups/exports/`.
- **Restore**: `POST /api/backups/restore {"name": "paper-2026-12-01.db"}` swaps in a snapshot while the server
  runs (the current database is snapshotted first as `…-pre-restore.db`; job tokens stay as they are now).
  `daily-brief import-files DIR` loads an export (or the old file layout) into an empty database; add `--replace`
  to wipe the current one first.

## Settings UI

`daily-brief serve` also hosts a React control room at **`/settings/`**:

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
# or locally over stdio:  daily-brief mcp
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

Images are published to `ghcr.io/ad-archer/daily-brief` for linux/amd64 and linux/arm64. On a server, put
[`docker-compose.yml`](../docker-compose.yml) and a `.env` (from `.env.example`) in an empty folder:

```sh
docker compose up -d                                       # http://<host>:8080/  (editor at /settings/)
docker compose exec paper grep ADMIN_TOKEN /paper/.env     # the generated admin token
docker compose pull && docker compose up -d                # update
```

Each GitHub release attaches a `docker-compose.yml` pinned to that version. While the package is private, log the server in once with
`docker login ghcr.io -u <github-user>` and a token that has `read:packages`. The image runs as a non-root user on
port 8080 (`PORT` in `.env` changes the host port). Everything the paper keeps (`data/paper.db`, `data/backups/`,
`output/` and the editor's `.env`) lives in the named volume `paper` at `/paper`. The `.env` next to the compose file
is passed in, and values saved in the editor go to `/paper/.env` and win over it. The health check calls `/api/health`.

**Releases**: every push to `main` runs the tests, then builds a new image (`:latest`, `:main`, `:sha-<commit>`,
`:X.Y.Z`, `:X.Y`) and creates a GitHub release `vX.Y.Z` with a pinned compose file. Each push gets the next patch
version (0.1.0, 0.1.1, …); change `version` in `pyproject.toml` to start a new minor or major (e.g. `0.2.0`). Servers
on `:latest` pick it up with `docker compose pull && docker compose up -d`. To build locally:
`docker build -t ghcr.io/ad-archer/daily-brief:latest .`

The UI's source is in `web/`. Build it once with `cd web && npm install && npm run build` (output goes to
`src/daily_brief/webui/dist`). For UI development, run `daily-brief serve` and `npm run dev` (Vite on :5173 proxies
to :8080).

On the e-reader:
- **KOReader**: add an OPDS catalog pointing at `http://<server>:8080/opds.xml`, or use the RSS feed `feed.xml`.
- **Kindle (stock)**: `daily-brief build --send` emails the EPUB to your `@kindle.com` address
  (add the SMTP sender to Amazon's *Approved Personal Document E-mail List*). Scheduled builds send it
  automatically when delivery is on.

- **Kobo / Boox**: the EPUB is EPUB 3 with an EPUB 2 NCX and guide, a cover page and `dc:date`, and passes
  `epubcheck`; copy it over USB, or use the OPDS catalog in KOReader or Boox's NeoReader.
- **Print / reMarkable**: each edition is also a PDF (`editions/DATE.pdf`), linked from the paper, the archive and
  both feeds.

### Formats

| Output | Notes |
|--------|-------|
| `ID.html` | The web edition (laptop and phone). |
| `ID.epub` | E-readers. Photos are greyscale JPEG; the reader's own font and size win. |
| `ID.cover.jpg` | The day's front page as a cover (also the OPDS thumbnail). Set in Literata, bundled in `src/daily_brief/fonts/` (SIL OFL). |
| `ID.pdf` | Printing. `paper.pdf: letter` (default, two columns), `a5`, or `off`. Running header with the paper's name and date, page numbers, a contents list with page numbers. |

**Several editions a day.** Each full build is a new edition: the first of the day keeps the plain date
(`2026-12-02.epub`), later ones are `2026-12-02-v2.epub`, `-v3`… with "Edition 2" on the masthead, the cover and in
the OPDS catalog and feed. Re-running single sections (`build --only`, the Run button) updates the latest edition in
place. `render --date 2026-12-02` re-renders that day's latest edition; `--date 2026-12-02-v1` a specific one.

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
| Change the look              | `src/daily_brief/templates/` (`style.css` web, `epub.css` e-reader, `print.css` PDF); the cover in `cover.py` |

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

`daily-brief add-recipes` adds any of these that the paper doesn't have yet (pages are created when missing;
existing sections are never overwritten, so it is safe to run again). `--list` shows them, and names pick some:
`daily-brief add-recipes puzzle comics`. The Ask chat and MCP clients can do the same with `list_recipes` /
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
| `your-feeds`        | Your Reading       | every day                     | `feeds` generator + utility model   |
| `research-leads`    | Work               | every day                     | `research` generator (bot runs 1:00)|

Phantom (review queue over 30 days) and sports (games over .500) also print small greyscale charts.

### Saving tokens and watching sections

An AI section whose settings haven't changed first replays its last run's tool calls (no model); if every result is
the same, yesterday's cards are reprinted. `GET /api/health/sections?days=7` shows, per section, how runs went
(ok, empty, failed, skipped, reused), card counts, timings, tokens and which source was at fault. Each card also
carries `status: new | updated | same` compared with the previous edition.

AI sections can search the web without a key: the built-in `web_search` and `fetch_page` tools. `read_editions`
gives them past papers, `get_itinerary` the reviewed travel plans and `feed_unread` / `feed_article` your feeds.

### Your feeds (a built-in RSS reader)

The `feeds` generator is a small RSS reader inside the paper. Add it with `daily-brief add-recipes your-feeds`, or
just ask the Ask chat to "subscribe to <feed URL>" (it adds the section when missing). Subscriptions are the
section's `feeds` list (name + URL) in the Sections tab; `import_opml` (Ask chat / MCP) takes an OPML export from any
reader, as text or a URL.

Each build polls the feeds and looks only at items no edition has printed yet. The `utility` model reads them against
`interests` (plain words: "self-hosting, e-ink; skip product launches") and picks `full_articles` to print whole (the
extracted article text, not rewritten) and `summaries` to summarise in two or three sentences from the article; the
newest of the rest are listed as `headlines`. The counts are filled: when the model picks fewer, the newest items
make up the rest. Each subscription can also say what you care about from that feed (`about`, given to the model)
and how it prints (`mode`): `auto` (the AI decides), `full` (always whole articles, first in line), `summary` or
`headlines`. Everything printed is remembered in the store (`feed_items`), so the
next edition, including a second one the same day, only has new items; rebuilding the same edition can reprint its
own. With `ai_pick: false` (or no model) the newest items print in full and the feeds' own blurbs stand in for
summaries.

AI sections and the Ask chat can read the same items with the built-in `feed_unread`, `feed_article` and
`mark_feed_read` tools; `list_feeds`, `subscribe_feed`, `unsubscribe_feed` and `import_opml` manage subscriptions.

### The research bot

Give it standing tasks in the **Research** view (or ask the Ask chat: "research cheap catering for Phantom in
Burlington"): a title, what you need, the program and where. The `research` job works on every enabled task
(`schedule.research`, every day at 1:00 by default; "every 3 hours" works too) with the `researcher` model role
(falls back to `llm.model`). Each run searches the web, opens pages and saves up to `leads per run` new leads, with
why they fit, a concrete next step, and the pages that show it. It can't make leads up: a lead is only kept when it
opened a page about it, and an email, phone or name is only kept when it is on one of those pages. Nothing is found
twice. Track each lead's status (worth a try, contacted, replied, yes, said no, not useful) and notes in the view or
with the `update_lead` tool, export them as CSV, and add the `research-leads` recipe to print new leads in the paper.
"Effort" (steps per run) is the cost dial.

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
