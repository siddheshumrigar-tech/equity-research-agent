"""Assemble the PDF: front page, then sections in one-column and two-column page templates."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import CondPageBreak, NextPageTemplate, PageBreak, Paragraph, Spacer
from reportlab.platypus.tableofcontents import TableOfContents

from .charts import Charts
from .common import R
from .layout import Exhibits, HRule, ReportDoc
from .styles import CONTENT_W, FONT
from .sections import (appendix, capital_allocation, financials, forecasts, front, peers, quarterly, research,
                       scorecard, statements, technical, valuation)
from .sections.story import story_in_charts as story_charts
from .styles import Theme


SECTION_ROOM = 120  # points; below this a new section starts on the next page


def contents_page(r) -> list:
    """Page 2: every numbered section (the h1 headings, which are also the PDF bookmarks) with its page."""
    st = r.st
    toc = TableOfContents(dotsMinLevel=0, rightColumnWidth=40)
    toc.levelStyles = [ParagraphStyle("toc1", parent=st["body"], fontName=FONT, fontSize=9.5, leading=13,
                                      spaceBefore=3, leftIndent=0, firstLineIndent=0)]
    note = ("Amounts in Indian rupees; ₹ Cr = crore (10 million). FY = fiscal year; E = model estimate. Section "
            "titles are also PDF bookmarks.")
    return [Paragraph("Contents", st["headline"]), HRule(CONTENT_W, r.theme.accent, 0.8, 2), Spacer(1, 6), toc,
            Spacer(1, 12), Paragraph(note, st["small"])]


def write_report(path, res) -> str:
    theme = Theme(res.palette)
    tmp = Path(tempfile.mkdtemp(prefix="eq_report_"))
    try:
        final = res.narrative is not None
        doc = ReportDoc(path, res, theme, final=final)
        r = R(res=res, theme=theme, charts=Charts(theme, tmp), ex=Exhibits(theme), tmp=tmp, front_h=doc.front_height)
        story = doc.cover_story() + [NextPageTemplate("contents")]
        story += front.front_page(r)
        story += [PageBreak(), NextPageTemplate("body")]
        story += contents_page(r)
        story.append(PageBreak())
        num = 0

        def nxt():
            nonlocal num
            num += 1
            return num

        def maybe(fn, brk=None):
            """Narrative sections: added (and numbered) only when they have content."""
            nonlocal num
            items = fn(r, num + 1)
            if not items:
                return []
            num += 1
            return ([brk] if brk is not None else []) + items

        # Sections run on from each other: a section starts on a new page only when less than SECTION_ROOM is left
        # (headings keep with what follows them; see layout.KeepHeading). The one hard break is before the
        # financial statements, so those start on a fresh page.
        brk = lambda: CondPageBreak(SECTION_ROOM)
        story += story_charts(r, nxt())
        for fn in (research.thesis, research.company_overview, research.industry, research.pestle_esg):
            story += maybe(fn, brk())
        for fn in (quarterly.quarterly_results, financials.performance, financials.costs_and_working_capital,
                   financials.balance_sheet_cash_flow, financials.returns, peers.peer_section,
                   forecasts.forecasts_vs_history, appendix.assumptions, valuation.valuation, technical.technical_view):
            story += [brk()] + fn(r, nxt())
        if getattr(res, "scores", None) is not None:  # industrial companies only
            story += [brk()] + scorecard.health_scorecard(r, nxt())
        story += [brk()] + capital_allocation.capital_allocation_section(r, nxt())
        story += maybe(research.risks_catalysts, brk()) + maybe(research.corporate_actions, brk())
        story.append(PageBreak())
        story += statements.financial_statements(r, nxt())
        story.append(brk())
        story += appendix.data_notes(r, nxt())
        story += appendix.disclosures(r)
        doc.multiBuild(story)  # passes until the contents page numbers settle
        res.report_exhibits = list(r.ex.titles)
        res.report_layout = doc.page_layout()
        res.report_exhibit_keys = dict(r.ex.keys)
        res.report_sections = [{"title": s["title"], "page": s["page"]} for s in doc.sections]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return str(path)
