"""Step 7: pharma, cement, capital goods (order book) and metals (price deck) revenue-build templates.

The four sample inputs are SAMPLE DATA over existing offline fixtures (Asian Paints, Maruti, Tata Technologies,
TCS): none of these is a company of the template's sector. They test the formulas, the lints and the Excel parity,
not a real pharma, cement, capital goods or metals company.

Each sample workbook is built once and recalculated once per scenario (``Books``), shared by every test here.
"""
import copy
import json
import shutil
from pathlib import Path

import openpyxl
import pytest

import recalc
from equity_agent.analyst_inputs import parse_analyst_inputs
from equity_agent.errors import InputValidationError
from equity_agent.excel_writer import S_DRV, S_IS, S_RB, YEAR_COL0
from equity_agent.financials import sector_and_industry
from equity_agent.revenue_build import (BOOK_TO_BILL_RANGE, CEMENT_MARGIN_LINT, PRICE_DECK_STRESS, REGISTRY,
                                        build_revenue, detect_template, template_info)

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "tests" / "fixtures" / "agent"
SAMPLES = {"pharma": "ASIANPAINT", "cement": "MARUTI", "capital_goods": "TATATECH", "metals": "TCS"}
LABELS = ["FY27E", "FY28E", "FY29E", "FY30E", "FY31E"]
FY = ["FY27", "FY28", "FY29", "FY30", "FY31"]
SCEN = {"base": 1, "bull": 2, "bear": 3}


def _path(tpl):
    return AGENT / f"{SAMPLES[tpl]}_{tpl}_analyst_inputs.json"


def _load(tpl):
    return json.loads(_path(tpl).read_text(encoding="utf-8"))


def _errors(data, tpl):
    with pytest.raises(InputValidationError) as exc:
        parse_analyst_inputs(data, SAMPLES[tpl])
    return str(exc.value)


@pytest.fixture(scope="module")
def fins(fin_asian, fin_maruti, fin_tata, fin_tcs):
    return {"pharma": fin_asian, "cement": fin_maruti, "capital_goods": fin_tata, "metals": fin_tcs}


def _build(data, tpl, fins, **kw):
    return build_revenue(fins[tpl], parse_analyst_inputs(data, SAMPLES[tpl]).revenue_build, LABELS, **kw)


def _lints(rb, word):
    return [x for x in rb.lint if word in x]


# --------------------------------------------------------------------------- detection
# Classification strings read from live Screener company pages on 2026-12 (two levels: broad industry, industry).
LIVE = [
    (["Pharmaceuticals & Biotechnology", "Pharmaceuticals"], "pharma"),  # SUNPHARMA, DRREDDY, DIVISLAB, BIOCON
    (["Cement & Cement Products", "Cement & Cement Products"], "cement"),  # ULTRACEMCO, SHREECEM (GRASIM: config)
    (["Electrical Equipment", "Heavy Electrical Equipment"], "capital_goods"),  # BHEL, SIEMENS, ABB, THERMAX
    (["Aerospace & Defense", "Aerospace & Defense"], "capital_goods"),  # HAL, BEL, BDL
    (["Industrial Manufacturing", "Ship Building & Allied Services"], "capital_goods"),  # MAZDOCK
    (["Construction", "Civil Construction"], "capital_goods"),  # KEC (LT: multi-segment from config)
    (["Ferrous Metals", "Iron & Steel"], "metals"),  # TATASTEEL, JSWSTEEL, SAIL
    (["Non - Ferrous Metals", "Aluminium"], "metals"),  # HINDALCO, NATIONALUM
    (["Non - Ferrous Metals", "Zinc"], "metals"),  # HINDZINC
    (["Diversified Metals", "Diversified Metals"], "metals"),  # VEDL
    (["Minerals & Mining", "Industrial Minerals"], "metals"),  # NMDC
    (["Industrial Products", "Iron & Steel Products"], "metals"),  # APLAPOLLO: steel tubes price off the steel deck
    (["Industrial Products", "Compressors, Pumps & Diesel Engines"], "generic"),  # CUMMINSIND: not order-book led
    (["Consumable Fuels", "Coal"], "generic"),  # COALINDIA
]
# The four-level form of older pages and fixtures (broad sector, sector, broad industry, industry). These paths
# are written from the exchange classification, not read from a page.
OLD = [
    (["Healthcare", "Healthcare", "Pharmaceuticals & Biotechnology", "Pharmaceuticals"], "pharma"),
    (["Healthcare", "Healthcare", "Pharmaceuticals & Biotechnology", "Biotechnology"], "pharma"),
    (["Healthcare", "Healthcare", "Healthcare Services", "Hospital"], "generic"),
    (["Commodities", "Construction Materials", "Cement & Cement Products", "Cement & Cement Products"], "cement"),
    (["Industrials", "Capital Goods", "Electrical Equipment", "Heavy Electrical Equipment"], "capital_goods"),
    (["Industrials", "Capital Goods", "Aerospace & Defense", "Aerospace & Defense"], "capital_goods"),
    (["Industrials", "Capital Goods", "Industrial Manufacturing", "Ship Building & Allied Services"],
     "capital_goods"),
    (["Industrials", "Construction", "Construction", "Civil Construction"], "capital_goods"),
    (["Industrials", "Capital Goods", "Industrial Products", "Cables - Electricals"], "generic"),
    (["Commodities", "Metals & Mining", "Ferrous Metals", "Iron & Steel"], "metals"),
    (["Commodities", "Metals & Mining", "Non - Ferrous Metals", "Aluminium"], "metals"),
    (["Commodities", "Metals & Mining", "Minerals & Mining", "Industrial Minerals"], "metals"),
    (["Commodities", "Metals & Mining", "Metals & Minerals Trading", "Trading - Minerals"], "generic"),
]


