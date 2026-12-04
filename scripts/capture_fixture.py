"""Save live Screener.in / yfinance responses for offline tests.

Usage:
    python scripts/capture_fixture.py TATATECH ASIANPAINT HDFCBANK      # pages + schedules + market + peers
    python scripts/capture_fixture.py --market-peers-only TATATECH ASIANPAINT
    python scripts/capture_fixture.py --lenders HDFCBANK SBIN AUBANK LICHSGFIN BAJFINANCE

``--lenders`` saves banks and NBFCs into tests/fixtures/lenders/<SYMBOL>/...: the consolidated and the standalone
page with their profit-and-loss and balance-sheet schedules (bank groups are valued on standalone figures), the
yfinance market data and the compact peer price-to-book / ROE snapshot (``peers/lender_peers.json``). Pages are
saved with the leading whitespace of each line removed (about half the size); the capture checks that the
stripped page parses to exactly the same tables, ratios and documents as the page Screener sent.

Writes into tests/fixtures/screener/<SYMBOL>/..., the same layout as the runtime
cache, so tests can use ``ScreenerClient(cache_dir=..., offline=True)``. Peer
company pages are cached in ./cache; only the compact peer snapshot
(``<SYMBOL>/peers/peers.json``) goes into the fixtures.
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from equity_agent.config import load_market_config  # noqa: E402
from equity_agent.errors import BankNotSupported  # noqa: E402
from equity_agent.market_data import download_market_data  # noqa: E402
from equity_agent.peers import get_peers  # noqa: E402
from equity_agent.screener_client import ScreenerClient  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "screener"
LENDER_FIXTURES = ROOT / "tests" / "fixtures" / "lenders"


def compact_page(path: Path, symbol: str) -> int:
    """Strip the indentation and blank lines of a saved page; refuse when the parsed content would change.
    Returns the bytes saved."""
    import re

    from equity_agent.screener_client import parse_company_page

    html = path.read_text(encoding="utf-8")
    small = re.sub(r"\n{2,}", "\n", re.sub(r"\n[ \t]+", "\n", html))
    if parse_company_page(small, symbol) != parse_company_page(html, symbol):
        raise SystemExit(f"{symbol}: compacting {path} would change the parsed page; not saved.")
    stamp = path.stat()
    path.write_text(small, encoding="utf-8")
    import os

    os.utime(path, (stamp.st_atime, stamp.st_mtime))  # the page's fetch time is the price timestamp
    return len(html.encode("utf-8")) - len(small.encode("utf-8"))


def capture_lenders(symbols, cfg) -> int:
    """Both views, schedules, market data and the peer snapshot of each lender. Returns the number that failed."""
    from equity_agent.bank.data import fetch_lender
    from equity_agent.bank.peers import get_lender_peers
    from equity_agent.errors import EquityAgentError

    fx = ScreenerClient(cache_dir=LENDER_FIXTURES, refresh=True, ttl_seconds=0)
    live = ScreenerClient(cache_dir=ROOT / "cache")
    failed = 0
    for sym in symbols:
        try:
            lr = fetch_lender(fx, sym)
        except EquityAgentError as exc:
            failed += 1
            print(f"{sym}: CAPTURE FAILED ({exc.__class__.__name__}): {exc}")
            continue
        saved = 0
        for view in ("consolidated", "standalone"):
            page = LENDER_FIXTURES / lr.primary.symbol / view / "page.html"
            if page.exists():
                saved += compact_page(page, lr.primary.symbol)
        md = download_market_data(lr.primary.symbol, cfg)
        mpath = LENDER_FIXTURES / lr.primary.symbol / "market" / "yfinance.json"
        mpath.parent.mkdir(parents=True, exist_ok=True)
        mpath.write_text(json.dumps(md.to_dict(), indent=1), encoding="utf-8")
        live_peer = ROOT / "cache" / lr.primary.symbol / "peers" / "lender_peers.json"
        if live_peer.exists():
            live_peer.unlink()
        live.fetch_page(lr.primary.symbol, consolidated=lr.primary.consolidated)  # the peer table is on the page
        ps = get_lender_peers(live, lr.primary, cfg)
        if ps is not None:
            dst = LENDER_FIXTURES / lr.primary.symbol / "peers" / "lender_peers.json"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(live_peer, dst)
        print(f"{sym}: {lr.primary.name}; {lr.kind} ({lr.classification.basis}); views: "
              f"{'consolidated' if lr.primary.consolidated else 'standalone'}"
              f"{' + ' + ('consolidated' if lr.other.consolidated else 'standalone') if lr.other else ''}; "
              f"{len(md.price_close)} daily prices; {len(ps.peers) if ps else 0} peers; "
              f"pages {saved / 1024:,.0f} KB smaller; warnings: {lr.warnings + md.warnings or '-'}")
    return failed


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("symbols", nargs="*", default=["TATATECH", "ASIANPAINT", "HDFCBANK"])
    ap.add_argument("--market-peers-only", action="store_true", help="Keep saved pages; refresh market data and peers")
    ap.add_argument("--lenders", action="store_true",
                    help="Banks and NBFCs: both views, schedules, market data and peer P/B into tests/fixtures/lenders")
    a = ap.parse_args(argv)
    cfg = load_market_config()
    if a.lenders:
        return capture_lenders(a.symbols, cfg)
    fx = ScreenerClient(cache_dir=FIXTURES, refresh=not a.market_peers_only, ttl_seconds=None if a.market_peers_only else 0)
    live = ScreenerClient(cache_dir=ROOT / "cache")
    for sym in a.symbols:
        try:
            raw = fx.fetch_company(sym)
        except BankNotSupported as exc:
            print(f"{sym}: saved page (bank) -> {exc}")
            continue
        if raw.logo_url and not a.market_peers_only:
            fx.fetch_binary(raw.symbol, "screener_logo", raw.logo_url)
        md = download_market_data(raw.symbol, cfg)
        mpath = FIXTURES / raw.symbol / "market" / "yfinance.json"
        mpath.parent.mkdir(parents=True, exist_ok=True)
        mpath.write_text(json.dumps(md.to_dict(), indent=1), encoding="utf-8")
        live_peer = ROOT / "cache" / raw.symbol / "peers" / "peers.json"
        if live_peer.exists():
            live_peer.unlink()
        ps = get_peers(live, raw, cfg)
        if ps is not None:
            dst = FIXTURES / raw.symbol / "peers" / "peers.json"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(live_peer, dst)
        print(f"{sym}: {raw.name}; {len(md.price_close)} daily prices; "
              f"{len(ps.peers) if ps else 0} peers ({', '.join(p.symbol for p in ps.peers) if ps else '-'})")


if __name__ == "__main__":
    sys.exit(main() or 0)
