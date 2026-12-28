"""Financial health scorecard: the composite scores of ``equity_agent/scores.py`` for the last reported years, the
latest zone and one line of computed commentary per score. Industrial companies only (banks and NBFCs have no
scores). The scores are diagnostics; they never change the valuation."""
from __future__ import annotations

from typing import Callable, List, Optional, Tuple
from xml.sax.saxutils import escape

from reportlab.platypus import Paragraph

from ...config import with_defaults
from ...scores import ALTMAN_Z, ALTMAN_Z2
from ..common import R
from ..layout import section_title
from ..styles import CONTENT_W, RS, data_table, fmt_num, fmt_pct, fmt_pp, fmt_x
from .technical import _dec

TITLE = "Financial health scorecard"


def _int(v: Optional[float]) -> str:
    return "n/a" if v is None else f"{v:.0f}"


def table_spec(scores) -> List[Tuple[str, str, Optional[str], Callable[[Optional[float]], str]]]:
    """Scorecard rows: (series key, row label, zone key shown in the 'Zone (latest)' column or None, cell format)."""
    return [
        ("alt_z", scores.variant_label, "alt_zone", lambda v: _dec(v, 2)),
        ("pio_f", "Piotroski F (0-9)", "pio_zone", _int),
        ("ben_m", "Beneish M (8 variables)", "ben_zone", lambda v: _dec(v, 2)),
        ("ohl_p", "Ohlson bankruptcy probability", "ohl_zone", lambda v: fmt_pct(v, 1)),
        ("slo_ratio", "Sloan accruals ratio", "slo_zone", lambda v: fmt_pct(v, 1)),
        ("mon_c", "Montier C (0-6)", "mon_zone", _int),
        ("gra_number", f"Graham number ({RS})", None, lambda v: fmt_num(v, 0)),
        ("gra_price_ratio", "Price at CMP / Graham number (x)", "gra_zone", lambda v: fmt_x(v, 2)),
        ("grb_ey", "Magic Formula earnings yield (EBIT / EV at CMP)", "grb_zone", lambda v: fmt_pct(v, 1)),
        ("grb_roc", "Magic Formula return on capital", None, lambda v: fmt_pct(v, 1)),
    ]


# components per score: an n/a score names the components missing in the latest year
COMPONENTS = {
    "alt_z": ("alt_x1", "alt_x2", "alt_x3", "alt_x4", "alt_x5"),
    "pio_f": tuple(f"pio_t{j}" for j in range(1, 10)),
    "ben_m": ("ben_dsri", "ben_gmi", "ben_aqi", "ben_sgi", "ben_depi", "ben_sgai", "ben_lvgi", "ben_tata"),
    "ohl_p": ("ohl_size", "ohl_tlta", "ohl_wcta", "ohl_clca", "ohl_oeneg", "ohl_nita", "ohl_futl", "ohl_intwo",
              "ohl_chin"),
    "slo_ratio": ("slo_accruals",),
    "mon_c": tuple(f"mon_t{j}" for j in range(1, 7)),
    "gra_number": ("gra_eps", "gra_bvps"),
    "grb_ey": ("grb_ebit", "grb_ic"),
}
BENEISH_INDICES = ("ben_dsri", "ben_gmi", "ben_aqi", "ben_sgi", "ben_depi", "ben_sgai", "ben_lvgi")


def _short(label: str) -> str:
    """'X1 = working capital / total assets' -> 'X1 (working capital / total assets)'; other labels unchanged."""
    head, sep, rest = label.partition(" = ")
    return f"{head} ({rest})" if sep and len(head) <= 6 else label


def _test(label: str) -> str:
    """Binary test label without its '(1 = pass)' / '(1 = warning)' / '(day floor)' key."""
    return label.replace(" (1 = pass)", "").replace(" (1 = warning)", "").replace(" (day floor)", "")


def _why_na(scores, key: str) -> str:
    """Reason for an n/a latest value, from the score's components."""
    s = scores.series
    if len(scores.labels) < 2:
        return "only one reported year, and every score needs the year before"
    if "cf_reported" in s and s["cf_reported"][-1] == 0 and key in ("pio_f", "ben_m", "mon_c"):
        return "no cash flow statement reported for the latest year"
    lab = scores.row_labels
    miss = [k for k in COMPONENTS.get(key, ()) if k in s and s[k][-1] is None]
    if key == "ohl_p" and "ohl_size" in miss:
        return "the Ohlson size input (USD/INR or the price-level index in config/market.json) is missing"
    if key == "alt_z" and scores.variant == "z" and "alt_x4" in miss and s["ye_price"][-1] is None:
        return "no fiscal-year-end share price, so X4 (market value of equity) cannot be computed"
    if miss:
        return "no value for " + "; ".join(escape(_short(lab[k])) for k in miss)
    return "a denominator is not positive"


