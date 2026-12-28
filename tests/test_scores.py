"""Composite financial-health scores (equity_agent/scores.py): each score's latest year against a hand formula on the
fixtures, the zone boundaries, the Altman version per company, the n/a rules, the score flags and the config."""
import copy
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from equity_agent import ratios
from equity_agent.checks import COMPANY, HIGH, MEDIUM, run_checks, score_flags
from equity_agent.config import DEFAULTS, load_market_config
from equity_agent.scores import (ROW_LABELS, SHARED_KEYS, VARIANT_LABELS, ZONE_KEYS, HealthScores, altman_variant,
                                 altman_zone, beneish_zone, compute_scores, graham_zone, greenblatt_zone, montier_zone,
                                 ohlson_zone, piotroski_zone, row_labels, sloan_zone)
from equity_agent.valuation import pe_share_count

CFG = load_market_config()
SC = CFG["scores"]
MONTHS = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
approx = lambda x: pytest.approx(x, rel=1e-9, abs=1e-12)


def _scores(res, fin=None, md="same", cfg=None):
    return compute_scores(fin or res.fin, res.forecast, res.drivers, res.valuation,
                          res.market if md == "same" else md, cfg or res.cfg)


class Hand:
    """Hand formulas for year t from fin.lines (the score module is not used)."""

    def __init__(self, res):
        self.res, self.f, self.L = res, res.fin, res.fin.lines

    def v(self, k, t):
        return float(self.L[k][t])

    def tl(self, t):
        return self.v("total_assets", t) - self.v("total_equity", t) - self.v("minority_interest", t)

    def ca(self, t):
        return sum(self.v(k, t) for k in ("receivables", "inventory", "cash", "other_asset_items", "loans_advances"))

    def cl(self, t):
        return sum(self.v(k, t) for k in ("trade_payables", "st_borrowings", "other_liability_items",
                                          "advance_from_customers"))

    def mve(self, t):
        md = self.res.market
        prices = md.month_end_prices_unadj or md.month_end_prices
        lab = self.f.period_labels[t]
        return prices[f"{self.f.years[t]}-{MONTHS[lab[:3]]:02d}"] * pe_share_count(self.f, t)


