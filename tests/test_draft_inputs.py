"""Step 5: <SYMBOL>_analyst_inputs.draft.json, pre-filled from results filings and never read by the engine."""
import copy
import json
import shutil
from pathlib import Path

import pytest

from equity_agent.analyst_inputs import load_analyst_inputs, parse_analyst_inputs, validate_analyst_inputs
from equity_agent.draft_inputs import build_draft, draft_filename, is_draft, is_draft_path
from equity_agent.errors import InputValidationError
from equity_agent.filings import FilingStore, segment_history
from equity_agent.pipeline import analyse, summary_dict
from equity_agent.research_pack import build_research_pack

ROOT = Path(__file__).resolve().parents[1]
FILINGS = ROOT / "tests" / "fixtures" / "filings"
SCREENER = ROOT / "tests" / "fixtures" / "screener"
AGENT = ROOT / "tests" / "fixtures" / "agent"
LABELS = ["FY27E", "FY28E", "FY29E", "FY30E", "FY31E"]


def _res(sym, **kw):
    return analyse(sym, cache_dir=SCREENER, offline=True, filings_dir=FILINGS / sym, **kw)


@pytest.fixture(scope="module")
def res_tcs_filings():
    return _res("TCS")


@pytest.fixture(scope="module")
def res_reliance_filings():
    return _res("RELIANCE")


def test_tcs_draft_history_is_filled_and_reconciles(res_tcs_filings):
    d = res_tcs_filings.draft_inputs
    assert d["symbol"] == "TCS" and d["draft"] is True and is_draft(d)
    meta = d["_draft"]
    assert meta["template"] == "it_services" and meta["base_year"] == "FY26"
    assert meta["history_years"] == ["FY24", "FY25", "FY26"]
    assert meta["history_complete"] is True and meta["base_year_reconciles"] is True
    assert [r["gap_to_reported"] for r in meta["reconciliation"]] == [0.0, 0.0, 0.0]  # within 2%: exact here
    rb = d["revenue_build"]
    assert rb["template"] == "it_services" and len(rb["segments"]) == 6
    bfsi = rb["segments"][0]
    assert bfsi["name"] == "Banking, Financial Services and Insurance"
    assert bfsi["kpis"]["revenue_cr"]["history"] == {"FY24": 90928.0, "FY25": 94597.0, "FY26": 103363.0}
    total = sum(s["kpis"]["revenue_cr"]["history"]["FY26"] for s in rb["segments"])
    assert total == res_tcs_filings.fin.lines["sales"][-1] == 267021.0
    assert bfsi["_reported"]["result_cr"]["FY26"] == 27011.0


def test_draft_history_is_sourced_and_forecasts_are_empty(res_tcs_filings):
    from equity_agent.analyst_inputs import source_errors

    rb = res_tcs_filings.draft_inputs["revenue_build"]
    for seg in rb["segments"]:
        src = seg["kpis"]["revenue_cr"]["source"]
        assert source_errors(src, "x") == []  # a valid analyst-input source as it stands
        assert src["type"] == "exchange_filing" and src["date"] == "2026-04-09"
        assert src["url"].startswith("https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_")
        assert sorted(src["filings"]) == ["FY24", "FY25", "FY26"]
        assert "forecast" not in seg["kpis"]["revenue_cr"]
        cc = seg["kpis"]["cc_growth"]  # a KPI the filings do not carry: left for the host agent
        assert cc["history"] == {} and cc["source"] is None
        assert cc["forecast"] == {"FY27": None, "FY28": None, "FY29": None, "FY30": None, "FY31": None}
        assert seg["kpis"]["usd_revenue_mn"]["history"] == {} and "forecast" not in seg["kpis"]["usd_revenue_mn"]
    assert set(rb["company_kpis"]) == {"cross_currency", "usdinr", "headcount", "revenue_per_employee_lakh"}
    assert all(v["history"] == {} and v["source"] is None for v in rb["company_kpis"].values())


