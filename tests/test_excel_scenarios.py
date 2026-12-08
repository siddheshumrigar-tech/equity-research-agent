"""Task 10 in Excel: every scenario input switches with Drivers!C4, target sensitivity grids and the reverse-DCF
snapshot match Python; the bull / base / bear columns of the Scenarios sheet are live formulas."""
import shutil

import openpyxl
import pytest

import recalc
from equity_agent.excel_writer import DCF_ROWS, S_SCEN, S_VAL, SCEN_ROWS

SCEN = {1: "base", 2: "bull", 3: "bear"}


def _labels(ws):
    return {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if isinstance(ws.cell(r, 1).value, str)}


def _recalc_with(path, tmp_path, c4):
    if not recalc.available():
        pytest.skip("No recalculation engine installed")
    dst = tmp_path / f"c4_{c4}.xlsx"
    shutil.copy(path, dst)
    wb = openpyxl.load_workbook(dst)
    wb["Drivers"]["C4"] = c4
    wb.save(dst)
    return recalc.recalc(dst)


@pytest.fixture(scope="module")
def wb_tata(built_tata):
    return openpyxl.load_workbook(built_tata.xlsx_path)


@pytest.mark.parametrize("c4", [1, 2, 3])
def test_c4_switch_matches_python_scenario(built_tata, res_tata, wb_tata, tmp_path, c4):
    vals = _recalc_with(built_tata.xlsx_path, tmp_path, c4)
    sv = res_tata.valuation.scenarios[SCEN[c4]]
    dcf = lambda k: vals[("DCF VALUATION", f"C{DCF_ROWS[k]}")]
    assert dcf("wacc") == pytest.approx(sv.wacc, abs=1e-9)
    assert dcf("g") == pytest.approx(sv.terminal_growth, abs=1e-9)
    assert dcf("dcf_value") == pytest.approx(sv.dcf_value, abs=0.01)
    labels = _labels(wb_tata["Valuation Summary"])
    vs = lambda lab: vals[("VALUATION SUMMARY", f"C{labels[lab]}")]
    assert vs("P/E value per share (₹) = P/E used x NTM EPS") == pytest.approx(sv.pe_value, abs=0.01)
    assert vs("EV/EBITDA value per share (₹)") == pytest.approx(sv.ev_ebitda_value, abs=0.01)
    assert vs("TARGET PRICE, 12 months (₹)") == pytest.approx(sv.target, abs=0.01)
    sl = _labels(wb_tata["Scenarios"])
    assert vals[("SCENARIOS", f"C{sl['Check: live value - stored value of the live scenario (must be 0)']}")] == \
        pytest.approx(0, abs=0.01)
    assert vals[("SCENARIOS", f"C{sl['Scenario snapshot status']}")] == "OK"
    rev = vals[("SCENARIOS", f"C{sl['Reverse-DCF snapshot status (build scenario active and scenario check 0)']}")]
    assert rev == ("OK" if c4 == 1 else "STALE: rebuild the model")


def test_drivers_scenario_inputs(recalc_tata, res_tata, wb_tata):
    v = res_tata.valuation
    ws = wb_tata["Drivers"]
    rows = _labels(ws)
    get = lambda lab, col: recalc_tata[("DRIVERS", f"{col}{rows[lab]}")]
    pe = "P/E multiple (x): base / bull / bear (Valuation Summary)"
    assert [get(pe, c) for c in "CDE"] == pytest.approx([v.pe_band.base, v.pe_band.bull, v.pe_band.bear])
    ev = "Peer EV/EBITDA (x): median / 75th / 25th percentile (Peers)"
    pm = v.peer_multiple
    assert [get(ev, c) for c in "CDEF"] == pytest.approx([pm.median, pm.q3, pm.q1, pm.median])
    w = "WACC offset (added to the CAPM WACC)"
    assert [get(w, c) for c in "CDEF"] == pytest.approx([0, -0.01, 0.01, 0])
    for lab in (pe, ev, w):
        assert ws[f"F{rows[lab]}"].value == f"=CHOOSE($C$4,C{rows[lab]},D{rows[lab]},E{rows[lab]})"


