"""Edition → web HTML, EPUB, RSS, OPDS. Everything lands as static files in output/."""

from __future__ import annotations

import re
import shutil
from datetime import datetime
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import markdown as md
from ebooklib import epub
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from .config import root
from .cover import make_cover
from .images import ereader_jpeg
from .models import Card, Edition
from .pdf import css_string, write_pdf
from .store import open_store

TEMPLATES = Path(__file__).parent / "templates"


# Emoji and pictographic symbols never reach the page (the paper is text and photos only).
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF\uFE0E\uFE0F\u200D\u20E3]")
# Line starts Markdown would turn into blocks: "#69 Foo" (a heading), "1. ", "- ", "* ", "+ ", "> ".
_BLOCK_START = re.compile(r"^(\s*)(#|\d+(?=[.)]\s)|[-*+>](?=\s))")


def plain(s: str | None) -> str:
    """Card text with emoji and stray whitespace removed."""
    return re.sub(r"[ \t]{2,}", " ", _EMOJI.sub("", s or "")).strip()


def _demote_headings(text: str) -> str:
    """Cards have their own titles: "## Heading" in a body becomes a bold line, "#69 Foo" stays literal."""
    text = re.sub(r"^\s*#{1,6}\s+(.+?)\s*#*\s*$", r"\n**\1**\n", text, flags=re.M)
    return re.sub(r"^(\s*)#", r"\1\\#", text, flags=re.M)


def md_block(s: str | None) -> Markup:
    html = md.markdown(_demote_headings(plain(s)), extensions=["tables"], output_format="xhtml")
    html = re.sub(r"<table>", '<div class="table"><table>', html).replace("</table>", "</table></div>")
    return Markup(html)


def md_inline(s: str | None) -> Markup:
    """One line of Markdown (a list item): emphasis and links only, never a heading, list or quote."""
    text = plain(s).replace("\n", " ")
    m = _BLOCK_START.match(text)
    if m:  # "1. " keeps its number and escapes the dot; "#", "-", "*", "+", ">" are escaped themselves
        mark = m.group(2)
        text = m.group(1) + (mark + "\\" if mark.isdigit() else "\\" + mark) + text[m.end():]
    html = md.markdown(text, output_format="xhtml").strip()
    return Markup(re.sub(r"^<p>|</p>$", "", html))


def _env(owner: str) -> Environment:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "xml"]))
    env.filters["md"] = md_block
    env.filters["mdinline"] = md_inline
    env.filters["plain"] = plain
    env.filters["slug"] = slug
    env.filters["site"] = site
    env.filters["clock"] = clock
    env.filters["cssstr"] = css_string
    env.globals["article"] = article
    env.globals["page_groups"] = page_groups
    env.globals["is_long"] = is_long
    env.globals["page_file"] = page_file
    env.globals["section_view"] = section_view
    env.globals["mark_of"] = mark_of
    env.globals["owner"] = owner
    return env


LONG_READ = 1500  # characters of body that make a card a full article rather than a brief


def is_long(c: Card) -> bool:
    return len(c.body) >= LONG_READ


MARKS = {"new": "New", "updated": "Updated", "same": "Unchanged"}


def section_view(cards: list[Card]) -> dict[str, Any]:
    """How a section prints given each card's changed-since-yesterday status (markers.py).

    - Cards unchanged since yesterday fold into a short "Unchanged since yesterday" list, except must-see
      ones (priority 1), which stay in full with an "Unchanged" mark: a past-due bill still matters.
    - "Updated" is always marked. "New" only where the section also has cards seen before; when every
      card is new the marks would say nothing (and the first edition has no statuses at all).
    """
    shown = [c for c in cards if not (c.status == "same" and c.priority > 1)]
    folded = [c for c in cards if c.status == "same" and c.priority > 1]
    seen_before = any(c.status in ("same", "updated") for c in cards)
    marks = {id(c): MARKS[c.status] for c in shown
             if c.status in ("updated", "same") or (c.status == "new" and seen_before)}
    return {"cards": shown, "folded": folded, "marks": marks}


def mark_of(view: dict[str, Any], c: Card) -> str:
    return view["marks"].get(id(c), "")


def page_groups(secs: list[tuple[str, list[Card]]]) -> list[tuple[str, list[tuple[str, list[Card]]]]]:
    """Split a page's sections for the web layout: runs of short sections flow in columns ("columns"),
    a section carrying a full article gets its own row ("desk": the article beside its briefs)."""
    out: list[tuple[str, list[tuple[str, list[Card]]]]] = []
    for name, cards in secs:
        kind = "desk" if any(is_long(c) for c in section_view(cards)["cards"]) else "columns"
        if kind == "columns" and out and out[-1][0] == "columns":
            out[-1][1].append((name, cards))
        else:
            out.append((kind, [(name, cards)]))
    return out


