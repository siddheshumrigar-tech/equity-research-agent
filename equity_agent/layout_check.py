"""Layout check: does a Screener company page still have every table and row the parser depends on?

Screener has no API, so a layout change is the likeliest way for a batch to break. ``check_page`` reads one
company page and ``check_company`` the fetched company (schedules included); each returns a list of
``Problem``s whose message names the table and the row that is missing. ``scripts/canary.py`` runs them against
two live tickers; the tests run the same checks offline against the fixtures.

Levels: ``error`` = the engine stops or silently loses something it needs; ``warning`` = an optional row the
engine replaces with a default (reported, exit code unaffected unless ``--strict``).

Layout changes seen so far and covered here: the classification path shrank from four levels to two (both are
accepted, none is an error); the peer table moved from ``/api/company/<id>/peers/`` (now 405) into the company
page under ``#peers-table-placeholder``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

from .errors import DataValidationError

ERROR, WARNING = "error", "warning"

# table (section id on the page) -> rows. "required": the engine needs the row; "optional": it has a fallback.
TABLES: Dict[str, Dict[str, tuple]] = {
    "profit-loss": {
        "required": ("Sales", "Expenses", "Operating Profit", "Profit before tax", "Net Profit"),
        "optional": ("Other Income", "Interest", "Depreciation", "Tax %", "EPS in Rs", "Dividend Payout %"),
    },
    "balance-sheet": {
        "required": ("Equity Capital", "Reserves", "Other Liabilities", "Total Liabilities", "Fixed Assets",
                     "Other Assets", "Total Assets"),
        "optional": ("Borrowings", "CWIP", "Investments"),
    },
    "cash-flow": {
        "required": ("Cash from Operating Activity", "Cash from Investing Activity", "Cash from Financing Activity",
                     "Net Cash Flow"),
        "optional": ("Free Cash Flow",),
    },
    "quarters": {
        "required": ("Sales", "Expenses", "Operating Profit", "Net Profit"),
        "optional": ("Other Income", "Interest", "Depreciation", "Profit before tax", "EPS in Rs"),
    },
    "ratios": {"required": (), "optional": ("Debtor Days", "Inventory Days", "Days Payable", "ROCE %")},
    "shareholding": {"required": ("Promoters",), "optional": ("FIIs", "DIIs", "Public")},
}
# rows that must be expandable (the '+' button that loads a schedule): table -> rows
EXPANDABLE = {
    "required": {"balance-sheet": ("Other Liabilities", "Other Assets"), "profit-loss": ("Expenses",)},
    "optional": {"balance-sheet": ("Borrowings", "Fixed Assets"),
                 "cash-flow": ("Cash from Investing Activity", "Cash from Financing Activity"),
                 "profit-loss": ("Other Income", "Net Profit")},
}
TOP_RATIOS = {"required": ("Current Price", "Market Cap"),
              "optional": ("High / Low", "Stock P/E", "Book Value", "Dividend Yield", "ROCE", "ROE", "Face Value")}
# schedule items the model reads: (table, expandable row) -> items
SCHEDULE_ITEMS = {
    "required": {("balance-sheet", "Other Liabilities"): ("Trade Payables",),
                 ("balance-sheet", "Other Assets"): ("Trade receivables", "Cash Equivalents")},
    "optional": {("cash-flow", "Cash from Investing Activity"): ("Fixed assets purchased",),
                 ("cash-flow", "Cash from Financing Activity"): ("Dividends paid",)},
}
MIN_ANNUAL_COLUMNS = 3
KNOWN_CLASSIFICATION_LEVELS = (2, 4)


@dataclass
class Problem:
    level: str
    where: str  # "table 'profit-loss'", "#top-ratios", ...
    what: str  # the row, item or element that is missing
    message: str

    def __str__(self) -> str:
        return f"{self.level.upper()}: {self.message}"


def _p(level, where, what, message) -> Problem:
    return Problem(level, where, what, message)


def _found(rows, limit: int = 12) -> str:
    rows = list(rows)
    return ", ".join(rows[:limit]) + (f", ... ({len(rows)} in all)" if len(rows) > limit else "") if rows else "none"


def check_tables(tables: dict, symbol: str = "") -> List[Problem]:
    """Tables, rows and expandable rows of a parsed page (``parse_company_page(html)["tables"]``)."""
    out: List[Problem] = []
    who = f"{symbol}: " if symbol else ""
    for name, spec in TABLES.items():
        t = tables.get(name)
        if t is None:
            level = ERROR if spec["required"] else WARNING
            out.append(_p(level, f"table '{name}'", "(table)",
                          f"{who}table '{name}' (section #{name}) is missing from the page; tables found: "
                          f"{_found(tables)}."))
            continue
        for level, key in ((ERROR, "required"), (WARNING, "optional")):
            for row in spec[key]:
                if row not in t.rows:
                    out.append(_p(level, f"table '{name}'", row,
                                  f"{who}table '{name}' has no '{row}' row; rows found: {_found(t.rows)}."))
        if name in ("profit-loss", "balance-sheet"):
            annual = [h for h in t.headers if h.upper() != "TTM"]
            if len(annual) < MIN_ANNUAL_COLUMNS:
                out.append(_p(ERROR, f"table '{name}'", "(columns)",
                              f"{who}table '{name}' has {len(annual)} annual column(s) ({_found(t.headers)}); "
                              f"at least {MIN_ANNUAL_COLUMNS} are needed."))
        if name == "profit-loss" and t.headers and t.headers[-1].upper() != "TTM":
            out.append(_p(WARNING, "table 'profit-loss'", "TTM",
                          f"{who}table 'profit-loss' has no 'TTM' column (last column: {t.headers[-1]})."))
    for level, key in ((ERROR, "required"), (WARNING, "optional")):
        for name, rows in EXPANDABLE[key].items():
            t = tables.get(name)
            for row in rows:
                if t is not None and row in t.rows and row not in t.schedules:
                    out.append(_p(level, f"table '{name}'", row,
                                  f"{who}row '{row}' of table '{name}' is no longer expandable (no showSchedule "
                                  f"button), so its breakdown cannot be fetched; expandable rows: "
                                  f"{_found(t.schedules)}."))
    return out


def check_page(html: str, symbol: str = "", expect_embedded_peers: bool = True) -> List[Problem]:
    """Everything the parser reads from one company page."""
    from bs4 import BeautifulSoup

    from .peers import embedded_peer_table, parse_peer_table
    from .screener_client import is_bank_layout, parse_company_page

    who = f"{symbol}: " if symbol else ""
    try:
        parsed = parse_company_page(html, symbol)
    except DataValidationError as exc:
        return [_p(ERROR, "company page", "data-company-id", f"{who}{exc}")]
    if is_bank_layout(parsed["tables"]):
        return [_p(ERROR, "company page", "(layout)",
                   f"{who}the page has the bank statement layout; the canary checks the non-financial layout "
                   f"(a lender's page is validated by the lender model on every run). Use a non-financial "
                   f"ticker.")]
    out = check_tables(parsed["tables"], symbol)
    top = {k.lower() for k in parsed["top_ratios"]}
    for level, key in ((ERROR, "required"), (WARNING, "optional")):
        for item in TOP_RATIOS[key]:
            if item.lower() not in top:
                out.append(_p(level, "#top-ratios", item,
                              f"{who}the ratio list (#top-ratios) has no '{item}' item; items found: "
                              f"{_found(parsed['top_ratios'])}."))
    if not parsed.get("warehouse_id"):
        out.append(_p(WARNING, "company page", "data-warehouse-id", f"{who}the page has no data-warehouse-id attribute."))
    path = parsed["sector_path"]
    if not path:
        out.append(_p(ERROR, "section #peers", "classification",
                      f"{who}no classification path: section #peers has no /market/ links (sector and industry "
                      f"would be 'Unclassified', and insurers / holding companies would not be recognised)."))
    elif len(path) not in KNOWN_CLASSIFICATION_LEVELS:
        out.append(_p(WARNING, "section #peers", "classification",
                      f"{who}the classification path has {len(path)} level(s) ({' / '.join(path)}); 2 and 4 are the "
                      f"layouts seen so far."))
    if expect_embedded_peers:
        soup = BeautifulSoup(html, "html.parser")
        if soup.find(id="peers-table-placeholder") is None:
            out.append(_p(ERROR, "#peers-table-placeholder", "(element)",
                          f"{who}the page has no #peers-table-placeholder element (the peer table)."))
        else:
            table = embedded_peer_table(html)
            rows = parse_peer_table(table) if table else []
            if not rows:
                out.append(_p(ERROR, "#peers-table-placeholder", "peer rows",
                              f"{who}#peers-table-placeholder holds no peer table with company rows "
                              f"(tr[data-row-company-id]); the old /api/company/<id>/peers/ endpoint answers 405, "
                              f"so no peers would be found."))
    if not parsed.get("documents"):
        out.append(_p(WARNING, "section #documents", "links", f"{who}no document links were found in section #documents."))
    return out


def check_company(raw) -> List[Problem]:
    """The fetched company (``ScreenerClient.fetch_company``): schedules and the items the model reads."""
    out: List[Problem] = []
    who = f"{raw.symbol}: "
    for level, key in ((ERROR, "required"), (WARNING, "optional")):
        for (table, row), items in SCHEDULE_ITEMS[key].items():
            t = raw.tables.get(table)
            if t is None or row not in t.rows:
                continue  # reported by check_tables
            parent = t.schedules.get(row)
            sched = raw.schedule(table, parent) if parent else {}
            if not sched:
                if parent:
                    out.append(_p(level, f"schedule '{row}' of table '{table}'", "(schedule)",
                                  f"{who}the schedule of row '{row}' in table '{table}' came back empty."))
                continue
            names = {k.lower() for k in sched}
            for item in items:
                if not any(n.startswith(item.lower()) for n in names):
                    out.append(_p(level, f"schedule '{row}' of table '{table}'", item,
                                  f"{who}the schedule of row '{row}' in table '{table}' has no '{item}' item; "
                                  f"items found: {_found(sched)}."))
    return out


def errors(problems: List[Problem], strict: bool = False) -> List[Problem]:
    return [p for p in problems if p.level == ERROR or strict]


def check_live(symbol: str, client, expect_embedded_peers: bool = True) -> List[Problem]:
    """All checks for one ticker through a ``ScreenerClient`` (network unless the client is offline): the page,
    the schedules, and a full parse into financials."""
    from .errors import BankNotSupported
    from .financials import build_financials

    html = client.fetch_page(symbol, consolidated=True)
    if html is None:
        html = client.fetch_page(symbol, consolidated=False)
    if html is None:
        return [_p(ERROR, "company page", "(page)", f"{symbol}: Screener has no company page (404).")]
    problems = check_page(html, symbol, expect_embedded_peers)
    try:
        raw = client.fetch_company(symbol)
    except (DataValidationError, BankNotSupported) as exc:
        return problems + [_p(ERROR, "company fetch", "(fetch)", f"{symbol}: {exc}")]
    problems += check_company(raw)
    try:
        build_financials(raw)
    except DataValidationError as exc:
        problems.append(_p(ERROR, "financials", "(build)", f"{symbol}: {exc}"))
    return problems
