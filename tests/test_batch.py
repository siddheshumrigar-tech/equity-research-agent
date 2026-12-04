"""Step 6: coverage mode. The batch runner (resumable, failure-tolerant, network retry) and its CLI flags.

Offline only: fake runners and the Screener fixtures; sleeping is injected so nothing waits."""
import json
from datetime import datetime, timedelta

import pytest

from equity_agent import batch, cli
from equity_agent.errors import NetworkError

from coverage_helpers import INSURER, rejected_cache

# the industrial fixtures plus a synthetic insurer: the ticker that is still rejected (exit 3) since banks and NBFCs
# run through the lender model
FIXTURES = rejected_cache()


def write_summary(out, sym, etr=0.10, rating="ADD", stage="draft", **extra):
    data = {"status": "ok", "report_stage": stage, "symbol": sym, "name": f"{sym} Ltd", "sector": "Test",
            "industry": "Test", "price": 100.0, "price_date": "2026-11-09", "latest_quarter": "Sep 2026",
            "valuation": {"rating": rating, "target_price": round(100.0 * (1 + etr), 2), "upside": etr - 0.01,
                          "expected_total_return": etr, "valuation_date": "2026-11-10"},
            "estimates": {"FY27E": {"revenue_cr": 1000.0, "ebitda_cr": 200.0, "eps": 10.0},
                          "FY28E": {"revenue_cr": 1100.0, "ebitda_cr": 230.0, "eps": 11.5}},
            "flags": [{"code": "TV_SHARE_HIGH", "severity": "high", "category": "model"},
                      {"code": "PROMOTER_STAKE_FALLING", "severity": "medium", "category": "company"}],
            "flags_by_category": {"model": ["TV_SHARE_HIGH"], "company": ["PROMOTER_STAKE_FALLING"]},
            "files": {"excel": str(out / f"{sym}_Financial_Model.xlsx"), "pdf": None,
                      "research_pack": str(out / f"{sym}_research_pack.json")}, **extra}
    (out / f"{sym}_summary.json").write_text(json.dumps(data), encoding="utf-8")


def write_error(out, sym, code, kind, message):
    (out / f"{sym}_summary.json").write_text(json.dumps(
        {"status": "error", "symbol": sym, "error_type": kind, "message": message, "exit_code": code}), encoding="utf-8")


class Runner:
    """Fake single-ticker run. ``plan[symbol]`` is a list of outcomes, one per call (the last one repeats):
    0 or (0, expected return) = ok, (code, type, message) = failure, an exception instance = the runner breaks."""

    def __init__(self, out, plan=None):
        self.out, self.plan, self.calls = out, plan or {}, []

    def __call__(self, sym, refresh):
        self.calls.append((sym, refresh))
        seq = self.plan.get(sym, [0])
        n = sum(1 for s, _ in self.calls if s == sym)
        step = seq[min(n, len(seq)) - 1]
        if isinstance(step, BaseException):
            raise step
        if step == 0 or (isinstance(step, tuple) and step[0] == 0):
            write_summary(self.out, sym, etr=step[1] if isinstance(step, tuple) else 0.10)
            return 0
        write_error(self.out, sym, *step)
        return step[0]


NET = (5, "NetworkError", "Could not reach Screener.in")
BANK = (3, "BankNotSupported", "X is an insurer")  # a company type that is not supported (exit 3)


def run(out, symbols, runner, **kw):
    kw.setdefault("sleep", lambda s: None)
    kw.setdefault("log", lambda m: None)
    return batch.run_batch(symbols, out, runner, **kw)


def by_symbol(cov):
    return {e["symbol"]: e for e in cov["tickers"]}


# --------------------------------------------------------------------------- #
# the list
# --------------------------------------------------------------------------- #
def test_parse_tickers_and_watchlist(tmp_path):
    assert batch.parse_tickers(" tcs, TATATECH.NS ;maruti  TCS,") == ["TCS", "TATATECH", "MARUTI"]
    wl = tmp_path / "watch.txt"
    wl.write_text("# large caps\nTCS\n\n  reliance.ns   # oil to chemicals\nASIANPAINT, MARUTI\nTCS\n#HDFCBANK\n", encoding="utf-8")
    assert batch.read_watchlist(wl) == ["TCS", "RELIANCE", "ASIANPAINT", "MARUTI"]
    assert batch.valid_symbol("M&M") and batch.valid_symbol("BAJAJ-AUTO")
    assert not batch.valid_symbol("../X") and not batch.valid_symbol("..") and not batch.valid_symbol("")