# ------------------------------------------------------------------------------------------- (a) hand formulas
@pytest.mark.parametrize("name, variant", [("asian", "z"), ("tcs", "z2")])
def test_latest_year_equals_the_hand_formula(name, variant, request):
    res = request.getfixturevalue(f"res_{name}")
    h, H, f = res.scores, Hand(res), res.fin
    s = h.series
    t, p = f.n - 1, f.n - 2
    v = H.v
    ta, tl, ca, cl = v("total_assets", t), H.tl(t), H.ca(t), H.cl(t)
    pat, cfo, dep, sales = v("net_profit", t), v("cfo", t), v("depreciation", t), v("sales", t)
    assert h.variant == variant and h.variant_label == VARIANT_LABELS[variant] and h.variant_reason
    assert s["tl"][t] == approx(tl) and s["ca"][t] == approx(ca) and s["cl"][t] == approx(cl)

    # Altman
    x1, x2, x3 = (ca - cl) / ta, v("reserves", t) / ta, (v("pbt", t) + v("interest", t)) / ta
    for k, x in (("alt_x1", x1), ("alt_x2", x2), ("alt_x3", x3)):
        assert s[k][t] == approx(x)
    if variant == "z":
        x4, x5 = H.mve(t) / tl, sales / ta
        assert s["alt_x4"][t] == approx(x4) and s["alt_x5"][t] == approx(x5)
        z = 1.2 * x1 + 1.4 * x2 + 3.3 * x3 + 0.6 * x4 + 1.0 * x5
    else:
        x4 = v("total_equity", t) / tl
        assert s["alt_x4"][t] == approx(x4) and "alt_x5" not in s
        z = 6.56 * x1 + 3.26 * x2 + 6.72 * x3 + 1.05 * x4
    assert s["alt_z"][t] == approx(z)

    # Piotroski
    ann, ext = ratios.annual(res), ratios.extended(res)
    tests = [pat > 0, cfo > 0, ann["roa"][t] > ann["roa"][p], cfo > pat,
             v("borrowings", t) / ta <= v("borrowings", p) / v("total_assets", p),
             ca / cl > H.ca(p) / H.cl(p), v("proceeds_from_shares", t) <= 0,
             ann["gross_margin"][t] > ann["gross_margin"][p], ext["asset_turnover"][t] > ext["asset_turnover"][p]]
    for j, ok in enumerate(tests, 1):
        assert s[f"pio_t{j}"][t] == (1.0 if ok else 0.0)
    assert s["pio_f"][t] == sum(tests)

    # Beneish
    sp = v("sales", p)
    gm_t, gm_p = v("gross_profit", t) / sales, v("gross_profit", p) / sp
    soft = lambda k: (v("other_asset_items", k) + v("loans_advances", k)) / v("total_assets", k)
    rate = lambda k: v("depreciation", k) / (v("depreciation", k) + v("fixed_assets", k))
    lev = lambda k: (v("borrowings", k) + v("trade_payables", k) + v("other_liability_items", k)
                     + v("advance_from_customers", k)) / v("total_assets", k)
    b = {"dsri": (v("receivables", t) / sales) / (v("receivables", p) / sp), "gmi": gm_p / gm_t,
         "aqi": soft(t) / soft(p), "sgi": sales / sp, "depi": rate(p) / rate(t),
         "sgai": (v("opex", t) / sales) / (v("opex", p) / sp), "lvgi": lev(t) / lev(p), "tata": (pat - cfo) / ta}
    for k, x in b.items():
        assert s[f"ben_{k}"][t] == approx(x)
    m = (-4.84 + 0.920 * b["dsri"] + 0.528 * b["gmi"] + 0.404 * b["aqi"] + 0.892 * b["sgi"] + 0.115 * b["depi"]
         - 0.172 * b["sgai"] + 4.679 * b["tata"] - 0.327 * b["lvgi"])
    assert s["ben_m"][t] == approx(m)

    # Ohlson
    oh = SC["ohlson"]
    pp = v("net_profit", p)
    o_parts = {"size": math.log(ta * 10 / oh["usd_inr"] / (oh["price_level_index"] / 100)), "tlta": tl / ta,
               "wcta": (ca - cl) / ta, "clca": cl / ca, "oeneg": float(tl > ta), "nita": pat / ta,
               "futl": (pat + dep) / tl, "intwo": float(pat < 0 and pp < 0), "chin": (pat - pp) / (abs(pat) + abs(pp))}
    for k, x in o_parts.items():
        assert s[f"ohl_{k}"][t] == approx(x)
    o = (-1.32 - 0.407 * o_parts["size"] + 6.03 * o_parts["tlta"] - 1.43 * o_parts["wcta"] + 0.0757 * o_parts["clca"]
         - 1.72 * o_parts["oeneg"] - 2.37 * o_parts["nita"] - 1.83 * o_parts["futl"] + 0.285 * o_parts["intwo"]
         - 0.521 * o_parts["chin"])
    assert s["ohl_o"][t] == approx(o) and s["ohl_p"][t] == approx(math.exp(o) / (1 + math.exp(o)))

    # Sloan
    acc = ((ca - v("cash", t)) - (H.ca(p) - v("cash", p))) - ((cl - v("st_borrowings", t))
                                                            - (H.cl(p) - v("st_borrowings", p))) - dep
    assert s["slo_accruals"][t] == approx(acc)
    assert s["slo_ratio"][t] == approx(acc / ((ta + v("total_assets", p)) / 2))

    # Montier
    gb, floor = f.gross_block, SC["montier"]["min_rise_days"]  # C2-C4: a rise of at least the day floor
    mt = [pat - cfo > pp - v("cfo", p), ann["dso"][t] - ann["dso"][p] >= floor,
          ann["dio"][t] - ann["dio"][p] >= floor,
          v("other_asset_items", t) / sales * 365 - v("other_asset_items", p) / sp * 365 >= floor,
          dep / gb[t] < v("depreciation", p) / gb[p], ta / v("total_assets", p) - 1 > 0.10]
    for j, ok in enumerate(mt, 1):
        assert s[f"mon_t{j}"][t] == (1.0 if ok else 0.0)
    assert s["mon_c"][t] == sum(mt)

    # Graham number and Magic Formula
    eps, bvps = ext["eps"][t], ext["bvps"][t]
    gn = math.sqrt(22.5 * eps * bvps)
    assert s["gra_number"][t] == approx(gn) and s["gra_price_ratio"][t] == approx(f.price / gn)
    ebit = v("ebitda", t) - dep
    assert s["grb_ebit"][t] == approx(ebit)
    assert s["grb_roc"][t] == approx(ebit / ext["invested_capital"][t])
    assert s["grb_ey"][t] == approx(ratios.multiples(res, f.price)["earnings_yield"][t])

    # zones follow the values
    assert h.latest("alt_zone") == altman_zone(z, variant, SC["altman"])
    assert h.latest("pio_zone") == piotroski_zone(sum(tests), SC["piotroski"])
    assert h.latest("ben_zone") == beneish_zone(m, SC["beneish"])
    assert set(h.zones) == set(ZONE_KEYS)


