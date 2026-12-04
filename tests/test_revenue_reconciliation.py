"""Step 5: reconciliation lints on a revenue build's history (lint only: no block, no number changes)."""
import copy
import json
from pathlib import Path

import pytest

from equity_agent.analyst_inputs import parse_analyst_inputs
from equity_agent.pipeline import analyse
from equity_agent.revenue_build import (FX_REVENUE_LINT, HISTORY_KPI_LINT, build_revenue, reconciliation_lints)

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "tests" / "fixtures" / "agent"
SCREENER = ROOT / "tests" / "fixtures" / "screener"
LABELS = ["FY27E", "FY28E", "FY29E", "FY30E", "FY31E"]


def _data(sym):
    return json.loads((AGENT / f"{sym}_analyst_inputs.json").read_text(encoding="utf-8"))


def _build(sym, fin, data, **kw):
    return build_revenue(fin, parse_analyst_inputs(data, sym).revenue_build, LABELS, **kw)


def _recon(rb):
    return [x for x in rb.lint if x.startswith(("Revenue build history", "Revenue build currency check"))]


@pytest.mark.parametrize("sym", ["TCS", "ASIANPAINT", "MARUTI", "RELIANCE"])
def test_fixture_builds_reconcile(sym):
    """The sample builds raise neither lint, so the fixtures' warnings are what they were."""
    res = analyse(sym, cache_dir=SCREENER, offline=True, analyst_inputs_path=AGENT / f"{sym}_analyst_inputs.json")
    rb = res.drivers.revenue_build
    assert rb.provided and _recon(rb) == [] and reconciliation_lints(rb) == []


def test_tcs_history_is_actually_compared(fin_tcs):
    """Guard against a check that passes because it compares nothing: the TCS sample has the KPIs for two
    year-on-year comparisons per segment and they agree with revenue inside the limit."""
    rb = _build("TCS", fin_tcs, _data("TCS"))
    tpl = rb.tpl
    n = 0
    for s in rb.segments:
        for y in (2025, 2026):
            cur = {**{k: h[y] for k, h in rb.company.history.items()}, **{k: h[y] for k, h in s.history.items()}}
            last = {**{k: h[y - 1] for k, h in rb.company.history.items()},
                    **{k: h[y - 1] for k, h in s.history.items()}}
            implied = tpl.segment(s.kind).growth(cur, last)
            actual = s.history["revenue_cr"][y] / s.history["revenue_cr"][y - 1] - 1
            assert abs(implied - actual) <= HISTORY_KPI_LINT
            n += 1
    assert n == 2 * len(rb.segments) >= 4


def test_usd_revenue_times_usdinr_against_rupee_revenue(fin_tcs):
    data = _data("TCS")
    base = _build("TCS", fin_tcs, data)
    seg = data["revenue_build"]["segments"][0]
    name = seg["name"]
    # the base-year identity holds on the sample: US$ mn x Rs per US$ / 10 = Rs Cr, within 2%
    usd, inr = seg["kpis"]["usd_revenue_mn"]["history"]["FY26"], seg["kpis"]["revenue_cr"]["history"]["FY26"]
    rate = data["revenue_build"]["company_kpis"]["usdinr"]["history"]["FY26"]
    assert abs(usd * rate / 10 / inr - 1) <= FX_REVENUE_LINT

    off = copy.deepcopy(data)  # a US$ series for a wider perimeter: 10% too high in the base year
    off["revenue_build"]["segments"][0]["kpis"]["usd_revenue_mn"]["history"]["FY26"] = round(usd * 1.10)
    rb = _build("TCS", fin_tcs, off)
    fx = [x for x in rb.lint if x.startswith("Revenue build currency check")]
    assert len(fx) == 1 and name in fx[0] and "FY26" in fx[0] and "(+10.0%)" in fx[0]
    assert "US$ revenue x average USD/INR" in fx[0] and "the build is used as supplied" in fx[0]
    # the same slip also shows as a history gap for that segment (FY26 growth implied by the KPIs is too high)
    hist = [x for x in rb.lint if x.startswith("Revenue build history")]
    assert len(hist) == 1 and f"{name} FY26" in hist[0]
    assert rb.warnings == rb.lint  # passed on in summary.json warnings
    assert len(rb.revenue) == 5 and rb.provided  # lint only: the build still runs
    wrong_rate = copy.deepcopy(data)  # a year-end rate instead of the average, every year off by 5%
    for y, v in wrong_rate["revenue_build"]["company_kpis"]["usdinr"]["history"].items():
        wrong_rate["revenue_build"]["company_kpis"]["usdinr"]["history"][y] = round(v * 1.05, 2)
    rb2 = _build("TCS", fin_tcs, wrong_rate)
    fx2 = [x for x in rb2.lint if x.startswith("Revenue build currency check")]
    assert len(fx2) == 1 and all(s.name in fx2[0] for s in rb2.segments if s.kind != "other")
    assert not [x for x in rb2.lint if x.startswith("Revenue build history")]  # growth is unaffected by a level
    assert _recon(base) == []


