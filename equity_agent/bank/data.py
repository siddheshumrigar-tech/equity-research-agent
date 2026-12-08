"""Fetch a lender's Screener pages (both views) and classify it as a bank or an NBFC.

Classification (roadmap step 4): Screener's sector "Banks" means bank weights; sector "Finance" with a lender
industry means NBFC weights. When the classification is empty on the modelled view, the other view (standalone
or consolidated) is read; when both are empty the Deposits row decides. The Deposits row is also the cross-check:
a disagreement between the two signals is recorded as a warning. Insurers and financial holding / investment
companies are rejected before anything else (exit 3), including the ones that use the bank statement layout.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..errors import BankNotSupported, DataValidationError, NetworkError, SymbolNotFound
from ..screener_client import (BASE_URL, RawCompany, ScheduleItem, ScreenerClient, _has_annual_data, is_bank_layout,
                               parse_company_page, parse_schedule, unsupported_financial)

BANK, NBFC = "bank", "nbfc"
KIND_LABELS = {BANK: "Bank", NBFC: "NBFC"}
LENDER_SECTIONS = ("profit-loss", "balance-sheet")  # the cash-flow statement is not used for lenders
# Industries inside Screener's "Finance" group that lend from their own balance sheet (NBFC weights).
LENDER_INDUSTRY_KEYS = ("nbfc", "non banking financial", "housing finance", "financial institution", "microfinance",
                        "micro finance")


@dataclass
class Classification:
    kind: str  # "bank" or "nbfc"
    basis: str  # which signal decided
    path: List[str]  # the classification path used
    path_view: str  # "consolidated", "standalone" or "" (no path on either view)
    deposits_primary: bool  # Deposits row with data on the modelled view
    deposits_other: Optional[bool]  # ... on the other view (None: other view not available)
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "basis": self.basis, "screener_path": list(self.path),
                "path_from_view": self.path_view, "deposits_row": self.deposits_primary,
                "deposits_row_other_view": self.deposits_other, "warnings": list(self.warnings)}


def kind_from_path(path: List[str]) -> Optional[str]:
    """"bank", "nbfc" or None (empty path) from Screener's classification; raises ``BankNotSupported`` for a
    bank-layout company that is neither (a broker, an exchange, an asset manager ...). Screener has shown the path
    with four levels and with the last two only, so every level is read."""
    levels = [x.strip().lower() for x in path or [] if x and x.strip()]
    if not levels:
        return None
    if "banks" in levels or levels[-1].endswith("bank"):
        return BANK
    if any(k in levels[-1] for k in LENDER_INDUSTRY_KEYS):
        return NBFC
    raise BankNotSupported(f"Screener classifies the company as {' / '.join(path)}: it uses the financial statement "
                           "layout but is neither a bank nor a lending NBFC, so it is not supported.")


def has_deposits(tables: dict) -> bool:
    bs = tables.get("balance-sheet") if tables else None
    return bs is not None and bs.has_data("Deposits")


def classify_lender(path: List[str], other_path: Optional[List[str]], deposits_primary: bool,
                    deposits_other: Optional[bool], primary_view: str = "consolidated") -> Classification:
    """Bank or NBFC from the two signals (see the module docstring). ``other_path`` / ``deposits_other`` are the
    other view's (None when that view is not available)."""
    other_view = "standalone" if primary_view == "consolidated" else "consolidated"
    warnings: List[str] = []
    any_deposits = deposits_primary or bool(deposits_other)
    kind, used, view = kind_from_path(path), list(path or []), primary_view
    basis = "Screener industry"
    if kind is None and other_path:
        kind, used, view = kind_from_path(other_path), list(other_path), other_view
        basis = f"Screener industry on the {other_view} page (empty on the {primary_view} page)"
    if kind is None:
        if not any_deposits:
            # A lender industry is the only positive signal for NBFC weights: with no industry on either page and
            # no Deposits row this could as well be a holding or investment company (review L4).
            raise BankNotSupported("Screener shows no industry classification on either page and no Deposits row; "
                                   "cannot classify as a bank or lending NBFC.")
        kind, used, view = BANK, [], ""
        basis = "Deposits row (Screener shows no industry on either page)"
        warnings.append(f"Screener shows no industry classification; classified as {KIND_LABELS[kind]} from the "
                        "Deposits row (present).")
    elif kind == BANK and not any_deposits:
        warnings.append("Classification signals disagree: Screener's industry says bank, but no Deposits row is "
                        "reported on either page; bank weights are used.")
    elif kind == NBFC and any_deposits:
        warnings.append("Classification signals disagree: Screener's industry says NBFC, but a Deposits row is "
                        "reported; NBFC weights are used.")
    if kind == BANK and any_deposits and not deposits_primary:
        warnings.append(f"The {primary_view} page has no Deposits row although the {other_view} page has one; "
                        "deposits are inside borrowings or other liabilities on the modelled view.")
    return Classification(kind=kind, basis=basis, path=used, path_view=view, deposits_primary=deposits_primary,
                          deposits_other=deposits_other, warnings=warnings)


@dataclass
class LenderRaw:
    primary: RawCompany  # the view that is modelled by default (consolidated when Screener has it)
    other: Optional[RawCompany]  # the other view; None when Screener has none or it could not be read
    classification: Classification
    warnings: List[str] = field(default_factory=list)

    @property
    def kind(self) -> str:
        return self.classification.kind

    def view(self, consolidated: bool) -> Optional[RawCompany]:
        for r in (self.primary, self.other):
            if r is not None and r.consolidated == consolidated:
                return r
        return None


