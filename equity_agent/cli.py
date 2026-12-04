"""Equity research agent CLI (NSE/BSE stocks, Screener.in data).

    equity-agent --ticker TATATECH                      (installed console command)
    python generate_equity_report.py --ticker TATATECH  (from a source checkout; same thing)

Writes to ./output:
    {SYMBOL}_Financial_Model.xlsx      Tesla-style dashboard + 3-statement model
    {SYMBOL}_Equity_Research_Report.pdf
    {SYMBOL}_summary.json              machine-readable result for the calling agent
    {SYMBOL}_research_pack.json        numbers, flags and schemas for the host agent's narrative
    {SYMBOL}_analyst_inputs.draft.json only when results filings were supplied (--fetch-filing): segment history
                                       pre-filled with sources, forecasts empty; never read by the engine

Two-step agent workflow: run once (draft), write {SYMBOL}_narrative.json (and optionally
{SYMBOL}_analyst_inputs.json) from the research pack, then run again with --render.

Exit codes: 0 ok, 2 symbol not found, 3 bank/financial not supported,
4 data validation failed, 5 network failure, 6 narrative / analyst inputs invalid, 1 other error.
On failure a summary JSON with "status": "error" is still written.
"""
from __future__ import annotations

import argparse
import json
import os
import smtplib
import sys
import traceback
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

from . import __version__, history
from .errors import EquityAgentError
from .pipeline import analyse, summary_dict, write_outputs


def default_root() -> Path:
    """Where ``output/`` and ``cache/`` live by default: the source checkout when the package runs from one
    (the same folders ``python generate_equity_report.py`` has always used), otherwise the working directory
    (an installed wheel must not write into site-packages)."""
    src = Path(__file__).resolve().parents[1]
    return src if (src / "generate_equity_report.py").exists() else Path.cwd()


ROOT = default_root()


def _log_run(res, output_dir=None) -> None:
    """Append the run to the research log (``history.log_run``). Never breaks a run."""
    try:
        history.log_run(res, output_dir=output_dir)
    except Exception as exc:  # history logging must never break a run
        print(f"note: research history not logged ({exc})", file=sys.stderr)


