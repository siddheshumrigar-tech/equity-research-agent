"""Record the headline valuation results for the offline test fixtures.

Usage:
    python scripts/snapshot_results.py                 # writes tests/fixtures/baseline_snapshot.json
    python scripts/snapshot_results.py --out other.json

Runs TATATECH, ASIANPAINT, TCS and RELIANCE from ``tests/fixtures/screener`` offline, without analyst inputs. The
file is the "before" record for the v2 before/after table; tests do not assert against it.
"""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("EQUITY_AGENT_NO_HISTORY", "1")

from equity_agent.pipeline import analyse  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "screener"
SYMBOLS = ("TATATECH", "ASIANPAINT", "TCS", "RELIANCE")


def _r(x, d=2):
    return round(x, d) if isinstance(x, (int, float)) else x


def snapshot(symbol: str) -> dict:
    res = analyse(symbol, cache_dir=FIXTURES, offline=True)
    v = res.valuation
    return {
        "price": _r(res.fin.price),
        "target_price": _r(v.target_price),
        "upside": _r(v.upside, 4),
        "rating": v.rating,
        "dcf_value": _r(v.dcf_value),
        "dcf_value_12m": _r(v.dcf_value_12m),
        "pe_value": _r(v.pe_value),
        "ev_ebitda_value": _r(v.ev_ebitda_value),
        "tv_share_of_ev": _r(v.tv_share, 4),
        "flags": [fl.code for fl in res.flags],
    }


def _commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "tests" / "fixtures" / "baseline_snapshot.json"))
    a = ap.parse_args(argv)
    data = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "commit": _commit(),
        "note": "Offline fixtures, no analyst inputs. Before record for the v2 before/after table; not a test.",
        "results": {sym: snapshot(sym) for sym in SYMBOLS},
    }
    out = Path(a.out)
    out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    for sym, r in data["results"].items():
        print(f"{sym}: target {r['target_price']} {r['rating']} dcf {r['dcf_value']} pe {r['pe_value']} "
              f"ev/ebitda {r['ev_ebitda_value']} tv {r['tv_share_of_ev']} flags {','.join(r['flags']) or '-'}")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
