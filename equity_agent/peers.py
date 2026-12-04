"""Peer comparison from Screener.in.

Peer list: Screener's own peer table (``/api/company/{warehouse_id}/peers/``, the
request the company page makes), or a sourced list from ``analyst_inputs.json``.
For each peer the public company page is read (and its "Other Assets" schedule for
cash) through the same cached, rate-limited client, so every metric uses one set of
definitions:

* EV = market cap + borrowings - cash - investments (minority interest not deducted
  for peers; the same definition is shown for the subject company)
* EV/EBITDA and margins on trailing-twelve-month figures when Screener shows a TTM
  column, else the latest fiscal year
* P/E and dividend yield from Screener's headline ratios; P/B = price / book value
* ROE and ROCE for the latest fiscal year on the HISTORY_METRICS definitions (the same as the company's own ratios)

The parsed snapshot is cached as ``<cache>/<SYMBOL>/peers/peers.json``.
"""
from __future__ import annotations

import json
import re
import statistics
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from bs4 import BeautifulSoup

from .errors import EquityAgentError
from .ratios import enterprise_value
from .screener_client import (BASE_URL, ScreenerClient, is_bank_layout, parse_company_page, parse_number, parse_schedule,
                              unsupported_financial)

METRICS = ("pe", "ev_ebitda", "pb", "roe", "roce", "sales_growth_3y", "ebitda_margin", "net_margin", "div_yield")
# Multi-year history, computed from each company's Screener annual P&L and balance sheet on one set of definitions
# (fractions): revenue growth; EBITDA (operating profit) and net margins; ROE = net profit / average equity
# (equity capital + reserves); ROCE = (PBT + interest) / average (equity + borrowings).
HISTORY_METRICS = ("sales_growth", "ebitda_margin", "net_margin", "roe", "roce")
HISTORY_YEARS = 5
EV_EBITDA_RANGE = (0.0, 100.0)  # values outside are treated as outliers for the median
PE_RANGE = (0.0, 200.0)


@dataclass
class Peer:
    symbol: str
    name: str
    consolidated: bool
    price: Optional[float] = None
    market_cap: Optional[float] = None
    pe: Optional[float] = None
    pb: Optional[float] = None
    ev: Optional[float] = None
    ev_ebitda: Optional[float] = None
    roe: Optional[float] = None
    roce: Optional[float] = None
    sales: Optional[float] = None
    sales_growth_3y: Optional[float] = None
    ebitda_margin: Optional[float] = None
    net_margin: Optional[float] = None
    div_yield: Optional[float] = None
    basis: str = ""
    notes: List[str] = field(default_factory=list)
    # {metric: {"FY26": value}}, fiscal years labelled by the calendar year they end in; year_end = month ("Mar")
    history: Dict[str, Dict[str, Optional[float]]] = field(default_factory=dict)
    year_end: str = ""
    # EV components on the latest reported balance sheet (``bs_date``); minority None = not available
    bs_date: str = ""
    borrowings: Optional[float] = None
    cash: Optional[float] = None
    investments: Optional[float] = None
    minority_interest: Optional[float] = None


@dataclass
class PeerMultiple:
    """A peer multiple after validity filters and Tukey trimming (see ``PeerSet.trimmed``)."""
    metric: str
    status: Dict[str, str]  # symbol -> "kept", "Tukey outlier", "outside 0x-100x", "balance sheet ...", "not available"
    valid: Dict[str, float]
    fences: Optional[tuple]
    kept: Dict[str, float]
    median: Optional[float]
    q1: Optional[float]  # 25th percentile of the kept values (bear case)
    q3: Optional[float]  # 75th percentile (bull case)
    k: float = 1.5

    @property
    def count(self) -> int:
        return len(self.kept)

    @property
    def excluded(self) -> Dict[str, str]:
        return {s: st for s, st in self.status.items() if st != "kept"}


_MON = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov",
                                    "Dec"], 1)}


def month_index(label: str) -> Optional[int]:
    """'Sep 2026' -> months since year 0; None when the label is not a month and year."""
    m = re.match(r"([A-Za-z]{3})\w*\s+(\d{4})", label or "")
    if not m or m.group(1).title() not in _MON:
        return None
    return int(m.group(2)) * 12 + _MON[m.group(1).title()]


