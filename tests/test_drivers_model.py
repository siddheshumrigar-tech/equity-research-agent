import statistics

import pytest

from equity_agent.drivers import GROWTH_OFFSET, MARGIN_OFFSET, build_drivers
from equity_agent.model_engine import actual_balance_check, run_forecast


def test_drivers_are_history_averages(fin_tata):
    d = build_drivers(fin_tata)
    L = fin_tata.lines
    # revenue growth and EBITDA margin keep the 3-year figure as history; their base is the long-run anchor
    assert d.items["sales_growth"].historical == pytest.approx((5506 / 4414) ** (1 / 3) - 1)
    exp_dso = statistics.mean(L["receivables"][k] / L["sales"][k] * 365 for k in (-3, -2, -1))
    assert d.value("dso") == pytest.approx(exp_dso)
    exp_margin = statistics.mean(L["ebitda"][k] / L["sales"][k] for k in (-3, -2, -1))
    assert d.items["ebitda_margin"].historical == pytest.approx(exp_margin)
    assert d.value("dio") == 0  # services company: no inventory
    assert d.value("dividend_payout") == pytest.approx(statistics.mean([0.60, 0.70, 0.87]))
    assert d.window_years == [2024, 2025, 2026]


def test_payable_days_basis(fin_tata, fin_asian):
    # Tata Technologies: material cost is ~21% of expenses -> service cost structure, so COGS includes employee
    # cost and payables are measured on that COGS
    d = build_drivers(fin_tata)
    L = fin_tata.lines
    assert fin_tata.cost_basis == "services"
    assert d.dpo_basis == "cogs"
    assert d.value("dpo") == pytest.approx(statistics.mean(L["trade_payables"][k] / L["cogs"][k] * 365 for k in (-3, -2, -1)))
    assert d.value("dpo") < 120
    # Asian Paints: manufacturer -> COGS basis (Screener reports ~79 days)
    da = build_drivers(fin_asian)
    assert da.dpo_basis == "cogs"
    assert 60 < da.value("dpo") < 100


def test_scenario_offsets(fin_asian):
    d = build_drivers(fin_asian)
    g = d.items["sales_growth"]
    m = d.items["ebitda_margin"]
    assert g.bull == pytest.approx(g.base + GROWTH_OFFSET)
    assert g.bear == pytest.approx(g.base - GROWTH_OFFSET)
    assert m.bull == pytest.approx(m.base + MARGIN_OFFSET)
    cx = d.items["capex_mult"]
    assert cx.base == 1.0 and cx.bull == pytest.approx(0.9) and cx.bear == pytest.approx(1.1)
    assert d.items["ronic_share"].bull > d.items["ronic_share"].base > d.items["ronic_share"].bear


def test_minority_share_forecast(fin_asian, fin_reliance):
    for fin in (fin_asian, fin_reliance):
        d = build_drivers(fin)
        L = fin.lines
        exp = statistics.mean(-L["minority_share"][k] / L["net_profit"][k] for k in (-3, -2, -1))
        assert d.value("minority_pct") == pytest.approx(exp)
        fc = run_forecast(fin, d, "base")
        F = fc.lines
        for k in range(len(fc.years)):
            pat = F["pbt"][k] - F["tax"][k]
            assert F["net_profit"][k] == pytest.approx(pat)
            assert F["minority_share"][k] == pytest.approx(-pat * d.value("minority_pct"))
            assert F["profit_attributable"][k] == pytest.approx(pat + F["minority_share"][k])
            assert F["adjusted_pat"][k] == pytest.approx(pat)
            assert F["eps"][k] == pytest.approx(F["profit_attributable"][k] / fin.shares_cr)
            assert F["dividends"][k] == pytest.approx(F["profit_attributable"][k] * d.value("dividend_payout"))
    assert d.value("minority_pct") > 0.02  # RELIANCE: minorities take a material share of PAT


def test_tax_rate_on_adjusted_pbt(fin_tcs):
    d = build_drivers(fin_tcs)
    L = fin_tcs.lines
    rates = []
    for k in (-3, -2, -1):
        adj_pbt = L["pbt"][k] - L["exceptional_items"][k]
        rates.append((adj_pbt - L["adjusted_pat"][k]) / adj_pbt)
    assert d.value("tax_rate") == pytest.approx(statistics.mean(rates))


