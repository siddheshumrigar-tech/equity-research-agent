"""Automatic core forecast of a lender: drivers, FY1 anchor, balance by construction, scenarios, leverage."""
import copy
import statistics

import pytest

from equity_agent.bank.checks import leverage_bound, run_bank_checks
from equity_agent.bank.drivers import build_bank_drivers, flow_anchors, half_year_growth, history_ratios, quartile
from equity_agent.bank.forecast import run_bank_forecast
from lender_utils import LENDERS, lender_cfg, lender_result


@pytest.mark.parametrize("sym", LENDERS)
@pytest.mark.parametrize("scenario", ["base", "bull", "bear"])
def test_balance_sheet_balances_by_construction(sym, scenario):
    res = lender_result(sym)
    F = res.scenario_forecasts[scenario].lines
    f = res.fin
    eq0 = f.lines["total_equity"][-1]
    for t in range(5):
        assert F["total_equity"][t] + F["other_liabilities"][t] + F["deposits"][t] + F["borrowings"][t] == \
            pytest.approx(F["total_assets"][t], rel=1e-12)
        assert F["investments"][t] + F["fixed_assets"][t] + F["other_assets"][t] == \
            pytest.approx(F["total_assets"][t], rel=1e-12)
        assert F["total_liabilities"][t] == pytest.approx(F["total_assets"][t], rel=1e-12)
        prev = eq0 if t == 0 else F["total_equity"][t - 1]
        assert F["total_equity"][t] == pytest.approx(prev + F["profit_attributable"][t] - F["dividends"][t])
        assert F["pbt"][t] == pytest.approx(F["nii"][t] + F["other_income"][t] - F["operating_cost"][t])
        assert F["net_profit"][t] == pytest.approx(F["pbt"][t] - F["tax"][t])
    if not f.deposits_reported:
        assert set(F["deposits"]) == {0.0}


def test_forecast_lines_follow_the_documented_formulas():
    res = lender_result("SBIN")
    f, d, F = res.fin, res.drivers, res.forecast.lines
    ta_prev = f.lines["total_assets"][-1]
    for t in range(5):
        ta = ta_prev * (1 + d.value("asset_growth", "base", t))
        avg = (ta + ta_prev) / 2
        assert F["total_assets"][t] == pytest.approx(ta) and F["avg_assets"][t] == pytest.approx(avg)
        assert F["nii"][t] == pytest.approx(d.value("nii_ratio", "base", t) * avg)
        assert F["other_income"][t] == pytest.approx(d.value("other_income_ratio", "base", t) * avg)
        assert F["operating_cost"][t] == pytest.approx(d.value("expense_ratio", "base", t) * avg)
        assert F["tax"][t] == pytest.approx(F["pbt"][t] * d.value("tax_rate", "base", t))
        # Screener sign, as in the reported years: a deduction is negative (history and forecast are one series)
        assert F["minority_share"][t] == pytest.approx(-F["net_profit"][t] * d.value("minority_pct", "base", t))
        assert F["profit_attributable"][t] == pytest.approx(F["net_profit"][t] + F["minority_share"][t])
        assert F["dividends"][t] == pytest.approx(F["profit_attributable"][t] * d.value("dividend_payout", "base", t))
        assert F["other_liabilities"][t] == pytest.approx(d.value("other_liab_share", "base", t) * ta)
        assert F["deposits"][t] == pytest.approx(d.value("deposit_share", "base", t) * F["funding"][t])
        assert F["eps"][t] == pytest.approx(F["profit_attributable"][t] / f.shares_cr)
        ta_prev = ta
    assert res.forecast.year_labels == ["FY27E", "FY28E", "FY29E", "FY30E", "FY31E"]


@pytest.mark.parametrize("sym", LENDERS)
def test_long_run_anchors_are_the_companys_own_anchor_window_medians(sym):
    res = lender_result(sym)
    f, d = res.fin, res.drivers
    h = history_ratios(f)
    an = d.bank_anchors
    expected_span = {"HDFCBANK": 3, "SBIN": 4}.get(sym, 10)
    assert len(an.years) == expected_span and an.years[-1] == "FY26"
    for key in ("nii_ratio", "other_income_ratio", "expense_ratio"):
        win = h[key][-expected_span:]
        assert d.items[key].base == pytest.approx(statistics.median(win))
        assert d.value(key, "base", 4) == pytest.approx(d.items[key].base)  # reached in forecast year 5
        # straight line from FY1 to the anchor
        v = [d.value(key, "base", t) for t in range(5)]
        steps = [v[t + 1] - v[t] for t in range(4)]
        assert max(steps) - min(steps) < 1e-12
    g_win, g3 = statistics.median(h["asset_growth"][-expected_span:]), statistics.median(h["asset_growth"][-3:])
    cfg = lender_cfg()
    assert d.items["asset_growth"].base == pytest.approx(min(max(min(g_win, g3), cfg["terminal_growth"]), 0.20))