def _prior(scores, key: str) -> Tuple[Optional[float], Optional[str]]:
    v = scores.series[key]
    return (v[-2], scores.labels[-2]) if len(v) > 1 else (None, None)


def _change(scores, key: str, fmt: Callable[[float], str], diff: Callable[[float, float], str]) -> str:
    prev, lab = _prior(scores, key)
    now = scores.series[key][-1]
    if prev is None or now is None:
        return ""
    if fmt(now) == fmt(prev):
        return f", unchanged from {lab}" if round(now - prev, 9) == 0 else f", little changed from {lab}"
    return f", {'up' if now > prev else 'down'} {diff(now, prev)} from {fmt(prev)} in {lab}"


def score_commentary(scores, cfg: Optional[dict] = None) -> List[str]:
    """One line per score, computed only from the scores: latest value and year, zone with its cut-off, change
    against the year before and the main driver; 'n/a' with the reason when the latest year is n/a."""
    sc = with_defaults(cfg)["scores"]
    gsec = with_defaults(cfg).get("gsec_10y_yield")
    s, z, lab = scores.series, scores.zones, scores.row_labels
    yr = scores.labels[-1] if scores.labels else "the latest year"
    last = lambda k: s[k][-1] if s.get(k) else None
    num2 = lambda v: _dec(v, 2)
    abs2 = lambda a, b: fmt_num(abs(a - b), 2)
    out = []

    def na(title: str, key: str) -> str:
        return f"<b>{title}.</b> n/a in {yr}: {_why_na(scores, key)}."

    # Altman
    a = sc["altman"]
    if scores.variant == "z2":
        title, safe, dist, w = "Altman Z''-Score", a["z2_safe"], a["z2_distress"], ALTMAN_Z2
        xs = ("alt_x1", "alt_x2", "alt_x3", "alt_x4")
    else:
        title, safe, dist, w = "Altman Z-Score", a["z_safe"], a["z_distress"], ALTMAN_Z
        xs = ("alt_x1", "alt_x2", "alt_x3", "alt_x4", "alt_x5")
    v = last("alt_z")
    if v is None:
        out.append(na(title, "alt_z"))
    else:
        parts = [(wt * last(k), wt, last(k), k) for wt, k in zip(w, xs)]
        top = max(parts, key=lambda p: p[0])
        out.append(f"<b>{title}.</b> {num2(v)} in {yr}, {z['alt_zone'][-1]} (safe above {safe:.2f}, distress below "
                   f"{dist:.2f}){_change(scores, 'alt_z', num2, abs2)}. The largest weighted component is "
                   f"{escape(_short(lab[top[3]]))}: {top[1]:g} x {_dec(top[2], 3)} = {_dec(top[0], 2)}.")

    # Piotroski
    p = sc["piotroski"]
    v = last("pio_f")
    if v is None:
        out.append(na("Piotroski F-Score", "pio_f"))
    else:
        failed = [escape(_test(lab[f"pio_t{j}"])) for j in range(1, 10) if last(f"pio_t{j}") == 0]
        out.append(f"<b>Piotroski F-Score.</b> {v:.0f}/9 in {yr}, {z['pio_zone'][-1]} (strong {p['strong_min']} or "
                   f"more, weak {p['weak_max']} or less)"
                   f"{_change(scores, 'pio_f', _int, lambda a_, b_: f'{abs(a_ - b_):.0f}')}. "
                   + (f"Failed tests (condition not met): {'; '.join(failed)}." if failed else "Every test passed."))

    # Beneish
    b = sc["beneish"]
    v = last("ben_m")
    if v is None:
        out.append(na("Beneish M-Score", "ben_m"))
    else:
        top = max(BENEISH_INDICES, key=lambda k: last(k))
        out.append(f"<b>Beneish M-Score.</b> {num2(v)} in {yr}, {z['ben_zone'][-1]} (likely manipulator above "
                   f"{b['manipulator_above']:.2f}, unlikely at or below {b['unlikely_max']:.2f})"
                   f"{_change(scores, 'ben_m', num2, abs2)}. The highest index is {escape(lab[top])} at "
                   f"{fmt_num(last(top), 2)} (1.00 = no change on the year before).")

    # Ohlson
    o = sc["ohlson"]
    v = last("ohl_p")
    if v is None:
        out.append(na("Ohlson O-Score", "ohl_p"))
    else:
        out.append(f"<b>Ohlson O-Score.</b> Probability of bankruptcy {fmt_pct(v, 1)} in {yr} (O-Score "
                   f"{num2(last('ohl_o'))}), {z['ohl_zone'][-1]} (low below {fmt_pct(o['elevated_p'], 1)}, high at "
                   f"{fmt_pct(o['high_p'], 0)} or more)"
                   f"{_change(scores, 'ohl_p', lambda x: fmt_pct(x, 1), lambda a_, b_: fmt_pp(abs(a_ - b_), 1, False))}"
                   f"; total liabilities are {fmt_pct(last('ohl_tlta'), 0)} of total assets.")

    # Sloan
    sl = sc["sloan"]
    v = last("slo_ratio")
    if v is None:
        out.append(na("Sloan accruals ratio", "slo_ratio"))
    else:
        side = ("positive: balance-sheet accruals added to profit, so earnings ran ahead of cash" if v > 0 else
                "negative: profit is backed by cash" if v < 0 else "zero")
        if v < -sl["safe_abs"]:
            side += ("; a large negative ratio can also come from working capital released by a shrinking "
                     "business or a heavy depreciation charge")
        out.append(f"<b>Sloan accruals ratio.</b> {fmt_pct(v, 1)} of average total assets in {yr}, "
                   f"{z['slo_zone'][-1]} (safe within {fmt_pct(sl['safe_abs'], 0)} either way, warning above "
                   f"+{fmt_pct(sl['safe_abs'], 0)}, danger above +{fmt_pct(sl['danger_abs'], 0)}, cash-backed "
                   f"below -{fmt_pct(sl['safe_abs'], 0)})"
                   f"{_change(scores, 'slo_ratio', lambda x: fmt_pct(x, 1), lambda a_, b_: fmt_pp(abs(a_ - b_), 1, False))}"
                   f". Accruals are {side}.")

    # Montier
    m = sc["montier"]
    v = last("mon_c")
    if v is None:
        out.append(na("Montier C-Score", "mon_c"))
    else:
        hit = [escape(_test(lab[f"mon_t{j}"])) for j in range(1, 7) if last(f"mon_t{j}") == 1]
        out.append(f"<b>Montier C-Score.</b> {v:.0f}/6 in {yr}, {z['mon_zone'][-1]} (low below {m['moderate_min']}, "
                   f"high at {m['high_min']} or more)"
                   f"{_change(scores, 'mon_c', _int, lambda a_, b_: f'{abs(a_ - b_):.0f}')}. "
                   + (f"Warnings: {'; '.join(hit)}." if hit else "No warning sign is triggered.")
                   + f" Receivable days, inventory days and other assets (as days of revenue) count only a rise of "
                     f"at least {float(m['min_rise_days']):g} day{'' if float(m['min_rise_days']) == 1 else 's'}.")

    # Graham number
    v, ratio = last("gra_number"), last("gra_price_ratio")
    if v is None:
        out.append(na("Graham number", "gra_number"))
    else:
        rs = lambda x: f"{RS}{fmt_num(x, 0)}"
        gap = ratio - 1
        where = (f"{fmt_pct(abs(gap), 0)} {'above' if gap > 0 else 'below'}" if round(gap, 4) != 0 else "level with")
        out.append(f"<b>Graham number.</b> {rs(v)} in {yr} (sqrt(22.5 x EPS {RS}{fmt_num(last('gra_eps'), 2)} x book "
                   f"value per share {RS}{fmt_num(last('gra_bvps'), 2)})"
                   f"{_change(scores, 'gra_number', rs, lambda a_, b_: rs(abs(a_ - b_)))}). The current price of "
                   f"{rs(ratio * v)} is {where} the Graham number ({fmt_x(ratio, 2)}).")

    # Greenblatt Magic Formula
    ey, roc = last("grb_ey"), last("grb_roc")
    if ey is None and roc is None:
        out.append(na("Magic Formula", "grb_ey"))
    else:
        s1 = f"earnings yield {fmt_pct(ey, 1)} (operating EBIT / EV at the current price)"
        if ey is not None and gsec is not None:
            s1 += (f", {fmt_pp(abs(ey - gsec), 1, False)} {'above' if ey > gsec else 'below'} the 10-year G-sec "
                   f"yield of {fmt_pct(gsec, 2)}")
        elif ey is not None:
            s1 += " (no 10-year G-sec yield in config)"
        s2 = (f"return on capital {fmt_pct(roc, 1)} (operating EBIT / year-end invested capital)" if roc is not None
              else "return on capital n/a (invested capital not positive)")
        out.append(f"<b>Magic Formula.</b> In {yr}, {s1}; {s2}"
                   f"{_change(scores, 'grb_roc', lambda x: fmt_pct(x, 1), lambda a_, b_: fmt_pp(abs(a_ - b_), 1, False))}"
                   ".")
    return out


