"""Step 7 lender valuation depth: Monte Carlo simulation and Street consensus comparison for banks and NBFCs.

Both are context only: neither ever changes the base forecast, valuation weights (40/30/30 and 40/25/35), target
price or rating. Monte Carlo is off by default unless ``monte_carlo=True`` or ``EQUITY_AGENT_MONTE_CARLO=1`` is set.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
import openpyxl
import pytest
from pypdf import PdfReader

import recalc
import test_bank_workbook_hygiene as bank_hygiene
from equity_agent.bank import consensus as bank_cons
from equity_agent.bank import monte_carlo as bank_mc
from equity_agent.bank import pipeline as bank_pipe
from equity_agent.bank.build import parse_lender_inputs
from equity_agent.bank.checks import run_bank_checks
from equity_agent.bank.drivers import build_bank_drivers
from equity_agent.bank.forecast import run_bank_forecast
from equity_agent.bank.pipeline import analyse_lender, build_lender_pack, lender_summary_dict, write_lender_outputs
from equity_agent.bank.valuation import compute_bank_valuation
from equity_agent.errors import InputValidationError
from equity_agent.excel.bank_base import LENDER_SHEETS, S_BB
from equity_agent.excel.bank_workbook import build_lender_workbook
from equity_agent.excel.base import S_AI, S_CHK, S_COVER, S_DRV, S_MC, S_VAL
from equity_agent.pipeline import analyse
from lender_utils import (LENDER_FIXTURES, SRC, analyse_with, lender_cfg, lender_result, standalone_fin,
                          synthetic_build, synthetic_group)
from test_bank_report import INDUSTRIAL_ONLY, _layout_ok

MC_LENDERS = ("HDFCBANK", "SBIN", "BAJFINANCE")
HYGIENE_CHECKS = (
    "test_no_iferror_zero",
    "test_no_literal_spreads_or_thresholds",
    "test_protection_and_one_input_style",
    "test_named_ranges",
    "test_print_setup",
    "test_units_in_headers",
    "test_long_labels_moved_to_comments",
    "test_every_sheet_has_a_title_and_no_gridlines",
)


def _assert_hygiene(sym: str, wb, cmap):
    book = (sym, wb, cmap)
    for name in HYGIENE_CHECKS:
        getattr(bank_hygiene, name)(book)


@pytest.fixture(scope="module")
def mc_outputs(tmp_path_factory):
    """Run and write full outputs (Excel + PDF + JSON) with Monte Carlo enabled for HDFCBANK, SBIN, BAJFINANCE."""
    root = tmp_path_factory.mktemp("bank_mc")
    out = {}
    for sym in MC_LENDERS:
        res = analyse_lender(sym, cache_dir=LENDER_FIXTURES, offline=True, cfg=lender_cfg(), monte_carlo=True)
        wb_mem = build_lender_workbook(res)
        write_lender_outputs(res, root / sym, make_pdf=True)
        out[sym] = (res, wb_mem.lender_map)
    return out


# --------------------------------------------------------------------------- #
# 1. Default invariance & CLI / env switch
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("sym", MC_LENDERS)
def test_default_runs_change_zero_numbers_or_sheets(sym, monkeypatch):
    monkeypatch.delenv(bank_mc.ENV, raising=False)
    res = lender_result(sym)
    assert bank_mc.enabled(res.cfg) is False
    assert res.monte_carlo is None and res.consensus is None
    s = lender_summary_dict(res)
    assert s["monte_carlo"] is None and s["valuation"]["monte_carlo"] is None
    assert s["consensus"] is None and s["valuation"]["consensus"] is None
    expected_weights = {"residual_income": 0.40, "pb": 0.30, "pe": 0.30} if res.kind == "bank" else {
        "residual_income": 0.40, "pb": 0.25, "pe": 0.35
    }
    assert res.valuation.weights_config == expected_weights
    wb = build_lender_workbook(res)
    want_sheets = [sh for sh in LENDER_SHEETS if sh != S_BB or res.build is not None]
    assert wb.sheetnames == want_sheets and S_MC not in wb.sheetnames


def test_env_var_enables_monte_carlo_via_pipeline_analyse(monkeypatch):
    monkeypatch.setenv(bank_mc.ENV, "1")
    cfg = lender_cfg()
    cfg["monte_carlo"] = {**cfg.get("monte_carlo", {}), "draws": 120}
    res = analyse("HDFCBANK", cache_dir=LENDER_FIXTURES, offline=True, cfg=cfg)
    assert res.is_lender and res.monte_carlo is not None
    assert res.monte_carlo.draws == 120 and res.monte_carlo.valid_trials == 120
    assert res.valuation.target_price == pytest.approx(lender_result("HDFCBANK").valuation.target_price, rel=1e-12)


# --------------------------------------------------------------------------- #
# 2. Lender Monte Carlo engine, Excel sheet & PDF exhibit
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("sym", MC_LENDERS)
def test_zero_shock_draw_reproduces_base_target(sym):
    res = lender_result(sym)
    got = bank_mc.base_draw_target(res.fin, res.drivers, res.valuation, res.market, res.cfg, group=res.group)
    assert got == pytest.approx(res.valuation.target_price, rel=1e-12)


def test_zero_shock_draw_with_bank_build_and_group_sotp(tmp_path):
    fin_sa = standalone_fin("HDFCBANK")
    inputs = {
        "symbol": "HDFCBANK",
        "as_of": "2026-12-04",
        "bank_build": synthetic_build(fin_sa, basis="standalone"),
        "bank_group": synthetic_group(),
        "terminal": {"growth": 0.045, "rationale": "test", "source": SRC},
    }
    res = analyse_with("HDFCBANK", inputs, tmp_path)
    got = bank_mc.base_draw_target(res.fin, res.drivers, res.valuation, res.market, res.cfg, group=res.group,
                                   terminal_growth=res.analyst.terminal_growth)
    assert got == pytest.approx(res.valuation.target_price, rel=1e-12)
    sim = bank_mc.simulate(res.fin, res.drivers, res.valuation, res.market, res.cfg, group=res.group,
                           terminal_growth=res.analyst.terminal_growth, draws=200)
    assert sim is not None and sim.valid_trials == 200 and sim.p10 <= sim.p50 <= sim.p90


def test_driver_dispersions_calibrated_and_clamped():
    hdfc = lender_result("HDFCBANK")
    d_h = bank_mc.dispersions(hdfc.fin, hdfc.drivers, hdfc.cfg)
    # HDFCBANK FY24 merger inflates raw asset_growth SD > 20%; clamped to 5.0% cap
    assert d_h["asset_growth"]["raw_sd"] > 0.20 and d_h["asset_growth"]["up"] == pytest.approx(0.05)
    assert d_h["asset_growth"]["clamped"] is True
    assert 0.0015 <= d_h["nii_ratio"]["up"] <= 0.0075

    baj = lender_result("BAJFINANCE")
    d_b = bank_mc.dispersions(baj.fin, baj.drivers, baj.cfg)
    # BAJFINANCE other_income_ratio raw SD is ~1 bp; floored at 5 bps
    assert d_b["other_income_ratio"]["raw_sd"] < 0.0005 and d_b["other_income_ratio"]["up"] == pytest.approx(0.0005)
    assert d_b["cost_of_equity"]["up"] == pytest.approx(0.01 / 1.3)


@pytest.mark.parametrize("sym", ["HDFCBANK", "BAJFINANCE"])
def test_each_lender_shock_moves_target_in_expected_direction(sym):
    res = lender_result(sym)
    eng = bank_mc._Engine(res.fin, res.drivers, res.valuation, res.market, res.cfg, group=res.group)
    base = res.valuation.target_price
    unit = lambda idx, s: [s if i == idx else 0.0 for i in range(len(bank_mc.SHOCKS))]
    assert eng.target(unit(0, 1.0)) > base > eng.target(unit(0, -1.0))  # asset_growth
    assert eng.target(unit(1, 1.0)) > base > eng.target(unit(1, -1.0))  # nii_ratio
    assert eng.target(unit(2, 1.0)) > base > eng.target(unit(2, -1.0))  # other_income_ratio
    assert eng.target(unit(3, 1.0)) < base < eng.target(unit(3, -1.0))  # expense_ratio
    assert eng.target(unit(4, 1.0)) < base < eng.target(unit(4, -1.0))  # cost_of_equity


@pytest.mark.parametrize("sym", MC_LENDERS)
def test_monte_carlo_reproducibility_and_percentiles(sym, mc_outputs):
    res, _ = mc_outputs[sym]
    base_res = lender_result(sym)
    mc = res.monte_carlo
    assert mc is not None
    assert mc.draws == 2000 and mc.valid_trials == 2000 and mc.not_valued_share == 0.0
    assert mc.p5 <= mc.p10 <= mc.p25 <= mc.p50 <= mc.p75 <= mc.p90 <= mc.p95
    assert mc.p10 < mc.p50 < mc.p90
    assert mc.p50 == pytest.approx(mc.median)
    assert mc.mean == pytest.approx(float(np.mean(mc.targets)))
    assert mc.std == pytest.approx(float(np.std(mc.targets, ddof=1)))
    assert mc.prob_above_price == pytest.approx(float((np.array(mc.targets) > res.valuation.price).mean()))
    assert sum(mc.hist_counts) == mc.valid_trials and len(mc.hist_edges) == len(mc.hist_counts) + 1
    assert sum(mc.prob_rating.values()) == pytest.approx(1.0)
    # Reproducibility with seed
    a = bank_mc.simulate(res.fin, res.drivers, res.valuation, res.market, res.cfg, draws=250, seed=42)
    b = bank_mc.simulate(res.fin, res.drivers, res.valuation, res.market, res.cfg, draws=250, seed=42)
    c = bank_mc.simulate(res.fin, res.drivers, res.valuation, res.market, res.cfg, draws=250, seed=99)
    assert a.targets == b.targets and a.targets != c.targets
    # Base valuation & flags completely unchanged
    assert res.valuation.target_price == base_res.valuation.target_price
    assert res.valuation.rating == base_res.valuation.rating
    assert [f.code for f in res.flags] == [f.code for f in base_res.flags]


def test_non_positive_trials_discarded_and_valid_trials_recorded():
    base_res = lender_result("LICHSGFIN")
    d = copy.deepcopy(base_res.drivers)
    # Push expense_ratio path up so base target is barely positive and adverse shocks make both RI and EPS <= 0
    inc_fy1 = d.value("nii_ratio", "base", 0) + d.value("other_income_ratio", "base", 0)
    inc_lr = d.value("nii_ratio", "base") + d.value("other_income_ratio", "base")
    d.paths["expense_ratio"].start = inc_fy1 - 0.0010
    d.paths["expense_ratio"].ref = inc_lr - 0.0010
    d.items["expense_ratio"].base = inc_lr - 0.0010
    cfg = copy.deepcopy(base_res.cfg)
    cfg["bank"]["monte_carlo"]["sd_bounds"]["expense_ratio"] = [0.008, 0.015]
    fc = run_bank_forecast(base_res.fin, d, "base", 5)
    val = compute_bank_valuation(base_res.fin, d, fc, base_res.market, cfg)
    val_no_pb = copy.copy(val)
    val_no_pb.pb_band = copy.copy(val.pb_band)
    val_no_pb.pb_band.base = None  # disable P/B leg so draws with RI <= 0 and EPS <= 0 have no positive leg
    sim = bank_mc.simulate(base_res.fin, d, val_no_pb, base_res.market, cfg, draws=300, seed=20261204)
    assert sim is not None
    assert 0 < sim.valid_trials < sim.draws
    assert len(sim.targets) == sim.valid_trials and all(x > 0 for x in sim.targets)
    assert sim.not_valued_share == pytest.approx((sim.draws - sim.valid_trials) / sim.draws)
    assert sum(sim.hist_counts) == sim.valid_trials


@pytest.mark.parametrize("sym", MC_LENDERS)
def test_monte_carlo_workbook_recalc_hygiene_and_pdf(sym, mc_outputs, tmp_path):
    res, cmap = mc_outputs[sym]
    mc = res.monte_carlo
    s = json.loads(Path(res.summary_path).read_text(encoding="utf-8"))
    pack = json.loads(Path(res.pack_path).read_text(encoding="utf-8"))
    for d in (s["monte_carlo"], s["valuation"]["monte_carlo"], pack["monte_carlo"]):
        assert d["draws"] == 2000 and d["valid_trials"] == 2000
        assert d["p10"] <= d["p25"] <= d["p50"] <= d["p75"] <= d["p90"]
        assert d["prob_above_price"] == pytest.approx(mc.prob_above_price, abs=1e-4)

    wb = openpyxl.load_workbook(res.xlsx_path)
    assert S_MC in wb.sheetnames
    cover = wb[S_COVER]
    cover_links = [str(cover.cell(r, 2).value) for r in range(1, cover.max_row + 1) if cover.cell(r, 2).value]
    assert any(f"'{S_MC}'!A1" in x for x in cover_links)
    _assert_hygiene(sym, wb, cmap)

    vals = recalc.recalc(res.xlsx_path)
    M, C = cmap["rows"][S_MC], cmap["rows"][S_CHK]
    assert vals[("MONTE CARLO", f"B{M['status']}")] == "OK"
    assert vals[("MONTE CARLO", f"B{M['check']}")] == pytest.approx(0.0, abs=0.005)
    assert vals[("MONTE CARLO", f"B{M['price_check']}")] == pytest.approx(0.0, abs=0.005)
    assert vals[("CHECKS", f"D{C['master']}")] == "OK"
    assert vals[("CHECKS", f"D{C['mc']}")] == "OK"

    # Changing share price on Drivers makes Monte Carlo snapshot status STALE
    if sym == "HDFCBANK":
        p_coord = cmap["drv"]["price"].split("!")[1].replace("$", "")
        wb[S_DRV][p_coord].value = wb[S_DRV][p_coord].value + 25.0
        moved = tmp_path / "moved_price.xlsx"
        wb.save(moved)
        vals_m = recalc.recalc(moved)
        assert vals_m[("MONTE CARLO", f"B{M['status']}")] == "STALE: rebuild the model"

    # PDF layout & content checks
    reader = _layout_ok(res)
    text = "\n".join(p.extract_text() or "" for p in reader.pages)
    assert "Monte Carlo: distribution of the 12-month target (2,000 draws)" in res.report_exhibits
    assert "Monte Carlo: target percentiles and rating probabilities" in res.report_exhibits
    assert "10th / 90th percentile" in text and "Not part of the target or the rating" in text
    for bad in INDUSTRIAL_ONLY:
        assert bad not in text, (sym, bad)


# --------------------------------------------------------------------------- #
# 3. Lender Consensus Comparison, CONSENSUS_GAP, Excel & PDF
# --------------------------------------------------------------------------- #
def test_lender_consensus_input_validation():
    flat_ok = {
        "as_of": "2026-11-30",
        "target_price": 1050.0,
        "target_low": 900.0,
        "target_high": 1250.0,
        "analyst_count": 34,
        "rating": "buy",
        "fy1_nii_cr": 152000.0,
        "fy2_nii_cr": 171000.0,
        "fy1_net_profit_cr": 81000.0,
        "fy2_net_profit_cr": 92000.0,
        "fy1_eps": 106.0,
        "fy2_eps": 120.5,
        "source": SRC,
    }
    assert bank_cons.validate_lender_consensus(flat_ok) == []
    nested_ok = {
        "target": 1050.0,
        "analysts": 34,
        "estimates": {"FY27": {"nii_cr": 152000.0, "net_profit_cr": 81000.0, "eps": 106.0}},
        "source": SRC,
    }
    assert bank_cons.validate_lender_consensus(nested_ok) == []
    parsed = parse_lender_inputs(
        {"symbol": "HDFCBANK", "consensus": flat_ok}, "HDFCBANK", ["FY24", "FY25", "FY26"],
        ["FY27", "FY28", "FY29", "FY30", "FY31"],
    )
    assert parsed.consensus == flat_ok

    bad_cases = [
        ({"source": None}, "consensus"),
        ({"target_price": -10}, "consensus.target_price"),
        ({"target_price": 1400.0}, "between target_low and target_high"),
        ({"analyst_count": 0}, "consensus.analyst_count"),
        ({"fy1_nii_cr": 0}, "above 0"),
        ({"estimates": {"FY27": {"ebitda_cr": 5000}}}, "unknown figure"),
        ({"unknown_field": 1}, "unknown field"),
    ]
    for patch, needle in bad_cases:
        errs = bank_cons.validate_lender_consensus({**flat_ok, **patch})
        assert any(needle in e for e in errs), (patch, errs)
    with pytest.raises(InputValidationError):
        parse_lender_inputs({"symbol": "HDFCBANK", "consensus": {"target_price": 1000}}, "HDFCBANK",
                            ["FY24", "FY25", "FY26"], ["FY27", "FY28", "FY29", "FY30", "FY31"])


def test_consensus_from_yfinance_market_dict_and_gap_thresholds(monkeypatch, tmp_path):
    base = lender_result("SBIN")
    eps0 = base.fin.eps[-1]
    orig_fetch = bank_pipe.fetch_market_data

    # (a) Yahoo market consensus with >= 35% gap and >= 5 analysts -> HIGH CONSENSUS_GAP
    high_target = round(base.valuation.target_price / 0.60, 2)  # model is -40% vs consensus

    def fetch_high(symbol, *a, **kw):
        md = orig_fetch(symbol, *a, **kw)
        md.consensus = {
            "target_mean": high_target,
            "target_median": high_target - 20,
            "target_low": high_target - 200,
            "target_high": high_target + 200,
            "analysts": 36,
            "recommendation": "buy",
            "years": {
                "current": {"eps": 96.5, "eps_analysts": 32, "year_ago_eps": eps0, "revenue_cr": 999999.0},
                "next": {"eps": 108.0, "eps_analysts": 30, "revenue_cr": 1111111.0},
            },
            "source": "Yahoo Finance analyst data via yfinance (SBIN.NS)",
            "fetched_at": "2026-12-04 21:05",
        }
        return md

    monkeypatch.setattr(bank_pipe, "fetch_market_data", fetch_high)
    res_hi = analyse_lender("SBIN", cache_dir=LENDER_FIXTURES, offline=True, cfg=lender_cfg())
    assert res_hi.valuation.target_price == base.valuation.target_price
    assert [r["key"] for r in res_hi.consensus["rows"]] == ["target", "eps_fy1", "eps_fy2"]
    fl_hi = [f for f in res_hi.flags if f.code == "CONSENSUS_GAP"]
    assert len(fl_hi) == 1 and fl_hi[0].severity == "high"
    assert "CONSENSUS_GAP" in lender_summary_dict(res_hi)["high_flags_unanswered"]

    # Market-only consensus writes Section 5 on Valuation Summary, NOT on Analyst Inputs
    wb_mkt = build_lender_workbook(res_hi)
    _assert_hygiene("SBIN", wb_mkt, wb_mkt.lender_map)
    assert "cons_target" in wb_mkt.lender_map["rows"][S_VAL]
    assert S_AI not in wb_mkt.lender_map["rows"]
    p_mkt = tmp_path / "sbin_mkt"
    write_lender_outputs(res_hi, p_mkt, make_pdf=True)
    _layout_ok(res_hi)

    # (b) >= 35% gap with < 5 analysts -> MEDIUM (not HIGH); >= 20% gap -> MEDIUM; < 20% gap -> None
    cmp = dict(res_hi.consensus)
    cmp["target_gap"], cmp["analysts"] = 0.40, 4
    assert bank_cons.lender_gap_flag(cmp, res_hi.cfg).severity == "medium"
    cmp["target_gap"], cmp["analysts"] = -0.22, 18
    assert bank_cons.lender_gap_flag(cmp, res_hi.cfg).severity == "medium"
    cmp["target_gap"], cmp["analysts"] = 0.19, 25
    assert bank_cons.lender_gap_flag(cmp, res_hi.cfg) is None
    # Direct run_bank_checks call also emits CONSENSUS_GAP
    cmp["target_gap"], cmp["analysts"] = 0.36, 8
    flags_direct = run_bank_checks(base.fin, base.drivers, base.forecast, base.valuation, base.market, base.cfg,
                                   peers=base.peers, snapshot=base.snapshot, detection=base.detection, consensus=cmp)
    assert any(f.code == "CONSENSUS_GAP" and f.severity == "high" for f in flags_direct)

    # (c) Raw Yahoo info dict passed directly as market dict works via extract_market_consensus
    raw_mkt = {"targetMeanPrice": 1250.0, "numberOfAnalystOpinions": 22, "recommendationKey": "outperform",
               "fy1_eps": 98.0, "fy2_eps": 110.0}
    c_raw = bank_cons.compare_lender_consensus(base.fin, base.forecast, base.valuation, raw_mkt, cfg=base.cfg)
    assert c_raw["consensus_target"] == 1250.0 and c_raw["analysts"] == 22
    assert [r["key"] for r in c_raw["rows"]] == ["target", "eps_fy1", "eps_fy2"]


def test_sourced_consensus_overrides_market_excel_and_pdf(monkeypatch, tmp_path):
    base = lender_result("BAJFINANCE")
    eps0 = base.fin.eps[-1]
    orig_fetch = bank_pipe.fetch_market_data

    def fetch_mkt(symbol, *a, **kw):
        md = orig_fetch(symbol, *a, **kw)
        md.consensus = {
            "target_mean": 1500.0,
            "analysts": 30,
            "recommendation": "buy",
            "years": {
                "current": {"eps": 330.0, "eps_analysts": 28, "year_ago_eps": eps0},
                "next": {"eps": 405.0, "eps_analysts": 27},
            },
            "source": "Yahoo Finance analyst data via yfinance (BAJFINANCE.NS)",
            "fetched_at": "2026-12-04 21:05",
        }
        return md

    monkeypatch.setattr(bank_pipe, "fetch_market_data", fetch_mkt)
    # Sourced target ~25% above model target -> MEDIUM CONSENSUS_GAP; fy1_eps sourced, fy2_eps falls back to market
    cons_target = round(base.valuation.target_price / 0.78, 2)
    ai_path = tmp_path / "BAJFINANCE_analyst_inputs.json"
    ai_path.write_text(
        json.dumps({
            "symbol": "BAJFINANCE",
            "as_of": "2026-12-04",
            "consensus": {
                "as_of": "2026-11-30",
                "target_price": cons_target,
                "analyst_count": 29,
                "rating": "outperform",
                "fy1_nii_cr": 46000.0,
                "fy2_nii_cr": 55000.0,
                "fy1_net_profit_cr": 22500.0,
                "fy2_net_profit_cr": 27500.0,
                "fy1_eps": 362.0,
                "source": SRC,
            },
        }),
        encoding="utf-8",
    )
    res = analyse_lender("BAJFINANCE", cache_dir=LENDER_FIXTURES, offline=True, cfg=lender_cfg(),
                         analyst_inputs_path=ai_path)
    assert res.valuation.target_price == base.valuation.target_price
    assert res.valuation.rating == base.valuation.rating
    fl = [f for f in res.flags if f.code == "CONSENSUS_GAP"]
    assert len(fl) == 1 and fl[0].severity == "medium"

    rows = {r["key"]: r for r in res.consensus["rows"]}
    assert list(rows) == [
        "target", "nii_cr_fy1", "net_profit_cr_fy1", "eps_fy1",
        "nii_cr_fy2", "net_profit_cr_fy2", "eps_fy2",
    ]
    assert rows["target"]["source"] == "analyst input" and rows["target"]["consensus"] == cons_target
    assert rows["eps_fy1"]["source"] == "analyst input" and rows["eps_fy1"]["consensus"] == 362.0
    assert rows["eps_fy2"]["source"] == "market data" and rows["eps_fy2"]["consensus"] == 405.0

    wb_mem = build_lender_workbook(res)
    cmap = wb_mem.lender_map
    out_dir = tmp_path / "out"
    write_lender_outputs(res, out_dir, make_pdf=True)

    wb = openpyxl.load_workbook(res.xlsx_path)
    _assert_hygiene("BAJFINANCE", wb, cmap)
    # Existing Valuation Summary keys remain intact alongside cons_* keys
    V = cmap["rows"][S_VAL]
    for orig_key in ("pb_base", "pe_base", "m_ri", "m_pb", "m_pe", "blend", "target", "upside", "etr", "rating"):
        assert orig_key in V
    A = cmap["rows"][S_AI]
    assert "cons_target" in V and "cons_target" in A

    vals = recalc.recalc(res.xlsx_path)
    F = res.forecast.lines
    want_gap = res.valuation.target_price / cons_target - 1.0
    assert vals[("VALUATION SUMMARY", f"D{V['cons_target']}")] == pytest.approx(res.valuation.target_price, abs=0.01)
    assert vals[("VALUATION SUMMARY", f"E{V['cons_target']}")] == pytest.approx(want_gap, abs=1e-6)
    assert vals[("VALUATION SUMMARY", f"D{V['cons_nii_cr_fy1']}")] == pytest.approx(F["nii"][0], abs=0.01)
    assert vals[("VALUATION SUMMARY", f"D{V['cons_net_profit_cr_fy1']}")] == pytest.approx(
        F["profit_attributable"][0], abs=0.01
    )
    assert vals[("ANALYST INPUTS", f"D{A['cons_target']}")] == pytest.approx(res.valuation.target_price, abs=0.01)
    assert vals[("ANALYST INPUTS", f"G{A['cons_target']}")] == pytest.approx(want_gap, abs=1e-6)
    assert vals[("ANALYST INPUTS", f"D{A['cons_eps_fy2']}")] == pytest.approx(F["eps"][1], abs=0.001)

    s = json.loads(Path(res.summary_path).read_text(encoding="utf-8"))
    pack = json.loads(Path(res.pack_path).read_text(encoding="utf-8"))
    assert s["consensus"]["consensus_target"] == cons_target
    assert s["valuation"]["consensus"]["consensus_target"] == cons_target
    assert pack["consensus"]["consensus_target"] == cons_target
    assert "consensus" in pack["analyst_inputs_schema"]

    reader = _layout_ok(res)
    assert "Model vs consensus (comparison only)" in res.report_exhibits
    text = "\n".join(p.extract_text() or "" for p in reader.pages)
    assert "does not change any model number" in text and SRC["title"] in text
    for bad in INDUSTRIAL_ONLY:
        assert bad not in text, bad
