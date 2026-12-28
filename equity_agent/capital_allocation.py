"""Capital allocation for non-financial companies: how cash from operations (CFO) was used, by reported year, from
Screener's reported cash-flow lines only (``fin.lines``), with an exact identity:

    CFO = capex + acquisitions + net treasury investments + other investing (residual of CFI)
          + dividends + lease principal + net debt repaid + interest paid + equity raised (negative use)
          + other financing incl. buybacks (residual of CFF) + net change in cash (CFO + CFI + CFF)

Every use is an outflow shown as a positive number. Net debt repaid = gross repayment of borrowings - proceeds from
borrowings (negative: net new borrowing); equity raised = - proceeds from shares. Screener has no buyback line (TCS's
buybacks sit in "Other financing items"), so buybacks are inside the other-financing residual. Shares of CFO are
n/a (None) when CFO <= 0, which includes a year without a reported cash flow statement (CFO, CFI and CFF all 0, the
``checks._cash_conversion`` rule).

The window is the last ``WINDOW_YEARS`` reported years (a presentation window, not a market input): totals, shares
of the total CFO and the window return on incremental invested capital = (NOPAT_last - NOPAT_first) / (IC_last -
IC_first) over the window's first and last year, on ``ratios.extended`` NOPAT and operating invested capital (None
when either NOPAT is missing or invested capital did not grow). Operating leverage (DOL, incremental EBITDA margin,
3-year ROIIC) is ``ratios.operating_leverage``. The Capital Allocation sheet writes the same rows as live formulas
(tests/test_capital_allocation_sheet.py)."""
from __future__ import annotations

from typing import Dict, List, Optional

from .ratios import extended, operating_leverage

WINDOW_YEARS = 5

USE_KEYS = ("capex", "acquisitions", "net_investments", "other_investing", "dividends", "lease_principal",
            "net_debt_repaid", "interest_paid", "equity_raised", "other_financing", "net_change_in_cash")
DETAIL_KEYS = ("investments_purchased", "investments_sold", "repayment", "proceeds_from_borrowings")
ROW_LABELS = {
    "cfo": "Cash from operations (CFO)",
    "capex": "Capex (fixed assets purchased)",
    "acquisitions": "Acquisitions (companies, subsidiaries, group cos)",
    "investments_purchased": "Treasury investments purchased (reported)",
    "investments_sold": "Treasury investments sold (reported)",
    "net_investments": "Net treasury investments (purchased - sold)",
    "other_investing": "Other investing (residual of CFI)",
    "dividends": "Dividends paid",
    "lease_principal": "Lease principal repaid",
    "repayment": "Repayment of borrowings, gross (reported)",
    "proceeds_from_borrowings": "Proceeds from borrowings (reported)",
    "net_debt_repaid": "Net debt repaid (repayment - new borrowing)",
    "interest_paid": "Interest paid (financing cash flow)",
    "equity_raised": "Equity raised (negative use: - proceeds from shares)",
    "other_financing": "Other financing incl. buybacks (residual of CFF)",
    "net_change_in_cash": "Net change in cash (CFO + CFI + CFF)",
}
SHORT_LABELS = {  # chart and bullet names
    "cfo": "Cash from operations", "capex": "Capex", "acquisitions": "Acquisitions", "net_investments": "Net treasury investments",
    "other_investing": "Other investing", "dividends": "Dividends", "lease_principal": "Lease principal",
    "net_debt_repaid": "Net debt repaid", "interest_paid": "Interest paid", "equity_raised": "Equity raised",
    "other_financing": "Other financing incl. buybacks", "net_change_in_cash": "Change in cash",
}

Series = List[Optional[float]]


def _cr(x: float) -> str:
    return f"₹{x:,.0f} Cr" if round(x) != 0 else "₹0 Cr"


