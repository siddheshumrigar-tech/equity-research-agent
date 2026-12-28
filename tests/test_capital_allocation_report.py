"""PDF section 'Operating leverage and capital allocation' (report/sections/capital_allocation.py), the summary block
and the narrative tokens."""
import re

from pypdf import PdfReader

from equity_agent.capital_allocation import SHORT_LABELS, USE_KEYS, capital_allocation
from equity_agent.narrative import build_tokens
from equity_agent.pipeline import summary_dict
from equity_agent.ratios import operating_leverage
from equity_agent.report.sections.capital_allocation import OL_TITLE, TITLE, USES_TITLE, uses_title
from equity_agent.report.sections.scorecard import TITLE as SCORECARD_TITLE
from equity_agent.report.styles import fmt_num, fmt_pct, fmt_x


def _section_text(built):
    """Text from the section heading to the next numbered section (body pages only)."""
    text = "\n".join((p.extract_text() or "") for p in PdfReader(built.pdf_path).pages[2:])
    start = text.index(TITLE)
    nxt = re.search(r"\n\d+\. [A-Z]", text[start + len(TITLE):])
    return text[start:start + len(TITLE) + (nxt.start() if nxt else len(text))]


def test_section_follows_the_scorecard(built_asian):
    titles = [s["title"] for s in built_asian.report_sections]
    assert f"13. {TITLE}" in titles
    assert titles.index(f"12. {SCORECARD_TITLE}") + 1 == titles.index(f"13. {TITLE}")
    ca = capital_allocation(built_asian)
    for t in (OL_TITLE, uses_title(ca), USES_TITLE):
        assert t in built_asian.report_exhibits


def test_tables_show_engine_numbers(built_asian):
    res = built_asian
    sec = _section_text(res).replace("\n", " ")
    for t in (OL_TITLE, uses_title(capital_allocation(res)), USES_TITLE):
        assert t in sec, t
    ca, ol = capital_allocation(res), operating_leverage(res)
    n = res.fin.n
    for i in range(n - 5, n + 2):
        assert fmt_pct(ol["sales_growth"][i]) in sec
        assert fmt_pct(ol["incremental_ebitda_margin"][i]) in sec
        assert fmt_x(ol["dol"][i], 1) in sec
    w = ca["window"]
    for i in range(n - w["years"], n):
        assert fmt_num(ca["rows"]["cfo"][i]) in sec
        assert fmt_num(ca["rows"]["capex"][i]) in sec
    for k in USE_KEYS:
        assert SHORT_LABELS[k] in sec, k
        assert fmt_num(w["totals"][k]) in sec, k
        assert fmt_pct(w["shares_of_cfo"][k]) in sec, k
    assert fmt_num(w["totals"]["cfo"]) in sec
    assert ca["text"][0].split(";")[0].replace("₹", "") in sec.replace("₹", "")


def test_summary_block_and_tokens(built_asian):
    res = built_asian
    ca = capital_allocation(res)
    block = summary_dict(res)["capital_allocation"]
    w = ca["window"]
    assert block["window"] == {"first": w["first"], "last": w["last"], "years": w["years"]}
    assert set(block["shares_of_cfo"]) == set(USE_KEYS)
    assert block["totals_cr"]["cfo"] == round(w["totals"]["cfo"], 2)
    assert block["dol_latest"] == round(ca["latest"]["dol"], 6)
    assert block["incremental_ebitda_margin_latest"] == round(ca["latest"]["incremental_ebitda_margin"], 6)
    assert block["roiic"] == round(w["roiic"], 6)
    tok = build_tokens(res)
    assert tok["dol_latest"] == f"{ca['latest']['dol']:.1f}x"
    assert tok["incremental_ebitda_margin_latest"] == f"{ca['latest']['incremental_ebitda_margin'] * 100:.1f}%"
    assert tok["roiic_3y_latest"] == f"{ca['latest']['roiic_3y'] * 100:.1f}%"
    assert tok["capex_share_of_cfo"] == f"{w['shares_of_cfo']['capex'] * 100:.1f}%"
    assert tok["dividend_share_of_cfo"] == f"{w['shares_of_cfo']['dividends'] * 100:.1f}%"
