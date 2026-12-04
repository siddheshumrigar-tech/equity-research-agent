"""Step 2b: the guidance record and the promoter pledge in analyst_inputs.json. Both are sourced, change no number,
are stored with each final render in the history file, and show as non-model entries in the workbook and the PDF."""
import copy
import json

import openpyxl
import pytest
from pypdf import PdfReader

from conftest import FIXTURES, ROOT
from equity_agent import history
from equity_agent.analyst_inputs import (GUIDANCE_METRICS, SCHEMA_EXAMPLE, guidance_period, parse_analyst_inputs,
                                         validate_analyst_inputs)
from equity_agent.errors import InputValidationError

AGENT = ROOT / "tests" / "fixtures" / "agent"
SRC = {"type": "concall", "title": "SAMPLE Q2 FY27 earnings call", "url": "https://example.com/q2fy27",
       "date": "2026-10-20"}
SHP = {"type": "exchange_filing", "title": "SAMPLE shareholding pattern, Sep 2026", "url": "https://example.com/shp",
       "date": "2026-10-21"}
GUIDANCE = [
    {"metric": "revenue_growth", "period": "FY27E", "low": 0.10, "high": 0.12, "unit": "pct",
     "date_given": "2026-10-20", "source": SRC},
    {"id": "margin", "metric": "ebitda_margin", "period": "FY28", "value": 0.18, "unit": "pct",
     "date_given": "2026-10-20", "note": "Exit margin", "source": SRC},
    {"metric": "capex", "period": "FY27", "value": 150, "unit": "cr", "date_given": "2026-10-20", "source": SRC},
    {"metric": "other", "label": "Net headcount addition", "period": "q3 fy27", "value": 500, "unit": "people",
     "date_given": "2026-10-20", "source": SRC},
]
PLEDGE = {"pledged_share": 0.12, "as_of": "2026-09-30", "source": SHP}


def _errs(**blocks):
    return validate_analyst_inputs({"symbol": "X", **blocks}, "X")


