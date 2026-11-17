"""Task 20: complete frameworks, computed risk impacts, narrative lint in the summary, review status."""
import copy
import json
from datetime import date
from pathlib import Path

import pytest

from equity_agent.errors import InputValidationError
from equity_agent.narrative import build_tokens, validate_narrative

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "tests" / "fixtures" / "agent"
FLAGS = ["DCF_RELATIVE_DIVERGENCE"]


def _nar():
    return json.loads((AGENT / "TATATECH_narrative.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def res_ai(fixtures_dir):
    from equity_agent.pipeline import analyse

    return analyse("TATATECH", cache_dir=fixtures_dir, offline=True,
                   analyst_inputs_path=AGENT / "TATATECH_analyst_inputs.json")


@pytest.fixture(scope="module")
def ctx(res_ai):
    units = {d.key: d.unit for d in res_ai.drivers}
    return build_tokens(res_ai), units, list(res_ai.forecast.year_labels)


def _errs(data, ctx):
    tokens, units, labels = ctx
    return validate_narrative(data, tokens, FLAGS, "TATATECH", driver_units=units, year_labels=labels)[0]


def _load(res, data, tmp_path):
    from equity_agent.checks import high_flags
    from equity_agent.narrative import load_narrative

    p = tmp_path / "TATATECH_narrative.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return load_narrative(p, res, [f.code for f in high_flags(res.flags)])


def test_fixture_is_complete(ctx):
    assert _errs(_nar(), ctx) == []


@pytest.mark.parametrize("edit, needle", [
    (lambda d: d["pestle"].pop("legal"), "pestle.legal"),
    (lambda d: d["porter"].pop("rivalry"), "porter.rivalry"),
    (lambda d: d["swot"]["threats"].pop(), "swot.threats"),
    (lambda d: d["swot"].pop("opportunities"), "swot.opportunities"),
    (lambda d: d.update(esg="One ESG paragraph [1]."), "esg"),
    (lambda d: d["esg"].pop("governance"), "esg.governance"),
    (lambda d: d.update(review={"reviewed_by": "A. Analyst", "date": "2026-11-17"}), "review.role"),
    (lambda d: d.update(review={"reviewed_by": "A. Analyst", "role": "Analyst", "date": "17-11-2026"}), "review.date"),
    (lambda d: d["risks"][1].update(impact_on_tp_pct=-10), "impact_on_tp_pct"),
    (lambda d: d["risks"][0].update(impact_on_tp_pct=-0.1), "both"),
    (lambda d: d["risks"][0]["shock"].update(driver="no_such_driver"), "no_such_driver"),
    (lambda d: d["risks"][0]["shock"].update(years=["FY40E"]), "FY40E"),
    (lambda d: d["risks"][0]["shock"].update(delta=-3), "delta"),
    (lambda d: d["risks"][0]["shock"].update(years=[]), "years"),
])
def test_validator_cases(ctx, edit, needle):
    d = _nar()
    edit(d)
    errs = _errs(d, ctx)
    assert any(needle in e for e in errs), errs


def test_absent_frameworks_are_allowed(ctx):
    d = _nar()
    for k in ("pestle", "porter", "swot", "esg"):
        d.pop(k)
    assert _errs(d, ctx) == []


def test_incomplete_framework_exits_6(res_ai, tmp_path):
    d = _nar()
    d["pestle"].pop("social")
    with pytest.raises(InputValidationError) as exc:
        _load(res_ai, d, tmp_path)
    assert exc.value.exit_code == 6 and "pestle.social" in str(exc.value)


def test_shock_impact_equals_manual_rerun(res_ai, tmp_path):
    from equity_agent.drivers import Override
    from equity_agent.model_engine import run_forecast
    from equity_agent.valuation import compute_valuation

    nar = _load(res_ai, _nar(), tmp_path)
    imp = nar.risk_impacts[0]
    assert imp.basis == "model"
    # manual re-run: revenue growth 3 pp lower in FY27E and FY28E, every other year and driver unchanged
    r = res_ai
    d2 = copy.deepcopy(r.drivers)
    n = len(r.forecast.years)
    base = [r.drivers.value("sales_growth", "base", t) for t in range(n)]
    d2.overrides["sales_growth"] = {t: Override(base[t] - (0.03 if t < 2 else 0), "test") for t in range(n)}
    fc = run_forecast(r.fin, d2, r.forecast.scenario, n)
    assert fc.lines["sales"][2] / fc.lines["sales"][1] - 1 == pytest.approx(base[2])
    v2 = compute_valuation(r.fin, d2, fc, r.market, r.cfg, peers=r.peers, analyst=r.analyst,
                           valuation_date=date.fromisoformat(r.valuation.valuation_date),
                           compute_reverse=False, compute_extras=False)
    assert imp.target == pytest.approx(v2.target_price, rel=1e-9)
    assert imp.pct == pytest.approx(v2.target_price / r.valuation.target_price - 1, rel=1e-9)
    assert imp.pct < 0
    assert "FY27E" in imp.description and "FY28E" in imp.description
    est = nar.risk_impacts[1]
    assert est.basis == "analyst estimate" and est.pct == pytest.approx(-0.05)
    assert est.target == pytest.approx(r.valuation.target_price * 0.95)


def test_risk_impact_exceeds_bear_lint(res_ai, tmp_path):
    v = res_ai.valuation
    bear = v.scenarios["bear"].target / v.target_price - 1
    d = _nar()
    d["risks"][1]["impact_on_tp_pct"] = round(bear - 0.05, 3)
    nar = _load(res_ai, d, tmp_path)
    assert any(w.startswith("RISK_IMPACT_EXCEEDS_BEAR") and "risks[1]" in w for w in nar.lint)
    d["risks"][1]["impact_on_tp_pct"] = round(bear / 2, 3)
    nar = _load(res_ai, d, tmp_path)
    assert not any(w.startswith("RISK_IMPACT_EXCEEDS_BEAR") for w in nar.lint)


def test_lint_and_review_in_summary(res_ai, tmp_path):
    from equity_agent.pipeline import summary_dict

    res = copy.copy(res_ai)
    res.narrative = _load(res_ai, _nar(), tmp_path)
    s = summary_dict(res)
    assert any("450" in w for w in s["narrative_lint"])
    assert not any("Narrative lint" in w for w in s["warnings"])
    assert s["narrative_review"] is None and s["reviewed_by_human"] is False
    assert s["risk_impacts"][0]["basis"] == "model" and s["risk_impacts"][1]["basis"] == "analyst estimate"
    res_draft = copy.copy(res_ai)
    res_draft.narrative = None
    sd = summary_dict(res_draft)
    assert sd["narrative_lint"] is None and sd["reviewed_by_human"] is False


def _pdf_text(res, path):
    from pypdf import PdfReader

    from equity_agent.pdf_report import write_pdf

    write_pdf(path, res)
    return "\n".join(p.extract_text() or "" for p in PdfReader(path).pages)


def test_disclosures_follow_review_status(res_ai, tmp_path):
    res = copy.copy(res_ai)
    res.narrative = _load(res_ai, _nar(), tmp_path)
    text = _pdf_text(res, tmp_path / "unreviewed.pdf")
    flat = " ".join(text.split())
    assert "Not reviewed by a human analyst" in flat
    assert "Narrative checks for the reviewer" in flat and "450" in flat
    assert "analyst estimate" in flat and "FY27E" in flat
    d = _nar()
    d["review"] = {"reviewed_by": "Test Reviewer", "role": "Senior analyst", "date": "2026-11-17"}
    res.narrative = _load(res_ai, d, tmp_path)
    flat = " ".join(_pdf_text(res, tmp_path / "reviewed.pdf").split())
    assert "Not reviewed by a human analyst" not in flat
    assert "Reviewed by Test Reviewer (Senior analyst) on 17 November 2026" in flat
    assert "Narrative checks for the reviewer" not in flat
