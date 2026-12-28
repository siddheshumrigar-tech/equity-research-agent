"""Step 2b: earnings-quality and governance flags (category "company"). Each flag fires and does not fire on a
fixture's parsed financials; the two families stay apart in the summary, the research pack, the workbook and the PDF."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest
from pypdf import PdfReader

from equity_agent.checks import (COMPANY, COMPANY_CODES, FLAG_TITLES, Flag, company_checks, company_flags, high_flags,
                                 model_flags, promoter_series)
from equity_agent.config import load_market_config
from equity_agent.excel_writer import S_CHK, build_workbook

Q = load_market_config()["checks"]["company"]


def _sev(fin, analyst=None, cfg=None):
    return {f.code: f.severity for f in company_checks(fin, cfg, analyst=analyst)}


def _flag(fin, code, analyst=None):
    return next(f for f in company_checks(fin, analyst=analyst) if f.code == code)


def _mod(fin, **lines):
    """A copy of the financials with the last len(values) years of each line replaced."""
    f = copy.deepcopy(fin)
    for k, vals in lines.items():
        f.lines[k][-len(vals):] = list(vals)
    return f


# ---------------------------------------------------------------------------------------------- fixtures as they are
def test_flags_on_the_five_fixtures(fin_tcs, fin_tata, fin_maruti, fin_asian, fin_reliance):
    assert _sev(fin_tcs) == {}
    assert _sev(fin_tata) == {"CASH_CONVERSION_WEAK": "medium"}
    assert _sev(fin_maruti) == {}
    assert _sev(fin_asian) == {}
    assert _sev(fin_reliance) == {"RECEIVABLES_STRETCHING": "medium"}


def test_thresholds_are_in_config_with_a_rationale():
    raw = json.loads((Path(__file__).resolve().parents[1] / "config" / "market.json").read_text(encoding="utf-8"))
    co = raw["checks"]["company"]
    for key in ("cash_conversion_min", "receivable_days_rise", "promoter_fall_4q_pp", "other_income_share_max",
                "pledge_medium", "pledge_high"):
        assert key in co
    for key in ("method", "cash_conversion_source", "receivable_days_source", "promoter_source",
                "other_income_source", "pledge_source"):
        assert len(co[key]) > 40
    assert set(COMPANY_CODES) <= set(FLAG_TITLES)
    score_codes = {"ALTMAN_DISTRESS", "BENEISH_MANIPULATION", "OHLSON_DISTRESS", "ACCRUALS_HIGH",
                   "MONTIER_CSCORE_HIGH", "PIOTROSKI_WEAK"}
    assert score_codes <= set(COMPANY_CODES) and score_codes <= set(FLAG_TITLES)


# ---------------------------------------------------------------------------------------------- cash conversion
def test_cash_conversion_fires_and_not(fin_tata, fin_tcs):
    fl = _flag(fin_tata, "CASH_CONVERSION_WEAK")
    assert fl.severity == "medium" and fl.category == COMPANY
    assert "3 of the last 5 years" in fl.message and "FY22, FY23, FY24" in fl.message
    L = fin_tata.lines
    assert fl.metric == pytest.approx(sum(L["cfo"][-5:]) / sum(L["ebitda"][-5:]))
    assert "CASH_CONVERSION_WEAK" not in _sev(fin_tcs)
    # two weak years only: not raised
    ok = _mod(fin_tata, cfo=[0.8 * e for e in L["ebitda"][-4:]])
    assert "CASH_CONVERSION_WEAK" not in _sev(ok)


def test_cash_conversion_high_when_persistent_or_severe(fin_tcs):
    e = fin_tcs.lines["ebitda"][-5:]
    four = _mod(fin_tcs, cfo=[0.5 * e[0], 0.5 * e[1], 0.5 * e[2], 0.5 * e[3], 0.9 * e[4]])
    assert _sev(four)["CASH_CONVERSION_WEAK"] == "high"
    severe = _mod(fin_tcs, cfo=[0.1 * e[0], 0.1 * e[1], 0.1 * e[2], 0.7 * e[3], 0.7 * e[4]])  # 3 weak, 5-year < 40%
    assert _sev(severe)["CASH_CONVERSION_WEAK"] == "high"
    mild = _mod(fin_tcs, cfo=[0.55 * e[0], 0.55 * e[1], 0.55 * e[2], 0.7 * e[3], 0.7 * e[4]])
    assert _sev(mild)["CASH_CONVERSION_WEAK"] == "medium"


def test_cash_conversion_not_guessed_on_missing_data(fin_tata):
    no_cf = _mod(fin_tata, cfo=[0.0], cfi=[0.0], cff=[0.0])  # a year without a cash flow statement
    assert "CASH_CONVERSION_WEAK" not in _sev(no_cf)
    loss = _mod(fin_tata, ebitda=[-5.0])
    assert "CASH_CONVERSION_WEAK" not in _sev(loss)
    short = copy.deepcopy(fin_tata)
    short.lines = {k: v[-4:] for k, v in short.lines.items()}
    short.years = short.years[-4:]
    assert short.n == 4 and "CASH_CONVERSION_WEAK" not in _sev(short)


# ---------------------------------------------------------------------------------------------- receivables
def test_receivables_fires_and_not(fin_reliance, fin_tcs, fin_maruti):
    fl = _flag(fin_reliance, "RECEIVABLES_STRETCHING")
    assert fl.severity == "medium" and fl.category == COMPANY  # up 58%, but only 20 days of sales
    assert fl.metric > Q["receivable_days_rise_high"]
    assert "FY24" in fl.message and "FY26" in fl.message
    assert "RECEIVABLES_STRETCHING" not in _sev(fin_tcs)  # up 14% in two years: under the limit
    # growth did not slow: the same receivables with a weaker earlier period
    s = fin_reliance.lines["sales"]
    steady = _mod(fin_reliance, sales=[s[-3] * 0.95, s[-4], s[-3], s[-2], s[-1]])
    assert "RECEIVABLES_STRETCHING" not in _sev(steady)
    # below the floor of 15 days of sales a percentage move is noise
    m = fin_maruti.lines
    sales = [50000.0, 80000.0, 120000.0, 130000.0, 140000.0]  # growth slows from 55% to 8% a year
    low = _mod(fin_maruti, sales=sales, receivables=[120000.0 * 10 / 365, 130000.0 * 12 / 365, 140000.0 * 14 / 365])
    assert "RECEIVABLES_STRETCHING" not in _sev(low)  # 10 -> 14 days: +40%, but below the floor
    above = _mod(fin_maruti, sales=sales, receivables=[120000.0 * 10 / 365, 130000.0 * 12 / 365, 140000.0 * 16 / 365])
    assert _sev(above)["RECEIVABLES_STRETCHING"] == "medium"  # 16 days: above the floor, below the 30 days for high


def test_receivables_high_when_severe_and_material(fin_tcs):
    r = fin_tcs.lines["receivables"]
    stretched = _mod(fin_tcs, receivables=[r[-1] * 1.35])  # 81 -> 125 days, revenue growth slowed
    fl = _flag(stretched, "RECEIVABLES_STRETCHING")
    assert fl.severity == "high" and fl.metric > 0.40
    medium = _mod(fin_tcs, receivables=[r[-1] * 1.12])  # 81 -> 104 days: +28%
    assert _sev(medium)["RECEIVABLES_STRETCHING"] == "medium"
    none = _mod(fin_tcs, receivables=[0.0, 0.0, 0.0])  # receivables not reported: no base, nothing raised
    assert "RECEIVABLES_STRETCHING" not in _sev(none)


# ---------------------------------------------------------------------------------------------- promoter stake
def _shp(fin, promoters):
    f = copy.deepcopy(fin)
    f.shareholding = dict(f.shareholding)
    if promoters is None:
        f.shareholding.pop("Promoters", None)
    else:
        vals = list(f.shareholding["Promoters"])
        vals[-len(promoters):] = promoters
        f.shareholding["Promoters"] = vals
    return f


def test_promoter_flag_not_raised_on_small_or_old_falls(fin_tata, fin_tcs, fin_reliance):
    # TATATECH: three consecutive falls adding up to 0.05 points (employee stock options): below the minimum
    assert fin_tata.shareholding["Promoters"][-5:] == [55.22, 55.21, 55.18, 55.17, 55.17]
    for fin in (fin_tata, fin_tcs, fin_reliance):
        assert "PROMOTER_STAKE_FALLING" not in _sev(fin)
    old = _shp(fin_tcs, [72.0, 71.0, 70.0, 69.0, 69.0, 69.0, 69.0, 69.0, 69.0])  # fell two years ago, flat since
    assert "PROMOTER_STAKE_FALLING" not in _sev(old)


def test_promoter_flag_consecutive_quarters(fin_tcs):
    f = _shp(fin_tcs, [71.77, 71.4, 71.0, 70.6])  # three falls, 1.17 points
    fl = _flag(f, "PROMOTER_STAKE_FALLING")
    assert fl.severity == "medium" and fl.category == COMPANY
    assert "3 consecutive quarters" in fl.message
    for words in ("offer for sale", "minimum public shareholding", "dilution", "share issue"):
        assert words in fl.message
    paused = _shp(fin_tcs, [71.77, 71.4, 71.0, 70.6, 70.6])  # the run ended in the previous quarter: still raised
    assert _sev(paused)["PROMOTER_STAKE_FALLING"] == "medium"
    two = _shp(fin_tcs, [71.77, 71.77, 71.0, 70.6])  # two falls only
    assert "PROMOTER_STAKE_FALLING" not in _sev(two)


def test_promoter_flag_fall_over_four_quarters(fin_tcs):
    one_off = _shp(fin_tcs, [71.77, 71.77, 71.77, 69.2, 69.2])  # one block sale of 2.57 points
    fl = _flag(one_off, "PROMOTER_STAKE_FALLING")
    assert fl.severity == "medium" and fl.metric == pytest.approx(2.57)
    assert "2.57 percentage points" in fl.message and "offer for sale" in fl.message
    both = _shp(fin_tcs, [71.77, 71.0, 70.2, 69.4, 69.4])  # persistent and more than 2 points
    assert _sev(both)["PROMOTER_STAKE_FALLING"] == "high"
    severe = _shp(fin_tcs, [71.77, 71.77, 71.77, 66.0, 66.0])  # more than 5 points
    assert _sev(severe)["PROMOTER_STAKE_FALLING"] == "high"
    exactly = _shp(fin_tcs, [71.77, 71.77, 71.77, 69.77, 69.77])  # 2.00 points: not more than the limit
    assert "PROMOTER_STAKE_FALLING" not in _sev(exactly)


def test_no_promoter_row_no_flag(fin_tcs):
    f = _shp(fin_tcs, None)
    assert promoter_series(f) is None and "PROMOTER_STAKE_FALLING" not in _sev(f)
    zero = _shp(fin_tcs, [0.0] * 12)  # professionally managed company: no promoter
    assert promoter_series(zero) is None and "PROMOTER_STAKE_FALLING" not in _sev(zero)
    gap = _shp(fin_tcs, [71.77, None, 71.0, 70.6])  # a missing quarter breaks the run; no guess
    assert "PROMOTER_STAKE_FALLING" not in _sev(gap)
    empty = copy.deepcopy(fin_tcs)
    empty.shareholding, empty.shareholding_labels = {}, []
    assert "PROMOTER_STAKE_FALLING" not in _sev(empty)


# ---------------------------------------------------------------------------------------------- other income
def _oi(fin, shares):
    """Other income (no exceptional items) set to the given shares of profit before tax in the last years."""
    n = len(shares)
    pbt = fin.lines["pbt"][-n:]
    oi = [s * p for s, p in zip(shares, pbt)]
    return _mod(fin, other_income=oi, other_income_normal=oi, exceptional_items=[0.0] * n)


def test_other_income_fires_and_not(fin_maruti, fin_tcs):
    assert "OTHER_INCOME_DEPENDENCE" not in _sev(fin_maruti)  # 26% then 24%: one year only
    assert "OTHER_INCOME_DEPENDENCE" not in _sev(fin_tcs)
    fl = _flag(_oi(fin_maruti, [0.30, 0.28]), "OTHER_INCOME_DEPENDENCE")
    assert fl.severity == "medium" and fl.category == COMPANY and fl.metric == pytest.approx(0.28)
    assert "30% of profit before tax in FY25" in fl.message
    assert _sev(_oi(fin_maruti, [0.60, 0.55]))["OTHER_INCOME_DEPENDENCE"] == "high"
    assert _sev(_oi(fin_maruti, [0.60, 0.30]))["OTHER_INCOME_DEPENDENCE"] == "medium"
    assert "OTHER_INCOME_DEPENDENCE" not in _sev(_oi(fin_maruti, [0.60, 0.20]))


def test_other_income_excludes_exceptional_items_and_losses(fin_maruti):
    pbt = fin_maruti.lines["pbt"][-2:]
    # a one-off gain inside other income is taken out of both sides
    gain = _mod(fin_maruti, other_income=[0.1 * pbt[0] + 5000, 0.1 * pbt[1] + 5000],
                other_income_normal=[0.1 * pbt[0], 0.1 * pbt[1]], exceptional_items=[5000.0, 5000.0])
    assert "OTHER_INCOME_DEPENDENCE" not in _sev(gain)
    loss = _mod(_oi(fin_maruti, [0.5, 0.5]), pbt=[-100.0])
    assert "OTHER_INCOME_DEPENDENCE" not in _sev(loss)


# ---------------------------------------------------------------------------------------------- promoter pledge
SRC = {"type": "exchange_filing", "title": "Shareholding pattern, Sep 2026", "url": "https://example.com/shp",
       "date": "2026-10-20"}


def _pledge(now, prev=None):
    p = {"pledged_share": now, "as_of": "2026-09-30", "source": SRC}
    if prev is not None:
        p.update(previous_share=prev, previous_as_of="2026-06-30")
    return SimpleNamespace(promoter_pledge=p)


def test_pledge_only_when_supplied(fin_tcs):
    assert "PROMOTER_PLEDGE" not in _sev(fin_tcs)
    assert "PROMOTER_PLEDGE" not in _sev(fin_tcs, SimpleNamespace(promoter_pledge=None))
    assert "PROMOTER_PLEDGE" not in _sev(fin_tcs, _pledge(0.04))
    assert "PROMOTER_PLEDGE" not in _sev(fin_tcs, _pledge(0.10))  # at the limit, not above
    assert "PROMOTER_PLEDGE" not in _sev(fin_tcs, _pledge(0.04, 0.03))  # a rise below 2% of the holding


def test_pledge_levels_and_rise(fin_tcs):
    fl = _flag(fin_tcs, "PROMOTER_PLEDGE", _pledge(0.12))
    assert fl.severity == "medium" and fl.category == COMPANY and fl.metric == pytest.approx(0.12)
    assert "12.0% of the promoter holding is pledged as of 2026-09-30" in fl.message
    assert "Shareholding pattern, Sep 2026" in fl.message
    assert _sev(fin_tcs, _pledge(0.30))["PROMOTER_PLEDGE"] == "high"
    assert _sev(fin_tcs, _pledge(0.12, 0.05))["PROMOTER_PLEDGE"] == "high"  # above 10% and rising
    assert _sev(fin_tcs, _pledge(0.12, 0.14))["PROMOTER_PLEDGE"] == "medium"  # above 10%, falling
    assert _sev(fin_tcs, _pledge(0.06, 0.02))["PROMOTER_PLEDGE"] == "medium"  # below 10% but rising
    assert "5.0% on 2026-06-30" in _flag(fin_tcs, "PROMOTER_PLEDGE", _pledge(0.12, 0.05)).message


def test_thresholds_come_from_config(fin_tcs):
    cfg = load_market_config()
    cfg["checks"]["company"]["pledge_medium"] = 0.03
    assert _sev(fin_tcs, _pledge(0.04), cfg)["PROMOTER_PLEDGE"] == "medium"
    cfg["checks"]["company"]["cash_conversion_min"] = 0.80  # TCS converts about 72%
    assert _sev(fin_tcs, cfg=cfg)["CASH_CONVERSION_WEAK"] == "high"


# ---------------------------------------------------------------------------------------------- two families
def test_category_on_every_flag(res_tata, res_reliance):
    for res in (res_tata, res_reliance):
        assert {f.category for f in model_flags(res.flags)} == {"model"}
        assert {f.category for f in company_flags(res.flags)} == {"company"}
        assert {f.code for f in company_flags(res.flags)} <= set(COMPANY_CODES)
        assert not {f.code for f in model_flags(res.flags)} & set(COMPANY_CODES)
    d = company_flags(res_tata.flags)[0].to_dict()
    assert d["category"] == "company" and d["category_title"] == "Company quality and governance flags"
    assert d["code"] == "CASH_CONVERSION_WEAK" and d["title"] == "Weak cash conversion" and d["severity"] == "medium"
    m = model_flags(res_tata.flags)[0].to_dict()
    assert m["category"] == "model" and {"code", "severity", "message", "metric", "title"} <= set(m)
    assert Flag("TV_SHARE_HIGH", "high", "x").category == "model"  # existing callers keep working


def test_summary_and_pack_tell_the_families_apart(built_tata):
    s = json.loads(Path(built_tata.summary_path).read_text(encoding="utf-8"))
    assert s["flags_by_category"]["company"] == ["CASH_CONVERSION_WEAK"]
    assert "DCF_RELATIVE_DIVERGENCE" in s["flags_by_category"]["model"]
    assert {f["code"]: f["category"] for f in s["flags"]}["CASH_CONVERSION_WEAK"] == "company"
    assert "CASH_CONVERSION_WEAK" not in s["high_flags_unanswered"]  # medium: no answer required
    pack = json.loads(Path(built_tata.pack_path).read_text(encoding="utf-8"))
    assert pack["flag_categories"]["company_flags"] == ["CASH_CONVERSION_WEAK"]
    assert all("category" in f for f in pack["all_flags"] + pack["flags_to_answer"])
    assert [f["code"] for f in pack["flags_to_answer"]] == [f.code for f in high_flags(built_tata.flags)]


def test_high_company_flag_must_be_answered(res_tcs):
    """A high company flag goes into flags_to_answer and the narrative must answer it, like a high model flag."""
    from equity_agent.checks import run_checks
    from equity_agent.narrative import validate_narrative
    from equity_agent.research_pack import build_research_pack

    res = copy.copy(res_tcs)
    res.flags = run_checks(res.fin, res.drivers, res.valuation, res.market, res.cfg, analyst=_pledge(0.30))
    hi = [f.code for f in high_flags(res.flags)]
    assert "PROMOTER_PLEDGE" in hi
    pack = build_research_pack(res)
    answer = {f["code"]: f for f in pack["flags_to_answer"]}
    assert answer["PROMOTER_PLEDGE"]["category"] == "company"
    assert pack["summary"]["high_flags_unanswered"] == hi
    errs, _ = validate_narrative({"symbol": "TCS"}, {}, hi, "TCS")
    assert any("flag_responses.PROMOTER_PLEDGE is required" in e for e in errs)


def test_model_numbers_do_not_move(res_tcs):
    """The company flags are additions: with a pledge on record the valuation is the same object's numbers."""
    from equity_agent.checks import run_checks

    v = res_tcs.valuation
    before = (v.target_price, v.rating, v.dcf_value)
    run_checks(res_tcs.fin, res_tcs.drivers, v, res_tcs.market, res_tcs.cfg, analyst=_pledge(0.30))
    assert (v.target_price, v.rating, v.dcf_value) == before


