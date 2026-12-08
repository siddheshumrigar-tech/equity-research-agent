"""Real NSE sector company fixtures for the four Step 7 revenue-build templates.

Unlike ``test_sector_templates.py`` (which forces the four templates onto unrelated existing fixtures), every company
here belongs natively to its template's sector and is cached under ``tests/fixtures/sectors/<SYMBOL>/`` alongside a
sourced, base-year-reconciled ``<SYMBOL>_analyst_inputs.json``:

* ``pharma``: ``SUNPHARMA`` (Sun Pharmaceutical Industries Ltd)
* ``cement``: ``ULTRACEMCO`` (UltraTech Cement Ltd)
* ``capital_goods``: ``BEL`` (Bharat Electronics Ltd)
* ``metals``: ``NATIONALUM`` (National Aluminium Company Ltd - NALCO)

Workbooks are built once per ticker via ``write_model`` and recalculated once per (ticker, scenario) so the full Excel
formula parity suite stays fast.
"""
from __future__ import annotations

import json
import shutil
import socket
from pathlib import Path

import openpyxl
import pytest
from openpyxl.utils import get_column_letter

import recalc
from equity_agent.analyst_inputs import parse_analyst_inputs
from equity_agent.excel import write_model
from equity_agent.excel.base import S_CHK, S_DASH, S_DCF, S_DRV, S_IS, S_RB, S_VAL, YEAR_COL0
from equity_agent.excel.dcf import DCF_ROWS
from equity_agent.model_engine import run_forecast
from equity_agent.pipeline import analyse, summary_dict
from equity_agent.revenue_build import (
    BASE_YEAR_TOLERANCE,
    BOOK_TO_BILL_RANGE,
    CEMENT_MARGIN_LINT,
    MIN_HISTORY,
    PRICE_DECK_STRESS,
    REGISTRY,
    detect_template,
    reconciliation_lints,
)

ROOT = Path(__file__).resolve().parents[1]
SECTORS_DIR = ROOT / "tests" / "fixtures" / "sectors"

REAL_SECTORS = {
    "pharma": "SUNPHARMA",
    "cement": "ULTRACEMCO",
    "capital_goods": "BEL",
    "metals": "NATIONALUM",
}
FY_HIST = ("FY24", "FY25", "FY26")
FY_FCST = ("FY27", "FY28", "FY29", "FY30", "FY31")
SCENARIOS = {"base": 1, "bull": 2, "bear": 3}


def _inputs_path(sym: str) -> Path:
    return SECTORS_DIR / f"{sym}_analyst_inputs.json"


def _load_inputs(sym: str) -> dict:
    return json.loads(_inputs_path(sym).read_text(encoding="utf-8"))


def _rows(ws, label: str) -> list[int]:
    return [r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == label]


def _row(ws, label: str) -> int:
    matches = _rows(ws, label)
    assert len(matches) == 1, f"{ws.title}: expected one row '{label}', got {matches}"
    return matches[0]


def _check_statuses(vals: dict, ws) -> tuple[dict[str, object], object]:
    out: dict[str, object] = {}
    master = None
    for r in range(5, ws.max_row + 1):
        lab = ws.cell(r, 1).value
        if lab == "MODEL CHECKS":
            master = vals.get((S_CHK.upper(), f"D{r}"))
            break
        if lab:
            out[str(lab)] = vals.get((S_CHK.upper(), f"D{r}"))
    return out, master


