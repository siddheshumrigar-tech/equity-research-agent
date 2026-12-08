"""Sourced lender inputs from the host agent: the optional bank build and the bank-group sum of the parts.

``<SYMBOL>_analyst_inputs.json`` for a lender (every entry carries a ``source``, as for industrial companies)::

    {
      "symbol": "HDFCBANK", "prepared_by": "...", "as_of": "2026-12-04",
      "bank_build": {
        "basis": "standalone",                       # must be the view the model uses
        "rationale": "...",
        "kpis": {
          "advances":            {"history": {"FY24": 2484862, "FY25": 2619609, "FY26": 2840000},
                                  "growth":  {"FY27": 0.11, "FY28": 0.12, "FY29": 0.12, "FY30": 0.12, "FY31": 0.12},
                                  "source": {...}},
          "net_interest_margin": {"history": {...}, "forecast": {"FY27": 0.035, ...}, "source": {...}},
          "cost_to_income":      {"history": {...}, "forecast": {...}, "source": {...}},
          "credit_cost":         {"history": {...}, "forecast": {...}, "source": {...}}
        },
        "info": {"casa_ratio": {"history": {...}, "source": {...}},          # information only: no number changes
                 "capital_adequacy": {...}, "slippages": {...}}
      },
      "bank_group": {
        "investment_in_subsidiaries_cost_cr": {"value": 12000, "source": {...}},
        "subsidiary_dividends_cr": {"value": 1500, "source": {...}},
        "holding_company_discount": {"value": 0.20, "source": {...}},
        "subsidiaries": [{"name": "HDFC Life", "stake": 0.503, "listed": true, "value_cr": 160000, "source": {...}},
                         {"name": "HDB Financial", "stake": 0.745, "listed": false, "value_cr": 60000,
                          "method": "2.5x FY26 book", "source": {...}}]
      },
      "terminal": {"growth": 0.05, ...}, "catalysts": [...], "guidance": [...], "promoter_pledge": {...}
    }

Units: advances in Rs Cr at the year end; margins, ratios and growth as decimals (0.035, not 3.5). ``credit_cost``
is provisions / average advances; ``cost_to_income`` is operating costs / (net interest income + other income).
``value_cr`` of a subsidiary is the value of 100% of its equity (the market capitalisation when it is listed).
A listed subsidiary may give its NSE ``symbol`` (e.g. ``"HDFCLIFE"``) instead of ``value_cr``: the market cap is
then read from the subsidiary's Screener page (cached, or live when online; ``resolve_listed_values``) and noted in
the source text. Offline with no cached page the run stops (``NetworkError``, exit 5): the value is never guessed.

When the build is supplied, loan growth, NIM, cost to income and credit cost replace the core drivers, and the
bull / bear cases stress credit cost and cost to income separately. Reconciliation (``reconcile``): the build's
base-year net interest income and pre-provision profit must tie to the reported figures within the tolerances in
config ``bank.build``, or the build is rejected (exit 6).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from ..analyst_inputs import AnalystInputs, _is_num, parse_analyst_inputs, source_errors, source_text
from ..drivers import Driver, Override
from ..errors import InputValidationError, NetworkError
from .drivers import BankDrivers
from .financials import BankFinancials

MODEL_KPIS = {  # key -> (label, forecast field, allowed range of a value, unit)
    "advances": ("Advances (year end)", "growth", (1.0, 1e9), "Rs Cr"),
    "net_interest_margin": ("Net interest margin", "forecast", (0.0, 0.30), "%"),
    "cost_to_income": ("Cost to income", "forecast", (0.05, 1.5), "%"),
    "credit_cost": ("Credit cost (provisions / average advances)", "forecast", (-0.02, 0.20), "%"),
}
FORECAST_RANGES = {"advances": (-0.5, 1.0)}  # loan growth
INFO_KPIS = {"casa_ratio": ("CASA ratio", (0.0, 1.0)), "capital_adequacy": ("Capital adequacy ratio", (0.0, 1.0)),
             "slippages": ("Slippages (% of opening advances)", (0.0, 1.0))}
NOT_FOR_LENDERS = {
    "driver_overrides": "driver_overrides name industrial drivers; for a lender supply bank_build",
    "revenue_build": "revenue_build is for non-financial companies; for a lender supply bank_build",
    "sotp": "sotp values operating segments on EV/EBITDA; for a lender group supply bank_group",
    "peers": "an analyst peer set is not used for lenders in this version (peers are a cross-check only)",
    "segments": "segments are not used for lenders",
}


def _year(label) -> Optional[str]:
    s = str(label or "").strip().upper().rstrip("AE")
    return s if len(s) == 4 and s.startswith("FY") and s[2:].isdigit() else None


def _series_errors(where: str, block, lo: float, hi: float, need: List[str], what: str) -> List[str]:
    if not isinstance(block, dict) or not block:
        return [f"{where}: {what} is required as {{'FY26': value, ...}}."]
    errs = []
    keys = {_year(k): v for k, v in block.items()}
    if None in keys:
        errs.append(f"{where}: year labels must look like FY26.")
    for y in need:
        if y not in keys:
            errs.append(f"{where}: {what} for {y} is missing.")
    for y, v in keys.items():
        if not _is_num(v) or not lo <= v <= hi:
            errs.append(f"{where}: {y} value {v!r} outside {lo:g}..{hi:g} (ratios and growth are decimals, "
                        "advances are in Rs Cr).")
    return errs


def validate_bank_build(block, hist_labels: List[str], fc_labels: List[str], min_history: int = 3) -> List[str]:
    """Schema errors of a ``bank_build`` block. ``hist_labels``: reported fiscal years (FY15 ...), ``fc_labels``:
    the forecast years (FY27 ...), both without the A / E suffix."""
    if not isinstance(block, dict):
        return ["bank_build must be an object (basis, kpis, info)."]
    errs: List[str] = []
    if block.get("basis") not in ("standalone", "consolidated"):
        errs.append("bank_build.basis must be 'standalone' or 'consolidated' (the figures the KPIs refer to).")
    kpis = block.get("kpis")
    if not isinstance(kpis, dict):
        return errs + ["bank_build.kpis must be an object with advances, net_interest_margin, cost_to_income and "
                       "credit_cost."]
    need_hist = hist_labels[-min_history:]
    for key, (label, fc_field, (lo, hi), _) in MODEL_KPIS.items():
        where = f"bank_build.kpis.{key}"
        e = kpis.get(key)
        if not isinstance(e, dict):
            errs.append(f"{where}: required ({label}).")
            continue
        errs += _series_errors(where, e.get("history"), lo, hi, need_hist,
                               f"history (at least {min_history} reported years to {hist_labels[-1]})")
        extra = [k for k in (e.get("history") or {}) if _year(k) and _year(k) not in hist_labels]
        if extra:
            errs.append(f"{where}: history years {', '.join(map(str, extra))} are not reported years on Screener.")
        flo, fhi = FORECAST_RANGES.get(key, (lo, hi))
        errs += _series_errors(where, e.get(fc_field), flo, fhi, fc_labels,
                               f"'{fc_field}' (a value for every forecast year)")
        errs += source_errors(e.get("source"), where)
    unknown = [k for k in kpis if k not in MODEL_KPIS]
    if unknown:
        errs.append(f"bank_build.kpis: unknown KPI(s) {', '.join(unknown)}; information-only items go in "
                    f"bank_build.info ({', '.join(INFO_KPIS)}).")
    info = block.get("info") or {}
    if not isinstance(info, dict):
        errs.append("bank_build.info must be an object.")
        info = {}
    for key, e in info.items():
        where = f"bank_build.info.{key}"
        if key not in INFO_KPIS:
            errs.append(f"{where}: unknown item; allowed: {', '.join(INFO_KPIS)}.")
            continue
        lo, hi = INFO_KPIS[key][1]
        if not isinstance(e, dict):
            errs.append(f"{where}: must be an object (history, source).")
            continue
        errs += _series_errors(where, e.get("history"), lo, hi, need_hist,
                               f"history (at least {min_history} reported years to {hist_labels[-1]})")
        errs += source_errors(e.get("source"), where)
    return errs


def validate_bank_group(block) -> List[str]:
    if not isinstance(block, dict):
        return ["bank_group must be an object (investment_in_subsidiaries_cost_cr, subsidiary_dividends_cr, "
                "holding_company_discount, subsidiaries)."]
    errs: List[str] = []
    for key, lo, hi, what in (("investment_in_subsidiaries_cost_cr", 0.0, 1e8, "Rs Cr, the carrying cost in the "
                               "standalone balance sheet"),
                              ("subsidiary_dividends_cr", 0.0, 1e7, "Rs Cr, dividends from subsidiaries in "
                               "standalone other income of the last reported year"),
                              ("holding_company_discount", 0.0, 0.9, "a decimal, 0.20 = 20%")):
        e = block.get(key)
        where = f"bank_group.{key}"
        if not isinstance(e, dict) or not _is_num(e.get("value")) or not lo <= e["value"] <= hi:
            errs.append(f"{where}: required as {{'value': number, 'source': {{...}}}} ({what}).")
            continue
        errs += source_errors(e.get("source"), where)
    subs = block.get("subsidiaries")
    if not isinstance(subs, list) or not subs:
        return errs + ["bank_group.subsidiaries must list at least one subsidiary."]
    for i, s in enumerate(subs):
        where = f"bank_group.subsidiaries[{i}]"
        if not isinstance(s, dict):
            errs.append(f"{where}: must be an object.")
            continue
        if not str(s.get("name", "")).strip():
            errs.append(f"{where}: name is required.")
        if not (_is_num(s.get("stake")) and 0 < s["stake"] <= 1):
            errs.append(f"{where}: stake (the bank's economic interest, 0-1) is required.")
        sym = s.get("symbol")
        if sym is not None and not (isinstance(sym, str) and sym.strip()):
            errs.append(f"{where}: symbol must be the subsidiary's NSE symbol (a non-empty string).")
        elif sym is not None and s.get("listed") is not True:
            errs.append(f"{where}: symbol is only for a listed subsidiary (its market cap is fetched from Screener).")
        fetch = s.get("listed") is True and isinstance(sym, str) and sym.strip() and s.get("value_cr") is None
        if not fetch and not (_is_num(s.get("value_cr")) and s["value_cr"] >= 0):
            errs.append(f"{where}: value_cr (value of 100% of the equity, Rs Cr; the market capitalisation when "
                        "listed) is required, or 'symbol' for a listed subsidiary.")
        if not isinstance(s.get("listed"), bool):
            errs.append(f"{where}: listed must be true or false.")
        elif not s["listed"] and not str(s.get("method", "")).strip():
            errs.append(f"{where}: an unlisted subsidiary needs 'method' (how value_cr was derived).")
        errs += source_errors(s.get("source"), where)
    return errs


@dataclass
class LenderInputs:
    symbol: str
    common: AnalystInputs  # terminal growth, catalysts, guidance, promoter pledge (the shared blocks)
    bank_build: Optional[dict] = None
    bank_group: Optional[dict] = None
    consensus: Optional[dict] = None
    path: str = ""

    @property
    def terminal_growth(self) -> Optional[float]:
        return self.common.terminal_growth

    @property
    def promoter_pledge(self) -> Optional[dict]:
        return self.common.promoter_pledge

    def guidance_record(self) -> List[dict]:
        return self.common.guidance_record()

    @property
    def catalysts(self) -> List[dict]:
        """Sourced catalysts (the shared block), shown in the report's risks and catalysts section."""
        return list(self.common.catalysts)

    @property
    def segments(self) -> List[dict]:
        """Always empty: segments are rejected for a lender (the report sections shared with industrial
        companies read this attribute)."""
        return []

    def entries(self) -> List[dict]:
        """Flat list of the inputs (research pack; later the Excel 'Analyst Inputs' sheet and the PDF)."""
        out = []
        b = self.bank_build or {}
        for key, e in (b.get("kpis") or {}).items():
            label, fc_field, _, unit = MODEL_KPIS[key]
            fc = list((e.get(fc_field) or {}).items())
            out.append({"item": f"Bank build: {label}" + (" growth" if key == "advances" else ""),
                        "value": f"{fc[0][1]:.2%} -> {fc[-1][1]:.2%}", "model": None, "unit": "%",
                        "rationale": f"forecast {fc[0][0]}-{fc[-1][0]}; history to {list(e['history'])[-1]} in "
                                     f"{unit}", "source": source_text(e["source"])})
        for key, e in (b.get("info") or {}).items():
            hist = list(e["history"].items())
            out.append({"item": f"Bank build (information): {INFO_KPIS[key][0]}", "value": hist[-1][1],
                        "model": None, "unit": "%", "rationale": f"{hist[-1][0]}; changes no number",
                        "source": source_text(e["source"]), "changes_model": False})
        g = self.bank_group or {}
        for key, label, unit in (("investment_in_subsidiaries_cost_cr", "Investment in subsidiaries at cost",
                                  "Rs Cr"), ("subsidiary_dividends_cr", "Dividends from subsidiaries", "Rs Cr"),
                                 ("holding_company_discount", "Holding-company discount", "%")):
            if key in g:
                out.append({"item": f"Bank group: {label}", "value": g[key]["value"], "model": None, "unit": unit,
                            "rationale": g[key].get("note", ""), "source": source_text(g[key]["source"])})
        for s in g.get("subsidiaries") or []:
            out.append({"item": f"Bank group: {s['name']}", "value": s["value_cr"], "model": None,
                        "unit": f"Rs Cr for 100%; stake {s['stake']:.1%}",
                        "rationale": "market value (listed)" if s["listed"] else s.get("method", ""),
                        "source": source_text(s["source"]) + (f" {s['value_note']}" if s.get("value_note") else "")})
        if self.consensus:
            c = self.consensus
            tgt = c.get("target_price") if c.get("target_price") is not None else c.get("target")
            n_a = c.get("analyst_count") if c.get("analyst_count") is not None else c.get("analysts")
            val_txt = f"Rs {float(tgt):,.0f}" if tgt is not None else "estimates only"
            note_bits = [f"{n_a} analysts" if n_a else "", f"as of {c['as_of']}" if c.get("as_of") else "",
                         "comparison only; changes no model number"]
            out.append({"item": "Street consensus", "value": val_txt, "model": None,
                        "unit": "Rs / share & estimates",
                        "rationale": "; ".join(x for x in note_bits if x),
                        "source": source_text(c["source"]), "changes_model": False, "kind": "consensus"})
        for e in out:
            e.setdefault("changes_model", True)
            e.setdefault("kind", "input")
        return out + self.common.entries()