@pytest.mark.parametrize("path,want", LIVE + OLD + [
    (["Metals & Minerals Trading", "Trading - Metals"], "generic"),
    (["Aerospace & Defence", "Aerospace & Defence"], "capital_goods"),  # British spelling, in case it is used
])
def test_detection(path, want):
    assert detect_template(*sector_and_industry(path)) == want


def test_detection_keeps_existing_templates_and_the_multi_segment_list(fins, fin_reliance):
    assert detect_template("Construction", "Civil Construction", multi_segment=True) == "multi_segment"  # L&T
    assert detect_template("Cement & Cement Products", "Cement & Cement Products", True) == "multi_segment"  # GRASIM
    assert [detect_template(f.sector, f.industry) for f in fins.values()] == ["consumer", "autos", "it_services",
                                                                              "it_services"]
    assert detect_template(fin_reliance.sector, fin_reliance.industry) == "generic"


# --------------------------------------------------------------------------- samples and structural validation
@pytest.mark.parametrize("tpl", SAMPLES)
def test_samples_are_valid_forced_and_labelled_sample(tpl, fins):
    d = _load(tpl)
    assert d["symbol"] == SAMPLES[tpl] and "sample" in d["prepared_by"].lower()
    assert "SAMPLE" in d["revenue_build"]["rationale"] and d["revenue_build"]["template"] == tpl
    rb = _build(d, tpl, fins)
    assert rb.provided and rb.template == tpl and rb.detected != tpl  # forced: the fixture is of another sector
    assert abs(rb.base_gap) <= 0.02
    assert rb.lint == []  # no check, history or level lint on the samples (no quarter anchor in this call)
    assert any(s.kind == "other" for s in rb.segments)


FIRST_KPI = {"pharma": "price_growth", "cement": "realisation_per_tonne", "capital_goods": "execution_rate",
             "metals": "price_deck"}


@pytest.mark.parametrize("tpl", SAMPLES)
def test_structural_validation_applies(tpl, fins):
    key = FIRST_KPI[tpl]
    d = _load(tpl)
    del d["revenue_build"]["segments"][0]["kpis"][key]
    assert f"KPI '{key}' is required by the {tpl} template" in _errors(d, tpl)
    d = _load(tpl)
    d["revenue_build"]["segments"][0]["kpis"]["made_up"] = d["revenue_build"]["segments"][0]["kpis"][key]
    assert f"KPI 'made_up' is not part of the {tpl} template" in _errors(d, tpl)
    d = _load(tpl)
    del d["revenue_build"]["segments"][0]["kpis"][key]["source"]
    assert f"kpis.{key}: missing 'source'" in _errors(d, tpl)
    d = _load(tpl)
    del d["revenue_build"]["segments"][0]["kpis"][key]["history"]["FY24"]
    assert f"kpis.{key}: history needs at least 3 reported years" in _errors(d, tpl)
    d = _load(tpl)
    d["revenue_build"]["segments"][0]["kpis"][key]["forecast"]["FY28"] = -9e9
    assert f"kpis.{key}.forecast.FY28: -9000000000.0 outside" in _errors(d, tpl)
    d = _load(tpl)
    del d["revenue_build"]["segments"][0]["kpis"][key]["forecast"]["FY30"]
    with pytest.raises(InputValidationError, match=f"{key}: forecast missing FY30E"):
        _build(d, tpl, fins)
    d = _load(tpl)  # history must include the last reported year
    h = d["revenue_build"]["segments"][0]["kpis"][key]["history"]
    h["FY23"] = h.pop("FY26")
    with pytest.raises(InputValidationError, match=f"{key}: history must include the base year FY26"):
        _build(d, tpl, fins)
    d = _load(tpl)  # base-year segments within 2% of reported revenue
    other = d["revenue_build"]["segments"][-1]["kpis"]["revenue_cr"]["history"]
    other["FY26"] = other["FY26"] + 0.05 * fins[tpl].lines["sales"][-1]
    with pytest.raises(InputValidationError, match="above reported revenue"):
        _build(d, tpl, fins)