class RealSectorSuite:
    """Cached offline runs, workbooks, and recalculated cell maps across all 4 real sector companies."""

    def __init__(self, tmp_dir: Path):
        self.tmp_dir = tmp_dir
        self._no_inputs: dict[str, object] = {}
        self._with_inputs: dict[str, object] = {}
        self._xlsx: dict[str, Path] = {}
        self._vals: dict[tuple[str, str], dict] = {}

    def run_without_inputs(self, tpl: str):
        if tpl not in self._no_inputs:
            self._no_inputs[tpl] = analyse(REAL_SECTORS[tpl], cache_dir=SECTORS_DIR, offline=True)
        return self._no_inputs[tpl]

    def run_with_inputs(self, tpl: str):
        if tpl not in self._with_inputs:
            sym = REAL_SECTORS[tpl]
            self._with_inputs[tpl] = analyse(
                sym,
                cache_dir=SECTORS_DIR,
                offline=True,
                analyst_inputs_path=_inputs_path(sym),
            )
        return self._with_inputs[tpl]

    def xlsx_path(self, tpl: str) -> Path:
        if tpl not in self._xlsx:
            res = self.run_with_inputs(tpl)
            out = self.tmp_dir / tpl
            out.mkdir(parents=True, exist_ok=True)
            xlsx = out / f"{res.fin.symbol}_Financial_Model.xlsx"
            write_model(
                xlsx,
                res.fin,
                res.drivers,
                res.forecast,
                res.valuation,
                res.palette,
                res.cfg,
                res.market,
                peers=res.peers,
                analyst=res.analyst,
                flags=res.flags,
                snapshot=res.snapshot,
                monte_carlo=res.monte_carlo,
                consensus=res.consensus,
            )
            self._xlsx[tpl] = xlsx
        return self._xlsx[tpl]

    def recalc_vals(self, tpl: str, scenario: str = "base") -> dict:
        if not recalc.available():
            pytest.skip("No recalculation engine installed")
        key = (tpl, scenario)
        if key not in self._vals:
            src = self.xlsx_path(tpl)
            if scenario == "base":
                path = src
            else:
                path = self.tmp_dir / tpl / f"{res_sym(tpl)}_{scenario}.xlsx"
                shutil.copy(src, path)
                wb = openpyxl.load_workbook(path)
                wb[S_DRV]["C4"] = SCENARIOS[scenario]
                wb.save(path)
            self._vals[key] = recalc.recalc(path)
        return self._vals[key]


def res_sym(tpl: str) -> str:
    return REAL_SECTORS[tpl]


@pytest.fixture(scope="module")
def suite(tmp_path_factory) -> RealSectorSuite:
    return RealSectorSuite(tmp_path_factory.mktemp("real_sector_models"))


# --------------------------------------------------------------------------- offline & schema checks
@pytest.mark.parametrize("tpl,sym", REAL_SECTORS.items())
def test_real_fixtures_run_strictly_offline_without_network(tpl, sym, monkeypatch):
    def _forbid_connect(*args, **kwargs):
        raise AssertionError(f"Unexpected network socket call during offline analyse({sym})")

    monkeypatch.setattr(socket, "create_connection", _forbid_connect)
    res_plain = analyse(sym, cache_dir=SECTORS_DIR, offline=True)
    res_built = analyse(sym, cache_dir=SECTORS_DIR, offline=True, analyst_inputs_path=_inputs_path(sym))
    assert res_plain.fin.symbol == sym and res_built.fin.symbol == sym


@pytest.mark.parametrize("tpl,sym", REAL_SECTORS.items())
def test_analyst_inputs_metadata_history_forecast_and_reconciliation(tpl, sym, suite):
    raw = _load_inputs(sym)
    parsed = parse_analyst_inputs(raw, sym)
    assert parsed.symbol == sym
    rb_raw = raw["revenue_build"]
    assert rb_raw["template"] == tpl

    spec_tpl = REGISTRY[tpl]
    for seg in rb_raw["segments"]:
        seg_spec = spec_tpl.segment(seg.get("kind"))
        for kpi in seg_spec.kpis:
            entry = seg["kpis"][kpi.key]
            assert len(entry["history"]) >= MIN_HISTORY
            assert set(FY_HIST) <= set(entry["history"])
            src = entry["source"]
            assert src.get("type") and src.get("title") and (src.get("url") or src.get("document")) and src.get("date")
            if kpi.forecast:
                assert set(entry["forecast"]) == set(FY_FCST)
            else:
                assert "forecast" not in entry

    if spec_tpl.company_kpis:
        for kpi in spec_tpl.company_kpis:
            entry = rb_raw["company_kpis"][kpi.key]
            assert len(entry["history"]) >= MIN_HISTORY and set(FY_HIST) <= set(entry["history"])
            assert set(entry["forecast"]) == set(FY_FCST)
            src = entry["source"]
            assert src.get("type") and src.get("title") and (src.get("url") or src.get("document")) and src.get("date")

    if tpl == "metals":
        # Every metals segment must carry a sourced commodity price deck in Rs/tonne.
        for seg in rb_raw["segments"]:
            if seg.get("kind") is None:
                deck_src = seg["kpis"]["price_deck"]["source"]
                assert deck_src["type"] == "industry_report"
                assert "deck" in deck_src["title"].lower()

    res = suite.run_with_inputs(tpl)
    rb = res.drivers.revenue_build
    assert rb.provided is True
    assert rb.template == tpl and rb.detected == tpl
    assert detect_template(res.fin.sector, res.fin.industry) == tpl
    assert rb.base_year == 2026
    assert abs(rb.base_gap) <= BASE_YEAR_TOLERANCE
    assert reconciliation_lints(rb) == []


