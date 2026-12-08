"""Task 11: flag titles and pluralisation, the Checks sheet (each check fires, master OK on the fixtures), live
Cover and the Dashboard status cell."""
import re
import shutil
from pathlib import Path

import openpyxl
import pytest

import recalc
from equity_agent import checks
from equity_agent.checks import FLAG_TITLES, flag_title, plural
from equity_agent.excel_writer import DCF_ROWS, Q_BROWS, S_CHK, build_workbook


def _labels(ws, col=1):
    return {ws.cell(r, col).value: r for r in range(1, ws.max_row + 1) if isinstance(ws.cell(r, col).value, str)}


def _row_starting(ws, prefix):
    return next(r for r in range(1, ws.max_row + 1) if str(ws.cell(r, 1).value or "").startswith(prefix))


def test_every_flag_code_has_a_title():
    src = Path(checks.__file__).read_text(encoding="utf-8")
    codes = set(re.findall(r'Flag\("([A-Z0-9_]+)"', src))
    assert codes and codes <= set(FLAG_TITLES)
    assert "(s)" not in src
    assert flag_title("YTD_GROWTH_GAP") == "Year-to-date growth differs from the forecast"
    assert flag_title("SOMETHING_NEW") == "Something new"


def test_plural():
    assert plural(1, "reported quarter") == "1 reported quarter"
    assert plural(3, "reported quarter") == "3 reported quarters"


def test_flag_dict_carries_the_title(res_tata):
    d = res_tata.flags[0].to_dict()
    assert d["title"] == flag_title(d["code"])


def _statuses(vals, ws):
    """{check label: status} for the integrity rows, and the master status."""
    out, master = {}, None
    for r in range(5, ws.max_row + 1):
        lab = ws.cell(r, 1).value
        if lab == "MODEL CHECKS":
            master = vals.get((S_CHK.upper(), f"D{r}"))
            break
        if lab:
            out[lab] = vals.get((S_CHK.upper(), f"D{r}"))
    return out, master


@pytest.mark.parametrize("name", ["tata", "tcs", "reliance", "asian"])
def test_master_ok_on_fixtures(name, request):
    built = request.getfixturevalue(f"built_{name}")
    vals = request.getfixturevalue(f"recalc_{name}")
    ws = openpyxl.load_workbook(built.xlsx_path)[S_CHK]
    st, master = _statuses(vals, ws)
    assert len(st) >= 9
    assert set(st.values()) == {"OK"}, st
    assert master == "OK"
    assert vals[("DASHBOARD", "W7")] == "OK"


def test_each_check_fires(built_tata, tmp_path):
    if not recalc.available():
        pytest.skip("No recalculation engine installed")
    dst = tmp_path / "broken.xlsx"
    shutil.copy(built_tata.xlsx_path, dst)
    wb = openpyxl.load_workbook(dst)
    bs, cf, ppe = wb["Balance Sheet"], wb["Cash Flow"], wb["PP&E Schedule"]
    n = sum(1 for c in range(2, bs.max_column + 1) if str(bs.cell(3, c).value or "").endswith("A"))
    first_f = openpyxl.utils.get_column_letter(2 + n)
    bs[f"B{_labels(bs)['Cash & equivalents']}"] = 99999
    cf[f"B{_labels(cf)['Cash from operating activities']}"] = cf[f"B{_labels(cf)['Cash from operating activities']}"].value + 100
    ppe[f"{first_f}{_labels(ppe)['Closing net block (Fixed assets)']}"] = -1
    wb["DCF Valuation"][f"C{DCF_ROWS['g']}"] = 0.5
    wb["Valuation Summary"][f"D{_labels(wb['Valuation Summary'])['DCF, rolled forward 12 months']}"] = 0.9
    vsl = _labels(wb["Valuation Summary"])
    wb["Valuation Summary"][f"C{[r for k, r in vsl.items() if k.startswith('Target guard')][0]}"] = 1  # no usable method
    sc = wb["Scenarios"]
    t = _labels(sc)["Scenario value, model blend (₹)"]
    sc[f"B{t}"] = 0
    sc[f"C{t}"] = sc[f"C{t}"].value + 1000
    wb["Quarterly"][f"B{Q_BROWS['fy0_sales']}"] = 1
    drv = wb["Drivers"]
    drv[f"C{_row_starting(drv, 'Revenue growth anchor')}"] = 0.9
    drv[f"C{_row_starting(drv, 'EBITDA margin anchor')}"] = 0.99
    wb.save(dst)
    vals = recalc.recalc(dst)
    st, master = _statuses(vals, wb[S_CHK])
    assert set(st.values()) == {"FAIL"}, st
    assert master == f"FAIL: {len(st)} checks"


