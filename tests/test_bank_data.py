"""Lenders run by default (and the off switch), fixtures, classification (every row of the roadmap's table) and the BankFinancials parser."""
import copy
import json

import pytest

from equity_agent.bank import data as bank_data
from equity_agent.bank.data import BANK, NBFC, classify_lender, fetch_lender, kind_from_path
from equity_agent.bank.financials import build_bank_financials
from equity_agent.errors import BankNotSupported, DataValidationError
from lender_utils import LENDER_FIXTURES, LENDERS, lender_client, lender_raw, lender_result, standalone_fin


# ---- lenders run by default; EQUITY_AGENT_BANKS=0 is the off switch ---------- #
def _cli(args):
    from equity_agent.cli import main

    return main(args)


@pytest.mark.parametrize("sym", LENDERS)
def test_off_switch_exits_3_before_anything_is_modelled(sym, tmp_path, monkeypatch):
    monkeypatch.setenv("EQUITY_AGENT_BANKS", "0")
    code = _cli(["--ticker", sym, "--offline", "--cache-dir", str(LENDER_FIXTURES), "--output-dir", str(tmp_path)])
    assert code == 3
    s = json.loads((tmp_path / f"{sym}_summary.json").read_text(encoding="utf-8"))
    assert s["status"] == "error" and s["error_type"] == "BankNotSupported"
    assert "switched off (EQUITY_AGENT_BANKS=0)" in s["message"] and "not yet supported" not in s["message"]
    assert [p.name for p in tmp_path.iterdir()] == [f"{sym}_summary.json"]


def test_a_lender_runs_by_default(tmp_path, monkeypatch, capsys):
    """No environment variable: an NBFC drafts with exit 0 (the PDF is covered in test_bank_report.py)."""
    monkeypatch.delenv("EQUITY_AGENT_BANKS", raising=False)
    code = _cli(["--ticker", "LICHSGFIN", "--offline", "--cache-dir", str(LENDER_FIXTURES), "--output-dir",
                 str(tmp_path), "--no-pdf"])
    assert code == 0
    s = json.loads((tmp_path / "LICHSGFIN_summary.json").read_text(encoding="utf-8"))
    assert s["status"] == "ok" and s["company_type"] == "lender" and s["lender"]["kind"] == "nbfc"
    assert s["report_stage"] == "draft" and "outputs_note" not in s
    # the Excel model is written next to the summary and the pack (the industrial file names)
    assert s["files"]["excel"].endswith("LICHSGFIN_Financial_Model.xlsx") and s["files"]["pdf"] is None  # --no-pdf
    assert (tmp_path / "LICHSGFIN_research_pack.json").exists()
    assert [p.name for p in tmp_path.glob("*.xlsx")] == ["LICHSGFIN_Financial_Model.xlsx"]
    out = capsys.readouterr().out
    assert "LICHSGFIN_Financial_Model.xlsx" in out and "DRAFT (write the narrative, then run --render)" in out
    # a final render needs the narrative: exit 6, as for an industrial company
    assert _cli(["--ticker", "LICHSGFIN", "--offline", "--cache-dir", str(LENDER_FIXTURES), "--output-dir",
                 str(tmp_path), "--render", "--no-pdf"]) == 6
    err = json.loads((tmp_path / "LICHSGFIN_summary.json").read_text(encoding="utf-8"))
    assert err["error_type"] == "InputValidationError" and "LICHSGFIN_narrative.json not found" in err["message"]


@pytest.mark.parametrize("value, on", [("0", False), ("false", False), ("off", False), ("no", False), ("", True),
                                       ("1", True), ("true", True)])
def test_off_switch_values(value, on, monkeypatch):
    from equity_agent.bank import lenders_enabled

    monkeypatch.setenv("EQUITY_AGENT_BANKS", value)
    assert lenders_enabled() is on
    monkeypatch.delenv("EQUITY_AGENT_BANKS")
    assert lenders_enabled() is True


@pytest.mark.parametrize("value", ["1", "0"])
def test_switch_does_not_change_an_industrial_run(value, monkeypatch, fixtures_dir):
    from equity_agent.pipeline import RunResult, analyse

    monkeypatch.setenv("EQUITY_AGENT_BANKS", value)
    res = analyse("TATATECH", cache_dir=fixtures_dir, offline=True)
    assert isinstance(res, RunResult) and not getattr(res, "is_lender", False)


