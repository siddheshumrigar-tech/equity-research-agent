"""Coverage mode: run a list of tickers one after another and record the outcome in ``coverage.json``.

    equity-agent --tickers TCS,TATATECH,ASIANPAINT
    equity-agent --watchlist watchlist.txt          (one symbol per line; '#' starts a comment)

Rules:

* **Drafts only.** An unattended batch cannot write a narrative, so every report it produces is a draft
  (``report_stage`` in coverage.json). A final report still needs the host agent's narrative and ``--render``.
* **Sequential.** Screener is rate-limited to about one request per second per process; tickers run in turn.
* **One failed ticker never stops the run.** Each ticker ends as ``ok``, ``rejected`` (a clean, repeatable answer:
  exit 2 symbol not found, exit 3 company type not supported) or ``failed`` (anything else).
* **Resumable.** coverage.json is rewritten after every ticker. A re-run skips tickers whose ``ok`` or
  ``rejected`` result is younger than ``fresh_seconds`` (default 24 h, the cache lifetime) and whose summary is
  still on disk; ``refresh`` runs everything again with fresh data. Failed tickers always run again.
* **Network failures** (exit 5) are retried inside the HTTP client (``retry.py``) and, once, at ticker level
  at the end of the run after a pause.
* **Exit code**: 0 when every ticker ended ``ok`` or ``rejected``; 5 when the only failures are network
  failures (a results-day check that could not reach Screener included); 1 otherwise.

The runner is injected (``run_ticker(symbol, refresh) -> exit code``; the CLI passes its own single-ticker run, so
outputs and exit codes are exactly the CLI's), as are sleeping and the clock, so tests run offline and never wait.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional

SCHEMA = 1
COVERAGE_FILE = "coverage.json"
OK, REJECTED, FAILED = "ok", "rejected", "failed"
REJECTION_CODES = (2, 3)  # symbol not found; company type not supported (insurers, holding companies)
NETWORK_CODE = 5
FRESH_SECONDS = 24 * 3600
NETWORK_RETRY_WAIT = 30.0  # seconds before the end-of-run retry of tickers that failed on the network
EXIT_NAMES = {0: "ok", 1: "engine_error", 2: "symbol_not_found", 3: "company_type_not_supported",
              4: "data_validation_failed", 5: "network_failure", 6: "inputs_invalid"}
DRAFT_NOTE = ("An unattended batch produces DRAFT reports only. A final report needs the host agent's narrative: "
              "write <SYMBOL>_narrative.json from the research pack and run --ticker <SYMBOL> --render.")
EXIT_RULE = ("0 when every ticker ended 'ok' or 'rejected' (exit 2 symbol not found, exit 3 company type not "
             "supported); 5 when the only failures are network failures (including a --refresh-if-new-results "
             "check that could not reach Screener); 1 otherwise.")
_sleep = time.sleep  # module-level so a test can replace it for runs started through the CLI
_SYMBOL = re.compile(r"[A-Z0-9&\-_.]{1,20}")


# --------------------------------------------------------------------------- #
# the list
# --------------------------------------------------------------------------- #
def normalise_symbol(text) -> str:
    sym = str(text or "").strip().upper()
    for suffix in (".NS", ".BO"):
        if sym.endswith(suffix):
            sym = sym[: -len(suffix)]
    return sym


def valid_symbol(sym: str) -> bool:
    return bool(_SYMBOL.fullmatch(sym or "")) and not set(sym) <= set(".")


def dedupe(symbols) -> List[str]:
    seen, out = set(), []
    for s in symbols:
        s = normalise_symbol(s)
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def parse_tickers(text) -> List[str]:
    """'TCS, tatatech.NS;MARUTI' -> ['TCS', 'TATATECH', 'MARUTI'] (comma, semicolon or space separated)."""
    return dedupe(re.split(r"[,;\s]+", str(text or "")))


def read_watchlist(path) -> List[str]:
    """Symbols from a watchlist file: one per line (several separated by commas or spaces also work), blank
    lines ignored, '#' starts a comment (whole line or after the symbol)."""
    out: List[str] = []
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        out += re.split(r"[,;\s]+", line.split("#", 1)[0])
    return dedupe(out)


# --------------------------------------------------------------------------- #
# coverage.json
# --------------------------------------------------------------------------- #
def coverage_path(output_dir) -> Path:
    return Path(output_dir) / COVERAGE_FILE


def load_coverage(output_dir) -> Optional[dict]:
    try:
        data = json.loads(coverage_path(output_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("tickers"), list) else None


def save_coverage(output_dir, cov: dict) -> Path:
    path = coverage_path(output_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cov, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return path


def read_summary(output_dir, symbol: str) -> Optional[dict]:
    try:
        data = json.loads((Path(output_dir) / f"{symbol}_summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def status_for(exit_code: int) -> str:
    return OK if exit_code == 0 else REJECTED if exit_code in REJECTION_CODES else FAILED


def _name(path) -> Optional[str]:
    return Path(path).name if isinstance(path, str) and path else None


def entry_from_outputs(output_dir, symbol: str, exit_code: int, started: datetime, finished: datetime,
                       attempts: int = 1, log_tail: str = "") -> dict:
    """The coverage.json record of one ticker, read from the summary the run wrote."""
    summ = read_summary(output_dir, symbol) or {}
    entry = {
        "symbol": symbol, "status": status_for(exit_code), "exit_code": exit_code,
        "exit_name": EXIT_NAMES.get(exit_code, "engine_error"), "error_type": None, "message": None,
        "name": None, "sector": None, "industry": None, "report_stage": None, "rating": None, "target": None,
        "price": None, "price_date": None, "upside": None, "expected_total_return": None,
        "flags": {"model": [], "company": []}, "high_flags": [], "latest_quarter": None, "files": {},
        "started_at": started.isoformat(timespec="seconds"), "finished_at": finished.isoformat(timespec="seconds"),
        "finished_ts": round(finished.timestamp(), 3),
        "duration_s": round((finished - started).total_seconds(), 2), "attempts": attempts, "reused": False,
        "skip_reason": None,
    }
    if exit_code == 0 and summ.get("status") == "ok":
        v = summ.get("valuation") or {}
        flags = summ.get("flags") or []
        by = summ.get("flags_by_category") or {}
        files = {k: _name(p) for k, p in (summ.get("files") or {}).items() if _name(p)}
        files["summary"] = f"{symbol}_summary.json"
        entry.update({
            "name": summ.get("name"), "sector": summ.get("sector"), "industry": summ.get("industry"),
            "report_stage": summ.get("report_stage"), "rating": v.get("rating"), "target": v.get("target_price"),
            "price": summ.get("price"), "price_date": summ.get("price_date"), "upside": v.get("upside"),
            "expected_total_return": v.get("expected_total_return"),
            "flags": {"model": list(by.get("model") or []), "company": list(by.get("company") or [])},
            "high_flags": [f.get("code") for f in flags if isinstance(f, dict) and f.get("severity") == "high"],
            "latest_quarter": summ.get("latest_quarter"), "files": files,
        })
    elif exit_code == 0:  # the run said ok but left no readable summary: not a result
        entry.update({"status": FAILED, "exit_code": 1, "exit_name": EXIT_NAMES[1], "error_type": "MissingSummary",
                      "message": f"The run exited 0 but {symbol}_summary.json is missing or unreadable."})
    else:
        if summ.get("status") == "error" and summ.get("exit_code") == exit_code:
            entry["error_type"], entry["message"] = summ.get("error_type") or "Error", summ.get("message")
            entry["files"] = {"summary": f"{symbol}_summary.json"}
        else:
            entry["error_type"] = "Error"
            entry["message"] = (log_tail or "").strip()[-600:] or f"The run exited with code {exit_code}."
    return entry


def batch_exit_code(entries: List[dict]) -> int:
    """See ``EXIT_RULE``. A new-results check that could not reach Screener counts as a network failure: the
    earlier result is kept, but the run did not do what was asked."""
    failed = [e for e in entries if e.get("status") == FAILED]
    unchecked = [e for e in entries if (e.get("new_results") or {}).get("error")]
    if not failed and not unchecked:
        return 0
    return NETWORK_CODE if all(e.get("exit_code") == NETWORK_CODE for e in failed) else 1


def is_fresh(entry: Optional[dict], output_dir, fresh_seconds: float, now_ts: float) -> bool:
    """A finished result young enough to reuse: 'ok' with its summary still on disk, or 'rejected'."""
    if not entry or entry.get("status") not in (OK, REJECTED) or entry.get("finished_ts") is None:
        return False
    if fresh_seconds <= 0 or now_ts - float(entry["finished_ts"]) > fresh_seconds:
        return False
    if entry["status"] == OK:
        summ = read_summary(output_dir, entry["symbol"])
        return bool(summ and summ.get("status") == "ok")
    return True


def _counts(entries: List[dict]) -> dict:
    return {"total": len(entries), OK: sum(e["status"] == OK for e in entries),
            REJECTED: sum(e["status"] == REJECTED for e in entries),
            FAILED: sum(e["status"] == FAILED for e in entries),
            "reused": sum(bool(e.get("reused")) for e in entries),
            "pending": sum(e["status"] == "pending" for e in entries)}


def _line(i: int, n: int, e: dict) -> str:
    head = f"[{i}/{n}] {e['symbol']}: "
    if e["status"] == OK:
        etr = e.get("expected_total_return")
        body = (f"{e.get('rating')} target {e.get('target'):,.2f} (expected return {etr:+.1%})"
                if isinstance(e.get("target"), (int, float)) and isinstance(etr, (int, float)) else "ok")
        return head + body + (f" [reused: {e['skip_reason']}]" if e.get("reused") else f" in {e['duration_s']:.0f}s")
    return head + f"{e['status']} (exit {e['exit_code']}, {e.get('error_type')}): {str(e.get('message') or '')[:200]}"


# --------------------------------------------------------------------------- #
# the run
# --------------------------------------------------------------------------- #
def run_batch(symbols: List[str], output_dir, run_ticker: Callable[[str, bool], int], *, refresh: bool = False,
              fresh_seconds: float = FRESH_SECONDS, offline: bool = False, retry_network: bool = True,
              network_retry_wait: Optional[float] = None, sleep: Optional[Callable[[float], None]] = None,
              now: Callable[[], datetime] = datetime.now, log: Optional[Callable[[str], None]] = None,
              new_results: Optional[Callable[[str], dict]] = None,
              after_refresh: Optional[Callable[[str, dict, dict], Optional[dict]]] = None,
              options: Optional[dict] = None) -> dict:
    """Run ``symbols`` in order and return the coverage dict (also written to ``<output_dir>/coverage.json``).

    ``run_ticker(symbol, refresh)`` runs one draft and returns the CLI exit code; it must write
    ``<SYMBOL>_summary.json`` (the CLI does, on success and on failure).

    ``new_results(symbol)`` (results-day refresh) is asked for tickers that already have an ``ok`` result: it
    returns ``{"new": bool, ...}``; with ``new`` true the ticker runs with fresh data and
    ``after_refresh(symbol, check, entry)`` may return what to store under ``what_changed``; otherwise the earlier
    result is kept. Without ``new_results`` the freshness rule above decides.
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    log = log or (lambda msg: print(msg, file=sys.stderr))
    sleep = sleep or _sleep
    network_retry_wait = NETWORK_RETRY_WAIT if network_retry_wait is None else float(network_retry_wait)
    symbols = dedupe(symbols)
    previous = {e.get("symbol"): e for e in (load_coverage(out) or {}).get("tickers", []) if isinstance(e, dict)}
    started = now()
    entries: Dict[str, dict] = {s: {"symbol": s, "status": "pending"} for s in symbols}
    cov = {"schema": SCHEMA, "report_stage": "draft", "note": DRAFT_NOTE, "exit_code_rule": EXIT_RULE,
           "started_at": started.isoformat(timespec="seconds"), "finished_at": None, "complete": False,
           "exit_code": None, "options": dict(options or {}, refresh=bool(refresh), offline=bool(offline),
                                               fresh_hours=round(fresh_seconds / 3600.0, 2)),
           "counts": {}, "ranking": [], "tickers": [], "files": {"coverage": COVERAGE_FILE}}

    def flush(done: bool = False) -> None:
        rows = [entries[s] for s in symbols]
        cov["tickers"] = rows
        cov["counts"] = _counts(rows)
        ranked = [e for e in rows if e["status"] == OK and isinstance(e.get("expected_total_return"), (int, float))]
        cov["ranking"] = [e["symbol"] for e in sorted(ranked, key=lambda e: -e["expected_total_return"])]
        if done:
            cov["complete"] = True
            cov["finished_at"] = now().isoformat(timespec="seconds")
            cov["exit_code"] = batch_exit_code(rows)
        save_coverage(out, cov)

    def run_one(sym: str, fresh_data: bool, attempts: int = 1) -> dict:
        t0 = now()
        tail = ""
        if not valid_symbol(sym):  # never reaches the engine: the symbol becomes a file name
            return dict(entry_from_outputs(out, "", 2, t0, now(), attempts), symbol=sym, error_type="SymbolNotFound",
                        message=f"'{sym}' is not a valid NSE/BSE symbol.", files={})
        try:
            code = int(run_ticker(sym, fresh_data))
        except Exception as exc:  # the runner itself broke; the batch goes on
            code, tail = 1, f"{exc.__class__.__name__}: {exc}"
        return entry_from_outputs(out, sym, code, t0, now(), attempts, tail)

    def reuse(sym: str, reason: str) -> dict:
        prev = previous.get(sym) or {}
        if prev.get("status") == REJECTED:
            return dict(prev, reused=True, skip_reason=reason)
        ts = datetime.fromtimestamp(prev["finished_ts"]) if prev.get("finished_ts") else now()
        e = entry_from_outputs(out, sym, 0, ts, ts, prev.get("attempts") or 1)
        e.update({"started_at": prev.get("started_at") or e["started_at"], "duration_s": prev.get("duration_s"),
                  "reused": True, "skip_reason": reason})
        if prev.get("what_changed"):
            e["what_changed"] = prev["what_changed"]
        return e

    flush()
    n = len(symbols)
    for i, sym in enumerate(symbols, 1):
        prev = previous.get(sym)
        check = None
        has_ok = bool(prev and prev.get("status") == OK and (read_summary(out, sym) or {}).get("status") == "ok")
        if refresh:
            entry = run_one(sym, True)
        elif new_results is not None and has_ok:
            try:
                check = new_results(sym) or {}
            except Exception as exc:  # a broken check must not stop the batch; keep the earlier result
                check = {"new": False, "error": True,
                         "reason": f"new-results check failed: {exc.__class__.__name__}: {exc}"}
            if check.get("new"):
                entry = run_one(sym, True)
                entry["new_results"] = check
                if entry["status"] == OK and after_refresh is not None:
                    try:
                        entry["what_changed"] = after_refresh(sym, check, entry)
                    except Exception as exc:
                        entry["what_changed"] = {"error": f"{exc.__class__.__name__}: {exc}"}
            else:
                entry = reuse(sym, check.get("reason") or "no new results on Screener")
                entry["new_results"] = check
        elif is_fresh(prev, out, fresh_seconds, now().timestamp()):
            entry = reuse(sym, f"result from {prev.get('finished_at')} is fresh; pass --refresh to run it again")
        else:
            entry = run_one(sym, False)
        entries[sym] = entry
        log(_line(i, n, entry))
        flush()

    retry = [s for s in symbols if entries[s]["status"] == FAILED and entries[s]["exit_code"] == NETWORK_CODE
             and not entries[s].get("reused")]
    if retry and retry_network and not offline:
        log(f"Retrying {len(retry)} ticker(s) that failed on the network, after {network_retry_wait:.0f}s: "
            + ", ".join(retry))
        sleep(network_retry_wait)
        for sym in retry:
            first = entries[sym]
            entry = run_one(sym, bool(refresh), attempts=2)
            entry["first_failure"] = {"error_type": first.get("error_type"), "message": first.get("message"),
                                      "finished_at": first.get("finished_at")}
            entries[sym] = entry
            log(_line(symbols.index(sym) + 1, n, entry) + " [retry]")
            flush()
    flush(done=True)
    return cov
