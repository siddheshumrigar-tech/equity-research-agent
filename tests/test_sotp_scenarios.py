"""Linked sum of the parts in scenarios (step 7): bull / bear move every segment multiple (config
``scenarios.sotp_multiple_stress``, or a segment's sourced ``multiple_bull`` / ``multiple_bear``) on top of NTM
EBITDA, and the target grid is the SOTP at multiple x EBITDA steps instead of a WACC x g grid of one number."""
import copy
import json
import shutil
from pathlib import Path

import openpyxl
import pytest

import recalc
from equity_agent.analyst_inputs import validate_analyst_inputs
from equity_agent.pipeline import analyse, write_outputs
from equity_agent.valuation import (ELIM_SEGMENT, SOTP_EBITDA_STEPS, SOTP_MULT_STEPS, compute_valuation, linked_sotp,
                                    ntm, sotp_multiples, sotp_stress)

ROOT = Path(__file__).resolve().parents[1]
AI_REL = ROOT / "tests" / "fixtures" / "agent" / "RELIANCE_analyst_inputs.json"
SCEN = {1: "base", 2: "bull", 3: "bear"}


def _data():
    return json.loads(AI_REL.read_text(encoding="utf-8"))


def _with_override(tmp_path):
    data = _data()
    seg = data["sotp"]["segments"][2]  # Retail, 25x in the sample
    seg["multiple_bull"], seg["multiple_bear"] = 32.0, 20.0
    path = tmp_path / "RELIANCE_analyst_inputs.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def res_sotp(fixtures_dir):
    return analyse("RELIANCE", cache_dir=fixtures_dir, offline=True, analyst_inputs_path=AI_REL)


@pytest.fixture(scope="module")
def res_override(fixtures_dir, tmp_path_factory):
    return analyse("RELIANCE", cache_dir=fixtures_dir, offline=True,
                   analyst_inputs_path=_with_override(tmp_path_factory.mktemp("sotp_ov")))


@pytest.fixture(scope="module")
def built_override(res_override, tmp_path_factory):
    return write_outputs(res_override, tmp_path_factory.mktemp("sotp_ov_out"), make_pdf=False)


def test_config_stress_and_multiples(res_sotp):
    cfg = res_sotp.cfg
    assert cfg["scenarios"]["sotp_multiple_stress"] == {"bull": 0.15, "bear": -0.15}
    assert (sotp_stress(cfg, "base"), sotp_stress(cfg, "bull"), sotp_stress(cfg, "bear")) == (0.0, 0.15, -0.15)
    e = {"multiple": 10.0}
    assert sotp_multiples(e, cfg) == pytest.approx({"base": 10.0, "bull": 11.5, "bear": 8.5})
    assert sotp_multiples({"multiple": 10.0, "multiple_bear": 7.0}, cfg) == pytest.approx(
        {"base": 10.0, "bull": 11.5, "bear": 7.0})


def test_scenarios_move_the_multiples(res_sotp):
    v = res_sotp.valuation
    base = {x["segment"]: x for x in v.sotp}
    for x in v.sotp:
        if x["segment"] != ELIM_SEGMENT:
            assert x["multiple"] == x["multiple_base"]  # base case: the sourced multiple, target unchanged
            assert x["multiple_bull"] == pytest.approx(1.15 * x["multiple_base"])
            assert x["multiple_bear"] == pytest.approx(0.85 * x["multiple_base"])
    net = v.sotp_net_cash
    shares = res_sotp.fin.shares_cr
    ev = sum(x["attributable_ev_cr"] for x in v.sotp)
    for s, stress in (("bull", 0.15), ("bear", -0.15)):
        sv = v.scenarios[s]
        k = sv.target * shares - net  # attributable EV of the scenario
        scale = k / (ev * (1 + stress))  # what is left is the EBITDA scale of the scenario
        fc_e = ntm(*[compute_scale_ebitda(res_sotp, s)[t] for t in (0, 1)], v.ntm_weight)
        base_e = ntm(res_sotp.forecast.lines["ebitda"][0], res_sotp.forecast.lines["ebitda"][1], v.ntm_weight)
        assert scale == pytest.approx(fc_e / base_e, rel=1e-9)
    assert v.scenarios["bear"].target < v.target_price < v.scenarios["bull"].target
    assert v.scenarios["base"].target == pytest.approx(v.target_price)
    assert base  # rows present


def compute_scale_ebitda(res, scenario):
    from equity_agent.model_engine import run_forecast

    return run_forecast(res.fin, res.drivers, scenario, 5).lines["ebitda"]


def test_wider_than_ebitda_only(res_sotp):
    """Before: scenarios moved the SOTP only through NTM EBITDA. The multiples add to the range on both sides."""
    v, rb, ai = res_sotp.valuation, res_sotp.drivers.revenue_build, res_sotp.analyst
    for s in ("bull", "bear"):
        e = compute_scale_ebitda(res_sotp, s)
        k = ntm(e[0], e[1], v.ntm_weight) / ntm(rb.ebitda[0], rb.ebitda[1], v.ntm_weight)
        ebitda_only = linked_sotp(rb, ai.sotp, v.ntm_weight, k, v.sotp_net_cash, 0.0, res_sotp.fin.shares_cr)[1]
        gap_new, gap_old = v.scenarios[s].target - v.target_price, ebitda_only - v.target_price
        assert abs(gap_new) > abs(gap_old) and gap_new * gap_old > 0


