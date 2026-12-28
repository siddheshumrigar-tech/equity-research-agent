"""PDF financial health scorecard (report/sections/scorecard.py) and the page-1 score line."""
import re
from types import SimpleNamespace

import pytest
from pypdf import PdfReader

from equity_agent.report.sections.scorecard import TITLE, front_score_line, score_commentary, table_spec


def _pages(built):
    return [p.extract_text() or "" for p in PdfReader(built.pdf_path).pages]


def _section_text(built):
    """Text from the scorecard heading to the next numbered section."""
    text = "\n".join(_pages(built)[2:])  # body pages (the contents page also names the sections)
    start = text.index(TITLE)
    nxt = re.search(r"\n\d+\. [A-Z]", text[start + len(TITLE):])
    return text[start:start + len(TITLE) + (nxt.start() if nxt else len(text))]


@pytest.mark.parametrize("name, res_name, variant", [("built_asian", "res_asian", "original"),
                                                     ("built_tcs", "res_tcs", "Z''")])
def test_scorecard_section_in_pdf(name, res_name, variant, request):
    built, res = request.getfixturevalue(name), request.getfixturevalue(res_name)
    titles = [s["title"] for s in built.report_sections]
    assert f"12. {TITLE}" in titles
    assert titles.index("11. Technical view") + 1 == titles.index(f"12. {TITLE}")
    assert "10. Valuation" in titles  # section numbers before the scorecard unchanged
    sec = _section_text(built)
    assert variant in sec and res.scores.variant_label.split(" (")[0] in sec
    assert f"last {len(res.scores.years_shown)} reported years" in sec
    flat = sec.replace("\n", " ")
    for key, label, zkey, fmt in table_spec(res.scores):
        v = res.scores.latest(key)
        assert (fmt(v) if v is not None else "n/a") in flat, key
        if zkey and res.scores.latest(zkey):
            assert res.scores.latest(zkey) in flat, zkey
    for y in res.scores.years_shown:
        assert y in flat
    # every historical column is divided by today's price: the row says so, as the earnings-yield row does
    labels = {k: lab for k, lab, _, _ in table_spec(res.scores)}
    assert "at CMP" in labels["gra_price_ratio"] and "at CMP" in labels["grb_ey"]
    assert "Price at CMP / Graham number" in flat


@pytest.mark.parametrize("name", ["built_asian", "built_tcs"])
def test_front_page_score_line(name, request):
    built = request.getfixturevalue(name)
    front = [p["page"] for p in built.report_layout if p["template"] == "front"]
    assert front
    assert "Financial health" in _pages(built)[front[0] - 1]


@pytest.mark.parametrize("res_name", ["res_asian", "res_tcs"])
def test_commentary_one_line_per_score(res_name, request):
    res = request.getfixturevalue(res_name)
    lines = score_commentary(res.scores, res.cfg)
    heads = [re.match(r"<b>([^<]+)\.</b>", s).group(1) for s in lines]
    alt = "Altman Z''-Score" if res.scores.variant == "z2" else "Altman Z-Score"
    assert heads == [alt, "Piotroski F-Score", "Beneish M-Score", "Ohlson O-Score", "Sloan accruals ratio",
                     "Montier C-Score", "Graham number", "Magic Formula"]
    yr = res.scores.labels[-1]
    assert all(yr in s for s in lines)
    assert all(" n/a in " not in s for s in lines)  # every latest score is computed on the fixtures


def test_commentary_gives_the_reason_for_na(res_asian):
    from copy import deepcopy

    sc = deepcopy(res_asian.scores)
    for k in ("ye_price", "alt_x4", "alt_z"):
        sc.series[k][-1] = None
    sc.zones["alt_zone"][-1] = None
    line = score_commentary(sc, res_asian.cfg)[0]
    assert "n/a in" in line and "year-end share price" in line


def test_no_scores_no_line_and_no_section():
    assert front_score_line(SimpleNamespace(scores=None)) is None
    assert front_score_line(SimpleNamespace()) is None


def test_front_line_values(res_tcs):
    line = front_score_line(res_tcs)
    sc = res_tcs.scores
    assert line.startswith(f"<b>Financial health ({sc.labels[-1]}):</b> Altman Z''")
    assert f"Piotroski {sc.latest('pio_f'):.0f}/9" in line and f"Montier C {sc.latest('mon_c'):.0f}/6" in line