# --------------------------------------------------------------------------- #
# the run
# --------------------------------------------------------------------------- #
def test_one_failed_ticker_does_not_stop_the_run_and_coverage_records_everything(tmp_path):
    runner = Runner(tmp_path, {"AAA": [(0, 0.05)], "BBB": [(1, "KeyError", "boom")], "BANK": [BANK],
                               "CCC": [(0, 0.30)], "DDD": [RuntimeError("runner broke")]})
    cov = run(tmp_path, ["AAA", "BBB", "BANK", "CCC", "DDD"], runner)
    assert [s for s, _ in runner.calls] == ["AAA", "BBB", "BANK", "CCC", "DDD"]
    e = by_symbol(cov)
    assert [e[s]["status"] for s in ("AAA", "BBB", "BANK", "CCC", "DDD")] == ["ok", "failed", "rejected", "ok", "failed"]
    assert (e["BBB"]["exit_code"], e["BBB"]["error_type"], e["BBB"]["message"]) == (1, "KeyError", "boom")
    assert (e["BANK"]["exit_code"], e["BANK"]["exit_name"]) == (3, "company_type_not_supported")
    assert e["DDD"]["exit_code"] == 1 and "runner broke" in e["DDD"]["message"]
    ok = e["CCC"]
    assert (ok["rating"], ok["target"], ok["price"], ok["upside"], ok["expected_total_return"]) == ("ADD", 130.0, 100.0, 0.29, 0.30)
    assert ok["flags"] == {"model": ["TV_SHARE_HIGH"], "company": ["PROMOTER_STAKE_FALLING"]}
    assert ok["high_flags"] == ["TV_SHARE_HIGH"] and ok["report_stage"] == "draft"
    assert ok["files"] == {"excel": "CCC_Financial_Model.xlsx", "research_pack": "CCC_research_pack.json",
                           "summary": "CCC_summary.json"}
    assert ok["started_at"] and ok["finished_at"] and ok["attempts"] == 1 and ok["exit_code"] == 0
    assert cov["ranking"] == ["CCC", "AAA"]
    assert cov["counts"] == {"total": 5, "ok": 2, "rejected": 1, "failed": 2, "reused": 0, "pending": 0}
    assert cov["report_stage"] == "draft" and "DRAFT" in cov["note"] and cov["complete"] is True
    assert cov["exit_code"] == 1
    assert json.loads((tmp_path / "coverage.json").read_text(encoding="utf-8")) == cov


def test_exit_code_rule(tmp_path):
    assert run(tmp_path / "a", ["AAA", "BANK", "GONE"], Runner(tmp_path / "a", {
        "BANK": [BANK], "GONE": [(2, "SymbolNotFound", "no page")]}))["exit_code"] == 0  # clean rejections
    assert run(tmp_path / "b", ["AAA", "NET"], Runner(tmp_path / "b", {"NET": [NET]}))["exit_code"] == 5
    assert run(tmp_path / "c", ["NET", "BAD"], Runner(tmp_path / "c", {
        "NET": [NET], "BAD": [(4, "DataValidationError", "no Sales row")]}))["exit_code"] == 1
    assert run(tmp_path / "d", ["BAD"], Runner(tmp_path / "d", {"BAD": [(6, "InputValidationError", "x")]}))["exit_code"] == 1
    assert batch.batch_exit_code([{"status": "ok", "new_results": {"error": True}}]) == 5


def test_network_failure_is_retried_once_at_the_end(tmp_path):
    runner = Runner(tmp_path, {"NET": [NET, 0], "DOWN": [NET]})
    sleeps = []
    cov = run(tmp_path, ["NET", "AAA", "DOWN"], runner, sleep=sleeps.append, network_retry_wait=45)
    assert [s for s, _ in runner.calls] == ["NET", "AAA", "DOWN", "NET", "DOWN"]  # retried after the others, once
    assert sleeps == [45]
    e = by_symbol(cov)
    assert e["NET"]["status"] == "ok" and e["NET"]["attempts"] == 2
    assert e["NET"]["first_failure"]["error_type"] == "NetworkError"
    assert e["DOWN"]["status"] == "failed" and e["DOWN"]["attempts"] == 2 and cov["exit_code"] == 5


def test_no_ticker_level_retry_offline_or_for_other_errors(tmp_path):
    runner = Runner(tmp_path, {"NET": [NET, 0], "BAD": [(1, "KeyError", "x"), 0]})
    sleeps = []
    cov = run(tmp_path, ["NET", "BAD"], runner, offline=True, sleep=sleeps.append)
    assert len(runner.calls) == 2 and sleeps == [] and cov["exit_code"] == 1


def test_rerun_skips_fresh_results_and_runs_failed_ones_again(tmp_path):
    first = Runner(tmp_path, {"BANK": [BANK], "BAD": [(1, "KeyError", "x")]})
    run(tmp_path, ["AAA", "BANK", "BAD"], first)
    second = Runner(tmp_path)
    cov = run(tmp_path, ["AAA", "BANK", "BAD", "NEW"], second)
    assert [s for s, _ in second.calls] == ["BAD", "NEW"]
    e = by_symbol(cov)
    assert e["AAA"]["reused"] and e["AAA"]["status"] == "ok" and "fresh" in e["AAA"]["skip_reason"]
    assert e["BANK"]["reused"] and e["BANK"]["status"] == "rejected"
    assert e["BAD"]["status"] == "ok" and not e["BAD"]["reused"]
    assert cov["counts"]["reused"] == 2 and cov["exit_code"] == 0


