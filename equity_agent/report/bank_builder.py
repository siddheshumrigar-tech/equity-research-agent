"""Assemble the PDF for a lender (bank or NBFC): the industrial report's frame (front page with rating, target
and data sidebar, contents and bookmarks, numbered exhibits, flags, sources, disclosures) with lender sections.

Sections that make no sense for a lender are not in the report: costs and working capital, capex and free cash
flow, EV/EBITDA and the DCF. The narrative sections, the technical view and the disclosures are the industrial
ones, unchanged.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from reportlab.platypus import CondPageBreak, NextPageTemplate, PageBreak

from ..bank.narrative import LENDER_THESIS_EXHIBITS
from .builder import SECTION_ROOM, contents_page
from .charts import Charts
from .common import R
from .layout import Exhibits, ReportDoc
from .sections import appendix, research, technical
from .sections import (bank_appendix, bank_financials, bank_forecasts, bank_front, bank_peers, bank_quarterly,
                       bank_statements, bank_story, bank_valuation)
from .sections.bank_common import lender_chart
from .styles import Theme


def lender_thesis(r, num):
    return research.thesis(r, num, chart_fn=lender_chart, exhibits=LENDER_THESIS_EXHIBITS)


def write_lender_report(path, res) -> str:
    theme = Theme(res.palette)
    tmp = Path(tempfile.mkdtemp(prefix="eq_report_"))
    try:
        final = res.narrative is not None
        doc = ReportDoc(path, res, theme, final=final)
        r = R(res=res, theme=theme, charts=Charts(theme, tmp), ex=Exhibits(theme), tmp=tmp, front_h=doc.front_height)
        story = doc.cover_story() + [NextPageTemplate("contents")]
        story += bank_front.front_page(r)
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

        brk = lambda: CondPageBreak(SECTION_ROOM)
        story += bank_story.story_in_charts(r, nxt())
        for fn in (lender_thesis, research.company_overview, research.industry, research.pestle_esg):
            story += maybe(fn, brk())
        for fn in (bank_quarterly.quarterly_results, bank_financials.performance, bank_financials.balance_sheet,
                   bank_peers.peer_section, bank_forecasts.forecasts, bank_valuation.valuation,
                   technical.technical_view):
            story += [brk()] + fn(r, nxt())
        story += maybe(research.risks_catalysts, brk()) + maybe(research.corporate_actions, brk())
        story.append(PageBreak())
        story += bank_statements.financial_statements(r, nxt())
        story.append(brk())
        story += bank_appendix.data_notes(r, nxt())
        story += appendix.disclosures(r)
        doc.multiBuild(story)  # passes until the contents page numbers settle
        res.report_exhibits = list(r.ex.titles)
        res.report_layout = doc.page_layout()
        res.report_exhibit_keys = dict(r.ex.keys)
        res.report_sections = [{"title": s["title"], "page": s["page"]} for s in doc.sections]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return str(path)