@dataclass
class PeerSet:
    subject: str
    peers: List[Peer]
    source: str
    fetched_at: str
    warnings: List[str] = field(default_factory=list)

    def values(self, metric: str) -> List[float]:
        lo, hi = {"ev_ebitda": EV_EBITDA_RANGE, "pe": PE_RANGE}.get(metric, (-1e9, 1e9))
        out = []
        for p in self.peers:
            v = getattr(p, metric)
            if v is not None and lo < v < hi:
                out.append(v)
        return out

    def median(self, metric: str) -> Optional[float]:
        vals = self.values(metric)
        return statistics.median(vals) if len(vals) >= 2 else None

    def count(self, metric: str) -> int:
        return len(self.values(metric))

    @property
    def analyst_selected(self) -> bool:
        return self.source.startswith("Analyst-selected")

    def trimmed(self, metric: str = "ev_ebitda", k: float = 1.5, subject_bs: str = "",
                max_gap_months: int = 3) -> "PeerMultiple":
        """Valid peer multiples (inside the metric range, balance sheet within ``max_gap_months`` of the subject's;
        an unknown peer date is kept), then Tukey-trimmed; median and quartiles (QUARTILE.INC) of what is left."""
        lo, hi = {"ev_ebitda": EV_EBITDA_RANGE, "pe": PE_RANGE}.get(metric, (-1e9, 1e9))
        ref = month_index(subject_bs)
        status: Dict[str, str] = {}
        valid: Dict[str, float] = {}
        for p in self.peers:
            v = getattr(p, metric)
            gap = month_index(p.bs_date)
            if v is None:
                status[p.symbol] = "not available"
            elif not lo < v < hi:
                status[p.symbol] = f"outside {lo:.0f}x-{hi:.0f}x"
            elif ref is not None and gap is not None and abs(ref - gap) > max_gap_months:
                status[p.symbol] = f"balance sheet {p.bs_date} vs {subject_bs}"
            else:
                valid[p.symbol] = v
        fences = tukey_fences(list(valid.values()), k)
        kept = {s: v for s, v in valid.items() if fences is None or fences[0] <= v <= fences[1]}
        for s in valid:
            status[s] = "kept" if s in kept else "Tukey outlier"
        q = statistics.quantiles(sorted(kept.values()), n=4, method="inclusive") if len(kept) >= 2 else None
        return PeerMultiple(metric=metric, status=status, valid=valid, fences=fences, kept=kept,
                            median=statistics.median(kept.values()) if len(kept) >= 2 else None,
                            q1=q[0] if q else None, q3=q[2] if q else None, k=k)

    @property
    def has_history(self) -> bool:
        return any(p.history for p in self.peers)

    def history_years(self, n: int = HISTORY_YEARS) -> List[str]:
        """The latest ``n`` fiscal-year labels that at least two peers report."""
        count: Dict[str, int] = {}
        for p in self.peers:
            for y, v in p.history.get("ebitda_margin", {}).items():
                if v is not None:
                    count[y] = count.get(y, 0) + 1
        years = sorted((y for y, k in count.items() if k >= 2), key=lambda s: int(s[2:]))
        return years[-n:]

    def history_median(self, metric: str, year: str) -> Optional[float]:
        vals = [p.history.get(metric, {}).get(year) for p in self.peers]
        vals = [v for v in vals if v is not None]
        return statistics.median(vals) if len(vals) >= 2 else None

    def to_dict(self) -> dict:
        return {"subject": self.subject, "source": self.source, "fetched_at": self.fetched_at,
                "warnings": list(self.warnings), "peers": [asdict(p) for p in self.peers],
                "median": {m: self.median(m) for m in METRICS}}

    @classmethod
    def from_dict(cls, d: dict) -> "PeerSet":
        return cls(subject=d["subject"], peers=[Peer(**p) for p in d.get("peers", [])], source=d.get("source", ""),
                   fetched_at=d.get("fetched_at", ""), warnings=list(d.get("warnings", [])))


