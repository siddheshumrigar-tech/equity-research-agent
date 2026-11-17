"""Task 12: revenue-build framework, consumer template, generic fallback."""
import copy
import json
from pathlib import Path

import openpyxl
import pytest

import recalc
from equity_agent.analyst_inputs import parse_analyst_inputs
from equity_agent.errors import InputValidationError
from equity_agent.excel_writer import S_CHK, S_DRV, S_IS, S_RB, YEAR_COL0
from equity_agent.revenue_build import FALLBACK_WARNING, build_revenue, detect_template

ROOT = Path(__file__).resolve().parents[1]
AI_ASIAN = ROOT / "tests" / "fixtures" / "agent" / "ASIANPAINT_analyst_inputs.json"
LABELS = ["FY27E", "FY28E", "FY29E", "FY30E", "FY31E"]


def _data():
    return json.loads(AI_ASIAN.read_text(encoding="utf-8"))


def _errors(data):
    with pytest.raises(InputValidationError) as exc:
        parse_analyst_inputs(data, "ASIANPAINT")
    return str(exc.value)


def _build_errors(data, fin):
    ai = parse_analyst_inputs(data, "ASIANPAINT")
    with pytest.raises(InputValidationError) as exc:
        build_revenue(fin, ai.revenue_build, LABELS)
    return str(exc.value)


def _kpi(data, seg=0, kpi="volume_growth"):
    return data["revenue_build"]["segments"][seg]["kpis"][kpi]


# --------------------------------------------------------------------------- validation
def test_fixture_is_valid_and_labelled_sample():
    data = _data()
    assert "sample" in data["prepared_by"].lower()
    ai = parse_analyst_inputs(data, "ASIANPAINT")
    assert ai.revenue_build["template"] == "consumer"


def test_kpi_without_source_rejected():
    d = _data()
    del _kpi(d)["source"]
    assert "kpis.volume_growth: missing 'source'" in _errors(d)


def test_short_history_rejected():
    d = _data()
    _kpi(d)["history"] = {"FY25": 0.03, "FY26": 0.08}
    assert "history needs at least 3 reported years" in _errors(d)


def test_unknown_template_and_kpis():
    d = _data()
    d["revenue_build"]["template"] = "banks"
    assert "revenue_build.template must be one of" in _errors(d)
    d = _data()
    del d["revenue_build"]["segments"][1]["kpis"]["price_mix_growth"]
    assert "KPI 'price_mix_growth' is required" in _errors(d)
    d = _data()
    d["revenue_build"]["segments"][0]["kpis"]["headcount"] = copy.deepcopy(_kpi(d))
    assert "KPI 'headcount' is not part of the consumer template" in _errors(d)


def test_generic_template_takes_no_segments():
    d = _data()
    d["revenue_build"]["template"] = "generic"
    assert "generic template takes no segments" in _errors(d)


def test_value_out_of_range_and_percent_typo():
    d = _data()
    _kpi(d)["forecast"]["FY28"] = 8  # 8 instead of 0.08
    assert "forecast.FY28: 8 outside" in _errors(d)


def test_build_and_sales_growth_override_conflict():
    d = _data()
    d["driver_overrides"] = [{"driver": "sales_growth", "all_years": 0.1,
                              "source": _kpi(d)["source"]}]
    assert "revenue_build and a sales_growth driver override" in _errors(d)


def test_missing_forecast_year_rejected(fin_asian):
    d = _data()
    del _kpi(d)["forecast"]["FY30"]
    assert "forecast missing FY30E" in _build_errors(d, fin_asian)


def test_history_must_be_reported_and_include_base_year(fin_asian):
    d = _data()
    rev = _kpi(d, 0, "revenue_cr")["history"]
    rev["FY27"] = rev.pop("FY26")
    msg = _build_errors(d, fin_asian)
    assert "FY27 are not reported years" in msg and "must include the base year FY26" in msg


def test_base_year_gap_above_two_percent_rejected(fin_asian):
    d = _data()
    _kpi(d, 0, "revenue_cr")["history"]["FY26"] = 28_000  # segments 2,100 Cr short of reported revenue
    assert "limit 2%" in _build_errors(d, fin_asian)


def test_detection():
    assert detect_template("Consumer Durables", "Paints") == "consumer"
    assert detect_template("Fast Moving Consumer Goods", "Diversified FMCG") == "consumer"
    assert detect_template("Oil, Gas & Consumable Fuels", "Refineries & Marketing") == "generic"