# ---------------------------------------------------------------------------------------------- workbook and PDF
def _col_a(ws):
    return {ws.cell(r, 1).value: r for r in range(1, ws.max_row + 1) if isinstance(ws.cell(r, 1).value, str)}


def test_checks_sheet_lists_company_flags_in_their_own_block(built_tata):
    wb = openpyxl.load_workbook(built_tata.xlsx_path)
    ws = wb[S_CHK]
    rows = _col_a(ws)
    model_row, co_row = rows["Model credibility flags (at build)"], rows["Company quality and governance flags (at build)"]
    assert rows["MODEL CHECKS"] < model_row < co_row
    r = rows["Weak cash conversion"]
    assert r > co_row and ws.cell(r, 2).value == "MEDIUM" and ws.cell(r, 3).value == "CASH_CONVERSION_WEAK"
    assert ws.cell(r, 4).value == "note" and "3 of the last 5 years" in ws.cell(r, 5).value
    assert model_row < rows["DCF and multiples disagree"] < co_row
    assert ws.cell(co_row, 4).value == "no high flags"
    cover = wb["Cover Page"]
    labels = {cover.cell(rr, 2).value: cover.cell(rr, 3).value for rr in range(1, cover.max_row + 1)}
    assert labels["Company quality flags (Checks sheet)"] == f"='{S_CHK}'!$D${co_row}"
    assert "Company quality and governance flags" in labels and "Model credibility flags" in labels