def load_lender_inputs(path, symbol: str, hist_labels: List[str], fc_labels: List[str],
                       min_history: int = 3) -> Optional[LenderInputs]:
    """Read and validate a lender's analyst inputs (None when the file does not exist). Schema errors raise
    ``InputValidationError`` (exit 6); the reconciliation against reported figures runs in ``make_build``."""
    p = Path(path)
    if not p.exists():
        return None
    if p.name.lower().endswith(".draft.json"):
        raise InputValidationError(f"{p.name} is a draft and is never read as analyst inputs.")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise InputValidationError(f"{p.name} is not valid JSON: {exc}") from exc
    return parse_lender_inputs(data, symbol, hist_labels, fc_labels, min_history, str(p))


def parse_lender_inputs(data, symbol: str, hist_labels: List[str], fc_labels: List[str], min_history: int = 3,
                        path: str = "") -> LenderInputs:
    if not isinstance(data, dict):
        raise InputValidationError("analyst_inputs must be a JSON object.")
    errs = [f"{key}: {why}." for key, why in NOT_FOR_LENDERS.items() if data.get(key)]
    if (data.get("terminal") or {}).get("ronic") is not None:
        errs.append("terminal.ronic does not apply to a lender (residual income has no RONIC); give terminal.growth "
                    "only.")
    if data.get("bank_build") is not None:
        errs += validate_bank_build(data["bank_build"], hist_labels, fc_labels, min_history)
    if data.get("bank_group") is not None:
        errs += validate_bank_group(data["bank_group"])
    if data.get("consensus") is not None:
        from .consensus import validate_lender_consensus

        errs += validate_lender_consensus(data["consensus"])
    shared = {k: v for k, v in data.items()
              if k not in ("bank_build", "bank_group", "consensus") and k not in NOT_FOR_LENDERS}
    try:
        common = parse_analyst_inputs(shared, symbol, path)
    except InputValidationError as exc:
        errs += [line.strip(" -") for line in str(exc).splitlines()[1:]]
        common = None
    if errs:
        raise InputValidationError("analyst_inputs.json failed validation:\n  - " + "\n  - ".join(errs))
    return LenderInputs(symbol=symbol.upper(), common=common, bank_build=data.get("bank_build"),
                        bank_group=data.get("bank_group"),
                        consensus=dict(data["consensus"]) if data.get("consensus") else None, path=path)


