"""Lender summary, research pack, tokens and the result object the Excel and PDF steps will build on."""
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # so the file also runs as a script (snapshot)

from equity_agent.bank.pipeline import (LenderResult, build_lender_pack, lender_history_record, lender_summary_dict,
                                        lender_tokens, write_lender_outputs)
from lender_utils import LENDERS, ROOT, lender_result

SNAPSHOT = ROOT / "tests" / "fixtures" / "lenders_snapshot.json"


def _snapshot_row(res):
    v = res.valuation
    return {"kind": res.kind, "view": res.fin.view, "price": round(res.fin.price, 2),
            "cost_of_equity": round(v.ke, 6), "residual_income_value_12m": round(v.ri_value_12m, 2),
            "pb_value": round(v.pb_value, 2), "pe_value": round(v.pe_value, 2),
            "target_price": round(v.target_price, 2), "upside": round(v.upside, 4), "rating": v.rating,
            "bear_base_bull": [round(v.scenarios[s].target, 2) for s in ("bear", "base", "bull")],
            "eps_fy1_fy2": [round(x, 2) for x in res.forecast.lines["eps"][:2]],
            "roe_fy5": round(res.forecast.lines["roe"][-1], 4),
            "flags": sorted(f"{f.severity}:{f.code}" for f in res.flags)}


def test_snapshot_of_the_five_lenders():
    """Headline numbers on the fixtures at the valuation date 2026-12-04. Regenerate deliberately with
    ``python tests/test_bank_outputs.py`` when a modelling decision changes."""
    want = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    for sym in LENDERS:
        got = _snapshot_row(lender_result(sym))
        for key, x in want[sym].items():
            if isinstance(x, float):
                assert got[key] == pytest.approx(x, abs=0.011 if abs(x) > 5 else 2e-4), (sym, key)
            elif isinstance(x, list) and x and isinstance(x[0], float):
                assert got[key] == pytest.approx(x, abs=0.011), (sym, key)
            else:
                assert got[key] == x, (sym, key)


@pytest.mark.parametrize("sym", LENDERS)
def test_summary_has_the_industrial_top_level_shape_plus_lender_blocks(sym, res_tata):
    from equity_agent.pipeline import summary_dict

    res = lender_result(sym)
    s = lender_summary_dict(res)
    industrial = summary_dict(res_tata)
    # industrial-only keys: the revenue build, capital allocation, the health scores and the sector report's key
    # ratios and headline (lenders are listed in a sector report with the common fields only; they have no scores);
    # the coverage-mode keys (latest_quarter, estimates, guidance_scoring) are carried by lenders too
    shared = set(industrial) - {"revenue_build", "capital_allocation", "scores", "key_ratios", "headline"}
    assert shared <= set(s), shared - set(s)
    assert s["latest_quarter"] == res.fin.quarter_labels[-1] == "Sep 2026"
    assert list(s["estimates"]) == res.forecast.year_labels[:2]
    for i, lab in enumerate(res.forecast.year_labels[:2]):  # lender estimates: no revenue or EBITDA
        assert s["estimates"][lab] == {
            "net_interest_income": round(res.forecast.lines["nii"][i], 2),
            "profit_attributable": round(res.forecast.lines["profit_attributable"][i], 2),
            "eps": round(res.forecast.lines["eps"][i], 2), "bvps": round(res.forecast.lines["bvps"][i], 2)}
    assert "guidance_scoring" in s  # filled when the outputs are written (test_bank_workbook.py)
    assert s["status"] == "ok" and s["company_type"] == "lender" and s["report_stage"] == "draft"
    val = s["valuation"]
    for key in ("valuation_date", "cost_of_equity", "beta", "terminal_growth", "pe_value", "target_price", "upside",
                "dividend_yield", "expected_total_return", "rating", "verdict", "weights", "scenarios",
                "probability_weighted_value", "target_method"):
        assert key in industrial["valuation"] and key in val
    for key in ("residual_income_value", "residual_income_value_12m", "pb_value", "current_pb", "target_pb",
                "book_value_per_share", "pb_peer_check", "core_value", "subsidiaries_value"):
        assert key in val
    assert set(val["scenarios"]) == {"bull", "base", "bear"}
    L = s["lender"]
    assert L["kind"] == res.kind and L["classification"]["kind"] == res.kind
    assert L["forecast_basis"] == "automatic core" and "understates a credit shock" in L["core_forecast_note"]
    assert L["bank_build"] == {"provided": False}
    assert set(L["group"]) == {"detection", "sum_of_the_parts", "valued_on"}
    assert len(L["history_ratios"]["years"]) == res.fin.n == len(L["history_ratios"]["expense_ratio"])
    assert s["flags_by_category"]["model"] and s["high_flags_unanswered"] == [
        f.code for f in res.flags if f.severity == "high"]
    text = json.dumps(s, ensure_ascii=False)
    assert not re.search(r"-0\.0+[,\]}]", text) and "NaN" not in text and "Infinity" not in text


