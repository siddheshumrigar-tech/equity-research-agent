"""Step 6: the layout canary's checks, offline against the fixtures, and the parser's errors naming the table and
row that moved. scripts/canary.py itself needs the network and is not run here; its logic is."""
import importlib.util
import re
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from equity_agent import layout_check as lc
from equity_agent.errors import DataValidationError
from equity_agent.financials import build_financials
from equity_agent.screener_client import ScreenerClient, parse_company_page

from conftest import FIXTURES, ROOT
from lender_utils import LENDER_FIXTURES, LENDERS

NON_FINANCIAL = ("TCS", "TATATECH", "MARUTI", "ASIANPAINT", "RELIANCE")
PEER_ROW = ('<table><tr data-row-company-id="1"><td><a href="/company/INFY/consolidated/">Infosys</a></td></tr>'
            '</table>')


def page(symbol="TCS"):
    return (FIXTURES / symbol / "consolidated" / "page.html").read_text(encoding="utf-8")


def lender_page(symbol="HDFCBANK", view="consolidated"):
    return (LENDER_FIXTURES / symbol / view / "page.html").read_text(encoding="utf-8")


def edit(html, fn):
    soup = BeautifulSoup(html, "html.parser")
    fn(soup)
    return str(soup)


def drop_row(section, label):
    def fn(soup):
        for tr in soup.find("section", id=section).find("tbody").find_all("tr"):
            td = tr.find("td")
            if td is not None and re.sub(r"\s+", " ", td.get_text(" ", strip=True)).rstrip("+").strip() == label:
                tr.decompose()
                return
        raise AssertionError(f"no row {label} in {section}")
    return fn


def with_peers(html):
    """The current layout: the peer table inside the page."""
    def fn(soup):
        soup.find(id="peers-table-placeholder").append(BeautifulSoup(PEER_ROW, "html.parser"))
    return edit(html, fn)


def messages(problems, level=lc.ERROR):
    return [p.message for p in problems if p.level == level]


@pytest.mark.parametrize("symbol", NON_FINANCIAL)
def test_fixture_pages_have_every_table_and_row(symbol):
    assert lc.check_page(page(symbol), symbol, expect_embedded_peers=False) == []


@pytest.mark.parametrize("symbol", ("TCS", "RELIANCE"))
def test_fetched_fixture_company_passes_including_schedules(symbol, client):
    assert lc.check_company(client.fetch_company(symbol)) == []


def test_peer_table_move_is_detected_and_the_new_layout_passes():
    """The fixtures were captured when the peer table came from /api/company/<id>/peers/: their placeholder is
    empty, which is exactly what the canary must report now that the endpoint answers 405."""
    old = lc.check_page(page(), "TCS")
    assert [(p.where, p.what) for p in old] == [("#peers-table-placeholder", "peer rows")]
    assert "TCS: #peers-table-placeholder holds no peer table" in old[0].message and "405" in old[0].message
    assert lc.check_page(with_peers(page()), "TCS") == []
    gone = lc.check_page(edit(page(), lambda s: s.find(id="peers-table-placeholder").decompose()), "TCS")
    assert messages(gone) == ["TCS: the page has no #peers-table-placeholder element (the peer table)."]


def test_classification_path_of_two_or_four_levels_passes_none_fails():
    def keep(n):
        def fn(soup):
            links = [a for a in soup.find("section", id="peers").find_all("a", href=True) if a["href"].startswith("/market/")]
            for a in links[:len(links) - n]:
                a.decompose()
        return fn

    four = parse_company_page(page(), "TCS")["sector_path"]
    assert len(four) == 4
    two = edit(page(), keep(2))
    assert parse_company_page(two, "TCS")["sector_path"] == four[2:]
    assert lc.check_page(two, "TCS", expect_embedded_peers=False) == []
    three = lc.check_page(edit(page(), keep(3)), "TCS", expect_embedded_peers=False)
    assert [p.level for p in three] == ["warning"] and "has 3 level(s)" in three[0].message
    none = lc.check_page(edit(page(), keep(0)), "TCS", expect_embedded_peers=False)
    assert messages(none) and "no classification path: section #peers has no /market/ links" in messages(none)[0]