def test_reliance_draft_says_it_does_not_reconcile(res_reliance_filings):
    meta = res_reliance_filings.draft_inputs["_draft"]
    assert meta["template"] == "multi_segment" and meta["history_complete"] is True
    assert meta["base_year_reconciles"] is False
    base = meta["reconciliation"][-1]
    assert base["fiscal_year"] == "FY26" and base["segment_total_cr"] == 1314033.0
    assert base["reported_revenue_cr"] == 1055780.0 and base["inter_segment_revenue_cr"] == 138114.0
    assert base["gap_to_reported"] == pytest.approx(-0.2446, abs=1e-4) and base["within_tolerance"] is False
    assert "gross of inter-segment sales" in meta["todo"][0] and "-24.5%" in meta["todo"][0]
    # figures are copied as filed, not netted or scaled
    o2c = res_reliance_filings.draft_inputs["revenue_build"]["segments"][0]
    assert o2c["name"] == "Oil to Chemicals (O2C)" and o2c["kpis"]["revenue_cr"]["history"]["FY26"] == 662401.0
    assert set(o2c["kpis"]) == {"revenue_cr", "revenue_growth", "ebitda_margin"}


def test_no_draft_without_sourced_history(res_tcs, fin_tcs):
    assert res_tcs.draft_inputs is None  # no filings supplied
    assert _res("MARUTI").draft_inputs is None and _res("ASIANPAINT").draft_inputs is None  # single segment
    assert build_draft(fin_tcs, None, "it_services", LABELS) is None
    filings, _ = FilingStore(FILINGS / "RELIANCE", "RELIANCE").load()
    hist = segment_history(filings, True)
    older = copy.copy(fin_tcs)
    older.years = [y - 10 for y in fin_tcs.years]  # no reported year matches the filings
    assert build_draft(older, hist, "it_services", LABELS) is None


def test_partial_history_is_flagged(fin_tcs):
    filings, _ = FilingStore(FILINGS / "TCS", "TCS").load()
    hist = segment_history([f for f in filings if f.annual.fiscal_year == 2025], True)
    d = build_draft(fin_tcs, hist, "it_services", LABELS, today="2026-12-04")
    meta = d["_draft"]
    assert d["as_of"] == "2026-12-04" and meta["history_years"] == ["FY25"]
    assert meta["history_complete"] is False and meta["base_year_reconciles"] is False
    assert any("missing for FY24, FY26" in t for t in meta["todo"])
    assert any("No segment figures for the base year FY26" in t for t in meta["todo"])


def test_generic_sector_is_offered_the_multi_segment_template(fin_tcs):
    filings, _ = FilingStore(FILINGS / "TCS", "TCS").load()
    d = build_draft(fin_tcs, segment_history(filings, True), "generic", LABELS)
    assert d["revenue_build"]["template"] == "multi_segment" and "company_kpis" not in d["revenue_build"]
    assert any("detected the generic template" in t for t in d["_draft"]["todo"])


# --------------------------------------------------------------------------- #
# the engine never reads a draft
# --------------------------------------------------------------------------- #
def test_validation_rejects_draft_markers(res_tcs_filings):
    errs = validate_analyst_inputs(res_tcs_filings.draft_inputs, "TCS")
    assert len(errs) == 1 and "still a draft" in errs[0]
    confirmed = json.loads((AGENT / "TCS_analyst_inputs.json").read_text(encoding="utf-8"))
    assert validate_analyst_inputs(confirmed, "TCS") == []
    for marker in ({"draft": True}, {"draft": False}, {"_draft": {}}):
        with pytest.raises(InputValidationError, match="still a draft"):
            parse_analyst_inputs({**confirmed, **marker}, "TCS")


def test_draft_path_is_never_loaded(tmp_path):
    good = (AGENT / "TCS_analyst_inputs.json").read_text(encoding="utf-8")
    p = tmp_path / draft_filename("tcs")
    assert p.name == "TCS_analyst_inputs.draft.json" and is_draft_path(p)
    p.write_text(good, encoding="utf-8")  # even a complete, valid file is refused under the draft name
    with pytest.raises(InputValidationError, match="is a draft and is never read"):
        load_analyst_inputs(p, "TCS")
    with pytest.raises(InputValidationError):
        analyse("TCS", cache_dir=SCREENER, offline=True, analyst_inputs_path=p)