def test_company_kpis_and_projected_kpis_are_checked():
    d = _load("cement")
    del d["revenue_build"]["company_kpis"]["capacity_mt"]
    assert "company_kpis: KPI 'capacity_mt' is required by the cement template" in _errors(d, "cement")
    d = _load("capital_goods")
    d["revenue_build"]["segments"][0]["kpis"]["order_book_cr"]["forecast"] = {f: 9000 for f in FY}
    assert "order_book_cr: no forecast values (the build forecasts this KPI)" in _errors(d, "capital_goods")
    d = _load("metals")
    d["revenue_build"]["company_kpis"] = _load("cement")["revenue_build"]["company_kpis"]
    assert "the metals template takes no company KPIs" in _errors(d, "metals")


# --------------------------------------------------------------------------- formulas (Python)
def _series(k, key):
    return [k[key]["history"]["FY26"]] + [k[key]["forecast"][f] for f in FY]


def test_pharma_growth_formula(fins):
    d = _load("pharma")
    rb = _build(d, "pharma", fins)
    for j in range(3):
        k = d["revenue_build"]["segments"][j]["kpis"]
        rev = k["revenue_cr"]["history"]["FY26"]
        for t, f in enumerate(FY):
            g = ((1 + k["volume_growth"]["forecast"][f]) * (1 + k["price_growth"]["forecast"][f]) - 1
                 + k["new_launch_contribution"]["forecast"][f])
            rev *= 1 + g
            assert rb.segments[j].growth[t] == pytest.approx(g)
            assert rb.segments[j].revenue[t] == pytest.approx(rev)
    us = d["revenue_build"]["segments"][1]["kpis"]
    assert all(v < 0 for v in us["price_growth"]["forecast"].values())  # US base-business price erosion
    assert rb.segments[3].kind == "other"
    total = sum(s.revenue[-1] for s in rb.segments)
    assert rb.revenue[-1] == pytest.approx(total * rb.reported_base / rb.segment_total_base)


def test_cement_growth_formula_and_checks(fins):
    d = _load("cement")
    rb = _build(d, "cement", fins)
    segs = d["revenue_build"]["segments"]
    for j in (0, 1):
        vol, real = _series(segs[j]["kpis"], "volume_mt"), _series(segs[j]["kpis"], "realisation_per_tonne")
        for t in range(5):
            assert rb.segments[j].growth[t] == pytest.approx(vol[t + 1] * real[t + 1] / (vol[t] * real[t]) - 1)
            # the level, not only the growth: mn tonnes x Rs per tonne / 10 = Rs Cr
            assert rb.segments[j].revenue[t] == pytest.approx(vol[t + 1] * real[t + 1] / 10, rel=1e-4)
    co = d["revenue_build"]["company_kpis"]
    for t, f in enumerate(FY):
        vol = sum(segs[j]["kpis"]["volume_mt"]["forecast"][f] for j in (0, 1))  # the "other" segment has no tonnes
        assert rb.checks["utilisation"][t] == pytest.approx(vol / co["capacity_mt"]["forecast"][f])
        assert rb.checks["implied_margin"][t] == pytest.approx(
            co["ebitda_per_tonne"]["forecast"][f] * vol / 10 / rb.revenue[t])
    assert "margin_gap" not in rb.checks  # needs the model's EBITDA margin: computed when the build is applied
    assert max(rb.checks["utilisation"]) < 1


