"""Step 6: recorded guidance scored against reported Screener figures (met / beaten / missed / not scored)."""
import json

import pytest

from equity_agent import history
from equity_agent.analyst_inputs import GUIDANCE_METRICS, parse_analyst_inputs
from equity_agent.guidance_score import (HIGHER_IS_BETTER, TWO_SIDED, actual_for, for_run, merge_entries, one_line,
                                         score_entry, score_guidance, track_record)

SRC = {"type": "concall", "title": "SAMPLE earnings call (test data, not a real document)", "document": "SAMPLE transcript", "date": "2025-04-10"}


def g(metric, period, unit="pct", label=None, **kw):
    e = {"metric": metric, "period": period, "unit": unit, "date_given": "2025-04-10", "source": SRC, **kw}
    if label:
        e["label"] = label
    return e


def norm(*entries):
    return parse_analyst_inputs({"symbol": "TCS", "guidance": list(entries)}, "TCS").guidance_record()


def test_scoreable_metrics_are_exactly_the_engines():
    assert set(HIGHER_IS_BETTER + TWO_SIDED) == set(GUIDANCE_METRICS)


def test_annual_actuals_are_reported_screener_numbers(fin_tcs):
    f = fin_tcs
    i = f.years.index(2026)
    assert actual_for(f, "revenue", "cr", "FY26") == (267021.0, "Mar 2026")
    assert actual_for(f, "revenue_growth", "pct", "FY26")[0] == pytest.approx(267021.0 / 255324.0 - 1)
    assert actual_for(f, "ebitda_margin", "pct", "FY26")[0] == pytest.approx(f.lines["ebitda"][i] / 267021.0)
    assert actual_for(f, "capex", "cr", "FY26")[0] == 4146.0
    assert actual_for(f, "capex", "pct_of_revenue", "FY26")[0] == pytest.approx(4146.0 / 267021.0)
    assert actual_for(f, "tax_rate", "pct", "FY26")[0] == pytest.approx(f.lines["tax_rate"][i])
    assert actual_for(f, "net_profit", "cr", "FY26")[0] == f.lines["net_profit"][i]


def test_interim_actuals_sum_reported_quarters(fin_tcs):
    f = fin_tcs  # March year-end; quarterly table ends at Sep 2026 (Q2 FY27)
    assert actual_for(f, "revenue", "cr", "Q2 FY27") == (73188.0, "Sep 2026")
    assert actual_for(f, "revenue", "cr", "H1 FY27") == (72275.0 + 73188.0, "Jun 2026 + Sep 2026")
    growth, label = actual_for(f, "revenue_growth", "pct", "Q1 FY27")
    q = dict(zip(f.quarter_labels, f.quarters["sales"]))
    assert label == "Jun 2026" and growth == pytest.approx(q["Jun 2026"] / q["Jun 2025"] - 1)
    margin, _ = actual_for(f, "ebitda_margin", "pct", "9M FY26")
    e = dict(zip(f.quarter_labels, f.quarters["ebitda"]))
    labs = ("Jun 2025", "Sep 2025", "Dec 2025")
    assert margin == pytest.approx(sum(e[x] for x in labs) / sum(q[x] for x in labs))


def test_range_met_beaten_missed_and_by_how_much(fin_tcs):
    actual = 267021.0 / 255324.0 - 1  # 4.58%
    met, beaten, missed = [score_entry(x, fin_tcs) for x in norm(
        g("revenue_growth", "FY26", low=0.04, high=0.05, id="a"),
        g("revenue_growth", "FY26", low=0.02, high=0.03, id="b", label="Constant-currency growth"),
        g("revenue_growth", "FY26", low=0.06, high=0.08, id="c", label="Reported growth"))]
    assert (met["status"], met["direction"], met["difference"]) == ("met", "within", 0.0)
    assert beaten["status"] == "beaten" and beaten["difference"] == pytest.approx(actual - 0.03, abs=1e-6)
    assert missed["status"] == "missed" and missed["direction"] == "below"
    assert missed["difference"] == pytest.approx(actual - 0.06, abs=1e-6) and missed["difference_pct"] is None
    assert missed["actual"] == pytest.approx(actual, abs=1e-6) and missed["actual_period"] == "Mar 2026"