def parse_peer_table(html: str) -> List[dict]:
    """Rows of Screener's peer table: [{'symbol', 'name', 'consolidated'}] in Screener's order."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for tr in soup.find_all("tr", attrs={"data-row-company-id": True}):
        a = tr.find("a", href=True)
        if a is None:
            continue
        m = re.match(r"^/company/([^/]+)/(consolidated/)?", a["href"])
        if not m:
            continue
        out.append({"symbol": m.group(1).upper(), "name": a.get_text(" ", strip=True), "consolidated": bool(m.group(2))})
    return out


def _cagr(a: Optional[float], b: Optional[float], n: int) -> Optional[float]:
    if a is None or b is None or a <= 0 or b <= 0 or n <= 0:
        return None
    return (b / a) ** (1 / n) - 1


def revenue_cagr(p: "Peer", years: int = HISTORY_YEARS) -> Optional[float]:
    """Revenue CAGR over the peer's last ``years`` fiscal years, from its yearly growth history; None unless all
    ``years`` growth rates are reported."""
    g = list((p.history or {}).get("sales_growth", {}).values())[-years:]
    if len(g) < years or any(v is None or v <= -1 for v in g):
        return None
    prod = 1.0
    for v in g:
        prod *= 1 + v
    return prod ** (1 / years) - 1


def tukey_fences(vals: List[float], k: float = 1.5):
    """(lower, upper) fences = quartile 1 - k x IQR, quartile 3 + k x IQR (Excel QUARTILE.INC); None below 2 values."""
    if len(vals) < 2:
        return None
    q1, _, q3 = statistics.quantiles(sorted(vals), n=4, method="inclusive")
    return q1 - k * (q3 - q1), q3 + k * (q3 - q1)


def _last(vals: List[Optional[float]]) -> Optional[float]:
    for v in reversed(vals):
        if v is not None:
            return v
    return None


_PERIOD = re.compile(r"([A-Za-z]{3})\w*\s+(\d{4})")


def ratio_history(labels: List[str], sales, ebitda, net_profit, pbt, interest, equity, borrowings,
                  n: int = HISTORY_YEARS) -> Dict[str, Dict[str, Optional[float]]]:
    """Yearly ratios on the HISTORY_METRICS definitions for the last ``n`` periods (inputs aligned with ``labels``).

    Average balances need the prior year, so ``n + 1`` periods of data give ``n`` years of ratios."""
    div = lambda a, b: a / b if a is not None and b not in (None, 0) else None
    avg = lambda a, b: (a + b) / 2 if a is not None and b is not None else None
    out: Dict[str, Dict[str, Optional[float]]] = {m: {} for m in HISTORY_METRICS}
    start = max(0, len(labels) - n)
    for k in range(start, len(labels)):
        m = _PERIOD.match(labels[k].strip())
        if not m:
            continue
        y = f"FY{int(m.group(2)) % 100:02d}"
        prev = k - 1 if k > 0 else None
        s = sales[k]
        out["sales_growth"][y] = (div(s, sales[prev]) - 1 if prev is not None and sales[prev] and sales[prev] > 0
                                  and s is not None else None)
        out["ebitda_margin"][y] = div(ebitda[k], s) if s and s > 0 else None
        out["net_margin"][y] = div(net_profit[k], s) if s and s > 0 else None
        eq = avg(equity[prev], equity[k]) if prev is not None else None
        out["roe"][y] = div(net_profit[k], eq) if eq and eq > 0 else None
        cap = (avg(equity[prev] + (borrowings[prev] or 0), equity[k] + (borrowings[k] or 0))
               if prev is not None and equity[prev] is not None and equity[k] is not None else None)
        ebit = pbt[k] + (interest[k] or 0) if pbt[k] is not None else None
        out["roce"][y] = div(ebit, cap) if cap and cap > 0 else None
    return out


def history_from_tables(pl, bs, n: int = HISTORY_YEARS):
    """(history, year_end month) from a parsed Screener P&L and balance sheet; ({}, "") when unusable."""
    if pl is None or bs is None or "Sales" not in pl.rows:
        return {}, ""
    bs_idx = {h: i for i, h in enumerate(bs.headers)}
    cols = [(i, h) for i, h in enumerate(pl.headers) if h.upper() != "TTM" and _PERIOD.match(h) and h in bs_idx]
    if len(cols) < 2:
        return {}, ""
    labels = [h for _, h in cols]

    def pl_row(name):
        row = pl.rows.get(name, [])
        return [row[i] if i < len(row) else None for i, _ in cols]

    def bs_row(name):
        row = bs.rows.get(name, [])
        return [row[bs_idx[h]] if bs_idx[h] < len(row) else None for h in labels]

    eq_cap, res = bs_row("Equity Capital"), bs_row("Reserves")
    equity = [a + b if a is not None and b is not None else None for a, b in zip(eq_cap, res)]
    hist = ratio_history(labels, pl_row("Sales"), pl_row("Operating Profit"), pl_row("Net Profit"),
                         pl_row("Profit before tax"), pl_row("Interest"), equity, bs_row("Borrowings"), n)
    return hist, _PERIOD.match(labels[-1]).group(1).title()


def subject_history(fin, n: int = HISTORY_YEARS):
    """The subject company's history on the same definitions as its peers."""
    L = fin.lines
    return ratio_history(fin.period_labels, L["sales"], L["ebitda"], L["net_profit"], L["pbt"], L["interest"],
                         L["total_equity"], L["borrowings"], n)