# ---- classification: every row of the roadmap's table ---------------------- #
@pytest.mark.parametrize("sym,kind,view,dep_primary,dep_other", [
    ("HDFCBANK", BANK, "consolidated", True, True),
    ("SBIN", BANK, "consolidated", True, True),
    ("AUBANK", BANK, "standalone", True, False),  # standalone yes, consolidated NO
    ("LICHSGFIN", NBFC, "consolidated", False, False),
    ("BAJFINANCE", NBFC, "consolidated", False, False),
])
def test_classification_of_the_captured_lenders(sym, kind, view, dep_primary, dep_other):
    lr = lender_raw(sym)
    c = lr.classification
    assert lr.kind == kind and c.basis == "Screener industry"
    assert ("consolidated" if lr.primary.consolidated else "standalone") == view
    assert (c.deposits_primary, c.deposits_other) == (dep_primary, dep_other)


def test_fixture_paths_are_the_live_two_level_paths():
    assert lender_raw("HDFCBANK").primary.sector_path == ["Banks", "Private Sector Bank"]
    assert lender_raw("SBIN").primary.sector_path == ["Banks", "Public Sector Bank"]
    assert lender_raw("AUBANK").primary.sector_path == ["Banks", "Other Bank"]
    assert lender_raw("LICHSGFIN").primary.sector_path == ["Finance", "Housing Finance Company"]
    assert lender_raw("BAJFINANCE").primary.sector_path == ["Finance", "Non Banking Financial Company (NBFC)"]


@pytest.mark.parametrize("path,kind", [
    (["Banks", "Private Sector Bank"], BANK), (["Banks", "Public Sector Bank"], BANK),
    (["Banks", "Other Bank"], BANK),  # small finance banks
    (["Financial Services", "Financial Services", "Banks", "Private Sector Bank"], BANK),  # old four-level path
    (["Finance", "Housing Finance Company"], NBFC),
    (["Finance", "Non Banking Financial Company (NBFC)"], NBFC),  # BAJFINANCE, MUTHOOTFIN
    (["Finance", "Financial Institution"], NBFC),  # PFC
    (["Financial Services", "Financial Services", "Finance", "Housing Finance Company"], NBFC),
    ([], None),
])
def test_kind_from_path(path, kind):
    assert kind_from_path(path) == kind


def test_aubank_row_consolidated_page_without_deposits():
    """AU Small Finance Bank: bank by industry although the consolidated page has no Deposits row."""
    c = classify_lender(["Banks", "Other Bank"], ["Banks", "Other Bank"], False, True, "consolidated")
    assert c.kind == BANK and c.basis == "Screener industry"
    assert any("no Deposits row although the standalone page has one" in w for w in c.warnings)
    lr = lender_raw("AUBANK")  # Screener's consolidated page stops in FY17: the standalone page is modelled
    assert not lr.primary.consolidated and lr.other.consolidated
    assert not bank_data.has_deposits(lr.other.tables) and bank_data.has_deposits(lr.primary.tables)
    assert any("consolidated figures end in FY17" in w for w in lr.warnings)


def test_ujjivan_row_empty_consolidated_path_reads_the_other_view():
    c = classify_lender([], ["Banks", "Other Bank"], True, True, "consolidated")
    assert c.kind == BANK and c.path_view == "standalone" and "standalone page" in c.basis
    assert not c.warnings


def test_empty_path_on_both_views_falls_back_to_the_deposits_row():
    bank = classify_lender([], [], True, None)
    other = classify_lender([], [], False, True)
    assert bank.kind == BANK and other.kind == BANK
    assert "Deposits row" in bank.basis and bank.warnings and other.warnings


@pytest.mark.parametrize("other_path,deposits_other", [(None, None), ([], False), ([], None)])
def test_empty_path_and_no_deposits_is_not_supported(other_path, deposits_other):
    """Review L4: no industry on either page and no Deposits row could be a holding company; never NBFC weights."""
    with pytest.raises(BankNotSupported, match="no industry classification on either page and no Deposits row"):
        classify_lender([], other_path, False, deposits_other)


def test_disagreeing_signals_are_recorded():
    a = classify_lender(["Banks", "Private Sector Bank"], None, False, None)
    b = classify_lender(["Finance", "Housing Finance Company"], None, True, None)
    assert a.kind == BANK and b.kind == NBFC  # the industry decides
    assert any("signals disagree" in w for w in a.warnings) and any("signals disagree" in w for w in b.warnings)
    ok = classify_lender(["Finance", "Financial Institution"], ["Finance", "Financial Institution"], False, False)
    assert ok.kind == NBFC and not ok.warnings  # PFC: no deposits, no warning


def test_non_lender_in_the_financial_layout_is_rejected():
    with pytest.raises(BankNotSupported):
        kind_from_path(["Capital Markets", "Stockbroking & Allied"])
    with pytest.raises(BankNotSupported):
        kind_from_path(["Finance", "Other Financial Services"])


