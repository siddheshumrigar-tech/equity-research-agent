"""Earnings preview and recap notes (brief item 1). Offline, on two saved states of the TCS fixture (see
tests/coverage_helpers.py): the earlier state ends at Jun 2026, the full fixture shows Sep 2026."""
import json

import pytest
from pypdf import PdfReader

from equity_agent import cli, earnings_note, pipeline
from equity_agent import consensus as cons
from equity_agent.quarterly import fy1_anchor

from conftest import FIXTURES
from coverage_helpers import copy_fixture

SRC = {"type": "other", "title": "SAMPLE quarterly consensus page (test data, not research)",
       "url": "https://example.com/q", "date": "2026-10-01"}
QCONS = {"revenue_cr": 72500.0, "ebitda_cr": 19000.0, "eps": 33.0}


def run(*argv):
    return cli.main(list(argv))


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _rows(note):
    return {r["key"]: r for r in note["rows"]}


def _q(fin, key, label):
    return fin.quarters[key][fin.quarter_labels.index(label)]


def _expected_verdict(actual, est, tol):
    if abs(actual - est) <= tol + 1e-12:
        return "in line"
    return "beat" if actual > est else "miss"


@pytest.fixture(scope="module")
def flow(tmp_path_factory):
    """Draft + preview on the earlier state, then the results-day refresh with the recap on the full fixture."""
    tmp = tmp_path_factory.mktemp("earnings_note")
    out, cache = tmp / "out", tmp / "cache"
    out.mkdir()
    copy_fixture("TCS", cache, earlier=True)
    base = ["--ticker", "TCS", "--offline", "--cache-dir", str(cache), "--output-dir", str(out), "--no-pdf"]
    code_preview = run(*base, "--earnings-preview")
    preview = _json(out / "TCS_earnings_preview.json")
    early = pipeline.analyse("TCS", cache_dir=cache, offline=True)
    copy_fixture("TCS", cache)  # Screener now shows the next quarter
    code_recap = run(*base, "--refresh-if-new-results", "--earnings-recap")
    return {"out": out, "tmp": tmp, "preview": preview, "early": early, "codes": (code_preview, code_recap),
            "recap": _json(out / "TCS_earnings_recap.json"), "summary": _json(out / "TCS_summary.json")}


def test_quarter_helpers(res_tcs):
    fin = res_tcs.fin
    assert earnings_note.next_quarter("Jun 2026") == "Sep 2026" and earnings_note.next_quarter("Dec 2026") == "Mar 2027"
    assert earnings_note.next_quarter("TTM") is None
    assert [earnings_note.quarter_of_year(fin, q) for q in ("Jun 2026", "Sep 2026", "Dec 2026", "Mar 2027")] == [1, 2, 3, 4]
    assert earnings_note.fiscal_quarters(fin, "Dec 2026") == ["Jun 2026", "Sep 2026", "Dec 2026", "Mar 2027"]
    cfg = {"guidance_scoring": {"point_tolerance_rel": 0.02, "point_tolerance_pp": 0.005}}
    assert earnings_note.verdict(102.0, 100.0, "rel", cfg) == "in line"
    assert earnings_note.verdict(102.5, 100.0, "rel", cfg) == "beat"
    assert earnings_note.verdict(97.9, 100.0, "rel", cfg) == "miss"
    assert earnings_note.verdict(0.254, 0.25, "pp", cfg) == "in line"
    assert earnings_note.verdict(0.244, 0.25, "pp", cfg) == "miss"
    assert earnings_note.verdict(None, 100.0, "rel", cfg) == "n/a"


def test_preview_on_the_earlier_state(flow):
    p, fin = flow["preview"], flow["early"].fin
    assert flow["codes"][0] == 0
    assert (p["kind"], p["quarter"], p["fiscal_year"], p["quarter_of_year"]) == ("preview", "Sep 2026", "FY27", "Q2")
    assert p["report_stage"] == "draft" and p["symbol"] == "TCS"
    anchor, _ = fy1_anchor(fin)
    assert anchor is not None and anchor.reported == ["Jun 2026"]
    ly = _q(fin, "sales", "Sep 2025")
    rows = _rows(p)
    assert rows["revenue_cr"]["model"] == pytest.approx(ly * (1 + anchor.ytd_growth), rel=1e-9)
    assert rows["ebitda_cr"]["model"] == pytest.approx(ly * (1 + anchor.ytd_growth) * anchor.ytd_margin, rel=1e-9)
    assert rows["ebitda_margin"]["model"] == pytest.approx(anchor.ytd_margin, rel=1e-9)
    assert rows["revenue_cr"]["year_ago"] == ly
    assert rows["revenue_cr"]["yoy"] == pytest.approx(anchor.ytd_growth, rel=1e-9)
    assert all(r["actual"] is None and r["consensus"] is None and r["verdict_model"] is None for r in p["rows"])
    assert p["consensus_note"] == earnings_note.NO_CONSENSUS and p["consensus_source"] is None
    mb = p["model_basis"]
    assert mb["source"] == "this run's forecast" and mb["fiscal_year_estimate"] == "FY27E"
    assert mb["reported_ytd"] == ["Jun 2026"] and mb["remaining"] == ["Sep 2026", "Dec 2026", "Mar 2027"]
    assert mb["fy_estimates"]["revenue_cr"] == pytest.approx(flow["early"].forecast.lines["sales"][0])
    assert any(earnings_note.NO_CONSENSUS in line for line in p["text"])
    assert not (flow["out"] / "TCS_earnings_preview.pdf").exists()  # --no-pdf