@pytest.mark.parametrize("section, row", [("profit-loss", "Operating Profit"), ("balance-sheet", "Total Assets"),
                                          ("cash-flow", "Net Cash Flow"), ("quarters", "Sales"),
                                          ("shareholding", "Promoters")])
def test_missing_required_row_is_named_with_its_table(section, row):
    problems = lc.check_page(edit(page(), drop_row(section, row)), "TCS", expect_embedded_peers=False)
    assert [(p.level, p.where, p.what) for p in problems] == [("error", f"table '{section}'", row)]
    assert problems[0].message.startswith(f"TCS: table '{section}' has no '{row}' row; rows found: ")


def test_missing_optional_row_is_a_warning_unless_strict():
    problems = lc.check_page(edit(page(), drop_row("profit-loss", "Tax %")), "TCS", expect_embedded_peers=False)
    assert [(p.level, p.what) for p in problems] == [("warning", "Tax %")]
    assert lc.errors(problems) == [] and lc.errors(problems, strict=True) == problems


def test_missing_table_renamed_row_and_lost_schedule_button():
    gone = lc.check_page(edit(page(), lambda s: s.find("section", id="cash-flow").decompose()), "TCS", False)
    assert messages(gone)[0].startswith("TCS: table 'cash-flow' (section #cash-flow) is missing from the page; tables found: ")

    def rename(soup):
        for tr in soup.find("section", id="balance-sheet").find("tbody").find_all("tr"):
            if "Other Assets" in tr.find("td").get_text():
                tr.find("button").string = "Other Assets and Advances"
    renamed = lc.check_page(edit(page(), rename), "TCS", False)
    assert "TCS: table 'balance-sheet' has no 'Other Assets' row" in messages(renamed)[0]
    assert "Other Assets and Advances" in messages(renamed)[0]  # the rows found are listed, so the rename shows

    def unbutton(soup):
        for tr in soup.find("section", id="balance-sheet").find("tbody").find_all("tr"):
            if "Other Liabilities" in tr.find("td").get_text():
                tr.find("button")["onclick"] = ""
    plain = lc.check_page(edit(page(), unbutton), "TCS", False)
    assert messages(plain) == [m for m in messages(plain) if "row 'Other Liabilities' of table 'balance-sheet' is no "
                               "longer expandable" in m] and len(plain) == 1


def test_top_ratios_company_id_and_bank_layout():
    def drop_price(soup):
        for li in soup.find(id="top-ratios").find_all("li"):
            if "Current Price" in li.get_text():
                li.decompose()
    no_price = lc.check_page(edit(page(), drop_price), "TCS", False)
    assert messages(no_price)[0].startswith("TCS: the ratio list (#top-ratios) has no 'Current Price' item; items found: Market Cap")

    def drop_id(soup):
        for node in soup.find_all(attrs={"data-company-id": True}):
            del node["data-company-id"]
    no_id = lc.check_page(edit(page(), drop_id), "TCS", False)
    assert len(no_id) == 1 and "data-company-id" in no_id[0].message and "layout may have changed" in no_id[0].message
    bank = lc.check_page(page("HDFCBANK"), "HDFCBANK", False)
    assert lc.errors(bank) == []  # auto-detected lender layout; missing Promoters row is optional (warning only)
    assert [(p.level, p.where, p.what) for p in bank] == [("warning", "table 'shareholding'", "Promoters")]
    forced_ind = lc.check_page(page("HDFCBANK"), "HDFCBANK", False, layout="industrial")
    assert any(p.level == "error" and p.what == "Operating Profit" for p in forced_ind)


# --------------------------------------------------------------------------- #
# lender layout checks (offline against all 5 lender fixtures)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("symbol", LENDERS)
def test_lender_fixture_pages_and_live_flow_have_zero_errors(symbol):
    problems = lc.check_page(lender_page(symbol), symbol, expect_embedded_peers=True)
    assert lc.errors(problems) == [], problems
    alone = lc.check_page(lender_page(symbol, "standalone"), symbol, expect_embedded_peers=False)
    assert lc.errors(alone) == [], alone

    lender_cli = ScreenerClient(cache_dir=LENDER_FIXTURES, offline=True)
    live_problems = lc.check_live(symbol, lender_cli, expect_embedded_peers=True)
    assert lc.errors(live_problems) == [], live_problems


