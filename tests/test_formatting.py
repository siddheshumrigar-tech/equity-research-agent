"""Task 21: chart axes, number formatting, one FCF definition, technical signs, source links, fonts, bold rows."""
import re

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pytest  # noqa: E402

from equity_agent.report import charts  # noqa: E402
from equity_agent.report.styles import fmt_num, fmt_pct, fmt_pp, fmt_rs, fmt_x  # noqa: E402

NEG_ZERO = re.compile(r"(?<![\d.])-0(?:\.0+)?(?![\d.]*[1-9])")
PDFS = ["built_tata", "built_asian", "built_tcs", "built_reliance", "built_tata_final"]
SOURCE_HEADS = ("Data sources", "Narrative sources", "Analyst input sources")


def _labels(ax, which="y"):
    ax.figure.canvas.draw()
    axis = ax.yaxis if which == "y" else ax.xaxis
    lo, hi = axis.get_view_interval()
    return [t.get_text() for t, v in zip(axis.get_ticklabels(), axis.get_majorticklocs()) if lo <= v <= hi]


@pytest.mark.parametrize("ys", [[10.0, 12.0], [15.0, 15.3], [0.0, 10.0], [-1.2, 0.8], [40.0, 41.5]])
def test_percent_axis_ticks_unique_and_span(ys):
    fig, ax = plt.subplots()
    ax.plot([0, 1], ys)
    charts.pct_axis(ax)
    lo, hi = ax.get_ylim()
    labs = _labels(ax)
    plt.close(fig)
    assert hi - lo >= charts.PCT_MIN_SPAN - 1e-9
    assert len(labs) >= 3 and len(set(labs)) == len(labs), labs
    assert all(lab.endswith("%") and not NEG_ZERO.search(lab) for lab in labs), labs


def test_tick_decimals_from_step():
    assert charts.tick_decimals([0, 2.5, 5, 7.5]) == 1
    assert charts.tick_decimals([10, 11, 12]) == 0
    assert charts.tick_decimals([0.25, 0.5]) == 2


def test_rupee_axis_units_never_k():
    fig, ax = plt.subplots()
    ax.bar(["a", "b"], [120000, 260000])
    lab = charts.rs_axis(ax, [120000, 260000])
    labs = _labels(ax)
    plt.close(fig)
    assert lab == "₹ lakh Cr" and not any("k" in x for x in labs) and "2" in " ".join(labs)
    fig, ax = plt.subplots()
    ax.bar(["a", "b"], [12000, 26000])
    assert charts.rs_axis(ax, [12000, 26000]) == "₹ Cr"
    labs = _labels(ax)
    plt.close(fig)
    assert any("," in x for x in labs) and not any("k" in x for x in labs)


def test_peer_band_percentiles():
    lo, hi = charts.peer_band([[0.1, None], [0.2, 0.5], [0.3, None], [0.4, None], [0.5, None]], 2)
    assert lo[0] == pytest.approx(0.14) and hi[0] == pytest.approx(0.46)
    assert lo[1] is None and hi[1] is None  # one peer value that year: no band


def test_shared_formatters_no_negative_zero():
    assert fmt_pct(-0.0004) == "0.0%" and fmt_pct(-0.0004, 1, True) == "0.0%" and fmt_pct(0.0123, 1, True) == "+1.2%"
    assert fmt_pct(-0.004, 0) == "0%" and fmt_pct(-0.006, 0) == "-1%"
    assert fmt_num(-0.3) == "0" and fmt_num(-1.2) == "(1)" and fmt_num(-0.004, 2) == "0.00"
    assert fmt_pp(0.012) == "+1.2 pp" and fmt_pp(-0.0001) == "0.0 pp" and fmt_pp(0.012, 1, False) == "1.2 pp"
    assert fmt_x(-0.01) == "0.0x" and fmt_rs(-0.2) == "₹0"
    assert charts.axis_text(-0.04, 1, "%") == "0.0%"


def _pages(built):
    from pypdf import PdfReader

    return [p.extract_text() or "" for p in PdfReader(built.pdf_path).pages]