def test_every_industrial_result_carries_scores(res_tata, res_asian, res_tcs):
    for res in (res_tata, res_asian, res_tcs):
        h = res.scores
        assert isinstance(h, HealthScores) and h.labels == res.fin.year_labels
        assert h.years_shown == res.fin.year_labels[-SC["scorecard_years"]:]
        assert set(h.row_labels) == set(h.series) | set(h.zones)
        d = h.to_dict()
        assert d["variant"] == h.variant and d["series"]["alt_z"] == h.series["alt_z"]


def test_row_labels_are_short_and_unique():
    for variant in ("z", "z2"):
        lab = row_labels(variant)
        assert all(len(x) <= 60 for x in lab.values())
        assert len(set(lab.values())) == len(lab)
    assert "alt_x5" in row_labels("z") and "alt_x5" not in row_labels("z2")
    assert set(ZONE_KEYS) <= set(ROW_LABELS) and set(SHARED_KEYS) <= set(ROW_LABELS)


# ------------------------------------------------------------------------------------------- (b) zone boundaries
def test_zone_boundaries():
    a = SC["altman"]
    assert [altman_zone(x, "z", a) for x in (3.0, 2.99, 1.81, 1.80)] == ["Safe", "Grey", "Grey", "Distress"]
    assert [altman_zone(x, "z2", a) for x in (2.61, 2.60, 1.10, 1.09)] == ["Safe", "Grey", "Grey", "Distress"]
    assert [piotroski_zone(x, SC["piotroski"]) for x in (9, 8, 7, 3, 2, 0)] == \
        ["Strong", "Strong", "Neutral", "Neutral", "Weak", "Weak"]
    assert [beneish_zone(x, SC["beneish"]) for x in (-1.77, -1.78, -2.21, -2.22)] == \
        ["Likely manipulator", "Grey", "Grey", "Unlikely manipulator"]
    assert [ohlson_zone(x, SC["ohlson"]) for x in (0.037, 0.038, 0.49, 0.5)] == ["Low", "Elevated", "Elevated", "High"]
    assert [sloan_zone(x, SC["sloan"]) for x in (0.10, -0.10, 0.11, -0.11, 0.25, 0.26, -0.26)] == \
        ["Safe", "Safe", "Warning", "Cash-backed", "Warning", "Danger", "Cash-backed"]
    assert [montier_zone(x, SC["montier"]) for x in (2, 3, 4, 5, 6)] == ["Low", "Moderate", "Moderate", "High", "High"]
    assert [graham_zone(x) for x in (0.99, 1.0)] == ["Below Graham number", "Above Graham number"]
    assert greenblatt_zone(0.08, 0.0722) == "EY above 10Y G-sec" and greenblatt_zone(0.0722, 0.0722) == \
        "EY below 10Y G-sec"
    assert greenblatt_zone(0.08, None) is None
    assert all(fn(None, *args) is None for fn, args in ((altman_zone, ("z", a)), (piotroski_zone, (SC["piotroski"],)),
                                                         (beneish_zone, (SC["beneish"],)), (graham_zone, ())))


