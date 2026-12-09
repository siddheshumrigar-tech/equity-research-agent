"""Sourced bank build and bank groups (sum of the parts). All analyst inputs here are synthetic test inputs."""
import copy

import pytest

from equity_agent.bank.build import detect_group, make_build, parse_lender_inputs, validate_bank_build
from equity_agent.bank.forecast import run_bank_forecast
from equity_agent.bank.valuation import compute_bank_valuation, core_paths, residual_income
from equity_agent.errors import DataValidationError, InputValidationError
from lender_utils import (LENDER_FIXTURES, SRC, analyse_real, analyse_with, lender_cfg, lender_raw, lender_result,
                          real_inputs, standalone_fin, synthetic_build, synthetic_group)

HIST = [f"FY{y}" for y in range(15, 27)]
FC = ["FY27", "FY28", "FY29", "FY30", "FY31"]


def _inputs(sym, **blocks):
    return {"symbol": sym, "prepared_by": "test", "as_of": "2026-12-04", **blocks}


# ---- bank build -------------------------------------------------------------- #
@pytest.fixture(scope="module")
def lic_build(tmp_path_factory):
    fin = lender_result("LICHSGFIN").fin
    return analyse_with("LICHSGFIN", _inputs("LICHSGFIN", bank_build=synthetic_build(fin, advances_share=0.95, credit_cost=0.002)),
                        tmp_path_factory.mktemp("lic"))


def test_build_replaces_the_core_drivers(lic_build):
    res, core = lic_build, lender_result("LICHSGFIN")
    b, d, F = res.build, res.drivers, res.forecast.lines
    assert res.forecast.with_build and b.basis == "consolidated" and b.base_year == "FY26"
    assert b.reconciliation["nim_calibration"] == pytest.approx(0.90)
    assert abs(b.reconciliation["ppop_gap"]) < 1e-9
    adv = b.advances_base
    ta_prev, adv_prev = res.fin.lines["total_assets"][-1], adv
    for t in range(5):
        assert d.value("asset_growth", "base", t) == pytest.approx(0.12)  # loan growth
        assert d.is_overridden("asset_growth", t) and d.overrides["nii_ratio"][t].kind == "build"
        adv = adv * 1.12
        assert F["advances"][t] == pytest.approx(adv)
        assert F["total_assets"][t] == pytest.approx(adv / b.advances_share)
        avg = (F["total_assets"][t] + ta_prev) / 2
        assert F["nii"][t] == pytest.approx(b.nim[t] * b.nim_calibration * avg)
        income = F["nii"][t] + F["other_income"][t]
        assert F["opex"][t] == pytest.approx(b.cost_to_income[t] * income)
        assert F["provisions"][t] == pytest.approx(b.credit_cost[t] * (adv + adv_prev) / 2)
        assert F["operating_cost"][t] == pytest.approx(F["opex"][t] + F["provisions"][t])
        assert F["ppop"][t] == pytest.approx(income - F["opex"][t])
        assert F["pbt"][t] == pytest.approx(F["ppop"][t] - F["provisions"][t])
        ta_prev, adv_prev = F["total_assets"][t], adv
    assert F["total_assets"] != pytest.approx(core.forecast.lines["total_assets"])
    codes = {f.code for f in res.flags}
    assert "LENDER_CORE_FORECAST" not in codes and "LENDER_CORE_FORECAST" in {f.code for f in core.flags}
    assert res.build.info["casa_ratio"]["history"]["FY26"] == 0.35  # information only


def test_build_scenarios_stress_credit_cost_and_cost_to_income_separately(lic_build):
    res = lic_build
    b, d = res.build, res.drivers
    bear, base, bull = (res.scenario_forecasts[s].lines for s in ("bear", "base", "bull"))
    sc = res.cfg["bank"]["scenarios"]
    for t in range(5):
        assert bear["provisions"][t] / bear["avg_advances"][t] == pytest.approx(b.credit_cost[t] * 1.5)
        assert bull["provisions"][t] / bull["avg_advances"][t] == pytest.approx(b.credit_cost[t] * 0.75)
        assert bear["opex"][t] / bear["operating_income"][t] == pytest.approx(b.cost_to_income[t] + 0.02)
        assert bull["opex"][t] / bull["operating_income"][t] == pytest.approx(b.cost_to_income[t] - 0.02)
        assert d.value("asset_growth", "bull", t) == pytest.approx(0.12 + sc["asset_growth_offset"])
        assert d.value("nii_ratio", "bear", t) < d.value("nii_ratio", "base", t)
    sv = res.valuation.scenarios
    assert sv["bear"].target < sv["base"].target < sv["bull"].target