@pytest.mark.parametrize("path,what", [
    (["Finance", "Investment Company"], "an investment company"),  # CHOLAHLDNG
    (["Finance", "Holding Company"], "a financial holding company"),  # ABCAPITAL
    (["Insurance", "Life Insurance"], "an insurer"),
])
def test_bank_layout_holding_companies_and_insurers_stay_rejected(path, what, monkeypatch):
    """Investment and holding companies that use the bank layout are rejected BEFORE the lender path."""
    client = lender_client()
    real = bank_data._parsed_view

    def fake(c, symbol, consolidated):
        parsed = copy.deepcopy(real(c, "HDFCBANK", consolidated))  # a real bank-layout page ...
        parsed["sector_path"] = list(path)  # ... classified as a holding company / insurer
        return parsed

    monkeypatch.setattr(bank_data, "_parsed_view", fake)
    with pytest.raises(BankNotSupported) as exc:
        fetch_lender(client, "HDFCBANK")
    assert what in str(exc.value) and BankNotSupported.exit_code == 3


def test_industrial_company_is_not_a_lender(client):
    with pytest.raises(DataValidationError):
        fetch_lender(client, "TATATECH")


# ---- parser and data model -------------------------------------------------- #
def test_hdfcbank_reported_figures():
    """Figures as shown on Screener's consolidated page (FY26, Rs Cr)."""
    f = lender_result("HDFCBANK").fin
    L = f.lines
    assert f.kind == "bank" and f.consolidated and f.years[0] == 2015 and f.years[-1] == 2026
    assert L["interest_earned"][-1] == 348615 and L["interest_expended"][-1] == 185491
    assert L["nii"][-1] == 348615 - 185491
    assert L["expenses"][-1] == 203635 and L["depreciation"][-1] == 4195
    assert L["operating_cost"][-1] == 203635 + 4195
    assert L["other_income"][-1] == 146848 and L["exceptional_items"][-1] == 370
    assert L["other_income_normal"][-1] == 146848 - 370
    assert L["pbt"][-1] == 102141 and L["net_profit"][-1] == 79219
    assert L["tax"][-1] == 102141 - 79219  # exact: PBT - net profit
    assert L["minority_share"][-1] == -3193 and L["profit_attributable"][-1] == 76026  # "Profit for EPS"
    assert L["profit_for_pe"][-1] == 75583 and f.ttm["profit_for_pe"] == 80102
    assert L["equity_capital"][-1] == 1539 and L["reserves"][-1] == 584520
    assert L["total_equity"][-1] == 1539 + 584520
    assert L["deposits"][-1] == 3099638 and L["borrowings"][-1] == 588485
    assert L["total_assets"][-1] == 4907701 == L["total_liabilities"][-1]
    assert L["minority_interest"][-1] == 22385
    assert f.eps[-1] == 49.39
    assert f.shares_cr == pytest.approx(76026 / 49.39)  # attributable profit / EPS
    assert f.shares_basis.startswith("attributable profit / reported EPS")
    assert f.latest_bs["label"] == "Sep 2026" and f.latest_bs["total_equity"] == 1542 + 601927
    assert "loans_advances" not in L  # the row holds the loan book only in the half-year column: never read


@pytest.mark.parametrize("sym", LENDERS)
def test_identities_hold_for_every_fixture(sym):
    f = lender_result(sym).fin
    L = f.lines
    for k in range(f.n):
        tol = max(2.0, 0.005 * L["interest_earned"][k])
        assert L["total_assets"][k] == L["total_liabilities"][k]
        assert abs(L["total_equity"][k] + L["deposits"][k] + L["borrowings"][k] + L["other_liabilities"][k]
                   - L["total_liabilities"][k]) <= tol
        assert abs(L["nii"][k] - L["expenses"][k] - L["financing_profit"][k]) <= tol
        assert abs(L["financing_profit"][k] + L["other_income"][k] - L["depreciation"][k] - L["pbt"][k]) <= tol
        assert L["tax"][k] == pytest.approx(L["pbt"][k] - L["net_profit"][k])
    assert f.n >= 10 and f.price > 0 and f.shares_cr > 0


def test_nbfc_has_no_deposits_and_bank_has():
    assert not lender_result("BAJFINANCE").fin.deposits_reported
    assert set(lender_result("LICHSGFIN").fin.lines["deposits"]) == {0.0}
    assert lender_result("SBIN").fin.deposits_reported