def _pct(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def window_start(n: int) -> int:
    """Index of the window's first reported year (the last ``WINDOW_YEARS`` of ``n`` reported years)."""
    return max(0, n - WINDOW_YEARS)


def window_roiic(nopat: Series, ic: Series, first: int, last: int) -> Optional[float]:
    """(NOPAT_last - NOPAT_first) / (IC_last - IC_first); None when a NOPAT is missing or IC did not grow."""
    if first >= last or None in (nopat[first], nopat[last], ic[first], ic[last]) or ic[last] - ic[first] <= 0:
        return None
    return (nopat[last] - nopat[first]) / (ic[last] - ic[first])


def capital_allocation(res) -> dict:
    """Uses of CFO by reported year, the cumulative window and computed summary lines (module docstring)."""
    f = res.fin
    L, n = f.lines, f.n
    rows: Dict[str, List[float]] = {"cfo": list(L["cfo"])}
    rows["capex"] = list(L["capex"])
    rows["acquisitions"] = list(L["acquisitions"])
    rows["investments_purchased"] = list(L["investments_purchased"])
    rows["investments_sold"] = list(L["investments_sold"])
    rows["net_investments"] = [p - s for p, s in zip(L["investments_purchased"], L["investments_sold"])]
    rows["other_investing"] = [-cfi - c - a - ni for cfi, c, a, ni in
                               zip(L["cfi"], rows["capex"], rows["acquisitions"], rows["net_investments"])]
    rows["dividends"] = list(L["dividends_paid"])
    rows["lease_principal"] = list(L["lease_repaid"])
    rows["repayment"] = list(L["repayment_of_borrowings"])
    rows["proceeds_from_borrowings"] = list(L["proceeds_from_borrowings"])
    rows["net_debt_repaid"] = [r - p for r, p in zip(rows["repayment"], rows["proceeds_from_borrowings"])]
    rows["interest_paid"] = list(L["interest_paid_fin"])
    rows["equity_raised"] = [-p for p in L["proceeds_from_shares"]]
    rows["other_financing"] = [-cff - d - lp - nd - ip - eq for cff, d, lp, nd, ip, eq in
                               zip(L["cff"], rows["dividends"], rows["lease_principal"], rows["net_debt_repaid"],
                                   rows["interest_paid"], rows["equity_raised"])]
    rows["net_change_in_cash"] = [o + i + c for o, i, c in zip(L["cfo"], L["cfi"], L["cff"])]
    cfo = rows["cfo"]
    cf_reported = [any(L[k][i] for k in ("cfo", "cfi", "cff")) for i in range(n)]
    shares = {k: [rows[k][i] / cfo[i] if cfo[i] > 0 else None for i in range(n)] for k in USE_KEYS}
    gap = [cfo[i] - sum(rows[k][i] for k in USE_KEYS) for i in range(n)]

    k0 = window_start(n)
    totals = {k: sum(rows[k][k0:]) for k in ("cfo", *USE_KEYS, *DETAIL_KEYS)}
    w_shares = {k: (totals[k] / totals["cfo"] if totals["cfo"] > 0 else None) for k in USE_KEYS}
    ext = extended(res)
    w_roiic = window_roiic(ext["nopat"], ext["invested_capital"], k0, n - 1)
    ol = operating_leverage(res, ext)
    latest = {key: ol[key][n - 1] for key in ol}
    window = {"first": f.year_labels[k0], "last": f.year_labels[-1], "first_year": f.years[k0],
              "last_year": f.years[-1], "years": n - k0, "totals": totals, "shares_of_cfo": w_shares,
              "roiic": w_roiic}
    out = {"years": list(f.year_labels), "rows": rows, "cf_reported": cf_reported, "shares_of_cfo": shares,
           "identity_gap": gap, "window": window, "latest": {"year": f.year_labels[-1], **latest}}
    out["text"] = summary_lines(out)
    return out


def summary_block(ca: dict) -> dict:
    """The run summary's ``capital_allocation`` block: window totals and shares of CFO, window ROIIC and the latest
    reported year's operating leverage."""
    r = lambda x, d=6: None if x is None else round(x, d)
    w, lat = ca["window"], ca["latest"]
    return {"window": {"first": w["first"], "last": w["last"], "years": w["years"]},
            "totals_cr": {k: r(w["totals"][k], 2) for k in ("cfo", *USE_KEYS)},
            "shares_of_cfo": {k: r(v) for k, v in w["shares_of_cfo"].items()},
            "roiic": r(w["roiic"]), "latest_year": lat["year"], "dol_latest": r(lat["dol"]),
            "incremental_ebitda_margin_latest": r(lat["incremental_ebitda_margin"]),
            "roiic_3y_latest": r(lat["roiic_3y"])}


def summary_lines(ca: dict) -> List[str]:
    """Computed bullets: window CFO and its largest uses, debt and equity, window ROIIC, latest operating leverage."""
    w, lat = ca["window"], ca["latest"]
    span = f"{w['first']}-{w['last']}"
    t, s = w["totals"], w["shares_of_cfo"]
    out = []
    if t["cfo"] > 0:
        top = sorted((k for k in USE_KEYS if t[k] > 0), key=lambda k: -t[k])[:3]
        uses = ", ".join(f"{SHORT_LABELS[k].lower()} {_pct(s[k])}" for k in top)
        out.append(f"Over {span}, cash from operations totalled {_cr(t['cfo'])}; the largest uses (share of that "
                   f"CFO) were {uses}.")
    else:
        out.append(f"Over {span}, cash from operations totalled {_cr(t['cfo'])}, which is not positive, so the shares "
                   "of CFO are n/a.")
    nd, eq, nc = t["net_debt_repaid"], -t["equity_raised"], t["net_change_in_cash"]
    debt = (f"net debt repaid {_cr(nd)}" if nd > 0 else f"net new borrowing {_cr(-nd)}" if nd < 0
            else "no net change in borrowing")
    out.append(f"Financing over {span}: {debt}, equity raised {_cr(eq)}, dividends {_cr(t['dividends'])}; cash "
               f"{'rose' if nc > 0 else 'fell' if nc < 0 else 'was unchanged'}"
               f"{f' by {_cr(abs(nc))}' if round(nc) != 0 else ''}.")
    out.append(f"Return on incremental invested capital {span} (change in NOPAT / change in operating invested "
               f"capital): {_pct(w['roiic'])}" + (" (invested capital did not grow or NOPAT is n/a)."
                                                  if w["roiic"] is None else "."))
    dol = "n/a" if lat["dol"] is None else f"{lat['dol']:.1f}x"
    out.append(f"In {lat['year']}, revenue growth was {_pct(lat['sales_growth'])} and operating EBIT growth "
               f"{_pct(lat['ebit_growth'])} (degree of operating leverage {dol}); the incremental EBITDA margin was "
               f"{_pct(lat['incremental_ebitda_margin'])} and the 3-year ROIIC {_pct(lat['roiic_3y'])}.")
    return out
