"""Peer price-to-book and ROE for a lender, from Screener's peer table.

Used only as a cross-check of the price-to-book leg (information and a flag, never a valuation leg). For each
peer the public company page gives the price, the book value per share (P/B = price / book value) and the
return on equity of the last fiscal year on one definition: net profit / average (equity capital + reserves).
The compact snapshot is cached as ``<cache>/<SYMBOL>/peers/lender_peers.json``.
"""
from __future__ import annotations

import json
import statistics
import time
from dataclasses import asdict, dataclass, field
from typing import List, Optional

from ..errors import EquityAgentError
from ..peers import parse_peer_table, peer_table_html
from ..screener_client import ScreenerClient, is_bank_layout, parse_company_page, parse_number, unsupported_financial

PB_RANGE = (0.0, 25.0)


@dataclass
class LenderPeer:
    symbol: str
    name: str
    consolidated: bool
    price: Optional[float] = None
    market_cap: Optional[float] = None
    book_value: Optional[float] = None  # Rs per share (Screener headline)
    pb: Optional[float] = None
    pe: Optional[float] = None
    roe: Optional[float] = None  # fraction, last fiscal year, net profit / average equity
    roe_year: str = ""
    industry: str = ""
    notes: List[str] = field(default_factory=list)


@dataclass
class LenderPeerSet:
    subject: str
    peers: List[LenderPeer]
    source: str
    fetched_at: str
    warnings: List[str] = field(default_factory=list)

    def usable(self) -> List[LenderPeer]:
        """Peers with a price-to-book inside 0x-25x and a positive ROE."""
        lo, hi = PB_RANGE
        return [p for p in self.peers if p.pb is not None and lo < p.pb < hi and p.roe is not None and p.roe > 0]

    def median(self, metric: str) -> Optional[float]:
        vals = [getattr(p, metric) for p in self.usable()]
        return statistics.median(vals) if len(vals) >= 2 else None

    def to_dict(self) -> dict:
        return {"subject": self.subject, "source": self.source, "fetched_at": self.fetched_at,
                "warnings": list(self.warnings), "peers": [asdict(p) for p in self.peers]}

    @classmethod
    def from_dict(cls, d: dict) -> "LenderPeerSet":
        return cls(subject=d["subject"], peers=[LenderPeer(**p) for p in d.get("peers", [])],
                   source=d.get("source", ""), fetched_at=d.get("fetched_at", ""),
                   warnings=list(d.get("warnings", [])))


def peer_from_page(parsed: dict, symbol: str, consolidated: bool) -> LenderPeer:
    top = {k.lower(): v for k, v in parsed["top_ratios"].items()}
    p = LenderPeer(symbol=symbol, name=parsed["name"], consolidated=consolidated,
                   industry=(parsed["sector_path"] or [""])[-1])
    p.price = parse_number(top.get("current price"))
    p.market_cap = parse_number(top.get("market cap"))
    p.book_value = parse_number(top.get("book value"))
    p.pe = parse_number(top.get("stock p/e"))
    if p.price and p.book_value and p.book_value > 0:
        p.pb = p.price / p.book_value
    pl, bs = parsed["tables"].get("profit-loss"), parsed["tables"].get("balance-sheet")
    if pl is None or bs is None or "Net Profit" not in pl.rows:
        p.notes.append("No annual profit or balance sheet on Screener; ROE not computed.")
        return p
    bs_pos = {h: i for i, h in enumerate(bs.headers)}
    annual = [(i, h) for i, h in enumerate(pl.headers) if h.upper() != "TTM" and h in bs_pos]
    if len(annual) < 2:
        p.notes.append("Fewer than two annual years; ROE not computed.")
        return p
    (_, h0), (i1, h1) = annual[-2], annual[-1]
    eq = lambda h: sum((bs.rows.get(r) or [None] * len(bs.headers))[bs_pos[h]] or 0.0
                       for r in ("Equity Capital", "Reserves"))
    avg, npf = (eq(h0) + eq(h1)) / 2, pl.rows["Net Profit"][i1]
    if avg > 0 and npf is not None:
        p.roe, p.roe_year = npf / avg, h1
    return p


def fetch_lender_peer(client: ScreenerClient, sym: str, consolidated: bool) -> Optional[LenderPeer]:
    for cons in ([True, False] if consolidated else [False]):
        html = client.fetch_page(sym, consolidated=cons)
        if html is None:
            continue
        parsed = parse_company_page(html, sym)
        pl = parsed["tables"].get("profit-loss")
        if pl is None or not pl.has_data("Revenue"):
            continue
        if not is_bank_layout(parsed["tables"]):
            return None
        if unsupported_financial(client.classification_path(sym, parsed, cons)):
            return None
        return peer_from_page(parsed, sym, cons)
    return None


def get_lender_peers(client: ScreenerClient, raw, cfg: dict) -> Optional[LenderPeerSet]:
    """Peer snapshot for a lender (``raw``: its modelled ``RawCompany``). None when nothing is available (offline
    without a cached snapshot, or Screener shows no peer table)."""
    path = client.cache_dir / raw.symbol.upper() / "peers" / "lender_peers.json"
    if client._fresh(path):
        return LenderPeerSet.from_dict(json.loads(path.read_text(encoding="utf-8")))
    if client.offline:
        return None
    table = peer_table_html(client, raw)
    if table is None:
        return None
    rows = [r for r in parse_peer_table(table) if r["symbol"] != raw.symbol.upper()][: int(cfg.get("max_peers", 6))]
    peers, warnings = [], []
    for r in rows:
        try:
            p = fetch_lender_peer(client, r["symbol"], r["consolidated"])
        except EquityAgentError as exc:
            warnings.append(f"Peer {r['symbol']} skipped ({exc.__class__.__name__}).")
            continue
        if p is None:
            warnings.append(f"Peer {r['symbol']} skipped (no lender page on Screener, or an insurer / holding "
                            "company).")
            continue
        peers.append(p)
    ps = LenderPeerSet(subject=raw.symbol, peers=peers, fetched_at=time.strftime("%Y-%m-%d %H:%M"),
                       source="Screener.in peer table (same industry, by market cap)", warnings=warnings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ps.to_dict(), indent=1, ensure_ascii=False), encoding="utf-8")
    return ps