def test_cement_lints(fins):
    d = _load("cement")
    d["revenue_build"]["company_kpis"]["capacity_mt"]["forecast"]["FY29"] = 350.0
    rb = _build(d, "cement", fins)
    lint = _lints(rb, "capacity utilisation")
    assert len(lint) == 1 and "is above 100.0% (FY29E 10" in lint[0] and "FY28E" not in lint[0]
    assert rb.revenue == pytest.approx(_build(_load("cement"), "cement", fins).revenue)  # a lint, not a block
    d = _load("cement")  # level check: volume x realisation against segment revenue in the base year
    d["revenue_build"]["segments"][0]["kpis"]["realisation_per_tonne"]["history"]["FY26"] = 6050
    lint = _lints(_build(d, "cement", fins), "level check")
    assert len(lint) == 1 and "volume x realisation per tonne in FY26" in lint[0] and "Grey cement" in lint[0]


def test_capital_goods_order_book_rolls_forward(fins):
    d = _load("capital_goods")
    rb = _build(d, "capital_goods", fins)
    for j in (0, 1):
        k = d["revenue_build"]["segments"][j]["kpis"]
        book, rev = k["order_book_cr"]["history"]["FY26"], k["revenue_cr"]["history"]["FY26"]
        s = rb.segments[j]
        for t, f in enumerate(FY):
            revenue = book * k["execution_rate"]["forecast"][f]  # opening order book x execution rate
            assert s.revenue[t] == pytest.approx(revenue)
            assert s.growth[t] == pytest.approx(revenue / rev - 1)
            book = book + k["order_inflow_cr"]["forecast"][f] - revenue  # closing = opening + inflow - revenue
            assert s.forecast["order_book_cr"][t] == pytest.approx(book)
            assert s.checks["book_to_bill"][t] == pytest.approx(k["order_inflow_cr"]["forecast"][f] / revenue)
            assert s.checks["book_cover"][t] == pytest.approx(book / revenue)
            rev = revenue
    other = rb.segments[2]
    assert other.kind == "other" and not other.checks and "order_book_cr" not in other.forecast
    assert other.growth == pytest.approx(
        [d["revenue_build"]["segments"][2]["kpis"]["revenue_growth"]["forecast"][f] for f in FY])


def test_capital_goods_lints(fins):
    base = _build(_load("capital_goods"), "capital_goods", fins)
    d = _load("capital_goods")
    d["revenue_build"]["segments"][0]["kpis"]["execution_rate"]["forecast"]["FY28"] = 1.2
    rb = _build(d, "capital_goods", fins)
    lint = _lints(rb, "execution rate")
    assert len(lint) == 1 and "is above 100.0% (FY28E 120.0%)" in lint[0]
    assert "Power and industrial systems" in lint[0]
    assert rb.revenue[1] > base.revenue[1]  # a lint, not a block: the build is used as supplied
    d = _load("capital_goods")  # no orders and a fast execution: the book runs out, then turns negative
    k = d["revenue_build"]["segments"][1]["kpis"]
    k["order_inflow_cr"]["forecast"] = {f: 0 for f in FY}
    k["execution_rate"]["forecast"] = {f: 1.3 for f in FY}
    rb = _build(d, "capital_goods", fins)
    assert rb.segments[1].forecast["order_book_cr"][0] < 0
    assert len(_lints(rb, "order book, closing is below 0")) == 1
    assert len(_lints(rb, "book-to-bill is below 0.30x")) == 1
    d = _load("capital_goods")
    d["revenue_build"]["segments"][0]["kpis"]["order_inflow_cr"]["forecast"]["FY27"] = 14000
    lint = _lints(_build(d, "capital_goods", fins), "book-to-bill")
    assert len(lint) == 1 and f"is above {BOOK_TO_BILL_RANGE[1]:.2f}x (FY27E" in lint[0]
    d = _load("capital_goods")  # the reported order book must follow opening + inflow - revenue
    d["revenue_build"]["segments"][0]["kpis"]["order_book_cr"]["history"]["FY25"] *= 1.2
    lint = _lints(_build(d, "capital_goods", fins), "reported order book")
    assert len(lint) == 1 and "FY25 roll-forward" in lint[0] and "FY26 roll-forward" in lint[0]