# --------------------------------------------------------------------------- #
# bank build
# --------------------------------------------------------------------------- #
@dataclass
class BankBuild:
    basis: str
    labels: List[str]  # forecast years, FY27E ...
    base_year: str  # FY26
    advances_history: Dict[str, float]
    advances_base: float
    advances_share: float  # advances / total assets in the base year, held in the forecast
    loan_growth: List[float]
    nim_history: Dict[str, float]
    nim: List[float]
    nim_calibration: float  # reported NII / (base-year NIM x average total assets)
    cost_to_income_history: Dict[str, float]
    cost_to_income: List[float]
    credit_cost_history: Dict[str, float]
    credit_cost: List[float]
    info: Dict[str, dict]
    sources: Dict[str, str]
    reconciliation: dict
    rationale: str = ""
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"provided": True, "basis": self.basis, "base_year": self.base_year, "forecast_years": self.labels,
                "advances": {"history_cr": self.advances_history, "growth": self.loan_growth,
                             "share_of_total_assets": self.advances_share},
                "net_interest_margin": {"history": self.nim_history, "forecast": self.nim,
                                        "calibration_to_total_assets": self.nim_calibration},
                "cost_to_income": {"history": self.cost_to_income_history, "forecast": self.cost_to_income},
                "credit_cost": {"history": self.credit_cost_history, "forecast": self.credit_cost},
                "information_only": self.info, "sources": self.sources, "reconciliation": self.reconciliation,
                "rationale": self.rationale, "warnings": list(self.warnings)}


