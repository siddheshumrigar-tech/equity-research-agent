"""Turn a lender's raw Screener tables and schedules into one validated ``BankFinancials``.

Every number is a reported Screener.in figure (Rs Cr) or an exact sum or difference of reported figures
(net interest income = interest earned - interest expended; tax = profit before tax - net profit; net worth =
equity capital + reserves). Nothing is estimated: a missing required row or totals that do not add up stop the
run (``DataValidationError``); smaller gaps are kept as reported with a warning, on the tolerance the
industrial model uses.

Screener's lender layout does not separate provisions from operating costs ("Expenses" holds both) and has no
usable history of advances ("Loans n Advances" holds the loan book only in the latest half-year column), so
neither is read as history here.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional

from ..errors import DataValidationError
from ..financials import (RESIDUAL_TOLERANCE_CR, SHARE_COUNT_TOLERANCE, _period_year, _sched_series, _tol, _top,
                          sector_and_industry)
from ..screener_client import RawCompany, Table, parse_number

_MONTHS = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov",
                                       "Dec"], 1)}
_LAB = re.compile(r"([A-Za-z]{3})\w*\s+(\d{4})")
REQUIRED_PL = ("Revenue", "Interest", "Expenses", "Financing Profit", "Profit before tax", "Net Profit")
REQUIRED_BS = ("Equity Capital", "Reserves", "Other Liabilities", "Total Liabilities", "Other Assets", "Total Assets")


@dataclass
class BankFinancials:
    symbol: str
    name: str
    kind: str  # "bank" or "nbfc" (bank.data.classify_lender)
    consolidated: bool
    company_id: str
    website: Optional[str]
    bse_code: Optional[str]
    logo_url: Optional[str]
    sector: str
    industry: str
    source_url: str
    fetched_at: str
    # market data (Screener headline ratios)
    price: float
    market_cap: float
    high_52: Optional[float]
    low_52: Optional[float]
    pe: Optional[float]
    book_value: Optional[float]  # Screener's headline book value per share (cross-check only)
    dividend_yield: Optional[float]
    roe: Optional[float]
    face_value: Optional[float]
    # annual data
    years: List[int]
    period_labels: List[str]
    lines: Dict[str, List[float]]
    eps: List[Optional[float]]
    reported_roe: List[Optional[float]]  # Screener ratios table, % (cross-check only)
    ttm: Dict[str, Optional[float]]
    quarters: Dict[str, List[Optional[float]]]
    quarter_labels: List[str]
    warnings: List[str] = field(default_factory=list)
    shareholding: Dict[str, List[Optional[float]]] = field(default_factory=dict)
    shareholding_labels: List[str] = field(default_factory=list)
    deposits_reported: bool = True  # False: no Deposits row on this view (every NBFC; some bank pages)
    npa_view: str = ""  # which page the quarterly NPA percentages come from ("" when none)
    latest_bs: Dict[str, object] = field(default_factory=dict)  # latest reported balance sheet (half-year)
    shares_basis: str = "market cap / price"
    market_cap_reported: Optional[float] = None

    def line(self, key: str) -> List[float]:
        return self.lines[key]

    def latest(self, key: str) -> float:
        return self.lines[key][-1]

    @property
    def n(self) -> int:
        return len(self.years)

    @property
    def year_labels(self) -> List[str]:
        return [f"FY{y % 100:02d}A" for y in self.years]

    @property
    def shares_cr(self) -> float:
        return self.market_cap / self.price

    @property
    def view(self) -> str:
        return "consolidated" if self.consolidated else "standalone"

    def to_dict(self) -> dict:
        return asdict(self)

    def quarter_fy(self, label: str) -> Optional[int]:
        """Fiscal year a quarter label ('Sep 2026') belongs to, using the annual year-end month."""
        m = _LAB.match(label.strip())
        if not m:
            return None
        mon, yr = _MONTHS.get(m.group(1)[:3].title()), int(m.group(2))
        end = _MONTHS.get(self.period_labels[-1][:3].title(), 3)
        if mon is None:
            return None
        return yr if mon <= end else yr + 1


def _row(table: Table, label: str, idx: List[int], required: bool = True, warn: Optional[list] = None,
         symbol: str = "") -> List[float]:
    """Values of a row at the chosen columns. A required row that is absent, or blank in a chosen year, stops the
    run; an optional row that is absent is 0 (with a warning when ``warn`` is given)."""
    if label not in table.rows:
        if required:
            raise DataValidationError(f"{symbol}: Screener table is missing the '{label}' row.")
        if warn is not None:
            warn.append(f"'{label}' row not reported by Screener; treated as 0.")
        return [0.0] * len(idx)
    vals = table.rows[label]
    out = []
    for i in idx:
        v = vals[i] if i is not None and i < len(vals) else None
        if v is None and required:
            raise DataValidationError(f"{symbol}: Screener's '{label}' row is blank for {table.headers[i]}.")
        out.append(float(v) if v is not None else 0.0)
    return out


def _borrowing_label(bs: Table) -> Optional[str]:
    for lab in ("Borrowing", "Borrowings"):
        if lab in bs.rows:
            return lab
    return None


def build_bank_financials(raw: RawCompany, kind: str, npa_from: Optional[RawCompany] = None) -> BankFinancials:
    """``npa_from``: the other view, read only for the quarterly gross / net NPA percentages when this view does
    not report them (Screener shows them on one page only)."""
    warnings: List[str] = []
    sym = raw.symbol
    pl, bs = raw.tables.get("profit-loss"), raw.tables.get("balance-sheet")
    if pl is None or bs is None:
        raise DataValidationError(f"{sym}: Screener page lacks Profit & Loss or Balance Sheet tables.")
    for lab in REQUIRED_PL:
        if lab not in pl.rows:
            raise DataValidationError(f"{sym}: Screener P&L is missing the '{lab}' row (lender layout expected).")
    for lab in REQUIRED_BS:
        if lab not in bs.rows:
            raise DataValidationError(f"{sym}: Screener balance sheet is missing the '{lab}' row.")
    borrow_label = _borrowing_label(bs)
    has_dep = bs.has_data("Deposits")
    if borrow_label is None and not has_dep:
        raise DataValidationError(f"{sym}: Screener balance sheet has neither a Borrowing nor a Deposits row.")

    # ---- annual columns present in the P&L and the balance sheet ---------- #
    bs_index = {h: i for i, h in enumerate(bs.headers)}
    by_year: Dict[int, tuple] = {}
    for i, h in enumerate(pl.headers):
        if h.upper() == "TTM" or not _period_year(h) or h not in bs_index or pl.rows["Revenue"][i] is None:
            continue
        y = _period_year(h)
        if y in by_year:
            warnings.append(f"Two annual columns map to FY{y} ('{by_year[y][1]}' and '{h}'); kept '{h}'.")
        by_year[y] = (i, h)
    chosen = [by_year[y] for y in sorted(by_year)]
    if len(chosen) < 3:
        raise DataValidationError(f"{sym}: need at least 3 annual years of data, Screener has {len(chosen)}.")
    labels = [h for _, h in chosen]
    years = [_period_year(h) for h in labels]
    gaps = [f"FY{a % 100:02d}-FY{b % 100:02d}" for a, b in zip(years, years[1:]) if b - a != 1]
    if gaps:
        raise DataValidationError(f"{sym}: annual years are not consecutive on Screener ({', '.join(gaps)}).")
    pl_idx = [i for i, _ in chosen]
    bs_idx = [bs_index[h] for h in labels]
    n = len(labels)

    # ---- profit and loss --------------------------------------------------- #
    L: Dict[str, List[float]] = {}
    row = lambda t, lab, idx, **kw: _row(t, lab, idx, symbol=sym, **kw)
    L["interest_earned"] = row(pl, "Revenue", pl_idx)
    L["interest_expended"] = row(pl, "Interest", pl_idx)
    L["nii"] = [round(a - b, 2) for a, b in zip(L["interest_earned"], L["interest_expended"])]
    L["expenses"] = row(pl, "Expenses", pl_idx)
    L["financing_profit"] = row(pl, "Financing Profit", pl_idx)
    L["other_income"] = row(pl, "Other Income", pl_idx, required=False, warn=warnings)
    L["depreciation"] = row(pl, "Depreciation", pl_idx, required=False, warn=warnings)
    # operating costs and provisions together: Screener does not separate provisions for lenders
    L["operating_cost"] = [round(e + d, 2) for e, d in zip(L["expenses"], L["depreciation"])]
    L["pbt"] = row(pl, "Profit before tax", pl_idx)
    L["net_profit"] = row(pl, "Net Profit", pl_idx)
    L["dividend_payout"] = [v / 100.0 for v in row(pl, "Dividend Payout %", pl_idx, required=False)]
    # Screener's "Net Profit" is profit after tax before the minority share, so reported tax = PBT - PAT exactly.
    L["tax"] = [round(p - q, 2) for p, q in zip(L["pbt"], L["net_profit"])]
    L["tax_rate"] = [t / p if p > 0 else 0.0 for t, p in zip(L["tax"], L["pbt"])]
    eps_row = pl.rows.get("EPS in Rs")
    eps = [eps_row[i] if eps_row and i < len(eps_row) else None for i in pl_idx]

    oi_items = raw.schedule("profit-loss", pl.schedules.get("Other Income", "Other Income"))
    exceptional = _sched_series(oi_items, "Exceptional items", labels)
    L["exceptional_items"] = exceptional if exceptional is not None else [0.0] * n
    L["other_income_normal"] = [round(o - x, 2) for o, x in zip(L["other_income"], L["exceptional_items"])]
    exp_items = raw.schedule("profit-loss", pl.schedules.get("Expenses", "Expenses"))
    L["employee_cost"] = _sched_series(exp_items, "Employee Cost", labels, L["interest_earned"]) or [0.0] * n
    L["other_expenses"] = [round(e - c, 2) for e, c in zip(L["expenses"], L["employee_cost"])]
    reported_other_exp = _sched_series(exp_items, "Other Expenses", labels, L["interest_earned"])
    ttm_for_pe = _profit_lines(raw, pl, labels, years, L, warnings)

    # ---- balance sheet ---------------------------------------------------- #
    L["equity_capital"] = row(bs, "Equity Capital", bs_idx)
    L["reserves"] = row(bs, "Reserves", bs_idx)
    L["total_equity"] = [a + b for a, b in zip(L["equity_capital"], L["reserves"])]
    L["deposits"] = row(bs, "Deposits", bs_idx, required=False)
    L["borrowings"] = row(bs, borrow_label, bs_idx, required=False) if borrow_label else [0.0] * n
    L["funding"] = [a + b for a, b in zip(L["deposits"], L["borrowings"])]
    L["other_liabilities"] = row(bs, "Other Liabilities", bs_idx)
    L["total_liabilities"] = row(bs, "Total Liabilities", bs_idx)
    L["fixed_assets"] = row(bs, "Fixed Assets", bs_idx, required=False, warn=warnings)
    L["cwip"] = row(bs, "CWIP", bs_idx, required=False)
    L["investments"] = row(bs, "Investments", bs_idx, required=False, warn=warnings)
    L["other_assets"] = row(bs, "Other Assets", bs_idx)
    L["total_assets"] = row(bs, "Total Assets", bs_idx)
    ol = raw.schedule("balance-sheet", bs.schedules.get("Other Liabilities", "Other Liabilities"))
    L["minority_interest"] = (_sched_series(ol, "Non controlling int", labels) if ol else None) or [0.0] * n
    oa = raw.schedule("balance-sheet", bs.schedules.get("Other Assets", "Other Assets"))
    L["cash"] = (_sched_series(oa, "Cash Equivalents", labels) if oa else None) or [0.0] * n
    if kind == "bank" and not has_dep:
        warnings.append("No Deposits row on this Screener page; deposits are inside borrowings or other "
                        "liabilities, and the forecast funds the balance sheet with borrowings only.")

    # ---- latest reported balance sheet (half-year when Screener has one) -- #
    last = bs.headers[-1]
    j = [bs_index[last]]
    get1 = lambda lab: _row(bs, lab, j, required=False, symbol=sym)[0] if lab and lab in bs.rows else 0.0
    latest_bs = {"label": last, "equity_capital": get1("Equity Capital"), "reserves": get1("Reserves"),
                 "deposits": get1("Deposits"), "borrowings": get1(borrow_label),
                 "total_assets": get1("Total Assets")}
    latest_bs["total_equity"] = latest_bs["equity_capital"] + latest_bs["reserves"]
    if latest_bs["total_equity"] <= 0 or latest_bs["total_assets"] <= 0:  # a blank half-year column
        k = n - 1
        latest_bs = {"label": labels[k], **{key: L[key][k] for key in ("equity_capital", "reserves", "deposits",
                                                                      "borrowings", "total_assets", "total_equity")}}

    # ---- reported ratios (cross-check only) -------------------------------- #
    ratios = raw.tables.get("ratios")
    rep_roe: List[Optional[float]] = [None] * n
    if ratios is not None and "ROE %" in ratios.rows:
        r_index = {h: i for i, h in enumerate(ratios.headers)}
        rep_roe = [ratios.rows["ROE %"][r_index[h]] if h in r_index else None for h in labels]

    # ---- TTM and quarters --------------------------------------------------- #
    ttm: Dict[str, Optional[float]] = {}
    if pl.headers and pl.headers[-1].upper() == "TTM":
        t = len(pl.headers) - 1
        for key, lab in (("interest_earned", "Revenue"), ("interest_expended", "Interest"), ("expenses", "Expenses"),
                         ("other_income", "Other Income"), ("pbt", "Profit before tax"), ("net_profit", "Net Profit"),
                         ("eps", "EPS in Rs")):
            ttm[key] = pl.rows[lab][t] if lab in pl.rows else None
        ttm["profit_for_pe"] = ttm_for_pe
    quarters, q_labels = _quarters(raw)
    raw_view = "consolidated" if raw.consolidated else "standalone"
    count = lambda qd: sum(v is not None for v in qd.get("gross_npa", []))
    npa_view = raw_view if count(quarters) else ""
    if npa_from is not None:  # Screener shows the full NPA series on one page only (usually standalone)
        oq, olabs = _quarters(npa_from)
        pos = {lab: i for i, lab in enumerate(olabs)}
        aligned = {key: [oq[key][pos[lab]] if lab in pos and pos[lab] < len(oq[key]) else None for lab in q_labels]
                   for key in ("gross_npa", "net_npa") if oq.get(key)}
        if count(aligned) > count(quarters):
            quarters.update(aligned)
            npa_view = "standalone" if raw_view == "consolidated" else "consolidated"
            warnings.append(f"Quarterly gross / net NPA percentages are from Screener's {npa_view} page (the "
                            f"{raw_view} page does not show them in full).")

    shp: Dict[str, List[Optional[float]]] = {}
    shp_labels: List[str] = []
    sh = raw.tables.get("shareholding")
    if sh is not None:
        shp_labels = list(sh.headers)
        for lab in ("Promoters", "FIIs", "DIIs", "Government", "Public", "Others"):
            if lab in sh.rows:
                shp[lab] = list(sh.rows[lab])

    price = parse_number(_top(raw, "Current Price"))
    mcap = parse_number(_top(raw, "Market Cap"))
    if not price or not mcap or price <= 0 or mcap <= 0:
        raise DataValidationError(f"{sym}: Screener did not report a current price and market cap.")
    hl = _top(raw, "High / Low") or ""
    parts = [parse_number(p) for p in hl.split("/")] if "/" in hl else [None, None]
    sector, industry = sector_and_industry(raw.sector_path)
    fin = BankFinancials(
        symbol=sym, name=raw.name, kind=kind, consolidated=raw.consolidated, company_id=raw.company_id,
        website=raw.website, bse_code=raw.bse_code, logo_url=raw.logo_url, sector=sector, industry=industry,
        source_url=raw.source_url, fetched_at=raw.fetched_at, price=price, market_cap=mcap, high_52=parts[0],
        low_52=parts[1] if len(parts) > 1 else None, pe=parse_number(_top(raw, "Stock P/E")),
        book_value=parse_number(_top(raw, "Book Value")), dividend_yield=parse_number(_top(raw, "Dividend Yield")),
        roe=parse_number(_top(raw, "ROE")), face_value=parse_number(_top(raw, "Face Value")), years=years,
        period_labels=labels, lines=L, eps=eps, reported_roe=rep_roe, ttm=ttm, quarters=quarters,
        quarter_labels=q_labels, warnings=warnings, shareholding=shp, shareholding_labels=shp_labels,
        deposits_reported=has_dep, npa_view=npa_view, latest_bs=latest_bs)
    _set_share_count(fin)
    validate(fin, reported_other_exp)
    return fin


def _quarters(raw: RawCompany):
    q = raw.tables.get("quarters")
    out: Dict[str, List[Optional[float]]] = {}
    if q is None:
        return out, []
    labels = [re.sub(r"\s*\(.*?\)\s*$", "", h) for h in q.headers]  # "Sep 2026 (S)" -> "Sep 2026"
    for key, lab in (("interest_earned", "Revenue"), ("interest_expended", "Interest"), ("expenses", "Expenses"),
                     ("other_income", "Other Income"), ("depreciation", "Depreciation"),
                     ("pbt", "Profit before tax"), ("net_profit", "Net Profit"), ("eps", "EPS in Rs"),
                     ("gross_npa", "Gross NPA %"), ("net_npa", "Net NPA %")):
        if lab in q.rows:
            out[key] = list(q.rows[lab])
    return out, labels


def _profit_lines(raw: RawCompany, pl: Table, labels: List[str], years: List[int], L: Dict[str, List[float]],
                  warnings: List[str]) -> Optional[float]:
    """Minority share, attributable profit ("Profit for EPS"), after-tax exceptional items and the P/E earnings
    ("Profit for PE") from Screener's net-profit schedule, with the industrial model's fallbacks for years the
    schedule does not cover. Returns the TTM "Profit for PE"."""
    items = raw.schedule("profit-loss", pl.schedules.get("Net Profit", "Net Profit"))
    get = lambda name: _sched_series(items, name, labels, missing=None) if items else None
    minority, attrib, exc_at = get("Minority share"), get("Profit for EPS"), get("Exceptional items AT")
    for_pe = get("Profit for PE")
    ttm_for_pe = (_sched_series(items, "Profit for PE", ["TTM"], missing=None) or [None])[0] if items else None
    absent = [name for name, s in (("Profit for EPS", attrib), ("Exceptional items AT", exc_at)) if s is None]
    if absent:
        warnings.append(f"Screener net-profit schedule lacks {', '.join(absent)}; attributable profit taken as PAT "
                        "+ minority share and after-tax exceptional items as pre-tax x (1 - tax rate).")
    n = len(labels)
    pat, tr, exc = L["net_profit"], L["tax_rate"], L["exceptional_items"]
    pick = lambda s, k, default: s[k] if s is not None and s[k] is not None else default
    L["minority_share"] = [pick(minority, k, 0.0) for k in range(n)]
    L["profit_attributable"] = [pick(attrib, k, pat[k] + L["minority_share"][k]) for k in range(n)]
    L["exceptional_items_at"] = [pick(exc_at, k, round(exc[k] * (1 - min(max(tr[k], 0.0), 0.5)), 2))
                                 for k in range(n)]
    L["adjusted_pat"] = [round(pat[k] - L["exceptional_items_at"][k], 2) for k in range(n)]
    L["profit_for_pe"] = [pick(for_pe, k, L["profit_attributable"][k] - L["exceptional_items_at"][k])
                          for k in range(n)]
    gaps = [(f"FY{years[k] % 100:02d}", L["profit_attributable"][k] - pat[k] - L["minority_share"][k])
            for k in range(n)]
    gaps = [(y, g) for y, g in gaps if abs(g) > RESIDUAL_TOLERANCE_CR]
    if gaps:
        warnings.append("Profit attributable to shareholders differs from PAT + minority share (associates or "
                        "rounding): " + ", ".join(f"{y} {g:+,.0f} Cr" for y, g in gaps) + ".")
    return ttm_for_pe


def _set_share_count(fin: BankFinancials) -> None:
    """Shares = attributable profit / reported EPS of the latest year; market cap = shares x price (kept at
    Screener's market cap / price without a positive EPS or when the two differ by more than 5%)."""
    fin.market_cap_reported = fin.market_cap
    eps, attr = (fin.eps[-1] if fin.eps else None), fin.lines["profit_attributable"][-1]
    label = fin.year_labels[-1].rstrip("A")
    if not (eps and eps > 0 and attr > 0 and fin.price):
        fin.warnings.append(f"No positive {label} EPS: shares = market cap / price.")
        return
    implied, screener = attr / eps, fin.market_cap / fin.price
    if abs(implied / screener - 1) > SHARE_COUNT_TOLERANCE:
        fin.warnings.append(f"Shares from {label} attributable profit / EPS ({implied:,.2f} Cr) differ from market "
                            f"cap / price ({screener:,.2f} Cr) by more than {SHARE_COUNT_TOLERANCE:.0%} (split, bonus "
                            "or issue since the year end?); market cap / price used.")
        return
    fin.shares_basis = f"attributable profit / reported EPS ({label})"
    fin.market_cap = implied * fin.price


def _truncate_history(fin: BankFinancials, cut: int) -> None:
    """Drop annual columns ``0 .. cut - 1`` in place, keeping consecutive clean years ``cut .. n - 1``."""
    fin.years = fin.years[cut:]
    fin.period_labels = fin.period_labels[cut:]
    for key, vals in list(fin.lines.items()):
        fin.lines[key] = vals[cut:]
    fin.eps = fin.eps[cut:]
    fin.reported_roe = fin.reported_roe[cut:]


def validate(fin: BankFinancials, reported_other_exp=None) -> List[str]:
    """Accounting identities on the tolerance of the industrial model: a gap above max(Rs 2 Cr, 0.5% of interest
    earned) is a warning, and stops the run when it is also above 5% (1% for the balance-sheet totals) of the
    larger of the figure and interest earned. If hard per-year errors occur strictly before the trailing
    ``min_clean_years`` consecutive years ending in FY0, those earlier years are dropped with a warning."""
    L = fin.lines
    n = fin.n
    global_hard: List[str] = []
    hard_by_year: List[tuple] = []
    soft_by_year: List[tuple] = []
    rev = L["interest_earned"]

    def check(name: str, lhs: List[float], rhs: List[float], hard_pct: float = 0.05):
        for k, y in enumerate(fin.years):
            diff = lhs[k] - rhs[k]
            if abs(diff) > _tol(rev[k]):
                msg = f"FY{y}: {name} differs by {diff:,.1f} Cr"
                if abs(diff) > hard_pct * max(abs(rhs[k]), abs(rev[k]), 1.0):
                    hard_by_year.append((k, msg))
                else:
                    soft_by_year.append((k, msg + " (rounding/reporting gap, kept as reported)"))

    if fin.latest("interest_earned") <= 0:
        global_hard.append("Latest annual interest earned is zero or negative.")
    if fin.latest("total_equity") <= 0:
        global_hard.append("Latest net worth (equity capital + reserves) is zero or negative.")
    for k, y in enumerate(fin.years):
        if L["total_assets"][k] <= 0:
            hard_by_year.append((k, f"FY{y}: Total assets are zero or negative"))
    check("Revenue - Interest - Expenses vs Financing Profit",
          [a - b - c for a, b, c in zip(rev, L["interest_expended"], L["expenses"])], L["financing_profit"])
    check("Financing Profit + Other Income - Depreciation vs PBT",
          [a + b - c for a, b, c in zip(L["financing_profit"], L["other_income"], L["depreciation"])], L["pbt"])
    check("Total Assets vs Total Liabilities", L["total_assets"], L["total_liabilities"], hard_pct=0.01)
    check("Asset components vs Total Assets",
          [a + b + c + d for a, b, c, d in zip(L["fixed_assets"], L["cwip"], L["investments"], L["other_assets"])],
          L["total_assets"], hard_pct=0.01)
    check("Liability components vs Total Liabilities",
          [a + b + c + d + e for a, b, c, d, e in zip(L["equity_capital"], L["reserves"], L["deposits"],
                                                      L["borrowings"], L["other_liabilities"])],
          L["total_liabilities"], hard_pct=0.01)
    if reported_other_exp is not None:
        check("Expense breakdown vs total Expenses",
              [a + b for a, b in zip(L["employee_cost"], reported_other_exp)], L["expenses"], hard_pct=1.0)

    min_clean_years = 5 if n >= 5 else min(n, 3)
    if not global_hard and hard_by_year:
        max_bad_idx = max(k for k, _ in hard_by_year)
        if max_bad_idx <= n - min_clean_years - 1 and (n - (max_bad_idx + 1)) >= max(3, min_clean_years):
            cut = max_bad_idx + 1
            dropped = fin.years[:cut]
            span_txt = f"FY{dropped[0]}" if len(dropped) == 1 else f"FY{dropped[0]}-FY{dropped[-1]}"
            reasons = "; ".join(msg for _, msg in hard_by_year)
            _truncate_history(fin, cut)
            fin.warnings.append(
                f"Dropped earlier Screener years {span_txt} (kept {fin.n} consecutive clean years "
                f"FY{fin.years[0]}-FY{fin.years[-1]}) due to validation errors outside the recent "
                f"{min_clean_years}-year window: {reasons}."
            )
            next_other = reported_other_exp[cut:] if reported_other_exp is not None else None
            return validate(fin, next_other)

    for _, msg in soft_by_year:
        fin.warnings.append(msg)
    if fin.face_value and fin.latest("equity_capital") > 0:
        implied = fin.latest("equity_capital") / fin.face_value
        if abs(implied / fin.shares_cr - 1) > 0.05:
            fin.warnings.append(
                f"Share count check: {fin.shares_basis} = {fin.shares_cr:,.2f} Cr shares vs equity capital / face "
                f"value = {implied:,.2f} Cr; valuation uses {fin.shares_basis}.")
    hard = global_hard + [msg for _, msg in hard_by_year]
    if hard:
        raise DataValidationError(f"{fin.symbol}: Screener data failed validation: " + "; ".join(hard))
    return fin.warnings
