"""Lender valuation: residual income, own price-to-book history, P/E, weights, scenarios, rating and flags."""
import copy
import statistics
from datetime import date

import pytest

from equity_agent.bank.checks import _gross_npa, _ri_vs_multiples, _roe_below_coe, run_bank_checks
from equity_agent.bank.valuation import (blend, compute_bank_valuation, historical_pb, residual_income, scenario_ke)
from equity_agent.valuation import capm, historical_pe, ntm_weight, pe_band, rating_for
from lender_utils import LENDERS, VALUATION_DATE, lender_cfg, lender_result


@pytest.mark.parametrize("sym", LENDERS)
def test_cost_of_equity_is_the_existing_capm(sym):
    res = lender_result(sym)
    v, cfg = res.valuation, res.cfg
    assert v.ke_base == pytest.approx(capm(cfg["risk_free_rate"], res.market.beta, cfg["equity_risk_premium"]))
    assert v.beta == res.market.beta and v.rf == cfg["risk_free_rate"] and v.erp == cfg["equity_risk_premium"]
    assert v.terminal_growth == cfg["terminal_growth"]
    assert v.scenarios["bull"].ke == pytest.approx(v.ke_base - 0.01)
    assert v.scenarios["bear"].ke == pytest.approx(v.ke_base + 0.01)
    assert v.scenarios["base"].ke == v.ke_base == v.ke


@pytest.mark.parametrize("sym", LENDERS)
def test_residual_income_recomputed_from_the_formulas(sym):
    res = lender_result(sym)
    f, v, F, d = res.fin, res.valuation, res.forecast.lines, res.drivers
    ke, g = v.ke, v.terminal_growth
    book = [f.lines["total_equity"][-1]] + F["total_equity"]
    ri = [F["profit_attributable"][t] - ke * book[t] for t in range(5)]
    assert v.ri.ri[:5] == pytest.approx(ri)
    keep = 0.5 if ri[-1] > 0 else 0.0
    g5 = d.value("asset_growth", "base", 4)
    x, f_prev = ri[-1], 1.0
    for k in range(1, 6):
        gk = g5 + (g - g5) * k / 5
        fk = 1 + (keep - 1) * k / 5
        x = x * (1 + gk) * fk / f_prev
        f_prev = fk
        ri.append(x)
    assert v.ri.ri == pytest.approx(ri) and len(v.ri.ri) == 10 == len(v.years)
    assert v.ri.stage == ["explicit"] * 5 + ["fade"] * 5
    pv = sum(r / (1 + ke) ** (t + 1) for t, r in enumerate(ri))
    tv = ri[-1] * (1 + g) / (ke - g)
    equity = book[0] + pv + tv / (1 + ke) ** 10
    assert v.ri.tv == pytest.approx(tv) and v.ri.equity_value == pytest.approx(equity)
    s = ntm_weight(f, date.fromisoformat(VALUATION_DATE))
    assert v.ntm_weight == pytest.approx(s) and 0 < s < 1
    roll = 1 + v.ke_base - v.dividend_yield
    assert v.ri_value == pytest.approx(equity / f.shares_cr * roll ** (1 - s))
    assert v.ri_value_12m == pytest.approx(v.ri_value * roll)  # rolled to a 12-month target like the DCF


def test_residual_income_properties():
    book = [1000.0, 1100.0, 1200.0, 1300.0, 1400.0, 1500.0]
    # returns exactly at the cost of equity: value = book value
    at_ke = residual_income(book, [0.12 * b for b in book[:5]], 0.10, 0.12, 0.05, 0.5)
    assert at_ke.equity_value == pytest.approx(1000.0) and at_ke.tv == pytest.approx(0.0)
    above = residual_income(book, [0.18 * b for b in book[:5]], 0.10, 0.12, 0.05, 0.5)
    below = residual_income(book, [0.08 * b for b in book[:5]], 0.10, 0.12, 0.05, 0.5)
    assert above.equity_value > 1000 > below.equity_value
    assert above.share == 0.5 and below.share == 0.0  # returns below the cost of equity converge to it
    assert below.ri[-1] == pytest.approx(0.0) and below.tv == pytest.approx(0.0)
    assert above.factor_fade == pytest.approx([0.9, 0.8, 0.7, 0.6, 0.5])
    assert above.growth_fade == pytest.approx([0.09, 0.08, 0.07, 0.06, 0.05])
    # linear in book and profit: a zero-NPV asset (earning exactly Ke on its cost) changes nothing but book
    c = 200.0
    plus = residual_income([b + c for b in book], [0.18 * b + 0.12 * c for b in book[:5]], 0.10, 0.12, 0.05, 0.5)
    assert plus.equity_value == pytest.approx(above.equity_value + c)
    assert residual_income(book, [0.18 * b for b in book[:5]], 0.10, 0.12, 0.05, 0.75).equity_value > \
        above.equity_value