def test_detected_template_used_when_template_omitted(fin_asian):
    d = _data()
    del d["revenue_build"]["template"]
    ai = parse_analyst_inputs(d, "ASIANPAINT")
    rb = build_revenue(fin_asian, ai.revenue_build, LABELS)
    assert rb.provided and rb.template == "consumer"
    _kpi(d)["forecast"]["FY28"] = 8  # ranges are checked against the detected template at build time
    ai = parse_analyst_inputs(d, "ASIANPAINT")
    with pytest.raises(InputValidationError, match="outside"):
        build_revenue(fin_asian, ai.revenue_build, LABELS)


# --------------------------------------------------------------------------- model
@pytest.fixture(scope="module")
def res_asian_rb(fixtures_dir):
    from equity_agent.pipeline import analyse

    return analyse("ASIANPAINT", cache_dir=fixtures_dir, offline=True, analyst_inputs_path=AI_ASIAN)


def test_consumer_build_drives_revenue(res_asian_rb, fin_asian):
    res = res_asian_rb
    rb = res.drivers.revenue_build
    d = _data()["revenue_build"]["segments"]
    # segment growth = (1 + volume)(1 + price / mix) - 1, compounding from the base year
    seg = rb.segments[0]
    v, p = d[0]["kpis"]["volume_growth"]["forecast"], d[0]["kpis"]["price_mix_growth"]["forecast"]
    exp = d[0]["kpis"]["revenue_cr"]["history"]["FY26"]
    for t, lab in enumerate(["FY27", "FY28", "FY29", "FY30", "FY31"]):
        exp *= (1 + v[lab]) * (1 + p[lab])
        assert seg.revenue[t] == pytest.approx(exp)
    # base year reconciles within 2%; the gap is carried at its base-year share
    reported = fin_asian.lines["sales"][-1]
    assert abs(rb.base_gap) <= 0.02 and rb.base_gap == pytest.approx((reported - rb.segment_total_base) / reported)
    total = sum(s.revenue[-1] for s in rb.segments)
    assert rb.revenue[-1] == pytest.approx(total * reported / rb.segment_total_base)
    assert res.forecast.lines["sales"] == pytest.approx(rb.revenue)


def test_scenarios_add_the_offset_to_the_build(res_asian_rb):
    from equity_agent.model_engine import run_forecast

    res = res_asian_rb
    rb = res.drivers.revenue_build
    bull = run_forecast(res.fin, res.drivers, "bull", 5).lines["sales"]
    prev = res.fin.lines["sales"][-1]
    off = res.drivers.items["sales_growth"].bull - res.drivers.items["sales_growth"].base
    assert off == pytest.approx(0.03)
    for t, s in enumerate(bull):
        assert s / prev - 1 == pytest.approx(rb.growth[t] + off)
        prev = s


def test_fy1_lint_against_quarter_anchor(res_asian_rb):
    rb = res_asian_rb.drivers.revenue_build
    assert rb.fy1_quarters == pytest.approx(res_asian_rb.drivers.fy1.sales)
    assert abs(rb.fy1_vs_quarters) > 0.03
    assert rb.lint and "the build is used" in rb.lint[0]
    assert rb.lint[0] in res_asian_rb.warnings


def test_summary_and_research_pack(res_asian_rb, res_tcs):
    from equity_agent.pipeline import summary_dict
    from equity_agent.research_pack import build_research_pack

    s = summary_dict(res_asian_rb)["revenue_build"]
    assert s["provided"] and s["template"] == "consumer" and s["warning"] is None
    assert FALLBACK_WARNING not in " ".join(res_asian_rb.warnings)
    pack = build_research_pack(res_tcs)["revenue_build"]
    assert pack["provided"] is False and pack["detected_template"] == "it_services"
    assert {t["key"] for t in pack["templates"]} >= {"it_services", "autos", "consumer", "generic"}


def test_fallback_warning_in_summary_and_pdf(built_asian):
    from pypdf import PdfReader

    from equity_agent.pipeline import summary_dict
    from equity_agent.research_pack import build_research_pack

    s = summary_dict(built_asian)
    assert s["revenue_build"]["provided"] is False
    assert s["revenue_build"]["warning"] == FALLBACK_WARNING
    assert any(w.startswith(FALLBACK_WARNING) for w in s["warnings"])
    pack = build_research_pack(built_asian)["revenue_build"]
    assert pack["detected_template"] == "consumer"
    assert [k["key"] for k in pack["required_kpis"]] == ["revenue_cr", "volume_growth", "price_mix_growth"]
    text = " ".join((p.extract_text() or "") for p in PdfReader(built_asian.pdf_path).pages)
    assert FALLBACK_WARNING in " ".join(text.split())