@pytest.mark.parametrize("tpl,sym", REAL_SECTORS.items())
def test_without_and_with_sector_build_targets_and_scenarios(tpl, sym, suite):
    res0 = suite.run_without_inputs(tpl)
    res1 = suite.run_with_inputs(tpl)

    # Without analyst inputs: top-down fallback, native template detected, positive target & bear < base < bull
    rb0, v0 = res0.drivers.revenue_build, res0.valuation
    assert rb0.provided is False and rb0.template == "generic" and rb0.detected == tpl
    assert v0.target_price > 0
    assert all(val is not None and val > 0 for val in v0.method_values.values())
    assert v0.scenarios["bear"].target < v0.scenarios["base"].target < v0.scenarios["bull"].target
    assert v0.scenarios["base"].target == pytest.approx(v0.target_price)

    # With sourced sector revenue build: bottom-up template active, positive target & bear < base < bull
    rb1, v1 = res1.drivers.revenue_build, res1.valuation
    assert rb1.provided is True and rb1.template == tpl and rb1.detected == tpl
    assert res1.forecast.lines["sales"] == pytest.approx(rb1.revenue)
    assert v1.target_price > 0
    assert all(val is not None and val > 0 for val in v1.method_values.values())
    assert v1.scenarios["bear"].target < v1.scenarios["base"].target < v1.scenarios["bull"].target
    assert v1.scenarios["base"].target == pytest.approx(v1.target_price)

    # Consensus captured from live yfinance maps cleanly to FY27E & FY28E
    assert res1.consensus is not None
    assert res1.consensus["consensus_target"] > 0
    row_keys = {r["key"] for r in res1.consensus["rows"]}
    assert {"target", "revenue_cr_fy1", "eps_fy1", "revenue_cr_fy2", "eps_fy2"} <= row_keys


# --------------------------------------------------------------------------- sector-specific mechanics
def test_metals_stresses_commodity_price_deck_not_flat_growth_offset(suite):
    res = suite.run_with_inputs("metals")
    rb, drv, fin = res.drivers.revenue_build, res.drivers, res.fin
    assert rb.template == "metals"
    assert rb.stress == pytest.approx(PRICE_DECK_STRESS) == pytest.approx(0.10)

    flat_off = drv.items["sales_growth"].bull - drv.items["sales_growth"].base
    assert flat_off == pytest.approx(0.03)

    bull_sales = run_forecast(fin, drv, "bull", 5).lines["sales"]
    bear_sales = run_forecast(fin, drv, "bear", 5).lines["sales"]
    assert bull_sales == pytest.approx(rb.scenario_revenue["bull"])
    assert bear_sales == pytest.approx(rb.scenario_revenue["bear"])

    # Every segment in NATIONALUM is a pure commodity segment, so +/-10% deck stress scales revenue by +/-10%
    for t in range(5):
        assert bull_sales[t] == pytest.approx(rb.revenue[t] * 1.10, rel=1e-9)
        assert bear_sales[t] == pytest.approx(rb.revenue[t] * 0.90, rel=1e-9)

    # Confirm FY1 growth in bull/bear reflects +/-10% deck stress, NOT base_growth +/- 3pp
    bull_fy1_g = bull_sales[0] / fin.lines["sales"][-1] - 1
    bear_fy1_g = bear_sales[0] / fin.lines["sales"][-1] - 1
    assert bull_fy1_g == pytest.approx(rb.scenario_growth["bull"][0])
    assert bear_fy1_g == pytest.approx(rb.scenario_growth["bear"][0])
    assert abs(bull_fy1_g - (rb.growth[0] + flat_off)) > 0.05
    assert abs(bear_fy1_g - (rb.growth[0] - flat_off)) > 0.05

    s = summary_dict(res)
    assert any("move the price deck by +/-10%" in w for w in s["warnings"])


