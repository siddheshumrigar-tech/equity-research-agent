"""Data notes, sources and methodology of a lender report. Disclosures are the industrial ones
(``sections.appendix.disclosures``)."""
from __future__ import annotations

from xml.sax.saxutils import escape

from reportlab.lib.enums import TA_LEFT
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph

from ...bank.data import KIND_LABELS
from ...bank.valuation import LEGS
from ..common import R
from ..layout import section_title
from .appendix import analyst_sources, guidance_scorecard, linked, prior_report_track_record


def methodology(res) -> list:
    cfg, v, f = res.cfg, res.valuation, res.fin
    bk = cfg["bank"]
    w = v.weights_config
    grp = bk.get("group", {})
    lines = [
        "Data: Screener.in's lender layout. Net interest income = interest earned - interest expended; expenses "
        "hold operating costs and provisions together (Screener does not separate them) and depreciation is added "
        "to them; net worth = equity capital + reserves. Screener has no usable history of advances.",
        "Forecast (automatic core): total assets grow with a growth driver; net interest income, other income and "
        "the combined expense ratio are shares of average total assets. FY1 = year to date + last year's remaining "
        "quarters x (1 + year-to-date growth), and asset growth from the latest half-year balance sheet, "
        "annualised; each ratio then moves in a straight line to its long-run anchor by year 5 (the 10-year median "
        "of the lender's own yearly ratio, shortened to the post-shift years when a structural break is detected; "
        "asset growth the lower of the anchor-window and 3-year medians, between terminal growth and 20%). Tax "
        "rate = 3-year median; payout and balance-sheet shares from the last reported years. Net worth = opening + "
        "attributable profit - dividends; funding balances the balance sheet. No new equity is issued and growth is "
        "not capped: leverage is an output, checked against a bound.",
        "Bank build (when supplied, each KPI sourced): loan growth, net interest margin x a base-year calibration "
        "to total assets, cost to income and credit cost on average advances replace the core growth, spread and "
        "expense drivers. The base year must reconcile with reported figures or the run stops.",
        "Residual income: attributable profit - cost of equity x opening net worth for 5 explicit years; 5 fade "
        "years in which its growth falls to terminal growth and the excess return is competed away to a share of "
        "its year-5 level (to zero when negative); then a terminal value. Value = net worth + present values, "
        "at the last reported year end, rolled to the valuation date and 12 months further at cost of equity "
        "minus dividend yield. Cost of equity = risk-free rate + beta x equity risk premium.",
        f"Multiples: price to book = current + {bk['pb']['reversion']:.0%} of the gap to the median fiscal-year-end "
        "price to book of the last 5 years (traded prices, that year's share count; years above 2x the median "
        "left out), on book value per share 12 months ahead; P/E by the same rule on next-twelve-months EPS. Bear "
        "/ bull = 1 standard deviation. Peers' price to book and return on equity are a cross-check only.",
        f"Target for a {KIND_LABELS[f.kind]}: " + " / ".join(f"{w[k]:.0%}" for k in LEGS) + " residual income / "
        "price to book / P/E, renormalised over the methods available. Scenarios: asset growth +/- 2 points, the "
        "spread +/- 6% of its anchor, the expense ratio at the 25th / 75th percentile of the lender's own 10 years "
        "(with a bank build: cost to income -/+ 2 points and credit cost x 0.75 / x 1.5), cost of equity -/+ 1 "
        "point, the bear / bull multiples.",
        f"Bank groups: detected when consolidated attributable profit exceeds standalone attributable profit by more "
        f"than {grp.get('profit_excess_min', 0.015):.1%}. With a sourced sum of the parts the bank is valued on "
        "standalone figures (investment in subsidiaries at cost out of net worth, their dividends out of profit) and "
        "each subsidiary is added at stake x value x (1 - holding-company discount).",
        "Rating on expected total return (upside + dividend yield): " + ", ".join(
            f"{lab} >= {t:+.0%}" for t, lab in cfg["rating_thresholds"]) + f", else {cfg.get('rating_floor', 'SELL')}.",
    ]
    return lines


def data_notes(r: R, num: int) -> list:
    res = r.res
    out = section_title(r.theme, "Data notes, sources and methodology", num)
    st = r.st
    f = res.fin
    out.append(Paragraph("Data sources", st["h2"]))
    npa = (f" Quarterly gross and net NPA from the {f.npa_view} page." if f.npa_view else
           " Screener reports no quarterly NPA series for this company.")
    lines = [f"Fundamentals: Screener.in {f.view} statements and schedules ({f.source_url}), fetched {f.fetched_at}."
             + npa,
             f"Classification: {KIND_LABELS[f.kind]} ({res.classification.basis}"
             + (f": {' / '.join(res.classification.path)}" if res.classification.path else "") + ").",
             f"Prices, beta, technicals: yfinance ({f.symbol}.NS vs Nifty 50), fetched {res.market.fetched_at or 'n/a'}.",
             f"Market inputs: config/market.json as of {res.cfg.get('as_of', 'n/a')}.",
             (f"Peers: {res.peers.source}, fetched {res.peers.fetched_at}." if res.peers else "Peers: not available.")]
    left = ParagraphStyle("bul_left", parent=st["bul"], alignment=TA_LEFT)
    col = r.theme.brand
    for s in lines:
        out.append(Paragraph(linked(s, col), left, bulletText="-"))
    nar = res.narrative
    if nar is not None and nar.sources:
        out.append(Paragraph("Narrative sources (cited as [n])", st["h2"]))
        for s in nar.sources:
            ref = s.get("url") or s.get("document") or ""
            out.append(Paragraph(linked(f"[{s['id']}] {s.get('title', '')} ({s.get('type', '')}, {s.get('date', '')}). "
                                        f"{ref}", col), st["small"]))
    srcs = analyst_sources(res)
    if srcs:
        out.append(Paragraph("Analyst input sources (analyst_inputs.json)", st["h2"]))
        for s in srcs:
            out.append(Paragraph(linked(s, col), left))
    out += guidance_scorecard(r)
    out += prior_report_track_record(r)
    out.append(Paragraph("Methodology", st["h2"]))
    for s in methodology(res):
        out.append(Paragraph(s, st["bul"], bulletText="-"))
    out.append(Paragraph("Limits of the lender model", st["h2"]))
    limits = [
        "Without a bank build the model cannot separate provisions from operating costs, so its bear case "
        "understates a credit shock.",
        "Long-run anchors are medians of up to 10 years of the lender's own ratios, shortened automatically when a "
        "large persistent regime shift (a merger, a change of consolidation or a credit-cycle cleanup) is detected; "
        "gradual shifts inside the window still pull the forecast toward the historical median.",
        "Residual income values a franchise at the configured cost of equity with excess returns fading; for "
        "lenders the market pays a large premium for, it sits well below the price.",
    ]
    for s in limits:
        out.append(Paragraph(s, st["bul"], bulletText="-"))
    if res.warnings:
        out.append(Paragraph("Data notes and warnings", st["h2"]))
        for wtxt in res.warnings:
            out.append(Paragraph(escape(wtxt), st["small"]))
    if nar is not None and nar.lint and not getattr(nar, "review", None):
        out.append(Paragraph("Narrative checks for the reviewer", st["h2"]))
        out.append(Paragraph("Numbers without a citation or token, and risks larger than the bear case. A reviewer "
                             "should resolve each before an investment decision.", st["small"]))
        for wtxt in nar.lint:
            out.append(Paragraph(escape(wtxt), st["small"], bulletText="-"))
    return out