def _norm(block: dict) -> Dict[str, float]:
    return {_year(k): float(v) for k, v in block.items()}


def make_build(fin: BankFinancials, block: dict, fc_labels: List[str], cfg: dict) -> BankBuild:
    """Reconcile a validated ``bank_build`` block with the reported figures and return the build.

    Base year = last reported year (FY0), AA = average total assets, ADV = average advances:
      calibration  k  = NII_0 / (NIM_0 x AA_0)                                 must be inside ``nim_assets_band``
      PPOP (build)    = (NII_0 + other income_0) x (1 - cost to income_0)
      PPOP (reported) = PBT_0 - exceptional items_0 + credit cost_0 x ADV_0     gap within ``ppop_tolerance``
    Anything outside raises ``InputValidationError`` (exit 6)."""
    bc = cfg["bank"]["build"]
    L = fin.lines
    view = fin.view
    errs: List[str] = []
    if block["basis"] != view:
        errs.append(f"bank_build.basis is '{block['basis']}' but the model uses Screener's {view} figures; give "
                    f"{view} KPIs.")
    k = block["kpis"]
    y0 = fin.year_labels[-1].rstrip("A")
    y1 = fin.year_labels[-2].rstrip("A")
    adv_h, nim_h = _norm(k["advances"]["history"]), _norm(k["net_interest_margin"]["history"])
    ci_h, cc_h = _norm(k["cost_to_income"]["history"]), _norm(k["credit_cost"]["history"])
    ta0, ta1 = L["total_assets"][-1], L["total_assets"][-2]
    avg_assets = (ta0 + ta1) / 2
    adv0, avg_adv = adv_h[y0], (adv_h[y0] + adv_h[y1]) / 2
    share = adv0 / ta0
    lo, hi = bc["advances_share_band"]
    if not lo <= share <= hi:
        errs.append(f"bank_build: {y0} advances Rs {adv0:,.0f} Cr are {share:.0%} of reported total assets "
                    f"(Rs {ta0:,.0f} Cr); expected {lo:.0%}-{hi:.0%}. Check the unit (Rs Cr) and the basis.")
    nii0, oi0 = L["nii"][-1], L["other_income_normal"][-1]
    calib = nii0 / (nim_h[y0] * avg_assets) if nim_h[y0] > 0 else float("inf")
    lo, hi = bc["nim_assets_band"]
    if not lo <= calib <= hi:
        errs.append(f"bank_build: {y0} NIM {nim_h[y0]:.2%} x average total assets Rs {avg_assets:,.0f} Cr gives net "
                    f"interest income Rs {nim_h[y0] * avg_assets:,.0f} Cr against Rs {nii0:,.0f} Cr reported (ratio "
                    f"{calib:.2f}; allowed {lo:.2f}-{hi:.2f}). The margin does not tie to the reported figures.")
    ppop_build = (nii0 + oi0) * (1 - ci_h[y0])
    ppop_rep = L["pbt"][-1] - L["exceptional_items"][-1] + cc_h[y0] * avg_adv
    tol = float(bc["ppop_tolerance"])
    gap = ppop_build / ppop_rep - 1 if ppop_rep > 0 else float("inf")
    if abs(gap) > tol:
        errs.append(f"bank_build: {y0} pre-provision profit from the build, (net interest income + other income) x "
                    f"(1 - cost to income) = Rs {ppop_build:,.0f} Cr, differs {gap:+.1%} from reported profit before "
                    f"tax and exceptional items + credit cost x average advances = Rs {ppop_rep:,.0f} Cr (limit "
                    f"{tol:.0%}). Cost to income and credit cost do not tie to the reported figures.")
    if errs:
        raise InputValidationError("analyst_inputs.json bank_build failed reconciliation:\n  - " + "\n  - ".join(errs))
    years = [lab.rstrip("E") for lab in fc_labels]
    fc = lambda key, fld: [_norm(k[key][fld])[y] for y in years]
    info = {key: {"label": INFO_KPIS[key][0], "history": _norm(e["history"]), "source": source_text(e["source"])}
            for key, e in (block.get("info") or {}).items()}
    recon = {"base_year": y0, "average_total_assets_cr": avg_assets, "average_advances_cr": avg_adv,
             "net_interest_income_reported_cr": nii0, "nim_x_average_assets_cr": nim_h[y0] * avg_assets,
             "nim_calibration": calib, "nim_calibration_band": list(bc["nim_assets_band"]),
             "ppop_build_cr": ppop_build, "ppop_reported_basis_cr": ppop_rep, "ppop_gap": gap,
             "ppop_tolerance": tol,
             "implied_operating_costs_cr": (nii0 + oi0) * ci_h[y0], "implied_provisions_cr": cc_h[y0] * avg_adv,
             "reported_expenses_incl_depreciation_cr": L["operating_cost"][-1]}
    return BankBuild(basis=view, labels=list(fc_labels), base_year=y0, advances_history=adv_h, advances_base=adv0,
                     advances_share=share, loan_growth=fc("advances", "growth"), nim_history=nim_h,
                     nim=fc("net_interest_margin", "forecast"), nim_calibration=calib, cost_to_income_history=ci_h,
                     cost_to_income=fc("cost_to_income", "forecast"), credit_cost_history=cc_h,
                     credit_cost=fc("credit_cost", "forecast"), info=info,
                     sources={key: source_text(k[key]["source"]) for key in MODEL_KPIS},
                     reconciliation=recon, rationale=str(block.get("rationale", "")))