def test_build_summary_and_pack(lic_build):
    from equity_agent.bank.pipeline import build_lender_pack, lender_summary_dict

    s = lender_summary_dict(lic_build)
    assert s["lender"]["forecast_basis"] == "bank build (sourced)" and s["lender"]["core_forecast_note"] is None
    assert s["lender"]["bank_build"]["provided"] and s["lender"]["bank_build"]["reconciliation"]["base_year"] == "FY26"
    pack = build_lender_pack(lic_build)
    items = [e["item"] for e in pack["analyst_inputs_applied"]]
    assert "Bank build: Net interest margin" in items and "Bank build (information): CASA ratio" in items
    assert all(e["source"] for e in pack["analyst_inputs_applied"])
    assert "provisions" in pack["forecast"] and "cost_to_income" in {d["key"] for d in pack["drivers"]}


def _bad(mutate):
    block = synthetic_build(lender_result("LICHSGFIN").fin, advances_share=0.95, credit_cost=0.002)
    mutate(block)
    return block


@pytest.mark.parametrize("mutate,text", [
    (lambda b: b["kpis"]["credit_cost"].pop("source"), "credit_cost: missing 'source'"),
    (lambda b: b["kpis"]["advances"]["source"].pop("date"), "source.date"),
    (lambda b: b["kpis"]["advances"]["history"].pop("FY26"), "history (at least 3 reported years to FY26) for FY26"),
    (lambda b: b["kpis"]["advances"]["history"].pop("FY24"), "for FY24 is missing"),
    (lambda b: b["kpis"]["net_interest_margin"]["forecast"].pop("FY31"), "for FY31 is missing"),
    (lambda b: b["kpis"]["net_interest_margin"]["forecast"].update(FY27=3.5), "decimals"),
    (lambda b: b["kpis"].pop("cost_to_income"), "cost_to_income: required"),
    (lambda b: b["kpis"].update(casa_ratio={}), "unknown KPI"),
    (lambda b: b.update(basis="group"), "basis must be"),
    (lambda b: b["info"].update(tier1={"history": {}, "source": SRC}), "unknown item"),
    (lambda b: b["info"]["casa_ratio"].pop("source"), "casa_ratio: missing 'source'"),
])
def test_build_schema_errors_exit_6(mutate, text, tmp_path):
    errs = validate_bank_build(_bad(mutate), HIST, FC)
    assert any(text in e for e in errs), errs
    with pytest.raises(InputValidationError) as exc:
        analyse_with("LICHSGFIN", _inputs("LICHSGFIN", bank_build=_bad(mutate)), tmp_path)
    assert text in str(exc.value) and InputValidationError.exit_code == 6


def test_build_reconciliation_rejects_figures_that_do_not_tie(tmp_path):
    fin = lender_result("LICHSGFIN").fin

    def run(**kw):
        return analyse_with("LICHSGFIN", _inputs("LICHSGFIN", bank_build=synthetic_build(fin, **kw)), tmp_path)

    with pytest.raises(InputValidationError, match="margin does not tie"):
        run(advances_share=0.95, credit_cost=0.002, calibration=0.5)  # NIM x average assets = 2x reported net interest income
    with pytest.raises(InputValidationError, match="of reported total assets"):
        run(advances_share=0.10)
    block = synthetic_build(fin, advances_share=0.95, credit_cost=0.002)
    block["kpis"]["cost_to_income"]["history"]["FY26"] += 0.05  # pre-provision profit off by more than 5%
    with pytest.raises(InputValidationError, match="pre-provision profit"):
        analyse_with("LICHSGFIN", _inputs("LICHSGFIN", bank_build=block), tmp_path)
    block = synthetic_build(fin, advances_share=0.95, credit_cost=0.002)
    block["kpis"]["cost_to_income"]["history"]["FY26"] += 0.002  # inside the tolerance: accepted, gap reported
    res = analyse_with("LICHSGFIN", _inputs("LICHSGFIN", bank_build=block), tmp_path)
    assert 0 < abs(res.build.reconciliation["ppop_gap"]) < 0.05
    with pytest.raises(InputValidationError, match="basis is 'standalone'"):
        run(advances_share=0.95, credit_cost=0.002, basis="standalone")
    # make_build is where the reconciliation lives
    with pytest.raises(InputValidationError):
        make_build(fin, synthetic_build(fin, advances_share=0.95, credit_cost=0.002, calibration=1.5), ["FY27E", "FY28E", "FY29E",
                                                                                     "FY30E", "FY31E"], lender_cfg())


