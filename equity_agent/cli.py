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
    {SYMBOL}_earnings_preview.json/.pdf  with --earnings-preview (next quarter: model vs consensus)
    {SYMBOL}_earnings_recap.json/.pdf    with --earnings-recap (latest quarter vs the earlier estimate)
    {SYMBOL}_Pitch_Deck.pptx           with --pptx (16:9 pitch deck from the same numbers as the PDF)

Coverage mode (a list instead of one ticker; drafts only, see equity_agent/batch.py):

    equity-agent --tickers TCS,TATATECH,ASIANPAINT
    equity-agent --watchlist watchlist.txt          (one symbol per line, '#' comments)

writes the per-ticker files above plus coverage.json, coverage.xlsx and coverage.pdf (with --sector-report also
sector_report.json and sector_report.pdf, equity_agent/sector_report.py). The batch exits 0 when
every ticker ended ok or was cleanly rejected (exit 2 or 3), 5 when the only failures are network failures,
1 otherwise.

Two-step agent workflow: run once (draft), write {SYMBOL}_narrative.json (and optionally
{SYMBOL}_analyst_inputs.json) from the research pack, then run again with --render.

Banks and NBFCs ("lenders") run through the lender model (equity_agent/bank) with the same two steps and files.

Exit codes: 0 ok, 2 symbol not found, 3 company type not supported (insurers, financial holding / investment
companies and other non-lenders in the financial layout),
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


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Generate an Excel model + PDF report for an NSE/BSE stock from Screener.in data.")
    ap.add_argument("--version", action="version", version=f"equity-agent {__version__}")
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--ticker", help="NSE symbol as used on Screener.in, e.g. TATATECH, ASIANPAINT")
    which.add_argument("--tickers", metavar="A,B,C",
                       help="Coverage mode: comma-separated symbols, run one after another as DRAFTS; writes "
                            "coverage.json, coverage.xlsx and coverage.pdf to the output folder")
    which.add_argument("--watchlist", metavar="FILE",
                       help="Coverage mode: a file with one symbol per line ('#' starts a comment)")
    ap.add_argument("--output-dir", "--output_dir", dest="output_dir", default=str(ROOT / "output"))
    ap.add_argument("--cache-dir", default=str(ROOT / "cache"), help="Screener/yfinance response cache (24 h)")
    ap.add_argument("--refresh", action="store_true",
                    help="Ignore the cache and download fresh data (coverage mode: also re-run tickers whose "
                         "result is still fresh)")
    ap.add_argument("--refresh-market", action="store_true",
                    help="Refresh the 10-year G-sec yield and derived INR risk-free rate in config/market.json "
                         "(CCIL, then RBI) before running; cannot be combined with --offline")
    ap.add_argument("--offline", action="store_true", help="Use cached data only (no network)")
    ap.add_argument("--monte-carlo", action="store_true",
                    help="Add the Monte Carlo distribution of the target (stored snapshot; same as "
                         "EQUITY_AGENT_MONTE_CARLO=1). It does not change the target or the rating")
    ap.add_argument("--no-pdf", action="store_true", help="Skip the PDF report (coverage mode: and coverage.pdf)")
    ap.add_argument("--email", help="Optional: email the outputs (needs SMTP_* environment variables)")
    ap.add_argument("--render", action="store_true",
                    help="Step 2: rebuild from cached data with <SYMBOL>_narrative.json (required) and "
                         "<SYMBOL>_analyst_inputs.json (optional) from the output folder")
    ap.add_argument("--narrative", help="Path to narrative.json (default: <output-dir>/<SYMBOL>_narrative.json)")
    ap.add_argument("--analyst-inputs", help="Path to analyst_inputs.json (default: <output-dir>/<SYMBOL>_analyst_inputs.json)")
    ap.add_argument("--fetch-filing", action="append", default=[], metavar="URL_OR_PATH",
                    help="Add results or shareholding-pattern XBRL (.xml) filing(s) to <cache-dir>/<SYMBOL>/filings/: "
                         "an https URL on the exchange archive hosts is downloaded, a local .xml file or directory of "
                         ".xml files is copied. Repeatable. Pre-fills <SYMBOL>_analyst_inputs.draft.json; never "
                         "changes the model")
    ap.add_argument("--discover-filings", action="store_true",
                    help="Discover direct XBRL (.xml) filing links on allowed exchange hosts from Screener's documents "
                         "section and attempt to download them into <cache-dir>/<SYMBOL>/filings/ (failures become "
                         "warnings instead of aborting the run)")
    ap.add_argument("--refresh-if-new-results", action="store_true",
                    help="Results-day refresh: re-run (with fresh data) only when Screener shows a newer quarter "
                         "than the last result for the ticker, and write <SYMBOL>_what_changed.json / .md. "
                         "Works with --ticker and in coverage mode")
    notes = ap.add_mutually_exclusive_group()
    notes.add_argument("--earnings-preview", action="store_true",
                       help="Also write <SYMBOL>_earnings_preview.json / .pdf: the next quarter's model estimate "
                            "(last year's seasonality) next to the year-ago quarter and the sourced quarterly "
                            "consensus (analyst inputs consensus.quarters). --ticker only; non-financial companies")
    notes.add_argument("--earnings-recap", action="store_true",
                       help="Also write <SYMBOL>_earnings_recap.json / .pdf: the latest quarter against the model's "
                            "earlier estimate and the quarterly consensus (beat / in line / miss) and what changed. "
                            "--ticker only; with --refresh-if-new-results it is written only when a re-run happened")
    ap.add_argument("--pptx", action="store_true",
                    help="Also write <SYMBOL>_Pitch_Deck.pptx, a 16:9 pitch deck from the same numbers as the PDF "
                         "(coverage mode: one per ticker). Non-financial companies only")
    ap.add_argument("--sector-report", action="store_true",
                    help="Coverage mode only: also write sector_report.json / sector_report.pdf, a sector view of "
                         "the list (per-company ratios and health scores, sums and medians)")
    ap.add_argument("--fresh-hours", type=float, default=24.0, metavar="H",
                    help="Coverage mode: a re-run skips tickers with a result younger than this (default 24)")
    return ap