def test_sourced_segment_override(res_sotp, res_override):
    a, b = res_sotp.valuation, res_override.valuation
    assert b.target_price == pytest.approx(a.target_price)  # the base case is not touched
    retail = [x for x in b.sotp if x["segment"] == "Retail"][0]
    assert (retail["multiple_bull"], retail["multiple_bear"]) == (32.0, 20.0)
    assert b.scenarios["bull"].target > a.scenarios["bull"].target  # 32x > 25x x 1.15
    assert b.scenarios["bear"].target < a.scenarios["bear"].target  # 20x < 25x x 0.85


def test_validation_of_scenario_multiples():
    data = _data()
    data["sotp"]["segments"][0]["multiple_bear"] = 9.0  # above the base 7.5x
    assert any("multiple_bear" in e for e in validate_analyst_inputs(data, "RELIANCE"))
    data = _data()
    data["sotp"]["segments"][0]["multiple_bull"] = 5.0  # below the base
    assert any("multiple_bull" in e for e in validate_analyst_inputs(data, "RELIANCE"))
    data = _data()
    data["sotp"]["segments"][0].update(multiple_bull=9.0, multiple_bear=6.0)
    assert validate_analyst_inputs(data, "RELIANCE") == []


def test_sotp_target_grid(res_sotp, res_tcs):
    v = res_sotp.valuation
    g = v.target_grid_sotp
    assert len(g) == len(SOTP_MULT_STEPS) and len(g[0]) == len(SOTP_EBITDA_STEPS)
    assert g[2][2] == pytest.approx(v.target_price)
    ev = sum(x["attributable_ev_cr"] for x in v.sotp)
    for i, m in enumerate(SOTP_MULT_STEPS):
        for j, e in enumerate(SOTP_EBITDA_STEPS):
            assert g[i][j] == pytest.approx((ev * (1 + m) * (1 + e) + v.sotp_net_cash) / res_sotp.fin.shares_cr)
    assert len({round(x, 2) for row in g for x in row}) > 15  # a real sensitivity, not one number 25 times
    assert v.target_grid_wacc_g == [] and v.target_grid_pe_eps == []
    # multiples: a company on the blend keeps the WACC x g and P/E grids and has no SOTP grid
    assert res_tcs.valuation.target_grid_sotp == [] and res_tcs.valuation.target_grid_wacc_g


def test_active_scenario_valuation(res_sotp):
    """The active scenario drives the SOTP, as Drivers!C4 does in Excel."""
    from equity_agent.model_engine import run_forecast

    for s in ("bull", "bear"):
        fc = run_forecast(res_sotp.fin, res_sotp.drivers, s, 5)
        v = compute_valuation(res_sotp.fin, res_sotp.drivers, fc, res_sotp.market, res_sotp.cfg,
                              peers=res_sotp.peers, analyst=res_sotp.analyst, compute_extras=False,
                              compute_reverse=False)
        assert v.target_price == pytest.approx(res_sotp.valuation.scenarios[s].target)


def _labels(ws):
    return {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if isinstance(ws.cell(r, 1).value, str)}


@pytest.mark.parametrize("c4", [1, 2, 3])
def test_excel_c4_switch_moves_the_sotp(built_override, tmp_path, c4):
    if not recalc.available():
        pytest.skip("No recalculation engine (LibreOffice or the 'formulas' package) installed")
    dst = tmp_path / f"c4_{c4}.xlsx"
    shutil.copy(built_override.xlsx_path, dst)
    wb = openpyxl.load_workbook(dst)
    wb["Drivers"]["C4"] = c4
    wb.save(dst)
    vals = recalc.recalc(dst)
    v = built_override.valuation
    sv = v.scenarios[SCEN[c4]]
    rows = _labels(wb["Valuation Summary"])
    cell = lambda col, lab: vals[("VALUATION SUMMARY", f"{col}{rows[lab]}")]
    assert cell("C", "TARGET PRICE, 12 months (₹)") == pytest.approx(sv.target, rel=1e-9)
    for x in v.sotp:
        if x["segment"] == ELIM_SEGMENT:
            continue
        lab = f"Multiple: {x['segment']}"
        assert cell("B", lab) == pytest.approx(x["multiple_base"])
        assert cell("C", lab) == pytest.approx(x["multiple_bull"])
        assert cell("D", lab) == pytest.approx(x["multiple_bear"])
        assert cell("E", lab) == pytest.approx(x[f"multiple_{SCEN[c4]}"])
        assert cell("C", x["segment"]) == pytest.approx(x[f"multiple_{SCEN[c4]}"])
    sl = _labels(wb["Scenarios"])
    assert vals[("SCENARIOS", f"C{sl['Scenario snapshot status']}")] == "OK"
    if c4 == 1:  # the live SOTP grid
        r0 = rows["Target: every segment multiple (rows) \\ NTM EBITDA (columns)"]
        for i in range(5):
            for j in range(5):
                assert vals[("VALUATION SUMMARY", f"{'BCDEF'[j]}{r0 + 1 + i}")] == pytest.approx(
                    v.target_grid_sotp[i][j], rel=1e-9)
        assert "Target: WACC (rows) \\ terminal growth (columns)" not in rows