@pytest.mark.parametrize("sym", LENDERS)
def test_price_to_book_mirrors_the_pe_method(sym):
    res = lender_result(sym)
    f, v, md = res.fin, res.valuation, res.market
    hist = historical_pb(f, md, 5)
    assert list(hist) == ["FY22", "FY23", "FY24", "FY25", "FY26"] and v.pb_history == hist
    k = f.years.index(2026)
    price = md.month_end_prices_unadj["2026-03"]
    assert hist["FY26"] == pytest.approx(price / (f.lines["total_equity"][k] / f.shares_cr))
    assert v.book_date == "Sep 2026" and v.book_current_cr == f.latest_bs["total_equity"]
    cur = f.market_cap / f.latest_bs["total_equity"]
    kept = {y: x for y, x in hist.items() if x <= 2 * statistics.median(hist.values())}
    med, sd = statistics.median(kept.values()), statistics.stdev(kept.values())
    base = cur + 0.5 * (med - cur)
    b = v.pb_band
    assert b.current == pytest.approx(cur) and b.median == pytest.approx(med) and b.base == pytest.approx(base)
    assert b.bear == pytest.approx(min(cur, base - sd)) and b.bull == pytest.approx(max(cur, base + sd))
    F = res.forecast.lines
    bvps12 = (v.ntm_weight * F["total_equity"][0] + (1 - v.ntm_weight) * F["total_equity"][1]) / f.shares_cr
    assert v.bvps_12m == pytest.approx(bvps12) and v.pb_value == pytest.approx(base * bvps12)
    assert v.scenarios["bear"].pb_multiple == b.bear and v.scenarios["bull"].pb_multiple == b.bull


@pytest.mark.parametrize("sym", LENDERS)
def test_pe_leg_is_the_industrial_method(sym):
    res = lender_result(sym)
    f, v = res.fin, res.valuation
    hist = historical_pe(f, res.market, 5)
    cur = f.market_cap / f.ttm["profit_for_pe"]  # market cap / trailing "Profit for PE"
    band = pe_band(hist, cur, 0.5, 2.0)
    assert v.pe_history == hist and v.pe_band.base == pytest.approx(band.base)
    F = res.forecast.lines
    eps = (v.ntm_weight * F["profit_attributable"][0] + (1 - v.ntm_weight) * F["profit_attributable"][1]) / f.shares_cr
    assert v.ntm_eps == pytest.approx(eps) and v.pe_value == pytest.approx(band.base * eps)


@pytest.mark.parametrize("sym,weights", [
    ("HDFCBANK", {"residual_income": 0.40, "pb": 0.30, "pe": 0.30}),
    ("SBIN", {"residual_income": 0.40, "pb": 0.30, "pe": 0.30}),
    ("AUBANK", {"residual_income": 0.40, "pb": 0.30, "pe": 0.30}),  # small finance bank: bank weights
    ("LICHSGFIN", {"residual_income": 0.40, "pb": 0.25, "pe": 0.35}),  # housing finance: NBFC weights
    ("BAJFINANCE", {"residual_income": 0.40, "pb": 0.25, "pe": 0.35}),
])
def test_weights_target_and_rating(sym, weights):
    res = lender_result(sym)
    v = res.valuation
    assert v.weights == pytest.approx(weights) and v.weights_config == weights
    target = sum(weights[m] * v.method_values[m] for m in weights)
    assert v.target_price == pytest.approx(target) == pytest.approx(v.core_value)
    assert v.subsidiaries_value == 0 and v.target_method == "blend" and v.group is None
    assert v.upside == pytest.approx(target / res.fin.price - 1)
    assert v.expected_total_return == pytest.approx(v.upside + v.dividend_yield)
    assert v.rating == rating_for(v.expected_total_return, res.cfg)
    assert v.prob_weighted_value == pytest.approx(sum(s.target * s.probability for s in v.scenarios.values()))
    for s in v.scenarios.values():
        assert s.target == pytest.approx(sum(weights[m] * x for m, x in
                                             (("residual_income", s.ri_value_12m), ("pb", s.pb_value),
                                              ("pe", s.pe_value))))