def test_lender_missing_financing_profit_and_funding_rows():
    # Missing required lender P&L row: Financing Profit
    no_fp = lc.check_page(edit(lender_page("HDFCBANK"), drop_row("profit-loss", "Financing Profit")),
                          "HDFCBANK", expect_embedded_peers=False)
    errs = lc.errors(no_fp)
    assert [(p.level, p.where, p.what) for p in errs] == [("error", "table 'profit-loss'", "Financing Profit")]
    assert errs[0].message.startswith("HDFCBANK: table 'profit-loss' has no 'Financing Profit' row; rows found: ")

    # Dropping Deposits alone on HDFCBANK still passes because Borrowing is present
    only_borrow = lc.check_page(edit(lender_page("HDFCBANK"), drop_row("balance-sheet", "Deposits")),
                                "HDFCBANK", expect_embedded_peers=False)
    assert lc.errors(only_borrow) == []

    # Dropping both Deposits and Borrowing produces a clear named error
    neither = edit(edit(lender_page("HDFCBANK"), drop_row("balance-sheet", "Deposits")),
                   drop_row("balance-sheet", "Borrowing"))
    no_funding = lc.check_page(neither, "HDFCBANK", expect_embedded_peers=False)
    f_errs = lc.errors(no_funding)
    assert [(p.level, p.where, p.what) for p in f_errs] == [
        ("error", "table 'balance-sheet'", "Deposits / Borrowing")
    ]
    assert "neither 'Deposits' nor 'Borrowing' / 'Borrowings'" in f_errs[0].message

    # NBFC fixture (BAJFINANCE has Borrowing, no Deposits): dropping Borrowing fails the funding check
    nbfc_no_borrow = lc.check_page(edit(lender_page("BAJFINANCE"), drop_row("balance-sheet", "Borrowing")),
                                   "BAJFINANCE", expect_embedded_peers=False)
    assert [(p.level, p.where, p.what) for p in lc.errors(nbfc_no_borrow)] == [
        ("error", "table 'balance-sheet'", "Deposits / Borrowing")
    ]


def test_lender_schedule_items_checked():
    from equity_agent.bank.data import fetch_lender

    lr = fetch_lender(ScreenerClient(cache_dir=LENDER_FIXTURES, offline=True), "SBIN")
    assert lc.check_company(lr) == []
    parent = lr.primary.tables["profit-loss"].schedules["Net Profit"]
    saved = dict(lr.primary.schedules["profit-loss"][parent])
    try:
        lr.primary.schedules["profit-loss"][parent] = {
            k: v for k, v in saved.items() if not k.startswith("Profit for EPS")
        }
        problems = lc.check_company(lr)
        assert [(p.level, p.where, p.what) for p in problems] == [
            ("warning", "schedule 'Net Profit' of table 'profit-loss'", "Profit for EPS")
        ]
    finally:
        lr.primary.schedules["profit-loss"][parent] = saved


def test_schedule_items_are_checked(client):
    raw = client.fetch_company("TCS")
    parent = raw.tables["balance-sheet"].schedules["Other Liabilities"]
    items = dict(raw.schedules["balance-sheet"][parent])
    try:
        raw.schedules["balance-sheet"][parent] = {k: v for k, v in items.items() if not k.startswith("Trade Payables")}
        problems = lc.check_company(raw)
        assert [(p.level, p.what) for p in problems] == [("error", "Trade Payables")]
        assert "TCS: the schedule of row 'Other Liabilities' in table 'balance-sheet' has no 'Trade Payables' item" in problems[0].message
    finally:
        raw.schedules["balance-sheet"][parent] = items


# --------------------------------------------------------------------------- #
# the parser's own errors name the table and the row
# --------------------------------------------------------------------------- #
def _raw(tmp_path, html):
    """TCS fetched from a copy of the fixture whose page was edited."""
    from coverage_helpers import copy_fixture

    dst = copy_fixture("TCS", tmp_path)
    (dst / "consolidated" / "page.html").write_text(html, encoding="utf-8")
    return ScreenerClient(cache_dir=tmp_path, offline=True).fetch_company("TCS")