def test_refresh_and_age_and_missing_summary_force_a_run(tmp_path):
    run(tmp_path, ["AAA", "BBB"], Runner(tmp_path))
    r = Runner(tmp_path)
    run(tmp_path, ["AAA", "BBB"], r, refresh=True)
    assert r.calls == [("AAA", True), ("BBB", True)]
    r = Runner(tmp_path)
    later = datetime.now() + timedelta(hours=25)
    run(tmp_path, ["AAA", "BBB"], r, now=lambda: later)
    assert r.calls == [("AAA", False), ("BBB", False)]  # older than 24 h
    (tmp_path / "AAA_summary.json").unlink()
    r = Runner(tmp_path)
    run(tmp_path, ["AAA", "BBB"], r)
    assert r.calls == [("AAA", False)]
    r = Runner(tmp_path)
    run(tmp_path, ["AAA", "BBB"], r, fresh_seconds=0)
    assert len(r.calls) == 2


def test_interrupted_run_resumes_where_it_stopped(tmp_path):
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, ["AAA", "BBB", "CCC"], Runner(tmp_path, {"BBB": [KeyboardInterrupt()]}))
    cov = batch.load_coverage(tmp_path)
    assert cov["complete"] is False and cov["exit_code"] is None
    assert [e["status"] for e in cov["tickers"]] == ["ok", "pending", "pending"]
    r = Runner(tmp_path)
    cov = run(tmp_path, ["AAA", "BBB", "CCC"], r)
    assert [s for s, _ in r.calls] == ["BBB", "CCC"] and cov["complete"] and cov["exit_code"] == 0


def test_invalid_symbol_never_reaches_the_engine(tmp_path):
    r = Runner(tmp_path)
    cov = batch.run_batch(["../EVIL"], tmp_path, r, log=lambda m: None)
    assert r.calls == [] and cov["tickers"][0]["status"] == "rejected" and cov["tickers"][0]["exit_code"] == 2
    assert [p.name for p in tmp_path.parent.glob("EVIL*")] == []