def test_capital_goods_closing_order_book_rolls_forward_every_year(suite):
    res = suite.run_with_inputs("capital_goods")
    rb = res.drivers.revenue_build
    raw = _load_inputs("BEL")["revenue_build"]["segments"]
    assert rb.template == "capital_goods" and rb.lint == []

    own_segments = [(seg_raw, seg_built) for seg_raw, seg_built in zip(raw, rb.segments) if seg_built.kind is None]
    assert len(own_segments) == 2

    for seg_raw, seg_built in own_segments:
        kpis = seg_raw["kpis"]
        opening = kpis["order_book_cr"]["history"]["FY26"]
        prev_rev = kpis["revenue_cr"]["history"]["FY26"]
        for t, fy in enumerate(FY_FCST):
            exec_rate = kpis["execution_rate"]["forecast"][fy]
            inflow = kpis["order_inflow_cr"]["forecast"][fy]
            executed_rev = opening * exec_rate
            closing = opening - executed_rev + inflow

            assert seg_built.revenue[t] == pytest.approx(executed_rev, rel=1e-9)
            assert seg_built.growth[t] == pytest.approx(executed_rev / prev_rev - 1, rel=1e-9)
            assert seg_built.forecast["order_book_cr"][t] == pytest.approx(closing, rel=1e-9)
            assert seg_built.checks["book_to_bill"][t] == pytest.approx(inflow / executed_rev, rel=1e-9)
            assert BOOK_TO_BILL_RANGE[0] <= seg_built.checks["book_to_bill"][t] <= BOOK_TO_BILL_RANGE[1]
            assert seg_built.checks["book_cover"][t] == pytest.approx(closing / executed_rev, rel=1e-9)

            opening = closing
            prev_rev = executed_rev


def test_cement_utilisation_and_margin_checks_clean_on_ultracemco(suite):
    res = suite.run_with_inputs("cement")
    rb = res.drivers.revenue_build
    assert rb.template == "cement" and rb.lint == []
    assert all(0.70 < u < 1.0 for u in rb.checks["utilisation"])
    model_margins = [res.drivers.value("ebitda_margin", "base", t) for t in range(5)]
    assert rb.checks["margin_gap"] == pytest.approx(
        [imp - mod for imp, mod in zip(rb.checks["implied_margin"], model_margins)]
    )
    assert max(abs(g) for g in rb.checks["margin_gap"]) < CEMENT_MARGIN_LINT


# --------------------------------------------------------------------------- Excel formula recalculation parity
PARITY_CASES = [
    ("pharma", "base"),
    ("cement", "base"),
    ("capital_goods", "base"),
    ("capital_goods", "bull"),
    ("capital_goods", "bear"),
    ("metals", "base"),
    ("metals", "bull"),
    ("metals", "bear"),
]


