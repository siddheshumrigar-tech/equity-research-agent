"""Task 14: multi-segment revenue build (segment EBITDA + eliminations) and the SOTP on it (RELIANCE)."""
import copy
import json
from pathlib import Path

import openpyxl
import pytest

import recalc
from equity_agent.analyst_inputs import parse_analyst_inputs
from equity_agent.errors import InputValidationError
from equity_agent.excel_writer import S_CHK, S_DRV, S_IS, S_RB, S_VAL, YEAR_COL0
from equity_agent.revenue_build import detect_template
from equity_agent.valuation import ELIM_SEGMENT, _relative_values, ntm, valuation_bridge

ROOT = Path(__file__).resolve().parents[1]
AI_REL = ROOT / "tests" / "fixtures" / "agent" / "RELIANCE_analyst_inputs.json"


def _data():
    return json.loads(AI_REL.read_text(encoding="utf-8"))


def _errors(data):
    with pytest.raises(InputValidationError) as exc:
        parse_analyst_inputs(data, "RELIANCE")
    return str(exc.value)


def _analyse(fixtures_dir, data=None, tmp_path=None):
    from equity_agent.pipeline import analyse

    path = AI_REL
    if data is not None:
        path = tmp_path / "RELIANCE_analyst_inputs.json"
        path.write_text(json.dumps(data), encoding="utf-8")
    return analyse("RELIANCE", cache_dir=fixtures_dir, offline=True, analyst_inputs_path=path)


@pytest.fixture(scope="module")
def res_rel_sotp(fixtures_dir):
    return _analyse(fixtures_dir)


# --------------------------------------------------------------------------- detection and validation
def test_detection_from_the_config_list(res_reliance):
    from equity_agent.research_pack import build_research_pack

    assert detect_template("Oil, Gas & Consumable Fuels", "Refineries & Marketing", multi_segment=True) == \
        "multi_segment"
    pack = build_research_pack(res_reliance)["revenue_build"]
    assert pack["detected_template"] == "multi_segment"
    assert [k["key"] for k in pack["required_kpis"]] == ["revenue_cr", "revenue_growth", "ebitda_margin"]


def test_fixture_is_valid_and_labelled_sample():
    d = _data()
    assert "sample" in d["prepared_by"].lower()
    ai = parse_analyst_inputs(d, "RELIANCE")
    assert ai.revenue_build["template"] == "multi_segment" and all(s["build_segment"] for s in ai.sotp)


def test_linked_sotp_validation():
    d = _data()
    del d["sotp"]["segments"][2]["stake"]
    assert "stake (economic interest, 0-1) is required" in _errors(d)
    d = _data()
    d["sotp"]["segments"][0]["stake"] = 1.2
    assert "stake (economic interest, 0-1) is required" in _errors(d)
    d = _data()
    del d["sotp"]["segments"][1]["build_segment"]
    d["sotp"]["segments"][1]["value_cr"] = 50000
    assert "either every segment names a build_segment" in _errors(d)
    d = _data()
    d["sotp"]["segments"][0]["metric_value_cr"] = 1000
    assert "drop value_cr / metric_value_cr" in _errors(d)


def test_multi_segment_template_rules():
    d = _data()
    d["revenue_build"]["segments"][1]["kind"] = "other"
    assert "takes no 'other' segments" in _errors(d)
    d = _data()
    d["driver_overrides"] = [{"driver": "ebitda_margin", "all_years": 0.17,
                              "source": d["sotp"]["segments"][0]["source"]}]
    assert "both set the EBITDA margin" in _errors(d)


def test_build_segments_must_match_the_sotp(fixtures_dir, tmp_path):
    d = _data()
    d["sotp"]["segments"][3]["build_segment"] = "Jio"
    with pytest.raises(InputValidationError, match="build_segment 'Jio' is not a revenue_build segment"):
        _analyse(fixtures_dir, d, tmp_path)
    d = _data()
    d["sotp"]["segments"][3]["build_segment"] = "Retail"
    with pytest.raises(InputValidationError, match="'Retail' must be valued exactly once"):
        _analyse(fixtures_dir, d, tmp_path)
    d = _data()
    del d["revenue_build"]
    with pytest.raises(InputValidationError, match="needs the multi-segment revenue build"):
        _analyse(fixtures_dir, d, tmp_path)