def test_regime_shift_shortens_hdfcbank_and_sbin_only():
    hd = lender_result("HDFCBANK").drivers
    an_h = hd.bank_anchors
    assert an_h.years == ["FY24", "FY25", "FY26"]
    assert an_h.regime_shift["break_year"] == "FY24" and an_h.regime_shift["trigger_ratio"] == "other_income_ratio"
    assert an_h.regime_shift["z"] > 30.0
    assert set(an_h.regime_shift["triggered_ratios"]) >= {"other_income_ratio", "expense_ratio"}
    assert any("shortened from FY17-FY26 (10 years) to FY24-FY26 (3 years)" in n for n in hd.notes)
    assert an_h.to_dict()["regime_shift"]["break_year"] == "FY24"

    sb = lender_result("SBIN").drivers
    an_s = sb.bank_anchors
    assert an_s.years == ["FY23", "FY24", "FY25", "FY26"]
    assert an_s.regime_shift["break_year"] == "FY23" and an_s.regime_shift["trigger_ratio"] == "expense_ratio"
    assert an_s.regime_shift["z"] > 11.0
    assert any("shortened from FY17-FY26 (10 years) to FY23-FY26 (4 years)" in n for n in sb.notes)

    for sym in ("AUBANK", "LICHSGFIN", "BAJFINANCE"):
        an = lender_result(sym).drivers.bank_anchors
        assert an.regime_shift is None and len(an.years) == 10

    # disabling regime_shift restores the full 10-year window
    cfg_off = lender_cfg()
    cfg_off["bank"]["anchors"]["regime_shift"]["enabled"] = False
    d_off = build_bank_drivers(lender_result("HDFCBANK").fin, cfg_off)
    assert d_off.bank_anchors.regime_shift is None and len(d_off.bank_anchors.years) == 10


def test_expense_ratio_scenarios_use_the_own_anchor_window_percentiles_not_an_offset():
    for sym in LENDERS:
        res = lender_result(sym)
        span = len(res.drivers.bank_anchors.years)
        h = history_ratios(res.fin)["expense_ratio"][-span:]
        e = res.drivers.items["expense_ratio"]
        assert e.bull == pytest.approx(quartile(h, 0.25)) and e.bear == pytest.approx(quartile(h, 0.75))
        assert e.bull <= e.base <= e.bear
        assert (e.base - e.bull) != pytest.approx(e.bear - e.base) or e.bear == e.base  # not a symmetric offset
    assert quartile([1, 2, 3, 4], 0.25) == 1.75 and quartile([1, 2, 3, 4], 0.75) == 3.25  # Excel QUARTILE.INC


def test_growth_and_spread_offsets():
    res = lender_result("HDFCBANK")
    d, sc = res.drivers, res.cfg["bank"]["scenarios"]
    g, s = d.items["asset_growth"], d.items["nii_ratio"]
    assert g.bull - g.base == pytest.approx(sc["asset_growth_offset"]) == pytest.approx(g.base - g.bear)
    assert s.bull - s.base == pytest.approx(sc["spread_offset_share"] * s.base) == pytest.approx(s.base - s.bear)
    o = d.items["other_income_ratio"]
    assert o.bull == o.base == o.bear


def test_fy1_is_anchored_on_the_reported_quarters():
    res = lender_result("HDFCBANK")
    f, d = res.fin, res.drivers
    a = d.flows["nii_ratio"]
    assert a.reported == ["Jun 2026", "Sep 2026"] and a.remaining == ["Dec 2025", "Mar 2026"]
    q = f.quarters
    pos = {lab: i for i, lab in enumerate(f.quarter_labels)}
    nii = lambda lab: q["interest_earned"][pos[lab]] - q["interest_expended"][pos[lab]]
    ytd, prior = nii("Jun 2026") + nii("Sep 2026"), nii("Jun 2025") + nii("Sep 2025")
    rem = nii("Dec 2025") + nii("Mar 2026")
    assert a.ytd == ytd and a.prior == prior and a.remaining_ly == rem
    fy1 = ytd + rem * ytd / prior  # year to date + last year's remaining quarters x (1 + YTD growth)
    assert a.fy1 == pytest.approx(fy1)
    g1 = d.value("asset_growth", "base", 0)
    avg1 = f.lines["total_assets"][-1] * (1 + g1 / 2)
    assert d.value("nii_ratio", "base", 0) == pytest.approx(fy1 / avg1)
    assert res.forecast.lines["nii"][0] == pytest.approx(fy1)
    # the cost anchor adds quarterly depreciation where Screener shows it separately (NBFCs)
    b = lender_result("BAJFINANCE")
    qb, pb = b.fin.quarters, {lab: i for i, lab in enumerate(b.fin.quarter_labels)}
    cost = lambda lab: qb["expenses"][pb[lab]] + qb["depreciation"][pb[lab]]
    assert b.drivers.flows["expense_ratio"].ytd == cost("Jun 2026") + cost("Sep 2026")
    assert "other_income_ratio" not in b.drivers.flows  # a negative quarter: no usable base, 3-year ratio instead
    assert b.drivers.value("other_income_ratio", "base", 0) == pytest.approx(
        b.drivers.items["other_income_ratio"].historical)