def test_industrial_blocks_are_rejected_for_a_lender(tmp_path):
    for key, block in (("driver_overrides", [{"driver": "sales_growth", "all_years": 0.1, "source": SRC}]),
                       ("revenue_build", {"template": "generic"}), ("sotp", {"segments": [{}]}),
                       ("peers", {"symbols": ["ICICIBANK"], "reason": "x", "source": SRC})):
        with pytest.raises(InputValidationError, match=key):
            parse_lender_inputs(_inputs("SBIN", **{key: block}), "SBIN", HIST, FC)
    with pytest.raises(InputValidationError, match="does not match"):
        parse_lender_inputs(_inputs("HDFCBANK"), "SBIN", HIST, FC)
    ok = parse_lender_inputs(_inputs("SBIN", terminal={"growth": 0.045, "rationale": "x", "source": SRC},
                                     catalysts=[{"date": "2027-01-20", "event": "Q3 results", "source": SRC}]),
                             "SBIN", HIST, FC)
    assert ok.terminal_growth == 0.045 and ok.bank_build is None and len(ok.entries()) == 2


def test_terminal_growth_input_reaches_the_valuation(tmp_path):
    res = analyse_with("SBIN", _inputs("SBIN", terminal={"growth": 0.04, "rationale": "x", "source": SRC}), tmp_path)
    assert res.valuation.terminal_growth == 0.04 and res.drivers.bank_anchors.growth_floor == 0.04


# ---- bank groups ------------------------------------------------------------- #
def test_group_detection_on_attributable_profit():
    from equity_agent.screener_client import ScheduleItem

    cfg = lender_cfg()
    assert cfg["bank"]["group"]["profit_excess_min"] == pytest.approx(0.015)

    # HDFCBANK (+1.81%): 76,026 vs 74,671 Cr (pre-minority Net Profit was 79,219 vs 74,671)
    hd = detect_group(lender_raw("HDFCBANK"), cfg)
    assert hd.measurable and hd.year == "Mar 2026" and hd.threshold == pytest.approx(0.015)
    assert (hd.consolidated_profit, hd.standalone_profit) == (76026.0, 74671.0)
    assert hd.excess == pytest.approx(76026 / 74671 - 1) and hd.detected

    # SBIN (+4.08%): 83,299 vs 80,032 Cr
    sb = detect_group(lender_raw("SBIN"), cfg)
    assert (sb.consolidated_profit, sb.standalone_profit) == (83299.0, 80032.0)
    assert sb.excess == pytest.approx(83299 / 80032 - 1) and sb.detected

    # BAJFINANCE (+6.81%): 19,017 vs 17,804 Cr
    bj = detect_group(lender_raw("BAJFINANCE"), cfg)
    assert (bj.consolidated_profit, bj.standalone_profit) == (19017.0, 17804.0)
    assert bj.excess == pytest.approx(19017 / 17804 - 1) and bj.detected

    # ICICIBANK (+8.10%): cons Net Profit 57,936, Minority share -3,727, Profit for EPS 54,208; standalone 50,147
    icici = copy.deepcopy(lender_raw("HDFCBANK"))
    cons, alone = icici.view(True), icici.view(False)
    cons.symbol = alone.symbol = "ICICIBANK"
    ic_c = cons.tables["profit-loss"].headers.index("Mar 2026")
    ic_a = alone.tables["profit-loss"].headers.index("Mar 2026")
    cons.tables["profit-loss"].rows["Net Profit"][ic_c] = 57936.0
    alone.tables["profit-loss"].rows["Net Profit"][ic_a] = 50147.0
    cons.schedule("profit-loss", "Net Profit")["Minority share"].values["Mar 2026"] = -3727.0
    cons.schedule("profit-loss", "Net Profit")["Profit for EPS"].values["Mar 2026"] = 54208.0
    alone.schedule("profit-loss", "Net Profit")["Profit for EPS"].values["Mar 2026"] = 50147.0
    ic = detect_group(icici, cfg)
    assert ic.detected and (ic.consolidated_profit, ic.standalone_profit) == (54208.0, 50147.0)
    assert ic.excess == pytest.approx(54208 / 50147 - 1)

    # Non-groups: LICHSGFIN (+0.16%) and AUBANK (out-of-date consolidated page)
    lic = detect_group(lender_raw("LICHSGFIN"), cfg)
    assert lic.measurable and not lic.detected and lic.excess == pytest.approx(5604 / 5595 - 1)
    au = detect_group(lender_raw("AUBANK"), cfg)
    assert not au.measurable and not au.detected and "out of date" in au.note

    # Synthetic bank whose pre-minority Net Profit is +6.0% solely due to minority holders, while Profit for EPS is +0.5%
    syn = copy.deepcopy(lender_raw("HDFCBANK"))
    sc, sa = syn.view(True), syn.view(False)
    sc.tables["profit-loss"].rows["Net Profit"][ic_c] = 10600.0
    sa.tables["profit-loss"].rows["Net Profit"][ic_a] = 10000.0
    sc.schedule("profit-loss", "Net Profit")["Minority share"].values["Mar 2026"] = -550.0
    sc.schedule("profit-loss", "Net Profit")["Profit for EPS"].values["Mar 2026"] = 10050.0
    sa.schedule("profit-loss", "Net Profit")["Profit for EPS"] = ScheduleItem(values={"Mar 2026": 10000.0})
    det_syn = detect_group(syn, cfg)
    assert det_syn.measurable and not det_syn.detected and det_syn.excess == pytest.approx(0.005)

    # Fallback when Profit for EPS is absent: Net Profit + Minority share still gives +0.5% (not detected)
    del sc.schedule("profit-loss", "Net Profit")["Profit for EPS"]
    det_fb = detect_group(syn, cfg)
    assert det_fb.measurable and not det_fb.detected and det_fb.excess == pytest.approx(0.005)