def test_historical_kpis_against_segment_revenue_growth(fin_asian):
    data = _data("ASIANPAINT")
    seg = data["revenue_build"]["segments"][0]
    off = copy.deepcopy(data)
    k = off["revenue_build"]["segments"][0]["kpis"]
    k["volume_growth"]["history"]["FY26"] = k["volume_growth"]["history"]["FY26"] + 0.06  # 6 points too high
    rb = _build("ASIANPAINT", fin_asian, off)
    hist = [x for x in rb.lint if x.startswith("Revenue build history")]
    assert len(hist) == 1 and f"{seg['name']} FY26 KPIs" in hist[0] and "vs revenue" in hist[0]
    assert "by more than 2%" in hist[0]
    assert not [x for x in rb.lint if x.startswith("Revenue build currency check")]  # no US$ series here
    # forecasts do not depend on historical growth KPIs: the lint changes no number
    clean = _build("ASIANPAINT", fin_asian, data)
    assert rb.revenue == clean.revenue and rb.growth == clean.growth
    assert _recon(clean) == []


def test_lints_never_block_and_skip_what_cannot_be_compared(fin_asian):
    data = copy.deepcopy(_data("ASIANPAINT"))
    for seg in data["revenue_build"]["segments"]:  # history KPIs for the base year and two much earlier years only
        for key, e in seg["kpis"].items():
            if key == "revenue_cr":
                continue
            years = sorted(e["history"])
            for y in years[:-1]:
                e["history"].pop(y)
            e["history"]["FY20"] = 0.05
            e["history"]["FY18"] = 0.05
    rb = _build("ASIANPAINT", fin_asian, data)  # valid: three reported years including the base year
    hist = [x for x in rb.lint if x.startswith("Revenue build history")]
    # only FY26 has both the KPIs and the previous year's revenue; FY25's KPIs are missing and are skipped
    assert all("FY25" not in x for x in hist)
    assert reconciliation_lints(build_revenue(fin_asian, None, LABELS)) == []  # no build, no lint


def test_lints_reach_the_summary_as_warnings_without_moving_the_model(tmp_path):
    from equity_agent.pipeline import summary_dict

    data = _data("TCS")
    seg = data["revenue_build"]["segments"][0]
    seg["kpis"]["usd_revenue_mn"]["history"]["FY25"] = round(seg["kpis"]["usd_revenue_mn"]["history"]["FY25"] * 0.9)
    p = tmp_path / "TCS_analyst_inputs.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    off = analyse("TCS", cache_dir=SCREENER, offline=True, analyst_inputs_path=p)
    clean = analyse("TCS", cache_dir=SCREENER, offline=True, analyst_inputs_path=AGENT / "TCS_analyst_inputs.json")
    s_off, s_clean = summary_dict(off), summary_dict(clean)
    assert any(w.startswith("Revenue build history") for w in s_off["warnings"])
    assert not any(w.startswith("Revenue build history") for w in s_clean["warnings"])
    # FY25 is not the base year, so the forecast and the valuation are identical
    assert s_off["valuation"] == s_clean["valuation"]
    assert s_off["revenue_build"]["revenue_cr"] == s_clean["revenue_build"]["revenue_cr"]