def test_fy1_asset_growth_from_the_half_year_balance_sheet():
    res = lender_result("AUBANK")
    f, d = res.fin, res.drivers
    hy = half_year_growth(f)
    assert hy["label"] == "Sep 2026"
    h1 = 211804 / 191797 - 1
    assert hy["half_year_growth"] == pytest.approx(h1)
    assert d.value("asset_growth", "base", 0) == pytest.approx((1 + h1) ** 2 - 1)
    # a scenario offset applies to the unreported half only
    assert d.value("asset_growth", "bull", 0) - d.value("asset_growth", "base", 0) == pytest.approx(0.5 * 0.02)
    f2 = copy.deepcopy(f)
    f2.latest_bs = {"label": f.period_labels[-1], "total_assets": f.lines["total_assets"][-1]}
    d2 = build_bank_drivers(f2, lender_cfg())
    h = history_ratios(f2)["asset_growth"]
    assert d2.value("asset_growth", "base", 0) == pytest.approx(statistics.median(h[-3:]))


def test_no_quarters_falls_back_to_three_year_ratios():
    f = copy.deepcopy(lender_result("LICHSGFIN").fin)
    f.quarters, f.quarter_labels = {}, []
    flows, notes = flow_anchors(f)
    assert flows == {} and notes
    d = build_bank_drivers(f, lender_cfg())
    h = history_ratios(f)
    assert d.value("nii_ratio", "base", 0) == pytest.approx(sum(h["nii_ratio"][-3:]) / 3)


@pytest.mark.parametrize("sym", LENDERS)
def test_scenarios_are_ordered(sym):
    res = lender_result(sym)
    sv = res.valuation.scenarios
    assert sv["bear"].target <= sv["base"].target <= sv["bull"].target
    assert sv["bear"].profit_final < sv["base"].profit_final < sv["bull"].profit_final
    assert "SCENARIO_ORDER" not in {f.code for f in res.flags}


def test_leverage_bound_and_flag():
    res = lender_result("AUBANK")
    b = leverage_bound(res.fin, res.cfg)
    L = res.fin.lines
    own = max(a / e for a, e in zip(L["total_assets"][-10:], L["total_equity"][-10:]))
    assert b["own_max"] == pytest.approx(own) and b["bound"] == pytest.approx(min(own * 1.10, 20.0))
    assert "FORECAST_LEVERAGE" not in {f.code for f in res.flags}  # 10.5x in FY31E, inside 11.3x
    # growth far above what retained profit can fund: the forecast needs equity it does not have
    d = copy.deepcopy(res.drivers)
    for key in ("asset_growth",):
        it = d.items[key]
        it.base, it.bull, it.bear = 0.40, 0.42, 0.38
        d.paths[key].start, d.paths[key].ref = 0.40, 0.40
    fc = run_bank_forecast(res.fin, d, "base", 5)
    assert fc.lines["leverage"][-1] > b["bound"]
    flags = run_bank_checks(res.fin, d, fc, res.valuation, res.market, res.cfg, peers=res.peers,
                            snapshot=res.snapshot, detection=res.detection)
    lev = [f for f in flags if f.code == "FORECAST_LEVERAGE"]
    assert len(lev) == 1 and lev[0].category == "model" and "needs equity" in lev[0].message.replace(
        "needs\nequity", "needs equity")
    assert lev[0].severity == ("high" if max(fc.lines["leverage"]) > b["ceiling"] else "medium")
    assert leverage_bound(lender_result("LICHSGFIN").fin, res.cfg)["ceiling"] == 12.0


def test_flat_drivers():
    res = lender_result("HDFCBANK")
    f, d = res.fin, res.drivers
    L = f.lines
    rates = [(L["pbt"][k] - L["exceptional_items"][k] - L["adjusted_pat"][k]) / (L["pbt"][k] - L["exceptional_items"][k])
             for k in (-3, -2, -1)]
    assert d.value("tax_rate") == pytest.approx(statistics.median(rates))  # FY24's 14.5% does not set the rate
    assert d.value("dividend_payout") == pytest.approx(sum(L["dividend_payout"][-3:]) / 3)
    assert d.value("deposit_share") == pytest.approx(L["deposits"][-1] / (L["deposits"][-1] + L["borrowings"][-1]))
    assert d.value("minority_pct") == pytest.approx(sum(-L["minority_share"][k] / L["net_profit"][k]
                                                        for k in (-3, -2, -1)) / 3)