def test_cover_links_to_the_model(built_tata, recalc_tata, res_tata):
    ws = openpyxl.load_workbook(built_tata.xlsx_path)["Cover Page"]
    rows = _labels(ws, col=2)
    v = res_tata.valuation
    get = lambda lab: recalc_tata[("COVER PAGE", f"C{rows[lab]}")]
    for lab in ("Current price (₹)", "Market cap (₹ Cr)", "12-month target price (₹)", "Rating",
                "Model checks (Checks sheet)"):
        assert str(ws[f"C{rows[lab]}"].value).startswith("=")
    assert get("Current price (₹)") == pytest.approx(res_tata.fin.price)
    assert get("12-month target price (₹)") == pytest.approx(v.target_price, abs=0.01)
    assert get("Expected total return") == pytest.approx(v.expected_total_return, abs=1e-6)
    assert get("Rating") == v.rating
    assert get("Model checks (Checks sheet)") == "OK"
    assert get("Scenario (Drivers!C4)") == "Base"


def test_flag_rows_show_the_response_status(res_tata):
    r = res_tata
    hi = [fl.code for fl in r.flags if fl.severity == "high"]
    assert hi
    kw = dict(md=r.market, peers=r.peers, analyst=r.analyst, flags=r.flags, snapshot=r.snapshot)
    for responses, status in (({}, "awaiting response"), ({c: "Because." for c in hi}, "answered")):
        ws = build_workbook(r.fin, r.drivers, r.forecast, r.valuation, r.palette, r.cfg, flag_responses=responses,
                            **kw)[S_CHK]
        rows = [rr for rr in range(1, ws.max_row + 1) if ws.cell(rr, 3).value in hi]
        assert rows and all(ws.cell(rr, 4).value == status for rr in rows)
        assert all(ws.cell(rr, 1).value == flag_title(ws.cell(rr, 3).value) for rr in rows)


def test_checks_sheet_renders_revenue_build_reconciliation_lints_advisory(tmp_path):
    import copy
    import json
    from equity_agent.pipeline import analyse

    root = Path(__file__).resolve().parents[1]
    screener = root / "tests" / "fixtures" / "screener"
    agent = root / "tests" / "fixtures" / "agent"

    clean_res = analyse("TCS", cache_dir=screener, offline=True, analyst_inputs_path=agent / "TCS_analyst_inputs.json")
    clean_wb = build_workbook(clean_res.fin, clean_res.drivers, clean_res.forecast, clean_res.valuation,
                              clean_res.palette, clean_res.cfg, clean_res.market, peers=clean_res.peers,
                              analyst=clean_res.analyst, flags=clean_res.flags, snapshot=clean_res.snapshot)
    clean_chk = clean_wb[S_CHK]
    clean_master_row = _labels(clean_chk)["MODEL CHECKS"]
    assert "REVENUE BUILD RECONCILIATION LINTS (advisory)" not in _labels(clean_chk)

    # Perturb FY26 USD revenue on segment 0 by +10%: triggers BOTH KPI-growth-vs-revenue and USDxFX-vs-INR lints
    bad_data = copy.deepcopy(json.loads((agent / "TCS_analyst_inputs.json").read_text(encoding="utf-8")))
    usd_hist = bad_data["revenue_build"]["segments"][0]["kpis"]["usd_revenue_mn"]["history"]
    usd_hist["FY26"] = round(usd_hist["FY26"] * 1.10)
    bad_path = tmp_path / "TCS_analyst_inputs.json"
    bad_path.write_text(json.dumps(bad_data), encoding="utf-8")

    lint_res = analyse("TCS", cache_dir=screener, offline=True, analyst_inputs_path=bad_path)
    lint_xlsx = tmp_path / "tcs_lint.xlsx"
    from equity_agent.excel_writer import write_model

    write_model(lint_xlsx, lint_res.fin, lint_res.drivers, lint_res.forecast, lint_res.valuation, lint_res.palette,
                lint_res.cfg, lint_res.market, peers=lint_res.peers, analyst=lint_res.analyst, flags=lint_res.flags,
                snapshot=lint_res.snapshot, cache_values=False)
    wb = openpyxl.load_workbook(lint_xlsx)
    ws = wb[S_CHK]
    labels = _labels(ws)
    from equity_agent.checks import CATEGORY_TITLES, COMPANY

    assert labels["MODEL CHECKS"] == clean_master_row  # MODEL CHECKS row index never shifts
    r_adv = labels["REVENUE BUILD RECONCILIATION LINTS (advisory)"]
    assert r_adv > labels[f"{CATEGORY_TITLES[COMPANY]} (at build)"]
    codes = {ws.cell(r, 3).value for r in range(r_adv + 2, ws.max_row + 1) if ws.cell(r, 3).value}
    assert {"RB_HISTORY_KPI_GAP", "RB_FX_REVENUE_GAP"} <= codes

    import test_workbook_hygiene as hygiene

    hygiene.test_protection_and_one_input_style(wb)
    hygiene.test_number_formats_avoid_negative_zero(wb)
    if recalc.available():
        vals = recalc.recalc(lint_xlsx)
        assert vals[(S_CHK.upper(), f"D{clean_master_row}")] == "OK"
