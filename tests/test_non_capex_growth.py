"""Growth capex on acquired and price-driven growth (step 7): the sourced ``non_capex_growth`` analyst input takes
part of a year's revenue growth out of the growth-capex base; without it nothing changes, and CAPEX_STEP_UP (medium)
fires when a forecast year's capex is far above recent capex."""
import copy
import json

import openpyxl
import pytest
from openpyxl.utils import get_column_letter

import recalc
from equity_agent.analyst_inputs import validate_analyst_inputs
from equity_agent.checks import capex_step_up
from equity_agent.drivers import DRIVER_ORDER, YEAR_DRIVERS, Override
from equity_agent.model_engine import run_forecast
from equity_agent.pipeline import analyse, write_outputs

SRC = {"type": "exchange_filing", "title": "SAMPLE acquisition completion notice", "url": "https://example.com/deal",
       "date": "2026-08-01"}


def _inputs(tmp_path, points=0.20, year="FY27"):
    data = {"symbol": "TATATECH", "prepared_by": "TEST FIXTURE - sample values, not research", "as_of": "2026-11-12",
            "driver_overrides": [{"driver": "non_capex_growth", "years": {year: points},
                                  "rationale": "Sample: revenue of a business acquired in FY27, paid for in cash",
                                  "source": SRC}]}
    path = tmp_path / "TATATECH_analyst_inputs.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def res_lever(fixtures_dir, tmp_path_factory):
    return analyse("TATATECH", cache_dir=fixtures_dir, offline=True,
                   analyst_inputs_path=_inputs(tmp_path_factory.mktemp("ncg")))


def test_driver_is_zero_without_the_input(res_tata):
    d = res_tata.drivers
    assert "non_capex_growth" in DRIVER_ORDER and "non_capex_growth" in YEAR_DRIVERS
    it = d.items["non_capex_growth"]
    assert (it.base, it.bull, it.bear) == (0.0, 0.0, 0.0)
    F, sales0 = res_tata.forecast.lines, res_tata.fin.lines["sales"][-1]
    prev = [sales0] + F["sales"][:-1]
    for t in range(5):  # unchanged rule: all of the increase in revenue needs capital
        assert F["capex_growth"][t] == pytest.approx(
            max(0.0, F["sales"][t] - prev[t]) / d.value("sales_to_capital", "base", t), rel=1e-12)


def test_input_takes_growth_out_of_the_capex_base(res_tata, res_lever):
    a, b = res_tata.forecast.lines, res_lever.forecast.lines
    d = res_lever.drivers
    sales0 = res_lever.fin.lines["sales"][-1]
    assert d.value("non_capex_growth", "base", 0) == 0.20 and d.value("non_capex_growth", "bear", 0) == 0.20
    assert d.value("non_capex_growth", "base", 1) == 0.0
    assert b["sales"] == pytest.approx(a["sales"])  # revenue and margins are not changed by the lever
    assert b["capex_maintenance"][0] == pytest.approx(a["capex_maintenance"][0])
    want = max(0.0, b["sales"][0] - sales0 * 1.20) / d.value("sales_to_capital", "base", 0)
    assert b["capex_growth"][0] == pytest.approx(want, rel=1e-12)
    assert a["capex_growth"][0] - b["capex_growth"][0] == pytest.approx(
        0.20 * sales0 / d.value("sales_to_capital", "base", 0), rel=1e-9)
    assert b["capex_growth"][1] == pytest.approx(a["capex_growth"][1])  # only the year named
    assert b["fcff"][0] > a["fcff"][0]
    assert res_lever.valuation.dcf_value > res_tata.valuation.dcf_value
    assert abs(b["balance_check"][0]) < 1e-6


def test_growth_capex_never_negative(res_tata):
    d = copy.deepcopy(res_tata.drivers)
    d.overrides["non_capex_growth"] = {0: Override(0.9, "test")}  # more than the year's growth
    fc = run_forecast(res_tata.fin, d, "base")
    assert fc.lines["capex_growth"][0] == 0.0
    assert fc.lines["capex"][0] == pytest.approx(fc.lines["capex_maintenance"][0])