def test_group_without_sotp_is_flagged_high_and_valued_on_consolidated():
    for sym in ("HDFCBANK", "SBIN", "BAJFINANCE"):
        res = lender_result(sym)
        f = {x.code: x for x in res.flags}["BANK_GROUP_NO_SOTP"]
        assert f.severity == "high" and f.category == "model" and "bank_group" in f.message
        assert res.fin.consolidated and res.valuation.group is None and res.valuation.target_method == "blend"
    for sym in ("AUBANK", "LICHSGFIN"):
        assert "BANK_GROUP_NO_SOTP" not in {x.code for x in lender_result(sym).flags}


@pytest.fixture(scope="module")
def hdfc_sotp(tmp_path_factory):
    return analyse_with("HDFCBANK", _inputs("HDFCBANK", bank_group=synthetic_group()),
                        tmp_path_factory.mktemp("hdfc"))


def test_sum_of_the_parts_values_the_bank_on_standalone_plus_subsidiaries(hdfc_sotp):
    res = hdfc_sotp
    f, v, g = res.fin, res.valuation, res.group
    assert not f.consolidated and f.lines["net_profit"][-1] == 74671  # Screener standalone figures
    assert "BANK_GROUP_NO_SOTP" not in {x.code for x in res.flags}
    gross = 0.50 * 150000 + 0.90 * 60000
    assert g.gross_value_cr == pytest.approx(gross) and g.value_cr == pytest.approx(gross * 0.80)
    # review L1: today's value rolled forward 12 months with the residual-income factor (1 + Ke base - yield)
    roll = 1 + v.roll_rate
    assert v.group["subsidiaries_value_per_share_today"] == pytest.approx(gross * 0.80 / f.shares_cr)
    assert v.subsidiaries_value == pytest.approx(gross * 0.80 / f.shares_cr * roll)
    assert v.group["subsidiaries_value_per_share"] == pytest.approx(v.subsidiaries_value)
    assert v.target_method == "sotp" and v.target_price == pytest.approx(v.core_value + v.subsidiaries_value)
    assert v.core_value == pytest.approx(sum(w * v.method_values[m] for m, w in v.weights.items()))
    # the investment at cost is out of net worth in every year, the dividends (after tax) out of profit
    F = res.forecast.lines
    book, profit, removed = core_paths(f, res.drivers, res.forecast, g)
    assert book[0] == pytest.approx(f.lines["total_equity"][-1] - 12000)
    assert book[1:] == pytest.approx([e - 12000 for e in F["total_equity"]])
    ta = f.lines["total_assets"]
    ratio = 1500 / ((ta[-1] + ta[-2]) / 2)
    tax = res.drivers.value("tax_rate")
    assert removed == pytest.approx([min(ratio * a, max(0.0, oi)) * (1 - tax)
                                     for a, oi in zip(F["avg_assets"], F["other_income"])])
    assert profit == pytest.approx([p - r for p, r in zip(F["profit_attributable"], removed)])
    assert v.ri.book0 == pytest.approx(book[0]) and v.ri.profit == pytest.approx(profit)
    # multiples of the bank alone: scaled by (1 - subsidiaries' share of market value) x book (profit) ratio
    sigma = g.value_cr / f.market_cap
    # review L2: the current P/B's book (book date) and the current P/E's earnings (TTM when positive)
    from equity_agent.bank.valuation import current_book
    from datetime import date
    b0 = current_book(f, date.fromisoformat(res.cfg["valuation_date"]))
    ttm = f.ttm.get("profit_for_pe")
    p0 = ttm if ttm and ttm > 0 else f.lines["profit_for_pe"][-1]
    assert v.pb_current == pytest.approx(f.market_cap / b0 * v.group["pb_multiple_factor"])
    assert v.group["book_for_factor"] == pytest.approx(b0) and v.group["earnings_for_factor"] == pytest.approx(p0)
    assert v.group["pb_multiple_factor"] == pytest.approx((1 - sigma) * b0 / (b0 - 12000))
    assert v.group["pe_multiple_factor"] == pytest.approx((1 - sigma) * p0 / (p0 - 1500 * (1 - tax)))
    plain = compute_bank_valuation(f, res.drivers, res.forecast, res.market, res.cfg, peers=res.peers)
    assert v.pb_band.base == pytest.approx(plain.pb_band.base * v.group["pb_multiple_factor"])
    assert v.pe_band.base == pytest.approx(plain.pe_band.base * v.group["pe_multiple_factor"])
    for s in v.scenarios.values():
        assert s.subsidiaries_value == pytest.approx(v.subsidiaries_value)
    assert v.scenarios["bear"].target < v.scenarios["base"].target < v.scenarios["bull"].target


