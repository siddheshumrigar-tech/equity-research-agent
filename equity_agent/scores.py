"""The single definition of the composite financial-health scores, built on the ratio definitions of ``ratios.py``.

Industrial companies only (the lender pipeline has no scores). Every score is a series over the reported years, with
every component as its own series (the Scores sheet of the workbook writes each one as a live formula and
``tests/test_scores_sheet.py`` checks the two agree). Coefficients are module constants; zone cut-offs come from
config ``scores`` (``config/market.json``), with their published sources.

* Altman Z (1968, manufacturers) or Z'' (1995, non-manufacturers and emerging markets), chosen per company by
  ``altman_variant``: X1 = working capital / TA, X2 = reserves (retained-earnings proxy) / TA, X3 = (PBT +
  interest) / TA, X4 = market value of equity (fiscal-year-end price x that year's shares) / TL for Z, book equity /
  TL for Z'', X5 = revenue / TA (Z only).
* Piotroski F (2000): nine binary tests (1 = pass) on profit, cash flow, ROA, leverage, liquidity, equity issued,
  gross margin and asset turnover.
* Beneish M (1999), 8 variables: DSRI, GMI, AQI (soft assets = other asset items + loans & advances), SGI, DEPI (on
  the net block), SGAI (SG&A proxy = operating expenses), LVGI, TATA.
* Ohlson O (1980): nine components; probability = exp(O) / (1 + exp(O)); size in US$ million at config
  ``scores.ohlson.usd_inr``, deflated by the US GDP price-level index (1968 = 100, ``price_level_index``).
* Sloan accruals ratio (1996, balance sheet): [change in (CA - cash) - change in (CL - short-term borrowings) -
  depreciation] / average TA. Zones on the sign: Safe within +/- ``safe_abs``, Warning above +``safe_abs``, Danger
  above +``danger_abs`` (positive accruals: profit ahead of cash), Cash-backed below -``safe_abs`` (negative
  accruals are not a warning), so the zone agrees with the one-sided ``ACCRUALS_HIGH`` flag.
* Montier C (2008): six binary warning signs (1 = warning). Materiality on C2-C4: receivable days, inventory days
  and other asset items / revenue (as days of revenue, x 365) count as a warning only when they rose by at least
  config ``scores.montier.min_rise_days`` (1 day), so an immaterial base or move (TCS inventory 0.05 -> 0.07 days)
  is not a warning.
* Graham number = sqrt(22.5 x EPS x BVPS); price / Graham number at the current price.
* Greenblatt Magic Formula: earnings yield = operating EBIT / EV at the current price (``ratios.multiples``),
  return on capital = operating EBIT / year-end operating invested capital.

Proxies: total liabilities (TL) = total assets (TA) - equity - minority interest; current assets / liabilities (CA,
CL) = the Balance Sheet approximations of the workbook. n/a (``None``): a component whose input is missing or whose
denominator is not positive; a score with any n/a component; every score in the first reported year (and the
second for Piotroski, which needs the change in ROA); cash-flow-based components in a year without a reported cash
flow statement (CFO, CFI and CFF all 0); Montier test 5 without a gross block; the original Z's X4 without a
year-end price; Ohlson without the two market inputs.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Dict, List, Optional, Tuple

from . import ratios
from .config import with_defaults

Series = List[Optional[float]]

ALTMAN_Z = (1.2, 1.4, 3.3, 0.6, 1.0)  # X1..X5, Altman (1968)
ALTMAN_Z2 = (6.56, 3.26, 6.72, 1.05)  # X1..X4, Altman (1995)
BENEISH = {"const": -4.84, "dsri": 0.920, "gmi": 0.528, "aqi": 0.404, "sgi": 0.892, "depi": 0.115, "sgai": -0.172,
           "tata": 4.679, "lvgi": -0.327}
OHLSON = {"const": -1.32, "size": -0.407, "tlta": 6.03, "wcta": -1.43, "clca": 0.0757, "oeneg": -1.72, "nita": -2.37,
          "futl": -1.83, "intwo": 0.285, "chin": -0.521}
GRAHAM_MULTIPLE = 22.5  # P/E 15 x P/B 1.5
MONTIER_ASSET_GROWTH = 0.10  # test 6: total assets grew more than 10%

# Template "generic": a sector or industry containing one of these is not treated as a manufacturer
NON_MANUFACTURING_KEYWORDS = ("retail", "trading", "distribut", "hospital", "healthcare services", "diagnostic",
                              "telecom", "media", "entertainment", "hotel", "restaurant", "airline", "aviation",
                              "logistic", "shipping", "port", "courier", "real estate", "construction",
                              "power generation", "utilit", "e-commerce", "internet", "software", "services",
                              "education", "insurance", "finance")
MANUFACTURING_TEMPLATES = ("autos", "consumer", "pharma", "cement", "metals", "capital_goods")

VARIANT_LABELS = {"z": "Altman Z-Score (original, manufacturers)",
                  "z2": "Altman Z''-Score (non-manufacturers and emerging markets)"}

SHARED_KEYS = ("ta", "tl", "ca", "cl", "wc", "cf_reported", "ye_price", "ye_shares", "mve", "soft_assets")

# Excel row labels (Scores sheet); the Z'' labels of alt_x4 / alt_z are in Z2_LABELS (see row_labels)
ROW_LABELS: Dict[str, str] = {
    "ta": "Total assets (₹ Cr, Balance Sheet)",
    "tl": "Total liabilities = total assets - equity - minority (₹ Cr)",
    "ca": "Current assets (approx., Balance Sheet, ₹ Cr)",
    "cl": "Current liabilities (approx., Balance Sheet, ₹ Cr)",
    "wc": "Working capital = current assets - current liabilities",
    "cf_reported": "Cash flow statement reported (1 = yes)",
    "ye_price": "Fiscal-year-end share price (₹, month-end traded)",
    "ye_shares": "Share count for the year (Cr, P/E history rule)",
    "mve": "Market value of equity = year-end price x shares (₹ Cr)",
    "soft_assets": "Soft assets = other asset items + loans & advances (₹ Cr)",
    "alt_x1": "X1 = working capital / total assets",
    "alt_x2": "X2 = reserves (retained-earnings proxy) / total assets",
    "alt_x3": "X3 = (PBT + interest) / total assets",
    "alt_x4": "X4 = market value of equity / total liabilities",
    "alt_x5": "X5 = revenue / total assets",
    "alt_z": "Altman Z = 1.2X1 + 1.4X2 + 3.3X3 + 0.6X4 + 1.0X5",
    "alt_zone": "Altman zone (Safe / Grey / Distress)",
    "pio_t1": "F1 Net profit positive (1 = pass)",
    "pio_t2": "F2 Cash from operations positive",
    "pio_t3": "F3 ROA higher than the year before",
    "pio_t4": "F4 Cash from operations above net profit",
    "pio_t5": "F5 Borrowings / total assets did not rise",
    "pio_t6": "F6 Current ratio (approx.) rose",
    "pio_t7": "F7 No equity issued (proceeds from shares <= 0)",
    "pio_t8": "F8 Gross margin rose",
    "pio_t9": "F9 Asset turnover rose",
    "pio_f": "Piotroski F-Score (0-9)",
    "pio_zone": "Piotroski zone (Strong / Neutral / Weak)",
    "ben_dsri": "DSRI days' sales in receivables index",
    "ben_gmi": "GMI gross margin index (prior / current)",
    "ben_aqi": "AQI asset quality index (soft assets / total assets)",
    "ben_sgi": "SGI sales growth index",
    "ben_depi": "DEPI depreciation index (dep / (dep + net block))",
    "ben_sgai": "SGAI SG&A index (proxy: operating expenses / revenue)",
    "ben_lvgi": "LVGI leverage index (debt + payables + other liab. / TA)",
    "ben_tata": "TATA total accruals = (PAT - CFO) / total assets",
    "ben_m": "Beneish M-Score (8 variables)",
    "ben_zone": "Beneish zone (Likely / Grey / Unlikely manipulator)",
    "ohl_size": "SIZE = ln(total assets US$ mn / (price-level index / 100))",
    "ohl_tlta": "TLTA = total liabilities / total assets",
    "ohl_wcta": "WCTA = working capital / total assets",
    "ohl_clca": "CLCA = current liabilities / current assets",
    "ohl_oeneg": "OENEG = 1 if total liabilities exceed total assets",
    "ohl_nita": "NITA = net profit / total assets",
    "ohl_futl": "FUTL = (net profit + depreciation) / total liabilities",
    "ohl_intwo": "INTWO = 1 if a net loss in this and the prior year",
    "ohl_chin": "CHIN = change in net profit / (|NP t| + |NP t-1|)",
    "ohl_o": "Ohlson O-Score",
    "ohl_p": "Ohlson probability of bankruptcy = exp(O) / (1 + exp(O))",
    "ohl_zone": "Ohlson zone (Low / Elevated / High)",
    "slo_accruals": "Accruals = chg (CA - cash) - chg (CL - ST debt) - dep",
    "slo_ratio": "Sloan accruals ratio (accruals / average total assets)",
    "slo_zone": "Sloan zone (Safe / Warning / Danger / Cash-backed)",
    "mon_t1": "C1 Net profit less CFO rose (1 = warning)",
    "mon_t2": "C2 Receivable days rose (day floor)",
    "mon_t3": "C3 Inventory days rose (day floor)",
    "mon_t4": "C4 Other asset items / revenue rose (day floor)",
    "mon_t5": "C5 Depreciation / gross block fell",
    "mon_t6": "C6 Total assets grew more than 10%",
    "mon_c": "Montier C-Score (0-6)",
    "mon_zone": "Montier zone (Low / Moderate / High)",
    "gra_eps": "EPS (₹, Ratios)",
    "gra_bvps": "Book value per share (₹, Ratios)",
    "gra_number": "Graham number = sqrt(22.5 x EPS x BVPS) (₹)",
    "gra_price_ratio": "Current price / Graham number (x)",
    "gra_zone": "Graham zone (below / above the Graham number)",
    "grb_ebit": "Operating EBIT = EBITDA - depreciation (₹ Cr)",
    "grb_ic": "Operating invested capital, year-end (₹ Cr)",
    "grb_roc": "Magic Formula return on capital = EBIT / invested capital",
    "grb_ey": "Magic Formula earnings yield = EBIT / EV at CMP",
    "grb_zone": "Magic Formula zone (earnings yield vs 10Y G-sec)",
}
Z2_LABELS = {"alt_x4": "X4 = shareholders' equity (book) / total liabilities",
             "alt_z": "Altman Z'' = 6.56X1 + 3.26X2 + 6.72X3 + 1.05X4"}
ZONE_KEYS = ("alt_zone", "pio_zone", "ben_zone", "ohl_zone", "slo_zone", "mon_zone", "gra_zone", "grb_zone")


def row_labels(variant: str) -> Dict[str, str]:
    """Excel labels for the keys of an Altman variant (Z'' has no X5 and its own X4 / score labels)."""
    out = dict(ROW_LABELS, **(Z2_LABELS if variant == "z2" else {}))
    if variant == "z2":
        out.pop("alt_x5")
    return out


# --------------------------------------------------------------------------- #
# Altman version and fiscal-year-end prices
# --------------------------------------------------------------------------- #
def altman_variant(fin) -> Tuple[str, str]:
    """("z" | "z2", reason). A sector template of a manufacturing industry (autos, consumer, pharma, cement, metals,
    capital goods) -> the original Z, except civil construction; IT services -> Z''. Without a template: Z when the
    cost basis is goods and neither sector nor industry names a non-manufacturing activity; otherwise Z''."""
    from .revenue_build import detect_template

    sector, industry = fin.sector or "", fin.industry or ""
    tpl = detect_template(sector, industry)
    where = f"Screener industry '{industry}'"
    if tpl in MANUFACTURING_TEMPLATES:
        if "civil construction" in industry.lower():
            return "z2", f"{where} ({tpl} template, civil construction): non-manufacturer"
        return "z", f"{where} ({tpl} template): manufacturer"
    if tpl != "generic":
        return "z2", f"{where} ({tpl} template): non-manufacturer"
    text = f"{sector} {industry}".lower()
    hit = next((kw for kw in NON_MANUFACTURING_KEYWORDS if kw in text), None)
    if hit is not None:
        return "z2", f"{where}, sector '{sector}' (no sector template; '{hit}' is a non-manufacturing activity): " \
                     "non-manufacturer"
    if getattr(fin, "cost_basis", "goods") == "goods":
        return "z", f"{where}, sector '{sector}' (no sector template; cost basis goods): manufacturer"
    return "z2", f"{where}, sector '{sector}' (no sector template; cost basis services): non-manufacturer"


def year_end_prices(fin, md) -> Series:
    """Fiscal-year-end month-end traded price per reported year (the lookup of ``valuation.historical_pe``:
    unadjusted month-end prices, else adjusted); None when the month is not in the price history."""
    from .valuation import _MONTH

    prices = (md.month_end_prices_unadj or md.month_end_prices) if md is not None else None
    out: Series = []
    for k in range(fin.n):
        mon = _MONTH.get(fin.period_labels[k][:3])
        key = f"{fin.years[k]}-{mon:02d}" if mon else None
        out.append(prices.get(key) if prices and key else None)
    return out


# --------------------------------------------------------------------------- #
# Result
# --------------------------------------------------------------------------- #
@dataclass
class HealthScores:
    labels: List[str]  # reported year labels (FY..A)
    variant: str  # "z" or "z2"
    variant_reason: str
    variant_label: str
    series: Dict[str, Series] = field(default_factory=dict)  # row key -> value per reported year
    zones: Dict[str, List[Optional[str]]] = field(default_factory=dict)  # ZONE_KEYS -> zone text per year
    years_shown: List[str] = field(default_factory=list)  # the last config scores.scorecard_years labels

    @property
    def row_labels(self) -> Dict[str, str]:
        """Excel label of every row key present (numeric series and zones)."""
        lab = row_labels(self.variant)
        return {k: lab[k] for k in lab if k in self.series or k in self.zones}

    def latest(self, key: str):
        """The last reported year's value (or zone text)."""
        vals = self.zones[key] if key in self.zones else self.series[key]
        return vals[-1] if vals else None

    def to_dict(self) -> dict:
        return {"variant": self.variant, "variant_label": self.variant_label, "variant_reason": self.variant_reason,
                "labels": list(self.labels), "years_shown": list(self.years_shown),
                "series": {k: list(v) for k, v in self.series.items()},
                "zones": {k: list(v) for k, v in self.zones.items()}}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _pdiv(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return ratios._pos_div(a, b)


def _flag(cond: Optional[bool]) -> Optional[float]:
    return None if cond is None else (1.0 if cond else 0.0)


def _rose(s: Series, t: int) -> Optional[bool]:
    return None if t < 1 or s[t] is None or s[t - 1] is None else s[t] > s[t - 1]


def _rose_by(s: Series, t: int, floor: float) -> Optional[bool]:
    """s rose by at least ``floor`` (Montier materiality)."""
    return None if t < 1 or s[t] is None or s[t - 1] is None else s[t] - s[t - 1] >= floor


def _index(s: Series, t: int, inverse: bool = False) -> Optional[float]:
    """s_t / s_t-1 (inverse: s_t-1 / s_t), denominator positive."""
    if t < 1 or s[t] is None or s[t - 1] is None:
        return None
    return _pdiv(s[t - 1], s[t]) if inverse else _pdiv(s[t], s[t - 1])


def _weighted(parts: List[Optional[float]], weights, const: float = 0.0) -> Optional[float]:
    if any(p is None for p in parts):
        return None
    return const + sum(w * p for w, p in zip(weights, parts))


def _sum(parts: List[Optional[float]]) -> Optional[float]:
    return None if any(p is None for p in parts) else float(sum(parts))


def _zone3(x: Optional[float], hi_txt: str, mid_txt: str, lo_txt: str, hi_test, lo_test) -> Optional[str]:
    if x is None:
        return None
    return hi_txt if hi_test(x) else lo_txt if lo_test(x) else mid_txt


def altman_zone(z: Optional[float], variant: str, cut: dict) -> Optional[str]:
    safe, dist = (cut["z_safe"], cut["z_distress"]) if variant == "z" else (cut["z2_safe"], cut["z2_distress"])
    return _zone3(z, "Safe", "Grey", "Distress", lambda x: x > safe, lambda x: x < dist)


def piotroski_zone(f: Optional[float], cut: dict) -> Optional[str]:
    return _zone3(f, "Strong", "Neutral", "Weak", lambda x: x >= cut["strong_min"], lambda x: x <= cut["weak_max"])


def beneish_zone(m: Optional[float], cut: dict) -> Optional[str]:
    return _zone3(m, "Likely manipulator", "Grey", "Unlikely manipulator", lambda x: x > cut["manipulator_above"],
                  lambda x: x <= cut["unlikely_max"])


def ohlson_zone(p: Optional[float], cut: dict) -> Optional[str]:
    return _zone3(p, "High", "Elevated", "Low", lambda x: x >= cut["high_p"], lambda x: x < cut["elevated_p"])


def sloan_zone(r: Optional[float], cut: dict) -> Optional[str]:
    """Danger above +danger_abs, Warning above +safe_abs, Cash-backed below -safe_abs, Safe in between."""
    if r is None:
        return None
    if r > cut["danger_abs"]:
        return "Danger"
    if r > cut["safe_abs"]:
        return "Warning"
    return "Cash-backed" if r < -cut["safe_abs"] else "Safe"


def montier_zone(c: Optional[float], cut: dict) -> Optional[str]:
    return _zone3(c, "High", "Moderate", "Low", lambda x: x >= cut["high_min"], lambda x: x < cut["moderate_min"])


def graham_zone(ratio: Optional[float]) -> Optional[str]:
    return None if ratio is None else ("Below Graham number" if ratio < 1 else "Above Graham number")


def greenblatt_zone(ey: Optional[float], gsec: Optional[float]) -> Optional[str]:
    if ey is None or gsec is None:
        return None
    return "EY above 10Y G-sec" if ey > gsec else "EY below 10Y G-sec"


# --------------------------------------------------------------------------- #
# Scores
# --------------------------------------------------------------------------- #
def compute_scores(fin, forecast, drivers, val, md, cfg: Optional[dict] = None) -> HealthScores:
    """Every score and component per reported year (see the module docstring)."""
    from .valuation import pe_share_count

    cfg = with_defaults(cfg)
    sc = cfg["scores"]
    ns = SimpleNamespace(fin=fin, forecast=forecast, drivers=drivers, valuation=val)
    n = fin.n
    ann = {k: v[:n] for k, v in ratios.annual(ns).items()}
    ext_full = ratios.extended(ns)
    ext = {k: v[:n] for k, v in ext_full.items()}
    mul = {k: v[:n] for k, v in ratios.multiples(ns, fin.price, ext_full).items()}
    L = fin.lines
    g = lambda key: [float(x) if x is not None else None for x in L[key][:n]]
    sales, pat, cfo, dep = g("sales"), g("net_profit"), g("cfo"), g("depreciation")
    ta, eq, mi = g("total_assets"), g("total_equity"), g("minority_interest")
    rec, inv, cash, oai, la = g("receivables"), g("inventory"), g("cash"), g("other_asset_items"), g("loans_advances")
    tp, stb, oli, adv = g("trade_payables"), g("st_borrowings"), g("other_liability_items"), g("advance_from_customers")
    borr, nb = g("borrowings"), g("fixed_assets")

    S: Dict[str, Series] = {}
    S["ta"] = ta
    S["tl"] = [a - e - m for a, e, m in zip(ta, eq, mi)]
    S["ca"] = [r + i + c + o + x for r, i, c, o, x in zip(rec, inv, cash, oai, la)]
    S["cl"] = [p + s + o + a for p, s, o, a in zip(tp, stb, oli, adv)]
    S["wc"] = [a - b for a, b in zip(S["ca"], S["cl"])]
    rep = [any(L[k][t] for k in ("cfo", "cfi", "cff")) for t in range(n)]
    S["cf_reported"] = [1.0 if r else 0.0 for r in rep]
    S["ye_price"] = year_end_prices(fin, md)
    S["ye_shares"] = [pe_share_count(fin, t) for t in range(n)]
    S["mve"] = [None if p is None else p * s for p, s in zip(S["ye_price"], S["ye_shares"])]
    S["soft_assets"] = [o + x for o, x in zip(oai, la)]
    tl, ca, cl, wc = S["tl"], S["ca"], S["cl"], S["wc"]
    cfo_r = [c if r else None for c, r in zip(cfo, rep)]  # CFO only in a year with a cash flow statement
    on_ta = lambda xs: [_pdiv(x, a) for x, a in zip(xs, ta)]

    # ---- Altman ---------------------------------------------------------- #
    variant, reason = altman_variant(fin)
    S["alt_x1"] = on_ta(wc)
    S["alt_x2"] = on_ta(g("reserves"))
    S["alt_x3"] = on_ta([p + i for p, i in zip(g("pbt"), g("interest"))])
    if variant == "z":
        S["alt_x4"] = [_pdiv(m, b) for m, b in zip(S["mve"], tl)]
        S["alt_x5"] = on_ta(sales)
        xs, w = ("alt_x1", "alt_x2", "alt_x3", "alt_x4", "alt_x5"), ALTMAN_Z
    else:
        S["alt_x4"] = [_pdiv(e, b) for e, b in zip(eq, tl)]
        xs, w = ("alt_x1", "alt_x2", "alt_x3", "alt_x4"), ALTMAN_Z2
    S["alt_z"] = [_weighted([S[k][t] for k in xs], w) for t in range(n)]

    # ---- Piotroski ------------------------------------------------------- #
    lev = on_ta(borr)
    cr = [_pdiv(a, b) for a, b in zip(ca, cl)]
    roa, gm, at = ann["roa"], ann["gross_margin"], ext["asset_turnover"]
    pro = g("proceeds_from_shares")
    S["pio_t1"] = [_flag(p > 0) for p in pat]
    S["pio_t2"] = [None if c is None else _flag(c > 0) for c in cfo_r]
    S["pio_t3"] = [_flag(_rose(roa, t)) for t in range(n)]
    S["pio_t4"] = [None if c is None else _flag(c > p) for c, p in zip(cfo_r, pat)]
    S["pio_t5"] = [None if t < 1 or lev[t] is None or lev[t - 1] is None else _flag(lev[t] <= lev[t - 1])
                   for t in range(n)]
    S["pio_t6"] = [_flag(_rose(cr, t)) for t in range(n)]
    S["pio_t7"] = [_flag(p <= 0) if r else None for p, r in zip(pro, rep)]
    S["pio_t8"] = [_flag(_rose(gm, t)) for t in range(n)]
    S["pio_t9"] = [_flag(_rose(at, t)) for t in range(n)]
    S["pio_f"] = [_sum([S[f"pio_t{j}"][t] for j in range(1, 10)]) for t in range(n)]

    # ---- Beneish --------------------------------------------------------- #
    rate = [_pdiv(d, d + b) for d, b in zip(dep, nb)]
    opex_s = [_pdiv(o, s) for o, s in zip(g("opex"), sales)]
    lvg = on_ta([b + p + o + a for b, p, o, a in zip(borr, tp, oli, adv)])
    S["ben_dsri"] = [_index([_pdiv(r, s) for r, s in zip(rec, sales)], t) for t in range(n)]
    S["ben_gmi"] = [_index(gm, t, inverse=True) for t in range(n)]
    S["ben_aqi"] = [_index(on_ta(S["soft_assets"]), t) for t in range(n)]
    S["ben_sgi"] = [_index(sales, t) for t in range(n)]
    S["ben_depi"] = [_index(rate, t, inverse=True) for t in range(n)]
    S["ben_sgai"] = [_index(opex_s, t) for t in range(n)]
    S["ben_lvgi"] = [_index(lvg, t) for t in range(n)]
    S["ben_tata"] = [None if c is None else _pdiv(p - c, a) for p, c, a in zip(pat, cfo_r, ta)]
    bk = ("dsri", "gmi", "aqi", "sgi", "depi", "sgai", "tata", "lvgi")
    S["ben_m"] = [_weighted([S[f"ben_{k}"][t] for k in bk], [BENEISH[k] for k in bk], BENEISH["const"])
                  for t in range(n)]

    # ---- Ohlson ---------------------------------------------------------- #
    oh = sc["ohlson"]
    fx, idx = oh.get("usd_inr"), oh.get("price_level_index")
    have_mkt = fx is not None and idx is not None and fx > 0 and idx > 0
    S["ohl_size"] = [math.log(a * 10 / fx / (idx / 100)) if have_mkt and a > 0 else None for a in ta]
    S["ohl_tlta"] = on_ta(tl)
    S["ohl_wcta"] = on_ta(wc)
    S["ohl_clca"] = [_pdiv(b, a) for b, a in zip(cl, ca)]
    S["ohl_oeneg"] = [_flag(b > a) for b, a in zip(tl, ta)]
    S["ohl_nita"] = on_ta(pat)
    S["ohl_futl"] = [_pdiv(p + d, b) for p, d, b in zip(pat, dep, tl)]
    S["ohl_intwo"] = [None if t < 1 else _flag(pat[t] < 0 and pat[t - 1] < 0) for t in range(n)]
    S["ohl_chin"] = [None if t < 1 else _pdiv(pat[t] - pat[t - 1], abs(pat[t]) + abs(pat[t - 1])) for t in range(n)]
    ok = ("size", "tlta", "wcta", "clca", "oeneg", "nita", "futl", "intwo", "chin")
    S["ohl_o"] = [_weighted([S[f"ohl_{k}"][t] for k in ok], [OHLSON[k] for k in ok], OHLSON["const"])
                  for t in range(n)]
    S["ohl_p"] = [None if o is None else math.exp(o) / (1 + math.exp(o)) for o in S["ohl_o"]]

    # ---- Sloan ----------------------------------------------------------- #
    nca = [a - c for a, c in zip(ca, cash)]
    ncl = [b - s for b, s in zip(cl, stb)]
    S["slo_accruals"] = [None] + [(nca[t] - nca[t - 1]) - (ncl[t] - ncl[t - 1]) - dep[t] for t in range(1, n)]
    S["slo_ratio"] = [None] + [None if S["slo_accruals"][t] is None else
                               _pdiv(S["slo_accruals"][t], (ta[t] + ta[t - 1]) / 2) for t in range(1, n)]

    # ---- Montier --------------------------------------------------------- #
    gap = [None if c is None else p - c for p, c in zip(pat, cfo_r)]
    gb = getattr(fin, "gross_block", None)
    dep_gb = [_pdiv(d, b) for d, b in zip(dep, gb[:n])] if gb is not None else [None] * n
    S["mon_t1"] = [_flag(_rose(gap, t)) for t in range(n)]
    floor = float(sc["montier"]["min_rise_days"])
    oa_days = [None if (r := _pdiv(o, s)) is None else r * 365 for o, s in zip(oai, sales)]
    S["mon_t2"] = [_flag(_rose_by(ann["dso"], t, floor)) for t in range(n)]
    S["mon_t3"] = [_flag(_rose_by(ann["dio"], t, floor)) for t in range(n)]
    S["mon_t4"] = [_flag(_rose_by(oa_days, t, floor)) for t in range(n)]
    S["mon_t5"] = [None if t < 1 or dep_gb[t] is None or dep_gb[t - 1] is None else _flag(dep_gb[t] < dep_gb[t - 1])
                   for t in range(n)]
    S["mon_t6"] = [None if (gr := _index(ta, t)) is None else _flag(gr - 1 > MONTIER_ASSET_GROWTH) for t in range(n)]
    S["mon_c"] = [_sum([S[f"mon_t{j}"][t] for j in range(1, 7)]) for t in range(n)]

    # ---- Graham number --------------------------------------------------- #
    S["gra_eps"], S["gra_bvps"] = ext["eps"], ext["bvps"]
    S["gra_number"] = [math.sqrt(GRAHAM_MULTIPLE * e * b) if e is not None and b is not None and e > 0 and b > 0
                       else None for e, b in zip(S["gra_eps"], S["gra_bvps"])]
    S["gra_price_ratio"] = [_pdiv(fin.price, x) for x in S["gra_number"]]

    # ---- Greenblatt Magic Formula ---------------------------------------- #
    S["grb_ebit"], S["grb_ic"] = ext["ebit_operating"], ext["invested_capital"]
    S["grb_roc"] = [None if e is None else _pdiv(e, c) for e, c in zip(S["grb_ebit"], S["grb_ic"])]
    S["grb_ey"] = mul["earnings_yield"]

    # ---- first reported year n/a for every score ------------------------- #
    for k, v in S.items():
        if k not in SHARED_KEYS and v:
            v[0] = None

    gsec = cfg.get("gsec_10y_yield")
    Z: Dict[str, List[Optional[str]]] = {
        "alt_zone": [altman_zone(x, variant, sc["altman"]) for x in S["alt_z"]],
        "pio_zone": [piotroski_zone(x, sc["piotroski"]) for x in S["pio_f"]],
        "ben_zone": [beneish_zone(x, sc["beneish"]) for x in S["ben_m"]],
        "ohl_zone": [ohlson_zone(x, oh) for x in S["ohl_p"]],
        "slo_zone": [sloan_zone(x, sc["sloan"]) for x in S["slo_ratio"]],
        "mon_zone": [montier_zone(x, sc["montier"]) for x in S["mon_c"]],
        "gra_zone": [graham_zone(x) for x in S["gra_price_ratio"]],
        "grb_zone": [greenblatt_zone(x, gsec) for x in S["grb_ey"]],
    }
    labels = list(fin.year_labels)
    shown = labels[-int(sc.get("scorecard_years", 5)):]
    return HealthScores(labels=labels, variant=variant, variant_reason=reason, variant_label=VARIANT_LABELS[variant],
                        series=S, zones=Z, years_shown=shown)