def _at(vals: List[Optional[float]], k: int) -> Optional[float]:
    return vals[k] if vals and -len(vals) <= k < len(vals) else None


def snapshot_from_page(parsed: dict, symbol: str, consolidated: bool, cash: Optional[float],
                       minority: Optional[float] = None) -> Peer:
    top = {k.lower(): v for k, v in parsed["top_ratios"].items()}
    p = Peer(symbol=symbol, name=parsed["name"], consolidated=consolidated)
    p.price = parse_number(top.get("current price"))
    p.market_cap = parse_number(top.get("market cap"))
    p.pe = parse_number(top.get("stock p/e"))
    bv = parse_number(top.get("book value"))
    p.pb = p.price / bv if p.price and bv and bv > 0 else None
    p.div_yield = parse_number(top.get("dividend yield"))
    pl = parsed["tables"].get("profit-loss")
    bs = parsed["tables"].get("balance-sheet")
    if pl is None or "Sales" not in pl.rows:
        p.notes.append("No Sales row on Screener P&L.")
        return p
    heads = pl.headers
    ttm = len(heads) > 0 and heads[-1].upper() == "TTM"
    col = len(heads) - 1
    annual = [i for i, h in enumerate(heads) if h.upper() != "TTM"]
    sales = pl.rows["Sales"]
    op = pl.rows.get("Operating Profit", [None] * len(heads))
    npf = pl.rows.get("Net Profit", [None] * len(heads))
    s_now, e_now, n_now = sales[col], op[col], npf[col]
    p.basis = "TTM" if ttm else heads[col]
    p.sales = s_now
    if len(annual) >= 4:
        p.sales_growth_3y = _cagr(sales[annual[-4]], sales[annual[-1]], 3)
    if s_now:
        p.ebitda_margin = e_now / s_now if e_now is not None else None
        p.net_margin = n_now / s_now if n_now is not None else None
    # latest balance-sheet column (half-year when reported): the date the subject's current EV uses too
    p.bs_date = bs.headers[-1] if bs is not None and bs.headers else ""
    debt = _at(bs.rows.get("Borrowings", []), -1) if bs is not None else None
    inv = _at(bs.rows.get("Investments", []), -1) if bs is not None else None
    p.borrowings, p.cash, p.investments, p.minority_interest = debt or 0.0, cash, inv or 0.0, minority
    if cash is None:
        p.notes.append("Cash not reported; EV excludes cash.")
    if minority is None:
        p.notes.append("Minority interest not available (Other Liabilities schedule not fetched); EV excludes it.")
    if p.market_cap is not None:
        p.ev = enterprise_value(p.market_cap, p.borrowings, minority or 0.0, cash or 0.0, p.investments)
        if e_now and e_now > 0:
            p.ev_ebitda = p.ev / e_now
    p.history, p.year_end = history_from_tables(pl, bs)
    _returns_from_history(p)
    return p