def apply_bank_build(drivers: BankDrivers, build: BankBuild, cfg: dict) -> None:
    """The build replaces the core drivers in every forecast year: loan growth -> growth in total assets (advances
    / total assets held), NIM x calibration -> net interest income / average assets; cost to income and credit cost
    replace the combined expense ratio (``forecast.run_bank_forecast``). Scenario offsets stay on the drivers."""
    sc = cfg["bank"]["scenarios"]
    src = build.sources
    for t in range(len(build.labels)):
        drivers.overrides.setdefault("asset_growth", {})[t] = Override(build.loan_growth[t], src["advances"], "build")
        drivers.overrides.setdefault("nii_ratio", {})[t] = Override(build.nim[t] * build.nim_calibration,
                                                                    src["net_interest_margin"], "build")
        drivers.overrides.setdefault("cost_to_income", {})[t] = Override(build.cost_to_income[t],
                                                                         src["cost_to_income"], "build")
    off = float(sc["cost_to_income_offset"])
    ci = build.cost_to_income[-1]
    drivers.items["cost_to_income"] = Driver(
        "cost_to_income", "Cost to income: operating costs / (net interest income + other income)", "pct",
        build.cost_to_income_history[build.base_year], ci, ci - off, ci + off,
        f"Bank build (sourced); bull / bear -/+ {off:.0%}")
    mult = sc["credit_cost_mult"]
    drivers.items["credit_cost_mult"] = Driver(
        "credit_cost_mult", "Credit cost scenario multiple (x the build's credit cost)", "x", None, 1.0,
        float(mult["bull"]), float(mult["bear"]), "config/market.json bank.scenarios credit_cost_mult")
    drivers.items["expense_ratio"].basis = ("Not used: the bank build's cost to income and credit cost replace the "
                                            "combined expense ratio")
    drivers.build = build
    drivers.notes.append("Bank build supplied: loan growth, NIM, cost to income and credit cost replace the "
                         "automatic core drivers in every forecast year.")


