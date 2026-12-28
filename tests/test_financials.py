import copy

import pytest

from equity_agent.errors import DataValidationError
from equity_agent.financials import build_financials, classify_expense


def test_tata_years_and_reported_values(fin_tata):
    f = fin_tata
    assert f.years == list(range(2019, 2027))
    assert f.year_labels[-1] == "FY26A"
    i25 = f.years.index(2025)
    L = f.lines
    assert L["sales"][i25] == 5168
    assert L["ebitda"][-1] == 853
    assert L["net_profit"][-1] == 547
    assert L["receivables"][-1] == 1187
    assert L["cash"][-1] == 715
    assert L["capex"][-1] == 34
    assert L["trade_payables"][-1] == 581
    assert L["lease_liabilities"][-1] == 272
    assert f.gross_block[-1] == 2858 and f.acc_dep[-1] == 803
    assert f.price == 676 and f.market_cap_reported == 27470
    # market cap = shares (attributable profit / reported EPS) x price
    assert f.market_cap == pytest.approx(f.lines["profit_attributable"][-1] / f.eps[-1] * 676)
    assert f.warnings == []


def test_cogs_plus_opex_equals_expenses(fin_tata, fin_asian):
    for f in (fin_tata, fin_asian):
        for c, o, e in zip(f.lines["cogs"], f.lines["opex"], f.lines["expenses"]):
            assert c + o == pytest.approx(e)


def test_components_add_to_reported_totals(fin_asian):
    L = fin_asian.lines
    for k in range(fin_asian.n):
        assets = (L["fixed_assets"][k] + L["cwip"][k] + L["investments"][k] + L["inventory"][k] + L["receivables"][k]
                  + L["cash"][k] + L["loans_advances"][k] + L["other_asset_items"][k])
        liabs = (L["equity_capital"][k] + L["reserves"][k] + L["borrowings"][k] + L["trade_payables"][k]
                 + L["advance_from_customers"][k] + L["minority_interest"][k] + L["other_liability_items"][k])
        assert assets == pytest.approx(L["total_assets"][k])
        assert liabs == pytest.approx(L["total_liabilities"][k])


def test_asian_paints_manufacturer_lines(fin_asian):
    L = fin_asian.lines
    assert fin_asian.years[0] == 2015 and fin_asian.years[-1] == 2026
    assert L["inventory"][-1] == 5744
    assert L["minority_interest"][-1] == 643
    assert L["cogs"][-1] == 17746
    assert fin_asian.shares_cr == pytest.approx(96.0, rel=0.01)


def test_cost_of_revenue_follows_the_cost_mix(fin_tata, fin_asian):
    # Tata Technologies: material is ~21% of expenses -> service cost structure, employee cost is cost of revenue
    assert fin_tata.cost_basis == "services"
    kind = {it.name.lower(): it.kind for it in fin_tata.expense_items}
    assert [kind[k] for k in sorted(kind)] == ["COGS", "COGS", "OPEX"]  # employee, material, other
    assert fin_tata.lines["cogs"][-1] == pytest.approx(967 + 2737)
    # Asian Paints: manufacturer, employee cost stays an operating expense
    assert fin_asian.cost_basis == "goods"
    assert all(it.kind == "OPEX" for it in fin_asian.expense_items if "employee" in it.name.lower())


def test_tax_is_pbt_less_reported_pat(fin_tata, fin_tcs):
    for f in (fin_tata, fin_tcs):
        L = f.lines
        for p, t, npf in zip(L["pbt"], L["tax"], L["net_profit"]):
            assert p - t == pytest.approx(npf, abs=1e-9)


def test_tcs_exact_tax_minority_attributable_and_adjusted(fin_tcs):
    L = fin_tcs.lines
    k24, k26 = fin_tcs.years.index(2024), fin_tcs.years.index(2026)
    assert L["tax"][k24] == pytest.approx(15898)
    assert L["minority_share"][k24] == -191
    assert L["profit_attributable"][k24] == 45908
    assert L["profit_attributable"][k26] == 49210
    assert L["adjusted_pat"][k26] == 52585
    assert L["exceptional_items"][k26] == -4176
    assert L["exceptional_items_at"][k26] == -3131
    # PAT + minority share = attributable profit; PAT - after-tax exceptional items = adjusted PAT
    assert L["net_profit"][k24] + L["minority_share"][k24] == pytest.approx(L["profit_attributable"][k24])
    assert L["net_profit"][k26] - L["exceptional_items_at"][k26] == pytest.approx(L["adjusted_pat"][k26])
    assert not any("attributable" in w or "Adjusted PAT" in w for w in fin_tcs.warnings)