def _returns_from_history(p: Peer) -> None:
    """ROE and ROCE (percent) for the latest fiscal year of the history, on the same definitions for every company.

    Screener's headline ROE / ROCE use its own method and period, so they are not shown next to the model's ratios."""
    for key in ("roe", "roce"):
        vals = p.history.get(key, {}) if p.history else {}
        latest = list(vals.values())[-1] if vals else None  # history is in fiscal-year order
        setattr(p, key, latest * 100 if latest is not None else None)


def subject_snapshot(fin) -> Peer:
    """The subject company on the same definitions as its peers."""
    L = fin.lines
    t = fin.ttm or {}
    s = t.get("sales") or L["sales"][-1]
    e = t.get("ebitda") or L["ebitda"][-1]
    n = t.get("net_profit") or L["net_profit"][-1]
    p = Peer(symbol=fin.symbol, name=fin.name, consolidated=fin.consolidated, price=fin.price, market_cap=fin.market_cap,
             pe=fin.pe, div_yield=fin.dividend_yield, sales=s,
             basis="TTM" if t.get("sales") else fin.year_labels[-1])
    p.pb = fin.price / fin.book_value if fin.book_value else None
    b = fin.latest_bs or {k: L[k][-1] for k in ("borrowings", "minority_interest", "cash", "investments")}
    p.bs_date = b.get("label", fin.period_labels[-1])
    p.borrowings, p.cash, p.investments, p.minority_interest = (b["borrowings"], b["cash"], b["investments"],
                                                                b["minority_interest"])
    p.ev = enterprise_value(fin.market_cap, p.borrowings, p.minority_interest, p.cash, p.investments)
    p.ev_ebitda = p.ev / e if e and e > 0 else None
    p.ebitda_margin = e / s if s else None
    p.net_margin = n / s if s else None
    if fin.n >= 4:
        p.sales_growth_3y = _cagr(L["sales"][-4], L["sales"][-1], 3)
    p.history = subject_history(fin)
    p.year_end = fin.period_labels[-1][:3].title()
    _returns_from_history(p)
    return p


def backfill_history(ps: PeerSet, client: ScreenerClient) -> int:
    """Add multi-year history to peers cached before it existed, from their cached (or downloadable) pages.

    Returns the number of peers updated. Peers whose page is unavailable keep an empty history."""
    done = 0
    for p in ps.peers:
        if p.history:
            continue
        for cons in ([True, False] if p.consolidated else [False]):
            try:
                html = client.fetch_page(p.symbol, consolidated=cons)
            except EquityAgentError:
                html = None
            if not html:
                continue
            parsed = parse_company_page(html, p.symbol)
            hist, ye = history_from_tables(parsed["tables"].get("profit-loss"), parsed["tables"].get("balance-sheet"))
            if hist and any(hist["ebitda_margin"].values()):
                p.history, p.year_end = hist, ye
                done += 1
                break
    return done


def _cache_path(client: ScreenerClient, symbol: str) -> Path:
    return client.cache_dir / symbol.upper() / "peers" / "peers.json"


def fetch_peer_snapshot(client: ScreenerClient, sym: str, consolidated: bool) -> Optional[Peer]:
    html = client.fetch_page(sym, consolidated=consolidated)
    if html is None and consolidated:
        consolidated = False
        html = client.fetch_page(sym, consolidated=False)
    if html is None:
        return None
    parsed = parse_company_page(html, sym)
    if consolidated and not (parsed["tables"].get("profit-loss") and parsed["tables"]["profit-loss"].has_data("Sales")):
        html = client.fetch_page(sym, consolidated=False)
        if html is None:
            return None
        consolidated = False
        parsed = parse_company_page(html, sym)
    if is_bank_layout(parsed["tables"]):
        return None
    if unsupported_financial(client.classification_path(sym, parsed, consolidated)):
        return None  # insurers and financial holding / investment companies have no comparable EV/EBITDA
    bs = parsed["tables"].get("balance-sheet")

    def latest_item(parent_name: str, item: str, absent: Optional[float]) -> Optional[float]:
        """Value of a balance-sheet schedule item in the latest column; ``absent`` when the schedule loads but
        has no such item (e.g. no minorities), None when the schedule is not available."""
        parent = bs.schedules.get(parent_name) if bs is not None else None
        if not parent:
            return None
        try:
            items = parse_schedule(client.fetch_schedule(sym, consolidated, parsed["company_id"], parent,
                                                         "balance-sheet"))
        except EquityAgentError:
            return None
        it = items.get(item)
        if it is None:
            return absent
        last_head = bs.headers[-1]
        v = (it.amounts or {}).get(last_head) if it.amounts else None
        v = it.values.get(last_head) if v is None else v
        return absent if v is None else v

    cash = latest_item("Other Assets", "Cash Equivalents", None)
    minority = latest_item("Other Liabilities", "Non controlling int", 0.0)
    return snapshot_from_page(parsed, sym, consolidated, cash, minority)