def test_weights_renormalise_when_a_leg_is_unavailable():
    from equity_agent.bank.forecast import run_bank_forecast
    from equity_agent.bank.valuation import not_meaningful_lender_message, usable_values

    assert usable_values({"residual_income": -10.0, "pb": 0.0, "pe": 200.0}) == {
        "residual_income": None, "pb": None, "pe": 200.0}
    v, used = blend({"residual_income": 100.0, "pb": None, "pe": 200.0}, {"residual_income": 0.5, "pb": 0.2,
                                                                         "pe": 0.3})
    assert used == pytest.approx({"residual_income": 0.625, "pe": 0.375}) and v == pytest.approx(137.5)
    assert blend({"residual_income": -50.0, "pb": 100.0, "pe": 200.0},
                 {"residual_income": 0.5, "pb": 0.2, "pe": 0.3}) == (pytest.approx(160.0),
                                                                     pytest.approx({"pb": 0.4, "pe": 0.6}))
    assert blend({"residual_income": -50.0, "pb": 0.0, "pe": None},
                 {"residual_income": 0.5, "pb": 0.2, "pe": 0.3}) == (0.0, {})

    # Mild near-term loss recovering to normal: NTM EPS <= 0 while RI and P/B stay positive -> P/E excluded (MEDIUM)
    res = lender_result("LICHSGFIN")
    d = copy.deepcopy(res.drivers)
    d.paths["expense_ratio"].start = 0.035  # FY1 loss -> NTM EPS < 0
    d.paths["expense_ratio"].ref = 0.007    # glides back to normal -> positive RI equity value
    fc = run_bank_forecast(res.fin, d, "base", 5)
    v_mild = compute_bank_valuation(res.fin, d, fc, res.market, res.cfg, peers=res.peers)
    assert v_mild.ntm_eps <= 0 and v_mild.ri_value_12m > 0 and v_mild.pb_value > 0
    assert v_mild.pe_value is None and list(v_mild.excluded_methods) == ["pe"]
    assert v_mild.weights == pytest.approx({"residual_income": 0.40 / 0.65, "pb": 0.25 / 0.65})
    fl_mild = [f for f in run_bank_checks(res.fin, d, fc, v_mild, res.market, res.cfg, peers=res.peers,
                                          snapshot=res.snapshot, detection=res.detection)
               if f.code == "METHOD_NOT_MEANINGFUL"]
    assert len(fl_mild) == 1 and fl_mild[0].severity == "medium" and "P/E" in fl_mild[0].message

    # Negative RI leg while P/B and P/E stay positive (high Ke / late-year losses): RI excluded (HIGH), multiples renormalised
    d_ri = copy.deepcopy(res.drivers)
    d_ri.paths["expense_ratio"].start = 0.007  # FY1-FY2 profitable -> positive NTM EPS & 12m BVPS
    d_ri.paths["expense_ratio"].ref = 0.08     # FY5 deep loss -> negative RI equity value
    d_ri.items["expense_ratio"].base = d_ri.items["expense_ratio"].bull = d_ri.items["expense_ratio"].bear = 0.08
    fc_ri = run_bank_forecast(res.fin, d_ri, "base", 5)
    v_ri = compute_bank_valuation(res.fin, d_ri, fc_ri, res.market, res.cfg, peers=res.peers)
    assert v_ri.ri_value_12m < 0 and v_ri.pb_value > 0 and v_ri.pe_value > 0
    assert v_ri.method_values["residual_income"] is None
    assert list(v_ri.excluded_methods) == ["residual_income"]
    assert v_ri.weights == pytest.approx({"pb": 0.25 / 0.60, "pe": 0.35 / 0.60})
    assert v_ri.target_price == pytest.approx((0.25 * v_ri.pb_value + 0.35 * v_ri.pe_value) / 0.60)
    fl_ri = [f for f in run_bank_checks(res.fin, d_ri, fc_ri, v_ri, res.market, res.cfg, peers=res.peers,
                                        snapshot=res.snapshot, detection=res.detection)
             if f.code == "METHOD_NOT_MEANINGFUL"]
    assert len(fl_ri) == 1 and fl_ri[0].severity == "high" and "residual-income" in fl_ri[0].message
    assert not_meaningful_lender_message(res.fin, v_ri) is None


