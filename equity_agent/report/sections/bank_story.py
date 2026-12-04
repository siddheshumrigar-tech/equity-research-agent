"""Story in charts for a lender: six exhibits on one page (2 x 3 grid), all from reported data and the model."""
from __future__ import annotations

from ..common import R, pair
from ..layout import section_title
from ..styles import HALF_W
from .bank_common import chart_exhibit
from .quarterly import short_quarter

CH_H = 190
STORY_KEYS = ("nii_profit", "roe", "asset_growth", "roa_tree", "pb_band", "asset_quality")


def _shareholding(r: R):
    f = r.res.fin
    sh, sl = f.shareholding, f.shareholding_labels
    if sh and sl:
        k0 = max(0, len(sl) - 12)
        series = [(lab, [None if x is None else x / 100 for x in sh[lab][k0:]])
                  for lab in ("Promoters", "FIIs", "DIIs", "Public") if lab in sh]
        p = r.charts.lines("story_shp", [short_quarter(x) for x in sl[k0:]], series, HALF_W, CH_H, legend_cols=4)
    else:
        p = None
    return r.ex.make("Shareholding pattern (% of equity)", r.img(p, HALF_W, CH_H),
                     "Screener.in shareholding (BSE/NSE filings)")


def story_in_charts(r: R, num: int) -> list:
    out = section_title(r.theme, "Story in charts", num)
    cells = []
    for key in STORY_KEYS:
        ex = chart_exhibit(r, key, HALF_W, CH_H, f"story_{key}")
        if ex is None and key == "asset_quality":  # Screener shows no NPA series for this lender
            ex = _shareholding(r)
        if ex is None:
            ex = r.ex.make({"pb_band": "Price to book at each fiscal year-end vs its median"}.get(key, key),
                           r.img(None, HALF_W, CH_H), "yfinance, Screener.in")
        cells.append(ex)
    out += [pair(cells[0], cells[1]), pair(cells[2], cells[3]), pair(cells[4], cells[5])]
    return out
