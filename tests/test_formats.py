import zipfile
from io import BytesIO

from PIL import Image

from kindle_update.cover import make_cover
from kindle_update.images import ereader_jpeg
from kindle_update.models import Card, Edition
from kindle_update.pdf import css_string, pdf_size
from kindle_update.render import render_edition, section_view


def card(title, status="", priority=2, **kw):
    return Card(section="World", title=title, status=status, priority=priority, **kw)


# --- changed-since-yesterday marks -----------------------------------------------------------------------------


def test_section_view_folds_unchanged_but_keeps_must_see():
    cards = [card("A", "new"), card("B", "same"), card("C", "same", priority=1), card("D", "updated")]
    v = section_view(cards)
    assert [c.title for c in v["cards"]] == ["A", "C", "D"]
    assert [c.title for c in v["folded"]] == ["B"]
    assert [v["marks"].get(id(c), "") for c in v["cards"]] == ["New", "Unchanged", "Updated"]


def test_section_view_all_new_or_uncompared_has_no_marks():
    assert section_view([card("A", "new"), card("B", "new")])["marks"] == {}
    v = section_view([card("A"), card("B")])
    assert v["marks"] == {} and v["folded"] == [] and len(v["cards"]) == 2


# --- settings and helpers --------------------------------------------------------------------------------------


def test_pdf_size_setting():
    assert pdf_size({}) == "letter"
    assert pdf_size({"paper": {"pdf": "A5"}}) == "a5"
    assert pdf_size({"paper": {"pdf": False}}) == "off"  # YAML reads a bare `off` as False
    assert pdf_size({"paper": {"pdf": "off"}}) == "off"
    assert pdf_size({"paper": {"pdf": "tabloid"}}) == "letter"


def test_css_string_escapes():
    assert css_string('The "Daily" \\ Brief') == '"The \\"Daily\\" \\\\ Brief"'


def test_ereader_jpeg_converts_png_to_greyscale_jpeg():
    buf = BytesIO()
    Image.new("RGBA", (1600, 900), (200, 30, 30, 255)).save(buf, "PNG")
    out = ereader_jpeg(buf.getvalue())
    with Image.open(BytesIO(out)) as im:
        assert im.format == "JPEG" and im.mode == "L" and im.width <= 1000


def test_cover_uses_bundled_fonts(tmp_path):
    photo = tmp_path / "p.jpg"
    Image.new("L", (600, 400), 128).save(photo)
    for p in (photo, None):
        with Image.open(BytesIO(make_cover("The Daily Brief", "Wednesday, December 2, 2026",
                                           "A very long headline " * 6, p, ["My Day", "Work"], dek="Dek."))) as im:
            assert im.size == (1200, 1600) and im.mode == "L"


# --- the EPUB -------------------------------------------------------------------------------------------------


def test_epub_has_cover_guide_and_dates(tmp_path):
    cfg = {"_root": str(tmp_path), "paper": {"title": "The Daily Brief", "pdf": "off"}}
    ed = Edition(date="2026-12-02", title="The Daily Brief", headline="Hello", dek="World",
                 cards=[card("A", "new"), card("B", "same")],
                 layout=[{"id": "news", "title": "The News", "sections": ["World"]}])
    out = render_edition(cfg, ed)
    assert "pdf" not in out
    with zipfile.ZipFile(out["epub"]) as z:
        opf = z.read("EPUB/content.opf").decode()
        page = z.read("EPUB/p1-the-news.xhtml").decode()
        assert "EPUB/toc.ncx" in z.namelist() and "EPUB/nav.xhtml" in z.namelist()
    assert '<dc:date>2026-12-02</dc:date>' in opf
    assert 'properties="cover-image"' in opf and '<meta name="cover" content="cover-img"' in opf
    assert '<itemref idref="cover" linear="no"/>' in opf
    assert '<reference type="cover"' in opf
    assert "Unchanged since yesterday" in page and ">New</span>" in page
    assert (tmp_path / "output" / "editions" / "2026-12-02.cover.jpg").exists()