# --------------------------------------------------------------------------- build
def test_segment_ebitda_and_eliminations(res_rel_sotp):
    res = res_rel_sotp
    rb = res.drivers.revenue_build
    segs = _data()["revenue_build"]["segments"]
    fy = ["FY27", "FY28", "FY29", "FY30", "FY31"]
    seg_base = 0.0
    for s, d in zip(rb.segments, segs):
        k = d["kpis"]
        seg_base += k["revenue_cr"]["history"]["FY26"] * k["ebitda_margin"]["history"]["FY26"]
        for t, f in enumerate(fy):
            assert s.ebitda[t] == pytest.approx(s.revenue[t] * k["ebitda_margin"]["forecast"][f])
    reported = res.fin.lines["ebitda"][-1]
    ratio = (reported - seg_base) / seg_base
    assert rb.elim_ratio == pytest.approx(ratio)
    for t in range(5):
        assert rb.ebitda[t] == pytest.approx(sum(s.ebitda[t] for s in rb.segments) * (1 + ratio))
    # the build sets the EBITDA margin in the base case; bull / bear add the margin offset on top
    assert res.forecast.lines["ebitda"] == pytest.approx(rb.ebitda)
    assert all(o.kind == "build" for o in res.drivers.overrides["ebitda_margin"].values())


# --------------------------------------------------------------------------- SOTP
def test_sotp_mechanics(res_rel_sotp):
    res = res_rel_sotp
    v, rb = res.valuation, res.drivers.revenue_build
    assert v.target_method == "sotp" and v.sotp_linked and v.target_price == pytest.approx(v.sotp_value)
    assert v.sotp_scale == pytest.approx(1.0)
    w = v.ntm_weight
    inputs = {s["build_segment"]: s for s in _data()["sotp"]["segments"]}
    by_name = {s.name: s for s in rb.segments}
    total = 0.0
    for row in v.sotp:
        if row["segment"] == ELIM_SEGMENT:
            continue
        s, e = by_name[row["build_segment"]], inputs[row["build_segment"]]
        ebitda = ntm(s.ebitda[0], s.ebitda[1], w)
        assert row["ntm_ebitda_cr"] == pytest.approx(ebitda)
        assert row["ev_cr"] == pytest.approx(ebitda * e["multiple"])
        assert row["minority_cr"] == pytest.approx((1 - e["stake"]) * ebitda * e["multiple"])
        total += e["stake"] * ebitda * e["multiple"]
    elim = v.sotp[-1]
    assert elim["segment"] == ELIM_SEGMENT
    seg_rows = v.sotp[:-1]
    avg = sum(x["ev_cr"] for x in seg_rows) / sum(x["ntm_ebitda_cr"] for x in seg_rows)
    assert elim["multiple"] == pytest.approx(avg)
    assert elim["ntm_ebitda_cr"] == pytest.approx(v.ntm_ebitda - sum(x["ntm_ebitda_cr"] for x in seg_rows))
    total += elim["ntm_ebitda_cr"] * avg
    # net debt once, without the book minority (minorities are in the stakes)
    br = valuation_bridge(res.fin, date_of(v))
    net_cash = br["cash"] + br["investments"] - br["borrowings"]
    assert v.sotp_net_cash == pytest.approx(net_cash)
    assert v.sotp_value == pytest.approx((total + net_cash) / res.fin.shares_cr)
    assert not any(f.code == "MULTI_SEGMENT_NO_SOTP" for f in res.flags)
    from equity_agent.pipeline import summary_dict

    s = summary_dict(res)["valuation"]
    assert s["sotp_on_revenue_build"] and [x["segment"] for x in s["sotp_segments"]][-1] == ELIM_SEGMENT


def date_of(v):
    from datetime import date

    return date.fromisoformat(v.valuation_date)


def test_identity_with_full_stakes_and_one_multiple(fixtures_dir, tmp_path, res_rel_sotp):
    """All stakes 100% and every segment at one multiple: the SOTP is the EV/EBITDA method at that multiple, with the
    book minority added back (the SOTP deducts minorities through the stakes only)."""
    m = 9.0
    d = _data()
    for s in d["sotp"]["segments"]:
        s["multiple"], s["stake"] = m, 1.0
    res = _analyse(fixtures_dir, d, tmp_path)
    v = res.valuation
    br = valuation_bridge(res.fin, date_of(v))
    bnet = br["cash"] + br["investments"] - br["borrowings"] - br["minority_interest"]
    ev_method = _relative_values(res.forecast, v.ntm_weight, res.fin.shares_cr, None, m, bnet)[3]
    assert v.sotp_value == pytest.approx(ev_method + br["minority_interest"] / res.fin.shares_cr, rel=1e-12)
    assert v.sotp[-1]["multiple"] == pytest.approx(m)