def embedded_peer_table(page_html: str) -> Optional[str]:
    """The peer table Screener now renders inside the company page (``#peers-table-placeholder``), or None."""
    node = BeautifulSoup(page_html, "html.parser").find(id="peers-table-placeholder")
    return str(node) if node is not None and node.find("table") is not None else None


def peer_table_html(client: ScreenerClient, raw) -> Optional[str]:
    """HTML of Screener's peer table for a company.

    Until late 2026 the page loaded it from ``/api/company/{warehouse_id}/peers/``; that endpoint now answers 405
    and the table is part of the company page. The page (already cached by the company fetch) is read first and
    the old endpoint is the fallback."""
    try:
        page = client.fetch_page(raw.symbol, consolidated=raw.consolidated)
    except EquityAgentError:
        page = None
    table = embedded_peer_table(page) if page else None
    if table is not None:
        return table
    if not raw.warehouse_id:
        return None
    resp = client._http_get(f"{BASE_URL}/api/company/{raw.warehouse_id}/peers/")
    return resp.text if resp.status_code == 200 else None


def get_peers(client: ScreenerClient, raw, cfg: dict, symbols: Optional[List[str]] = None,
              reason: str = "") -> Optional[PeerSet]:
    """Peer snapshot for ``raw`` (a RawCompany). Returns None when nothing is available."""
    path = _cache_path(client, raw.symbol)
    wanted = [s.upper() for s in symbols] if symbols else None
    if client._fresh(path):
        ps = PeerSet.from_dict(json.loads(path.read_text(encoding="utf-8")))
        if wanted is None or [p.symbol for p in ps.peers] == wanted:
            if not ps.has_history and ps.peers:
                # snapshot cached before multi-year history existed: rebuild it from the peers' pages
                if backfill_history(ps, client) and not client.offline:
                    path.write_text(json.dumps(ps.to_dict(), indent=1, ensure_ascii=False), encoding="utf-8")
            for p in ps.peers:  # caches written before this rule hold Screener's headline ROE / ROCE
                _returns_from_history(p)
            return ps
    if client.offline:
        return None
    max_n = int(cfg.get("max_peers", 6))
    warnings: List[str] = []
    if wanted:
        rows = [{"symbol": s, "name": s, "consolidated": True} for s in wanted]
        source = f"Analyst-selected peers: {reason}" if reason else "Analyst-selected peers"
    else:
        table_html = peer_table_html(client, raw)
        if table_html is None:
            return None
        rows = [r for r in parse_peer_table(table_html) if r["symbol"] != raw.symbol.upper()][:max_n]
        source = "Screener.in peer table (same industry, by market cap)"
    peers: List[Peer] = []
    for r in rows:
        try:
            p = fetch_peer_snapshot(client, r["symbol"], r["consolidated"])
        except EquityAgentError as exc:
            warnings.append(f"Peer {r['symbol']} skipped ({exc.__class__.__name__}).")
            continue
        if p is None:
            warnings.append(f"Peer {r['symbol']} skipped (no usable Screener page, a bank layout or an unsupported financial company).")
            continue
        peers.append(p)
    ps = PeerSet(subject=raw.symbol, peers=peers, source=source, fetched_at=time.strftime("%Y-%m-%d %H:%M"),
                 warnings=warnings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ps.to_dict(), indent=1, ensure_ascii=False), encoding="utf-8")
    return ps