def test_forecast_balance_sheet_balances_with_minorities(fin_reliance):
    d = build_drivers(fin_reliance)
    fc = run_forecast(fin_reliance, d, "base")
    F = fc.lines
    assert all(abs(x) < 1e-6 for x in F["balance_check"])
    mi0 = fin_reliance.lines["minority_interest"][-1]
    assert F["minority_interest"][0] == pytest.approx(mi0 - F["minority_share"][0] - F["minority_dividends"][0])


def test_loans_flat_and_outside_nwc(fin_asian):
    fc = run_forecast(fin_asian, build_drivers(fin_asian), "base")
    assert all(x == fin_asian.lines["loans_advances"][-1] for x in fc.lines["loans_advances"])
    F = fc.lines
    for k in range(5):
        assert F["nwc"][k] == pytest.approx(F["receivables"][k] + F["inventory"][k] + F["other_ca"][k]
                                            - F["trade_payables"][k] - F["other_liab"][k])


def test_cwip_held_as_a_ratio_of_capex(fin_asian):
    d = build_drivers(fin_asian)
    L = fin_asian.lines
    ratio = statistics.mean(L["cwip"][k] / L["capex"][k] for k in (-3, -2, -1))
    assert d.value("cwip_ratio") == pytest.approx(ratio)
    F = run_forecast(fin_asian, d, "base").lines
    assert F["cwip"][-1] == pytest.approx(min(ratio * F["capex"][-1], F["cwip"][-2] + F["capex"][-1]))
    assert F["capitalised"][0] == pytest.approx(L["cwip"][-1] + F["capex"][0] - F["cwip"][0])


def test_working_capital_glide(fin_tata):
    d = build_drivers(fin_tata)
    L = fin_tata.lines
    base_dso = L["receivables"][-1] / L["sales"][-1] * 365
    assert d.value("dso", "base", 0) == pytest.approx(base_dso + (d.value("dso") - base_dso) * 0.5)
    assert d.value("dso", "base", 1) == pytest.approx(d.value("dso"))
    fc = run_forecast(fin_tata, d, "base")
    assert fc.lines["receivables"][0] == pytest.approx(fc.lines["sales"][0] * d.value("dso", "base", 0) / 365)


def test_override_keeps_scenario_offset(fin_tata):
    from equity_agent.drivers import Override

    d = build_drivers(fin_tata)
    d.overrides["sales_growth"] = {0: Override(0.20, "test")}
    assert d.value("sales_growth", "base", 0) == pytest.approx(0.20)
    assert d.value("sales_growth", "bull", 0) == pytest.approx(0.20 + GROWTH_OFFSET)
    a = d.items["sales_growth"].base
    assert d.value("sales_growth", "base", 1) == pytest.approx(0.20 + (a - 0.20) / 4)  # glide from the override
    assert d.value("sales_growth", "base", 4) == pytest.approx(a)


@pytest.mark.parametrize("scenario", ["base", "bull", "bear"])
def test_balance_sheet_balances_without_plug(fin_tata, fin_asian, scenario):
    for f in (fin_tata, fin_asian):
        fc = run_forecast(f, build_drivers(f), scenario)
        assert all(abs(x) < 1e-6 for x in fc.lines["balance_check"])
    assert all(abs(x) < 1e-6 for x in actual_balance_check(fin_tata))


def test_scenarios_change_forecast_only(fin_asian):
    d = build_drivers(fin_asian)
    actual_before = list(fin_asian.lines["sales"])
    base = run_forecast(fin_asian, d, "base")
    bull = run_forecast(fin_asian, d, "bull")
    assert fin_asian.lines["sales"] == actual_before
    assert bull.lines["sales"][0] > base.lines["sales"][0]
    assert bull.lines["sales"][0] == pytest.approx(fin_asian.lines["sales"][-1] * (1 + d.value("sales_growth", "bull", 0)))
    assert bull.lines["sales"][1] == pytest.approx(bull.lines["sales"][0] * (1 + d.value("sales_growth", "bull", 1)))


def test_cash_comes_from_cash_flow(fin_tata):
    fc = run_forecast(fin_tata, build_drivers(fin_tata), "base")
    prev = fin_tata.lines["cash"][-1]
    for cash, ncf in zip(fc.lines["cash"], fc.lines["net_cash_flow"]):
        assert cash == pytest.approx(prev + ncf)
        prev = cash
