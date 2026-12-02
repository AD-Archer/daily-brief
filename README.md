# daily-brief

A daily newspaper for your e-reader. AI agents read your MCP servers (calendar, email, GitHub, a homelab…) and the
web, write one card-style edition each morning, and deliver it as an EPUB, a web page, a PDF and an RSS/OPDS feed.

<p>
  <img src="docs/screenshots/cover.jpg" alt="The day's cover" width="260">
  <img src="docs/screenshots/e-reader.png" alt="The edition as an e-reader shows it" width="300">
</p>

![The web edition](docs/screenshots/web.png)

<details>
<summary>The back page: a daily puzzle and comics</summary>

![Back page](docs/screenshots/back-page.png)
</details>

## What it does

- **Sections, grouped into pages.** Each is either a plain Python generator that costs no tokens (weather, sports,
  news, trip briefing, puzzles, comics…) or an AI agent with a brief and a set of MCP tools.
- **Only what matters today.** Sections can run on certain days or only when something is true, like a trip
  within 3 days or a real meeting today. Unchanged sections are reused without calling a model.
- **An editor at `/settings/`.** Design sections with AI, preview the paper as an e-reader shows it, review
  detected travel, view history and roll back, and run jobs, backups and alerts.
- **Runs itself.** Plain-English schedules ("weekdays 6:30, weekends 8:00") follow you across time zones. Backup
  models answer when one fails, and ntfy tells you when something breaks.
- **Everything in one SQLite file** (`data/paper.db`), snapshotted nightly. Secrets stay in `.env`.

## Quick start

```sh
uv sync
cp .env.example .env            # LLM_BASE_URL / LLM_API_KEY / LLM_MODEL: any OpenAI-compatible endpoint
uv run daily-brief tools        # check which MCP servers connect
uv run daily-brief build        # write and render today's edition
uv run daily-brief serve        # paper at http://localhost:8080, editor at /settings/
```

## Deploy on a server

Every push to `main` publishes a new image to `ghcr.io/ad-archer/daily-brief` (amd64 and arm64) and a new
release; each
[release](https://github.com/AD-Archer/daily-breif/releases) attaches this compose file pinned to its version. Save it
as `docker-compose.yml` next to a `.env` copied from [`.env.example`](.env.example), then run `docker compose up -d`.

```yaml
services:
  paper:
    image: ghcr.io/ad-archer/daily-brief:latest
    restart: unless-stopped
    ports:
      - "${PORT:-8080}:8080"
    env_file:
      - path: .env
        required: false
    environment:
      TZ: ${TZ:-America/New_York}
    volumes:
      - paper:/paper
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=4).status == 200 else 1)"]
      interval: 30s
      timeout: 5s
      start_period: 30s
      retries: 3

volumes:
  paper:
```

The admin token for the editor is generated on first start: `docker compose exec paper grep ADMIN_TOKEN /paper/.env`.
Update with `docker compose pull && docker compose up -d`.

## Reading it

- **KOReader**: add the OPDS catalog `http://<server>:8080/opds.xml`, or the RSS feed `feed.xml`.
- **Kindle**: `daily-brief build --send` (or scheduled builds with delivery on) emails the EPUB to your
  `@kindle.com` address.
- **Kobo / Boox**: the EPUB passes `epubcheck`; copy it over or use the OPDS catalog.
- **Phone or laptop**: the web edition. **Print**: the PDF.

## More

[docs/guide.md](docs/guide.md) covers settings, schedules, job tokens, alerts, security, formats, conditional
sections, ready-made sections, read-later clippings and KOReader highlights. Architecture notes are in
[AGENTS.md](AGENTS.md).