def test_no_draft_when_a_revenue_build_is_already_supplied():
    res = _res("TCS", analyst_inputs_path=AGENT / "TCS_analyst_inputs.json")
    assert res.segment_history and res.draft_inputs is None
    pack = build_research_pack(res)["analyst_inputs_draft"]
    assert pack["written"] is False and "already supplied" in pack["reason"]


def test_draft_changes_no_number(res_tcs, res_tcs_filings):
    a, b = summary_dict(res_tcs), summary_dict(res_tcs_filings)
    for key in ("valuation", "revenue_build", "flags", "latest_year", "warnings", "analyst_inputs"):
        assert a[key] == b[key], key
    assert res_tcs_filings.forecast.lines == res_tcs.forecast.lines


def test_research_pack_mentions_the_draft(res_tcs, res_tcs_filings):
    block = build_research_pack(res_tcs_filings)["analyst_inputs_draft"]
    assert block["written"] is True and block["file"] == "TCS_analyst_inputs.draft.json"
    assert "never reads the draft" in block["how_to_use"] and block["content"]["draft"] is True
    assert block["todo"][-1].startswith("When complete: delete")
    none = build_research_pack(res_tcs)["analyst_inputs_draft"]
    assert none == {"file": None, "written": False,
                    "reason": "No draft written: no sourced segment history (see segments_reported.how_to_add)."}


def test_cli_writes_the_draft_from_a_supplied_filing(tmp_path, capsys):
    """--fetch-filing with local files: stored in the cache, draft written, a later run without filings removes
    the stale draft, and a draft passed as analyst inputs exits 6."""
    import generate_equity_report

    cache, out = tmp_path / "cache", tmp_path / "out"
    shutil.copytree(SCREENER / "TATATECH", cache / "TATATECH")
    args = ["--ticker", "TATATECH", "--offline", "--no-pdf", "--cache-dir", str(cache), "--output-dir", str(out)]
    files = sorted((FILINGS / "TATATECH").glob("*.xml"))
    code = generate_equity_report.main(args + [x for f in files for x in ("--fetch-filing", str(f))])
    assert code == 0
    assert len(list((cache / "TATATECH" / "filings").glob("*.xml"))) == 3
    draft_path = out / "TATATECH_analyst_inputs.draft.json"
    draft = json.loads(draft_path.read_text(encoding="utf-8"))
    assert draft["draft"] is True and draft["_draft"]["base_year_reconciles"] is True
    assert [s["name"] for s in draft["revenue_build"]["segments"]] == ["Services segment",
                                                                      "Technology solutions segment"]
    assert not (out / "TATATECH_analyst_inputs.json").exists()  # the engine did not confirm anything
    summary = json.loads((out / "TATATECH_summary.json").read_text(encoding="utf-8"))
    assert summary["files"]["analyst_inputs_draft"] == str(draft_path) and summary["analyst_inputs"] is None
    pack = json.loads((out / "TATATECH_research_pack.json").read_text(encoding="utf-8"))
    assert pack["analyst_inputs_draft"]["written"] is True and pack["segments_reported"]["available"] is True
    assert "Draft:" in capsys.readouterr().out
    target = summary["valuation"]["target_price"]

    # the draft passed as analyst inputs is refused (exit 6), whatever its content
    assert generate_equity_report.main(args + ["--analyst-inputs", str(draft_path)]) == 6

    # same numbers as a run without filings; the stale draft is removed
    shutil.rmtree(cache / "TATATECH" / "filings")
    assert generate_equity_report.main(args) == 0
    assert not draft_path.exists()
    plain = json.loads((out / "TATATECH_summary.json").read_text(encoding="utf-8"))
    assert plain["valuation"]["target_price"] == target and plain["files"]["analyst_inputs_draft"] is None