def send_email(to_addr: str, files, subject: str, body: str) -> str:
    """Send outputs via SMTP using SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM env vars."""
    host = os.environ.get("SMTP_HOST")
    if not host:
        return "skipped: SMTP_HOST not set"
    port = int(os.environ.get("SMTP_PORT", "587"))
    user, pwd = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASSWORD")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.environ.get("SMTP_FROM", user or "equity-agent@localhost")
    msg["To"] = to_addr
    msg.set_content(body)
    for f in files:
        if f and Path(f).exists():
            data = Path(f).read_bytes()
            sub = "pdf" if f.endswith(".pdf") else "vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            maintype = "application"
            msg.add_attachment(data, maintype=maintype, subtype=sub, filename=Path(f).name)
    with smtplib.SMTP(host, port, timeout=60) as s:
        s.starttls()
        if user and pwd:
            s.login(user, pwd)
        s.send_message(msg)
    return f"sent to {to_addr}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Generate an Excel model + PDF report for an NSE/BSE stock from Screener.in data.")
    ap.add_argument("--version", action="version", version=f"equity-agent {__version__}")
    ap.add_argument("--ticker", required=True, help="NSE symbol as used on Screener.in, e.g. TATATECH, ASIANPAINT")
    ap.add_argument("--output-dir", "--output_dir", dest="output_dir", default=str(ROOT / "output"))
    ap.add_argument("--cache-dir", default=str(ROOT / "cache"), help="Screener/yfinance response cache (24 h)")
    ap.add_argument("--refresh", action="store_true", help="Ignore the cache and download fresh data")
    ap.add_argument("--offline", action="store_true", help="Use cached data only (no network)")
    ap.add_argument("--no-pdf", action="store_true", help="Skip the PDF report")
    ap.add_argument("--email", help="Optional: email the outputs (needs SMTP_* environment variables)")
    ap.add_argument("--render", action="store_true",
                    help="Step 2: rebuild from cached data with <SYMBOL>_narrative.json (required) and "
                         "<SYMBOL>_analyst_inputs.json (optional) from the output folder")
    ap.add_argument("--narrative", help="Path to narrative.json (default: <output-dir>/<SYMBOL>_narrative.json)")
    ap.add_argument("--analyst-inputs", help="Path to analyst_inputs.json (default: <output-dir>/<SYMBOL>_analyst_inputs.json)")
    ap.add_argument("--fetch-filing", action="append", default=[], metavar="URL_OR_FILE",
                    help="Add a results filing (XBRL .xml) to <cache-dir>/<SYMBOL>/filings/: an https URL on the "
                         "exchange archive hosts is downloaded, a local file is copied. Repeatable. Its segment "
                         "table pre-fills <SYMBOL>_analyst_inputs.draft.json; it does not change the model")
    args = ap.parse_args(argv)

    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    symbol = args.ticker.strip().upper()
    for suffix in (".NS", ".BO"):
        if symbol.endswith(suffix):
            symbol = symbol[: -len(suffix)]
    ai_path = Path(args.analyst_inputs) if args.analyst_inputs else out / f"{symbol}_analyst_inputs.json"
    try:
        if args.fetch_filing:
            from .errors import NetworkError
            from .filings import FilingStore

            store = FilingStore.in_cache(args.cache_dir, symbol)
            for item in args.fetch_filing:
                if args.offline and str(item).lower().startswith("http"):
                    raise NetworkError(f"--offline: {item} not downloaded; pass a local file instead.")
                filing = store.add(item)
                print(f"Filing added: {filing.file} ({'consolidated' if filing.consolidated else 'standalone'}, "
                      f"{len(filing.periods)} period(s))", file=sys.stderr)
                if str(item).lower().startswith("http") and item != args.fetch_filing[-1]:
                    import time

                    time.sleep(1.0)  # one request per second to the archive host
        res = analyse(symbol, cache_dir=args.cache_dir, offline=args.offline, refresh=args.refresh and not args.render,
                      analyst_inputs_path=ai_path if ai_path.exists() else None, frozen_cache=args.render)
        if args.render:
            from equity_agent.checks import high_flags
            from equity_agent.narrative import load_narrative

            nar_path = Path(args.narrative) if args.narrative else out / f"{symbol}_narrative.json"
            res.narrative = load_narrative(nar_path, res, [f.code for f in high_flags(res.flags)])
        write_outputs(res, out, make_pdf=not args.no_pdf)
    except EquityAgentError as exc:
        _write_error(out, symbol, exc.__class__.__name__, str(exc), exc.exit_code)
        print(f"ERROR ({exc.__class__.__name__}): {exc}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:
        _write_error(out, symbol, exc.__class__.__name__, str(exc), 1)
        traceback.print_exc()
        return 1

    summary = summary_dict(res)
    if args.email:
        try:
            summary["email"] = send_email(args.email, [res.xlsx_path, res.pdf_path],
                                          f"Equity research: {res.fin.name} ({res.fin.symbol})",
                                          _digest(res))
        except Exception as exc:
            summary["email"] = f"failed: {exc}"
        Path(res.summary_path).write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    _log_run(res, out)
    print(_digest(res))
    return 0


def _digest(res) -> str:
    f, v = res.fin, res.valuation
    lines = [
        f"{f.name} ({f.symbol}) - {f.sector} / {f.industry}",
        f"Data: Screener.in {'consolidated' if f.consolidated else 'standalone'}, FY{f.years[0] % 100:02d}-FY{f.years[-1] % 100:02d} reported",
        f"Price Rs {f.price:,.2f} | Market cap Rs {f.market_cap:,.0f} Cr",
        f"FY{f.years[-1] % 100:02d}: revenue Rs {f.latest('sales'):,.0f} Cr, EBITDA Rs {f.latest('ebitda'):,.0f} Cr, "
        f"net profit Rs {f.latest('net_profit'):,.0f} Cr",
        f"WACC {v.wacc:.2%} | DCF (12m) Rs {v.dcf_value_12m:,.2f} | P/E value "
        + (f"Rs {v.pe_value:,.2f}" if v.pe_value is not None else "n/a") + " | EV/EBITDA value "
        + (f"Rs {v.ev_ebitda_value:,.2f}" if v.ev_ebitda_value is not None else "n/a"),
        f"12-month target Rs {v.target_price:,.2f} ({v.upside:+.1%}; expected total return "
        f"{v.expected_total_return:+.1%}) -> {v.rating}",
        f"Report stage: {'final' if res.is_final else 'DRAFT (write the narrative, then run --render)'}",
        f"Excel: {res.xlsx_path}",
        f"PDF:   {res.pdf_path or 'not generated'}",
        f"JSON:  {res.summary_path}",
        f"Pack:  {res.pack_path}",
    ]
    if getattr(res, "draft_path", None):
        lines.append(f"Draft: {res.draft_path} (analyst inputs pre-filled from filings; not read until confirmed)")
    hi = [fl for fl in res.flags if fl.severity == "high"]
    if hi:
        lines.append("High-severity model and company flags (answer in narrative.json flag_responses):")
        lines += [f"  - {fl.code}{' (company)' if getattr(fl, 'category', 'model') == 'company' else ''}: {fl.message}"
                  for fl in hi]
    if res.warnings:
        lines.append("Warnings:")
        lines += [f"  - {w}" for w in res.warnings]
    return "\n".join(lines)


def _write_error(out: Path, symbol: str, kind: str, message: str, code: int):
    data = {"status": "error", "symbol": symbol, "error_type": kind, "message": message, "exit_code": code,
            "generated_at": datetime.now().isoformat(timespec="seconds")}
    (out / f"{symbol}_summary.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


def run() -> None:
    """Console-script entry point (``equity-agent``)."""
    sys.exit(main())


if __name__ == "__main__":
    run()