# --------------------------------------------------------------------------- #
# bank group
# --------------------------------------------------------------------------- #
@dataclass
class GroupDetection:
    measurable: bool
    detected: bool
    year: str = ""
    consolidated_profit: Optional[float] = None
    standalone_profit: Optional[float] = None
    excess: Optional[float] = None  # consolidated / standalone - 1 (on attributable profit)
    threshold: float = 0.015
    note: str = ""

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _attributable_profit(raw, header: str) -> Optional[float]:
    """Attributable profit for ``header``: 'Profit for EPS' in the Net Profit schedule, falling back to
    Net Profit + Minority share when Minority share is reported, else Net Profit."""
    from ..financials import _sched_series

    pl = raw.tables.get("profit-loss")
    if pl is None or "Net Profit" not in pl.rows or header not in pl.headers:
        return None
    pat = pl.rows["Net Profit"][pl.headers.index(header)]
    if pat is None:
        return None
    items = raw.schedule("profit-loss", pl.schedules.get("Net Profit", "Net Profit"))
    if items:
        eps_s = _sched_series(items, "Profit for EPS", [header], missing=None)
        if eps_s and eps_s[0] is not None:
            return float(eps_s[0])
        min_s = _sched_series(items, "Minority share", [header], missing=None)
        if min_s and min_s[0] is not None:
            return float(pat) + float(min_s[0])
    return float(pat)