def article(body: str, keep: int = 3) -> dict[str, Any]:
    """A long body split for the web: the opening paragraphs, the rest, and minutes to read."""
    paras = [p for p in re.split(r"\n\s*\n", body or "") if p.strip()]
    words = len((body or "").split())
    if len(paras) <= keep + 1:
        return {"head": body, "rest": "", "minutes": 0}
    return {"head": "\n\n".join(paras[:keep]), "rest": "\n\n".join(paras[keep:]),
            "minutes": max(1, round(words / 230))}


def site(url: str) -> str:
    """"https://www.bbc.co.uk/news/..." -> "bbc.co.uk"."""
    return re.sub(r"^https?://", "", url or "").split("/")[0].removeprefix("www.")


def clock(iso: str) -> str:
    """"2026-12-02T06:31-05:00" -> "6:31 a.m."."""
    try:
        t = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    return f"{t:%-I:%M} {'a.m.' if t.hour < 12 else 'p.m.'}"


def page_file(title: str, index: int) -> str:
    return f"p{index}-{slug(title or 'paper')}.xhtml"


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "section"


def _date_long(ed: Edition) -> str:
    return datetime.strptime(ed.date, "%Y-%m-%d").strftime("%A, %B %-d, %Y")


def _edition_label(ed: Edition) -> str:
    """The date, plus the edition number for a later build the same day (cover, OPDS, archive)."""
    return _date_long(ed) + (f", Edition {ed.version}" if ed.version > 1 else "")


def paths(cfg: dict[str, Any]) -> tuple[Path, Path]:
    r = root(cfg)
    return r / "data" / "editions", r / "output"


def save_edition(cfg: dict[str, Any], ed: Edition) -> str:
    """Save an edition in the store; returns its id."""
    open_store(root(cfg)).save_edition(ed.to_dict())
    return ed.id


def load_edition(cfg: dict[str, Any], date: str | None = None) -> Edition:
    store = open_store(root(cfg))
    data = store.get_edition(date)
    if data is None:
        raise SystemExit(f"No edition for {date}." if date and store.edition_dates() else "No editions built yet.")
    return Edition.from_dict(data)


def render_edition(cfg: dict[str, Any], ed: Edition) -> dict[str, Path]:
    paper = cfg.get("paper") or {}
    env = _env(paper.get("owner", ""))
    _, out = paths(cfg)
    (out / "editions").mkdir(parents=True, exist_ok=True)
    shutil.copy(TEMPLATES / "style.css", out / "style.css")
    ctx = {"ed": ed, "date_long": _date_long(ed), "lang": language(cfg)}

    # Single-page approximation of the EPUB (same CSS) for previewing in a browser.
    (out / "editions" / f"{ed.id}.kindle.html").write_text(env.get_template("kindle_preview.html").render(
        **ctx, epub_css=Markup((TEMPLATES / "epub.css").read_text())))

    # The PDF first, so the web edition only links to it when it was made.
    pdf_path = write_pdf(cfg, env, ed, ctx, out / "editions" / f"{ed.id}.pdf")
    html_path = out / "editions" / f"{ed.id}.html"
    html_path.write_text(env.get_template("edition.html").render(**ctx, has_pdf=bool(pdf_path)))

    # The cover doubles as the OPDS thumbnail, so KOReader shows it in the catalog before downloading.
    hero = ed.hero
    hero_path = out / "editions" / hero.image if hero else None
    cover = make_cover(ed.title, _edition_label(ed), ed.headline, hero_path,
                       pages=[t for t, _ in ed.pages() if t], dek=ed.dek)
    (out / "editions" / f"{ed.id}.cover.jpg").write_bytes(cover)

    epub_path = out / "editions" / f"{ed.id}.epub"
    _write_epub(env, ed, ctx, epub_path, cover, ctx["lang"])

    result = {"html": html_path, "epub": epub_path}
    if pdf_path:
        result["pdf"] = pdf_path

    render_indexes(cfg)
    return result


def language(cfg: dict[str, Any]) -> str:
    return str((cfg.get("paper") or {}).get("language") or "en")