def test_fifty_ticker_watchlist_survives_injected_network_failures(tmp_path):
    symbols = [f"T{i:02d}" for i in range(50)]
    plan = {s: [(0, i / 100)] for i, s in enumerate(symbols)}
    plan.update({"T07": [NET, (0, 0.07)], "T23": [NET, (0, 0.23)], "T31": [NET], "T40": [BANK],
                 "T44": [(4, "DataValidationError", "Screener table 'profit-loss' is missing the 'Sales' row.")]})
    wl = tmp_path / "watchlist.txt"
    wl.write_text("\n".join(symbols) + "\n", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    cov = run(out, batch.read_watchlist(wl), Runner(out, plan))
    c = cov["counts"]
    assert (c["total"], c["ok"], c["rejected"], c["failed"]) == (50, 47, 1, 2)
    assert cov["ranking"][0] == "T49" and len(cov["ranking"]) == 47 and cov["exit_code"] == 1
    from equity_agent.coverage import write_coverage_tables
    from pypdf import PdfReader

    cov = write_coverage_tables(out, cov)
    assert (out / "coverage.xlsx").exists() and len(PdfReader(out / "coverage.pdf").pages) == 1


# --------------------------------------------------------------------------- #
# through the CLI, on the fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def cli_batch(tmp_path_factory):
    out = tmp_path_factory.mktemp("coverage")
    code = cli.main(["--tickers", f"TCS,{INSURER},NOPE,tatatech.ns", "--offline", "--cache-dir", str(FIXTURES),
                     "--output-dir", str(out), "--no-pdf"])
    return out, code, json.loads((out / "coverage.json").read_text(encoding="utf-8"))


def test_cli_batch_on_fixtures(cli_batch):
    out, code, cov = cli_batch
    e = by_symbol(cov)
    assert [e[s]["status"] for s in ("TCS", INSURER, "NOPE", "TATATECH")] == ["ok", "rejected", "failed", "ok"]
    assert e[INSURER]["exit_code"] == 3 and e[INSURER]["error_type"] == "BankNotSupported"
    assert "insurer" in e[INSURER]["message"]
    assert e["NOPE"]["exit_code"] == 5 and e["NOPE"]["attempts"] == 1  # offline: no ticker-level retry
    assert code == 5 and cov["exit_code"] == 5  # the only failure is a network failure
    for sym in ("TCS", "TATATECH"):
        summ = json.loads((out / f"{sym}_summary.json").read_text(encoding="utf-8"))
        assert summ["report_stage"] == "draft" == e[sym]["report_stage"]
        assert e[sym]["target"] == summ["valuation"]["target_price"] and e[sym]["price"] == summ["price"]
        assert e[sym]["expected_total_return"] == summ["valuation"]["expected_total_return"]
        assert e[sym]["flags"] == summ["flags_by_category"]
        assert (out / e[sym]["files"]["excel"]).exists() and (out / e[sym]["files"]["research_pack"]).exists()
        assert "pdf" not in e[sym]["files"]  # --no-pdf
    assert cov["ranking"] == sorted(("TCS", "TATATECH"), key=lambda s: -e[s]["expected_total_return"])
    assert cov["files"] == {"coverage": "coverage.json", "coverage_xlsx": "coverage.xlsx"}
    assert (out / "coverage.xlsx").exists() and not (out / "coverage.pdf").exists()
    assert cov["options"]["source"] == "--tickers" and cov["options"]["offline"] is True


def test_cli_batch_rerun_reuses_and_single_ticker_still_works(cli_batch, monkeypatch, capsys):
    out, _, _ = cli_batch
    calls = []
    real = cli._run_single
    monkeypatch.setattr(cli, "_run_single", lambda args: calls.append(args.ticker) or real(args))
    code = cli.main(["--tickers", f"TCS,{INSURER},TATATECH", "--offline", "--cache-dir", str(FIXTURES),
                     "--output-dir", str(out), "--no-pdf"])
    assert code == 0 and calls == []  # everything fresh; NOPE no longer on the list
    cov = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    assert [e["symbol"] for e in cov["tickers"]] == ["TCS", INSURER, "TATATECH"] and cov["counts"]["reused"] == 3
    capsys.readouterr()
    assert cli.main(["--ticker", INSURER, "--offline", "--cache-dir", str(FIXTURES), "--output-dir", str(out)]) == 3
    assert calls == [INSURER] and "BankNotSupported" in capsys.readouterr().err


def test_cli_ticker_level_retry_with_an_injected_network_error(tmp_path, monkeypatch):
    """The engine raises NetworkError on the first call for TCS; the batch goes on and retries it at the end."""
    real, seen, sleeps = cli.analyse, [], []

    def flaky(symbol, **kw):
        seen.append(symbol)
        if symbol == "TCS" and seen.count("TCS") == 1:
            raise NetworkError("Could not reach Screener.in (injected)")
        return real(symbol, **{**kw, "offline": True})

    monkeypatch.setattr(cli, "analyse", flaky)
    monkeypatch.setattr(batch, "_sleep", sleeps.append)
    code = cli.main(["--tickers", f"TCS,{INSURER}", "--cache-dir", str(FIXTURES), "--output-dir", str(tmp_path),
                     "--no-pdf"])
    cov = json.loads((tmp_path / "coverage.json").read_text(encoding="utf-8"))
    e = by_symbol(cov)
    assert seen == ["TCS", INSURER, "TCS"] and sleeps == [batch.NETWORK_RETRY_WAIT]
    assert e["TCS"]["status"] == "ok" and e["TCS"]["attempts"] == 2 and e[INSURER]["status"] == "rejected"
    assert code == 0


@pytest.mark.parametrize("argv, message", [
    (["--tickers", "TCS", "--render"], "--render works with --ticker only"),
    (["--tickers", "TCS", "--email", "a@b.c"], "--email works with --ticker only"),
    (["--watchlist", "/no/such/file.txt"], "cannot read"),
    (["--tickers", " , "], "no symbols given"),
    (["--ticker", "TCS", "--tickers", "TCS"], "not allowed with"),
    ([], "one of the arguments --ticker --tickers --watchlist is required"),
    (["--ticker", "TCS", "--render", "--refresh-if-new-results"], "cannot be combined with --render"),
])
def test_cli_usage_errors(argv, message, capsys, tmp_path):
    with pytest.raises(SystemExit) as exc:
        cli.main(argv + ["--output-dir", str(tmp_path)])
    assert exc.value.code == 2 and message in capsys.readouterr().err


def test_cli_watchlist_file(tmp_path, monkeypatch):
    wl = tmp_path / "w.txt"
    wl.write_text(f"# one insurer\n{INSURER} # an insurer: rejected\n", encoding="utf-8")
    code = cli.main(["--watchlist", str(wl), "--offline", "--cache-dir", str(FIXTURES), "--output-dir",
                     str(tmp_path / "out"), "--no-pdf"])
    cov = json.loads((tmp_path / "out" / "coverage.json").read_text(encoding="utf-8"))
    assert code == 0 and cov["counts"]["rejected"] == 1 and cov["options"]["source"] == str(wl)