def test_recap_after_new_results(flow):
    r, p = flow["recap"], flow["preview"]
    assert flow["codes"][1] == 0
    assert (r["kind"], r["quarter"], r["quarter_of_year"]) == ("recap", "Sep 2026", "Q2")
    assert flow["summary"]["latest_quarter"] == "Sep 2026"
    rows, prow = _rows(r), _rows(p)
    rev = rows["revenue_cr"]
    assert rev["actual"] == 73188.0
    assert rev["model"] == pytest.approx(prow["revenue_cr"]["model"], rel=1e-9)  # the preview's FY estimate
    assert rev["vs_model"] == pytest.approx(rev["actual"] / rev["model"] - 1)
    assert rev["verdict_model"] == _expected_verdict(rev["actual"], rev["model"], 0.02 * rev["model"])
    m = rows["ebitda_margin"]
    assert m["vs_model"] == pytest.approx(m["actual"] - m["model"])
    assert m["verdict_model"] == _expected_verdict(m["actual"], m["model"], 0.005)
    assert all(x["consensus"] is None and x["vs_consensus"] is None and x["verdict_consensus"] == "n/a"
               for x in r["rows"])
    assert r["consensus_note"] == earnings_note.NO_CONSENSUS
    assert any("No quarterly consensus" in line for line in r["text"])
    assert r["model_basis"]["source"].startswith("earnings preview of")
    wc = r["what_changed"]
    assert wc["latest_quarter"] == {"old": "Jun 2026", "new": "Sep 2026"} and wc["symbol"] == "TCS"
    assert any(line.startswith("What changed: Latest quarter: Jun 2026 -> Sep 2026") for line in r["text"])


def test_recap_estimate_sources(flow, res_tcs):
    """Without a preview the earlier result's FY estimate is used, but only one built before the quarter."""
    fy = flow["preview"]["model_basis"]["fy_estimates"]
    summary = flow["summary"]
    older = {"source": "summary", "as_of": "2026-08-01", "latest_quarter": "Jun 2026", "estimates": {"FY27E": fy}}
    note = earnings_note.build_recap(res_tcs, older, None, summary)
    assert _rows(note)["revenue_cr"]["model"] == pytest.approx(_rows(flow["preview"])["revenue_cr"]["model"], rel=1e-9)
    assert note["model_basis"]["source"].startswith("earlier result (summary of 2026-08-01")
    same = dict(older, latest_quarter="Sep 2026")  # built with the quarter already reported: not an estimate of it
    late = earnings_note.build_recap(res_tcs, same, None, summary)
    assert all(x["model"] is None for x in late["rows"])
    assert any(earnings_note.NO_ESTIMATE in n for n in late["notes"])


def test_recap_reads_the_quarters_own_preview(flow, tmp_path):
    """A preview of the next quarter replaces <SYM>_earnings_preview.json; the recap of Sep 2026 still finds the
    Sep 2026 preview in its per-quarter copy."""
    copy = flow["out"] / "TCS_earnings_preview_Sep_2026.json"
    assert _json(copy) == flow["preview"]
    assert earnings_note.load_preview(flow["out"], "TCS", "Sep 2026") == flow["preview"]
    assert earnings_note.load_preview(flow["out"], "TCS", "Dec 2026") is None
    out = tmp_path / "out"
    out.mkdir()
    copy_to = out / copy.name
    copy_to.write_text(copy.read_text(encoding="utf-8"), encoding="utf-8")
    later = dict(flow["preview"], quarter="Dec 2026", quarter_of_year="Q3")  # the next quarter's preview
    (out / "TCS_earnings_preview.json").write_text(json.dumps(later), encoding="utf-8")
    assert run("--ticker", "TCS", "--offline", "--cache-dir", str(FIXTURES), "--output-dir", str(out), "--no-pdf",
               "--earnings-recap") == 0
    r = _json(out / "TCS_earnings_recap.json")
    assert r["quarter"] == "Sep 2026" and r["model_basis"]["source"].startswith("earnings preview of")
    assert _rows(r)["revenue_cr"]["model"] == pytest.approx(_rows(flow["preview"])["revenue_cr"]["model"], rel=1e-9)