def front_score_line(res, section: Optional[int] = None) -> Optional[str]:
    """One-line summary for page 1; None when the run has no scores (lenders)."""
    sc = getattr(res, "scores", None)
    if sc is None or not sc.labels:
        return None
    last = sc.latest
    zone = lambda k: f" {last(k)}" if last(k) else ""
    alt = "Altman Z''" if sc.variant == "z2" else "Altman Z"
    f_ = lambda v, fn: "n/a" if v is None else fn(v)
    parts = [f"{alt} {_dec(last('alt_z'), 2)}{zone('alt_zone')}",
             f"Piotroski {f_(last('pio_f'), lambda v: f'{v:.0f}/9')}{zone('pio_zone')}",
             f"Beneish M {_dec(last('ben_m'), 2)}{zone('ben_zone')}",
             f"Ohlson {fmt_pct(last('ohl_p'), 1)}{zone('ohl_zone')}",
             f"Sloan {fmt_pct(last('slo_ratio'), 1)}{zone('slo_zone')}",
             f"Montier C {f_(last('mon_c'), lambda v: f'{v:.0f}/6')}{zone('mon_zone')}"]
    g, ratio = last("gra_number"), last("gra_price_ratio")
    if g is None:
        parts.append("Graham number n/a")
    else:
        gap = ratio - 1
        parts.append(f"Graham number {RS}{fmt_num(g, 0)} (price {fmt_pct(abs(gap), 0)} "
                     f"{'above' if gap >= 0 else 'below'})")
    parts.append(f"EBIT/EV {fmt_pct(last('grb_ey'), 1)}, ROC {fmt_pct(last('grb_roc'), 0)}")
    tail = f" Scorecard: section {section}." if section is not None else f" Details: {TITLE.lower()} section."
    return f"<b>Financial health ({sc.labels[-1]}):</b> " + "; ".join(parts) + "." + tail