def test_company_flags_stay_out_of_the_master_check(res_tcs):
    """An unanswered high company flag changes no formula on the Checks sheet above the flag blocks."""
    r = res_tcs
    extra = Flag("PROMOTER_PLEDGE", "high", "30.0% of the promoter holding is pledged.", 0.30, COMPANY)

    def sheet(flags, responses=None):
        wb = build_workbook(r.fin, r.drivers, r.forecast, r.valuation, r.palette, r.cfg, r.market, peers=r.peers,
                            flags=flags, snapshot=r.snapshot, flag_responses=responses)
        return wb[S_CHK]

    a, b = sheet(list(r.flags)), sheet(list(r.flags) + [extra])
    rows = _col_a(a)
    top = rows["Model credibility flags (at build)"]
    for row in range(1, top + 1):
        for col in range(1, 6):
            assert a.cell(row, col).value == b.cell(row, col).value
    master = a.cell(rows["MODEL CHECKS"], 4).value
    assert master.startswith("=") and master == b.cell(rows["MODEL CHECKS"], 4).value and rows["MODEL CHECKS"] < top
    rb = _col_a(b)
    co = rb["Company quality and governance flags (at build)"]
    assert b.cell(co, 4).value == "1 high, 1 awaiting response"
    assert b.cell(rb["Promoter shares pledged"], 4).value == "awaiting response"
    c = sheet(list(r.flags) + [extra], {"PROMOTER_PLEDGE": "Checked."})
    rc = _col_a(c)
    assert c.cell(rc["Promoter shares pledged"], 4).value == "answered"
    assert c.cell(rc["Company quality and governance flags (at build)"], 4).value == "1 high, 0 awaiting response"
    # TCS raises no company flag at build (Montier C 4/6 in FY26: the inventory-days move is below the day floor)
    assert a.cell(_col_a(a)["Company quality and governance flags (at build)"] + 2, 1).value == "None."