def test_capital_goods_zero_revenue_base_rejected(fins):
    d = _load("capital_goods")
    segs = d["revenue_build"]["segments"]  # the base year still reconciles: the revenue moves to "other"
    segs[2]["kpis"]["revenue_cr"]["history"]["FY26"] += segs[1]["kpis"]["revenue_cr"]["history"]["FY26"]
    segs[1]["kpis"]["revenue_cr"]["history"]["FY26"] = 0
    with pytest.raises(InputValidationError, match="divides by is zero in FY26"):
        _build(d, "capital_goods", fins)


def test_metals_growth_formula_and_price_deck_stress(fins):
    d = _load("metals")
    rb = _build(d, "metals", fins)
    assert rb.stress == pytest.approx(PRICE_DECK_STRESS) == pytest.approx(0.10)
    segs = d["revenue_build"]["segments"]
    stressed = {"bull": [0.0] * 5, "bear": [0.0] * 5}
    for j in (0, 1):
        k = segs[j]["kpis"]
        vol, deck, fac = (_series(k, x) for x in ("volume_mt", "price_deck", "realisation_factor"))
        for t in range(5):
            g = vol[t + 1] * deck[t + 1] * fac[t + 1] / (vol[t] * deck[t] * fac[t]) - 1
            assert rb.segments[j].growth[t] == pytest.approx(g)
            level = vol[t + 1] * deck[t + 1] * fac[t + 1] / 10  # mn tonnes x Rs per tonne x factor = Rs Cr x 10
            assert rb.segments[j].revenue[t] == pytest.approx(level, rel=1e-4)
            stressed["bull"][t] += rb.segments[j].revenue[t] * 1.10
            stressed["bear"][t] += rb.segments[j].revenue[t] * 0.90
    # bull / bear: the deck moves 10% in every forecast year; the "other" segment and history do not move
    for name in ("bull", "bear"):
        prev = rb.reported_base
        for t in range(5):
            cons = (stressed[name][t] + rb.segments[2].revenue[t]) * (1 + rb.reconciling_ratio)
            assert rb.scenario_revenue[name][t] == pytest.approx(cons)
            assert rb.scenario_growth[name][t] == pytest.approx(cons / prev - 1)
            prev = cons
    assert rb.to_dict()["price_deck_stress"] == pytest.approx(0.10)
    # the stress is a config value
    rb20 = _build(d, "metals", fins, cfg={"scenarios": {"price_deck_stress": 0.2}})
    assert rb20.stress == 0.2 and rb20.revenue == pytest.approx(rb.revenue)
    assert rb20.scenario_revenue["bull"][0] > rb.scenario_revenue["bull"][0]
    d2 = copy.deepcopy(d)  # level check
    d2["revenue_build"]["segments"][1]["kpis"]["realisation_factor"]["history"]["FY26"] = 1.3
    lint = _lints(_build(d2, "metals", fins), "level check")
    assert len(lint) == 1 and "volume x price deck x realisation factor in FY26" in lint[0]


def test_templates_without_a_stress_kpi_keep_the_growth_offset(fins):
    for tpl in ("pharma", "cement", "capital_goods"):
        rb = _build(_load(tpl), tpl, fins)
        assert rb.stress is None and not rb.scenario_growth and "scenario_growth" not in rb.to_dict()
    assert [k for k, t in REGISTRY.items() if t.stress_kpi] == ["metals"]


# --------------------------------------------------------------------------- research pack
def test_template_info_for_the_research_pack():
    info = {k: template_info(k) for k in SAMPLES}
    keys = lambda t, part="kpis": [k["key"] for k in info[t][part]]  # noqa: E731
    assert keys("pharma") == ["revenue_cr", "volume_growth", "price_growth", "new_launch_contribution"]
    assert keys("cement") == ["revenue_cr", "volume_mt", "realisation_per_tonne"]
    assert keys("cement", "company_kpis") == ["capacity_mt", "ebitda_per_tonne"]
    assert keys("capital_goods") == ["revenue_cr", "order_book_cr", "order_inflow_cr", "execution_rate"]
    assert keys("metals") == ["revenue_cr", "volume_mt", "price_deck", "realisation_factor"]
    ob = info["capital_goods"]["kpis"][1]
    assert ob["forecast_every_year"] is False and ob["unit"] == "Rs Cr"  # reported history; the build projects it
    assert info["cement"]["kpis"][1]["unit"] == "million tonnes"
    assert info["metals"]["kpis"][2]["unit"] == "Rs per tonne"
    for t in SAMPLES:
        assert info[t]["other_segment"]["kind"] == "other" and info[t]["formula"]
    assert "checks" not in info["pharma"] and "scenarios" not in info["pharma"]
    assert any("capacity" in c for c in info["cement"]["checks"])
    assert any(f"{CEMENT_MARGIN_LINT:.0%}" in c and "EBITDA margin" in c for c in info["cement"]["checks"])
    cg = " | ".join(info["capital_goods"]["checks"])
    assert "book-to-bill" in cg and "lint when above 1" in cg and "lint when below 0" in cg and "roll-forward" in cg
    assert "price_deck_stress" in info["metals"]["scenarios"] and "not applied" in info["metals"]["scenarios"]
    # existing templates are described as before
    assert "checks" not in template_info("it_services") and "scenarios" not in template_info("autos")


