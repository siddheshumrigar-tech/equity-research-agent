"""Task 13: IT services and autos revenue-build templates (with the 'other' segment kind)."""
import json
from pathlib import Path

import openpyxl
import pytest

import recalc
from equity_agent.analyst_inputs import parse_analyst_inputs
from equity_agent.errors import InputValidationError
from equity_agent.excel_writer import S_IS, S_RB
from equity_agent.revenue_build import build_revenue, detect_template

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "tests" / "fixtures" / "agent"
AI_TCS = AGENT / "TCS_analyst_inputs.json"
AI_MARUTI = AGENT / "MARUTI_analyst_inputs.json"
LABELS = ["FY27E", "FY28E", "FY29E", "FY30E", "FY31E"]
FY = ["FY27", "FY28", "FY29", "FY30", "FY31"]


def _load(p):
    return json.loads(p.read_text(encoding="utf-8"))


def _build(data, fin, symbol):
    return build_revenue(fin, parse_analyst_inputs(data, symbol).revenue_build, LABELS)


def _errors(data, symbol):
    with pytest.raises(InputValidationError) as exc:
        parse_analyst_inputs(data, symbol)
    return str(exc.value)


# --------------------------------------------------------------------------- detection and validation
def test_detection():
    assert detect_template("Information Technology", "Computers - Software & Consulting") == "it_services"
    assert detect_template("Information Technology", "IT Enabled Services") == "it_services"
    assert detect_template("Automobile and Auto Components", "Passenger Cars & Utility Vehicles") == "autos"
    assert detect_template("Automobile and Auto Components", "2/3 Wheelers") == "autos"
    assert detect_template("Automobile and Auto Components", "Auto Components & Equipments") == "generic"
    assert detect_template("Oil, Gas & Consumable Fuels", "Refineries & Marketing") == "generic"


def test_fixtures_are_valid_and_labelled_sample():
    for p, sym, tpl in ((AI_TCS, "TCS", "it_services"), (AI_MARUTI, "MARUTI", "autos")):
        d = _load(p)
        assert "sample" in d["prepared_by"].lower()
        assert parse_analyst_inputs(d, sym).revenue_build["template"] == tpl


def test_it_company_kpis_required_and_checked():
    d = _load(AI_TCS)
    del d["revenue_build"]["company_kpis"]["usdinr"]
    assert "company_kpis: KPI 'usdinr' is required by the it_services template" in _errors(d, "TCS")
    d = _load(AI_TCS)
    del d["revenue_build"]["company_kpis"]["headcount"]["source"]
    assert "company_kpis.headcount: missing 'source'" in _errors(d, "TCS")
    d = _load(AI_TCS)
    d["revenue_build"]["company_kpis"]["usdinr"]["forecast"]["FY28"] = 0.9  # a rate, not a percentage
    assert "usdinr.forecast.FY28: 0.9 outside" in _errors(d, "TCS")
    d = _load(AI_MARUTI)
    d["revenue_build"]["company_kpis"] = _load(AI_TCS)["revenue_build"]["company_kpis"]
    assert "the autos template takes no company KPIs" in _errors(d, "MARUTI")


def test_us_dollar_revenue_is_projected_not_input():
    d = _load(AI_TCS)
    d["revenue_build"]["segments"][0]["kpis"]["usd_revenue_mn"]["forecast"] = {f: 10000 for f in FY}
    assert "usd_revenue_mn: no forecast values" in _errors(d, "TCS")


def test_other_segment_kind():
    d = _load(AI_MARUTI)
    d["revenue_build"]["segments"][2]["kind"] = "spares"
    assert "kind must be 'other' or omitted" in _errors(d, "MARUTI")
    d = _load(AI_MARUTI)
    d["revenue_build"]["segments"][2]["kpis"]["units"] = d["revenue_build"]["segments"][0]["kpis"]["units"]
    assert "KPI 'units' is not part of an other segment" in _errors(d, "MARUTI")


