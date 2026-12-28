"""Primary-research source types: channel_check and expert_call (validation, citation and the disclosure)."""
import json
from pathlib import Path
from types import SimpleNamespace

from equity_agent.analyst_inputs import (PRIMARY_RESEARCH_TYPES, SOURCE_TYPES, source_text, source_type,
                                         validate_analyst_inputs)
from equity_agent.narrative import build_tokens, validate_narrative
from equity_agent.report.sections.appendix import PRIMARY_RESEARCH_NOTE, primary_research_note

AGENT = Path(__file__).resolve().parent / "fixtures" / "agent"
EXPERT = {"type": "expert_call", "title": "Call with a former plant head", "document": "Analyst call notes, 2026-10-02",
          "date": "2026-10-02"}


def _nar():
    return json.loads((AGENT / "TATATECH_narrative.json").read_text(encoding="utf-8"))


def _ai():
    return json.loads((AGENT / "TATATECH_analyst_inputs.json").read_text(encoding="utf-8"))


def test_types_are_known():
    assert set(PRIMARY_RESEARCH_TYPES) <= set(SOURCE_TYPES)


def test_narrative_with_a_channel_check_source_validates(res_tata):
    data = _nar()
    data["sources"][0]["type"] = "channel_check"
    errs, _ = validate_narrative(data, build_tokens(res_tata), [], "TATATECH")
    assert errs == []


def test_narrative_rejects_an_unknown_type(res_tata):
    data = _nar()
    data["sources"][0]["type"] = "rumour"
    errs, _ = validate_narrative(data, build_tokens(res_tata), [], "TATATECH")
    assert any("sources[0].type must be one of" in e and "expert_call" in e for e in errs)


def test_analyst_override_with_an_expert_call_source():
    d = _ai()
    d["driver_overrides"][0]["source"] = dict(EXPERT)
    assert validate_analyst_inputs(d, "TATATECH") == []
    d["driver_overrides"][0]["source"]["type"] = "rumour"
    assert any("source.type must be one of" in e for e in validate_analyst_inputs(d, "TATATECH"))


def test_source_type_reads_source_text():
    assert source_type(source_text(EXPERT)) == "expert_call"
    assert source_type("plain text") is None


def test_primary_research_note():
    ai = SimpleNamespace(entries=lambda: [{"source": source_text(EXPERT)}])
    assert primary_research_note(SimpleNamespace(narrative=None, analyst=ai)) == PRIMARY_RESEARCH_NOTE
    nar = {"sources": [{"id": 1, "type": "channel_check"}]}
    assert primary_research_note(SimpleNamespace(narrative=nar, analyst=None)) == PRIMARY_RESEARCH_NOTE
    plain = SimpleNamespace(entries=lambda: [{"source": source_text(dict(EXPERT, type="concall"))}])
    assert primary_research_note(SimpleNamespace(narrative={"sources": [{"id": 1, "type": "annual_report"}]},
                                                 analyst=plain)) is None
    assert PRIMARY_RESEARCH_NOTE.startswith("Some facts come from channel checks or expert calls")