# ------------------------------------------------------------------------------------------- (c) Altman version
@pytest.mark.parametrize("sector, industry, basis, variant", [
    ("Fast Moving Consumer Goods", "Paints", "goods", "z"),
    ("Construction Materials", "Cement & Cement Products", "services", "z"),
    ("Metals & Mining", "Aluminium", "services", "z"),
    ("Capital Goods", "Electrical Equipment", "goods", "z"),
    ("Construction", "Civil Construction", "goods", "z2"),
    ("Information Technology", "Computers - Software & Consulting", "services", "z2"),
    ("Textiles", "Other Textile Products", "goods", "z"),
    ("Consumer Services", "Diversified Retailing", "goods", "z2"),
    ("Chemicals", "Specialty Chemicals", "services", "z2"),
])
def test_altman_variant(sector, industry, basis, variant):
    v, reason = altman_variant(SimpleNamespace(sector=sector, industry=industry, cost_basis=basis))
    assert v == variant and industry in reason
    assert reason.endswith("non-manufacturer" if variant == "z2" else ": manufacturer")


# ------------------------------------------------------------------------------------------- (d) n/a rules
def test_montier_needs_a_gross_block(res_asian):
    fin = copy.copy(res_asian.fin)
    fin.gross_block = None
    h = _scores(res_asian, fin=fin)
    assert set(h.series["mon_t5"]) == {None} and set(h.series["mon_c"]) == {None} and set(h.zones["mon_zone"]) == {None}
    assert h.series["pio_f"][-1] is not None


def test_original_z_needs_a_year_end_price(res_asian):
    md = SimpleNamespace(month_end_prices_unadj={}, month_end_prices={})
    h = _scores(res_asian, md=md)
    assert set(h.series["alt_x4"]) == {None} and set(h.series["alt_z"]) == {None}
    assert h.series["alt_x1"][-1] is not None
    assert set(_scores(res_asian, md=None).series["alt_z"]) == {None}


def test_ohlson_needs_the_market_inputs(res_tcs):
    cfg = copy.deepcopy(res_tcs.cfg)
    del cfg["scores"]["ohlson"]["usd_inr"]
    h = _scores(res_tcs, cfg=cfg)
    assert set(h.series["ohl_o"]) == {None} and set(h.series["ohl_p"]) == {None} and set(h.zones["ohl_zone"]) == {None}
    assert h.series["ohl_tlta"][-1] is not None
    assert "usd_inr" not in DEFAULTS["scores"]["ohlson"] and "price_level_index" not in DEFAULTS["scores"]["ohlson"]


def test_first_year_is_na_and_piotroski_second(res_tcs):
    h = res_tcs.scores
    for k, vals in h.series.items():
        if k not in SHARED_KEYS:
            assert vals[0] is None, k
    assert all(z[0] is None for z in h.zones.values())
    assert h.series["pio_f"][1] is None and h.series["pio_f"][-1] is not None


def test_cash_flow_components_na_without_a_cash_flow_statement(res_tcs):
    fin = copy.deepcopy(res_tcs.fin)
    for k in ("cfo", "cfi", "cff"):
        fin.lines[k][-1] = 0.0
    s = _scores(res_tcs, fin=fin).series
    assert s["cf_reported"][-1] == 0.0
    for k in ("pio_t2", "pio_t4", "pio_t7", "ben_tata", "mon_t1", "pio_f", "ben_m", "mon_c"):
        assert s[k][-1] is None, k
    assert s["alt_z"][-1] is not None


# ------------------------------------------------------------------------------------------- (e) score flags
def _hs(variant="z", **series):
    return HealthScores(labels=["FY24A", "FY25A", "FY26A"], variant=variant, variant_reason="test reason",
                        variant_label=VARIANT_LABELS[variant], series=series, zones={})


def _sev(h):
    return {f.code: f.severity for f in score_flags(h, CFG)}