def test_missing_net_profit_schedule_falls_back_with_warning(raw_tcs):
    raw = copy.deepcopy(raw_tcs)
    parent = raw.tables["profit-loss"].schedules.get("Net Profit", "Net Profit")
    assert raw.schedules["profit-loss"].pop(parent)
    f = build_financials(raw)
    L = f.lines
    assert all(m == 0 for m in L["minority_share"])
    assert L["profit_attributable"] == L["net_profit"]
    for npf, x, adj in zip(L["net_profit"], L["exceptional_items_at"], L["adjusted_pat"]):
        assert adj == pytest.approx(npf - x)
    assert any("net-profit schedule" in w for w in f.warnings)


def test_attributable_residual_above_one_crore_warns(raw_tcs):
    raw = copy.deepcopy(raw_tcs)
    _set(raw, "profit-loss", "Net Profit", "Mar 2024", raw.tables["profit-loss"].rows["Net Profit"][
        raw.tables["profit-loss"].headers.index("Mar 2024")] + 50)
    f = build_financials(raw)
    assert any("FY24" in w and "attributable" in w for w in f.warnings)


def _set(raw, section, label, header, value):
    t = raw.tables[section]
    t.rows[label][t.headers.index(header)] = value


def test_large_balance_mismatch_stops_run(raw_tata):
    raw = copy.deepcopy(raw_tata)
    _set(raw, "balance-sheet", "Total Assets", "Mar 2024", 9999)
    with pytest.raises(DataValidationError):
        build_financials(raw)


def test_small_rounding_gap_is_a_warning(raw_tata):
    raw = copy.deepcopy(raw_tata)
    _set(raw, "profit-loss", "Operating Profit", "Mar 2024", 941 + 40)  # 0.8% of sales: above tolerance, below hard limit
    f = build_financials(raw)
    assert any("Operating Profit" in w for w in f.warnings)


def test_missing_other_assets_schedule_stops_run(raw_tata):
    raw = copy.deepcopy(raw_tata)
    raw.schedules["balance-sheet"].pop("Other Assets")
    with pytest.raises(DataValidationError):
        build_financials(raw)


def test_missing_expense_schedule_warns(raw_tata):
    raw = copy.deepcopy(raw_tata)
    raw.schedules["profit-loss"].pop("Expenses")
    f = build_financials(raw)
    assert all(c == 0 for c in f.lines["cogs"])
    assert any("no expense breakdown" in w for w in f.warnings)


def test_missing_price_stops_run(raw_tata):
    raw = copy.deepcopy(raw_tata)
    raw.top_ratios.pop("Current Price")
    with pytest.raises(DataValidationError):
        build_financials(raw)


@pytest.mark.parametrize("name,kind", [("Material Cost", "COGS"), ("Power and Fuel", "COGS"), ("Other Mfr. Exp", "COGS"),
                                       ("Employee Cost", "OPEX"), ("Selling and admin", "OPEX"), ("Other Expenses", "OPEX")])
def test_expense_classification(name, kind):
    assert classify_expense(name) == kind


@pytest.mark.parametrize("path, expected", [
    (["Information Technology", "Information Technology", "IT - Software", "Computers - Software & Consulting"],
     ("Information Technology", "Computers - Software & Consulting")),
    (["IT - Software", "Computers - Software & Consulting"], ("IT - Software", "Computers - Software & Consulting")),
    (["Consumer Durables", "Paints"], ("Consumer Durables", "Paints")),
    (["Diversified"], ("Diversified", "Diversified")),
    ([], ("Unclassified", "Unclassified")),
])
def test_sector_and_industry_from_two_or_four_levels(path, expected):
    from equity_agent.financials import sector_and_industry

    assert sector_and_industry(path) == expected


def test_financing_items_repayment_and_share_proceeds(fin_asian, fin_maruti):
    L = fin_asian.lines
    for key in ("repayment_of_borrowings", "proceeds_from_shares"):
        assert len(L[key]) == fin_asian.n
    assert all(v >= 0 for v in L["repayment_of_borrowings"])
    assert any(v > 0 for v in L["repayment_of_borrowings"])
    assert all(v == 0 for v in fin_maruti.lines["proceeds_from_shares"])


CAPITAL_ALLOCATION_LINES = ("investments_purchased", "investments_sold", "acquisitions", "proceeds_from_borrowings",
                            "interest_paid_fin")


@pytest.mark.parametrize("which", ["tcs", "asian"])
def test_capital_allocation_lines(which, request):
    fin = request.getfixturevalue(f"fin_{which}")
    L = fin.lines
    for key in CAPITAL_ALLOCATION_LINES:
        assert len(L[key]) == fin.n, key
        assert all(v >= 0 for v in L[key]), key
    assert any(v > 0 for v in L["investments_purchased"]) and any(v > 0 for v in L["interest_paid_fin"])
    assert any(v > 0 for v in L["acquisitions"])  # both report "Acquisition of companies"


def test_capital_allocation_lines_absent_item_is_zero(fin_reliance):
    assert fin_reliance.lines["acquisitions"] == [0.0] * fin_reliance.n  # no acquisition items reported
    assert any(v > 0 for v in fin_reliance.lines["proceeds_from_borrowings"])