def test_validation_range_and_source():
    base = {"symbol": "TATATECH", "driver_overrides": [{"driver": "non_capex_growth", "years": {"FY27": 0.2},
                                                         "source": SRC}]}
    assert validate_analyst_inputs(base, "TATATECH") == []
    bad = copy.deepcopy(base)
    bad["driver_overrides"][0]["years"]["FY27"] = -0.1
    assert any("outside the allowed range" in e for e in validate_analyst_inputs(bad, "TATATECH"))
    unsourced = copy.deepcopy(base)
    del unsourced["driver_overrides"][0]["source"]
    assert validate_analyst_inputs(unsourced, "TATATECH")


def test_capex_step_up_flag(res_tata, res_tcs, res_reliance, res_lever):
    fl = [f for f in res_tata.flags if f.code == "CAPEX_STEP_UP"]
    assert len(fl) == 1 and fl[0].severity == "medium" and fl[0].category == "model"
    assert "FY27E" in fl[0].message and "non_capex_growth" in fl[0].message
    hist = res_tata.fin.lines["capex"][-3:]
    assert fl[0].metric == pytest.approx(res_tata.forecast.lines["capex"][0] / (sum(hist) / 3))
    assert [f.code for f in res_reliance.flags].count("CAPEX_STEP_UP") == 1
    assert "CAPEX_STEP_UP" not in [f.code for f in res_tcs.flags]  # 2.6x by FY31: under the 3x limit
    # the sourced input answers it, even when capex is still above the limit
    assert "CAPEX_STEP_UP" not in [f.code for f in res_lever.flags]
    assert max(res_lever.forecast.lines["capex"]) > 3 * sum(hist) / 3


def test_capex_step_multiple_is_configurable(res_tcs):
    cfg = copy.deepcopy(res_tcs.cfg)
    assert capex_step_up(res_tcs.fin, res_tcs.drivers, cfg) is None
    cfg["checks"]["capex_step_multiple"] = 1.5
    fl = capex_step_up(res_tcs.fin, res_tcs.drivers, cfg)
    assert fl is not None and fl.metric > 1.5


def test_excel_parity_with_the_input(res_lever, tmp_path):
    if not recalc.available():
        pytest.skip("No recalculation engine (LibreOffice or the 'formulas' package) installed")
    built = write_outputs(res_lever, tmp_path, make_pdf=False)
    vals = recalc.recalc(built.xlsx_path)
    wb = openpyxl.load_workbook(built.xlsx_path)
    ws = wb["PP&E Schedule"]
    rows = {str(ws.cell(r, 1).value): r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value}
    n = res_lever.fin.n
    F = res_lever.forecast.lines
    grow = [r for k, r in rows.items() if k.startswith("Growth capex")][0]
    capex = [r for k, r in rows.items() if k.startswith("Add: capex")][0]
    for t in range(5):
        col = get_column_letter(2 + n + t)
        assert vals[("PP&E SCHEDULE", f"{col}{grow}")] == pytest.approx(F["capex_growth"][t], abs=0.01), t
        assert vals[("PP&E SCHEDULE", f"{col}{capex}")] == pytest.approx(F["capex"][t], abs=0.01), t
    drv = wb["Drivers"]
    r = 7 + DRIVER_ORDER.index("non_capex_growth")
    assert str(drv.cell(r, 1).value).startswith("Revenue growth needing no growth capex")
    assert vals[("DRIVERS", f"G{r}")] == pytest.approx(0.20) and vals[("DRIVERS", f"H{r}")] == pytest.approx(0.0)
    from equity_agent.excel_writer import DCF_ROWS

    v = res_lever.valuation
    assert vals[("DCF VALUATION", f"C{DCF_ROWS['dcf_value']}")] == pytest.approx(v.dcf_value, abs=0.01)
    vs = wb["Valuation Summary"]
    tr = [r for r in range(1, vs.max_row + 1) if vs.cell(r, 1).value == "TARGET PRICE, 12 months (₹)"][0]
    assert vals[("VALUATION SUMMARY", f"C{tr}")] == pytest.approx(v.target_price, abs=0.01)