def _refresh_market(args) -> "int | None":
    """Update ``config/market.json`` in place when ``--refresh-market`` is given; return exit code on error."""
    from . import config as config_mod, market_refresh
    from .errors import NetworkError

    try:
        if args.offline:
            raise NetworkError("--offline cannot be combined with --refresh-market: refreshing G-sec yields requires "
                               "network access.")
        prop = market_refresh.refresh(config_mod.CONFIG_PATH, write=True)
    except EquityAgentError as exc:
        if args.ticker is not None:
            out = Path(args.output_dir)
            out.mkdir(parents=True, exist_ok=True)
            _write_error(out, _symbol(args.ticker), exc.__class__.__name__, str(exc), exc.exit_code)
        print(f"ERROR ({exc.__class__.__name__}): {exc}", file=sys.stderr)
        return exc.exit_code
    state = "updated" if prop.changed else "unchanged"
    print(f"Market inputs {state} ({prop.quote.as_of}: 10Y G-sec {prop.new['gsec_10y_yield']:.2%}, "
          f"Rf {prop.new['risk_free_rate']:.2%})", file=sys.stderr)
    return None


def main(argv=None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.monte_carlo:
        os.environ["EQUITY_AGENT_MONTE_CARLO"] = "1"
    if args.ticker is None:
        for flag, value in (("--earnings-preview", args.earnings_preview), ("--earnings-recap", args.earnings_recap)):
            if value:
                ap.error(f"{flag} works with --ticker only: an earnings note is written for one company.")
        for flag, value in (("--render", args.render), ("--narrative", args.narrative), ("--email", args.email),
                            ("--analyst-inputs", args.analyst_inputs), ("--fetch-filing", args.fetch_filing)):
            if value:
                ap.error(f"{flag} works with --ticker only: coverage mode (--tickers / --watchlist) produces "
                         f"drafts; render each final report with --ticker <SYMBOL> --render.")
        if args.refresh_market:
            err = _refresh_market(args)
            if err is not None:
                return err
        return _run_coverage(ap, args)
    if args.sector_report:
        ap.error("--sector-report works in coverage mode only (--tickers / --watchlist): a sector report covers a "
                 "list of companies.")
    if args.refresh_if_new_results and args.render:
        ap.error("--refresh-if-new-results re-runs a draft with fresh data; it cannot be combined with --render.")
    if args.refresh_if_new_results and args.earnings_preview:
        ap.error("--earnings-preview is written before results; it cannot be combined with --refresh-if-new-results "
                 "(use --earnings-recap after new results).")
    if args.refresh_market:
        err = _refresh_market(args)
        if err is not None:
            return err
    if args.refresh_if_new_results:
        return _run_if_new_results(args)
    return _run_single(args)


def _symbol(text: str) -> str:
    symbol = text.strip().upper()
    for suffix in (".NS", ".BO"):
        if symbol.endswith(suffix):
            symbol = symbol[: -len(suffix)]
    return symbol


def _run_single(args) -> int:
    """One ticker, draft or render: the CLI's behaviour since v1 (outputs, messages and exit codes)."""
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    symbol = _symbol(args.ticker)
    ai_path = Path(args.analyst_inputs) if args.analyst_inputs else out / f"{symbol}_analyst_inputs.json"
    recap_old = recap_preview = None
    if getattr(args, "earnings_recap", False):  # what was known before this run replaces it
        from . import earnings_note, results_day

        recap_old = results_day.known_state(out, symbol)
        recap_preview = earnings_note.load_preview(out, symbol)
    try:
        if args.fetch_filing:
            from .errors import NetworkError
            from .filings import FilingStore, ResultsFiling

            store = FilingStore.in_cache(args.cache_dir, symbol)
            for item in args.fetch_filing:
                if args.offline and str(item).lower().startswith("http"):
                    raise NetworkError(f"--offline: {item} not downloaded; pass a local file instead.")
                for filing in store.add_many(item):
                    if isinstance(filing, ResultsFiling):
                        detail = f"{'consolidated' if filing.consolidated else 'standalone'}, {len(filing.periods)} period(s)"
                    else:
                        detail = f"shareholding pattern as of {filing.get('as_of')}"
                    print(f"Filing added: {filing.file} ({detail})", file=sys.stderr)
                if str(item).lower().startswith("http") and item != args.fetch_filing[-1]:
                    import time

                    time.sleep(1.0)  # one request per second to the archive host
        res = analyse(symbol, cache_dir=args.cache_dir, offline=args.offline, refresh=args.refresh and not args.render,
                      analyst_inputs_path=ai_path if ai_path.exists() else None, frozen_cache=args.render,
                      discover_filings=bool(args.discover_filings and not args.render))
        if args.render:
            from equity_agent.checks import high_flags
            from equity_agent.narrative import load_narrative

            nar_path = Path(args.narrative) if args.narrative else out / f"{symbol}_narrative.json"
            res.narrative = load_narrative(nar_path, res, [f.code for f in high_flags(res.flags)])
        make_pptx = bool(getattr(args, "pptx", False))
        write_outputs(res, out, make_pdf=not args.no_pdf, make_pptx=make_pptx)
        if make_pptx and getattr(res, "is_lender", False):
            print(f"note: the pitch deck (--pptx) is for non-financial companies only; none written for {symbol}.",
                  file=sys.stderr)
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
    note_files = _earnings_note(args, out, symbol, res, recap_old, recap_preview)
    _log_run(res, out)
    print(_digest(res))
    if note_files:
        print(f"Earnings {note_files['kind']}: {note_files['json']}"
              + (f" and {note_files['pdf']}" if note_files.get("pdf") else ""))
    return 0


def _earnings_note(args, out: Path, symbol: str, res, old, preview) -> "dict | None":
    """--earnings-preview / --earnings-recap: write the note after the outputs. Never changes the exit code."""
    kind = ("preview" if getattr(args, "earnings_preview", False)
            else "recap" if getattr(args, "earnings_recap", False) else None)
    if kind is None:
        return None
    if getattr(res, "is_lender", False):
        print(f"note: earnings {kind} notes are for non-financial companies only; none written for {symbol}.",
              file=sys.stderr)
        return None
    from . import earnings_note

    try:
        if kind == "preview":
            note = earnings_note.build_preview(res)
        else:
            try:
                new = json.loads(Path(res.summary_path).read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                new = summary_dict(res)
            from .history import latest_quarter

            label = latest_quarter(res.fin)  # the recap quarter's own preview survives a later preview run
            preview = (earnings_note.load_preview(out, symbol, label) if label else None) or preview
            note = earnings_note.build_recap(res, old, preview, new)
        return dict(earnings_note.write_note(out, symbol, note, res, make_pdf=not args.no_pdf), kind=kind)
    except Exception as exc:  # the run's outputs stand; the note is an extra view of them
        traceback.print_exc()
        error = f"{exc.__class__.__name__}: {exc}"
        print(f"note: earnings {kind} note not written ({error})", file=sys.stderr)
        try:  # exit code stays 0; the summary records the missing note for scripted callers
            spath = Path(res.summary_path)
            summ = json.loads(spath.read_text(encoding="utf-8"))
            summ["earnings_note_error"] = {"kind": kind, "error": error}
            spath.write_text(json.dumps(summ, indent=2, ensure_ascii=False), encoding="utf-8")
        except (OSError, ValueError, TypeError):
            pass
        return None


# --------------------------------------------------------------------------- #
# results-day refresh (one ticker)
# --------------------------------------------------------------------------- #
def _refresh_note(out: Path, symbol: str, old, checked) -> "dict | None":
    """After a re-run on new results: write <SYMBOL>_what_changed.json / .md from the earlier state."""
    from . import results_day

    if not old:
        return None
    try:
        new = json.loads((out / f"{symbol}_summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if new.get("status") != "ok":
        return None
    note = results_day.what_changed(old, new, checked)
    return dict(results_day.write_note(out, symbol, note), text=note["text"])


def _run_if_new_results(args) -> int:
    from . import results_day

    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    symbol = _symbol(args.ticker)
    if not args.refresh:  # --refresh already means "run again with fresh data"
        from .batch import valid_symbol

        checked = (results_day.check(symbol, out, args.cache_dir, offline=args.offline) if valid_symbol(symbol)
                   else {"new": False, "run": True})
        if checked.get("error"):  # the check itself failed (network): say so, do not report "no new results"
            print(f"ERROR: {symbol}: {checked['reason']}", file=sys.stderr)
            return int(checked.get("exit_code") or 5)
        if not checked["run"]:
            print(f"{symbol}: {checked['reason']} Nothing was re-run; the outputs are unchanged.")
            return 0
    else:
        checked = {"new": True, "run": True, "reason": "--refresh"}
    old = results_day.known_state(out, symbol) if checked.get("new") else None
    args.refresh = bool(args.refresh or checked.get("new"))
    code = _run_single(args)
    if code == 0 and old:
        files = _refresh_note(out, symbol, old, checked)
        if files:
            print(f"What changed ({checked.get('reason')}):")
            print("\n".join(f"  - {line}" for line in files["text"]))
            print(f"Note:  {out / files['json']} and {out / files['markdown']}")
    return code


# --------------------------------------------------------------------------- #
# coverage mode
# --------------------------------------------------------------------------- #
def _run_coverage(ap, args) -> int:
    import contextlib
    import copy
    import io

    from . import batch, results_day

    if args.tickers is not None:
        symbols = batch.parse_tickers(args.tickers)
        source = "--tickers"
    else:
        try:
            symbols = batch.read_watchlist(args.watchlist)
        except OSError as exc:
            ap.error(f"--watchlist: cannot read {args.watchlist} ({exc.strerror or exc})")
        source = str(args.watchlist)
    if not symbols:
        ap.error("no symbols given: pass --tickers A,B,C or a watchlist file with one symbol per line.")
    if args.fresh_hours < 0:
        ap.error("--fresh-hours must be 0 or more.")
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    def run_ticker(symbol: str, refresh: bool) -> int:
        one = copy.copy(args)
        one.ticker, one.refresh = symbol, bool(refresh)
        with contextlib.redirect_stdout(io.StringIO()):  # the per-ticker digest; coverage.json has the result
            return _run_single(one)

    states: dict = {}

    def new_results(symbol: str) -> dict:
        checked = results_day.check(symbol, out, args.cache_dir, offline=args.offline)
        if checked.get("new"):
            states[symbol] = results_day.known_state(out, symbol)  # before the re-run replaces the summary
        return checked

    def after_refresh(symbol: str, checked: dict, entry: dict):
        files = _refresh_note(out, symbol, states.get(symbol), checked)
        return {k: files[k] for k in ("json", "markdown")} if files else None

    print(f"Coverage mode: {len(symbols)} ticker(s) from {source}; drafts only; results in {out / batch.COVERAGE_FILE}",
          file=sys.stderr)
    cov = batch.run_batch(symbols, out, run_ticker, refresh=args.refresh, fresh_seconds=args.fresh_hours * 3600.0,
                          offline=args.offline,
                          new_results=new_results if args.refresh_if_new_results else None,
                          after_refresh=after_refresh,
                          options={"source": source, "refresh_if_new_results": bool(args.refresh_if_new_results),
                                   "pdf": not args.no_pdf})
    code = cov["exit_code"]
    try:
        from .coverage import write_coverage_tables

        cov = write_coverage_tables(out, cov, cache_dir=args.cache_dir, make_pdf=not args.no_pdf)
    except Exception as exc:  # the batch result stands; the table is a view of it
        traceback.print_exc()
        cov["table_error"] = f"{exc.__class__.__name__}: {exc}"
        batch.save_coverage(out, cov)
        code = code or 1
    if getattr(args, "sector_report", False):
        try:
            from .sector_report import write_sector_report

            files = write_sector_report(out, cov, make_pdf=not args.no_pdf)
            cov["files"] = dict(cov.get("files") or {}, **files)
            if "sector_report_pdf" not in files:
                cov["files"].pop("sector_report_pdf", None)
            cov.pop("sector_report_error", None)
        except Exception as exc:  # the batch result stands; the sector report is a view of it
            traceback.print_exc()
            cov["sector_report_error"] = f"{exc.__class__.__name__}: {exc}"
            code = code or 1
        batch.save_coverage(out, cov)
    print(_coverage_digest(cov, out))
    return code


def _coverage_digest(cov: dict, out: Path) -> str:
    c = cov["counts"]
    lines = [f"Coverage: {c['total']} ticker(s): {c['ok']} ok, {c['rejected']} rejected, {c['failed']} failed "
             f"({c['reused']} reused from an earlier run). Report stage: DRAFT (final reports need a narrative "
             f"and --render)."]
    by = {e["symbol"]: e for e in cov["tickers"]}
    for rank, sym in enumerate(cov.get("ranking", []), 1):
        e = by[sym]
        lines.append(f"  {rank:>2}. {sym:<12} {e['rating']:<6} target Rs {e['target']:,.2f}  price Rs {e['price']:,.2f}  "
                     f"upside {e['upside']:+.1%}  expected return {e['expected_total_return']:+.1%}")
    for e in cov["tickers"]:
        if e["status"] != "ok":
            lines.append(f"  {e['status'].upper():<8} {e['symbol']:<12} exit {e['exit_code']} ({e.get('error_type')}): "
                         f"{str(e.get('message') or '')[:160]}")
    for key, label in (("coverage", "JSON: "), ("coverage_xlsx", "Excel:"), ("coverage_pdf", "PDF:  "),
                       ("sector_report_json", "Sector report JSON:"), ("sector_report_pdf", "Sector report PDF: ")):
        if cov.get("files", {}).get(key):
            lines.append(f"{label} {out / cov['files'][key]}")
    if cov.get("sector_report_error"):
        lines.append(f"Sector report not written: {cov['sector_report_error']}")
    lines.append(f"Exit code {cov['exit_code']} ({cov['exit_code_rule']})")
    return "\n".join(lines)


def _digest(res) -> str:
    if getattr(res, "is_lender", False):
        from .bank.pipeline import lender_digest

        return lender_digest(res)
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
    ] + ([f"PPTX:  {res.pptx_path}"] if getattr(res, "pptx_path", None) else []) + [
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
