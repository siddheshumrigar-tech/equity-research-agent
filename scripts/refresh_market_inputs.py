"""Refresh the 10-year G-sec yield in config/market.json. Shows old vs new; writes only with --write.

    python scripts/refresh_market_inputs.py              # dry run: fetch, show old vs new, change nothing
    python scripts/refresh_market_inputs.py --write      # update gsec_10y_yield, risk_free_rate, sources, as_of

Never run by a report. After --write every valuation moves with the risk-free rate, and the stored test snapshots
(tests/fixtures/*_snapshot.json) no longer match: re-create them with scripts/snapshot_results.py in the same
change. Exit codes: 0 ok, 4 the source could not be read or the change was refused, 5 network failure.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from equity_agent.config import CONFIG_PATH  # noqa: E402
from equity_agent.errors import EquityAgentError  # noqa: E402
from equity_agent.market_refresh import refresh  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", default=str(CONFIG_PATH), help="market.json to read and (with --write) update")
    ap.add_argument("--write", action="store_true", help="update the file (default: show the change only)")
    ap.add_argument("--force", action="store_true", help="accept a move of more than 1.5 points")
    args = ap.parse_args(argv)
    try:
        prop = refresh(args.config, write=args.write, force=args.force)
    except EquityAgentError as exc:
        print(f"ERROR ({exc.__class__.__name__}): {exc}", file=sys.stderr)
        return exc.exit_code
    print(f"Source: {prop.quote.source} ({prop.quote.url})")
    print(prop.table())
    for n in prop.notes:
        print(f"note: {n}")
    if prop.blocked:
        print(f"note: {prop.blocked}")
    if not prop.changed:
        print("No change.")
    elif args.write:
        print(f"Updated {args.config}. Re-create the test snapshots if this is the repository config.")
    else:
        print("Dry run: nothing written. Repeat with --write to update the file.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
