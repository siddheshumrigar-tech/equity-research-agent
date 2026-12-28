"""Step 4, report and release: the lender PDF (draft and final), narrative validation and risk shocks on lender
drivers, the final render with history, both CLI steps offline, coverage mode and the tool server with a lender,
and the peer sets.

Everything runs offline on ``tests/fixtures/lenders``. The narrative and the bank build in
``tests/fixtures/agent/AUBANK_*.json`` are LABELLED SAMPLES (not research, not reported figures)."""
import copy
import json
import re
import shutil
from pathlib import Path

import pytest
from pypdf import PdfReader

from equity_agent import cli, history
from equity_agent.bank import narrative as lender_nar
from equity_agent.bank.pipeline import analyse_lender, build_lender_pack, lender_tokens, write_lender_outputs
from equity_agent.checks import high_flags
from equity_agent.errors import InputValidationError
from equity_agent.narrative import check_narrative, load_narrative
from coverage_helpers import INSURER, add_insurer, drop_latest_quarter
from lender_utils import (LENDER_FIXTURES, LENDERS, ROOT, analyse_with, lender_cfg, lender_result, synthetic_build,
                          synthetic_group)

AGENT = ROOT / "tests" / "fixtures" / "agent"
INDUSTRIAL = ROOT / "tests" / "fixtures" / "screener"
MIN_FILL = 0.60
SECTIONS = ["Story in charts", "Quarterly results and asset quality",
            "Financial analysis: return on assets x leverage", "Balance sheet, funding and leverage",
            "Peer comparison", "Forecasts vs history and the driver paths", "Valuation", "Technical view",
            "Financial statements", "Data notes, sources and methodology"]
NARRATIVE_SECTIONS = ["Investment thesis", "Company overview", "Industry and competitive position",
                      "PESTLE and ESG", "Risks and catalysts", "Corporate actions"]
# section titles and exhibit words of the industrial report that make no sense for a lender
INDUSTRIAL_ONLY = ("Costs and working capital", "Working-capital", "working capital", "Cash generation",
                   "free cash flow", "Free cash flow", "EV/EBITDA", "EBITDA", "DCF", "WACC", "Capex", "capex",
                   "Enterprise value to equity value", "Reverse DCF", "ROCE", "ROIC")


def narrative_for(res, build: bool = False) -> dict:
    """The AUBANK sample narrative adapted to another lender run: its symbol, and risk shocks that fit the run
    (``credit_cost`` exists only with a bank build; without one the credit shock goes through ``expense_ratio``)."""
    nar = json.loads((AGENT / "AUBANK_narrative.json").read_text(encoding="utf-8"))
    nar["symbol"] = res.fin.symbol
    if not build:
        nar["risks"][0]["shock"] = {"driver": "expense_ratio", "delta": 0.003, "years": ["FY27E", "FY28E"]}
    return nar


def _pdf_text(path):
    r = PdfReader(path)
    return r, [p.extract_text() or "" for p in r.pages]


def _flat(pages) -> str:
    """The whole report as one line (extracted text breaks lines where the page does)."""
    return re.sub(r"\s+", " ", " ".join(pages))


def _fonts(reader) -> set:
    out = set()
    for page in reader.pages:
        for f in (page["/Resources"].get("/Font") or {}).values():
            out.add(str(f.get_object()["/BaseFont"]).split("+")[-1])
    return out


@pytest.fixture(scope="module")
def out_root(tmp_path_factory):
    return tmp_path_factory.mktemp("lender_reports")


@pytest.fixture(scope="module")
def drafts(out_root):
    """Draft outputs (workbook, PDF, pack, summary) of the five lender fixtures, written once."""
    built = {}
    for sym in LENDERS:
        res = copy.copy(lender_result(sym))
        built[sym] = write_lender_outputs(res, out_root / "draft" / sym)
    return built


@pytest.fixture(scope="module")
def finals(out_root):
    """Final renders of the five lender fixtures with the sample narrative (no analyst inputs)."""
    built = {}
    for sym in LENDERS:
        res = copy.copy(lender_result(sym))
        path = out_root / "final" / sym / f"{sym}_narrative.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(narrative_for(res)), encoding="utf-8")
        res.narrative = load_narrative(path, res, [f.code for f in high_flags(res.flags)])
        built[sym] = write_lender_outputs(res, path.parent)
    return built


@pytest.fixture(scope="module")
def final_build(out_root):
    """AUBANK final render with the sample narrative AND the sample bank build, as the fixture files stand."""
    res = analyse_lender("AUBANK", cache_dir=LENDER_FIXTURES, offline=True, cfg=lender_cfg(),
                         analyst_inputs_path=AGENT / "AUBANK_analyst_inputs.json")
    res.narrative = load_narrative(AGENT / "AUBANK_narrative.json", res, [f.code for f in high_flags(res.flags)])
    return write_lender_outputs(res, out_root / "final_build")


# --------------------------------------------------------------------------- #
# the PDF: layout rules, sections, content
# --------------------------------------------------------------------------- #
def _layout_ok(b):
    lay = b.report_layout
    reader = PdfReader(b.pdf_path)
    assert len(lay) == len(reader.pages)
    skip = ({lay[-1]["page"]} | {p["page"] for p in lay if p["template"] == "contents"}
            | {p["page"] for p in lay if p["hard_break_after"] and p["template"] not in ("front", "contents")})
    thin = [(p["page"], p["fill"]) for p in lay if p["page"] not in skip and p["fill"] < MIN_FILL]
    assert not thin, (b.fin.symbol, thin)
    ends = [(p["page"], p["last_text"]) for p in lay if p["last"] == "heading"]
    assert not ends, (b.fin.symbol, ends)
    hard = [p["page"] for p in lay if p["hard_break_after"] and p["template"] not in ("front", "contents")]
    assert len(hard) == 1 and "Financial statements" in reader.pages[hard[0]].extract_text()
    return reader


@pytest.mark.parametrize("sym", LENDERS)
def test_draft_pdf_layout_rules(sym, drafts, built_tata):
    """The layout tests' rules on a lender PDF: page fill, no page ending on a heading, one hard break before the
    statements, no negative zero, the fonts of the industrial report (DejaVu for all text)."""
    b = drafts[sym]
    reader = _layout_ok(b)
    assert 10 <= len(reader.pages) <= 16
    text = "\n".join(p.extract_text() or "" for p in reader.pages)
    assert not re.search(r"(?<![\d.])-0\.0+%?(?![\d])", text), re.findall(r".{20}-0\.0+%?(?![\d]).{5}", text)[:3]
    assert not re.search(r"\b(nan|NaN|None|inf)\b", text)
    fonts = _fonts(reader)
    assert {"DejaVuSans", "DejaVuSans-Bold"} <= fonts
    assert fonts <= _fonts(PdfReader(built_tata.pdf_path))  # nothing the industrial report does not use
    assert "DRAFT" in text and "Model draft (narrative pending)" in reader.pages[0].extract_text()