# --------------------------------------------------------------------------- IT services formulas
def test_it_services_growth_formula(fin_tcs):
    d = _load(AI_TCS)
    rb = _build(d, fin_tcs, "TCS")
    assert rb.provided and rb.template == "it_services"
    co = d["revenue_build"]["company_kpis"]
    fx = [co["usdinr"]["history"]["FY26"]] + [co["usdinr"]["forecast"][f] for f in FY]
    xc = [co["cross_currency"]["forecast"][f] for f in FY]
    for j, s in enumerate(rb.segments):
        k = d["revenue_build"]["segments"][j]["kpis"]
        usd, rev = k["usd_revenue_mn"]["history"]["FY26"], k["revenue_cr"]["history"]["FY26"]
        for t, f in enumerate(FY):
            g = (1 + k["cc_growth"]["forecast"][f] + xc[t]) * fx[t + 1] / fx[t] - 1
            usd *= 1 + k["cc_growth"]["forecast"][f] + xc[t]
            rev *= 1 + g
            assert s.growth[t] == pytest.approx(g)
            assert s.forecast["usd_revenue_mn"][t] == pytest.approx(usd)
            assert s.revenue[t] == pytest.approx(rev)
    # the sample inputs are consistent: headcount x revenue per employee within 5% of the build
    assert rb.cross_gap and max(abs(g) for g in rb.cross_gap) < 0.05
    assert not [x for x in rb.lint if "cross-check" in x]


def test_it_services_cross_check_lint(fin_tcs):
    d = _load(AI_TCS)
    hc = d["revenue_build"]["company_kpis"]["headcount"]["forecast"]
    hc["FY29"] = round(hc["FY29"] * 1.08)
    rb = _build(d, fin_tcs, "TCS")
    co = d["revenue_build"]["company_kpis"]
    implied = hc["FY29"] * co["revenue_per_employee_lakh"]["forecast"]["FY29"] / 100
    assert rb.cross_implied[2] == pytest.approx(implied)
    assert rb.cross_gap[2] == pytest.approx(implied / rb.revenue[2] - 1)
    lint = [x for x in rb.lint if "cross-check" in x]
    assert len(lint) == 1 and "FY29E +8" in lint[0] and "FY28E" not in lint[0]


# --------------------------------------------------------------------------- autos formulas
def test_autos_growth_formula_and_other_segment(fin_maruti):
    d = _load(AI_MARUTI)
    rb = _build(d, fin_maruti, "MARUTI")
    assert rb.provided and rb.template == "autos"
    segs = d["revenue_build"]["segments"]
    for j in (0, 1):
        k = segs[j]["kpis"]
        units = [k["units"]["history"]["FY26"]] + [k["units"]["forecast"][f] for f in FY]
        rev = k["revenue_cr"]["history"]["FY26"]
        for t, f in enumerate(FY):
            g = units[t + 1] / units[t] * (1 + k["revenue_per_unit_growth"]["forecast"][f]) - 1
            rev *= 1 + g
            assert rb.segments[j].growth[t] == pytest.approx(g)
            assert rb.segments[j].revenue[t] == pytest.approx(rev)
    other = rb.segments[2]
    assert other.kind == "other"
    assert other.growth == pytest.approx([segs[2]["kpis"]["revenue_growth"]["forecast"][f] for f in FY])
    assert abs(rb.base_gap) <= 0.02
    assert not rb.cross_gap  # autos has no cross-check


def test_zero_base_year_divisor_rejected(fin_maruti):
    d = _load(AI_MARUTI)
    d["revenue_build"]["segments"][1]["kpis"]["units"]["history"]["FY26"] = 0
    with pytest.raises(InputValidationError, match="divides by is zero in FY26"):
        _build(d, fin_maruti, "MARUTI")


# --------------------------------------------------------------------------- pipeline, Excel parity, PDF
def _analyse(symbol, path, fixtures_dir):
    from equity_agent.pipeline import analyse

    return analyse(symbol, cache_dir=fixtures_dir, offline=True, analyst_inputs_path=path)


@pytest.fixture(scope="module")
def built_tcs_rb(fixtures_dir, tmp_path_factory):
    from equity_agent.pipeline import write_outputs

    res = _analyse("TCS", AI_TCS, fixtures_dir)
    return write_outputs(res, tmp_path_factory.mktemp("tcs_rb"), make_pdf=True)