def test_all_non_positive_legs_exit_4_in_pipeline_and_cli(monkeypatch, tmp_path):
    import json
    from equity_agent import cli
    from equity_agent.bank import pipeline as bank_pipeline
    from equity_agent.bank.financials import build_bank_financials
    from equity_agent.errors import DataValidationError
    from lender_utils import LENDER_FIXTURES, SRC, synthetic_group

    def wipe_equity_in_forecast(raw, kind, npa_from=None):
        fin = build_bank_financials(raw, kind, npa_from)
        # Massive quarterly expense shock anchors FY1 expense_ratio at the 25% clamp, wiping out book & earnings
        for j in range(len(fin.quarter_labels)):
            if fin.quarters.get("expenses") and fin.quarters["expenses"][j] is not None:
                fin.quarters["expenses"][j] = fin.quarters["interest_earned"][j] * 4.0
        for k in range(fin.n):
            fin.lines["operating_cost"][k] = fin.lines["interest_earned"][k] * 4.0
        return fin

    monkeypatch.setattr(bank_pipeline, "build_bank_financials", wipe_equity_in_forecast)
    with pytest.raises(DataValidationError) as exc:
        bank_pipeline.analyse_lender("LICHSGFIN", cache_dir=LENDER_FIXTURES, offline=True, cfg=lender_cfg())
    assert exc.value.exit_code == 4 and "cannot be valued by these methods" in str(exc.value)

    # Even with a bank_group whose subsidiaries have positive value, zero positive core legs still exits 4
    ai_path = tmp_path / "HDFCBANK_analyst_inputs.json"
    ai_path.write_text(json.dumps({"symbol": "HDFCBANK", "prepared_by": "test", "as_of": "2026-12-04",
                                   "bank_group": synthetic_group()}), encoding="utf-8")
    with pytest.raises(DataValidationError) as exc_g:
        bank_pipeline.analyse_lender("HDFCBANK", cache_dir=LENDER_FIXTURES, offline=True, cfg=lender_cfg(),
                                     analyst_inputs_path=ai_path)
    assert exc_g.value.exit_code == 4 and "cannot be valued" in str(exc_g.value)

    # CLI exits with code 4 and writes an error summary (never a PDF or positive/negative target)
    out = tmp_path / "cli_out"
    code = cli.main(["--ticker", "LICHSGFIN", "--offline", "--cache-dir", str(LENDER_FIXTURES),
                     "--output-dir", str(out), "--no-pdf"])
    assert code == 4
    summ = json.loads((out / "LICHSGFIN_summary.json").read_text(encoding="utf-8"))
    assert summ["status"] == "error" and summ["exit_code"] == 4 and summ["error_type"] == "DataValidationError"
    assert "cannot be valued" in summ["message"]
    assert not list(out.glob("*.xlsx"))


def test_rating_bands_are_the_industrial_ones():
    cfg = lender_cfg()
    assert [rating_for(x, cfg) for x in (0.15, 0.149, 0.05, 0.049, -0.05, -0.051)] == \
        ["BUY", "ADD", "ADD", "REDUCE", "REDUCE", "SELL"]


def test_scenario_cost_of_equity_keeps_a_spread_over_growth():
    cfg = lender_cfg()
    assert scenario_ke(0.12, 0.05, "bull", cfg) == (pytest.approx(0.11), 0.05)
    ke, g = scenario_ke(0.065, 0.05, "bull", cfg)
    assert ke == pytest.approx(0.055) and g == pytest.approx(0.045)  # at least 1 point below Ke


def test_valuation_date_changes_only_the_roll_forward_and_ntm_weights():
    res = lender_result("SBIN")
    later = compute_bank_valuation(res.fin, res.drivers, res.forecast, res.market, res.cfg, peers=res.peers,
                                   valuation_date=date(2027, 3, 31), compute_extras=False)
    assert later.ntm_weight == 0.0 and later.ri.equity_value == pytest.approx(res.valuation.ri.equity_value)
    assert later.ri_value > res.valuation.ri_value
    assert later.ntm_eps == pytest.approx(res.forecast.lines["eps"][1])