@pytest.mark.parametrize("sym", LENDERS)
def test_draft_sections_bookmarks_and_no_industrial_sections(sym, drafts):
    b = drafts[sym]
    reader, pages = _pdf_text(b.pdf_path)
    text = "\n".join(pages)
    titles = [s["title"] for s in b.report_sections]
    assert titles == [f"{i}. {t}" for i, t in enumerate(SECTIONS, 1)]
    assert titles == [o.title for o in reader.outline]  # bookmarks
    for s, o in zip(b.report_sections, reader.outline):
        assert reader.get_destination_page_number(o) + 1 == s["page"]
    assert pages[1].startswith("Contents") or "Contents" in pages[1]
    for t in SECTIONS:
        assert t in pages[1], t  # the contents page lists every section
    for word in INDUSTRIAL_ONLY:
        assert word not in text, (sym, word)
    assert not any(t in text for t in NARRATIVE_SECTIONS)  # a draft has no narrative sections
    nums = [int(n) for n in re.findall(r"Exhibit (\d+):", text)]
    assert nums == list(range(1, len(nums) + 1)) and len(nums) == len(b.report_exhibits) >= 25
    for key in ("nii_profit", "roe", "asset_growth", "roa_tree", "pb_band", "asset_quality", "leverage",
                "peers_pb_roe"):
        assert key in b.report_exhibit_keys, key  # every lender chart is drawn exactly once
    assert set(b.report_exhibit_keys) <= set(lender_nar.LENDER_THESIS_EXHIBITS)


@pytest.mark.parametrize("sym", LENDERS)
def test_front_page_and_engine_numbers(sym, drafts):
    b = drafts[sym]
    v, f = b.valuation, b.fin
    _, pages = _pdf_text(b.pdf_path)
    p1, text = pages[0], _flat(pages)
    for s in ("Key financials and valuation", "Stock data", "Expected total", "Risk-reward", v.rating,
              f"{v.target_price:,.0f}", "Net interest income", "Cost of equity / g", "Residual income (12m)",
              "Automatic summary from the model", "Forecast basis."):
        assert s in p1, (sym, s)
    assert "Key financials and valuation" not in pages[1]
    assert f.name in text and f"{v.ri_value_12m:,.2f}" in text  # the residual-income bridge
    assert f"{f.lines['nii'][-1]:,.0f}" in text and f"{f.lines['total_assets'][-1]:,.0f}" in text
    for s in ("Gross NPA (% of advances)", "Net NPA (% of advances)", "Asset quality: gross and net NPA",
              "Return-on-equity tree (DuPont for a lender)", "Leverage the forecast needs against the bound",
              "Residual income: explicit years (E), fade years (F), then terminal value",
              "Own five-year price to book and P/E", "Valuation football field", "Bull / base / bear",
              "Peers: price to book, P/E and return on equity", "Peers' price to book and return on equity",
              "Income statement", "Balance sheet", "Forecast drivers", "Model credibility checks",
              "Technical levels", "Rating definitions", "SEBI (Research Analysts) Regulations, 2014",
              "understates a credit shock", "Limits of the lender model"):
        assert s in text, (sym, s)
    for s in v.scenarios.values():
        assert f"{s.target:,.0f}" in text
    summary = json.loads(Path(b.summary_path).read_text(encoding="utf-8"))
    assert summary["files"]["pdf"] == b.pdf_path and summary["report_stage"] == "draft"
    assert "outputs_note" not in summary and summary["change_in_estimates"] is None
    assert Path(summary["files"]["excel"]).exists() and Path(summary["files"]["research_pack"]).exists()


def test_flags_blocks_show_both_families_and_await_a_response(drafts):
    _, pages = _pdf_text(drafts["BAJFINANCE"].pdf_path)
    text = "\n".join(pages)
    assert "[HIGH]" in text and "Awaiting analyst response." in text and "Model credibility checks" in text
    _, pages = _pdf_text(drafts["AUBANK"].pdf_path)
    text = "\n".join(pages)
    assert "Company quality and governance flags" in text and "Promoter stake falling" in text


def test_nbfc_without_a_deposits_row(drafts):
    b = drafts["LICHSGFIN"]
    assert not b.fin.deposits_reported
    text = "\n".join(_pdf_text(b.pdf_path)[1])
    assert "Borrowings (no Deposits row)" in text and "Deposits\n" not in text
    assert "Weights for a NBFC: 40% / 25% / 35%" in text.replace("\n", " ")


# --------------------------------------------------------------------------- #
# final render: every narrative section, flags answered, workbook, history
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("sym", LENDERS)
def test_final_render_of_every_fixture(sym, finals):
    b = finals[sym]
    assert b.is_final
    reader = _layout_ok(b)
    text = "\n".join(p.extract_text() or "" for p in reader.pages)
    assert "DRAFT" not in text and "Initiating coverage" in reader.pages[0].extract_text()
    titles = [s["title"].split(". ", 1)[1] for s in b.report_sections]
    assert len(titles) == 16 and [t for t in titles if not any(t.startswith(n) for n in NARRATIVE_SECTIONS)] == SECTIONS
    for n in NARRATIVE_SECTIONS:
        assert any(t.startswith(n) for t in titles), n
    assert [o.title for o in reader.outline] == [s["title"] for s in b.report_sections]
    for s in ("Porter's five forces", "SWOT analysis", "PESTLE analysis", "Environmental, social and governance",
              "Market share: Sample share of small finance bank advances", "Key risks: what happens",
              "Impact of each risk on the 12-month target", "Narrative sources (cited as [n])",
              "Narrative checks for the reviewer", "Not reviewed by a human analyst", "Key risks to the call",
              "Test fixture: returns above the cost of equity"):
        assert s in text, (sym, s)
    for word in INDUSTRIAL_ONLY:
        assert word not in text, (sym, word)
    assert "{{" not in text  # every token filled
    summary = json.loads(Path(b.summary_path).read_text(encoding="utf-8"))
    assert summary["status"] == "ok" and summary["report_stage"] == "final"
    assert summary["high_flags_unanswered"] == []
    high = [f.code for f in high_flags(b.flags)]
    assert all(code in b.narrative.flag_responses for code in high)
    if high:
        assert "Analyst response:" in text and "Awaiting analyst response." not in text
    assert summary["narrative_lint"] and "450" in summary["narrative_lint"][0]
    assert [r["basis"] for r in summary["risk_impacts"]] == ["model", "model", "analyst estimate"]
    assert summary["files"]["history"] is None  # tests run with EQUITY_AGENT_NO_HISTORY set
    assert not (Path(b.summary_path).parent / "history").exists()


