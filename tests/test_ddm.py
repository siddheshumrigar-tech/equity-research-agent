"""Dividend discount model cross-check (valuation.dividend_discount): the hand formula, n/a reasons, no effect on
the target, the live DDM Valuation sheet (parity after a LibreOffice recalculation), the PDF exhibit, the summary and
the narrative token."""
import copy
from types import SimpleNamespace

import openpyxl
import pytest
from openpyxl.utils import get_column_letter
from pypdf import PdfReader

from equity_agent.config import with_defaults
from equity_agent.excel.ddm import DDM_LINE_KEYS, DDM_ROWS, DDM_SUM_KEYS
from equity_agent.excel_writer import S_DCF, S_DDM, S_VAL
from equity_agent.ratios import annual, extended
from equity_agent.report.sections.valuation_depth import DDM_TITLE
from equity_agent.report.styles import fmt_rs
from equity_agent.valuation import dividend_discount, min_spread, rating_for

SHEET = S_DDM.upper()
SUM_ATTR = {"div_yield": "dividend_yield"}


def test_hand_formula_asian(res_asian):
    v, fc, n = res_asian.valuation, res_asian.forecast, res_asian.fin.n
    d = v.ddm
    assert d is not None and d.reason is None
    nf = len(fc.years)
    eps, dps = extended(res_asian)["eps"][n:], extended(res_asian)["dps"][n:]
    roe5 = annual(res_asian)["roe"][-1]
    ke, g, dy, gap = v.ke, v.terminal_growth, v.dividend_yield, v.bridge_gap_years
    frac, per = v.year_fraction[:nf], v.periods[:nf]
    pv = [dps[t] * frac[t] / (1 + ke) ** per[t] for t in range(nf)]
    dps6 = eps[-1] * (1 + g) * (1 - g / roe5)
    tv = dps6 / (ke - g)
    value = (sum(pv) + tv / (1 + ke) ** per[-1]) * (1 + ke - dy) ** gap
    assert d.dps == pytest.approx(dps) and d.eps == pytest.approx(eps)
    assert d.pv == pytest.approx(pv)
    assert d.payout_terminal == pytest.approx(1 - g / roe5)
    assert d.dps_terminal == pytest.approx(dps6)
    assert d.tv == pytest.approx(tv)
    assert d.value == pytest.approx(value)
    assert d.value_12m == pytest.approx(value * (1 + ke - dy))
    assert d.vs_price == pytest.approx(d.value_12m / v.price - 1)
    assert d.vs_target == pytest.approx(d.value_12m / v.target_price - 1)
    assert d.to_dict()["value_12m"] == d.value_12m


@pytest.mark.parametrize("which", ["asian", "tcs"])
def test_ddm_is_not_in_the_target(which, request):
    res = request.getfixturevalue(f"res_{which}")
    v = res.valuation
    assert "ddm" not in v.weights and "ddm" not in v.method_values
    assert set(v.method_values) == {"dcf", "pe", "ev_ebitda"}
    if v.target_method == "blend":
        assert v.target_price == pytest.approx(sum(v.method_values[m] * w for m, w in v.weights.items()))
    assert v.rating == rating_for(v.expected_total_return, res.cfg)
    # recomputing the DDM changes nothing on the valuation
    before = (v.target_price, v.rating, dict(v.weights), dict(v.method_values))
    dividend_discount(res, res.cfg)
    assert (v.target_price, v.rating, dict(v.weights), dict(v.method_values)) == before


def _stub(res, **val_changes):
    v2 = copy.copy(res.valuation)
    for k, x in val_changes.items():
        setattr(v2, k, x)
    return SimpleNamespace(fin=res.fin, forecast=res.forecast, drivers=res.drivers, valuation=v2)


def test_na_reasons(res_asian):
    cfg = with_defaults(res_asian.cfg)
    ke = res_asian.valuation.ke
    d = dividend_discount(_stub(res_asian, terminal_growth=ke - min_spread(cfg) / 2), cfg)
    assert d.value is None and d.tv is None and "minimum spread" in d.reason
    roe5 = annual(res_asian)["roe"][-1]
    d = dividend_discount(_stub(res_asian, terminal_growth=roe5 + 0.01, ke=roe5 + 0.2), cfg)
    assert d.value is None and d.payout_terminal is None and "ROE" in d.reason
    fc = copy.deepcopy(res_asian.forecast)
    fc.lines["profit_attributable"][-1] = -abs(fc.lines["profit_attributable"][-1])
    stub = SimpleNamespace(fin=res_asian.fin, forecast=fc, drivers=res_asian.drivers, valuation=res_asian.valuation)
    d = dividend_discount(stub, cfg)
    assert d.value is None and d.dps_terminal is None and "EPS" in d.reason
    assert d.sum_pv == pytest.approx(sum(d.pv))  # the explicit stage is still shown


def _check(vals, coord, want, what):
    got = vals.get((SHEET, coord))
    if want is None:
        assert got in ("n/a", None), (what, got)
    else:
        assert got == pytest.approx(want, rel=1e-6, abs=1e-6), (what, got)


@pytest.mark.parametrize("which", ["asian", "tcs"])
def test_ddm_sheet_matches_python(which, request):
    res = request.getfixturevalue(f"res_{which}")
    request.getfixturevalue(f"built_{which}")
    vals = request.getfixturevalue(f"recalc_{which}")
    d = res.valuation.ddm
    for key in DDM_LINE_KEYS:
        for j, want in enumerate(getattr(d, key)):
            _check(vals, f"{get_column_letter(2 + j)}{DDM_ROWS[key]}", want, f"{key} {j}")
    for key in DDM_SUM_KEYS:
        _check(vals, f"C{DDM_ROWS[key]}", getattr(d, SUM_ATTR.get(key, key)), key)


@pytest.mark.parametrize("which", ["asian", "tcs"])
def test_ddm_sheet_position_and_cover_link(which, request):
    built = request.getfixturevalue(f"built_{which}")
    wb = openpyxl.load_workbook(built.xlsx_path)
    names = wb.sheetnames
    assert names.index(S_DDM) == names.index(S_DCF) + 1
    assert names.index(S_VAL) == names.index(S_DDM) + 1
    cover = wb["Cover Page"]
    assert any(f"'{S_DDM}'!A1" in str(cover.cell(r, 2).value) for r in range(1, cover.max_row + 1))
    ws = wb[S_DDM]
    for key in DDM_SUM_KEYS:
        assert str(ws.cell(DDM_ROWS[key], 3).value).startswith("="), key
        assert len(str(ws.cell(DDM_ROWS[key], 1).value)) <= 60


def test_pdf_summary_and_token(built_asian):
    from equity_agent.narrative import build_tokens
    from equity_agent.pipeline import summary_dict

    d = built_asian.valuation.ddm
    text = "\n".join(p.extract_text() or "" for p in PdfReader(built_asian.pdf_path).pages)
    assert DDM_TITLE in " ".join(text.split())
    assert fmt_rs(d.value_12m) in text
    s = summary_dict(built_asian)["valuation"]["ddm"]
    assert s["value_12m"] == pytest.approx(d.value_12m, abs=0.01)
    assert set(s) == {"value", "value_12m", "payout_terminal", "roe_terminal", "reason"}
    assert build_tokens(built_asian)["ddm_value_12m"] not in ("", "n/a")