def test_peer_cross_check_is_information_not_a_leg():
    res = lender_result("BAJFINANCE")
    v = res.valuation
    pc = v.peer_check
    usable = res.peers.usable()
    assert pc["peer_count"] == len(usable) >= 2
    m_pb, m_roe = statistics.median(p.pb for p in usable), statistics.median(p.roe for p in usable)
    assert pc["roe_adjusted_peer_pb"] == pytest.approx(m_pb * pc["company_roe"] / m_roe)
    assert pc["ratio"] == pytest.approx(v.pb_base / pc["roe_adjusted_peer_pb"])
    codes = {f.code: f for f in res.flags}
    assert "PB_PEER_DIVERGENCE" in codes and codes["PB_PEER_DIVERGENCE"].severity == "medium"
    without = compute_bank_valuation(res.fin, res.drivers, res.forecast, res.market, res.cfg, peers=None)
    assert without.target_price == pytest.approx(v.target_price) and set(v.weights) == {"residual_income", "pb", "pe"}
    flags = run_bank_checks(res.fin, res.drivers, res.forecast, without, res.market, res.cfg, snapshot=res.snapshot,
                            detection=res.detection)
    assert "LENDER_PEERS_MISSING" in {f.code for f in flags}


# ---- flags ------------------------------------------------------------------ #
def test_core_forecast_flag_states_the_limit_of_the_combined_ratio():
    for sym in LENDERS:
        f = {x.code: x for x in lender_result(sym).flags}["LENDER_CORE_FORECAST"]
        assert f.severity == "medium" and f.category == "model" and "understates a credit shock" in f.message


def test_residual_income_vs_multiples_flag():
    res = lender_result("BAJFINANCE")  # RI Rs 600 vs multiples Rs 1,419: 2.4x
    f = {x.code: x for x in res.flags}["RI_MULTIPLES_DIVERGENCE"]
    assert f.severity == "high" and f.category == "model" and f.metric > 2.0
    assert _ri_vs_multiples(lender_result("LICHSGFIN").valuation, res.cfg["bank"]["checks"]) is None


def _npa_fin(values):
    f = copy.deepcopy(lender_result("BAJFINANCE").fin)
    n = len(f.quarter_labels)
    f.quarters["gross_npa"] = [None] * (n - len(values)) + list(values)
    return f


def test_gross_npa_flag_medium_high_and_silent():
    c = lender_cfg()["bank"]["checks"]
    assert _gross_npa(lender_result("HDFCBANK").fin, c) is None  # 1.24% -> 1.11%: falling
    assert _gross_npa(_npa_fin([1.0, 1.0, 1.1, 1.0, 1.05, 1.1]), c) is None  # +0.1 point: noise
    med = _gross_npa(_npa_fin([1.0, 1.0, 1.0, 1.0, 1.4, 1.3, 1.2, 1.3]), c)  # +0.3 over 4 quarters
    assert med.severity == "medium" and med.category == "company" and med.code == "GROSS_NPA_RISING"
    persistent = _gross_npa(_npa_fin([1.0, 1.0, 1.0, 1.0, 1.1, 1.2, 1.3, 1.4]), c)  # 4 quarters in a row
    severe = _gross_npa(_npa_fin([1.0, 1.2, 1.1, 1.5, 1.4, 1.9, 1.8, 2.1]), c)  # +1.1 points from the low
    assert persistent.severity == "high" and severe.severity == "high"
    assert _gross_npa(_npa_fin([1.0, 2.0, 3.0]), c) is None  # fewer than 5 quarters: not measurable
    assert _gross_npa(_npa_fin([]), c) is None
    gap = _npa_fin([1.0, 1.0, 1.0, 3.0, None, 1.0, 1.0, 1.0, 1.0, 1.05])  # only the unbroken run counts
    assert _gross_npa(gap, c) is None


def test_roe_below_cost_of_equity_at_a_premium_to_book():
    c = lender_cfg()["bank"]["checks"]
    for sym in LENDERS:  # none of the five: ROE above Ke, or (LICHSGFIN) below book value
        res = lender_result(sym)
        assert _roe_below_coe(res.fin, res.forecast, res.valuation, c) is None
    res = lender_result("HDFCBANK")
    v = copy.deepcopy(res.valuation)
    v.ke_base = 0.145  # ROE 13.7% in FY26, 14.5% in FY25, 17.2% in FY24
    one = _roe_below_coe(res.fin, res.forecast, v, c)
    assert one.severity == "medium" and one.category == "company" and "2.20x book" in one.message
    v.ke_base = 0.20  # below in each of the last 3 years and in the next two forecast years
    assert _roe_below_coe(res.fin, res.forecast, v, c).severity == "high"
    lic = lender_result("LICHSGFIN")
    v = copy.deepcopy(lic.valuation)
    v.ke_base = 0.30
    assert _roe_below_coe(lic.fin, lic.forecast, v, c) is None  # trades below book: no premium to explain