# --------------------------------------------------------------------------- Excel
@pytest.fixture(scope="module")
def built_asian_rb(res_asian_rb, tmp_path_factory):
    from equity_agent.pipeline import write_outputs

    return write_outputs(res_asian_rb, tmp_path_factory.mktemp("asian_rb"), make_pdf=True)


@pytest.fixture(scope="module")
def recalc_asian_rb(built_asian_rb):
    if not recalc.available():
        pytest.skip("No recalculation engine installed")
    return recalc.recalc(built_asian_rb.xlsx_path)


def _row(ws, label):
    for r in range(1, ws.max_row + 1):
        if ws.cell(r, 1).value == label:
            return r
    raise AssertionError(label)


def test_excel_revenue_build_parity(built_asian_rb, recalc_asian_rb):
    res, vals = built_asian_rb, recalc_asian_rb
    wb = openpyxl.load_workbook(res.xlsx_path)
    ws_is, ws_rb, ws_d = wb[S_IS], wb[S_RB], wb[S_DRV]
    n = res.fin.n
    r_sales = _row(ws_is, "Revenue (Sales)")
    r_cons = _row(ws_rb, "Revenue, base case (₹ Cr)")
    r_seg0 = _row(ws_rb, "  Revenue (₹ Cr)")
    r_g = _row(ws_d, res.drivers.items["sales_growth"].label)
    rb = res.drivers.revenue_build
    for t in range(5):
        col = openpyxl.utils.get_column_letter(2 + n + t)
        assert ws_is[f"{col}{r_sales}"].value.startswith(f"='{S_RB}'!")
        assert vals[(S_IS.upper(), f"{col}{r_sales}")] == pytest.approx(res.forecast.lines["sales"][t], rel=1e-9)
        assert vals[(S_RB.upper(), f"{col}{r_cons}")] == pytest.approx(rb.revenue[t], rel=1e-9)
        assert vals[(S_RB.upper(), f"{col}{r_seg0}")] == pytest.approx(rb.segments[0].revenue[t], rel=1e-9)
        dcol = openpyxl.utils.get_column_letter(YEAR_COL0 + t)
        assert vals[(S_DRV.upper(), f"{dcol}{r_g}")] == pytest.approx(rb.growth[t], abs=1e-12)
    # base-year gap check on the Checks sheet, and the master stays OK
    ws_c = wb[S_CHK]
    r_gap = next(r for r in range(5, ws_c.max_row + 1) if str(ws_c.cell(r, 1).value).startswith("Revenue build"))
    assert vals[(S_CHK.upper(), f"B{r_gap}")] == pytest.approx(rb.base_gap, abs=1e-9)
    assert vals[(S_CHK.upper(), f"D{r_gap}")] == "OK"
    assert vals[("DASHBOARD", "W7")] == "OK"
    # FY1 lint cell vs the Quarterly sheet
    r_q = next(r for r in range(1, ws_rb.max_row + 1) if "build vs reported quarters" in str(ws_rb.cell(r, 1).value))
    col = openpyxl.utils.get_column_letter(2 + n)
    assert vals[(S_RB.upper(), f"{col}{r_q}")] == pytest.approx(rb.fy1_vs_quarters, abs=1e-9)
    # valuation unchanged by the round trip through Excel
    assert vals[(S_IS.upper(), f"{openpyxl.utils.get_column_letter(1 + n)}{r_sales}")] == pytest.approx(
        res.fin.lines["sales"][-1])


def test_pdf_shows_the_build_exhibit(built_asian_rb):
    from pypdf import PdfReader

    text = " ".join(" ".join((p.extract_text() or "").split()) for p in PdfReader(built_asian_rb.pdf_path).pages)
    assert "Revenue build by segment (consumer template)" in text
    assert "Decorative paints, India" in text
    assert FALLBACK_WARNING not in text


def test_fallback_sheet_without_build(built_tcs):
    wb = openpyxl.load_workbook(built_tcs.xlsx_path)
    assert S_RB in wb.sheetnames
    assert FALLBACK_WARNING in wb[S_RB]["A2"].value
    ws = wb[S_IS]
    n = built_tcs.fin.n
    col = openpyxl.utils.get_column_letter(2 + n)
    assert "Drivers" in ws[f"{col}{_row(ws, 'Revenue (Sales)')}"].value
