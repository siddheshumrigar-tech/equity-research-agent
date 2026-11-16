"""Assemble the PDF: front page, then sections in one-column and two-column page templates."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from reportlab.platypus import CondPageBreak, NextPageTemplate, PageBreak

from .charts import Charts
from .common import R
from .layout import Exhibits, ReportDoc
from .sections import appendix, financials, forecasts, front, peers, quarterly, research, statements, technical, valuation
from .sections.story import story_in_charts as story_charts
from .styles import Theme


SECTION_ROOM = 120  # points; below this a new section starts on the next page


def write_report(path, res) -> str:
    theme = Theme(res.palette)
    tmp = Path(tempfile.mkdtemp(prefix="eq_report_"))
    try:
        final = res.narrative is not None
        doc = ReportDoc(path, res, theme, final=final)
        r = R(res=res, theme=theme, charts=Charts(theme, tmp), ex=Exhibits(theme), tmp=tmp, front_h=doc.front_height)
        story = [NextPageTemplate("body")]
        story += front.front_page(r)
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
        story += maybe(research.risks_catalysts, brk()) + maybe(research.corporate_actions, brk())
        story.append(PageBreak())
        story += statements.financial_statements(r, nxt())
        story.append(brk())
        story += appendix.data_notes(r, nxt())
        story += appendix.disclosures(r)
        doc.build(story)
        res.report_exhibits = list(r.ex.titles)
        res.report_layout = doc.page_layout()
        res.report_exhibit_keys = dict(r.ex.keys)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return str(path)