def test_build_errors_name_table_and_row(tmp_path):
    with pytest.raises(DataValidationError) as exc:
        build_financials(_raw(tmp_path, edit(page(), drop_row("profit-loss", "Operating Profit"))))
    msg = str(exc.value)
    assert "Screener table 'profit-loss' is missing the 'Operating Profit' row (rows found: Sales" in msg
    assert "scripts/canary.py" in msg and exc.value.exit_code == 4
    with pytest.raises(DataValidationError, match="Screener table 'balance-sheet' is missing the 'Total Assets' row"):
        build_financials(_raw(tmp_path, edit(page(), drop_row("balance-sheet", "Total Assets"))))
    with pytest.raises(DataValidationError, match=r"lacks the table\(s\) 'balance-sheet' .*tables found: quarters, profit-loss"):
        build_financials(_raw(tmp_path, edit(page(), lambda s: s.find("section", id="balance-sheet").decompose())))

    def drop_price(soup):
        for li in soup.find(id="top-ratios").find_all("li"):
            if "Current Price" in li.get_text():
                li.decompose()
    with pytest.raises(DataValidationError, match=r"#top-ratios\) has no usable 'Current Price' item \(items found: Market Cap"):
        build_financials(_raw(tmp_path, edit(page(), drop_price)))


# --------------------------------------------------------------------------- #
# scripts/canary.py: its run loop and exit codes, with an offline client
# --------------------------------------------------------------------------- #
def _canary():
    spec = importlib.util.spec_from_file_location("canary", ROOT / "scripts" / "canary.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_canary_exit_codes_and_messages(tmp_path):
    import shutil
    from coverage_helpers import copy_fixture

    canary = _canary()
    assert canary.DEFAULT_TICKERS == ("TCS", "RELIANCE", "HDFCBANK", "BAJFINANCE")
    assert canary.LENDER_TICKERS == ("HDFCBANK", "BAJFINANCE")
    for sym in ("TCS", "RELIANCE"):
        dst = copy_fixture(sym, tmp_path)
        (dst / "consolidated" / "page.html").write_text(with_peers(page(sym)), encoding="utf-8")
    for sym in ("HDFCBANK", "BAJFINANCE"):
        shutil.copytree(LENDER_FIXTURES / sym, tmp_path / sym)
    client = ScreenerClient(cache_dir=tmp_path, offline=True)
    lines = []
    assert canary.run(list(canary.DEFAULT_TICKERS), client, out=lines.append) == 0
    assert any(line == "TCS: ok (every table and row the parser needs is present)" for line in lines)
    assert any(line.startswith("HDFCBANK: ok (every table and row the parser needs is present") for line in lines)
    assert any(line == "BAJFINANCE: ok (every table and row the parser needs is present)" for line in lines)
    assert canary.main(["--cache-dir", str(tmp_path), "--lenders"]) == 0
    assert canary.main(["--cache-dir", str(tmp_path)]) == 0
    (tmp_path / "TCS" / "consolidated" / "page.html").write_text(
        edit(with_peers(page()), drop_row("profit-loss", "Net Profit")), encoding="utf-8")
    lines.clear()
    assert canary.run(["TCS", "RELIANCE"], client, out=lines.append) == 1
    assert lines[0].startswith("ERROR: TCS: table 'profit-loss' has no 'Net Profit' row; rows found: ")
    assert any(line.startswith("TCS: FAILED: ") for line in lines) and lines[-1].startswith("RELIANCE: ok")
    lines.clear()
    assert canary.run(["NOPE"], client, out=lines.append) == 5  # not cached, offline: a network failure
    assert lines[0].startswith("NOPE: NETWORK FAILURE: ")
    # the fixtures as captured (old peer layout) fail through the command line too, naming the element
    assert canary.main(["--cache-dir", str(FIXTURES), "TCS"]) == 1


def test_canary_is_not_collected_by_pytest():
    assert not list(Path(ROOT / "tests").glob("*canary*")) and (ROOT / "scripts" / "canary.py").exists()