def test_extreme_upside_and_bear_above_price_reuse_the_industrial_rules():
    res = lender_result("LICHSGFIN")
    v = copy.deepcopy(res.valuation)
    v.upside = 0.55
    v.scenarios["bear"].target = v.price * 1.1
    v.scenarios["base"].target, v.scenarios["bull"].target = v.price * 1.2, v.price * 1.3
    codes = {f.code: f for f in run_bank_checks(res.fin, res.drivers, res.forecast, v, res.market, res.cfg,
                                                peers=res.peers, snapshot=res.snapshot, detection=res.detection)}
    assert codes["EXTREME_UPSIDE"].severity == "high" and codes["BEAR_ABOVE_PRICE"].severity == "high"
    v.scenarios["bear"].target = v.scenarios["base"].target + 1
    codes = {f.code for f in run_bank_checks(res.fin, res.drivers, res.forecast, v, res.market, res.cfg,
                                             peers=res.peers, snapshot=res.snapshot, detection=res.detection)}
    assert "SCENARIO_ORDER" in codes


def test_anchor_flag_per_ratio_and_combined():
    from equity_agent.bank.checks import _anchor_vs_recent
    from equity_agent.bank.drivers import build_bank_drivers
    from equity_agent.bank.forecast import run_bank_forecast

    # With regime_shift enabled (default), post-shift anchors align with recent years on all five fixtures
    for sym in LENDERS:
        assert "ANCHOR_VS_RECENT" not in {x.code for x in lender_result(sym).flags}, sym

    # With regime_shift disabled, HDFCBANK's offsetting merger jump fires HIGH naming other_income_ratio & expense_ratio
    cfg_off = lender_cfg()
    cfg_off["bank"]["anchors"]["regime_shift"]["enabled"] = False
    hd = lender_result("HDFCBANK")
    d_hd = build_bank_drivers(hd.fin, cfg_off)
    fc_hd = run_bank_forecast(hd.fin, d_hd, "base", 5)
    v_hd = compute_bank_valuation(hd.fin, d_hd, fc_hd, hd.market, cfg_off, peers=hd.peers, compute_extras=False)
    flags_hd = {x.code: x for x in run_bank_checks(hd.fin, d_hd, fc_hd, v_hd, hd.market, cfg_off,
                                                   peers=hd.peers, snapshot=hd.snapshot, detection=hd.detection)}
    assert "ANCHOR_VS_RECENT" in flags_hd
    f_hd = flags_hd["ANCHOR_VS_RECENT"]
    assert f_hd.severity == "high"
    assert "other_income_ratio" in f_hd.message and "expense_ratio" in f_hd.message

    # And SBIN with regime_shift disabled fires MEDIUM on combined pre-tax ROA (-45%)
    sb = lender_result("SBIN")
    d_sb = build_bank_drivers(sb.fin, cfg_off)
    f_sb = _anchor_vs_recent(d_sb.bank_anchors, cfg_off["bank"]["checks"])
    assert f_sb is not None and f_sb.severity == "medium" and f_sb.metric < -0.25

    # Severe combined pre-tax ROA gap (>= 50% relative and >= 50 bps) escalates to HIGH
    an_sev = copy.deepcopy(d_sb.bank_anchors)
    an_sev.median["expense_ratio"] = an_sev.recent["expense_ratio"] + 0.0085
    f_sev = _anchor_vs_recent(an_sev, cfg_off["bank"]["checks"])
    assert f_sev is not None and f_sev.severity == "high"

    # Tiny NBFC other-income ratio with large relative swing (< 35 bps abs) does not false-positive
    an_tiny = copy.deepcopy(lender_result("LICHSGFIN").drivers.bank_anchors)
    an_tiny.median["other_income_ratio"] = 0.0001
    an_tiny.recent["other_income_ratio"] = 0.0005  # -80% relative, only 4 bps abs
    assert _anchor_vs_recent(an_tiny, cfg_off["bank"]["checks"]) is None


def test_every_flag_has_a_title_and_a_family():
    from equity_agent.checks import COMPANY_CODES, FLAG_TITLES

    for sym in LENDERS:
        for f in lender_result(sym).flags:
            assert f.code in FLAG_TITLES and f.category in ("model", "company")
            assert (f.code in COMPANY_CODES) == (f.category == "company")
            assert f.severity in ("high", "medium", "low")
