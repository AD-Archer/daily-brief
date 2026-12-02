# kindle-update

A daily newspaper for your e-reader, written by AI agents that read your MCP servers.

```
sections/*.md ──► one agent per section ──► MCP servers (homeserver, GitHub, …) + builtin weather/RSS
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
cp config.example.yaml config.yaml
cp .env.example .env              # set LLM_BASE_URL / LLM_API_KEY / LLM_MODEL (any OpenAI-compatible endpoint)
uv run kindle-update tools        # check which MCP servers connect and what tools they expose
uv run kindle-update build        # research, write and render today's edition
uv run kindle-update serve        # paper at http://localhost:8080, settings at /settings/
```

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

Values written as `${VAR}` in `config.yaml` are edited in `.env` (secrets are write-only); saving keeps the YAML's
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
| Add a data source            | Add an entry under `mcp_servers:` in `config.yaml`                     |
| Add a section                | Copy `sections/_template.md` to `sections/NN-name.md`                  |
| Change what a section covers | Edit its prompt in plain English                                       |
| Change tone / priorities     | Edit `llm.instructions` in `config.yaml`                               |
| A weekly section             | `weekdays: [mon]` in the section's front matter                        |
| Change the look              | `src/kindle_update/templates/` (`style.css` web, `epub.css` e-reader)  |

Commands: `build [--only work,world] [--send]`, `render [--date]` (re-render without AI), `tools`, `serve`, `send`.