@pytest.mark.parametrize("sym", LENDERS)
def test_research_pack(sym):
    res = lender_result(sym)
    pack = build_lender_pack(res)
    text = json.dumps(pack, ensure_ascii=False, default=str)
    assert "NaN" not in text and "Infinity" not in text
    for key in ("how_to_use", "company", "summary", "flags_to_answer", "all_flags", "flag_categories", "history",
                "forecast", "drivers", "valuation_detail", "lender", "quarters", "shareholding", "peers",
                "technicals", "tokens", "analyst_inputs_schema", "analyst_inputs_rules", "documents",
                "history_record", "writing_rules", "narrative_schema", "narrative_rules"):
        assert key in pack, key
    assert pack["company"]["company_type"] == "lender" and pack["company"]["lender_type"] == res.kind
    assert [f["code"] for f in pack["flags_to_answer"]] == [f.code for f in res.flags if f.severity == "high"]
    assert all(f["title"] and f["category_title"] for f in pack["all_flags"])
    assert pack["forecast"]["years"] == ["FY27E", "FY28E", "FY29E", "FY30E", "FY31E"]
    ri = pack["valuation_detail"]["residual_income"]
    assert len(ri["residual_income_cr"]) == 10 and len(ri["discount_factors"]) == 10
    keys = [d["key"] for d in pack["drivers"]]
    assert keys[:4] == ["asset_growth", "nii_ratio", "other_income_ratio", "expense_ratio"]
    assert all(len(d["base_per_year"]) == 5 for d in pack["drivers"] if d["base_per_year"] is not None)
    assert set(pack["analyst_inputs_schema"]) >= {"bank_build", "bank_group"}
    assert pack["documents"] is not None
    aq = pack["lender"]["asset_quality"]
    assert len(aq["quarters"]) == len(aq["gross_npa_pct"]) == len(aq["net_npa_pct"]) >= 8


def test_tokens():
    res = lender_result("HDFCBANK")
    tok = lender_tokens(res)
    for key in ("company", "symbol", "price", "target_price", "upside", "rating", "expected_total_return",
                "cost_of_equity", "pe_value", "bull_value", "base_value", "bear_value", "latest_fy", "eps_latest",
                "roe", "price_date", "fy1"):
        assert key in tok
    for key in ("residual_income_value_12m", "pb_value", "current_pb", "target_pb", "book_value_per_share",
                "net_interest_income_latest", "gross_npa_latest", "leverage", "lender_type"):
        assert key in tok
    assert tok["lender_type"] == "bank" and tok["gross_npa_latest"] == "1.11%" and tok["gross_npa_quarter"] == "Sep 2026"
    assert tok["rating"] == res.valuation.rating and tok["latest_fy"] == "FY26"
    assert all(isinstance(v, str) for v in tok.values())
    assert not any(re.search(r"-0\.0+%?$", v) for v in tok.values())


def test_outputs_written_with_excel_and_without_pdf(tmp_path):
    """``make_pdf=False`` (the CLI's --no-pdf); the PDF is covered in test_bank_report.py."""
    import copy

    res = copy.copy(lender_result("AUBANK"))
    assert isinstance(res, LenderResult) and res.is_lender and not res.is_final
    write_lender_outputs(res, tmp_path, make_pdf=False)
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["AUBANK_Financial_Model.xlsx", "AUBANK_research_pack.json", "AUBANK_summary.json"]
    s = json.loads((tmp_path / "AUBANK_summary.json").read_text(encoding="utf-8"))
    assert s["consolidated"] is False and s["lender"]["view_modelled"] == "standalone"
    assert s["files"]["research_pack"].endswith("AUBANK_research_pack.json")
    assert s["files"]["excel"].endswith("AUBANK_Financial_Model.xlsx") and s["files"]["pdf"] is None
    assert s["guidance_scoring"]["track_record"]["entries"] == 0  # no analyst inputs: nothing to score
    rec = lender_history_record(res)
    assert rec["company_type"] == "lender" and set(rec["estimates"]) == {"FY27E", "FY28E"}


def test_result_object_carries_what_the_excel_step_needs():
    res = lender_result("SBIN")
    assert set(res.scenario_forecasts) == {"base", "bull", "bear"}
    assert res.palette is not None and res.snapshot is not None and res.market is not None
    d = res.drivers
    assert d.bank_anchors.history["expense_ratio"] and d.flows["nii_ratio"].fy1 > 0
    for key in ("asset_growth", "nii_ratio", "other_income_ratio", "expense_ratio"):
        assert key in d.paths and d.paths[key].years == 4
    v = res.valuation
    assert len(v.sensitivity_grid) == 5 == len(v.sensitivity_grid[0]) and v.sensitivity_grid[2][2] == pytest.approx(
        v.ri_value)
    assert v.target_grid[2][2] == pytest.approx(v.target_price)


if __name__ == "__main__":  # regenerate the snapshot
    SNAPSHOT.write_text(json.dumps({sym: _snapshot_row(lender_result(sym)) for sym in LENDERS}, indent=1) + "\n",
                        encoding="utf-8")
    print(SNAPSHOT.read_text(encoding="utf-8"))