def last_annual_year(parsed: dict) -> Optional[int]:
    """Calendar year of the last annual profit-and-loss column of a parsed page (None when there is none)."""
    pl = parsed["tables"].get("profit-loss")
    years = [int(m.group(1)) for h in (pl.headers if pl is not None else [])
             if h.upper() != "TTM" and (m := re.search(r"(\d{4})", h))]
    return max(years) if years else None


def clean_symbol(symbol: str) -> str:
    symbol = symbol.strip().upper()
    for suffix in (".NS", ".BO"):
        if symbol.endswith(suffix):
            symbol = symbol[: -len(suffix)]
    if not re.fullmatch(r"[A-Z0-9&\-_.]{1,20}", symbol):
        raise SymbolNotFound(f"'{symbol}' is not a valid NSE/BSE symbol.")
    return symbol


def _raw_view(client: ScreenerClient, symbol: str, consolidated: bool, parsed: dict) -> RawCompany:
    schedules: Dict[str, Dict[str, Dict[str, ScheduleItem]]] = {}
    for section in LENDER_SECTIONS:
        table = parsed["tables"].get(section)
        if table is None:
            continue
        for parent in table.schedules.values():
            payload = client.fetch_schedule(symbol, consolidated, parsed["company_id"], parent, section)
            schedules.setdefault(section, {})[parent] = parse_schedule(payload)
    view = "consolidated" if consolidated else "standalone"
    page_path = client._path(symbol, view, "page.html")
    fetched = (time.strftime("%Y-%m-%d %H:%M", time.localtime(page_path.stat().st_mtime))
               if page_path.exists() else "")
    return RawCompany(
        symbol=symbol, consolidated=consolidated, name=parsed["name"], company_id=parsed["company_id"],
        warehouse_id=parsed["warehouse_id"], website=parsed["website"], bse_code=parsed["bse_code"],
        nse_symbol=parsed["nse_symbol"], logo_url=parsed["logo_url"], sector_path=parsed["sector_path"],
        top_ratios=parsed["top_ratios"], tables=parsed["tables"], schedules=schedules,
        source_url=f"{BASE_URL}/company/{symbol}/" + ("consolidated/" if consolidated else ""),
        fetched_at=fetched, documents=parsed.get("documents", []))


def _parsed_view(client: ScreenerClient, symbol: str, consolidated: bool) -> Optional[dict]:
    html = client.fetch_page(symbol, consolidated=consolidated)
    if html is None:
        return None
    parsed = parse_company_page(html, symbol)
    return parsed if _has_annual_data(parsed["tables"]) else None


def fetch_lender(client: ScreenerClient, symbol: str) -> LenderRaw:
    """Both views of a lender with their profit-and-loss and balance-sheet schedules, and its classification.

    Raises ``BankNotSupported`` for insurers, financial holding / investment companies and other non-lenders
    (checked before anything is modelled), ``DataValidationError`` when the page is not in the financial layout."""
    symbol = clean_symbol(symbol)
    cons = _parsed_view(client, symbol, True)
    warnings: List[str] = []
    try:
        alone = _parsed_view(client, symbol, False)
    except NetworkError as exc:
        if cons is None:
            raise
        alone = None
        warnings.append(f"Standalone page not available ({exc}); classification cross-check and bank-group "
                        "detection use the consolidated page only.")
    if cons is None and alone is None:
        raise SymbolNotFound(f"Screener.in has no company page with annual data for '{symbol}'.")
    primary_p, other_p = (cons, alone) if cons is not None else (alone, None)
    primary_cons = cons is not None
    if cons is not None and alone is not None:
        yc, ya = last_annual_year(cons), last_annual_year(alone)
        if yc is not None and ya is not None and yc < ya:
            # e.g. AU Small Finance Bank: the consolidated page stops years before the standalone page
            primary_p, other_p, primary_cons = alone, cons, False
            warnings.append(f"Screener's consolidated figures end in FY{yc % 100:02d} while the standalone figures "
                            f"run to FY{ya % 100:02d}; the standalone page is modelled.")
    name = primary_p["name"]
    for p in (primary_p, other_p):  # insurers and holding / investment companies first, whatever the layout
        kind = unsupported_financial(p["sector_path"]) if p is not None else None
        if kind:
            raise BankNotSupported(f"{name} ({symbol}) is {kind} ({' / '.join(p['sector_path'])}); insurers and "
                                   "financial holding companies are not supported.")
    if not is_bank_layout(primary_p["tables"]):
        raise DataValidationError(f"{name} ({symbol}) does not use Screener's bank / financial statement layout; "
                                  "it is not a lender.")
    try:
        cls = classify_lender(primary_p["sector_path"], other_p["sector_path"] if other_p else None,
                              has_deposits(primary_p["tables"]),
                              has_deposits(other_p["tables"]) if other_p else None,
                              "consolidated" if primary_cons else "standalone")
    except BankNotSupported as exc:
        raise BankNotSupported(f"{name} ({symbol}): {exc}") from exc
    primary = _raw_view(client, symbol, primary_cons, primary_p)
    other = None
    if other_p is not None and is_bank_layout(other_p["tables"]):
        try:
            other = _raw_view(client, symbol, not primary_cons, other_p)
        except NetworkError as exc:
            warnings.append(f"Schedules of the {'standalone' if primary_cons else 'consolidated'} page not "
                            f"available ({exc}); bank-group detection is not possible.")
    return LenderRaw(primary=primary, other=other, classification=cls, warnings=warnings + list(cls.warnings))