@pytest.mark.parametrize("tpl,scenario", PARITY_CASES)
def test_excel_recalculation_parity_across_sheets_and_scenarios(tpl, scenario, suite):
    res = suite.run_with_inputs(tpl)
    xlsx = suite.xlsx_path(tpl)
    vals = suite.recalc_vals(tpl, scenario)

    rb, drv, fin, val = res.drivers.revenue_build, res.drivers, res.fin, res.valuation
    n = fin.n
    wb = openpyxl.load_workbook(xlsx)
    ws_rb, ws_is, ws_drv, ws_dcf, ws_val, ws_chk = (
        wb[S_RB],
        wb[S_IS],
        wb[S_DRV],
        wb[S_DCF],
        wb[S_VAL],
        wb[S_CHK],
    )

    col = lambda t: get_column_letter(2 + n + t)  # noqa: E731
    rb_val = lambda r, t: vals[(S_RB.upper(), f"{col(t)}{r}")]  # noqa: E731
    is_val = lambda r, t: vals[(S_IS.upper(), f"{col(t)}{r}")]  # noqa: E731

    stressed = tpl == "metals"
    fc_scen = run_forecast(fin, drv, scenario, 5)
    sv = val.scenarios[scenario]

    # 1. Revenue Build sheet: segment revenues, segment KPI growth formulas, reconciliation & active-scenario revenue
    seg_rev_rows = _rows(ws_rb, "  Revenue (₹ Cr)")
    assert len(seg_rev_rows) == len(rb.segments)
    seg_gr_rows = [r + 1 for r in seg_rev_rows]
    assert all(ws_rb.cell(r, 1).value == "  Revenue growth %" for r in seg_gr_rows)

    r_seg_total = _row(ws_rb, "Segment total (₹ Cr)")
    r_cons = _row(ws_rb, "Revenue, active scenario (₹ Cr)" if stressed else "Revenue, base case (₹ Cr)")
    r_scen_rev = _row(ws_rb, "Revenue, active scenario (to the Income Statement)")

    stress_mult = 1.0 + {"base": 0.0, "bull": 1.0, "bear": -1.0}[scenario] * rb.stress if stressed else 1.0
    want_cons = rb.scenario_revenue[scenario] if stressed and scenario != "base" else rb.revenue

    for t in range(5):
        c_let = col(t)
        for seg, r_rev, r_gr in zip(rb.segments, seg_rev_rows, seg_gr_rows):
            assert str(ws_rb[f"{c_let}{r_rev}"].value).startswith("=")
            assert str(ws_rb[f"{c_let}{r_gr}"].value).startswith("=")
            mult = stress_mult if seg.kind is None else 1.0
            assert rb_val(r_rev, t) == pytest.approx(seg.revenue[t] * mult, rel=1e-9)
            if not stressed:
                assert rb_val(r_gr, t) == pytest.approx(seg.growth[t], abs=1e-12)

        assert str(ws_rb[f"{c_let}{r_seg_total}"].value).startswith("=")
        assert str(ws_rb[f"{c_let}{r_cons}"].value).startswith("=")
        assert str(ws_rb[f"{c_let}{r_scen_rev}"].value).startswith("=")
        assert rb_val(r_cons, t) == pytest.approx(want_cons[t], rel=1e-9)
        assert rb_val(r_scen_rev, t) == pytest.approx(fc_scen.lines["sales"][t], rel=1e-9)

        # Drivers sheet sales_growth matches Python active-scenario growth
        r_drv_g = _row(ws_drv, drv.items["sales_growth"].label)
        d_col = get_column_letter(YEAR_COL0 + t)
        assert vals[(S_DRV.upper(), f"{d_col}{r_drv_g}")] == pytest.approx(
            drv.value("sales_growth", scenario, t), abs=1e-12
        )

    # Template-specific KPI & check formula rows on Revenue Build
    if tpl == "cement":
        scen_margins = [drv.value("ebitda_margin", scenario, t) for t in range(5)]
        for label, series in (
            ("Capacity utilisation (segment volume / capacity)", rb.checks["utilisation"]),
            ("EBITDA per tonne x volume / build revenue", rb.checks["implied_margin"]),
            (
                "Implied less model EBITDA margin (Drivers), points",
                [imp - m for imp, m in zip(rb.checks["implied_margin"], scen_margins)],
            ),
        ):
            r_chk = _row(ws_rb, label)
            for t in range(5):
                assert str(ws_rb[f"{col(t)}{r_chk}"].value).startswith("=")
                assert rb_val(r_chk, t) == pytest.approx(series[t], rel=1e-9, abs=1e-12)

    if tpl == "capital_goods":
        own = [s for s in rb.segments if s.kind is None]
        for label, series_fn in (
            ("  Order book, closing (₹ Cr)", lambda s: s.forecast["order_book_cr"]),
            ("  Book-to-bill (order inflow / revenue)", lambda s: s.checks["book_to_bill"]),
            ("  Order book / revenue (years)", lambda s: s.checks["book_cover"]),
        ):
            rows = _rows(ws_rb, label)
            assert len(rows) == len(own)
            for seg, r_kpi in zip(own, rows):
                for t in range(5):
                    assert str(ws_rb[f"{col(t)}{r_kpi}"].value).startswith("=")
                    assert rb_val(r_kpi, t) == pytest.approx(series_fn(seg)[t], rel=1e-9)

    if stressed:
        r_stress = _row(ws_rb, "Commodity price deck: change in the active scenario (Drivers C4)")
        assert str(ws_rb[f"B{r_stress}"].value).startswith("=CHOOSE(")
        assert vals[(S_RB.upper(), f"B{r_stress}")] == pytest.approx(stress_mult - 1.0, abs=1e-12)
        own = [s for s in rb.segments if s.kind is None]
        deck_rows = _rows(ws_rb, "  Commodity price deck, active scenario")
        assert len(deck_rows) == len(own)
        for seg, r_deck in zip(own, deck_rows):
            for t in range(5):
                assert str(ws_rb[f"{col(t)}{r_deck}"].value).startswith("=")
                assert rb_val(r_deck, t) == pytest.approx(seg.forecast["price_deck"][t] * stress_mult, rel=1e-12)

    # 2. Income Statement forecast revenue & EBITDA parity
    r_sales = _row(ws_is, "Revenue (Sales)")
    r_ebitda = _row(ws_is, "EBITDA (Operating profit)")
    for t in range(5):
        c_let = col(t)
        assert str(ws_is[f"{c_let}{r_sales}"].value).startswith(f"='{S_RB}'!")
        assert str(ws_is[f"{c_let}{r_ebitda}"].value).startswith("=")
        assert is_val(r_sales, t) == pytest.approx(fc_scen.lines["sales"][t], rel=1e-9)
        assert is_val(r_ebitda, t) == pytest.approx(fc_scen.lines["ebitda"][t], rel=1e-9)

    # 3. DCF Valuation intrinsic value per share parity
    dcf_cell = f"C{DCF_ROWS['dcf_value']}"
    assert str(ws_dcf[dcf_cell].value).startswith("=")
    assert vals[(S_DCF.upper(), dcf_cell)] == pytest.approx(sv.dcf_value, abs=0.01)

    # 4. Valuation Summary 12-month target price parity
    r_target = _row(ws_val, "TARGET PRICE, 12 months (₹)")
    assert str(ws_val[f"C{r_target}"].value).startswith("=")
    assert vals[(S_VAL.upper(), f"C{r_target}")] == pytest.approx(sv.target, abs=0.01)

    # 5. Checks sheet: every integrity check OK + master MODEL CHECKS == "OK" + Dashboard W7 == "OK"
    statuses, master = _check_statuses(vals, ws_chk)
    assert len(statuses) >= 9
    assert set(statuses.values()) == {"OK"}, statuses
    assert master == "OK"
    assert vals[(S_DASH.upper(), "W7")] == "OK"


