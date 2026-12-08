"""Layout canary: fetch live industrial and lender tickers from Screener.in and check every table and row the
parsers depend on.

    python scripts/canary.py                      # TCS, RELIANCE, HDFCBANK and BAJFINANCE
    python scripts/canary.py MARUTI ASIANPAINT    # specific NSE tickers (industrial or lender)
    python scripts/canary.py --lenders            # lender canary tickers only (HDFCBANK, BAJFINANCE)
    python scripts/canary.py --strict             # optional rows count as failures too

Run it daily (cron), or before a batch: a Screener layout change is then found here, with a message naming the
table and the row that moved, and not half-way through a watchlist. It needs the network (about 8-12 requests per
ticker, one per second) and is NOT part of the test suite; the checks themselves (equity_agent/layout_check.py)
are tested offline against the fixtures. Fresh pages go to a temporary folder: the report cache is not touched.

Exit codes: 0 every check passed, 1 a table, row or element the parser needs is missing, 5 network failure.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from equity_agent.errors import EquityAgentError, NetworkError  # noqa: E402
from equity_agent.layout_check import ERROR, check_live, errors  # noqa: E402
from equity_agent.screener_client import ScreenerClient  # noqa: E402

INDUSTRIAL_TICKERS = ("TCS", "RELIANCE")  # a services company and a goods company with every schedule
LENDER_TICKERS = ("HDFCBANK", "BAJFINANCE")  # a private bank (0% promoters) and an NBFC (no Deposits row)
DEFAULT_TICKERS = INDUSTRIAL_TICKERS + LENDER_TICKERS


def run(tickers, client, strict: bool = False, out=print) -> int:
    """Check each ticker; print one line per problem; return the exit code."""
    failed = network = 0
    for sym in tickers:
        try:
            problems = check_live(sym, client)
        except NetworkError as exc:
            network += 1
            out(f"{sym}: NETWORK FAILURE: {exc}")
            continue
        except EquityAgentError as exc:
            failed += 1
            out(f"{sym}: ERROR ({exc.__class__.__name__}): {exc}")
            continue
        bad = errors(problems, strict)
        for p in problems:
            out(str(p))
        n_warn = sum(p.level != ERROR for p in problems)
        if bad:
            failed += 1
            out(f"{sym}: FAILED: {len(bad)} problem(s); first: {bad[0].message}")
        else:
            out(f"{sym}: ok (every table and row the parser needs is present"
                + (f"; {n_warn} optional item(s) missing" if n_warn else "") + ")")
    if failed:
        return 1
    return 5 if network else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("tickers", nargs="*", help="NSE symbols to check (default: " + " ".join(DEFAULT_TICKERS) + ")")
    ap.add_argument("--lenders", action="store_true", help="check the default lender tickers only ("
                    + " ".join(LENDER_TICKERS) + ")")
    ap.add_argument("--strict", action="store_true", help="optional rows count as failures")
    ap.add_argument("--cache-dir", help="check the pages cached here, offline (default: fetch live)")
    args = ap.parse_args(argv)
    chosen = args.tickers if args.tickers else (list(LENDER_TICKERS) if args.lenders else list(DEFAULT_TICKERS))
    tickers = [t.strip().upper() for t in chosen if t.strip()]
    if args.cache_dir:
        return run(tickers, ScreenerClient(cache_dir=args.cache_dir, offline=True), args.strict)
    with tempfile.TemporaryDirectory(prefix="equity-agent-canary-") as tmp:
        return run(tickers, ScreenerClient(cache_dir=tmp, refresh=True), args.strict)


if __name__ == "__main__":
    sys.exit(main())