def test_identity_no_subsidiary_no_adjustment_equals_standalone_only(hdfc_sotp):
    """Zero cost, zero dividends and a subsidiary worth nothing: exactly the standalone-only valuation."""
    res = hdfc_sotp
    from equity_agent.bank.build import make_group

    empty = make_group(synthetic_group(cost=0.0, dividends=0.0, discount=0.0, subs=[
        {"name": "Nil", "stake": 1.0, "listed": False, "value_cr": 0.0, "method": "test", "source": SRC}]))
    plain = compute_bank_valuation(res.fin, res.drivers, res.forecast, res.market, res.cfg, peers=res.peers)
    v = compute_bank_valuation(res.fin, res.drivers, res.forecast, res.market, res.cfg, peers=res.peers, group=empty)
    assert v.target_price == pytest.approx(plain.target_price, rel=1e-12)
    for m in ("residual_income", "pb", "pe"):
        assert v.method_values[m] == pytest.approx(plain.method_values[m], rel=1e-12)
    for s in ("bear", "base", "bull"):
        assert v.scenarios[s].target == pytest.approx(plain.scenarios[s].target, rel=1e-12)


def test_identity_no_double_counting_in_residual_income(hdfc_sotp):
    """A subsidiary carried at cost C, valued at C with no discount, whose dividend just earns the cost of equity
    on C: taking it out of the bank and adding it back as a part leaves the equity value unchanged."""
    res = hdfc_sotp
    f, cfg = res.fin, res.cfg
    from equity_agent.bank.build import make_group
    from equity_agent.bank.drivers import build_bank_drivers
    from equity_agent.drivers import Override

    d = build_bank_drivers(f, cfg)
    for t in range(5):  # a flat balance sheet, so the dividend removed is the same amount every year
        d.overrides.setdefault("asset_growth", {})[t] = Override(0.0, "test")
    fc = run_bank_forecast(f, d, "base", 5)
    plain = compute_bank_valuation(f, d, fc, res.market, cfg, compute_extras=False)
    ke, tax = plain.ke, d.value("tax_rate")
    cost = 50000.0
    ta = f.lines["total_assets"]
    # dividend_0 such that (dividend share of average assets) x FY1+ average assets x (1 - tax) = Ke x cost
    div0 = ke * cost / (1 - tax) * ((ta[-1] + ta[-2]) / 2) / ta[-1]
    grp = make_group(synthetic_group(cost=cost, dividends=div0, discount=0.0, subs=[
        {"name": "At cost", "stake": 1.0, "listed": False, "value_cr": cost, "method": "carrying cost",
         "source": SRC}]))
    v = compute_bank_valuation(f, d, fc, res.market, cfg, group=grp, compute_extras=False)
    assert v.group["profit_removed_cr"] == pytest.approx([ke * cost] * 5)
    assert v.ri.equity_value + cost == pytest.approx(plain.ri.equity_value, rel=1e-12)
    # counted twice it would be worth `cost` more: the identity has teeth
    twice = residual_income([b + cost for b in v.ri.book_open] + [0.0], plain.ri.profit, 0.0, ke, v.terminal_growth,
                            0.5)
    assert abs(twice.equity_value + cost - plain.ri.equity_value) > 0.5 * cost