def test_final_render_passes_flag_responses_to_the_workbook(finals, drafts):
    import openpyxl

    from equity_agent.excel.bank_base import S_CHK

    def cells(built):
        ws = openpyxl.load_workbook(built.xlsx_path)[S_CHK]
        return [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]

    b = finals["BAJFINANCE"]  # two high flags, both answered in the narrative
    assert len(high_flags(b.flags)) == 2
    final = cells(b)
    assert "2 high, 0 awaiting response" in final and final.count("answered") == 2
    assert "2 high, 2 awaiting response" in cells(drafts["BAJFINANCE"])


def test_final_with_the_sample_bank_build(final_build):
    """The fixture files as they stand: narrative + LABELLED SAMPLE bank build for AUBANK."""
    b = final_build
    assert b.build is not None and b.is_final
    reader = _layout_ok(b)
    text = "\n".join(p.extract_text() or "" for p in reader.pages)
    for s in ("Bank build (analyst input): sourced KPIs replace the automatic core drivers",
              "Pre-provision operating profit", "Credit cost (provisions / average advances)", "CASA ratio",
              "Analyst inputs that change the model", "Catalyst timeline (analyst input)",
              "Analyst input sources (analyst_inputs.json)", "SAMPLE investor presentation",
              "Cost to income, final year"):
        assert s in text, s
    assert "understates a credit shock" not in text.split("Limits of the lender model")[0]
    s = json.loads(Path(b.summary_path).read_text(encoding="utf-8"))
    assert s["lender"]["forecast_basis"] == "bank build (sourced)" and s["high_flags_unanswered"] == []
    recon = s["lender"]["bank_build"]["reconciliation"]
    assert abs(recon["ppop_gap"]) < 0.001 and recon["nim_calibration"] == pytest.approx(0.90, abs=1e-3)
    impacts = s["risk_impacts"]
    assert impacts[0]["basis"] == "model" and impacts[0]["shock"].startswith("Credit cost (provisions / average")
    assert impacts[0]["impact_on_target"] < 0 and impacts[1]["impact_on_target"] < 0


def test_final_with_a_sum_of_the_parts(tmp_path):
    """A bank group (synthetic inputs): the sum-of-the-parts block is in the report and the flag is gone."""
    inputs = {"symbol": "HDFCBANK", "prepared_by": "test", "as_of": "2026-12-04", "bank_group": synthetic_group()}
    res = analyse_with("HDFCBANK", inputs, tmp_path)
    assert res.group is not None and "BANK_GROUP_NO_SOTP" not in [f.code for f in res.flags]
    nar = tmp_path / "HDFCBANK_narrative.json"
    nar.write_text(json.dumps(narrative_for(res)), encoding="utf-8")
    res.narrative = load_narrative(nar, res, [f.code for f in high_flags(res.flags)])
    b = write_lender_outputs(res, tmp_path / "out")
    reader = _layout_ok(b)
    text = "\n".join(p.extract_text() or "" for p in reader.pages).replace("\n", " ")
    for s in ("Sum of the parts (analyst input): the bank alone plus its subsidiaries at value",
              "Listed subsidiary A", "Unlisted subsidiary B", "Holding-company discount 20%",
              "The bank alone (weighted)", "Subsidiaries (sum of the parts)",
              "market values are sourced inputs, not fetched", "standalone"):
        assert s in text, s
    v = b.valuation
    assert f"{v.subsidiaries_value:,.0f}" in text and v.target_price == pytest.approx(v.core_value + v.subsidiaries_value)


# --------------------------------------------------------------------------- #
# narrative validation for a lender
# --------------------------------------------------------------------------- #
def _check(res, **changes):
    nar = narrative_for(res, build=res.build is not None)
    nar.update(changes)
    return check_narrative(nar, res, [f.code for f in high_flags(res.flags)])


def test_sample_narrative_is_valid_and_exercises_every_section():
    nar = json.loads((AGENT / "AUBANK_narrative.json").read_text(encoding="utf-8"))
    for key in ("headline", "thesis_points", "company_overview", "business_model", "management", "industry",
                "market_share", "porter", "swot", "pestle", "esg", "risks", "corporate_actions", "flag_responses",
                "sources"):
        assert nar.get(key), key
    assert "TEST FIXTURE" in nar["prepared_by"]
    ai = json.loads((AGENT / "AUBANK_analyst_inputs.json").read_text(encoding="utf-8"))
    assert "TEST FIXTURE" in ai["prepared_by"] and "LABELLED SAMPLE" in ai["_note"]
    assert all("SAMPLE" in k["source"]["title"] for k in ai["bank_build"]["kpis"].values())
    errs, lint, tokens, impacts = _check(lender_result("AUBANK"))
    assert errs == [] and tokens == lender_tokens(lender_result("AUBANK")) and len(impacts) == 3


def test_industrial_tokens_and_exhibit_keys_fail_for_a_lender():
    res = lender_result("AUBANK")
    base = narrative_for(res)
    tp = copy.deepcopy(base["thesis_points"])
    tp[0]["text"] = "Revenue was {{revenue_latest}} at a {{wacc}} cost of capital [1]."
    tp[1]["exhibit"] = "rev_ebitda"
    tp[2]["exhibit"] = "wc_days"
    errs, _, _, _ = _check(res, thesis_points=tp)
    assert any("unknown token {{revenue_latest}}" in e for e in errs)
    assert any("unknown token {{wacc}}" in e for e in errs)
    assert any("thesis_points[1].exhibit 'rev_ebitda' is not a chart key" in e and "nii_profit" in e for e in errs)
    assert any("thesis_points[2].exhibit 'wc_days'" in e for e in errs)
    for key in lender_nar.LENDER_THESIS_EXHIBITS:  # every lender key is accepted
        tp = copy.deepcopy(base["thesis_points"])
        tp[0]["exhibit"] = key
        assert _check(res, thesis_points=tp)[0] == []


def test_high_flags_must_be_answered_and_lender_flags_are_accepted():
    res = lender_result("BAJFINANCE")
    codes = [f.code for f in high_flags(res.flags)]
    assert codes == ["RI_MULTIPLES_DIVERGENCE", "BANK_GROUP_NO_SOTP"]
    errs, _, _, _ = _check(res, flag_responses={"RI_MULTIPLES_DIVERGENCE": "answered [1]"})
    assert errs == ["flag_responses.BANK_GROUP_NO_SOTP is required: the model raised this high-severity flag."]
    assert _check(res)[0] == []


