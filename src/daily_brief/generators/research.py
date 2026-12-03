"""Research leads: what the research bot found overnight, one card per lead with how to reach them and a next step.
No LLM (the research itself runs as the nightly `research` job). Each lead prints once; rebuilding the same edition
prints the same ones again."""

from __future__ import annotations

from typing import Any

from ..models import Card
from . import GeneratorContext

NAME = "research"
DESCRIPTION = "New leads from the research bot (sponsors, venues, catering, donors), each with a next step. No AI."
DEFAULT_OPTIONS: dict[str, Any] = {"max_leads": 8}
OPTIONS_SCHEMA = [
    {"key": "max_leads", "label": "Leads per edition (max)", "type": "number", "min": 1, "max": 40,
     "help": "The rest wait for the next edition. Tasks and every lead are in the Research view."},
]


def lead_card(section: str, lead: dict[str, Any], task: str) -> Card:
    body = lead["why"]
    if lead.get("next_step"):
        body += f"\n\n**Next:** {lead['next_step']}"
    items = [f"For: {task}"]
    if lead.get("contact_name"):
        items.append(f"Contact: {lead['contact_name']}")
    if lead.get("email"):
        items.append(f"Email: {lead['email']}")
    if lead.get("phone"):
        items.append(f"Phone: {lead['phone']}")
    if lead.get("location"):
        items.append(lead["location"])
    kind = f" ({lead['kind']})" if lead.get("kind") else ""
    return Card(section=section, title=f"{lead['name']}{kind}", body=body, items=items, kind="card", priority=2,
                link=lead.get("url") or "")


async def build(ctx: GeneratorContext) -> list[Card]:
    store = ctx.state.store
    edition = getattr(ctx, "edition", "") or ctx.now.strftime("%Y-%m-%d")
    tasks = {t["id"]: t["title"] for t in store.list_research_tasks()}
    leads = store.leads_for_edition(edition, int(ctx.options.get("max_leads") or 8))
    store.mark_leads_printed([x["id"] for x in leads], edition)
    return [lead_card(ctx.section, x, tasks.get(x["task_id"], "Research")) for x in leads]