@pytest.fixture(scope="module")
def built_maruti_rb(fixtures_dir, tmp_path_factory):
    from equity_agent.pipeline import write_outputs

    res = _analyse("MARUTI", AI_MARUTI, fixtures_dir)
    return write_outputs(res, tmp_path_factory.mktemp("maruti_rb"), make_pdf=False)


def _rows(ws):
    return {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value}


def _check_parity(res, vals, extra=()):
    wb = openpyxl.load_workbook(res.xlsx_path)
    ws = wb[S_RB]
    n = res.fin.n
    rb = res.drivers.revenue_build
    seg_rows = [r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == "  Revenue (₹ Cr)"]
    assert len(seg_rows) == len(rb.segments)
    r_cons = _rows(ws)["Revenue, base case (₹ Cr)"]
    r_sales = _rows(wb[S_IS])["Revenue (Sales)"]
    for t in range(5):
        col = openpyxl.utils.get_column_letter(2 + n + t)
        assert vals[(S_RB.upper(), f"{col}{r_cons}")] == pytest.approx(rb.revenue[t], rel=1e-9)
        assert vals[(S_IS.upper(), f"{col}{r_sales}")] == pytest.approx(res.forecast.lines["sales"][t], rel=1e-9)
        for s, r in zip(rb.segments, seg_rows):
            assert vals[(S_RB.upper(), f"{col}{r}")] == pytest.approx(s.revenue[t], rel=1e-9)
        for label, series in extra:
            assert vals[(S_RB.upper(), f"{col}{_rows(ws)[label]}")] == pytest.approx(series[t], rel=1e-9, abs=1e-12)
    assert vals[("DASHBOARD", "W7")] == "OK"
    return wb, ws


def test_tcs_build_drives_the_model_and_excel(built_tcs_rb):
    res = built_tcs_rb
    rb = res.drivers.revenue_build
    assert res.forecast.lines["sales"] == pytest.approx(rb.revenue)
    if not recalc.available():
        pytest.skip("No recalculation engine installed")
    vals = recalc.recalc(res.xlsx_path)
    wb, ws = _check_parity(res, vals, extra=[
        ("Headcount x revenue per employee (₹ Cr)", rb.cross_implied),
        ("  Cross-check / build revenue - 1 (lint above 5%)", rb.cross_gap)])
    # US$ revenue rows are formulas (projected), checked against Python
    usd_rows = [r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == "  US$ revenue (mn)"]
    n = res.fin.n
    for s, r in zip(rb.segments, usd_rows):
        for t in range(5):
            cell = f"{openpyxl.utils.get_column_letter(2 + n + t)}{r}"
            assert str(ws[cell].value).startswith("=")
            assert vals[(S_RB.upper(), cell)] == pytest.approx(s.forecast["usd_revenue_mn"][t], rel=1e-9)


def test_tcs_pdf_and_summary(built_tcs_rb):
    from pypdf import PdfReader

    from equity_agent.pipeline import summary_dict
    from equity_agent.research_pack import build_research_pack

    s = summary_dict(built_tcs_rb)["revenue_build"]
    assert s["provided"] and s["template"] == "it_services" and len(s["cross_check_gap"]) == 5
    text = " ".join(" ".join((p.extract_text() or "").split()) for p in PdfReader(built_tcs_rb.pdf_path).pages)
    assert "Revenue build by segment (it services template)" in text
    assert "USD/INR (average)" in text and "Headcount x revenue per employee" in text
    pack = build_research_pack(built_tcs_rb)["revenue_build"]
    it = next(t for t in pack["templates"] if t["key"] == "it_services")
    assert [k["key"] for k in it["company_kpis"]] == ["cross_currency", "usdinr", "headcount",
                                                       "revenue_per_employee_lakh"]
    assert it["other_segment"]["kind"] == "other" and "cross_check" in it


def test_maruti_build_drives_the_model_and_excel(built_maruti_rb):
    res = built_maruti_rb
    rb = res.drivers.revenue_build
    assert res.forecast.lines["sales"] == pytest.approx(rb.revenue)
    if not recalc.available():
        pytest.skip("No recalculation engine installed")
    _check_parity(res, recalc.recalc(res.xlsx_path))
