"""Ready-made sections ("recipes") that can be added to a paper in one go, each with its page.

`daily-brief add-recipes [names...]` and the paper MCP's `add_recipe` add any that are missing. A recipe is never
added over an existing section with the same slug, or over one created from the same recipe (meta `recipe:`), so
running it again changes nothing. Pages a recipe needs are created (appended) when missing; existing pages are left
alone.
"""

from __future__ import annotations

from typing import Any

from .conditions import describe_days

PAGES: dict[str, dict[str, Any]] = {
    "day": {"id": "day", "title": "My Day"},
    "work": {"id": "work", "title": "Work"},
    "life": {"id": "life", "title": "Life"},
    "review": {"id": "review", "title": "The Week in Review", "lead_on": ["sun"]},
    "reading": {"id": "reading", "title": "Your Reading"},
    "back": {"id": "back", "title": "Back Page"},
}

NO_INVENTION = ("Use only what the tools return. If a fact is not in a tool result, leave it out rather than "
                "guessing.")
LOCAL_TIMES = ("Calendar times ending in Z are UTC: convert every time to the reader's timezone and write it like "
               "7:30 PM, never as UTC or 24-hour time.")

RECIPES: list[dict[str, Any]] = [
    {
        "name": "trip-briefing",
        "slug": "07-trip-briefing",
        "description": "Flights there and back in both timezones, connections, weather and packing, time difference, "
                       "money and plugs for the next trip. Generator, no AI.",
        "page": "day",
        "meta": {"title": "Trip briefing", "order": 7, "generator": "trip",
                 "when": {"trip_within_days": 3},
                 "options": {"within_days": 3, "home": "Burlington, Vermont", "units": "fahrenheit",
                             "skip_calendars": ["NBA", "Sure Bills"]}},
        "prompt": "",
    },
    {
        "name": "getting-into-town",
        "slug": "08-getting-into-town",
        "description": "One short card on getting from the destination airport into the city (web search), printed "
                       "under the trip briefing.",
        "page": "day",
        "meta": {"title": "Trip briefing", "order": 8, "max_cards": 1, "max_images": 0, "max_steps": 6,
                 "when": {"trip_within_days": 3},
                 "tools": ["builtin.get_itinerary", "builtin.web_search", "builtin.fetch_page"],
                 "servers": ["builtin"],
                 "instructions": "One card only, titled like \"From Dublin Airport into the city\". Three or four "
                                 "bullets: the best option first, each with how long it takes, what it costs, how "
                                 "late it runs and where to catch it. Give prices in the local currency. Skip "
                                 "this entirely (return no cards) if the trip is to the reader's home or the "
                                 "itinerary shows no trip in the next three days. " + NO_INVENTION},
        "prompt": "Look up the reader's next trip with get_itinerary (the stay that starts soonest, today or later). "
                  "Work out the main airport for that destination and search the web for how to get from that "
                  "airport into the city centre: airport buses or express coaches, trains or trams, taxis and "
                  "ride-hailing. Prefer the airport's or transit operator's own pages (open one with fetch_page "
                  "to confirm fares and hours). Write a short, practical note for someone landing there tired.",
    },
    {
        "name": "meeting-prep",
        "slug": "12-meeting-prep",
        "description": "For each real meeting today: who's in it, what it's about, related GitHub work and anything "
                       "worth knowing about unfamiliar people or companies.",
        "page": "day",
        "meta": {"title": "Meeting prep", "order": 12, "max_cards": 4, "max_images": 0, "max_steps": 16,
                 "when": {"meeting_today": {"exclude": ["office hours"]}},
                 "tools": ["homeserver.caldav_list-calendars", "homeserver.caldav_list-events",
                           "github.search_pull_requests", "github.search_issues", "github.pull_request_read",
                           "homeserver.mail_*", "homeserver.gmail_*", "homeserver.email_*",
                           "builtin.web_search", "builtin.fetch_page"],
                 "servers": ["homeserver", "github", "builtin"],
                 "instructions": "One card per meeting, in time order, titled with the start time and the meeting "
                                 "name (\"2:30 PM: Phantom review sync\"). Body: what it is about in one or two "
                                 "sentences, then what to bring or decide. Items: the people (name, and for anyone "
                                 "outside Hack Club a few words on who they are), then at most three related pull "
                                 "requests or issues as \"repo#123 title (state)\", then any recent email thread. "
                                 "Leave out office hours, focus blocks, flights, all-day events, declined events "
                                 "and anything that has already ended. Never print meeting links, dial-in numbers "
                                 "or passcodes. If there is no real meeting left today, return no cards. "
                                 + LOCAL_TIMES + " " + NO_INVENTION},
        "prompt": "Prepare me for today's meetings.\n\n"
                  "1. List my calendars (caldav_list-calendars), skipping \"NBA\" and \"Sure Bills\", and read "
                  "today's events from each (caldav_list-events, start and end covering today in my timezone). "
                  "Keep real meetings: timed events with other people or a clear agenda. Recurring team meetings "
                  "count; office hours, focus time and travel do not.\n"
                  "2. For each meeting, read its description and attendees: who is in it and what it is for.\n"
                  "3. Look for related work on GitHub: search pull requests and issues for the meeting's topic or "
                  "project names (for example \"Phantom\" or a repository named in the description), and for PRs "
                  "that involve me and are open (involves:@me is:open). Only include results that clearly relate "
                  "to the meeting.\n"
                  "4. If an email tool is available, find the latest thread with the attendees or about the topic.\n"
                  "5. For any attendee or company you can't place from the calendar and GitHub, run one web search "
                  "(name plus company or email domain) and keep one line of who they are. Skip this for Hack Club "
                  "colleagues.\n"
                  "I work at Hack Club and run its Phantom program; assume I know my own team and projects.",
    },
    {
        "name": "week-in-numbers",
        "slug": "31-week-in-numbers",
        "description": "Mondays: last week against the week before: GitHub, Phantom reviews and queue, money in and "
                       "out, Hack Club weighted projects, with a chart. Generator, no AI.",
        "page": "work",
        "meta": {"title": "Your week in numbers", "order": 31, "generator": "week", "days": ["mon"],
                 "options": {"github_server": "github", "phantom_server": "homeserver", "money_server": "homeserver",
                             "hackclub_server": "homeserver", "chart": True}},
        "prompt": "",
    },
    {
        "name": "monthly-money",
        "slug": "36-monthly-money",
        "description": "On the 1st: last month's budget result with a spend-vs-budget chart, a bills and "
                       "subscriptions audit, and anything unusual. Generator, no AI.",
        "page": "day",
        "meta": {"title": "Monthly money check", "order": 36, "generator": "money_month",
                 "when": {"day_of_month": [1]}, "options": {"server": "homeserver", "chart_categories": 8}},
        "prompt": "",
    },
    {
        "name": "tonights-watch",
        "slug": "60-tonights-watch",
        "description": "Weekends and free weekday evenings: a new episode and a film from your library, with "
                       "runtime and why. Generator, no AI.",
        "page": "life",
        "meta": {"title": "Tonight's watch", "order": 60, "generator": "watch",
                 "options": {"server": "homeserver", "min_rating": 7.0, "weekday_evenings": True, "evening_from": 17,
                             "skip_calendars": ["NBA", "Sure Bills"]}},
        "prompt": "",
    },
    {
        "name": "local-events",
        "slug": "62-local-events",
        "description": "Things to do this week where you'll be: Seven Days picks around Burlington, Eventbrite in "
                       "Burlington, Philadelphia and Dublin. Generator, no AI.",
        "page": "life",
        "meta": {"title": "Things to do", "order": 62, "generator": "events",
                 "options": {"home": "Burlington, Vermont", "days": 7, "per_place": 6}},
        "prompt": "",
    },
    {
        "name": "week-in-review",
        "slug": "70-week-in-review",
        "description": "Sundays: a look back over the week's editions and ahead at next week's calendar and trips.",
        "page": "review",
        "meta": {"title": "The week in review", "order": 70, "days": ["sun"], "max_cards": 4, "max_images": 0,
                 "max_steps": 10,
                 "tools": ["builtin.read_editions", "builtin.get_itinerary", "homeserver.caldav_list-calendars",
                           "homeserver.caldav_list-events"],
                 "servers": ["builtin", "homeserver"],
                 "instructions": "Three or four cards. First \"The week that was\": five to seven bullets, the things "
                                 "that mattered most, each with its day (\"Tue: ...\"), favouring what changed over "
                                 "what stayed the same. Then \"Still open\": anything the editions flagged that has "
                                 "not been resolved by the latest one. Then \"Next week\": the meetings, deadlines, "
                                 "games and travel ahead, by day. A fourth card only if one number moved a lot over "
                                 "the week (the Phantom queue, money, a team's record): one line on it. Write as a "
                                 "calm Sunday read, not a to-do list. " + LOCAL_TIMES + " " + NO_INVENTION},
        "prompt": "Look back over this week's papers with read_editions (the last 7 days) and ahead at next week. "
                  "For next week, read my calendars (caldav_list-calendars, skipping \"NBA\" and \"Sure Bills\", "
                  "then caldav_list-events from tomorrow to eight days out) and the travel itinerary "
                  "(get_itinerary). Summarise what happened, what is still open, and what is coming.",
    },
    {
        "name": "puzzle",
        "slug": "90-puzzle",
        "description": "A daily word ladder, anagrams or cryptogram with yesterday's answers. Generator, no AI.",
        "page": "back",
        "meta": {"title": "Puzzle", "order": 90, "generator": "puzzle",
                 "options": {"kinds": ["ladder", "anagrams", "cryptogram"], "answers": True}},
        "prompt": "",
    },
    {
        "name": "comics",
        "slug": "92-comics",
        "description": "The newest xkcd (with alt text), Poorly Drawn Lines and Dinosaur Comics strips, once each. "
                       "Generator, no AI.",
        "page": "back",
        "meta": {"title": "Comics", "order": 92, "generator": "comics", "options": {"max_comics": 2}},
        "prompt": "",
    },
    {
        "name": "research-leads",
        "slug": "33-research-leads",
        "description": "What the research bot found overnight (sponsors, venues, catering, donors), one card per lead "
                       "with contacts and a next step. Set up tasks in the Research view. Generator, no AI.",
        "page": "work",
        "meta": {"title": "Leads", "order": 33, "generator": "research", "options": {"max_leads": 8}},
        "prompt": "",
    },
    {
        "name": "your-feeds",
        "slug": "80-your-feeds",
        "description": "Your own RSS reader: the AI picks whole articles and summaries from your subscriptions by "
                       "your interests, and nothing prints twice. Subscribe in the Sections tab or the Ask chat.",
        "page": "reading",
        "meta": {"title": "Your feeds", "order": 80, "generator": "feeds",
                 "options": {"feeds": [], "interests": "", "full_articles": 2, "summaries": 4, "headlines": 8}},
        "prompt": "",
    },
]