@pytest.mark.parametrize("shock, message", [
    ({"driver": "sales_growth", "delta": -0.02, "years": ["FY27E"]}, "'sales_growth' is not a model driver"),
    ({"driver": "credit_cost", "delta": 0.005, "years": ["FY27E"]}, "'credit_cost' is not a model driver"),
    ({"driver": "cost_to_income", "delta": 0.02, "years": ["FY27E"]}, "'cost_to_income' is not a model driver"),
    ({"driver": "expense_ratio", "delta": 0.05, "years": ["FY27E"]}, "outside +/-0.03 for expense_ratio"),
    ({"driver": "nii_ratio", "delta": -0.002, "years": ["FY35E"]}, "not in the forecast"),
    ({"driver": "excess_return_share", "delta": -0.1, "years": ["FY27E"]}, "is not a model driver"),
])
def test_risk_shock_errors_without_a_build(shock, message):
    res = lender_result("AUBANK")
    risks = [{"risk": "x", "impact": "y [1]", "shock": shock}]
    errs, _, _, _ = _check(res, risks=risks)
    assert len(errs) == 1 and message in errs[0], errs
    assert "expense_ratio" in errs[0] or "FY27E" in errs[0]


def test_risk_shock_reruns_the_lender_model():
    """A shock is a model re-run: the same forecast and valuation with the driver moved in the named years."""
    from equity_agent.bank.forecast import run_bank_forecast
    from equity_agent.bank.valuation import compute_bank_valuation
    from equity_agent.drivers import Override

    res = lender_result("AUBANK")
    risks = [{"risk": "Credit costs", "impact": "y [1]",
              "shock": {"driver": "expense_ratio", "delta": 0.003, "years": ["FY28", "FY27E"]}},
             {"risk": "Growth", "impact": "y [1]",
              "shock": {"driver": "asset_growth", "delta": -0.05, "years": ["FY27E"]}},
             {"risk": "Spread up", "impact": "y [1]",
              "shock": {"driver": "nii_ratio", "delta": 0.002, "years": ["FY27E", "FY28E", "FY29E", "FY30E", "FY31E"]}},
             {"risk": "Estimate", "impact": "y [1]", "impact_on_tp_pct": -0.6}]
    errs, lint, _, impacts = _check(res, risks=risks)
    assert errs == []
    tp = res.valuation.target_price
    # independent recomputation of the first shock
    d2 = copy.deepcopy(res.drivers)
    base = [res.drivers.value("expense_ratio", "base", t) for t in range(5)]
    d2.overrides["expense_ratio"] = {t: Override(base[t] + (0.003 if t < 2 else 0.0), "test", "analyst")
                                     for t in range(5)}
    fc = run_bank_forecast(res.fin, d2, "base", 5)
    assert fc.lines["operating_cost"][2] / fc.lines["avg_assets"][2] == pytest.approx(base[2])  # other years unchanged
    v2 = compute_bank_valuation(res.fin, d2, fc, res.market, res.cfg, peers=res.peers, compute_extras=False)
    assert impacts[0].basis == "model" and impacts[0].target == pytest.approx(v2.target_price)
    assert impacts[0].pct == pytest.approx(v2.target_price / tp - 1) and -0.2 < impacts[0].pct < -0.01
    assert impacts[0].description == ("Combined expense ratio: (expenses + depreciation) / average total assets "
                                      "+0.30 pp in FY27E-FY28E")
    assert impacts[1].pct < 0 and impacts[2].pct > 0  # slower growth lowers, a wider spread raises the target
    assert impacts[3].basis == "analyst estimate" and impacts[3].target == pytest.approx(tp * 0.4)
    assert any(x.startswith("RISK_IMPACT_EXCEEDS_BEAR: risks[3]") for x in lint)
    # a zero-sized re-run gives the target back: the pinned base-case path is the forecast's own
    assert lender_nar.lender_shocked_target(res, "nii_ratio", 0.0, ["FY27E"]) == pytest.approx(tp, rel=1e-12)


def test_risk_shocks_with_a_bank_build(tmp_path):
    res = analyse_with("AUBANK", {"symbol": "AUBANK", "prepared_by": "t", "as_of": "2026-12-04",
                                  "bank_build": synthetic_build(lender_result("AUBANK").fin)}, tmp_path)
    assert set(lender_nar.shock_drivers(res)) == {"asset_growth", "nii_ratio", "other_income_ratio", "tax_rate",
                                                  "dividend_payout", "cost_to_income", "credit_cost"}
    risks = [{"risk": "Credit", "impact": "y [1]",
              "shock": {"driver": "credit_cost", "delta": 0.01, "years": ["FY27E", "FY28E"]}},
             {"risk": "Costs", "impact": "y [1]",
              "shock": {"driver": "cost_to_income", "delta": 0.03, "years": ["FY27E"]}},
             {"risk": "Loan growth", "impact": "y [1]",
              "shock": {"driver": "asset_growth", "delta": -0.04, "years": ["FY27E", "FY28E"]}}]
    errs, _, _, impacts = _check(res, risks=risks)
    assert errs == [] and all(i.basis == "model" and i.pct < 0 for i in impacts)
    assert res.build.credit_cost == [0.005] * 5  # the run's own build is not touched by the re-run
    errs, _, _, _ = _check(res, risks=[{"risk": "x", "impact": "y [1]", "shock": {
        "driver": "expense_ratio", "delta": 0.003, "years": ["FY27E"]}}])
    assert len(errs) == 1 and "'expense_ratio' is not a model driver" in errs[0] and "credit_cost" in errs[0]


@pytest.mark.parametrize("block, why", [
    ({"driver_overrides": [{"driver": "sales_growth", "all_years": 0.1}]}, "driver_overrides name industrial drivers"),
    ({"revenue_build": {"template": "generic"}}, "revenue_build is for non-financial companies"),
    ({"sotp": {"segments": [{"segment": "a"}]}}, "for a lender group supply bank_group"),
    ({"peers": {"symbols": ["TCS"], "reason": "x"}}, "peer set is not used for lenders"),
    ({"segments": [{"name": "a"}]}, "segments are not used for lenders"),
])
def test_industrial_only_inputs_are_rejected_for_a_lender(block, why, tmp_path):
    with pytest.raises(InputValidationError) as exc:
        analyse_with("AUBANK", {"symbol": "AUBANK", "prepared_by": "t", "as_of": "2026-12-04", **block}, tmp_path)
    assert why in str(exc.value) and exc.value.exit_code == 6