def test_identity_book_value_at_one_times_book(hdfc_sotp):
    """At 1.0x book, removing the investment at cost and adding the subsidiary at that cost gives back book value."""
    res = hdfc_sotp
    book, _, _ = core_paths(res.fin, res.drivers, res.forecast, res.group)
    assert 1.0 * book[0] + res.group.cost_cr == pytest.approx(res.fin.lines["total_equity"][-1])


def test_group_inputs_need_sources_and_standalone_data(tmp_path):
    g = synthetic_group()
    g["subsidiaries"][0].pop("source")
    with pytest.raises(InputValidationError, match=r"subsidiaries\[0\]: missing 'source'"):
        analyse_with("HDFCBANK", _inputs("HDFCBANK", bank_group=g), tmp_path)
    g = synthetic_group()
    g["holding_company_discount"] = {"value": 20, "source": SRC}
    with pytest.raises(InputValidationError, match="holding_company_discount"):
        analyse_with("HDFCBANK", _inputs("HDFCBANK", bank_group=g), tmp_path)
    g = synthetic_group()
    g["subsidiaries"][1].pop("method")
    with pytest.raises(InputValidationError, match="unlisted subsidiary needs 'method'"):
        analyse_with("HDFCBANK", _inputs("HDFCBANK", bank_group=g), tmp_path)
    g = synthetic_group()
    del g["investment_in_subsidiaries_cost_cr"]
    with pytest.raises(InputValidationError, match="investment_in_subsidiaries_cost_cr"):
        analyse_with("HDFCBANK", _inputs("HDFCBANK", bank_group=g), tmp_path)


def test_sbin_sum_of_the_parts_succeeds_and_recalculates_in_excel(tmp_path):
    """H2 + L5: SBIN standalone drops FY15-FY18 with a warning, models FY19-FY26, clears BANK_GROUP_NO_SOTP,
    validates bank_build against standalone's kept years, and passes Excel recalculation parity."""
    import recalc
    from equity_agent.excel.bank_workbook import write_lender_model, build_lender_workbook
    from lender_workbook_utils import compare, expected_cells

    sbin_sotp = synthetic_group(
        cost=18500.0, dividends=2200.0, discount=0.20,
        subs=[{"name": "SBI Life Insurance", "stake": 0.554, "listed": True, "value_cr": 165000.0, "source": dict(SRC)},
              {"name": "SBI Cards", "stake": 0.686, "listed": True, "value_cr": 68000.0, "source": dict(SRC)},
              {"name": "SBI Funds Management", "stake": 0.620, "listed": False, "value_cr": 95000.0,
               "method": "28x FY26 PAT", "source": dict(SRC)}],
    )
    res = analyse_with("SBIN", _inputs("SBIN", bank_group=sbin_sotp), tmp_path)
    assert not res.fin.consolidated and res.fin.years == list(range(2019, 2027))
    assert "BANK_GROUP_NO_SOTP" not in {f.code for f in res.flags}
    assert res.valuation.target_method == "sotp" and res.valuation.target_price > 0
    assert any("FY2017" in w and "FY2018" in w for w in res.warnings)

    # L5: bank_build history years are validated against standalone SBIN's kept years (FY19..FY26), so FY17 is rejected
    fin_alone = standalone_fin("SBIN")
    bad_build = synthetic_build(fin_alone)
    bad_build["kpis"]["advances"]["history"]["FY17"] = 1500000.0  # present on consolidated, dropped on standalone
    with pytest.raises(InputValidationError, match="FY17"):
        analyse_with("SBIN", _inputs("SBIN", bank_group=sbin_sotp, bank_build=bad_build), tmp_path)

    # Excel model writes cleanly and passes full recalculation parity
    xlsx_path = tmp_path / "SBIN_SOTP.xlsx"
    write_lender_model(xlsx_path, res, cache_values=False)
    assert xlsx_path.exists()
    if recalc.available():
        wb = build_lender_workbook(res)
        p = tmp_path / "SBIN_SOTP_recalc.xlsx"
        wb.save(p)
        vals = recalc.recalc(p)
        bad, n_checked, worst = compare(vals, expected_cells(res, wb.lender_map, "base"))
        assert not bad and n_checked >= 500 and worst < 1e-9


def test_build_and_group_together_use_the_standalone_basis(tmp_path):
    fin = standalone_fin("HDFCBANK")
    res = analyse_with("HDFCBANK", _inputs("HDFCBANK", bank_group=synthetic_group(),
                                           bank_build=synthetic_build(fin)), tmp_path)
    assert res.build.basis == "standalone" and res.group is not None and res.forecast.with_build
    with pytest.raises(InputValidationError, match="basis is 'consolidated'"):
        analyse_with("HDFCBANK", _inputs("HDFCBANK", bank_group=synthetic_group(),
                                         bank_build=synthetic_build(fin, basis="consolidated")), tmp_path)