def test_score_flags_medium_then_high_when_persistent():
    assert _sev(_hs(alt_z=[3.0, 1.5, 1.2])) == {"ALTMAN_DISTRESS": HIGH}
    assert _sev(_hs(alt_z=[1.0, 2.5, 1.2])) == {"ALTMAN_DISTRESS": MEDIUM}
    assert _sev(_hs("z2", alt_z=[1.0, 1.5, 1.2])) == {}  # Z'' distress is below 1.10
    assert _sev(_hs(alt_z=[1.0, 1.0, None])) == {}  # latest year n/a: nothing
    assert _sev(_hs(ben_m=[None, -1.5, -1.7])) == {"BENEISH_MANIPULATION": HIGH}
    assert _sev(_hs(ben_m=[None, None, -1.7])) == {"BENEISH_MANIPULATION": MEDIUM}
    assert _sev(_hs(ohl_p=[0.1, 0.6, 0.5])) == {"OHLSON_DISTRESS": HIGH}
    assert _sev(_hs(ohl_p=[0.1, 0.2, 0.5])) == {"OHLSON_DISTRESS": MEDIUM}
    assert _sev(_hs(mon_c=[1.0, 5.0, 6.0])) == {"MONTIER_CSCORE_HIGH": HIGH}
    assert _sev(_hs(mon_c=[1.0, 4.0, 5.0])) == {"MONTIER_CSCORE_HIGH": MEDIUM}
    assert _sev(_hs(pio_f=[None, 1.0, 2.0])) == {"PIOTROSKI_WEAK": MEDIUM}  # never high
    assert _sev(_hs(pio_f=[None, 1.0, 3.0])) == {}


def test_accruals_flag():
    assert _sev(_hs(slo_ratio=[None, 0.05, 0.30])) == {"ACCRUALS_HIGH": HIGH}  # above the danger cut-off
    assert _sev(_hs(slo_ratio=[None, 0.12, 0.15])) == {"ACCRUALS_HIGH": HIGH}  # above +10% two years running
    assert _sev(_hs(slo_ratio=[None, 0.05, 0.15])) == {"ACCRUALS_HIGH": MEDIUM}
    assert _sev(_hs(slo_ratio=[None, 0.05, -0.30])) == {}  # negative accruals: cash ahead of profit


def test_sloan_zone_agrees_with_the_flag():
    """Warning / Danger exactly when ACCRUALS_HIGH fires (medium / high on the latest year); never on the negative
    side, which is Cash-backed."""
    for x in (-0.40, -0.26, -0.11, -0.10, 0.0, 0.10, 0.11, 0.25, 0.26):
        zone = sloan_zone(x, SC["sloan"])
        sev = _sev(_hs(slo_ratio=[None, 0.0, x])).get("ACCRUALS_HIGH")
        assert (zone in ("Warning", "Danger")) == (sev is not None), x
        assert (zone == "Danger") == (sev == HIGH), x
        assert (zone == "Cash-backed") == (x < -SC["sloan"]["safe_abs"]), x


def test_sloan_commentary_matches_the_zone(res_reliance):
    """RELIANCE FY24 is -10.3%: Cash-backed in the zone row, 'backed by cash' in the commentary, no flag."""
    from equity_agent.report.sections.scorecard import score_commentary

    h = copy.deepcopy(res_reliance.scores)
    i = h.labels.index("FY24A")
    assert h.series["slo_ratio"][i] < -SC["sloan"]["safe_abs"] and h.zones["slo_zone"][i] == "Cash-backed"
    for k in h.series:  # end the history at FY24
        h.series[k] = h.series[k][:i + 1]
    for k in h.zones:
        h.zones[k] = h.zones[k][:i + 1]
    h.labels = h.labels[:i + 1]
    line = next(x for x in score_commentary(h, res_reliance.cfg) if "Sloan" in x)
    assert "Cash-backed" in line and "profit is backed by cash" in line and "Danger" not in line
    assert "ACCRUALS_HIGH" not in {f.code for f in score_flags(h, res_reliance.cfg)}


