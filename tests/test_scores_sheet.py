"""Scores sheet: every composite score and component is a live formula equal to equity_agent.scores in every reported
year (TCS: Altman Z'', ASIANPAINT: original Z); position after Ratios, Cover link, constants block."""
import openpyxl
import pytest
from openpyxl.utils import get_column_letter

from equity_agent import scores as sc
from equity_agent.config import with_defaults
from equity_agent.excel.base import split_label
from equity_agent.excel.scores import BENEISH_VARS, CONST_LABELS, OHLSON_VARS
from equity_agent.excel_writer import S_RAT, S_SCORES

SHEET = S_SCORES.upper()


def _rows(ws):
    return {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value}


def _load(which, request):
    res = request.getfixturevalue(f"res_{which}")
    built = request.getfixturevalue(f"built_{which}")
    return res, built, openpyxl.load_workbook(built.xlsx_path)


@pytest.mark.parametrize("which", ["tcs", "asian", "reliance"])  # RELIANCE has Cash-backed Sloan years
def test_scores_sheet_matches_python(which, request):
    res, _, wb = _load(which, request)
    vals = request.getfixturevalue(f"recalc_{which}")
    R = _rows(wb[S_SCORES])
    hs = res.scores
    labels = hs.row_labels
    assert set(labels) == set(hs.series) | set(hs.zones)
    for key, want in list(hs.series.items()) + list(hs.zones.items()):
        row = R[split_label(labels[key])[0]]
        for i, w in enumerate(want):
            got = vals.get((SHEET, f"{get_column_letter(2 + i)}{row}"))
            if w is None:  # a blank cell is None from LibreOffice and "empty" from the formulas engine
                assert got in ("n/a", None) or str(got) == "empty", (key, i, got)
            elif isinstance(w, str):
                assert got == w, (key, i, got)
            else:
                assert got == pytest.approx(w, rel=1e-6, abs=1e-6), (key, i, got)


def test_montier_day_floor_in_the_sheet(res_tcs, built_tcs, recalc_tcs):
    """TCS FY26 inventory days rose 0.05 -> 0.07: C3 is 0 in the recalculated sheet as in Python (the day floor is
    a constant-block reference), and the C-Score is 4 (Moderate) in both."""
    wb = openpyxl.load_workbook(built_tcs.xlsx_path)
    ws = wb[S_SCORES]
    R, lab, hs = _rows(ws), res_tcs.scores.row_labels, res_tcs.scores
    col = get_column_letter(1 + len(hs.labels))
    cell = lambda key: recalc_tcs.get((SHEET, f"{col}{R[split_label(lab[key])[0]]}"))
    assert cell("mon_t3") == hs.latest("mon_t3") == 0
    assert cell("mon_c") == hs.latest("mon_c") == 4 and cell("mon_zone") == hs.latest("mon_zone") == "Moderate"
    k = f"$B${R[CONST_LABELS['k_mon_days']]}"
    for key in ("mon_t2", "mon_t3", "mon_t4"):
        assert k in ws[f"{col}{R[split_label(lab[key])[0]]}"].value, key


@pytest.mark.parametrize("which", ["tcs", "asian"])
def test_scores_sheet_position_variant_and_constants(which, request):
    res, _, wb = _load(which, request)
    names = wb.sheetnames
    assert names.index(S_SCORES) == names.index(S_RAT) + 1
    cover = wb["Cover Page"]
    links = [str(cover.cell(r, 2).value) for r in range(1, cover.max_row + 1)]
    assert any(f"'{S_SCORES}'!A1" in x for x in links)

    ws = wb[S_SCORES]
    R = _rows(ws)
    text = " ".join(str(k) for k in R) + " " + str(ws["A2"].value)
    variant = res.scores.variant
    assert variant == ("z2" if which == "tcs" else "z")
    x5 = split_label(sc.ROW_LABELS["alt_x5"])[0]
    if variant == "z":
        assert "original" in text and x5 in R
    else:
        assert "Z''" in text and x5 not in R
    assert res.scores.variant_reason in ws.cell(R["Altman version used"], 2).value

    cfg = with_defaults(res.cfg)
    cut, oh = cfg["scores"], cfg["scores"]["ohlson"]
    pre = "z" if variant == "z" else "z2"
    coef = sc.ALTMAN_Z if variant == "z" else sc.ALTMAN_Z2
    want = {f"k_alt_x{j}": w for j, w in enumerate(coef, 1)}
    want.update({"k_alt_safe": cut["altman"][f"{pre}_safe"], "k_alt_distress": cut["altman"][f"{pre}_distress"],
                 "k_pio_strong": cut["piotroski"]["strong_min"], "k_pio_weak": cut["piotroski"]["weak_max"],
                 "k_ben_const": sc.BENEISH["const"], "k_ben_manip": cut["beneish"]["manipulator_above"],
                 "k_ben_unlikely": cut["beneish"]["unlikely_max"], "k_ohl_const": sc.OHLSON["const"],
                 "k_ohl_usd_inr": oh["usd_inr"], "k_ohl_index": oh["price_level_index"],
                 "k_ohl_elev": oh["elevated_p"], "k_ohl_high": oh["high_p"], "k_slo_safe": cut["sloan"]["safe_abs"],
                 "k_slo_danger": cut["sloan"]["danger_abs"], "k_mon_days": cut["montier"]["min_rise_days"],
                 "k_mon_growth": sc.MONTIER_ASSET_GROWTH,
                 "k_mon_mod": cut["montier"]["moderate_min"], "k_mon_high": cut["montier"]["high_min"],
                 "k_gra_mult": sc.GRAHAM_MULTIPLE, "k_gsec": cfg["gsec_10y_yield"]})
    want.update({f"k_ben_{v}": sc.BENEISH[v] for v in BENEISH_VARS})
    want.update({f"k_ohl_{v}": sc.OHLSON[v] for v in OHLSON_VARS})
    for key, value in want.items():
        c = ws.cell(R[CONST_LABELS[key]], 2)
        assert c.value == pytest.approx(value), key
        assert c.protection.locked, key
    if variant == "z2":
        assert CONST_LABELS["k_alt_x5"] not in R
