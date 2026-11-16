"""Task 10: full-stress scenarios (WACC and g offsets), BEAR_ABOVE_PRICE, target sensitivity, reverse-DCF grid."""
import copy
from datetime import date

import pytest

from equity_agent.checks import run_checks
from equity_agent.config import load_market_config
from equity_agent.model_engine import run_forecast
from equity_agent.valuation import (EPS_STEPS, PE_STEPS, REVERSE_GRID, blend, compute_valuation, scenario_rates)

CFG = load_market_config()


def test_scenario_rates_offsets_and_caps():
    rf = 0.0535
    assert scenario_rates(0.11, 0.05, rf, "base", CFG) == (0.11, 0.05)
    w, g = scenario_rates(0.11, 0.05, rf, "bear", CFG)
    assert (w, g) == pytest.approx((0.12, 0.04))
    w, g = scenario_rates(0.11, 0.05, rf, "bull", CFG)
    assert w == pytest.approx(0.10)
    assert g == pytest.approx(rf - 0.0025)  # 5.5% capped 0.25 pp below the risk-free rate
    w, g = scenario_rates(0.11, 0.03, rf, "bull", CFG)
    assert g == pytest.approx(0.035)  # below the cap: the full +0.5 pp
    _, g = scenario_rates(0.11, 0.06, rf, "bull", CFG)
    assert g == pytest.approx(0.06)  # analyst g above the cap: bull never below base
    w, g = scenario_rates(0.065, 0.05, rf, "bull", CFG)
    assert g == pytest.approx(w - 0.01)  # at least 1 pp below the scenario WACC


@pytest.mark.parametrize("name", ["res_tata", "res_asian", "res_tcs", "res_reliance"])
def test_bear_below_base_below_bull(name, request):
    v = request.getfixturevalue(name).valuation
    s = v.scenarios
    assert s["bear"].target < s["base"].target < s["bull"].target
    assert s["bear"].dcf_value < s["base"].dcf_value < s["bull"].dcf_value
    assert s["base"].target == pytest.approx(v.target_price)
    assert s["base"].wacc == pytest.approx(v.wacc) and v.wacc == pytest.approx(v.wacc_base)
    assert s["bear"].wacc == pytest.approx(v.wacc + 0.01)
    assert s["bull"].wacc == pytest.approx(v.wacc - 0.01)
    assert s["bear"].terminal_growth == pytest.approx(v.terminal_growth - 0.01)
    assert v.terminal_growth < s["bull"].terminal_growth <= v.rf - 0.0025 + 1e-12


@pytest.mark.parametrize("scen", ["bull", "bear"])
def test_active_scenario_valuation_equals_scenario_row(res_tata, scen):
    """Valuing with the scenario active (Drivers!C4 = 2 / 3) gives that scenario's row of the table."""
    r = res_tata
    fc = run_forecast(r.fin, r.drivers, scen, len(r.forecast.years))
    v = compute_valuation(r.fin, r.drivers, fc, r.market, r.cfg, peers=r.peers, compute_reverse=False,
                          valuation_date=date.fromisoformat(r.valuation.valuation_date))
    sv = r.valuation.scenarios[scen]
    assert v.wacc == pytest.approx(sv.wacc) and v.terminal_growth == pytest.approx(sv.terminal_growth)
    assert v.wacc_base == pytest.approx(r.valuation.wacc)
    assert v.dcf_value == pytest.approx(sv.dcf_value)
    assert v.target_price == pytest.approx(sv.target)


def test_bear_above_price_flag(res_tata):
    v = copy.deepcopy(res_tata.valuation)
    codes = lambda: {f.code: f.severity for f in run_checks(res_tata.fin, res_tata.drivers, v, res_tata.market,
                                                            res_tata.cfg, valuation_date=date(2026, 11, 11))}
    v.scenarios["bear"].target = v.price * 0.9
    assert "BEAR_ABOVE_PRICE" not in codes()
    v.scenarios["bear"].target = v.price * 1.1
    assert codes()["BEAR_ABOVE_PRICE"] == "high"


def test_target_grids(res_tcs):
    v = res_tcs.valuation
    dk = 1 + v.ke - v.dividend_yield
    vals = dict(v.method_values)
    w = dict(load_market_config()["target_weights"])
    assert v.target_grid_wacc_g[2][2] == pytest.approx(v.target_price)
    for i in range(5):
        for j in range(5):
            x = v.sensitivity_grid[i][j]
            exp = blend(dict(vals, dcf=x * dk), w)[0] if x is not None else None
            assert v.target_grid_wacc_g[i][j] == pytest.approx(exp)
    assert v.sens_pe == pytest.approx([v.pe_band.base * (1 + s) for s in PE_STEPS])
    assert v.sens_eps == pytest.approx([v.ntm_eps * (1 + s) for s in EPS_STEPS])
    assert v.target_grid_pe_eps[2][2] == pytest.approx(v.target_price)
    assert v.target_grid_pe_eps[4][4] == pytest.approx(blend(dict(vals, pe=v.sens_pe[4] * v.sens_eps[4]), w)[0])
    # higher multiple or EPS -> higher target
    assert v.target_grid_pe_eps[0][0] < v.target_grid_pe_eps[2][2] < v.target_grid_pe_eps[4][4]


def test_reverse_dcf_grid_brackets_the_solution(res_asian):
    v = res_asian.valuation
    assert [gr for gr, _ in v.reverse_dcf_grid] == REVERSE_GRID
    g = v.reverse_dcf_growth
    assert g is not None
    k = max(i for i, (gr, _) in enumerate(v.reverse_dcf_grid) if gr <= g)
    (g0, v0), (g1, v1) = v.reverse_dcf_grid[k], v.reverse_dcf_grid[k + 1]
    assert min(v0, v1) <= v.price <= max(v0, v1)