# ---- review L3: dividend removal capped at the forecast other income --------------------------------------- #
def test_dividend_removal_never_exceeds_forecast_other_income(hdfc_sotp):
    res = hdfc_sotp
    from equity_agent.bank.build import make_group

    huge = make_group(synthetic_group(dividends=1e6))  # far above any year's other income
    book, profit, removed = core_paths(res.fin, res.drivers, res.forecast, huge)
    F = res.forecast.lines
    tax = res.drivers.value("tax_rate")
    assert removed == pytest.approx([oi * (1 - tax) for oi in F["other_income"]])
    assert all(r <= oi for r, oi in zip(removed, F["other_income"]))


# ---- Step 4: listed subsidiaries by NSE symbol (market cap from Screener) ---------------------------------- #
PAGE = """<html><body><div data-company-id="9999"></div><h1>Tiny Listed Sub Ltd</h1><ul id="top-ratios">
<li><span class="name">Market Cap</span><span class="value">₹ 1,23,456 Cr.</span></li>
<li><span class="name">Current Price</span><span class="value">₹ 100</span></li></ul></body></html>"""


def _symbol_group(sym="TINYSUB", **extra):
    g = synthetic_group()
    g["subsidiaries"][0] = {"name": "Tiny listed sub", "stake": 0.50, "listed": True, "symbol": sym,
                            "source": dict(SRC), **extra}
    return g


def _cache_with_page(tmp_path, sym="TINYSUB"):
    import shutil

    d = tmp_path / "cache"
    shutil.copytree(LENDER_FIXTURES / "HDFCBANK", d / "HDFCBANK")
    (d / sym / "standalone").mkdir(parents=True)
    (d / sym / "standalone" / "page.html").write_text(PAGE, encoding="utf-8")
    return d


def _run(tmp_path, cache, inputs):
    import json

    from equity_agent.bank.pipeline import analyse_lender

    p = tmp_path / "HDFCBANK_analyst_inputs.json"
    p.write_text(json.dumps(inputs), encoding="utf-8")
    return analyse_lender("HDFCBANK", cache_dir=cache, offline=True, cfg=lender_cfg(), analyst_inputs_path=p)


def test_listed_subsidiary_market_cap_resolved_from_a_cached_screener_page(tmp_path):
    from equity_agent.bank.build import resolve_listed_values, screener_market_cap
    from equity_agent.screener_client import ScreenerClient

    cache = _cache_with_page(tmp_path)
    client = ScreenerClient(cache_dir=cache, offline=True)
    assert screener_market_cap(client, "tinysub") == pytest.approx(123456.0)
    block = _symbol_group()
    out = resolve_listed_values(block, client)
    assert "value_cr" not in block["subsidiaries"][0]  # the input block is not changed
    assert out["subsidiaries"][0]["value_cr"] == pytest.approx(123456.0)
    res = _run(tmp_path, cache, _inputs("HDFCBANK", bank_group=_symbol_group()))
    row = res.group.rows[0]
    assert row["value_cr"] == pytest.approx(123456.0) and row["symbol"] == "TINYSUB"
    assert row["source_text"].endswith("(fetched market cap \u20b9123,456 Cr for TINYSUB)")
    assert res.group.gross_value_cr == pytest.approx(0.5 * 123456 + 0.9 * 60000)
    entry = [e for e in res.analyst.entries() if e["item"] == "Bank group: Tiny listed sub"][0]
    assert entry["value"] == pytest.approx(123456.0) and "fetched market cap" in entry["source"]
    # a value_cr given with the symbol is used as sourced; nothing is fetched (no page needed)
    res2 = _run(tmp_path, cache, _inputs("HDFCBANK", bank_group=_symbol_group(sym="NOPAGE", value_cr=1000.0)))
    assert res2.group.rows[0]["value_cr"] == 1000.0 and "fetched" not in res2.group.rows[0]["source_text"]


def test_listed_subsidiary_symbol_uncached_offline_is_rejected(tmp_path):
    from equity_agent.errors import NetworkError

    cache = _cache_with_page(tmp_path)
    with pytest.raises(NetworkError, match="market cap of listed subsidiary NOPAGE could not be read"):
        _run(tmp_path, cache, _inputs("HDFCBANK", bank_group=_symbol_group(sym="NOPAGE")))