def test_target_sensitivity_grids(recalc_tcs, built_tcs, res_tcs):
    v = res_tcs.valuation
    ws = openpyxl.load_workbook(built_tcs.xlsx_path)[S_VAL]
    labels = _labels(ws)
    hg = labels["Target: WACC (rows) \\ terminal growth (columns)"]
    hp = labels["Target: P/E multiple (rows) \\ NTM EPS (columns)"]
    col = openpyxl.utils.get_column_letter
    for i in range(5):
        assert recalc_tcs[("VALUATION SUMMARY", f"A{hp + 1 + i}")] == pytest.approx(v.sens_pe[i])
        assert recalc_tcs[("VALUATION SUMMARY", f"{col(2 + i)}{hp}")] == pytest.approx(v.sens_eps[i])
        for j in range(5):
            exp = v.target_grid_wacc_g[i][j]
            got = recalc_tcs[("VALUATION SUMMARY", f"{col(2 + j)}{hg + 1 + i}")]
            assert got == ("n/a" if exp is None else pytest.approx(exp, abs=0.01))
            got = recalc_tcs[("VALUATION SUMMARY", f"{col(2 + j)}{hp + 1 + i}")]
            assert got == pytest.approx(v.target_grid_pe_eps[i][j], abs=0.01)


def _interpolated(grid, price):
    for (g0, v0), (g1, v1) in zip(grid, grid[1:]):
        if v0 is not None and v1 is not None and (v0 - price) * (v1 - price) <= 0:
            return g0 + (price - v0) / (v1 - v0) * (g1 - g0)
    return None


@pytest.mark.parametrize("name", ["tcs", "tata"])
def test_reverse_dcf_snapshot(name, request):
    res, built = request.getfixturevalue(f"res_{name}"), request.getfixturevalue(f"built_{name}")
    vals = request.getfixturevalue(f"recalc_{name}")
    v = res.valuation
    ws = openpyxl.load_workbook(built.xlsx_path)[S_SCEN]
    labels = _labels(ws)
    head = labels["Flat growth, 5 years"]
    for j, (gr, val) in enumerate(v.reverse_dcf_grid):
        assert ws.cell(head + 1 + j, 1).value == pytest.approx(gr)
        assert ws.cell(head + 1 + j, 2).value == (pytest.approx(val) if val is not None else "n/a")
    implied = vals[("SCENARIOS", f"C{labels['Implied revenue growth a year (linear interpolation in the first bracketing interval)']}")]
    assert implied == pytest.approx(_interpolated(v.reverse_dcf_grid, v.price), abs=1e-9)
    assert implied == pytest.approx(v.reverse_dcf_growth, abs=0.002)  # 1 pp grid vs bisection


# --------------------------------------------------------------------------- live Bull / Base / Bear columns
SCEN_COLS = {"B": "bull", "C": "base", "D": "bear"}
RATE_KEYS = {"sales_growth", "ebitda_margin", "capex_pct", "ronic", "wacc", "terminal_growth", "expected_total_return"}


@pytest.fixture(scope="module")
def recalc_tata_final(built_tata_final):
    if not recalc.available():
        pytest.skip("No recalculation engine installed")
    return recalc.recalc(built_tata_final.xlsx_path)


@pytest.fixture(scope="module")
def built_reliance_sotp(fixtures_dir, tmp_path_factory):
    """RELIANCE with the sample linked SOTP; one segment carries sourced bull / bear multiples."""
    import json
    from pathlib import Path

    from equity_agent.pipeline import analyse, write_outputs

    src = Path(__file__).resolve().parent / "fixtures" / "agent" / "RELIANCE_analyst_inputs.json"
    data = json.loads(src.read_text(encoding="utf-8"))
    seg = data["sotp"]["segments"][2]
    seg["multiple_bull"], seg["multiple_bear"] = 32.0, 20.0
    tmp = tmp_path_factory.mktemp("scen_sotp")
    path = tmp / "RELIANCE_analyst_inputs.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    res = analyse("RELIANCE", cache_dir=fixtures_dir, offline=True, analyst_inputs_path=path)
    return write_outputs(res, tmp / "out", make_pdf=False)