def test_note_failure_keeps_exit_0_and_is_recorded(tmp_path, monkeypatch):
    def boom(res):
        raise RuntimeError("note broke")

    monkeypatch.setattr(earnings_note, "build_preview", boom)
    out = tmp_path / "out"
    assert run("--ticker", "TCS", "--offline", "--cache-dir", str(FIXTURES), "--output-dir", str(out), "--no-pdf",
               "--earnings-preview") == 0
    summary = _json(out / "TCS_summary.json")
    assert summary["status"] == "ok"
    assert summary["earnings_note_error"] == {"kind": "preview", "error": "RuntimeError: note broke"}
    assert not (out / "TCS_earnings_preview.json").exists()


def test_recap_with_quarterly_consensus_and_no_earlier_state(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "TCS_analyst_inputs.json").write_text(json.dumps(
        {"symbol": "TCS", "consensus": {"as_of": "2026-10-01", "quarters": {"Sep 2026": QCONS}, "source": SRC}}),
        encoding="utf-8")
    assert run("--ticker", "TCS", "--offline", "--cache-dir", str(FIXTURES), "--output-dir", str(out), "--no-pdf",
               "--earnings-recap") == 0
    r = _json(out / "TCS_earnings_recap.json")
    rows = _rows(r)
    rev, margin = rows["revenue_cr"], rows["ebitda_margin"]
    assert rev["consensus"] == 72500.0 and rows["ebitda_cr"]["consensus"] == 19000.0 and rows["eps"]["consensus"] == 33.0
    assert margin["consensus"] == pytest.approx(19000.0 / 72500.0)
    assert rev["vs_consensus"] == pytest.approx(73188.0 / 72500.0 - 1)
    assert rev["verdict_consensus"] == _expected_verdict(73188.0, 72500.0, 0.02 * 72500.0)
    assert margin["verdict_consensus"] == _expected_verdict(margin["actual"], margin["consensus"], 0.005)
    assert r["consensus_note"] is None and "SAMPLE quarterly consensus page" in r["consensus_source"]
    assert "as of 2026-10-01" in r["consensus_source"]
    # no earlier state and no preview: no model estimate, said in the note
    assert all(x["model"] is None and x["verdict_model"] == "n/a" for x in r["rows"])
    assert any(earnings_note.NO_ESTIMATE in n for n in r["notes"]) and r["what_changed"] is None


def test_block_validation_of_quarters():
    ok = {"quarters": {"Sep 2026": QCONS}, "source": SRC}
    assert cons.block_errors(ok) == []  # quarters alone count as an estimate
    errs = cons.block_errors({"quarters": {"Q2 FY27": QCONS}, "source": SRC})
    assert any("consensus.quarters: 'Q2 FY27' must be a quarter like" in e for e in errs), errs
    assert any("unknown figure" in e for e in cons.block_errors({"quarters": {"Sep 2026": {"pat": 1}}, "source": SRC}))
    assert any("above 0" in e for e in cons.block_errors({"quarters": {"Sep 2026": {"revenue_cr": 0}}, "source": SRC}))
    assert any("must map a quarter" in e for e in cons.block_errors({"quarters": [1], "target": 10, "source": SRC}))
    assert "quarters" in cons.SCHEMA_EXAMPLE and cons.block_errors(dict(cons.SCHEMA_EXAMPLE, source=SRC, as_of="2026-10-01")) == []


def test_preview_pdf(flow):
    path = flow["tmp"] / "TCS_earnings_preview.pdf"
    from equity_agent.report.earnings_note import write_note_pdf

    write_note_pdf(path, flow["preview"], flow["early"])
    reader = PdfReader(str(path))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert len(reader.pages) == 1
    model = _rows(flow["preview"])["revenue_cr"]["model"]
    for needle in ("Earnings preview", "Sep 2026", f"{model:,.0f}", "DRAFT model", "not investment advice",
                   "No quarterly consensus on record"):
        assert needle in text, needle


@pytest.mark.parametrize("argv", [
    ["--tickers", "TCS,TATATECH", "--earnings-preview"],
    ["--watchlist", "w.txt", "--earnings-recap"],
    ["--ticker", "TCS", "--earnings-preview", "--refresh-if-new-results"],
    ["--ticker", "TCS", "--earnings-preview", "--earnings-recap"],
])
def test_flag_combinations_rejected(argv, tmp_path):
    with pytest.raises(SystemExit) as exc:
        run(*argv, "--offline", "--output-dir", str(tmp_path))
    assert exc.value.code == 2