def test_point_value_uses_a_tolerance(fin_tcs):
    actual = 267021.0 / 255324.0 - 1
    near, far = [score_entry(x, fin_tcs) for x in norm(
        g("revenue_growth", "FY26", value=round(actual + 0.004, 4), id="a"),
        g("revenue_growth", "FY26", value=round(actual + 0.02, 4), id="b", label="x"))]
    assert near["status"] == "met" and far["status"] == "missed"
    assert far["difference"] == pytest.approx(-0.02, abs=1e-4)
    cr_met, cr_beat = [score_entry(x, fin_tcs) for x in norm(
        g("revenue", "FY26", unit="cr", value=265000.0, id="a"),
        g("revenue", "FY26", unit="cr", value=250000.0, id="b", label="x"))]
    assert cr_met["status"] == "met"  # within 2%
    assert cr_beat["status"] == "beaten" and cr_beat["difference"] == 17021.0
    assert cr_beat["difference_pct"] == pytest.approx(17021.0 / 250000.0, abs=1e-6)
    wide = score_entry(norm(g("revenue_growth", "FY26", value=round(actual + 0.02, 4)))[0], fin_tcs,
                       {"point_tolerance_pp": 0.03})
    assert wide["status"] == "met"


def test_capex_and_tax_rate_have_no_better_side(fin_tcs):
    low_capex, high_tax = [score_entry(x, fin_tcs) for x in norm(
        g("capex", "FY26", unit="cr", low=5000.0, high=6000.0),
        g("tax_rate", "FY26", low=0.20, high=0.22))]
    assert (low_capex["status"], low_capex["direction"]) == ("missed", "below")
    assert (high_tax["status"], high_tax["direction"]) == ("missed", "above")


def test_not_scored_entries_are_listed_with_the_reason(fin_tcs):
    scores = score_guidance(norm(
        g("revenue_growth", "FY27", low=0.05, high=0.07),
        g("revenue", "Q3 FY27", unit="cr", value=75000.0),
        g("capex", "H1 FY27", unit="cr", value=2000.0),
        g("other", "FY26", unit="people", label="Net headcount addition", value=40000),
        g("revenue", "Q1 FY20", unit="cr", value=1.0, label="old"),
        g("revenue_growth", "Q2 FY24", value=0.05, label="no year-earlier quarter")), fin_tcs)
    by = {(e["metric"], e["period"]): e for e in scores["entries"]}
    assert len(scores["entries"]) == 6 and all(e["status"] == "not_scored" for e in scores["entries"])
    assert "not reported yet (latest reported year FY26)" in by[("revenue_growth", "FY27")]["reason"]
    assert "not reported yet (latest reported quarter Sep 2026)" in by[("revenue", "Q3 FY27")]["reason"]
    assert "no capex" in by[("capex", "H1 FY27")]["reason"]
    assert "Not a metric the engine reports" in by[("other", "FY26")]["reason"]
    assert "not in Screener's quarterly table" in by[("revenue", "Q1 FY20")]["reason"]
    assert "year-earlier quarters" in by[("revenue_growth", "Q2 FY24")]["reason"]
    assert scores["track_record"] == {"entries": 6, "scored": 0, "met": 0, "beaten": 0, "missed": 0,
                                      "not_scored": 6, "hit_rate": None, "average_miss_pp": None,
                                      "average_miss_pct": None}


def test_track_record_counts_and_average_miss(fin_tcs):
    scores = score_guidance(norm(
        g("revenue_growth", "FY26", low=0.04, high=0.05),  # met
        g("ebitda_margin", "FY26", low=0.10, high=0.12),  # beaten
        g("revenue_growth", "FY25", low=0.10, high=0.12),  # missed
        g("tax_rate", "FY26", low=0.20, high=0.22),  # missed (above)
        g("revenue", "FY26", unit="cr", value=300000.0),  # missed by 11%
        g("revenue_growth", "FY27", low=0.05, high=0.07)), fin_tcs)  # not yet reported
    tr = scores["track_record"]
    assert (tr["entries"], tr["scored"], tr["met"], tr["beaten"], tr["missed"], tr["not_scored"]) == (6, 5, 1, 1, 3, 1)
    assert tr["hit_rate"] == 0.4
    pp = [abs(e["difference"]) for e in scores["entries"] if e["status"] == "missed" and e["unit"] == "pct"]
    assert len(pp) == 2 and tr["average_miss_pp"] == pytest.approx(sum(pp) / 2, abs=1e-6)
    assert tr["average_miss_pct"] == pytest.approx(1 - 267021.0 / 300000.0, abs=1e-6)
    assert one_line(tr).startswith("5 scored: 1 met, 1 beaten, 3 missed (avg miss ") and "1 not scored" in one_line(tr)
    assert one_line(track_record([])) == "" and one_line(None) == ""
    json.dumps(scores)