# --------------------------------------------------------------------------- pipeline and Excel parity
class Books:
    """One analysis and workbook per sample, one recalculation per (sample, scenario); all cached."""

    def __init__(self, fixtures_dir, tmp):
        self.fixtures_dir, self.tmp = fixtures_dir, tmp
        self._res, self._vals = {}, {}

    def res(self, tpl):
        if tpl not in self._res:
            from equity_agent.pipeline import analyse, write_outputs

            res = analyse(SAMPLES[tpl], cache_dir=self.fixtures_dir, offline=True, analyst_inputs_path=_path(tpl))
            self._res[tpl] = write_outputs(res, self.tmp / tpl, make_pdf=tpl == "metals")
        return self._res[tpl]

    def vals(self, tpl, scenario):
        if not recalc.available():
            pytest.skip("No recalculation engine installed")
        if (tpl, scenario) not in self._vals:
            path = Path(self.res(tpl).xlsx_path)
            if scenario != "base":
                dst = self.tmp / tpl / f"{scenario}.xlsx"
                shutil.copy(path, dst)
                wb = openpyxl.load_workbook(dst)
                wb[S_DRV]["C4"] = SCEN[scenario]
                wb.save(dst)
                path = dst
            self._vals[(tpl, scenario)] = recalc.recalc(path)
        return self._vals[(tpl, scenario)]


@pytest.fixture(scope="module")
def books(fixtures_dir, tmp_path_factory):
    return Books(fixtures_dir, tmp_path_factory.mktemp("sector_templates"))


def _rows(ws, label):
    return [r for r in range(1, ws.max_row + 1) if ws.cell(r, 1).value == label]


def _row(ws, label):
    rows = _rows(ws, label)
    assert len(rows) == 1, label
    return rows[0]


@pytest.mark.parametrize("tpl", SAMPLES)
def test_build_drives_the_model_in_every_scenario(tpl, books):
    from equity_agent.model_engine import run_forecast
    from equity_agent.pipeline import summary_dict

    res = books.res(tpl)
    rb, drv = res.drivers.revenue_build, res.drivers
    assert rb.template == tpl and res.forecast.lines["sales"] == pytest.approx(rb.revenue)
    off = drv.items["sales_growth"].bull - drv.items["sales_growth"].base
    for name, sign in (("bull", 1), ("bear", -1)):
        sales = run_forecast(res.fin, drv, name, 5).lines["sales"]
        prev = res.fin.lines["sales"][-1]
        for t, s in enumerate(sales):
            want = rb.scenario_growth[name][t] if tpl == "metals" else rb.growth[t] + sign * off
            assert s / prev - 1 == pytest.approx(want)
            prev = s
        if tpl == "metals":
            assert sales == pytest.approx(rb.scenario_revenue[name])
    s = summary_dict(res)
    assert s["revenue_build"]["provided"] and s["revenue_build"]["template"] == tpl
    # the only lint on the samples is the FY1 note against the quarter anchor of a company of another sector
    assert all("estimate from reported quarters" in x for x in rb.lint)
    if tpl == "metals":
        assert any("move the price deck by +/-10%" in w for w in s["warnings"])
        # a flat 3-point offset would give about +2.8% in FY1; the deck stress gives about +9% on this sample
        bull = run_forecast(res.fin, drv, "bull", 5).lines["sales"]
        assert bull[0] / rb.revenue[0] - 1 > 0.08 and off == pytest.approx(0.03)
    else:
        assert any("bull / bear offsets apply on top" in w for w in s["warnings"])


