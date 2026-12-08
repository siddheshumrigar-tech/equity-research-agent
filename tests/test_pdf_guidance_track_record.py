"""Step 6: per-company PDF scored management guidance scorecard and prior-report track record
(industrial and lender reports)."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from pypdf import PdfReader

from equity_agent import history
from equity_agent.bank.pipeline import analyse_lender, write_lender_outputs
from equity_agent.checks import high_flags
from equity_agent.config import load_market_config
from equity_agent.narrative import load_narrative
from equity_agent.pipeline import analyse, write_outputs

from conftest import FIXTURES, ROOT
from lender_utils import LENDER_FIXTURES, SRC as LENDER_SRC, analyse_with, lender_cfg, lender_result

AGENT = ROOT / "tests" / "fixtures" / "agent"
MIN_FILL = 0.60
INDUSTRIAL_ONLY = ("Costs and working capital", "Working-capital", "working capital", "Cash generation",
                   "free cash flow", "Free cash flow", "EV/EBITDA", "EBITDA", "DCF", "WACC", "Capex", "capex",
                   "Enterprise value to equity value", "Reverse DCF", "ROCE", "ROIC")


def _flat_pdf(path: str | Path) -> str:
    reader = PdfReader(str(path))
    return re.sub(r"\s+", " ", " ".join(p.extract_text() or "" for p in reader.pages))


def _assert_layout_clean(res) -> PdfReader:
    lay = res.report_layout
    reader = PdfReader(res.pdf_path)
    assert len(lay) == len(reader.pages)
    skip = ({lay[-1]["page"]}
            | {p["page"] for p in lay if p["template"] == "contents"}
            | {p["page"] for p in lay if p["hard_break_after"] and p["template"] not in ("front", "contents")})
    thin = [(p["page"], p["fill"]) for p in lay if p["page"] not in skip and p["fill"] < MIN_FILL]
    assert not thin, (res.fin.symbol, thin)
    ends = [(p["page"], p["last_text"]) for p in lay if p["last"] == "heading"]
    assert not ends, (res.fin.symbol, ends)
    raw_text = "\n".join(p.extract_text() or "" for p in reader.pages)
    assert not re.search(r"(?<![\d.])-0\.0+%?(?![\d])", raw_text)
    assert not re.search(r"\b(nan|NaN|None|inf)\b", raw_text)
    return reader


def test_runs_without_guidance_or_history_render_neither_exhibit(built_tcs, built_tata_final, tmp_path):
    for res in (built_tcs, built_tata_final):
        assert "Management guidance scorecard: guided vs reported actuals" not in res.report_exhibits
        assert "Prior report revision and track record" not in res.report_exhibits

    lender = analyse_lender("AUBANK", cache_dir=LENDER_FIXTURES, offline=True, cfg=lender_cfg())
    write_lender_outputs(lender, tmp_path / "au_clean", make_pdf=True)
    assert "Management guidance scorecard: guided vs reported actuals" not in lender.report_exhibits
    assert "Prior report revision and track record" not in lender.report_exhibits
    _assert_layout_clean(lender)


def test_industrial_pdf_renders_scored_guidance_exhibit(tmp_path):
    src = {"type": "concall", "title": "SAMPLE Q4 concall (test fixture)", "document": "SAMPLE transcript",
           "date": "2025-04-15"}
    # FY26 TCS revenue growth is ~4.58% (267021 / 255324 - 1); set one entry to almost exact actual to test -0.0
    actual_growth = 267021.0 / 255324.0 - 1
    ai_path = tmp_path / "TCS_analyst_inputs.json"
    ai_path.write_text(json.dumps({
        "symbol": "TCS",
        "guidance": [
            {"id": "g1", "metric": "revenue_growth", "period": "FY26",
             "value": round(actual_growth + 0.0001, 4), "unit": "pct", "date_given": "2025-04-15", "source": src},
            {"id": "g2", "metric": "ebitda_margin", "period": "FY26",
             "low": 0.18, "high": 0.20, "unit": "pct", "date_given": "2025-04-15", "source": src},
            {"id": "g3", "metric": "revenue", "period": "FY26",
             "value": 300000.0, "unit": "cr", "date_given": "2025-04-15", "source": src},
            {"id": "g4", "metric": "revenue_growth", "period": "FY27",
             "low": 0.06, "high": 0.08, "unit": "pct", "date_given": "2026-04-15", "source": src},
        ],
    }), encoding="utf-8")

    res = analyse("TCS", cache_dir=FIXTURES, offline=True, analyst_inputs_path=ai_path)
    write_outputs(res, tmp_path / "out", make_pdf=True)
    _assert_layout_clean(res)

    assert "Management guidance scorecard: guided vs reported actuals" in res.report_exhibits
    text = _flat_pdf(res.pdf_path)
    for expected in (
        "Management guidance scorecard: guided vs reported actuals",
        "Period", "Metric", "Guided", "Reported Actual", "Outcome", "Variance / Reason",
        "Met", "Beaten", "Missed", "Not scored",
        "Scorecard: 1 met, 1 beaten, 1 missed, 1 not yet scored",
    ):
        assert expected in text, expected


def test_lender_pdf_renders_scored_guidance_exhibit(tmp_path):
    fin = lender_result("AUBANK").fin
    pat_fy26 = fin.lines["net_profit"][-1]
    pat_fy25 = fin.lines["net_profit"][-2]
    inputs = {
        "symbol": "AUBANK",
        "prepared_by": "test",
        "as_of": "2026-12-04",
        "guidance": [
            {"id": "g1", "metric": "net_profit", "period": "FY26",
             "value": round(pat_fy26 + 0.2, 2), "unit": "cr", "date_given": "2025-05-01", "source": LENDER_SRC},
            {"id": "g2", "metric": "net_profit", "period": "FY25",
             "value": round(pat_fy25 * 0.85, 2), "unit": "cr", "date_given": "2024-05-01", "source": LENDER_SRC},
            {"id": "g3", "metric": "tax_rate", "period": "FY26",
             "low": 0.10, "high": 0.14, "unit": "pct", "date_given": "2025-05-01", "source": LENDER_SRC},
            {"id": "g4", "metric": "net_profit", "period": "FY27",
             "value": round(pat_fy26 * 1.2, 2), "unit": "cr", "date_given": "2026-05-01", "source": LENDER_SRC},
        ],
    }
    res = analyse_with("AUBANK", inputs, tmp_path)
    write_lender_outputs(res, tmp_path / "out", make_pdf=True)
    _assert_layout_clean(res)

    assert "Management guidance scorecard: guided vs reported actuals" in res.report_exhibits
    text = _flat_pdf(res.pdf_path)
    for expected in (
        "Management guidance scorecard: guided vs reported actuals",
        "Period", "Metric", "Guided", "Reported Actual", "Outcome", "Variance / Reason",
        "Met", "Beaten", "Missed", "Not scored",
        "Scorecard: 1 met, 1 beaten, 1 missed, 1 not yet scored",
    ):
        assert expected in text, expected
    for word in INDUSTRIAL_ONLY:
        assert word not in text, word


def test_industrial_and_lender_pdf_prior_report_track_record(tmp_path, monkeypatch):
    monkeypatch.delenv(history.HISTORY_ENV, raising=False)
    monkeypatch.setenv(history.RUN_LOG_DIR_ENV, str(tmp_path / "runlog"))

    # Industrial: seed a prior history record at an earlier market close so return_since and direction are evaluated
    ind_out = tmp_path / "ind"
    cfg_cur = dict(load_market_config(), valuation_date="2026-11-16")
    r = analyse("TATATECH", cache_dir=FIXTURES, offline=True, cfg=cfg_cur,
                analyst_inputs_path=AGENT / "TATATECH_analyst_inputs.json")
    prior_date = r.market.price_dates[100]
    prior_price = r.market.price_close[100]
    y1, y2 = r.forecast.year_labels[:2]
    history.append(history.history_path(ind_out, "TATATECH"), {
        "date": prior_date,
        "price_date": prior_date,
        "symbol": "TATATECH",
        "price": round(float(prior_price), 2),
        "target": round(float(prior_price) * 1.15, 2),
        "rating": "ADD",
        "upside": 0.15,
        "estimates": {y1: {"revenue_cr": 5200.0, "ebitda_cr": 950.0, "eps": 18.0},
                      y2: {"revenue_cr": 5800.0, "ebitda_cr": 1080.0, "eps": 20.5}},
    })
    r.narrative = load_narrative(AGENT / "TATATECH_narrative.json", r, [f.code for f in high_flags(r.flags)])
    ind_res = write_outputs(r, ind_out, make_pdf=True)

    _assert_layout_clean(ind_res)
    assert "Prior report revision and track record" in ind_res.report_exhibits
    ind_text = _flat_pdf(ind_res.pdf_path)
    for s in ("Prior Report Revision & Track Record", prior_date, "Track record:", f"Revision vs {prior_date}"):
        assert s in ind_text, s
    assert ("Direction matched" in ind_text) or ("Direction missed" in ind_text)

    # Lender: seed a prior lender history record at an earlier market close, then render final AUBANK report
    len_out = tmp_path / "lender"
    len_out.mkdir(parents=True, exist_ok=True)
    lr = analyse_lender("AUBANK", cache_dir=LENDER_FIXTURES, offline=True, cfg=lender_cfg(valuation_date="2026-12-04"))
    au_prior_date = lr.market.price_dates[100]
    au_prior_price = lr.market.price_close[100]
    ly1, ly2 = lr.forecast.year_labels[:2]
    history.append(history.history_path(len_out, "AUBANK"), {
        "date": au_prior_date,
        "price_date": au_prior_date,
        "symbol": "AUBANK",
        "company_type": "lender",
        "price": round(float(au_prior_price), 2),
        "target": round(float(au_prior_price) * 1.18, 2),
        "rating": "BUY",
        "upside": 0.18,
        "estimates": {ly1: {"net_interest_income": 9000.0, "profit_attributable": 2500.0, "eps": 33.0, "bvps": 240.0},
                      ly2: {"net_interest_income": 10500.0, "profit_attributable": 3000.0, "eps": 40.0, "bvps": 275.0}},
    })
    nar_base = json.loads((AGENT / "AUBANK_narrative.json").read_text(encoding="utf-8"))
    nar_base["risks"][0]["shock"] = {"driver": "expense_ratio", "delta": 0.003, "years": ["FY27E", "FY28E"]}
    nar_path = len_out / "AUBANK_narrative.json"
    nar_path.write_text(json.dumps(nar_base), encoding="utf-8")
    lr.narrative = load_narrative(nar_path, lr, [f.code for f in high_flags(lr.flags)])
    len_res = write_lender_outputs(lr, len_out, make_pdf=True)

    _assert_layout_clean(len_res)
    assert "Prior report revision and track record" in len_res.report_exhibits
    len_text = _flat_pdf(len_res.pdf_path)
    for s in ("Prior Report Revision & Track Record", au_prior_date, "Track record:", f"Revision vs {au_prior_date}"):
        assert s in len_text, s
    assert ("Direction matched" in len_text) or ("Direction missed" in len_text)
    for word in INDUSTRIAL_ONLY:
        assert word not in len_text, word