def test_cli_offline_refuses_to_download(tmp_path):
    import generate_equity_report

    code = generate_equity_report.main(
        ["--ticker", "TATATECH", "--offline", "--no-pdf", "--cache-dir", str(SCREENER), "--output-dir", str(tmp_path),
         "--fetch-filing", "https://nsearchives.nseindia.com/corporate/xbrl/x.xml"])
    assert code == 5 and not (SCREENER / "TATATECH" / "filings").exists()


def _shp_xml_for(symbol: str, as_of: str, pledged: int, promoter: int = 100000) -> bytes:
    text = (FILINGS / "shareholding" / "SHP_1763386_04122026051332_WEB.xml").read_text(encoding="utf-8")
    text = text.replace(">SIMPLEXINF<", f">{symbol}<").replace("2026-11-30", as_of)
    text = text.replace(">30200267<", f">{promoter}<").replace(">9421636<", f">{pledged}<")
    return text.encode("utf-8")


def test_draft_with_both_segments_and_pledge_and_pledge_only_single_segment(tmp_path):
    import generate_equity_report

    # 1. Single-segment company (ASIANPAINT): shareholding filings alone write a valid pledge-only draft
    ap_dir = tmp_path / "asian_filings"
    shutil.copytree(FILINGS / "ASIANPAINT", ap_dir)
    (ap_dir / "SHP_AP_JUN.xml").write_bytes(_shp_xml_for("ASIANPAINT", "2026-06-30", 5000, 100000))
    (ap_dir / "SHP_AP_SEP.xml").write_bytes(_shp_xml_for("ASIANPAINT", "2026-09-30", 7500, 100000))

    res_ap = analyse("ASIANPAINT", cache_dir=SCREENER, offline=True, filings_dir=ap_dir)
    d_ap = res_ap.draft_inputs
    assert d_ap is not None and d_ap["draft"] is True and "revenue_build" not in d_ap
    assert d_ap["promoter_pledge"]["pledged_share"] == pytest.approx(0.075)
    assert d_ap["promoter_pledge"]["previous_share"] == pytest.approx(0.05)
    assert d_ap["promoter_pledge"]["previous_as_of"] == "2026-06-30"
    assert d_ap["_draft"]["promoter_pledge_prefilled"] is True
    assert d_ap["_draft"]["todo"][-1].startswith("When complete: delete")
    # stripping draft markers produces an immediately valid analyst_inputs.json
    confirmed = {k: v for k, v in d_ap.items() if k not in ("draft", "_draft")}
    assert validate_analyst_inputs(confirmed, "ASIANPAINT") == []

    pack_ap = build_research_pack(res_ap)
    assert pack_ap["pledge_filings"]["available"] is True and pack_ap["pledge_filings"]["count"] == 2
    assert pack_ap["pledge_filings"]["latest"]["pledged_share"] == pytest.approx(0.075)
    assert pack_ap["analyst_inputs_draft"]["written"] is True

    # 2. Multi-segment company (TATATECH) via CLI --fetch-filing <DIR>: writes both revenue_build and promoter_pledge
    incoming = tmp_path / "tata_incoming"
    shutil.copytree(FILINGS / "TATATECH", incoming)
    (incoming / "SHP_TATA_SEP.xml").write_bytes(_shp_xml_for("TATATECH", "2026-09-30", 11000, 100000))
    cache, out = tmp_path / "cache", tmp_path / "out"
    shutil.copytree(SCREENER / "TATATECH", cache / "TATATECH")
    code = generate_equity_report.main([
        "--ticker", "TATATECH", "--offline", "--no-pdf",
        "--cache-dir", str(cache), "--output-dir", str(out),
        "--fetch-filing", str(incoming),
    ])
    assert code == 0
    draft_tata = json.loads((out / "TATATECH_analyst_inputs.draft.json").read_text(encoding="utf-8"))
    assert "revenue_build" in draft_tata and "promoter_pledge" in draft_tata
    assert draft_tata["promoter_pledge"]["pledged_share"] == pytest.approx(0.11)
    assert draft_tata["_draft"]["todo"][-1].startswith("When complete: delete")