def _base():
    return json.loads((AGENT / "TATATECH_analyst_inputs.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------------------------- validation
def test_guidance_valid_and_normalised():
    assert _errs(guidance=GUIDANCE) == []
    ai = parse_analyst_inputs({"symbol": "X", "guidance": GUIDANCE}, "X")
    g = {x["id"]: x for x in ai.guidance}
    assert list(g) == ["g1", "margin", "g3", "g4"]  # ids by position unless given
    assert g["g1"]["period"] == "FY27" and g["g1"]["period_type"] == "year"
    assert (g["g1"]["value"], g["g1"]["low"], g["g1"]["high"]) == (None, 0.10, 0.12)
    assert g["g1"]["scoreable"] and g["g1"]["label"] == "Revenue growth" and g["g1"]["unit_label"] == "%"
    assert g["margin"]["value"] == 0.18 and g["margin"]["low"] is None and g["margin"]["note"] == "Exit margin"
    assert g["g3"]["unit_label"] == "₹ Cr"
    assert g["g4"]["period"] == "Q3 FY27" and g["g4"]["period_type"] == "interim"
    assert g["g4"]["scoreable"] is False and g["g4"]["label"] == "Net headcount addition"
    assert all(x["source"] == SRC and "SAMPLE Q2 FY27 earnings call" in x["source_text"] for x in ai.guidance)
    json.dumps(ai.guidance_record())  # JSON-ready
    assert {"revenue_growth", "ebitda_margin", "capex", "tax_rate"} <= set(GUIDANCE_METRICS)


def test_guidance_period_forms():
    assert guidance_period("FY27E") == "FY27" and guidance_period("fy27") == "FY27"
    assert guidance_period("Q3FY27") == "Q3 FY27" and guidance_period("H1 FY28E") == "H1 FY28"
    assert guidance_period("9M FY27") == "9M FY27"
    for bad in ("2027", "FY2027", "Q5 FY27", "next year", "", None):
        assert guidance_period(bad) is None


@pytest.mark.parametrize("change, message", [
    ({"source": None}, "missing 'source'"),
    ({"source": {**SRC, "date": "Oct 2026"}}, "source.date must be YYYY-MM-DD"),
    ({"metric": "volumes"}, "metric must be one of"),
    ({"period": "next year"}, "period must be a fiscal year"),
    ({"unit": "cr"}, "unit for revenue_growth must be one of pct"),
    ({"low": 0.12, "high": 0.10}, "low <= high"),
    ({"value": 0.11}, "either 'value' or a 'low' and 'high' range"),
    ({"low": 10, "high": 12}, "percentages are decimals"),
    ({"date_given": "20 Oct 2026"}, "date_given"),
])
def test_guidance_rejected(change, message):
    errs = _errs(guidance=[{**GUIDANCE[0], **change}])
    assert any(message in e for e in errs), errs


def test_guidance_other_needs_label_and_unit_and_ids_are_unique():
    other = {k: v for k, v in GUIDANCE[3].items() if k not in ("label", "unit")}
    errs = _errs(guidance=[other])
    assert any("needs a label" in e for e in errs) and any("unit is required" in e for e in errs)
    no_value = {k: v for k, v in GUIDANCE[1].items() if k != "value"}
    assert any("either 'value'" in e for e in _errs(guidance=[no_value]))
    dup = [{**GUIDANCE[0], "id": "a"}, {**GUIDANCE[1], "id": "a"}]
    assert any("used more than once" in e for e in _errs(guidance=dup))
    assert _errs(guidance="grow 10%") == ["guidance must be a list of entries."]
    with pytest.raises(InputValidationError):
        parse_analyst_inputs({"symbol": "X", "guidance": [{**GUIDANCE[0], "source": None}]}, "X")


def test_pledge_validation():
    assert _errs(promoter_pledge=PLEDGE) == []
    assert _errs(promoter_pledge={**PLEDGE, "previous_share": 0.08, "previous_as_of": "2026-06-30"}) == []
    for change, message in (({"pledged_share": 12}, "between 0 and 1"), ({"as_of": "Sep 2026"}, "as_of must be"),
                            ({"source": None}, "missing 'source'"),
                            ({"previous_share": 0.08}, "previous_as_of"),
                            ({"previous_share": 0.08, "previous_as_of": "2026-12-31"}, "must be before as_of"),
                            ({"previous_share": 2, "previous_as_of": "2026-06-30"}, "previous_share must be")):
        errs = _errs(promoter_pledge={**PLEDGE, **change})
        assert any(message in e for e in errs), (change, errs)
    ai = parse_analyst_inputs({"symbol": "X", "promoter_pledge": PLEDGE}, "X")
    assert ai.promoter_pledge["pledged_share"] == 0.12
    assert parse_analyst_inputs({"symbol": "X"}, "X").promoter_pledge is None


def test_schema_example_documents_both_blocks():
    assert "guidance" in SCHEMA_EXAMPLE and "promoter_pledge" in SCHEMA_EXAMPLE
    assert {"metric", "period", "unit", "date_given", "source"} <= set(SCHEMA_EXAMPLE["guidance"][0])
    assert {"pledged_share", "as_of", "source"} <= set(SCHEMA_EXAMPLE["promoter_pledge"])


# ---------------------------------------------------------------------------------------------- guidance_id
def test_driver_override_can_point_to_a_guidance_entry():
    data = {"symbol": "X", "guidance": GUIDANCE,
            "driver_overrides": [{"driver": "ebitda_margin", "guidance_id": "margin"},
                                 {"driver": "sales_growth", "guidance_id": "g1", "years": {"FY27": 0.11}}]}
    assert validate_analyst_inputs(data, "X") == []
    ai = parse_analyst_inputs(data, "X")
    first, second = ai.driver_overrides
    assert first["years"] == {"FY28": 0.18} and first["source"] == SRC  # value and source from the guidance
    assert first["rationale"] == "Management guidance (margin)"
    assert second["years"] == {"FY27": 0.11} and second["source"] == SRC  # a range: the analyst picks the value
    assert "source" not in data["driver_overrides"][0]  # the input is not modified


def test_guidance_id_errors():
    def errs(ov):
        return validate_analyst_inputs({"symbol": "X", "guidance": GUIDANCE, "driver_overrides": [ov]}, "X")

    assert any("guidance_id 'nope' is not an id" in e for e in errs({"driver": "sales_growth", "guidance_id": "nope"}))
    for ov in ({"driver": "sales_growth", "guidance_id": "g1"},  # a range has no single value
               {"driver": "sales_growth", "guidance_id": "margin"},  # another metric
               {"driver": "dso", "guidance_id": "g4"}):  # not a driver metric, and a quarter
        assert any("cannot supply the value" in e for e in errs(ov)), ov
    # without guidance_id the source is still required
    assert any("missing 'source'" in e for e in errs({"driver": "sales_growth", "years": {"FY27": 0.1}}))


# ---------------------------------------------------------------------------------------------- final render
@pytest.fixture(scope="module")
def final_with_guidance(tmp_path_factory):
    """TATATECH final render with a guidance record and a pledge on top of the sample analyst inputs; history on."""
    from equity_agent.checks import high_flags
    from equity_agent.narrative import load_narrative
    from equity_agent.pipeline import analyse, write_outputs

    out = tmp_path_factory.mktemp("guidance")
    data = _base()
    data["guidance"] = copy.deepcopy(GUIDANCE)
    data["promoter_pledge"] = dict(PLEDGE)
    path = out / "TATATECH_analyst_inputs.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    mp = pytest.MonkeyPatch()
    mp.delenv("EQUITY_AGENT_NO_HISTORY", raising=False)
    try:
        res = analyse("TATATECH", cache_dir=FIXTURES, offline=True, analyst_inputs_path=path)
        res.narrative = load_narrative(AGENT / "TATATECH_narrative.json", res, [f.code for f in high_flags(res.flags)])
        write_outputs(res, out, make_pdf=True)
    finally:
        mp.undo()
    return res, out


def test_guidance_changes_no_number(final_with_guidance, built_tata_final):
    res, _ = final_with_guidance
    v, w = res.valuation, built_tata_final.valuation
    assert (v.target_price, v.rating, v.dcf_value, v.pe_value, v.ev_ebitda_value) == \
        (w.target_price, w.rating, w.dcf_value, w.pe_value, w.ev_ebitda_value)
    assert res.forecast.lines["sales"] == built_tata_final.forecast.lines["sales"]
    assert res.forecast.lines["eps"] == built_tata_final.forecast.lines["eps"]
    ents = [e for e in res.analyst.entries() if e["kind"] in ("guidance", "pledge")]
    assert len(ents) == 5 and not any(e["changes_model"] for e in ents)
    # the pledge (12%, no earlier figure) adds a medium company flag and nothing else
    codes = {f.code: f.severity for f in res.flags}
    assert codes.pop("PROMOTER_PLEDGE") == "medium"
    assert codes == {f.code: f.severity for f in built_tata_final.flags}


def test_final_render_stores_guidance_in_the_history_file(final_with_guidance):
    res, out = final_with_guidance
    lines = (out / "history" / "TATATECH.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert [g["id"] for g in rec["guidance"]] == ["g1", "margin", "g3", "g4"]
    g1 = rec["guidance"][0]
    assert g1 == {"id": "g1", "metric": "revenue_growth", "label": "Revenue growth", "period": "FY27",
                  "period_type": "year", "value": None, "low": 0.10, "high": 0.12, "unit": "pct", "unit_label": "%",
                  "date_given": "2026-10-20", "scoreable": True, "note": "", "source": SRC,
                  "source_text": g1["source_text"]}
    assert rec["guidance"][3]["scoreable"] is False and rec["guidance"][3]["value"] == 500
    assert rec["promoter_pledge"]["pledged_share"] == 0.12 and rec["promoter_pledge"]["source"] == SHP
    assert "PROMOTER_PLEDGE" in rec["flags"]["company"] and "CASH_CONVERSION_WEAK" in rec["flags"]["company"]
    assert "DCF_RELATIVE_DIVERGENCE" in rec["flags"]["model"]
    assert rec["target"] == pytest.approx(round(res.valuation.target_price, 2))  # the existing fields are unchanged
    loaded = history.load(out / "history" / "TATATECH.jsonl")
    log = history.guidance_log(loaded)
    assert len(log) == 4 and all(g["recorded_on"] == rec["date"] for g in log)
    s = json.loads((out / "TATATECH_summary.json").read_text(encoding="utf-8"))
    assert len(s["guidance"]) == 4 and s["promoter_pledge"]["pledged_share"] == 0.12
    pack = json.loads((out / "TATATECH_research_pack.json").read_text(encoding="utf-8"))
    assert len(pack["guidance_recorded"]) == 4 and "guidance" in pack["analyst_inputs_schema"]
    assert {"guidance", "guidance_id", "promoter_pledge"} <= set(pack["analyst_inputs_rules"])


def test_guidance_log_keeps_the_latest_statement():
    def rec(date, low, given):
        return {"date": date, "target": 100.0, "guidance": [
            {"id": "g1", "metric": "revenue_growth", "label": "Revenue growth", "period": "FY27", "low": low,
             "high": 0.12, "value": None, "date_given": given, "scoreable": True}]}

    log = history.guidance_log([rec("2026-08-01", 0.10, "2026-07-20"), rec("2026-11-01", 0.08, "2026-10-20"),
                                {"date": "2026-11-05", "target": 101.0}])  # an old record without the key
    assert len(log) == 1 and log[0]["low"] == 0.08 and log[0]["recorded_on"] == "2026-11-01"
    assert history.guidance_log([]) == []


def test_workbook_lists_guidance_as_non_model_entries(final_with_guidance):
    res, _ = final_with_guidance
    ws = openpyxl.load_workbook(res.xlsx_path)["Analyst Inputs"]
    assert ws["G4"].value == "Changes the model"
    rows = {ws.cell(r, 1).value: r for r in range(5, ws.max_row + 1)}
    r = rows["Guidance g1: Revenue growth, FY27"]
    assert ws.cell(r, 2).value == "10.0% to 12.0%" and ws.cell(r, 7).value == "no (record only)"
    assert "SAMPLE Q2 FY27 earnings call" in ws.cell(r, 6).value
    assert ws.cell(r, 2).fill.fill_type is None  # not an orange model input
    m = rows["Guidance margin: EBITDA margin, FY28"]
    assert ws.cell(m, 2).value == 0.18 and ws.cell(m, 2).number_format.endswith("0.0%")
    o = rows["Guidance g4: Net headcount addition, Q3 FY27"]
    assert ws.cell(o, 2).value == "500" and "not scoreable" in ws.cell(o, 5).value
    p = rows["Promoter pledge"]
    assert ws.cell(p, 2).value == 0.12 and ws.cell(p, 7).value == "no (record only)"
    d = rows["Driver: sales_growth FY27E"]
    assert ws.cell(d, 7).value == "yes" and ws.cell(d, 2).fill.start_color.rgb.endswith("FCE4D6")
    chk = openpyxl.load_workbook(res.xlsx_path)["Checks"]
    labels = [chk.cell(rr, 1).value for rr in range(1, chk.max_row + 1)]
    assert "Promoter shares pledged" in labels


def test_pdf_lists_guidance_apart_from_model_inputs(final_with_guidance, built_tata_final):
    res, _ = final_with_guidance
    text = "".join(p.extract_text() for p in PdfReader(res.pdf_path).pages)
    flat = " ".join(text.split())
    assert "Management guidance and promoter pledge on record (no effect on the model)" in flat
    assert flat.index("Analyst inputs that change the model") < flat.index("Management guidance and promoter pledge")
    assert "10.0% to 12.0%" in flat and "Net headcount addition" in flat and "not scoreable" in flat
    assert "Promoter shares pledged" in flat
    assert any(e.startswith("Management guidance and promoter pledge") for e in res.report_exhibits)
    other = " ".join("".join(p.extract_text() for p in PdfReader(built_tata_final.pdf_path).pages).split())
    assert "Management guidance and promoter pledge" not in other  # nothing on record: no empty exhibit
