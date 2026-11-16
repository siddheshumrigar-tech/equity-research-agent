"""First forecast year (FY1) anchored on the quarters already reported.

FY1 revenue = year-to-date revenue + last year's remaining quarters x (1 + year-to-date YoY growth), so last year's
seasonality is kept. FY1 EBITDA = year-to-date EBITDA + remaining revenue x year-to-date EBITDA margin. The anchor
exists only when at least one FY1 quarter is reported with its year-earlier quarter, and every remaining quarter of
last year is reported; otherwise the driver value is used. A sourced analyst override still wins (``drivers.py``).

The Excel Quarterly sheet writes the same calculation as formulas and the Drivers sheet links FY1 to it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

_LAB = re.compile(r"([A-Za-z]{3})\w*\s+(\d{4})")
QUARTERS_SHOWN = 12  # quarters on the Excel Quarterly sheet
RECONCILE_TOL = 0.02  # last year's four quarters vs its annual revenue


def prior_label(label: str) -> Optional[str]:
    """'Sep 2026' -> 'Sep 2025'."""
    m = _LAB.match(label.strip())
    return f"{m.group(1)} {int(m.group(2)) - 1}" if m else None


@dataclass
class FY1Anchor:
    fy: int  # fiscal year being forecast, e.g. 2027
    reported: List[str]  # FY1 quarters reported (chronological)
    prior: List[str]  # the same quarters a year earlier
    remaining: List[str]  # last year's quarters not yet reported for FY1
    ytd_sales: float
    ytd_ebitda: float
    prior_sales: float
    remaining_ly_sales: float
    base_sales: float  # last reported annual revenue (FY0)
    fy0_quarters_sales: float  # sum of FY0's four quarters (reconciliation with base_sales)

    @property
    def n(self) -> int:
        return len(self.reported)

    @property
    def ytd_growth(self) -> float:
        return self.ytd_sales / self.prior_sales - 1

    @property
    def ytd_margin(self) -> float:
        return self.ytd_ebitda / self.ytd_sales

    @property
    def remaining_sales(self) -> float:
        return self.remaining_ly_sales * (1 + self.ytd_growth)

    @property
    def remaining_ebitda(self) -> float:
        return self.remaining_sales * self.ytd_margin

    @property
    def sales(self) -> float:
        return self.ytd_sales + self.remaining_sales

    @property
    def ebitda(self) -> float:
        return self.ytd_ebitda + self.remaining_ebitda

    @property
    def growth(self) -> float:
        return self.sales / self.base_sales - 1

    @property
    def margin(self) -> float:
        return self.ebitda / self.sales

    @property
    def growth_scale(self) -> float:
        """Share of a full-year growth offset that falls on the unreported quarters: remaining LY / FY0 revenue."""
        return self.remaining_ly_sales / self.base_sales

    @property
    def margin_scale(self) -> float:
        """Share of a margin offset that falls on the unreported quarters: FY1E remaining / FY1E revenue."""
        return self.remaining_sales / self.sales


def fy1_anchor(fin) -> Tuple[Optional[FY1Anchor], List[str]]:
    """(anchor, notes). ``anchor`` is None when the reported quarters cannot anchor FY1."""
    q, labs = fin.quarters, fin.quarter_labels
    fy0, fy1 = fin.years[-1], fin.years[-1] + 1
    label = f"FY{fy1 % 100:02d}"
    if not q or not labs or "sales" not in q or "ebitda" not in q:
        return None, [f"{label}E: no quarterly results, so the year is not anchored on reported quarters."]
    pos = {lab: i for i, lab in enumerate(labs)}
    get = lambda key, lab: (q[key][pos[lab]] if lab in pos and pos[lab] < len(q[key]) else None)
    ok = lambda lab: get("sales", lab) is not None and get("ebitda", lab) is not None
    reported = [lab for lab in labs if fin.quarter_fy(lab) == fy1 and ok(lab)]
    if not reported:
        return None, []  # nothing reported yet: the driver value is used
    fy0_q = [lab for lab in labs if fin.quarter_fy(lab) == fy0]
    prior = [prior_label(lab) for lab in reported]
    months = {lab[:3] for lab in reported}
    remaining = [lab for lab in fy0_q if lab[:3] not in months]
    if (len(fy0_q) != 4 or any(p not in fy0_q for p in prior) or not all(ok(lab) for lab in fy0_q)
            or len(reported) + len(remaining) != 4):
        return None, [f"{label}E: last year's quarters are incomplete, so the year is not anchored on the "
                      f"{len(reported)} reported quarter{'' if len(reported) == 1 else 's'}."]
    s = lambda labels, key="sales": sum(get(key, lab) for lab in labels)
    a = FY1Anchor(fy=fy1, reported=reported, prior=prior, remaining=remaining, ytd_sales=s(reported),
                  ytd_ebitda=s(reported, "ebitda"), prior_sales=s(prior), remaining_ly_sales=s(remaining),
                  base_sales=fin.lines["sales"][-1], fy0_quarters_sales=s(fy0_q))
    if a.prior_sales <= 0 or a.ytd_sales <= 0 or a.base_sales <= 0:
        return None, [f"{label}E: reported quarters have no positive revenue base; the driver value is used."]
    notes = []
    gap = a.fy0_quarters_sales / a.base_sales - 1
    if abs(gap) > RECONCILE_TOL:
        notes.append(f"FY{fy0 % 100:02d} quarters add up to {gap:+.1%} vs annual revenue; {label}E growth is measured "
                     "on the annual figure.")
    return a, notes
