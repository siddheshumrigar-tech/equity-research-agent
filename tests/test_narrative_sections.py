"""Host-agent-sourced market sizing (TAM / SAM / SOM) and value-chain narrative sections."""
import copy
import json
from pathlib import Path

import pytest
from pypdf import PdfReader

from equity_agent.narrative import (MARKET_LEVELS, VALUE_CHAIN_MIN, VALUE_CHAIN_ROLES, build_tokens, market_cagr,
                                    market_year, validate_narrative)
from equity_agent.report.styles import fmt_pct

AGENT = Path(__file__).resolve().parent / "fixtures" / "agent"
NAR = json.loads((AGENT / "TATATECH_narrative.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def tokens(res_tata):
    return build_tokens(res_tata)


def _errs(data, tokens):
    return validate_narrative(data, tokens, [], "TATATECH")[0]


def _with(**changes):
    d = copy.deepcopy(NAR)
    row = d["market_sizing"]["markets"][0]
    for k, v in changes.items():
        if v is None:
            row.pop(k, None)
        else:
            row[k] = v
    return d


def test_complete_fixture_validates(tokens):
    assert _errs(copy.deepcopy(NAR), tokens) == []
    assert MARKET_LEVELS == ("TAM", "SAM", "SOM") and VALUE_CHAIN_ROLES == ("present", "partial", "absent")


def test_source_ids_missing_or_unknown(tokens):
    assert any("source_ids must list" in e for e in _errs(_with(source_ids=None), tokens))
    assert any("source_ids must list" in e for e in _errs(_with(source_ids=[]), tokens))
    assert any("source_ids 9 have no matching" in e for e in _errs(_with(source_ids=[1, 9]), tokens))


def test_base_value_must_be_positive(tokens):
    for v in (0, -5, "100"):
        assert any("base_value must be a number above 0" in e for e in _errs(_with(base_value=v), tokens))


def test_target_year_after_base(tokens):
    assert any("must come after base_year" in e for e in _errs(_with(target_year="FY25"), tokens))
    assert any("must come after base_year" in e for e in _errs(_with(target_year=2026), tokens))
    assert any("needs a target_value above 0" in e for e in _errs(_with(target_value=None), tokens))
    assert any("target_value needs a target_year" in e for e in _errs(_with(target_year=None), tokens))
    assert _errs(_with(target_year=None, target_value=None), tokens) == []


def test_bad_level(tokens):
    assert any("level must be one of TAM, SAM, SOM" in e for e in _errs(_with(level="TOTAL"), tokens))


def test_value_chain_needs_two_stages(tokens):
    d = copy.deepcopy(NAR)
    d["value_chain"]["stages"] = d["value_chain"]["stages"][:1]
    assert any(f"at least {VALUE_CHAIN_MIN} stages" in e for e in _errs(d, tokens))


def test_value_chain_bad_role(tokens):
    d = copy.deepcopy(NAR)
    d["value_chain"]["stages"][1]["company_role"] = "dominant"
    assert any("stages[1].company_role must be one of present, partial, absent" in e for e in _errs(d, tokens))


def test_value_chain_text_citations_are_checked(tokens):
    d = copy.deepcopy(NAR)
    d["value_chain"]["stages"][0]["description"] = "Unknown source [7]"
    assert any("value_chain.stages[0].description: citation [7]" in e for e in _errs(d, tokens))


def test_cagr_is_the_hand_formula():
    row = {"base_year": "FY26", "base_value": 25000, "target_year": "FY31", "target_value": 40000}
    assert market_cagr(row) == pytest.approx((40000 / 25000) ** (1 / 5) - 1)
    assert market_cagr({"base_year": 2025, "base_value": 100, "target_year": "2030", "target_value": 200}) == \
        pytest.approx(2 ** (1 / 5) - 1)
    assert market_cagr({"base_year": "FY26", "base_value": 100}) is None
    assert market_year("FY2026") == 2026 and market_year("FY26E") == 2026 and market_year("26") is None


def test_pdf_shows_both_exhibits(built_tata_final):
    text = "".join(p.extract_text() or "" for p in PdfReader(built_tata_final.pdf_path).pages)
    assert "Market size: ₹ Cr, engineering R&D services" in text
    assert "Value chain and the company's position" in text
    for row in NAR["market_sizing"]["markets"]:
        assert fmt_pct(market_cagr(row), 1) in text