def test_scenarios_use_the_sotp(res_rel_sotp):
    from equity_agent.model_engine import run_forecast
    from equity_agent.valuation import linked_sotp

    res = res_rel_sotp
    v, rb, ai = res.valuation, res.drivers.revenue_build, res.analyst
    w = v.ntm_weight
    base_ntm = ntm(rb.ebitda[0], rb.ebitda[1], w)
    for s in ("bull", "bear"):
        fc = run_forecast(res.fin, res.drivers, s, 5)
        k = ntm(fc.lines["ebitda"][0], fc.lines["ebitda"][1], w) / base_ntm
        # NTM EBITDA of the scenario at the scenario's segment multiples (tests/test_sotp_scenarios.py)
        exp = linked_sotp(rb, ai.sotp, w, k, v.sotp_net_cash, 0.0, res.fin.shares_cr, scenario=s, cfg=res.cfg)[1]
        assert v.scenarios[s].target == pytest.approx(exp)
    assert v.scenarios["base"].target == pytest.approx(v.target_price)
    assert v.scenarios["bear"].target <= v.target_price <= v.scenarios["bull"].target


# --------------------------------------------------------------------------- Excel and PDF
@pytest.fixture(scope="module")
def built_rel_sotp(res_rel_sotp, tmp_path_factory):
    from equity_agent.pipeline import write_outputs

    return write_outputs(res_rel_sotp, tmp_path_factory.mktemp("rel_sotp"), make_pdf=True)


def _rows(ws):
    return {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value}


def test_excel_parity(built_rel_sotp):
    res = built_rel_sotp
    if not recalc.available():
        pytest.skip("No recalculation engine installed")
    vals = recalc.recalc(res.xlsx_path)
    wb = openpyxl.load_workbook(res.xlsx_path)
    rb, v, n = res.drivers.revenue_build, res.valuation, res.fin.n
    ws_rb = wb[S_RB]
    rr = _rows(ws_rb)
    seg_e = [r for r in range(1, ws_rb.max_row + 1)
             if ws_rb.cell(r, 1).value == "  EBITDA (₹ Cr) = revenue x EBITDA margin"]
    r_is = _rows(wb[S_IS])["EBITDA (Operating profit)"]
    r_m = _rows(wb[S_DRV])[res.drivers.items["ebitda_margin"].label]
    for t in range(5):
        col = openpyxl.utils.get_column_letter(2 + n + t)
        assert vals[(S_RB.upper(), f"{col}{rr['EBITDA, base case (₹ Cr)']}")] == pytest.approx(rb.ebitda[t], rel=1e-9)
        assert vals[(S_RB.upper(), f"{col}{rr['  EBITDA margin, base case (Drivers)']}")] == pytest.approx(
            rb.margin[t], rel=1e-9)
        for s, r in zip(rb.segments, seg_e):
            assert vals[(S_RB.upper(), f"{col}{r}")] == pytest.approx(s.ebitda[t], rel=1e-9)
        assert vals[(S_IS.upper(), f"{col}{r_is}")] == pytest.approx(res.forecast.lines["ebitda"][t], rel=1e-9)
        dcol = openpyxl.utils.get_column_letter(YEAR_COL0 + t)
        assert str(wb[S_DRV][f"{dcol}{r_m}"].value).startswith(f"='{S_RB}'!")
    ws_v = wb[S_VAL]
    rv = _rows(ws_v)
    assert vals[(S_VAL.upper(), f"B{rv['Scenario scale: NTM EBITDA, active scenario / base-case Revenue Build']}")] == \
        pytest.approx(1.0, rel=1e-9)
    for row in v.sotp:
        r = rv[row["segment"]]
        assert vals[(S_VAL.upper(), f"B{r}")] == pytest.approx(row["ntm_ebitda_cr"], rel=1e-9)
        assert vals[(S_VAL.upper(), f"G{r}")] == pytest.approx(row["attributable_ev_cr"], rel=1e-9)
    assert vals[(S_VAL.upper(), f"G{rv['SOTP value per share (₹)']}")] == pytest.approx(v.sotp_value, rel=1e-9)
    assert vals[(S_VAL.upper(), f"C{rv['TARGET PRICE, 12 months (₹)']}")] == pytest.approx(v.target_price, rel=1e-9)
    assert vals[("DASHBOARD", "W7")] == "OK"
    ws_c = wb[S_CHK]
    assert all(vals.get((S_CHK.upper(), f"D{r}")) in ("OK", None) for r in range(5, ws_c.max_row + 1)
               if ws_c.cell(r, 4).value is not None and str(ws_c.cell(r, 1).value).startswith(("Balance", "Scenario")))


def test_pdf_shows_segment_ebitda_and_sotp(built_rel_sotp):
    from pypdf import PdfReader

    text = " ".join(" ".join((p.extract_text() or "").split()) for p in PdfReader(built_rel_sotp.pdf_path).pages)
    assert "Revenue build by segment (multi-segment template)" in text
    assert "Segment EBITDA" in text and "Eliminations / unallocated" in text
    assert "SOTP: Retail" in text and "stake 83%" in text
    assert "attributable EV" in text