# --------------------------------------------------------------------------- #
# research pack: the host agent can write both files from it
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("sym", ["AUBANK", "BAJFINANCE"])
def test_research_pack_carries_the_lender_contract(sym):
    res = lender_result(sym)
    pack = build_lender_pack(res)
    assert "--render" in pack["how_to_use"][0] and "not built" not in json.dumps(pack["how_to_use"])
    assert pack["narrative_rules"]["thesis_exhibits"] == lender_nar.LENDER_THESIS_EXHIBITS
    shocks = pack["narrative_rules"]["risk_shock_drivers"]
    assert set(shocks) == set(lender_nar.shock_drivers(res)) and "expense_ratio" in shocks
    assert all(len(x["base_per_year"]) == 5 and x["largest_delta"] > 0 for x in shocks.values())
    assert "re-runs the lender model" in pack["narrative_rules"]["risk_shocks"]
    assert "fail validation for a lender" in pack["narrative_rules"]["not_for_lenders"]
    schema = pack["narrative_schema"]
    assert schema["risks"][0]["shock"]["driver"] == "expense_ratio" and "nii_profit" in schema["thesis_points"][0]["exhibit"]
    assert set(schema) >= {"headline", "thesis_points", "porter", "swot", "pestle", "esg", "risks", "flag_responses",
                           "sources", "review"}
    rules = " ".join(pack["writing_rules"])
    assert "{{cost_of_equity}}" in rules and "{{wacc}}" not in rules and "bank_build" in rules
    assert "flag_responses" in rules and "risk_shock_drivers" in rules
    assert set(pack["analyst_inputs_schema"]) >= {"bank_build", "bank_group", "terminal", "catalysts"}
    assert "rejected for a lender" in pack["analyst_inputs_rules"]["not_for_lenders"]
    # a narrative written from the pack alone validates: the schema's own tokens and keys are the lender's
    used = set(re.findall(r"\{\{\s*([a-z0-9_.]+)\s*\}\}", json.dumps(schema)))
    assert used and used <= set(pack["tokens"])


