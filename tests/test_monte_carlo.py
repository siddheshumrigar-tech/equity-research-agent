"""Monte Carlo on the drivers (step 7): a stored snapshot around the base case that never changes the target.

Off by default (``monte_carlo.enabled`` false); these tests switch it on with EQUITY_AGENT_MONTE_CARLO=1 or call
``simulate`` directly, so the rest of the suite does not pay for it."""
import json
import time
from pathlib import Path

import numpy as np
import openpyxl
import pytest

import recalc
from equity_agent import monte_carlo as mc
from equity_agent.pipeline import analyse, summary_dict, write_outputs

AGENT = Path(__file__).resolve().parent / "fixtures" / "agent"


def _sim(res, **kw):
    return mc.simulate(res.fin, res.drivers, res.valuation, res.cfg, analyst=res.analyst, **kw)


def _engine(res):
    return mc._Engine(res.fin, res.drivers, res.valuation, res.cfg, res.analyst)


@pytest.fixture(scope="module")
def sim_tcs(res_tcs):
    return _sim(res_tcs)


@pytest.fixture(scope="module")
def built_mc(fixtures_dir, tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setenv(mc.ENV, "1")
    try:
        res = analyse("TCS", cache_dir=fixtures_dir, offline=True)
        return write_outputs(res, tmp_path_factory.mktemp("mc"), make_pdf=True)
    finally:
        mp.undo()


def test_off_by_default(res_tcs, monkeypatch):
    monkeypatch.delenv(mc.ENV, raising=False)
    assert mc.enabled(res_tcs.cfg) is False and res_tcs.cfg["monte_carlo"]["enabled"] is False
    assert res_tcs.monte_carlo is None
    assert summary_dict(res_tcs)["valuation"]["monte_carlo"] is None
    monkeypatch.setenv(mc.ENV, "1")
    assert mc.enabled(res_tcs.cfg) is True
    monkeypatch.setenv(mc.ENV, "0")
    assert mc.enabled({"monte_carlo": {"enabled": True}}) is False


@pytest.mark.parametrize("sym,inputs", [("TCS", None), ("TATATECH", None), ("RELIANCE", None),
                                        ("TATATECH", "TATATECH_analyst_inputs.json"),
                                        ("RELIANCE", "RELIANCE_analyst_inputs.json"),
                                        ("TCS", "TCS_metals_analyst_inputs.json")])
def test_zero_shock_draw_is_the_base_target(fixtures_dir, sym, inputs):
    """Every draw runs the engine's own forecast and valuation: with no shock it is the base case, to the paisa
    (blend, linked sum of the parts, sourced overrides, a metals build with its own scenario values)."""
    res = analyse(sym, cache_dir=fixtures_dir, offline=True, analyst_inputs_path=AGENT / inputs if inputs else None)
    got = mc.base_draw_target(res.fin, res.drivers, res.valuation, res.cfg, res.analyst)
    assert got == pytest.approx(res.valuation.target_price, rel=1e-12)


def test_dispersions_follow_the_scenario_offsets(res_tcs):
    d = mc.dispersions(res_tcs.cfg)
    sc = res_tcs.cfg["scenarios"]
    assert d["sales_growth"]["up"] == d["sales_growth"]["down"] == pytest.approx(sc["growth_offset"] / 1.3)
    assert d["ebitda_margin"]["up"] == pytest.approx(sc["margin_offset"] / 1.3)
    assert d["capex"]["up"] == pytest.approx(0.1 / 1.3) and d["capex"]["down"] == pytest.approx(0.1 / 1.3)
    assert d["wacc"]["up"] == pytest.approx(0.01 / 1.3)
    assert d["terminal_growth"]["up"] == pytest.approx(0.005 / 1.3)  # two-piece: bull +0.5 pp, bear -1.0 pp
    assert d["terminal_growth"]["down"] == pytest.approx(0.01 / 1.3)


def test_each_shock_moves_the_target_the_right_way(res_tcs):
    eng, base = _engine(res_tcs), res_tcs.valuation.target_price
    z = lambda k, x: [x if i == k else 0.0 for i in range(5)]
    assert eng.target(z(0, 1.0)) > base > eng.target(z(0, -1.0))  # revenue growth
    assert eng.target(z(1, 1.0)) > base > eng.target(z(1, -1.0))  # EBITDA margin
    assert eng.target(z(2, 1.0)) < base < eng.target(z(2, -1.0))  # more capex
    assert eng.target(z(3, 1.0)) < base < eng.target(z(3, -1.0))  # higher WACC
    assert eng.target(z(4, 1.0)) > base > eng.target(z(4, -1.0))  # terminal growth


def test_a_shock_at_the_offset_is_the_scenario_driver(res_tcs):
    """z = +/-1.3 on one driver = that driver's bull / bear value: a WACC shock of +1.3 SD with nothing else moved
    gives the DCF of the bear WACC on the base forecast."""
    from equity_agent.valuation import dcf_inputs, dcf_per_share

    v, res = res_tcs.valuation, res_tcs
    eng = _engine(res)
    inp = dcf_inputs(res.forecast, res.drivers, res.cfg, stub=v.dcf_stub, roll=v.bridge_roll)
    bnet = v.cash + v.investments - v.borrowings - v.minority_interest
    dcf = dcf_per_share(inp, v.wacc_base + 0.01, v.terminal_growth_base, res.drivers.value("ronic_share"), bnet,
                        v.shares_cr)
    want = v.weights["dcf"] * dcf * (1 + v.ke - v.dividend_yield) + v.weights["pe"] * v.pe_value \
        + v.weights["ev_ebitda"] * v.ev_ebitda_value
    assert eng.target([0, 0, 0, 1.3, 0]) == pytest.approx(want, rel=1e-9)


def test_reproducible_with_the_seed(res_tata):
    a, b = _sim(res_tata, draws=300), _sim(res_tata, draws=300)
    assert a.targets == b.targets and a.seed == res_tata.cfg["monte_carlo"]["seed"]
    c = _sim(res_tata, draws=300, seed=7)
    assert c.targets != a.targets and c.seed == 7


def test_distribution_statistics(sim_tcs, res_tcs):
    r, v = sim_tcs, res_tcs.valuation
    assert r.draws == 2000 == len(r.targets) and r.base_target == v.target_price and r.price == v.price
    t = np.array(r.targets)
    assert r.mean == pytest.approx(t.mean()) and r.median == pytest.approx(np.median(t))
    p = r.percentiles
    assert p["p5"] < p["p25"] < p["p50"] < p["p75"] < p["p95"]
    assert p["p50"] == pytest.approx(r.median)
    assert abs(r.median / v.target_price - 1) < 0.03  # centred on the base case
    assert r.prob_above_price == pytest.approx((t > v.price).mean())
    assert sum(r.prob_rating.values()) == pytest.approx(1.0)
    assert set(r.prob_rating) == {"BUY", "ADD", "REDUCE", "SELL"} and r.not_valued_share == 0.0
    assert sum(r.hist_counts) == r.draws and len(r.hist_edges) == len(r.hist_counts) + 1
    # one driver's bull / bear sits at about the 10th / 90th percentile; the scenarios move all of them at once
    assert v.scenarios["bear"].target < p["p5"] and p["p95"] < v.scenarios["bull"].target


def test_growth_and_margin_shocks_are_correlated(res_tcs):
    rng = np.random.default_rng(res_tcs.cfg["monte_carlo"]["seed"])
    z = rng.standard_normal((2000, 5))
    z[:, 1] = 0.3 * z[:, 0] + (1 - 0.3 ** 2) ** 0.5 * z[:, 1]
    assert np.corrcoef(z[:, 0], z[:, 1])[0, 1] == pytest.approx(0.3, abs=0.05)
    assert abs(np.corrcoef(z[:, 0], z[:, 3])[0, 1]) < 0.06


def test_runtime_well_under_a_minute(res_tcs):
    t0 = time.perf_counter()
    r = _sim(res_tcs)
    assert r.draws == 2000 and time.perf_counter() - t0 < 20  # about 0.4 s on the build machine


def test_static_sotp_is_not_simulated(res_tcs):
    import copy

    v = copy.copy(res_tcs.valuation)
    v.target_method, v.sotp_linked = "sotp", False
    assert mc.simulate(res_tcs.fin, res_tcs.drivers, v, res_tcs.cfg) is None


def test_does_not_change_the_target_rating_or_flags(built_mc, res_tcs):
    a, b = built_mc.valuation, res_tcs.valuation
    assert built_mc.monte_carlo is not None
    assert a.target_price == b.target_price and a.rating == b.rating and a.dcf_value == b.dcf_value
    assert {s: x.target for s, x in a.scenarios.items()} == {s: x.target for s, x in b.scenarios.items()}
    assert [f.code for f in built_mc.flags] == [f.code for f in res_tcs.flags]
    assert built_mc.monte_carlo.base_target == a.target_price


def test_summary_and_research_pack(built_mc):
    s = json.loads(Path(built_mc.summary_path).read_text(encoding="utf-8"))
    m = s["valuation"]["monte_carlo"]
    assert m["draws"] == 2000 and m["seed"] == 20261204 and "stored snapshot" in m["status"]
    d = m["target_distribution"]
    assert set(d) >= {"mean", "median", "p5", "p25", "p75", "p95", "standard_deviation"}
    assert m["base_target"] == s["valuation"]["target_price"]
    assert 0 <= m["probability_target_above_price"] <= 1
    assert sum(m["probability_by_rating"].values()) == pytest.approx(1.0, abs=1e-3)
    assert [i["driver"] for i in m["inputs"]] == list(mc.SHOCKS)
    pack = json.loads(Path(built_mc.pack_path).read_text(encoding="utf-8"))
    assert pack["monte_carlo"]["target_distribution"] == d and pack["monte_carlo"]["draws"] == 2000
    assert pack["consensus"] is None and s["valuation"]["consensus"] is None  # the fixture market cache has no consensus
    assert "targets" not in m  # the 2,000 draws are not written out


def test_excel_snapshot_sheet(built_mc):
    wb = openpyxl.load_workbook(built_mc.xlsx_path)
    assert "Monte Carlo" in wb.sheetnames
    ws = wb["Monte Carlo"]
    assert "STORED SNAPSHOT, not live" in ws["A1"].value
    rows = {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value}
    r = built_mc.monte_carlo
    assert ws.cell(rows["Median (₹)"], 2).value == pytest.approx(r.median)
    assert ws.cell(rows["95th percentile (₹)"], 2).value == pytest.approx(r.percentiles["p95"])
    assert ws.cell(rows["Probability the target is above the share price"], 2).value == pytest.approx(r.prob_above_price)
    formulas = [c.coordinate for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=")]
    assert len(formulas) == 2  # only the stale check and its status are live
    h0 = rows["Bin 1"]
    assert sum(ws.cell(h0 + k, 4).value for k in range(len(r.hist_counts))) == r.draws
    if not recalc.available():
        pytest.skip("No recalculation engine (LibreOffice or the 'formulas' package) installed")
    vals = recalc.recalc(built_mc.xlsx_path)
    assert vals[("MONTE CARLO", f"B{rows['Monte Carlo snapshot status']}")] == "OK"
    assert vals[("MONTE CARLO", f"B{rows['Check: live target - base-case target at build (must be 0)']}")] == \
        pytest.approx(0, abs=0.005)
    assert vals[("CHECKS", f"D{[r_ for r_ in range(1, wb['Checks'].max_row + 1) if wb['Checks'].cell(r_, 1).value == 'MODEL CHECKS'][0]}")] == "OK"


def test_no_sheet_without_the_simulation(built_tcs):
    assert "Monte Carlo" not in openpyxl.load_workbook(built_tcs.xlsx_path, read_only=True).sheetnames


def test_pdf_exhibit(built_mc, built_tcs):
    titles = built_mc.report_exhibits
    assert "Monte Carlo: distribution of the 12-month target (2,000 draws)" in titles
    assert "Monte Carlo: target percentiles and rating probabilities" in titles
    assert not any(t.startswith("Monte Carlo") for t in built_tcs.report_exhibits)
    from pypdf import PdfReader

    text = "\n".join(p.extract_text() or "" for p in PdfReader(built_mc.pdf_path).pages)
    assert "Target above the share price" in text and "Not part of the target or the rating" in text
    assert "-0.0" not in text
    # the PDF layout rules of tests/test_pdf_layout.py hold with the extra exhibits
    lay = built_mc.report_layout
    skip = ({lay[-1]["page"]} | {p["page"] for p in lay if p["template"] == "contents"}
            | {p["page"] for p in lay if p["hard_break_after"] and p["template"] not in ("front", "contents")})
    assert not [(p["page"], p["fill"]) for p in lay if p["page"] not in skip and p["fill"] < 0.60]
    assert not [p["page"] for p in lay if p["last"] == "heading"]


def test_cli_flag_sets_the_switch(monkeypatch):
    from equity_agent import cli

    monkeypatch.delenv(mc.ENV, raising=False)
    args = cli.build_parser().parse_args(["--ticker", "TCS", "--monte-carlo"])
    assert args.monte_carlo is True
    assert cli.build_parser().parse_args(["--ticker", "TCS"]).monte_carlo is False


@pytest.mark.parametrize("check", ["test_no_iferror_zero", "test_protection_and_one_input_style", "test_print_setup",
                                   "test_units_in_headers", "test_number_formats_avoid_negative_zero",
                                   "test_named_ranges"])
def test_workbook_hygiene_holds(built_mc, check):
    """The workbook rules of tests/test_workbook_hygiene.py on a workbook with the extra sheet / block."""
    import test_workbook_hygiene as hygiene

    getattr(hygiene, check)(openpyxl.load_workbook(built_mc.xlsx_path))
