"""Task 19: exhibit registry (no repeated charts), analyst-inputs table, market share."""
import copy
import json
import re
from pathlib import Path

import pytest
from pypdf import PdfReader

AGENT = Path(__file__).resolve().parent / "fixtures" / "agent"


def _text(path):
    return "\n".join(p.extract_text() or "" for p in PdfReader(path).pages)


def _narrative():
    return json.loads((AGENT / "TATATECH_narrative.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ["built_tata", "built_asian", "built_tcs", "built_reliance", "built_tata_final"])
def test_exhibit_titles_and_keys_unique(name, request):
    b = request.getfixturevalue(name)
    titles = [t.lower() for t in b.report_exhibits]
    assert len(set(titles)) == len(titles), [t for t in titles if titles.count(t) > 1]
    keys = [k for k in b.report_exhibit_keys.values()]
    assert len(set(keys)) == len(keys)


def test_thesis_repeats_print_a_reference(built_tata_final):
    """The fixture thesis asks for rev_ebitda, roe and peers_pe: ROE is already in the story-in-charts page, so the
    thesis points to it; revenue / EBITDA margin is drawn in the thesis and the performance section points back."""
    text = _text(built_tata_final.pdf_path)
    keys = built_tata_final.report_exhibit_keys  # key -> exhibit number
    roe, rev = keys["roe"], keys["rev_ebitda"]
    assert re.search(rf"[Ss]ee Exhibit {roe}\b", text)
    assert re.search(rf"[Ss]ee Exhibit {rev}\b", text)
    assert sum(1 for t in built_tata_final.report_exhibits if t.startswith("Revenue and EBITDA margin")) == 1


def test_validator_rejects_unknown_thesis_exhibit(res_tata):
    from equity_agent.narrative import THESIS_EXHIBITS, build_tokens, validate_narrative

    d = _narrative()
    d["thesis_points"][0]["exhibit"] = "pie_of_everything"
    errs, _ = validate_narrative(d, build_tokens(res_tata), [], "TATATECH")
    assert any("thesis_points[0].exhibit" in e for e in errs)
    for key in ("quarterly_margin", "revenue_build", "segment_mix", "cc_growth", "peer_scatter"):
        assert key in THESIS_EXHIBITS
        d["thesis_points"][0]["exhibit"] = key
        errs, _ = validate_narrative(d, build_tokens(res_tata), [], "TATATECH")
        assert not any("exhibit" in e for e in errs), errs


def test_market_share_validation(res_tata):
    from equity_agent.narrative import build_tokens, validate_narrative

    tokens = build_tokens(res_tata)
    d = _narrative()
    d["market_share"][1]["share"] = 0.85  # 12% + 85% + 8% > 100%
    errs, _ = validate_narrative(d, tokens, [], "TATATECH")
    assert any("market_share" in e and "100%" in e for e in errs)
    d = _narrative()
    d["market_share"][2]["metric"] = "Another measure"
    errs, _ = validate_narrative(d, tokens, [], "TATATECH")
    assert any("market_share" in e and "one metric" in e for e in errs)
    errs, _ = validate_narrative(_narrative(), tokens, [], "TATATECH")
    assert not errs


def test_one_market_share_exhibit_with_metric_in_title(built_tata_final):
    ms = [t for t in built_tata_final.report_exhibits if "market share" in t.lower()]
    assert ms == ["Market share: Sample share measure"]
    text = _text(built_tata_final.pdf_path)
    assert "Rest of market" in text


def test_analyst_inputs_exhibit_lists_only_model_inputs(built_tata_final):
    titles = built_tata_final.report_exhibits
    assert "Analyst inputs that change the model" in titles
    assert not any("Analyst inputs applied" in t for t in titles)
    text = _text(built_tata_final.pdf_path)
    start = text.index("Analyst inputs that change the model")
    block = text[start:text.index("Source:", start)]
    assert "Catalyst" not in block and "Segment:" not in block
    assert "http" not in block


def test_entries_mark_model_inputs(res_tata):
    from equity_agent.analyst_inputs import load_analyst_inputs, short_source

    ai = load_analyst_inputs(AGENT / "TATATECH_analyst_inputs.json", "TATATECH")
    ents = ai.entries()
    assert any(e["item"].startswith("Catalyst") and not e["changes_model"] for e in ents)
    assert all(e["changes_model"] for e in ents if e["item"].startswith(("Driver", "Terminal", "Peer", "SOTP")))
    assert short_source({"title": "Annual Report FY26", "type": "annual_report", "date": "2026-06-30",
                         "url": "https://example.com/ar.pdf"}) == "Annual Report FY26, 2026-06-30"


def test_analyst_input_sources_listed_in_full(built_tata_final):
    text = _text(built_tata_final.pdf_path)
    i = text.index("Analyst input sources")
    assert "example.com" in text[i:i + 3000]  # the URL prints as its domain, hyperlinked to the full address
    from pypdf import PdfReader

    uris = [a.get_object()["/A"].get("/URI") for p in PdfReader(built_tata_final.pdf_path).pages
            for a in (p.get("/Annots") or []) if a.get_object().get("/A")]
    assert any(str(u).startswith("https://example.com/") for u in uris)


def _ctx(res, tmp_path):
    from equity_agent.report.charts import Charts
    from equity_agent.report.common import R
    from equity_agent.report.layout import Exhibits
    from equity_agent.report.styles import Theme

    th = Theme(res.palette)
    return R(res=res, theme=th, charts=Charts(th, tmp_path), ex=Exhibits(th), tmp=tmp_path)


@pytest.fixture(scope="module")
def res_tcs_build(fixtures_dir):
    from equity_agent.pipeline import analyse

    return analyse("TCS", cache_dir=fixtures_dir, offline=True, analyst_inputs_path=AGENT / "TCS_analyst_inputs.json")


def test_new_thesis_charts(res_tcs_build, res_tcs, tmp_path):
    from equity_agent.report.sections.research import _thesis_chart

    r = _ctx(res_tcs_build, tmp_path)
    for key, word in (("revenue_build", "segment"), ("segment_mix", "segment"), ("cc_growth", "constant-currency"),
                      ("peer_scatter", "peer"), ("quarterly_margin", "quarter")):
        p, title, _ = _thesis_chart(r, key, 200, 140, f"t_{key}")
        assert p and Path(p).exists(), key
        assert word in title.lower(), (key, title)
    # without a revenue build the build charts are left out
    r0 = _ctx(res_tcs, tmp_path)
    assert _thesis_chart(r0, "revenue_build", 200, 140, "t0")[0] is None
    assert _thesis_chart(r0, "cc_growth", 200, 140, "t1")[0] is None


def test_cc_growth_series(res_tcs_build):
    from equity_agent.report.sections.research import cc_vs_reported

    labels, cc, rep = cc_vs_reported(res_tcs_build)
    rb = res_tcs_build.drivers.revenue_build
    n = len(res_tcs_build.forecast.year_labels)
    assert labels[-n:] == list(res_tcs_build.forecast.year_labels)
    assert rep[-n:] == pytest.approx(rb.growth)
    # forecast cc growth = segment cc growth weighted by last year's segment revenue
    s0 = rb.segments
    base = {s.name: s.history["revenue_cr"][rb.base_year] for s in s0}
    tot = sum(base.values())
    exp = sum(base[s.name] / tot * s.forecast["cc_growth"][0] for s in s0)
    assert cc[-n] == pytest.approx(exp)