# --------------------------------------------------------------------------- live Scenarios sheet
@pytest.mark.parametrize("tpl", list(REAL_SECTORS))
def test_scenarios_sheet_live_formulas_match_python_scenarios(tpl, suite):
    """Scenarios!B5:D16 are live formulas (each scenario's own forecast, DCF and multiples; metals: its own price
    deck through the Revenue Build replica) and recalculate to the Python bull / base / bear values."""
    from equity_agent.excel.base import S_SCEN
    from equity_agent.excel.scenarios import SCEN_ROWS

    res = suite.run_with_inputs(tpl)
    vals = suite.recalc_vals(tpl, "base")
    ws = openpyxl.load_workbook(suite.xlsx_path(tpl))[S_SCEN]
    rates = {"sales_growth", "ebitda_margin", "capex_pct", "ronic", "wacc", "terminal_growth", "expected_total_return"}
    for i, key in enumerate(SCEN_ROWS[:-1]):
        for col, s in zip("BCD", ("bull", "base", "bear")):
            f = ws[f"{col}{5 + i}"].value
            assert isinstance(f, str) and f.startswith("="), (tpl, key, s, f)
            exp = getattr(res.valuation.scenarios[s], key)
            got = vals[(S_SCEN.upper(), f"{col}{5 + i}")]
            if exp is None:
                assert got == "n/a", (tpl, key, s, got)
            else:
                assert got == pytest.approx(exp, abs=1e-9 if key in rates else 0.01), (tpl, key, s)
    rt = 5 + SCEN_ROWS.index("target")
    assert [vals[(S_SCEN.upper(), f"{c}{rt}")] for c in "BCD"] == pytest.approx(
        [res.valuation.scenarios[s].target for s in ("bull", "base", "bear")], abs=0.01)
    check = next(r for r in range(1, ws.max_row + 1)
                 if ws.cell(r, 1).value == "Check: live value - stored value of the live scenario (must be 0)")
    assert vals[(S_SCEN.upper(), f"C{check}")] == pytest.approx(0, abs=0.01)