def detect_group(lr, cfg: dict) -> GroupDetection:
    """Group when consolidated attributable profit of the last reported year exceeds standalone attributable profit
    by more than the threshold (config ``bank.group.profit_excess_min``)."""
    thr = float(cfg["bank"]["group"]["profit_excess_min"])
    cons, alone = lr.view(True), lr.view(False)
    if cons is None or alone is None:
        return GroupDetection(False, False, threshold=thr,
                              note="Only one of the consolidated and standalone pages is available.")
    pc, pa = cons.tables.get("profit-loss"), alone.tables.get("profit-loss")
    if pc is None or pa is None or "Net Profit" not in pc.rows or "Net Profit" not in pa.rows:
        return GroupDetection(False, False, threshold=thr, note="One of the pages has no annual net profit.")
    common = [h for h in pc.headers if h.upper() != "TTM" and h in pa.headers]
    if not common:
        return GroupDetection(False, False, threshold=thr, note="The two pages share no annual year.")
    h = common[-1]
    last_any = [x for x in pc.headers + pa.headers if x.upper() != "TTM"]
    from ..financials import _period_year

    if _period_year(h) != max(_period_year(x) or 0 for x in last_any):
        return GroupDetection(False, False, threshold=thr, year=h,
                              note=f"The latest year the two pages share is {h}; one page is out of date.")
    c, a = _attributable_profit(cons, h), _attributable_profit(alone, h)
    if c is None or a is None or a <= 0:
        return GroupDetection(False, False, threshold=thr, year=h,
                              note="Standalone attributable profit is not positive; the profit test is not measurable.")
    excess = c / a - 1
    return GroupDetection(True, excess > thr, year=h, consolidated_profit=c, standalone_profit=a, excess=excess,
                          threshold=thr)