@pytest.mark.parametrize("name", PDFS)
def test_pdf_text_has_no_negative_zero(name, request):
    pages = _pages(request.getfixturevalue(name))
    hits = [(i + 1, m.group(0), p[max(0, m.start() - 30):m.end() + 10]) for i, p in enumerate(pages)
            for m in NEG_ZERO.finditer(p)]
    assert hits == []


@pytest.mark.parametrize("name", PDFS)
def test_no_http_outside_sources_page(name, request):
    pages = _pages(request.getfixturevalue(name))
    bad = [i + 1 for i, p in enumerate(pages) if "http" in p and not any(h in p for h in SOURCE_HEADS)]
    assert bad == []
    assert not any("cdn-media" in p for p in pages)  # logo CDN line gone


def test_source_urls_print_as_linked_domains():
    from equity_agent.report.sections.appendix import linked

    s = linked("Q2 call (concall, 2026-10-20) https://www.example.com/q2.pdf.", "0B5394")
    assert '<a href="https://www.example.com/q2.pdf" color="#0B5394">example.com</a>' in s and s.endswith(".")


def test_technical_bullets_match_table(built_tcs):
    from equity_agent.report.sections.technical import _vs, technical_commentary

    t = built_tcs.technicals
    text = " ".join(technical_commentary(t))
    pages = " ".join(" ".join(p.split()) for p in _pages(built_tcs))
    for lvl, row in ((t.supports[0] if t.supports else None, "Support S1"),
                     (t.resistances[0] if t.resistances else None, "Resistance R1")):
        if lvl is None:
            continue
        vs = fmt_pct(_vs(t.last_close, lvl), 1, True)
        assert f"price vs level {vs}" in text
        assert f"{row} {fmt_num(lvl)} {vs}" in pages


def test_fcf_one_definition(res_tcs, tmp_path):
    import openpyxl

    from equity_agent.excel_writer import write_model
    from equity_agent.report.metrics import key_metrics

    r = res_tcs
    m = key_metrics(r)
    cfo = list(r.fin.lines["cfo"]) + list(r.forecast.lines["cfo"])
    capex = list(r.fin.lines["capex"]) + list(r.forecast.lines["capex"])
    assert m["fcf"] == pytest.approx([a - b for a, b in zip(cfo, capex)])
    p = write_model(tmp_path / "m.xlsx", r.fin, r.drivers, r.forecast, r.valuation, r.palette, r.cfg, r.market,
                    peers=r.peers, flags=r.flags, snapshot=r.snapshot)
    ws = openpyxl.load_workbook(p)["Cash Flow"]
    row = next(i for i in range(1, ws.max_row + 1) if str(ws.cell(i, 1).value or "").startswith("Free cash flow"))
    cfo_r = next(i for i in range(1, ws.max_row + 1) if ws.cell(i, 1).value == "Cash from operating activities")
    for col in (2, 2 + r.fin.n):  # first reported year and first forecast year
        f = str(ws.cell(row, col).value)
        assert f.startswith("=") and f"{ws.cell(cfo_r, col).column_letter}{cfo_r}" in f and "DCF" not in f


def test_bold_rows_apply_to_paragraph_cells():
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph

    from types import SimpleNamespace

    from equity_agent.report.styles import FONT_B, Theme, data_table

    st = getSampleStyleSheet()["Normal"]
    rows = [[Paragraph("h", st)], [Paragraph("Revenue", st)], [Paragraph("growth", st)], ["Total"]]
    theme = Theme(SimpleNamespace(primary="1F4E79", dark="1F2937", logo_png=None))
    t = data_table(theme, rows, [100], bold_rows=(1, 3))
    assert t._cellvalues[1][0].text == "<b>Revenue</b>" and t._cellvalues[2][0].text == "growth"
    assert t._cellStyles[3][0].fontname == FONT_B and t._cellStyles[2][0].fontname != FONT_B


def test_missing_dejavu_fails_loudly(monkeypatch, tmp_path):
    from equity_agent.report import styles

    monkeypatch.setattr(styles.pdfmetrics, "getRegisteredFontNames", lambda: [])
    monkeypatch.setattr(styles.matplotlib, "get_data_path", lambda: str(tmp_path))
    with pytest.raises(RuntimeError, match="DejaVu"):
        styles._register_fonts()