def test_montier_materiality_floor(res_tcs):
    """TCS FY26: inventory days 0.05 -> 0.07 is below the 1-day floor, so C3 is not a warning and the C-Score is
    4/6 (Moderate) with no MONTIER_CSCORE_HIGH; with a floor below the move the binary test counts it again."""
    h, n = res_tcs.scores, res_tcs.fin.n
    dio = ratios.annual(res_tcs)["dio"][:n]
    assert 0 < dio[-1] - dio[-2] < SC["montier"]["min_rise_days"] and dio[-2] < 1
    assert h.latest("mon_t3") == 0.0 and h.latest("mon_t2") == 1.0  # DSO rose by about 8 days: still a warning
    assert h.latest("mon_c") == 4.0 and h.latest("mon_zone") == "Moderate"
    assert "MONTIER_CSCORE_HIGH" not in {f.code for f in res_tcs.flags}
    cfg = copy.deepcopy(res_tcs.cfg)
    cfg["scores"]["montier"]["min_rise_days"] = 0.01
    lo = _scores(res_tcs, cfg=cfg)
    assert lo.latest("mon_t3") == 1.0 and lo.latest("mon_c") == 5.0
    assert "MONTIER_CSCORE_HIGH" in {f.code for f in score_flags(lo, cfg)}


def test_score_flag_message_and_category():
    f = score_flags(_hs(alt_z=[3.0, 1.5, 1.2]), CFG)[0]
    assert f.category == COMPANY and f.metric == 1.2
    assert "1.50 in FY25" in f.message and "1.20 in FY26" in f.message and "1.81" in f.message
    assert VARIANT_LABELS["z"] in f.message and "test reason" in f.message and "Check" in f.message


def test_run_checks_appends_the_score_flags(res_tcs):
    r = res_tcs
    base = run_checks(r.fin, r.drivers, r.valuation, r.market, r.cfg)
    both = run_checks(r.fin, r.drivers, r.valuation, r.market, r.cfg, scores=r.scores)
    assert [f.code for f in both] == [f.code for f in base] + [f.code for f in score_flags(r.scores, r.cfg)]


# ------------------------------------------------------------------------------------------- (f) config
def test_score_config_has_sources():
    raw = json.loads((Path(__file__).resolve().parents[1] / "config" / "market.json").read_text(encoding="utf-8"))
    sc = raw["scores"]
    assert len(sc["method"]) > 40 and sc["scorecard_years"] == 5
    for block in ("altman", "piotroski", "beneish", "ohlson", "sloan", "montier"):
        assert len(sc[block]["source"]) > 40, block
        for k, val in sc[block].items():
            if k.endswith("_source"):
                assert len(val) > 40, k
    assert sc["ohlson"]["usd_inr"] > 0 and sc["ohlson"]["price_level_index"] > 0
    co = raw["checks"]["company"]
    assert co["score_flag_years"] == 2 and len(co["score_flags_source"]) > 40
    for block, cut in DEFAULTS["scores"].items():  # DEFAULTS carry the same cut-offs
        if isinstance(cut, dict):
            assert {k: v for k, v in sc[block].items() if k in cut} == cut
    assert sc["montier"]["min_rise_days"] == 1.0 and len(sc["montier"]["min_rise_days_source"]) > 40


# ------------------------------------------------------------------------------------------- (g) exports
def test_scores_in_the_summary_and_research_pack(res_tcs):
    """summary.json and research_pack.json carry every score and component by year (res.scores.to_dict(), rounded
    to 6 decimals) with the Scores sheet labels, so a host agent can see what drives a score flag."""
    from equity_agent.pipeline import summary_dict
    from equity_agent.research_pack import build_research_pack

    h = res_tcs.scores
    summ = summary_dict(res_tcs)["scores"]
    assert summ["variant"] == h.variant and summ["labels"] == h.labels and summ["zones"] == h.zones
    assert set(summ["series"]) == set(h.series) and summ["row_labels"] == h.row_labels
    for k, vals in h.series.items():
        assert summ["series"][k] == [None if x is None else pytest.approx(x, abs=1e-6) for x in vals], k
    json.dumps(summ)  # plain JSON
    pack = build_research_pack(res_tcs)
    assert pack["scores"]["series"]["mon_t3"] == summ["series"]["mon_t3"]
    assert pack["scores"]["zones"]["mon_zone"][-1] == "Moderate"
    assert set(pack["scores"]["series"]) == set(h.series)