def condition_text(meta: dict[str, Any]) -> str:
    parts = []
    if meta.get("days"):
        parts.append(f"on {describe_days(meta['days'])}")
    when = meta.get("when")
    if when:
        parts.append("when " + ", ".join(f"{k}: {v}" for k, v in when.items()))
    return "; ".join(parts) or "every day"


def list_recipes(existing: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Recipes with their slug, page, how they're written, when they run and whether the paper has them."""
    have_slugs = {s["slug"] for s in existing or []}
    have_recipes = {s["meta"].get("recipe") for s in existing or []}
    return [{"name": r["name"], "slug": r["slug"], "title": r["meta"]["title"], "page": PAGES[r["page"]]["title"],
             "written_by": r["meta"].get("generator") or "agent", "runs": condition_text(r["meta"]),
             "description": r["description"],
             "added": r["slug"] in have_slugs or r["name"] in have_recipes} for r in RECIPES]


def find(names: list[str] | None) -> list[dict[str, Any]]:
    if not names:
        return list(RECIPES)
    out = []
    for n in names:
        key = n.strip().lower()
        r = next((r for r in RECIPES if key in (r["name"], r["slug"], r["slug"].split("-", 1)[-1])), None)
        if not r:
            raise ValueError(f"No recipe '{n}'. Recipes: {', '.join(x['name'] for x in RECIPES)}")
        out.append(r)
    return out


def add_recipes(settings: Any, names: list[str] | None = None) -> dict[str, list[str]]:
    """Add missing recipes (and their pages) through a SettingsStore. Never touches existing sections or pages.

    Returns {"added": [slugs], "skipped": ["slug (reason)"], "pages_added": [page ids]}."""
    from .editor import load_pages

    wanted = find(names)
    existing = settings.list_sections()
    slugs = {s["slug"] for s in existing}
    from_recipe = {s["meta"].get("recipe"): s["slug"] for s in existing if s["meta"].get("recipe")}
    pages = load_pages(settings.db)
    page_ids = {p["id"] for p in pages}
    added, skipped, new_pages = [], [], []
    for r in wanted:
        if r["slug"] in slugs:
            skipped.append(f"{r['slug']} (a section with this slug exists)")
            continue
        if r["name"] in from_recipe:
            skipped.append(f"{r['slug']} (already added as {from_recipe[r['name']]})")
            continue
        page = PAGES[r["page"]]
        if page["id"] not in page_ids:
            pages.append(dict(page))
            page_ids.add(page["id"])
            new_pages.append(page["id"])
        added.append(r)
    if new_pages:
        settings.save_pages(pages)
    for r in added:
        meta = {**r["meta"], "page": PAGES[r["page"]]["id"], "recipe": r["name"]}
        options = meta.pop("options", None)
        settings.save_section(r["slug"], meta, r["prompt"], None, None, options)
    return {"added": [r["slug"] for r in added], "skipped": skipped, "pages_added": new_pages}