def _write_epub(env: Environment, ed: Edition, ctx: dict[str, Any], path: Path, cover: bytes,
                lang: str = "en") -> None:
    """EPUB 3 with an EPUB 2 NCX and guide, so Kindle (via Send to Kindle), Kobo, Boox and KOReader all find
    the cover, the table of contents and where reading starts."""
    book = epub.EpubBook()
    # The project was once called kindle-update; the id stays so e-readers don't see old editions as new books.
    book.set_identifier(f"kindle-update-{ed.id}")
    book.set_title(f"{ed.title}: {_edition_label(ed)}")
    book.set_language(lang)
    book.add_author(ed.title)
    book.add_metadata("DC", "publisher", ed.title)
    book.add_metadata("DC", "date", ed.date)
    book.add_metadata("DC", "description", f"{plain(ed.headline)}. {plain(ed.dek)}" if ed.dek else plain(ed.headline))
    css = epub.EpubItem(uid="css", file_name="style/epub.css", media_type="text/css",
                        content=(TEMPLATES / "epub.css").read_text())
    book.add_item(css)

    img_dir = path.parent  # card.image paths are relative to output/editions/
    images = list(dict.fromkeys(c.image for c in ed.cards if c.image and (img_dir / c.image).exists()))
    for i, rel in enumerate(images):
        book.add_item(epub.EpubImage(uid=f"img{i}", file_name=rel, media_type="image/jpeg",
                                     content=ereader_jpeg((img_dir / rel).read_bytes())))
    # A cover page outside the reading order (linear="no"): Kobo and Boox use it in the library, and the
    # book still opens on the front page.
    book.set_cover("cover.jpg", cover, create_page=True)

    front = epub.EpubHtml(title="Front Page", file_name="front.xhtml", lang=lang)
    front.content = env.get_template("epub_front.html").render(**ctx)
    front.add_item(css)
    chapters = [front]
    toc: list[Any] = [front]
    for i, (title, secs) in enumerate(ed.pages(), start=1):
        fname = page_file(title, i)
        ch = epub.EpubHtml(title=title or "The Paper", file_name=fname, lang=lang)
        ch.content = env.get_template("epub_section.html").render(**ctx, title=title, secs=secs, page_no=i + 1)
        ch.add_item(css)
        chapters.append(ch)
        links = [epub.Link(f"{fname}#{slug(name)}", name, f"s{i}-{slug(name)}") for name, _ in secs]
        toc.append((epub.Section(title or "The Paper", href=fname), links) if len(secs) > 1 or title else ch)
    for ch in chapters:
        book.add_item(ch)
    book.toc = toc
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.guide = [{"type": "cover", "href": "cover.xhtml", "title": "Cover"},
                  {"type": "text", "href": "front.xhtml", "title": "Front Page"}]
    book.spine = [("cover", "no"), *chapters]  # open straight onto the front page
    epub.write_epub(str(path), book)


def render_indexes(cfg: dict[str, Any]) -> None:
    """Rebuild index.html, feed.xml and opds.xml from saved editions."""
    paper = cfg.get("paper") or {}
    env = _env(paper.get("owner", ""))
    _, out = paths(cfg)
    base = (paper.get("base_url") or "").rstrip("/")
    keep = int(paper.get("keep_editions", 30))
    editions = []
    for data in open_store(root(cfg)).list_editions(keep):
        ed = Edition.from_dict(data)
        try:
            gen = datetime.fromisoformat(ed.generated_at)
        except ValueError:
            gen = datetime.strptime(ed.date, "%Y-%m-%d").astimezone()
        epub_file = out / "editions" / f"{ed.id}.epub"
        html_file = out / "editions" / f"{ed.id}.html"
        pdf_file = out / "editions" / f"{ed.id}.pdf"
        hero = ed.hero
        lead = ed.lead
        editions.append({
            "id": ed.id, "date": ed.date, "version": ed.version, "headline": ed.headline, "dek": ed.dek,
            "date_long": _edition_label(ed),
            "glance": lead.items if lead else [],
            "hero": hero if hero and (out / "editions" / hero.image).exists() else None,
            "pages": [t for t, _ in ed.pages() if t],
            "has_epub": epub_file.exists(),
            "iso": gen.isoformat(), "rfc822": format_datetime(gen),
            "epub_size": epub_file.stat().st_size if epub_file.exists() else 0,
            "has_pdf": pdf_file.exists(), "pdf_size": pdf_file.stat().st_size if pdf_file.exists() else 0,
            "has_cover": (out / "editions" / f"{ed.id}.cover.jpg").exists(),
            "html": _body_only(html_file.read_text()) if html_file.exists() else "",
        })
    title = paper.get("title", "The Daily Brief")
    common = {"title": title, "base": base, "editions": editions,
              "updated": editions[0]["iso"] if editions else datetime.now().astimezone().isoformat()}
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(env.get_template("index.html").render(**common))
    (out / "feed.xml").write_text(env.get_template("feed.xml").render(**common))
    (out / "opds.xml").write_text(env.get_template("opds.xml").render(**common))


def _body_only(html: str) -> str:
    m = re.search(r"<main[^>]*>(.*)</main>", html, re.S)
    return m.group(1) if m else html