def test_cement_margin_cross_check_against_the_model(books, fixtures_dir, tmp_path):
    from equity_agent.pipeline import analyse

    res = books.res("cement")
    rb = res.drivers.revenue_build
    margin = [res.drivers.value("ebitda_margin", "base", t) for t in range(5)]
    assert rb.checks["margin_gap"] == pytest.approx([i - m for i, m in zip(rb.checks["implied_margin"], margin)])
    assert max(abs(g) for g in rb.checks["margin_gap"]) < CEMENT_MARGIN_LINT
    assert set(res.drivers.revenue_build.to_dict()["checks"]) == {"utilisation", "implied_margin", "margin_gap"}
    d = _load("cement")
    d["revenue_build"]["company_kpis"]["ebitda_per_tonne"]["forecast"]["FY28"] = 1100
    p = tmp_path / "MARUTI_analyst_inputs.json"
    p.write_text(json.dumps(d), encoding="utf-8")
    res2 = analyse("MARUTI", cache_dir=fixtures_dir, offline=True, analyst_inputs_path=p)
    lint = _lints(res2.drivers.revenue_build, "implied less model ebitda margin")
    assert len(lint) == 1 and "is above 3.0% (FY28E" in lint[0] and lint[0] in res2.warnings
    assert res2.forecast.lines["sales"] == pytest.approx(res.forecast.lines["sales"])  # a lint, not a block
    assert res2.forecast.lines["ebitda"] == pytest.approx(res.forecast.lines["ebitda"])


@pytest.mark.parametrize("scenario", SCEN)
@pytest.mark.parametrize("tpl", SAMPLES)
def test_excel_parity(tpl, scenario, books):
    from equity_agent.model_engine import run_forecast

    res = books.res(tpl)
    vals = books.vals(tpl, scenario)
    rb, drv, n = res.drivers.revenue_build, res.drivers, res.fin.n
    wb = openpyxl.load_workbook(res.xlsx_path)
    ws, ws_is, ws_d = wb[S_RB], wb[S_IS], wb[S_DRV]
    col = lambda t: openpyxl.utils.get_column_letter(2 + n + t)  # noqa: E731
    rbv = lambda r, t: vals[(S_RB.upper(), f"{col(t)}{r}")]  # noqa: E731
    stressed = tpl == "metals"
    sales = run_forecast(res.fin, drv, scenario, 5).lines["sales"]
    r_sales = _row(ws_is, "Revenue (Sales)")
    r_g = _row(ws_d, drv.items["sales_growth"].label)
    r_cons = _row(ws, "Revenue, active scenario (₹ Cr)" if stressed else "Revenue, base case (₹ Cr)")
    seg_rows = _rows(ws, "  Revenue (₹ Cr)")
    assert len(seg_rows) == len(rb.segments)
    # the build in this scenario: the base case, except for metals where the price deck moves the build itself
    cons = rb.scenario_revenue[scenario] if stressed and scenario != "base" else rb.revenue
    k = 1 + {"base": 0.0, "bull": 1.0, "bear": -1.0}[scenario] * rb.stress if stressed else 1.0
    for t in range(5):
        assert str(ws_is[f"{col(t)}{r_sales}"].value).startswith(f"='{S_RB}'!")
        assert vals[(S_IS.upper(), f"{col(t)}{r_sales}")] == pytest.approx(sales[t], rel=1e-9)
        dcol = openpyxl.utils.get_column_letter(YEAR_COL0 + t)
        assert vals[(S_DRV.upper(), f"{dcol}{r_g}")] == pytest.approx(drv.value("sales_growth", scenario, t),
                                                                       abs=1e-12)
        assert rbv(r_cons, t) == pytest.approx(cons[t], rel=1e-9)
        for s, r in zip(rb.segments, seg_rows):
            assert str(ws[f"{col(t)}{r}"].value).startswith("=")
            assert rbv(r, t) == pytest.approx(s.revenue[t] * (k if s.kind is None else 1.0), rel=1e-9)
    assert vals[("DASHBOARD", "W7")] == "OK"

    if tpl == "cement":
        margin = [drv.value("ebitda_margin", scenario, t) for t in range(5)]
        for label, series in (
                ("Capacity utilisation (segment volume / capacity)", rb.checks["utilisation"]),
                ("EBITDA per tonne x volume / build revenue", rb.checks["implied_margin"]),
                # the model's margin follows the active scenario on the sheet; the lint is on the base case
                ("Implied less model EBITDA margin (Drivers), points",
                 [i - m for i, m in zip(rb.checks["implied_margin"], margin)])):
            r = _row(ws, label)
            for t in range(5):
                assert str(ws[f"{col(t)}{r}"].value).startswith("=")
                assert rbv(r, t) == pytest.approx(series[t], rel=1e-9, abs=1e-12)
    if tpl == "capital_goods":
        own = [s for s in rb.segments if s.kind is None]
        for label, pick in (("  Order book, closing (₹ Cr)", lambda s: s.forecast["order_book_cr"]),
                            ("  Book-to-bill (order inflow / revenue)", lambda s: s.checks["book_to_bill"]),
                            ("  Order book / revenue (years)", lambda s: s.checks["book_cover"])):
            rows = _rows(ws, label)
            assert len(rows) == len(own) == 2
            for s, r in zip(own, rows):
                for t in range(5):
                    assert str(ws[f"{col(t)}{r}"].value).startswith("=")  # projected, not typed
                    assert rbv(r, t) == pytest.approx(pick(s)[t], rel=1e-9)
        # the order book is the base-case roll-forward in every scenario (the growth offset applies to revenue)
    if stressed:
        r_stress = _row(ws, "Commodity price deck: change in the active scenario (Drivers C4)")
        assert vals[(S_RB.upper(), f"B{r_stress}")] == pytest.approx(k - 1, abs=1e-12)
        r_off = _row(ws, "Scenario growth offset (not applied: bull / bear move the price deck above)")
        own = [s for s in rb.segments if s.kind is None]
        rows = _rows(ws, "  Commodity price deck, active scenario")
        assert len(rows) == len(own)
        for t in range(5):
            assert rbv(r_off, t) == 0
            assert "+(" not in str(ws_d[f"{openpyxl.utils.get_column_letter(YEAR_COL0 + t)}{r_g}"].value)
            for s, r in zip(own, rows):
                assert rbv(r, t) == pytest.approx(s.forecast["price_deck"][t] * k, rel=1e-12)
        base_col = openpyxl.utils.get_column_letter(1 + n)  # history is not stressed
        assert vals[(S_RB.upper(), f"{base_col}{rows[0]}")] == pytest.approx(own[0].history["price_deck"][rb.base_year])


