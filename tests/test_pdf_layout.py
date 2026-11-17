"""Task 18: PDF layout without forced blank space (page fill, headings never end a page)."""
import pytest
from pypdf import PdfReader
from reportlab.platypus import Paragraph, Spacer

MIN_FILL = 0.60


PAGES_OF_THEIR_OWN = ("front", "contents")  # end with a hard break by design


def _exempt(layout):
    """The last page, the contents page and the page closed by the hard break before the financial statements."""
    return ({layout[-1]["page"]} | {p["page"] for p in layout if p["template"] == "contents"}
            | {p["page"] for p in layout if p["hard_break_after"] and p["template"] not in PAGES_OF_THEIR_OWN})


@pytest.mark.parametrize("name", ["built_tata", "built_asian", "built_tcs", "built_reliance", "built_tata_final"])
def test_page_fill_and_no_heading_at_page_end(name, request):
    b = request.getfixturevalue(name)
    lay = b.report_layout
    assert len(lay) == len(PdfReader(b.pdf_path).pages)
    skip = _exempt(lay)
    thin = [(p["page"], p["fill"]) for p in lay if p["page"] not in skip and p["fill"] < MIN_FILL]
    assert not thin, thin
    ends = [(p["page"], p["last_text"]) for p in lay if p["last"] == "heading"]
    assert not ends, ends


def test_one_hard_break_before_statements(built_tata_final):
    lay = built_tata_final.report_layout
    hard = [p["page"] for p in lay if p["hard_break_after"] and p["template"] not in PAGES_OF_THEIR_OWN]
    assert len(hard) == 1
    text = PdfReader(built_tata_final.pdf_path).pages[hard[0]].extract_text()  # the page after the break
    assert "Financial statements" in text


def _build(tmp_path, story):
    """Lay out ``story`` in a plain one-frame A4 document with the report's keep rules."""
    from reportlab.platypus import Frame, PageTemplate

    from equity_agent.report.layout import BODY_H, KeepHeading, ReportDoc
    from equity_agent.report.styles import CONTENT_W, MARGIN

    class Doc(ReportDoc):
        def __init__(self, path):  # skip the report decorations; keep the keep rules and the page metrics
            from reportlab.platypus import BaseDocTemplate

            BaseDocTemplate.__init__(self, str(path))
            self.addPageTemplates([PageTemplate(id="body", frames=[Frame(MARGIN, 34, CONTENT_W, BODY_H, id="body",
                                                                           leftPadding=0, rightPadding=0,
                                                                           topPadding=0, bottomPadding=0)])])
            self.keepTogetherClass = KeepHeading
            self.layout = {}

    d = Doc(tmp_path / "t.pdf")
    d.build(story)
    return d.page_layout()


def _theme():
    from types import SimpleNamespace

    from equity_agent.report.styles import Theme

    return Theme(SimpleNamespace(primary="1F4E79", dark="1F2937", logo_png=None))


def test_heading_starts_a_long_table_on_the_same_page(tmp_path):
    from equity_agent.report.layout import Exhibits, section_title
    from equity_agent.report.styles import CONTENT_W, data_table

    th = _theme()
    st = th.st
    rows = [[Paragraph("Item", st["thl"]), Paragraph("Value", st["th"])]] + [
        [Paragraph(f"row {k}", st["tdl"]), Paragraph(f"{k}", st["td"])] for k in range(80)]
    table = data_table(th, rows, [CONTENT_W * 0.7, CONTENT_W * 0.3])
    story = [Spacer(1, 400)] + section_title(th, "Long section", 1) + [Exhibits(th).make("Long table", table)]
    lay = _build(tmp_path, story)
    assert lay[0]["fill"] > 0.9  # the table starts under its heading instead of on the next page
    assert all(p["last"] != "heading" for p in lay)


def test_heading_moves_with_a_small_exhibit(tmp_path):
    from equity_agent.report.layout import Exhibits, section_title

    th = _theme()
    story = [Spacer(1, 640)] + section_title(th, "Short section", 1) + [
        Exhibits(th).make("Small", Spacer(1, 150))]
    lay = _build(tmp_path, story)
    assert len(lay) == 2 and lay[0]["last"] != "heading"