def test_npa_comes_from_the_page_that_reports_it():
    hd = lender_result("HDFCBANK").fin  # consolidated page: no NPA rows -> standalone page
    assert hd.npa_view == "standalone" and hd.quarters["gross_npa"][-1] == 1.11
    assert any("NPA percentages are from Screener's standalone page" in w for w in hd.warnings)
    assert lender_result("BAJFINANCE").fin.npa_view == "consolidated"
    sb = lender_result("SBIN").fin  # the consolidated page shows two quarters only: the standalone series is used
    assert sb.npa_view == "standalone" and sb.quarters["gross_npa"][-3:] == [1.49, 1.47, 1.39]


def _raw(sym="LICHSGFIN"):
    return copy.deepcopy(lender_raw(sym).primary)


@pytest.mark.parametrize("section,row", [("profit-loss", "Financing Profit"), ("profit-loss", "Net Profit"),
                                         ("profit-loss", "Interest"), ("balance-sheet", "Reserves"),
                                         ("balance-sheet", "Total Assets")])
def test_missing_row_stops_the_run(section, row):
    raw = _raw()
    del raw.tables[section].rows[row]
    with pytest.raises(DataValidationError) as exc:
        build_bank_financials(raw, "nbfc")
    assert row in str(exc.value) and DataValidationError.exit_code == 4


def test_blank_required_year_stops_the_run():
    raw = _raw()
    raw.tables["balance-sheet"].rows["Reserves"][5] = None
    with pytest.raises(DataValidationError, match="blank"):
        build_bank_financials(raw, "nbfc")


def test_totals_that_do_not_add_up_in_recent_window_stop_the_run():
    raw = _raw()
    raw.tables["balance-sheet"].rows["Borrowing"][-2] *= 1.5  # Mar 2026 (FY0)
    with pytest.raises(DataValidationError, match="Liability components"):
        build_bank_financials(raw, "nbfc")
    raw = _raw()
    raw.tables["balance-sheet"].rows["Borrowing"][-3] *= 1.5  # Mar 2025 (FY-1)
    with pytest.raises(DataValidationError, match="Liability components"):
        build_bank_financials(raw, "nbfc")
    raw = _raw()
    raw.tables["profit-loss"].rows["Profit before tax"][-3] *= 2  # Mar 2025 (inside trailing 5-year window)
    with pytest.raises(DataValidationError, match="vs PBT"):
        build_bank_financials(raw, "nbfc")


def test_small_gap_is_a_warning_not_a_stop():
    raw = _raw("BAJFINANCE")
    i = raw.tables["profit-loss"].headers.index("Mar 2026")
    raw.tables["profit-loss"].rows["Profit before tax"][i] += 500  # 0.6% of interest earned
    fin = build_bank_financials(raw, "nbfc")
    assert any("FY2026: Financing Profit + Other Income - Depreciation vs PBT" in w for w in fin.warnings)


def test_sbin_standalone_drops_pre_fy19_inconsistent_years_with_warning():
    """Screener's standalone SBI balance sheet double-counts deposits in FY17 and FY18, while FY19-FY26 (8
    consecutive years ending in FY0) pass every check: earlier years drop with a warning."""
    fin = standalone_fin("SBIN")
    assert not fin.consolidated
    assert fin.years == [2019, 2020, 2021, 2022, 2023, 2024, 2025, 2026] and fin.n == 8
    assert len(fin.period_labels) == 8 and len(fin.eps) == 8 and len(fin.reported_roe) == 8
    assert all(len(v) == 8 for v in fin.lines.values())
    warn = [w for w in fin.warnings if "Dropped earlier Screener years" in w]
    assert len(warn) == 1 and "FY2017" in warn[0] and "FY2018" in warn[0]
    assert lender_result("SBIN").fin.consolidated and lender_result("SBIN").fin.n == 12

    # Corrupting FY26 or FY25 on standalone SBIN still stops the run with DataValidationError (exit 4)
    for header in ("Mar 2026", "Mar 2025"):
        bad = copy.deepcopy(lender_raw("SBIN").view(False))
        idx = bad.tables["balance-sheet"].headers.index(header)
        bad.tables["balance-sheet"].rows["Deposits"][idx] *= 1.5
        with pytest.raises(DataValidationError) as exc:
            build_bank_financials(bad, "bank", lender_raw("SBIN").view(True))
        assert exc.value.exit_code == 4 and "Liability components" in str(exc.value)


def test_fixture_size_is_reasonable():
    total = sum(p.stat().st_size for p in LENDER_FIXTURES.rglob("*") if p.is_file())
    assert total < 2.5e6
    for sym in LENDERS:
        for view in ("consolidated", "standalone"):
            assert (LENDER_FIXTURES / sym / view / "page.html").exists()
        assert (LENDER_FIXTURES / sym / "market" / "yfinance.json").exists()
        assert (LENDER_FIXTURES / sym / "peers" / "lender_peers.json").exists()