def test_symbol_validation():
    from equity_agent.bank.build import validate_bank_group

    assert validate_bank_group(_symbol_group()) == []
    bad = _symbol_group()
    bad["subsidiaries"][1]["symbol"] = "HDFCERGO"  # unlisted
    assert any("only for a listed subsidiary" in e for e in validate_bank_group(bad))
    bad = _symbol_group(sym="")
    assert any("symbol must be" in e for e in validate_bank_group(bad))
    bad = _symbol_group()
    del bad["subsidiaries"][0]["symbol"]
    assert any("value_cr" in e and "'symbol'" in e for e in validate_bank_group(bad))


# ---- review M3: real, sourced inputs (tests/fixtures/lenders_real) ------------------------------------------ #
def _check_real_sotp(res, mcaps):
    f, v, g = res.fin, res.valuation, res.group
    assert not f.consolidated and v.target_method == "sotp"
    assert "BANK_GROUP_NO_SOTP" not in {x.code for x in res.flags}
    rows = {r["name"]: r for r in g.rows}
    for name, mcap in mcaps.items():
        assert rows[name]["value_cr"] == pytest.approx(mcap) and "fetched market cap" in rows[name]["source_text"]
    assert g.value_cr == pytest.approx(0.8 * sum(r["stake"] * r["value_cr"] for r in g.rows))
    roll = 1 + v.roll_rate
    assert v.subsidiaries_value == pytest.approx(g.value_cr / f.shares_cr * roll)
    assert v.target_price == pytest.approx(v.core_value + v.subsidiaries_value)
    assert 0 < v.group["share_of_market_value"] < 0.25
    assert 0.8 < v.group["pb_multiple_factor"] < 1 and 0.8 < v.group["pe_multiple_factor"] < 1
    F = res.forecast.lines
    assert all(0 < r < oi for r, oi in zip(v.group["profit_removed_cr"], F["other_income"]))
    assert v.scenarios["bear"].target < v.scenarios["base"].target < v.scenarios["bull"].target
    return rows


def test_real_hdfcbank_sotp():
    res = analyse_real("HDFCBANK", "HDFCBANK_sotp_inputs.json")
    rows = _check_real_sotp(res, {"HDFC Life Insurance": 127202, "HDFC Asset Management": 113508,
                                  "HDB Financial Services": 41547})
    g = res.group
    assert g.cost_cr == 13348.72 and g.dividends_cr == 2242.21
    assert rows["HDB Financial Services"]["stake"] == 0.7412 and rows["HDFC Life Insurance"]["stake"] == 0.5021
    assert res.fin.lines["net_profit"][-1] == 74671  # FY26 standalone, as the annual report
    assert res.valuation.target_price == pytest.approx(917.34, abs=0.01)


def test_real_sbin_sotp():
    res = analyse_real("SBIN", "SBIN_sotp_inputs.json")
    rows = _check_real_sotp(res, {"SBI Life Insurance": 183025, "SBI Funds Management (SBI Mutual Fund)": 105406,
                                  "SBI Cards and Payment Services": 53849, "Yes Bank (associate)": 55500})
    assert res.group.cost_cr == 17516.78 and res.group.dividends_cr == 4957.74
    assert rows["SBI General Insurance"]["stake"] == 0.7387
    # H2: the standalone page builds on the kept years; the sum of the parts lands within 5% of the consolidated view
    assert res.valuation.target_price == pytest.approx(1150.93, abs=0.01)
    assert res.valuation.target_price == pytest.approx(lender_result("SBIN").valuation.target_price, rel=0.05)


def test_real_hdfcbank_bank_build_reconciles_to_fy26():
    res = analyse_real("HDFCBANK", "HDFCBANK_sotp_inputs.json", "HDFCBANK_build_inputs.json")
    b, f = res.build, res.fin
    rec = b.reconciliation
    assert b.basis == "standalone" and b.base_year == "FY26" and res.forecast.with_build
    assert b.advances_base == 2937166.26 and 0.6 < b.advances_share < 0.75
    assert 0.85 < rec["nim_calibration"] < 0.92  # NIM on interest-earning assets, a little above NII / total assets
    assert abs(rec["ppop_gap"]) < 0.001  # opex and provisions from the FY26 results tie to Screener's figures
    assert rec["net_interest_income_reported_cr"] == f.lines["nii"][-1] == 128686
    assert rec["implied_provisions_cr"] == pytest.approx(23390, rel=0.002)
    assert res.valuation.target_price == pytest.approx(945.36, abs=0.01)
    # the build is standalone: without the bank_group the model is consolidated and the build is refused
    import tempfile
    from pathlib import Path

    with pytest.raises(InputValidationError, match="basis is 'standalone'"):
        analyse_with("HDFCBANK", real_inputs("HDFCBANK_build_inputs.json"), Path(tempfile.mkdtemp()))