@dataclass
class GroupSOTP:
    """Sourced sum of the parts of a bank group: the bank on standalone figures plus its subsidiaries at value."""
    cost_cr: float  # investment in subsidiaries at cost, removed from standalone book value
    dividends_cr: float  # dividends from subsidiaries in FY0 standalone other income (pre-tax)
    discount: float  # holding-company discount on the subsidiaries' value
    rows: List[dict]
    sources: Dict[str, str]

    @property
    def gross_value_cr(self) -> float:
        return sum(r["attributable_cr"] for r in self.rows)

    @property
    def value_cr(self) -> float:
        return self.gross_value_cr * (1 - self.discount)

    def to_dict(self) -> dict:
        return {"investment_in_subsidiaries_cost_cr": self.cost_cr, "subsidiary_dividends_cr": self.dividends_cr,
                "holding_company_discount": self.discount, "subsidiaries": self.rows,
                "subsidiaries_value_gross_cr": self.gross_value_cr, "subsidiaries_value_after_discount_cr": self.value_cr,
                "sources": self.sources}


def screener_market_cap(client, symbol: str) -> float:
    """Market capitalisation (Rs Cr, 100% of the equity) from the top ratios of a Screener company page; the same
    on the industrial and the bank layout, so no model is run. Reads the cache first (standalone page, then
    consolidated); offline with neither cached raises ``NetworkError``."""
    from ..screener_client import parse_company_page, parse_number

    sym = symbol.strip().upper()
    errors = []
    for consolidated in (False, True):
        try:
            html = client.fetch_page(sym, consolidated)
        except NetworkError as exc:
            errors.append(str(exc))
            continue
        if not html:
            continue
        mcap = parse_number(parse_company_page(html, sym)["top_ratios"].get("Market Cap"))
        if mcap is not None and mcap > 0:
            return float(mcap)
    if errors:
        raise NetworkError(f"bank_group: the market cap of listed subsidiary {sym} could not be read from Screener "
                           f"({errors[-1]}); give value_cr with a source, or run online.")
    raise InputValidationError(f"bank_group: Screener has no page with a market cap for listed subsidiary {sym}; "
                               "check the NSE symbol or give value_cr with a source.")


def resolve_listed_values(block: dict, client) -> dict:
    """A copy of ``bank_group`` with ``value_cr`` filled in from Screener for every listed subsidiary that gives a
    ``symbol`` and no ``value_cr``; the fetched figure is noted in ``value_note`` (appended to the source text)."""
    import copy

    out = copy.deepcopy(block)
    for s in out.get("subsidiaries") or []:
        sym = s.get("symbol")
        if s.get("listed") is True and isinstance(sym, str) and sym.strip() and s.get("value_cr") is None:
            mcap = screener_market_cap(client, sym)
            s["value_cr"] = mcap
            s["value_note"] = f"(fetched market cap \u20b9{mcap:,.0f} Cr for {sym.strip().upper()})"
    return out


def make_group(block: dict) -> GroupSOTP:
    rows = []
    for s in block["subsidiaries"]:
        text = source_text(s["source"])
        if s.get("value_note"):
            text = f"{text} {s['value_note']}"
        rows.append({"name": s["name"], "stake": float(s["stake"]), "listed": bool(s["listed"]),
                     "value_cr": float(s["value_cr"]), "attributable_cr": float(s["stake"]) * float(s["value_cr"]),
                     "method": "Market value (sourced input)" if s["listed"] else s.get("method", ""),
                     "symbol": (s.get("symbol") or "").strip().upper() or None, "source_text": text})
    keys = ("investment_in_subsidiaries_cost_cr", "subsidiary_dividends_cr", "holding_company_discount")
    return GroupSOTP(cost_cr=float(block[keys[0]]["value"]), dividends_cr=float(block[keys[1]]["value"]),
                     discount=float(block[keys[2]]["value"]), rows=rows,
                     sources={k: source_text(block[k]["source"]) for k in keys})