def test_pdf_shows_the_company_block_apart(built_tata, built_tcs, built_asian):
    text = "".join(p.extract_text() for p in PdfReader(built_tata.pdf_path).pages)
    i, j = text.index("Model credibility checks"), text.index("Company quality and governance flags")
    assert i < j
    k = text.index("Weak cash conversion")
    assert k > j and text.index("DCF and multiples disagree", i) < j
    # TCS and ASIANPAINT raise no company flag (TCS Montier C 4/6: inventory days below the day floor)
    for built in (built_tcs, built_asian):
        other = "".join(p.extract_text() for p in PdfReader(built.pdf_path).pages)
        assert "Company quality and governance flags" not in other  # nothing raised: no empty block
        assert "Montier C-Score warns of earnings manipulation" not in other


def test_cli_end_to_end_high_company_flag(tmp_path, fixtures_dir):
    """End-to-end CLI flow for a HIGH company flag (PROMOTER_PLEDGE at 30% on TATATECH):
    (a) draft exits 0 and surfaces PROMOTER_PLEDGE (high, company) in research_pack.json and summary.json;
    (b) --render omitting PROMOTER_PLEDGE from flag_responses exits 6;
    (c) --render answering PROMOTER_PLEDGE exits 0 and writes the final PDF and Excel workbook with
        PROMOTER_PLEDGE recorded as answered in the company flags block."""
    from equity_agent import cli

    agent_dir = Path(__file__).resolve().parent / "fixtures" / "agent"
    ai = json.loads((agent_dir / "TATATECH_analyst_inputs.json").read_text(encoding="utf-8"))
    ai["promoter_pledge"] = {"pledged_share": 0.30, "as_of": "2026-09-30", "source": SRC}
    ai_path = tmp_path / "TATATECH_analyst_inputs.json"
    ai_path.write_text(json.dumps(ai, indent=2), encoding="utf-8")

    base_args = ["--ticker", "TATATECH", "--offline", "--cache-dir", str(fixtures_dir), "--output-dir", str(tmp_path)]

    # (a) Draft run
    assert cli.main([*base_args, "--no-pdf"]) == 0
    pack = json.loads((tmp_path / "TATATECH_research_pack.json").read_text(encoding="utf-8"))
    by_code = {f["code"]: f for f in pack["flags_to_answer"]}
    assert "PROMOTER_PLEDGE" in by_code
    assert by_code["PROMOTER_PLEDGE"]["severity"] == "high"
    assert by_code["PROMOTER_PLEDGE"]["category"] == "company"
    draft_summary = json.loads((tmp_path / "TATATECH_summary.json").read_text(encoding="utf-8"))
    assert "PROMOTER_PLEDGE" in draft_summary["flags_by_category"]["company"]
    assert "PROMOTER_PLEDGE" in draft_summary["high_flags_unanswered"]

    # (b) --render without answering PROMOTER_PLEDGE in flag_responses -> exit 6
    nar_missing = json.loads((agent_dir / "TATATECH_narrative.json").read_text(encoding="utf-8"))
    nar_missing["flag_responses"].pop("PROMOTER_PLEDGE", None)
    nar_missing_path = tmp_path / "nar_missing.json"
    nar_missing_path.write_text(json.dumps(nar_missing, indent=2), encoding="utf-8")
    assert cli.main([*base_args, "--render", "--narrative", str(nar_missing_path), "--no-pdf"]) == 6
    err_summary = json.loads((tmp_path / "TATATECH_summary.json").read_text(encoding="utf-8"))
    assert err_summary["status"] == "error" and err_summary["exit_code"] == 6
    assert "PROMOTER_PLEDGE" in err_summary["message"]

    # (c) --render with PROMOTER_PLEDGE answered -> exit 0, final PDF + Excel with company flag answered
    nar_ok = copy.deepcopy(nar_missing)
    nar_ok["flag_responses"]["PROMOTER_PLEDGE"] = (
        "Promoter borrowing at the holding company is backed by listed group dividends [1]."
    )
    nar_ok_path = tmp_path / "TATATECH_narrative.json"
    nar_ok_path.write_text(json.dumps(nar_ok, indent=2), encoding="utf-8")
    assert cli.main([*base_args, "--render", "--narrative", str(nar_ok_path)]) == 0

    final_summary = json.loads((tmp_path / "TATATECH_summary.json").read_text(encoding="utf-8"))
    assert final_summary["status"] == "ok" and final_summary["report_stage"] == "final"
    assert final_summary["high_flags_unanswered"] == []
    assert "PROMOTER_PLEDGE" in final_summary["flags_by_category"]["company"]

    xlsx_path = tmp_path / "TATATECH_Financial_Model.xlsx"
    pdf_path = tmp_path / "TATATECH_Equity_Research_Report.pdf"
    assert xlsx_path.exists() and pdf_path.exists()

    ws = openpyxl.load_workbook(xlsx_path)[S_CHK]
    rows = _col_a(ws)
    co_row = rows["Company quality and governance flags (at build)"]
    pledge_row = rows["Promoter shares pledged"]
    assert pledge_row > co_row
    assert ws.cell(co_row, 4).value == "1 high, 0 awaiting response"
    assert ws.cell(pledge_row, 2).value == "HIGH"
    assert ws.cell(pledge_row, 3).value == "PROMOTER_PLEDGE"
    assert ws.cell(pledge_row, 4).value == "answered"

    pdf_text = "".join(p.extract_text() or "" for p in PdfReader(pdf_path).pages)
    co_idx = pdf_text.index("Company quality and governance flags")
    assert pdf_text.index("Promoter shares pledged", co_idx) > co_idx
    assert "Promoter borrowing at the holding company" in pdf_text