def test_this_runs_statement_wins_over_the_history_log():
    old = [{"metric": "revenue_growth", "label": "Revenue growth", "period": "FY26", "low": 0.1, "high": 0.2,
            "recorded_on": "2025-05-01"}]
    new = [{"metric": "revenue_growth", "label": "Revenue growth", "period": "FY26", "low": 0.04, "high": 0.05},
           {"metric": "capex", "label": "Capex", "period": "FY26", "value": 1.0}]
    merged = merge_entries(old, new)
    assert len(merged) == 2 and merged[1]["low"] == 0.04 and merged[1]["recorded_on"] is None


def test_guidance_recorded_in_history_is_scored_once_the_period_is_reported(tmp_path, monkeypatch, res_tcs):
    """A final render stored FY26 and FY27 guidance; this run (no analyst inputs) reports FY26: one entry is
    scored from the history file, the other is listed as not scored. The model is untouched."""
    monkeypatch.delenv(history.HISTORY_ENV, raising=False)
    monkeypatch.setenv(history.RUN_LOG_DIR_ENV, str(tmp_path / "log"))
    rec = {"date": "2025-05-02", "symbol": "TCS", "price": 3400.0, "target": 3900.0, "rating": "ADD",
           "estimates": {}, "guidance": norm(g("revenue_growth", "FY26", low=0.06, high=0.08),
                                             g("ebitda_margin", "FY27", low=0.26, high=0.28))}
    history.append(history.history_path(tmp_path, "TCS"), rec)
    before = (res_tcs.valuation.target_price, list(res_tcs.forecast.lines["sales"]))
    scores = for_run(res_tcs, tmp_path)
    assert (res_tcs.valuation.target_price, list(res_tcs.forecast.lines["sales"])) == before
    by = {e["period"]: e for e in scores["entries"]}
    assert by["FY26"]["status"] == "missed" and by["FY26"]["recorded_on"] == "2025-05-02"
    assert by["FY27"]["status"] == "not_scored"
    assert scores["track_record"]["scored"] == 1 and scores["track_record"]["missed"] == 1
    monkeypatch.setenv(history.HISTORY_ENV, "1")  # history off: nothing is read
    assert for_run(res_tcs, tmp_path)["entries"] == []


def test_summary_and_research_pack_carry_the_scores(tmp_path, fixtures_dir):
    from equity_agent.pipeline import analyse, summary_dict, write_outputs

    ai = tmp_path / "TCS_analyst_inputs.json"
    ai.write_text(json.dumps({"symbol": "TCS", "guidance": [
        g("revenue_growth", "FY26", low=0.04, high=0.05), g("other", "FY27", unit="people", label="Hiring", value=1)]}))
    base = analyse("TCS", cache_dir=fixtures_dir, offline=True)
    res = analyse("TCS", cache_dir=fixtures_dir, offline=True, analyst_inputs_path=ai)
    assert res.valuation.target_price == base.valuation.target_price  # guidance never changes the model
    write_outputs(res, tmp_path, make_pdf=False)
    summ = json.loads((tmp_path / "TCS_summary.json").read_text(encoding="utf-8"))
    tr = summ["guidance_scoring"]["track_record"]
    assert (tr["scored"], tr["met"], tr["not_scored"]) == (1, 1, 1)
    assert [e["status"] for e in summ["guidance_scoring"]["entries"]] == ["met", "not_scored"]
    assert summ["latest_quarter"] == "Sep 2026" and set(summ["estimates"]) == {"FY27E", "FY28E"}
    assert set(summ["estimates"]["FY27E"]) == {"revenue_cr", "ebitda_cr", "eps"}
    pack = json.loads((tmp_path / "TCS_research_pack.json").read_text(encoding="utf-8"))
    assert pack["guidance_scoring"]["track_record"]["met"] == 1
    assert summary_dict(base)["guidance_scoring"] is None  # not written yet: nothing scored
