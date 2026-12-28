"""PowerPoint pitch deck (report/deck.py, CLI --pptx): the same numbers and formatters as the PDF, and the shipped
health scorecard values without recomputation."""
import json
from pathlib import Path

import pytest
from pypdf import PdfReader

pptx = pytest.importorskip("pptx")

from equity_agent.narrative import CITE_RE  # noqa: E402
from equity_agent.report.styles import fmt_rs  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "screener"


def _texts(slide) -> str:
    """Every text on a slide: text boxes and table cells."""
    out = []
    for shape in slide.shapes:
        if shape.has_text_frame:
            out.append(shape.text_frame.text)
        if getattr(shape, "has_table", False) and shape.has_table:
            for row in shape.table.rows:
                out += [cell.text for cell in row.cells]
    return "\n".join(out)


def _tables(slide):
    return [s.table for s in slide.shapes if getattr(s, "has_table", False) and s.has_table]


@pytest.fixture(scope="module")
def deck_tcs(res_tcs, tmp_path_factory):
    from equity_agent.report.deck import write_deck

    path = write_deck(tmp_path_factory.mktemp("deck") / "TCS_Pitch_Deck.pptx", res_tcs)
    return pptx.Presentation(path)


def test_deck_opens_with_the_slides(deck_tcs):
    slides = list(deck_tcs.slides)
    assert len(slides) >= 8
    titles = [_texts(s) for s in slides]
    for want in ("Investment summary", "Financial summary", "Valuation", "Scenarios",
                 "Operating leverage and capital allocation", "Financial health", "Disclosures"):
        assert any(want in t for t in titles), want
    assert deck_tcs.slide_width / deck_tcs.slide_height == pytest.approx(16 / 9, rel=1e-3)
    assert any(s.shape_type == 13 for sl in slides for s in sl.shapes)  # charts inserted as pictures


def test_title_slide_target_matches_pdf_page_one(deck_tcs, res_tcs, built_tcs):
    v = res_tcs.valuation
    first = _texts(deck_tcs.slides[0])
    assert fmt_rs(v.target_price) in first and v.rating in first and res_tcs.fin.name in first
    assert "DRAFT" in first  # no narrative
    p1 = PdfReader(built_tcs.pdf_path).pages[0].extract_text()
    assert fmt_rs(built_tcs.valuation.target_price) == fmt_rs(v.target_price)
    assert fmt_rs(v.target_price) in p1


def test_valuation_slide_has_each_method_value(deck_tcs, res_tcs):
    v = res_tcs.valuation
    slide = next(s for s in deck_tcs.slides if _tables(s) and _tables(s)[0].cell(0, 0).text == "Method")
    cells = [c.text for t in _tables(slide) for row in t.rows for c in row.cells]
    values = [x for x in v.method_values.values() if x is not None]
    assert values
    for x in values:
        assert fmt_rs(x) in cells
    assert fmt_rs(v.target_price) in cells
    assert "Dividend discount cross-check" in _texts(slide)
    d = v.ddm
    assert d is not None and fmt_rs(d.value_12m) in _texts(slide)


def test_health_slide_reuses_the_scorecard(deck_tcs, res_tcs):
    from equity_agent.report.sections.scorecard import table_spec

    sc = res_tcs.scores
    slide = next(s for s in deck_tcs.slides if "Financial health" in _texts(s))
    text = _texts(slide)
    assert sc.variant_label in text
    cells = [c.text for t in _tables(slide) for row in t.rows for c in row.cells]
    for key, label, zkey, fmt in table_spec(sc):
        val = sc.latest(key)
        assert label in cells
        assert ("n/a" if val is None else fmt(val)) in cells
        if zkey and sc.latest(zkey):
            assert sc.latest(zkey) in cells


def _disclosure_text(deck) -> str:
    return " ".join(_texts(next(s for s in deck.slides if "Disclosures" in _texts(s))).split())


def test_disclosures_match_the_pdf(deck_tcs, built_tata_final, tmp_path):
    """The deck carries the PDF's preparation sentence (review status included) and the interests statement."""
    from equity_agent.report.deck import write_deck
    from equity_agent.report.sections.appendix import INTERESTS_TEXT

    draft = _disclosure_text(deck_tcs)
    assert "no analyst has reviewed it" in draft and INTERESTS_TEXT in draft
    res = built_tata_final
    assert res.narrative is not None and not getattr(res.narrative, "review", None)
    final = pptx.Presentation(write_deck(tmp_path / "TATATECH_Pitch_Deck.pptx", res))
    text = _disclosure_text(final)
    assert "Final" in _texts(final.slides[0])
    assert "Not reviewed by a human analyst." in text and INTERESTS_TEXT in text
    pdf = " ".join(" ".join((p.extract_text() or "").split()) for p in PdfReader(res.pdf_path).pages)
    assert "Not reviewed by a human analyst." in pdf
    assert not any(CITE_RE.search(_texts(s)) for s in final.slides)  # no dangling [n] markers in the deck


def test_deck_failure_keeps_the_pack_and_the_summary(tmp_path, monkeypatch):
    from equity_agent import cli
    from equity_agent.report import deck

    def boom(path, res):
        raise RuntimeError("deck broke")

    monkeypatch.setattr(deck, "write_deck", boom)
    out = tmp_path / "broken"
    assert cli.main(["--ticker", "TATATECH", "--offline", "--cache-dir", str(FIXTURES), "--output-dir", str(out),
                     "--no-pdf", "--pptx"]) == 0
    summary = json.loads((out / "TATATECH_summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "ok" and summary["files"]["pptx"] is None
    assert any("Pitch deck not written (RuntimeError: deck broke)" in w for w in summary["warnings"])
    assert (out / "TATATECH_research_pack.json").is_file() and not list(out.glob("*.pptx"))


def test_cli_pptx_flag_writes_the_deck(tmp_path, capsys):
    from equity_agent import cli

    out = tmp_path / "with"
    code = cli.main(["--ticker", "TATATECH", "--offline", "--cache-dir", str(FIXTURES), "--output-dir", str(out),
                     "--no-pdf", "--pptx"])
    assert code == 0
    deck = out / "TATATECH_Pitch_Deck.pptx"
    assert deck.is_file() and len(pptx.Presentation(str(deck)).slides) >= 8
    summary = json.loads((out / "TATATECH_summary.json").read_text(encoding="utf-8"))
    assert Path(summary["files"]["pptx"]) == deck
    assert f"PPTX:  {deck}" in capsys.readouterr().out


def test_cli_without_pptx_writes_no_deck(tmp_path):
    from equity_agent import cli

    out = tmp_path / "without"
    assert cli.main(["--ticker", "TATATECH", "--offline", "--cache-dir", str(FIXTURES), "--output-dir", str(out),
                     "--no-pdf"]) == 0
    assert not list(out.glob("*.pptx"))
    summary = json.loads((out / "TATATECH_summary.json").read_text(encoding="utf-8"))
    assert summary["files"]["pptx"] is None