@pytest.fixture(scope="module")
def recalc_reliance_sotp(built_reliance_sotp):
    if not recalc.available():
        pytest.skip("No recalculation engine installed")
    return recalc.recalc(built_reliance_sotp.xlsx_path)


def assert_live_scenarios(ws, vals, v):
    """Every cell of Scenarios!B5:D16 is a formula and recalculates to the Python scenario value."""
    for i, key in enumerate(SCEN_ROWS):
        if key == "probability":
            continue
        r = 5 + i
        for col, s in SCEN_COLS.items():
            f = ws[f"{col}{r}"].value
            assert isinstance(f, str) and f.startswith("="), (col, key, f)
            exp = getattr(v.scenarios[s], key)
            got = vals[("SCENARIOS", f"{col}{r}")]
            if exp is None:
                assert got == "n/a", (s, key, got)
            else:
                assert got == pytest.approx(exp, abs=1e-9 if key in RATE_KEYS else 0.01), (s, key)


@pytest.mark.parametrize("name", ["tata", "tcs", "reliance", "asian", "tata_final", "reliance_sotp"])
def test_scenarios_columns_live_and_match_python(name, request):
    built = request.getfixturevalue(f"built_{name}")
    vals = request.getfixturevalue(f"recalc_{name}")
    res = built if name in ("tata_final", "reliance_sotp") else request.getfixturevalue(f"res_{name}")
    v = res.valuation
    if name == "reliance_sotp":
        assert v.sotp_linked  # the linked SOTP values every scenario
        assert len({round(v.scenarios[s].target, 2) for s in SCEN_COLS.values()}) == 3
    ws = openpyxl.load_workbook(built.xlsx_path)[S_SCEN]
    assert_live_scenarios(ws, vals, v)
    sl = _labels(ws)
    assert vals[("SCENARIOS", f"C{sl['Check: live value - stored value of the live scenario (must be 0)']}")] == \
        pytest.approx(0, abs=0.01)
    assert vals[("SCENARIOS", f"C{sl['Scenario snapshot status']}")] == "OK"
    rp = 5 + SCEN_ROWS.index("probability")
    assert [ws[f"{c}{rp}"].value for c in "BCD"] == pytest.approx([v.scenarios[s].probability for s in SCEN_COLS.values()])


def test_scenarios_move_live_when_a_driver_input_changes(built_tata, recalc_tata, tmp_path):
    """Edit an input on Drivers and recalculate without rebuilding: all three scenario values move and the check
    against the model sheets stays 0."""
    if not recalc.available():
        pytest.skip("No recalculation engine installed")
    dst = tmp_path / "erp_bump.xlsx"
    shutil.copy(built_tata.xlsx_path, dst)
    wb = openpyxl.load_workbook(dst)
    d = wb["Drivers"]
    r_erp = next(r for r in range(1, d.max_row + 1) if d.cell(r, 1).value == "Equity risk premium (India)")
    d.cell(r_erp, 3).value = d.cell(r_erp, 3).value + 0.01
    wb.save(dst)
    vals = recalc.recalc(dst)
    ws = wb[S_SCEN]
    sl = _labels(ws)
    rt, rd, rw = (5 + SCEN_ROWS.index(k) for k in ("target", "dcf_value", "wacc"))
    for col in SCEN_COLS:
        assert vals[("SCENARIOS", f"{col}{rw}")] > recalc_tata[("SCENARIOS", f"{col}{rw}")] + 0.001
        assert vals[("SCENARIOS", f"{col}{rd}")] < recalc_tata[("SCENARIOS", f"{col}{rd}")] - 0.01
        assert vals[("SCENARIOS", f"{col}{rt}")] != pytest.approx(recalc_tata[("SCENARIOS", f"{col}{rt}")], abs=0.01)
    assert vals[("SCENARIOS", f"C{sl['Check: live value - stored value of the live scenario (must be 0)']}")] == \
        pytest.approx(0, abs=0.01)
    assert vals[("SCENARIOS", f"C{sl['Scenario snapshot status']}")] == "OK"
    # the live base column equals the model sheets' DCF value at the new input
    assert vals[("SCENARIOS", f"C{rd}")] == pytest.approx(vals[("DCF VALUATION", f"C{DCF_ROWS['dcf_value']}")], abs=0.01)