# --------------------------------------------------------------------------- #
# both CLI steps, offline, and the history file
# --------------------------------------------------------------------------- #
def test_cli_two_steps_for_a_lender(tmp_path, monkeypatch, capsys):
    """As tests/test_agent_inputs.py::test_two_step_render does for TATATECH: draft, then --render with the sample
    host-agent files, with zero unanswered high flags. History is on for this test (in a temporary folder)."""
    monkeypatch.delenv("EQUITY_AGENT_NO_HISTORY", raising=False)
    monkeypatch.delenv("EQUITY_AGENT_BANKS", raising=False)
    monkeypatch.setenv("EQUITY_AGENT_RUN_LOG_DIR", str(tmp_path / "runlog"))
    out = tmp_path / "out"
    base = ["--ticker", "AUBANK", "--offline", "--cache-dir", str(LENDER_FIXTURES), "--output-dir", str(out)]
    assert cli.main(base) == 0
    digest = capsys.readouterr().out
    assert "DRAFT (write the narrative, then run --render)" in digest and "AUBANK_Equity_Research_Report.pdf" in digest
    draft = json.loads((out / "AUBANK_summary.json").read_text(encoding="utf-8"))
    assert draft["report_stage"] == "draft" and draft["company_type"] == "lender"
    assert draft["lender"]["forecast_basis"] == "automatic core" and draft["files"]["history"] is None
    names = sorted(p.name for p in out.iterdir())
    assert names == ["AUBANK_Equity_Research_Report.pdf", "AUBANK_Financial_Model.xlsx", "AUBANK_research_pack.json",
                     "AUBANK_summary.json"]  # a draft writes no history
    assert "DRAFT" in PdfReader(out / "AUBANK_Equity_Research_Report.pdf").pages[2].extract_text()
    assert cli.main(base + ["--render"]) == 6  # no narrative yet
    assert "AUBANK_narrative.json not found" in capsys.readouterr().err
    for name in ("AUBANK_narrative.json", "AUBANK_analyst_inputs.json"):
        shutil.copy(AGENT / name, out / name)
    assert cli.main(base + ["--render"]) == 0
    digest = capsys.readouterr().out
    assert "Report stage: final" in digest and "forecast: bank build" in digest
    final = json.loads((out / "AUBANK_summary.json").read_text(encoding="utf-8"))
    assert final["status"] == "ok" and final["report_stage"] == "final" and final["high_flags_unanswered"] == []
    assert final["lender"]["forecast_basis"] == "bank build (sourced)"
    assert final["valuation"]["target_price"] != draft["valuation"]["target_price"]  # the build is applied
    assert final["analyst_inputs"].endswith("AUBANK_analyst_inputs.json")
    text = "".join(p.extract_text() for p in PdfReader(out / "AUBANK_Equity_Research_Report.pdf").pages)
    assert "DRAFT" not in text and "Investment thesis" in text and "Bank build (analyst input)" in text
    assert "No earlier report on record for AUBANK" in text
    lines = (out / "history" / "AUBANK.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and final["files"]["history"].endswith("history/AUBANK.jsonl")
    rec = json.loads(lines[0])
    assert rec["company_type"] == "lender" and rec["target"] == final["valuation"]["target_price"]
    assert rec["estimates"] == final["estimates"] and rec["latest_quarter"] == "Sep 2026"
    assert set(rec) >= {"date", "symbol", "price", "target", "rating", "upside", "estimates", "guidance", "flags",
                        "analyst_inputs", "promoter_pledge", "reviewed_by_human", "latest_quarter"}
    assert (tmp_path / "runlog" / "learnings.json").exists()
    # a broken narrative stops the render with exit 6 and names the problem
    bad = json.loads((AGENT / "AUBANK_narrative.json").read_text(encoding="utf-8"))
    bad["thesis_points"][0]["exhibit"] = "rev_ebitda"
    (out / "AUBANK_narrative.json").write_text(json.dumps(bad), encoding="utf-8")
    assert cli.main(base + ["--render"]) == 6 and "is not a chart key" in capsys.readouterr().err


def _final(date, out, make_pdf=False):
    res = analyse_lender("AUBANK", cache_dir=LENDER_FIXTURES, offline=True, cfg=lender_cfg(valuation_date=date))
    nar = out / "AUBANK_narrative.json"
    out.mkdir(parents=True, exist_ok=True)
    nar.write_text(json.dumps(narrative_for(res)), encoding="utf-8")
    res.narrative = load_narrative(nar, res, [f.code for f in high_flags(res.flags)])
    return write_lender_outputs(res, out, make_pdf=make_pdf)


def test_second_render_shows_the_change_in_estimates(tmp_path, monkeypatch):
    monkeypatch.delenv("EQUITY_AGENT_NO_HISTORY", raising=False)
    first = _final("2026-12-04", tmp_path)
    second = _final("2026-12-20", tmp_path, make_pdf=True)
    lines = (tmp_path / "history" / "AUBANK.jsonl").read_text(encoding="utf-8").splitlines()
    old, new = json.loads(lines[0]), json.loads(lines[1])
    assert len(lines) == 2 and (old["date"], new["date"]) == ("2026-12-04", "2026-12-20")
    assert old["target"] == pytest.approx(round(first.valuation.target_price, 2))
    y1 = second.forecast.year_labels[0]
    assert new["estimates"][y1]["net_interest_income"] == pytest.approx(second.forecast.lines["nii"][0], abs=0.01)
    assert new["estimates"][y1]["bvps"] == pytest.approx(second.forecast.lines["bvps"][0], abs=0.01)
    rows = {r["item"]: r for r in second.estimate_changes}
    assert list(rows) == [f"{lab} {y}" for lab in ("Net interest income", "Attributable profit", "EPS",
                                                   "Book value per share") for y in ("FY27E", "FY28E")] + [
        "12-month target", "Rating"]
    assert rows[f"EPS {y1}"]["old"] == old["estimates"][y1]["eps"] and rows[f"EPS {y1}"]["change"] == pytest.approx(0)
    t = rows["12-month target"]
    assert t["old"] == old["target"] and t["new"] == new["target"] and t["change"] != 0
    text = _flat([p.extract_text() for p in PdfReader(second.pdf_path).pages])
    assert "Change in estimates since the report of 04-Dec-2026" in text and "Book value per share FY28E" in text
    assert any(e.startswith("Target price and rating history") for e in second.report_exhibits)
    s = json.loads((tmp_path / "AUBANK_summary.json").read_text(encoding="utf-8"))
    assert s["change_in_estimates"]["previous_date"] == "2026-12-04" and len(s["change_in_estimates"]["rows"]) == 10
    assert s["files"]["history"].endswith("AUBANK.jsonl")
    # industrial records keep their rows: the lender rows appear only for a lender's estimates
    assert history.estimate_spec({"FY27E": {"revenue_cr": 1.0, "ebitda_cr": 1.0, "eps": 1.0}}) is history.ESTIMATES
    assert history.estimate_spec(new["estimates"]) is history.LENDER_ESTIMATES


def test_draft_writes_no_history_and_the_switch_is_respected(tmp_path, monkeypatch):
    monkeypatch.delenv("EQUITY_AGENT_NO_HISTORY", raising=False)
    write_lender_outputs(copy.copy(lender_result("AUBANK")), tmp_path / "draft", make_pdf=False)
    assert not (tmp_path / "draft" / "history").exists()
    monkeypatch.setenv("EQUITY_AGENT_NO_HISTORY", "1")
    b = _final("2026-12-04", tmp_path / "off")
    assert b.history_path is None and b.history_record is None and not (tmp_path / "off" / "history").exists()


# --------------------------------------------------------------------------- #
# coverage mode with a lender in the batch
# --------------------------------------------------------------------------- #
def lender_cache(cache_dir, lenders=("AUBANK",), earlier=()) -> Path:
    """A cache with one industrial fixture (TCS), the named lender fixtures and the synthetic insurer.
    ``earlier``: lenders whose pages get the state before their newest quarter (derived, as ``copy_fixture``)."""
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    if not (cache / "TCS").exists():
        shutil.copytree(INDUSTRIAL / "TCS", cache / "TCS")
    for sym in lenders:
        if (cache / sym).exists():
            shutil.rmtree(cache / sym)
        shutil.copytree(LENDER_FIXTURES / sym, cache / sym)
        if sym in earlier:
            for page in (cache / sym).glob("*/page.html"):
                page.write_text(drop_latest_quarter(page.read_text(encoding="utf-8")), encoding="utf-8")
    add_insurer(cache)
    return cache


@pytest.fixture(scope="module")
def lender_batch(tmp_path_factory):
    root = tmp_path_factory.mktemp("lender_batch")
    cache, out = lender_cache(root / "cache", ("AUBANK", "LICHSGFIN")), root / "out"
    code = cli.main(["--tickers", f"TCS,AUBANK,{INSURER},lichsgfin.ns", "--offline", "--cache-dir", str(cache),
                     "--output-dir", str(out)])
    return cache, out, code, json.loads((out / "coverage.json").read_text(encoding="utf-8"))


def test_batch_with_lenders(lender_batch):
    cache, out, code, cov = lender_batch
    e = {x["symbol"]: x for x in cov["tickers"]}
    assert code == 0 and cov["exit_code"] == 0
    assert [e[s]["status"] for s in ("TCS", "AUBANK", INSURER, "LICHSGFIN")] == ["ok", "ok", "rejected", "ok"]
    assert e[INSURER]["exit_code"] == 3 and e[INSURER]["error_type"] == "BankNotSupported"
    assert cov["counts"] == {**cov["counts"], "total": 4, "ok": 3, "rejected": 1, "failed": 0}
    assert sorted(cov["ranking"]) == ["AUBANK", "LICHSGFIN", "TCS"]
    for sym in ("AUBANK", "LICHSGFIN"):
        summ = json.loads((out / f"{sym}_summary.json").read_text(encoding="utf-8"))
        assert summ["company_type"] == "lender" and e[sym]["report_stage"] == "draft"
        assert e[sym]["target"] == summ["valuation"]["target_price"] and e[sym]["rating"] == summ["valuation"]["rating"]
        assert e[sym]["expected_total_return"] == summ["valuation"]["expected_total_return"]
        assert e[sym]["flags"] == summ["flags_by_category"] and e[sym]["latest_quarter"] == "Sep 2026"
        for key in ("excel", "pdf", "research_pack"):
            assert (out / e[sym]["files"][key]).exists(), (sym, key)
    assert cov["files"] == {"coverage": "coverage.json", "coverage_xlsx": "coverage.xlsx", "coverage_pdf": "coverage.pdf"}
    text = "".join(p.extract_text() for p in PdfReader(out / "coverage.pdf").pages)
    assert "AUBANK" in text and "LICHSGFIN" in text and "TCS" in text


def test_coverage_table_rows_for_a_lender(lender_batch):
    import openpyxl

    _, out, _, cov = lender_batch
    ws = openpyxl.load_workbook(out / "coverage.xlsx").active
    rows = [[c.value for c in row] for row in ws.iter_rows()]
    flat = [str(x) for row in rows for x in row if x is not None]
    assert "AUBANK" in flat and "LICHSGFIN" in flat
    row = next(r for r in rows if "AUBANK" in r)
    summ = json.loads((out / "AUBANK_summary.json").read_text(encoding="utf-8"))
    assert summ["valuation"]["target_price"] in row and summ["valuation"]["rating"] in row


def test_change_since_last_report_and_track_record_for_a_lender(tmp_path, monkeypatch):
    """The coverage table's change column and the track record read a lender's history record."""
    from equity_agent import track_record
    from equity_agent.coverage import change_since_last_report

    monkeypatch.delenv("EQUITY_AGENT_NO_HISTORY", raising=False)
    first = _final("2026-11-01", tmp_path)
    draft = analyse_lender("AUBANK", cache_dir=LENDER_FIXTURES, offline=True, cfg=lender_cfg())
    write_lender_outputs(draft, tmp_path, make_pdf=False)
    summ = json.loads((tmp_path / "AUBANK_summary.json").read_text(encoding="utf-8"))
    ch = change_since_last_report(tmp_path, "AUBANK", summ)
    assert ch["previous_date"] == "2026-11-01" and ch["target_old"] == round(first.valuation.target_price, 2)
    assert ch["fy1"] == "FY27E" and ch["fy1_eps_old"] == ch["fy1_eps_new"] == summ["estimates"]["FY27E"]["eps"]
    assert ch["rating_change"] in ("unchanged", "upgrade", "downgrade") and isinstance(ch["text"], str)
    tr = track_record.for_ticker(tmp_path, LENDER_FIXTURES, "AUBANK")  # the report of 2026-11-01 against prices
    assert tr is not None and len(tr["reports"]) == 1 and tr["reports"][0]["date"] == "2026-11-01"
    assert tr["reports"][0]["target"] == round(first.valuation.target_price, 2)
    assert isinstance(track_record.one_line(tr), str)


def test_results_day_refresh_for_a_lender(tmp_path):
    """A lender with a newly reported quarter is re-run and gets a what-changed note with lender estimates; one
    without is reused."""
    out = tmp_path / "out"
    cache = lender_cache(tmp_path / "cache", ("AUBANK", "LICHSGFIN"), earlier=("AUBANK",))
    base = ["--tickers", f"AUBANK,LICHSGFIN,{INSURER}", "--offline", "--cache-dir", str(cache), "--output-dir",
            str(out), "--no-pdf"]
    assert cli.main(base) == 0
    before = json.loads((out / "AUBANK_summary.json").read_text(encoding="utf-8"))
    assert before["latest_quarter"] == "Jun 2026"
    lic_before = (out / "LICHSGFIN_summary.json").read_text(encoding="utf-8")
    lender_cache(cache, ("AUBANK",))  # the newest quarter arrives
    assert cli.main(base + ["--refresh-if-new-results"]) == 0
    cov = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    e = {x["symbol"]: x for x in cov["tickers"]}
    assert e["AUBANK"]["new_results"]["new"] and not e["AUBANK"]["reused"] and e["AUBANK"]["latest_quarter"] == "Sep 2026"
    assert e["AUBANK"]["what_changed"] == {"json": "AUBANK_what_changed.json", "markdown": "AUBANK_what_changed.md"}
    note = json.loads((out / "AUBANK_what_changed.json").read_text(encoding="utf-8"))
    assert note["latest_quarter"] == {"old": "Jun 2026", "new": "Sep 2026"}
    items = [r["item"] for r in note["estimates"]]
    assert items == [f"{lab} {y}" for lab in ("Net interest income", "Attributable profit", "EPS",
                                              "Book value per share") for y in ("FY27E", "FY28E")]
    assert all(r["old"] is not None and r["new"] is not None for r in note["estimates"])
    md = (out / "AUBANK_what_changed.md").read_text(encoding="utf-8")
    assert "Net interest income FY27E: Rs " in md and " Cr -> Rs " in md and "Book value per share FY27E: Rs " in md
    assert not re.search(r"Book value per share FY27E: Rs [\d,.]+ Cr", md)  # per-share figures carry no ' Cr'
    assert e["LICHSGFIN"]["reused"] and e["LICHSGFIN"]["skip_reason"].startswith("No new results")
    assert (out / "LICHSGFIN_summary.json").read_text(encoding="utf-8") == lic_before
    assert e[INSURER]["status"] == "rejected" and e[INSURER]["reused"]


def test_guidance_recorded_in_history_is_scored_for_a_lender(tmp_path, monkeypatch):
    """Guidance stored with a final render is read back from the history file and scored on a later run."""
    from lender_utils import SRC

    monkeypatch.delenv("EQUITY_AGENT_NO_HISTORY", raising=False)
    fin = lender_result("AUBANK").fin
    inputs = {"symbol": "AUBANK", "prepared_by": "test", "as_of": "2026-12-04", "guidance": [
        {"metric": "net_profit", "period": "FY26", "value": fin.lines["net_profit"][-1] * 0.9, "unit": "cr",
         "date_given": "2025-05-01", "source": SRC}]}
    res = analyse_with("AUBANK", inputs, tmp_path, cfg=lender_cfg(valuation_date="2026-11-01"))
    nar = tmp_path / "AUBANK_narrative.json"
    nar.write_text(json.dumps(narrative_for(res)), encoding="utf-8")
    res.narrative = load_narrative(nar, res, [f.code for f in high_flags(res.flags)])
    write_lender_outputs(res, tmp_path / "out", make_pdf=False)
    rec = json.loads((tmp_path / "out" / "history" / "AUBANK.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert len(rec["guidance"]) == 1 and rec["guidance"][0]["metric"] == "net_profit"
    later = analyse_lender("AUBANK", cache_dir=LENDER_FIXTURES, offline=True, cfg=lender_cfg())  # no analyst inputs
    write_lender_outputs(later, tmp_path / "out", make_pdf=False)
    s = json.loads((tmp_path / "out" / "AUBANK_summary.json").read_text(encoding="utf-8"))
    entry = s["guidance_scoring"]["entries"][0]
    assert entry["status"] == "beaten" and entry["recorded_on"] == "2026-11-01"
    assert s["guidance_scoring"]["track_record"]["scored"] == 1


# --------------------------------------------------------------------------- #
# the tool server: file list and validate-only for a lender
# --------------------------------------------------------------------------- #
def test_server_file_list_covers_a_lenders_outputs(tmp_path, monkeypatch):
    from equity_agent.server.service import OUTPUT_FILES, output_file, output_files

    monkeypatch.delenv("EQUITY_AGENT_NO_HISTORY", raising=False)
    out = tmp_path / "out"
    res = analyse_lender("AUBANK", cache_dir=LENDER_FIXTURES, offline=True, cfg=lender_cfg(),
                         analyst_inputs_path=AGENT / "AUBANK_analyst_inputs.json")
    out.mkdir()
    for name in ("AUBANK_narrative.json", "AUBANK_analyst_inputs.json"):
        shutil.copy(AGENT / name, out / name)
    res.narrative = load_narrative(out / "AUBANK_narrative.json", res, [f.code for f in high_flags(res.flags)])
    write_lender_outputs(res, out)
    written = sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())
    listed = output_files(out, "AUBANK")
    assert sorted(f["name"] for f in listed) == written  # every file a lender run writes is on the allow-list
    # a lender writes no draft analyst inputs and no pitch deck (--pptx is for non-financial companies)
    assert [f["key"] for f in listed] == [k for k, _, _ in OUTPUT_FILES if k not in ("analyst_inputs_draft", "pptx")]
    assert {f["key"] for f in listed} == {"excel", "pdf", "summary", "research_pack", "narrative", "analyst_inputs",
                                          "history"}
    assert all(f["bytes"] > 0 and len(f["sha256"]) == 64 for f in listed)
    path, name, media = output_file(out, "AUBANK", "pdf")
    assert name == "AUBANK_Equity_Research_Report.pdf" and media == "application/pdf" and path.read_bytes()[:4] == b"%PDF"


@pytest.fixture(scope="module")
def lender_service(tmp_path_factory):
    from equity_agent.server.config import ServerConfig
    from equity_agent.server.service import ToolService

    root = tmp_path_factory.mktemp("lender_server")
    cache = lender_cache(root / "cache")
    cfg = ServerConfig(tokens=("test-token-0123456789abcdef",), output_dir=root / "out", cache_dir=cache,
                       offline=True, rate_limit=100).validate()
    service = ToolService(cfg)
    yield service
    service.jobs.shutdown()


def test_server_runs_both_steps_for_a_lender(lender_service):
    """The CLI in a subprocess, as the server runs it: draft, validate-only, render, files."""
    svc = lender_service
    r = svc.start_draft("aubank.ns", token_id="tok")
    assert r["ok"] and r["started"]
    job = svc.jobs.wait(r["job"]["job_id"], 300)
    assert (job.status, job.exit_code, job.report_stage) == ("done", 0, "draft"), job.log_tail
    pack = svc.get_research_pack("AUBANK", token_id="tok")
    assert pack["ok"] and pack["research_pack"]["company"]["company_type"] == "lender"
    assert "nii_profit" in pack["research_pack"]["narrative_rules"]["thesis_exhibits"]
    nar = (AGENT / "AUBANK_narrative.json").read_text(encoding="utf-8")
    ai = (AGENT / "AUBANK_analyst_inputs.json").read_text(encoding="utf-8")
    ok = svc.validate_inputs("AUBANK", nar, ai)
    assert ok["ok"] and ok["valid"] and ok["would_render"] and ok["narrative"]["lint"]
    # without the bank build the narrative's credit_cost shock is not a driver; an industrial input is refused
    no_build = svc.validate_inputs("AUBANK", nar)
    assert no_build["ok"] and not no_build["valid"]
    assert any("'credit_cost' is not a model driver" in e for e in no_build["narrative"]["errors"])
    bad_ai = json.loads(ai)
    bad_ai["revenue_build"] = {"template": "generic"}
    bad = svc.validate_inputs("AUBANK", None, bad_ai)
    assert bad["ok"] and not bad["valid"]
    assert any("revenue_build is for non-financial companies" in e for e in bad["analyst_inputs"]["errors"])
    r = svc.start_render("AUBANK", nar, ai, token_id="tok")
    assert r["ok"], r
    job = svc.jobs.wait(r["job"]["job_id"], 300)
    assert (job.status, job.exit_code, job.report_stage) == ("done", 0, "final"), job.log_tail
    res = svc.get_summary_and_files("AUBANK", token_id="tok")
    assert res["ok"] and res["summary"]["report_stage"] == "final" and res["summary"]["company_type"] == "lender"
    assert res["summary"]["high_flags_unanswered"] == []
    keys = {f["key"] for f in res["files"]}
    assert {"excel", "pdf", "summary", "research_pack", "narrative", "analyst_inputs"} <= keys
    rejected = svc.start_draft(INSURER)
    job = svc.jobs.wait(rejected["job"]["job_id"], 300)
    assert (job.status, job.exit_code, job.error["code"]) == ("failed", 3, "company_type_not_supported")
    assert "insurer" in job.error["message"]


# --------------------------------------------------------------------------- #
# peers: lenders for a lender, no bank-layout pages for an industrial company
# --------------------------------------------------------------------------- #
def test_lender_peer_sets_contain_lenders_only():
    for sym in LENDERS:
        ps = lender_result(sym).peers
        assert ps is not None and len(ps.peers) >= 4
        assert all(p.book_value and p.pb for p in ps.peers)  # read from a lender page: book value and P/B
        assert sym not in [p.symbol for p in ps.peers]


def test_peer_fetch_keeps_the_two_layouts_apart(tmp_path):
    """``bank.peers.fetch_lender_peer`` drops a page in the industrial layout (and an insurer in the bank layout);
    ``peers.fetch_peer_snapshot`` (industrial peer sets) drops a page in the bank layout."""
    from equity_agent.bank.peers import fetch_lender_peer
    from equity_agent.peers import fetch_peer_snapshot
    from equity_agent.screener_client import ScreenerClient

    cache = lender_cache(tmp_path / "cache")
    for sym in ("TCS", INSURER):  # both views cached, so the offline client can read whichever it asks for
        shutil.copytree(cache / sym / "consolidated", cache / sym / "standalone")
    client = ScreenerClient(cache_dir=cache, offline=True)
    assert fetch_lender_peer(client, "TCS", True) is None  # an industrial company is not a lender's peer
    assert fetch_lender_peer(client, INSURER, True) is None  # nor is an insurer, whatever its layout
    peer = fetch_lender_peer(client, "AUBANK", False)
    assert peer is not None and peer.pb and peer.roe
    assert fetch_peer_snapshot(client, "AUBANK", False) is None  # a bank is not an industrial company's peer
    assert fetch_peer_snapshot(client, INSURER, True) is None
    assert fetch_peer_snapshot(client, "TCS", True) is not None


def test_industrial_run_is_unchanged_by_the_lender_wiring(res_tata):
    """An industrial result still takes the industrial writers, digest and summary."""
    from equity_agent.pipeline import RunResult, summary_dict

    assert isinstance(res_tata, RunResult) and not getattr(res_tata, "is_lender", False)
    s = summary_dict(res_tata)
    assert "company_type" not in s and "revenue_build" in s and "wacc" in s["valuation"]
    assert cli._digest(res_tata).splitlines()[4].startswith("WACC ")