def health_scorecard(r: R, num: int) -> list:
    sc = r.res.scores
    out = section_title(r.theme, TITLE, num)
    years = list(sc.years_shown) or list(sc.labels)
    idx = [sc.labels.index(y) for y in years]
    n = len(years)
    out.append(r.P(
        f"Eight published scores computed from the reported Screener.in figures for the last {n} reported "
        f"year{'s' if n != 1 else ''} (the Scores sheet of the workbook has every year, as live formulas). Altman "
        f"version: {escape(sc.variant_label)}, because {escape(sc.variant_reason)}. The scores are diagnostics of "
        "solvency and earnings quality; they never change the valuation, the rating or the target. Banks and NBFCs "
        "are excluded (their balance sheets do not fit these models).", "small"))
    rows = [[r.P("Score", "thl")] + [r.P(y, "th") for y in years] + [r.P("Zone (latest)", "th")]]
    for key, label, zkey, fmt in table_spec(sc):
        vals = sc.series.get(key) or [None] * len(sc.labels)
        cells = [r.P("n/a" if vals[i] is None else fmt(vals[i]), "td") for i in idx]
        zone = (sc.zones.get(zkey) or [None])[-1] if zkey else None
        rows.append([r.P(escape(label), "tdl")] + cells
                    + [r.P(zone if zone else ("n/a" if zkey else ""), "td")])
    lw, zw = CONTENT_W * 0.32, CONTENT_W * 0.18
    cw = (CONTENT_W - lw - zw) / max(n, 1)
    table = data_table(r.theme, rows, [lw] + [cw] * n + [zw], total_rows=())
    out.append(r.ex.make(
        f"Financial health scores, last {n} reported year{'s' if n != 1 else ''}", table,
        "Screener.in reported figures; yfinance month-end prices (Altman X4) and current price. Altman (1968, 1995), "
        "Piotroski (2000), Beneish (1999), Ohlson (1980), Sloan (1996), Montier (2008), Graham (1949), Greenblatt "
        "(2005); cut-offs and sources in config/market.json. First reported year n/a (no prior year)."))
    out.extend(Paragraph(s, r.st["bul"], bulletText="■") for s in score_commentary(sc, r.res.cfg))
    return out
