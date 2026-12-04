"""Peers of a lender: price to book, P/E and return on equity (a cross-check of the price-to-book leg)."""
from __future__ import annotations

from xml.sax.saxutils import escape

from ..common import R, pair
from ..layout import section_title
from ..styles import CONTENT_W, HALF_W, RS, data_table, fmt_num, fmt_pct, fmt_x
from .bank_common import chart_exhibit


def _name(name: str) -> str:
    for tail in (" Ltd", " Limited"):
        if name.endswith(tail):
            name = name[: -len(tail)]
    return escape(name)


def peer_section(r: R, num: int) -> list:
    res = r.res
    f, v, ps = res.fin, res.valuation, res.peers
    out = section_title(r.theme, "Peer comparison", num)
    if ps is None or not ps.peers:
        out.append(r.P("No peer snapshot available (Screener's peer table was not downloaded, or it lists no "
                       "lenders); the peer cross-check is left out.", "small"))
        return out
    pc = v.peer_check or {}
    usable = {p.symbol for p in ps.usable()}
    rows = [[r.P("Company", "thl"), r.P(f"Price ({RS})", "th"), r.P(f"Market cap ({RS} Cr)", "th"),
             r.P("Price to book", "th"), r.P("P/E", "th"), r.P("Return on equity", "th"), r.P("Industry", "thl")]]
    rows.append([r.P(f"<b>{_name(f.name)}</b>", "tdl"), r.P(fmt_num(f.price), "tdb"), r.P(fmt_num(f.market_cap), "tdb"),
                 r.P(fmt_x(v.pb_current, 2), "tdb"), r.P(fmt_x(v.pe_current), "tdb"),
                 r.P(fmt_pct(pc.get("company_roe")), "tdb"), r.P(escape(f.industry or ""), "small")])
    for p in ps.peers:
        star = "" if p.symbol in usable else " *"
        rows.append([r.P(_name(p.name) + star, "tdl"), r.P(fmt_num(p.price), "td"), r.P(fmt_num(p.market_cap), "td"),
                     r.P(fmt_x(p.pb, 2), "td"), r.P(fmt_x(p.pe), "td"), r.P(fmt_pct(p.roe), "td"),
                     r.P(escape(p.industry or ""), "small")])
    rows.append([r.P("<b>Peer median</b>", "tdl"), r.P("", "td"), r.P("", "td"),
                 r.P(f"<b>{fmt_x(ps.median('pb'), 2)}</b>", "tdb"), r.P("", "td"),
                 r.P(f"<b>{fmt_pct(ps.median('roe'))}</b>", "tdb"), r.P(f"{len(usable)} peers", "small")])
    w = CONTENT_W
    t = data_table(r.theme, rows, [w * 0.27, w * 0.1, w * 0.14, w * 0.11, w * 0.09, w * 0.13, w * 0.16],
                   total_rows=(len(rows) - 1,))
    note = ("Screener.in peer table (same industry, by market cap) and each peer's company page, "
            f"fetched {ps.fetched_at}. Peers are lenders only: insurers, holding companies and non-financial "
            "companies are left out. Price to book = price / Screener's book value per share; the company's is "
            "market cap / latest reported net worth. ROE = last fiscal year's net profit / average net worth. "
            "* = outside the range used for the median (P/B 0x-25x, positive ROE).")
    out.append(r.ex.make("Peers: price to book, P/E and return on equity", t, note))
    drawn = r.ex.number("peers_pb_roe")  # a thesis point may already show the chart
    chart = None if drawn else chart_exhibit(r, "peers_pb_roe", HALF_W, 170, "peers_scatter")
    if chart is not None or drawn:
        if pc.get("roe_adjusted_peer_pb"):
            txt = (f"At the peers' median price to book of {pc['peer_median_pb']:.2f}x and median ROE of "
                   f"{pc['peer_median_roe']:.1%}, the company's ROE of {pc['company_roe']:.1%} corresponds to "
                   f"{pc['roe_adjusted_peer_pb']:.2f}x book. The price-to-book leg uses the company's own history "
                   f"({pc['company_pb_base']:.2f}x), {pc['ratio']:.2f}x that figure. The peer figure is a "
                   "cross-check and a flag, never a valuation leg: it would repeat what residual income already "
                   "values (returns against the cost of equity).")
        else:
            txt = ("Too few peers with a price to book and a positive return on equity for a median; the peer "
                   "cross-check of the price-to-book leg is not computed.")
        if chart is not None:
            out.append(pair(chart, [r.P("Reading the chart", "h3"), r.P(txt, "bodyl")]))
        else:
            out.append(r.P(txt + f" The chart is Exhibit {drawn}.", "bodyl"))
    return out