def test_metals_pdf_and_research_pack(books):
    from pypdf import PdfReader

    from equity_agent.research_pack import build_research_pack

    res = books.res("metals")
    text = " ".join(" ".join((p.extract_text() or "").split()) for p in PdfReader(res.pdf_path).pages)
    assert "Revenue build by segment (metals template)" in text
    assert "Commodity price deck" in text and "Bull / bear move the price deck by 10%" in text
    assert "Bull / bear add the scenario growth offset" not in text
    pack = build_research_pack(res)["revenue_build"]
    assert pack["template_used"] == "metals" and pack["status"]["price_deck_stress"] == pytest.approx(0.10)
    by_key = {t["key"]: t for t in pack["templates"]}
    assert set(SAMPLES) <= set(by_key)
    assert list(by_key) == ["it_services", "autos", "multi_segment", "consumer", "pharma", "cement", "capital_goods",
                            "metals", "generic"]


@pytest.mark.parametrize("tpl", ["cement", "capital_goods"])
def test_draft_is_prefilled_on_a_new_template(tpl, fin_tcs):
    """The draft builder takes its KPIs from the registry: a company detected on a new template gets a draft with
    that template's empty KPIs (the TCS filings stand in for the company's segment history)."""
    from equity_agent.draft_inputs import build_draft
    from equity_agent.filings import FilingStore, segment_history

    filings, _ = FilingStore(ROOT / "tests" / "fixtures" / "filings" / "TCS", "TCS").load()
    hist = segment_history(filings, True)
    d = build_draft(fin_tcs, hist, tpl, LABELS, today="2026-12-04")
    t = REGISTRY[tpl]
    assert d["draft"] is True and d["revenue_build"]["template"] == tpl
    seg = d["revenue_build"]["segments"][0]["kpis"]
    assert list(seg) == [k.key for k in t.kpis]
    assert all(set(seg[k.key].get("forecast", {})) == (set(FY) if k.forecast else set()) for k in t.kpis[1:])
    assert list(d["revenue_build"].get("company_kpis", {})) == [k.key for k in t.company_kpis]
    assert d["_draft"]["other_segment_kpis"] == ["revenue_cr", "revenue_growth"]
