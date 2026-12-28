"""Earnings preview and earnings recap (first-look) notes for one company. No LLM, and no model number changes.

* **Preview** (``--earnings-preview``, before results): the quarter after the last one Screener shows, with the
  model's quarter estimate, the year-ago quarter and, when the analyst inputs carry one, the sourced quarterly
  consensus (``consensus.quarters`` in ``analyst_inputs.json``). The annual FY1 / FY2 model-vs-consensus rows of
  the run are listed too.
* **Recap** (``--earnings-recap``, after results; usually with ``--refresh-if-new-results``): the latest reported
  quarter against the model's estimate made before it and against the quarterly consensus, beat / in line / miss,
  and what changed in the model (``results_day.what_changed``).

Quarter estimate (one rule): for quarter q of fiscal year Y, the model's full-year figure for Y less the quarters of
Y already reported before q, allocated to the remaining quarters by last year's seasonality:
``est(q) = (FY_E - reported YTD) x LY(q) / sum of LY(remaining quarters)``. Revenue and EBITDA are allocated by last
year's quarterly revenue, EPS by last year's quarterly EPS (n/a when one of those is missing or <= 0). When FY1 is
anchored on reported quarters (``quarterly.fy1_anchor``) this is the anchor's own quarter: LY(q) x (1 + YTD growth),
with EBITDA at the YTD margin. The recap takes FY_E from the preview of that quarter, else from the earlier result's
estimates (``results_day.known_state``, captured before the run and built before the quarter was reported), else it
has no model estimate. Beat / in line / miss uses config ``guidance_scoring`` (``point_tolerance_rel`` for Rs Cr and
EPS, ``point_tolerance_pp`` for the EBITDA margin), the tolerance that scores guidance as met.

Files: ``<SYMBOL>_earnings_preview.json`` / ``.pdf`` and ``<SYMBOL>_earnings_recap.json`` / ``.pdf`` in the output
folder (``--no-pdf``: the JSON only); a preview also keeps a per-quarter copy ``<SYMBOL>_earnings_preview_<Mon_YYYY>.json``,
which the recap of that quarter reads first. Non-financial companies only.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import results_day
from .guidance_score import DEFAULT_TOLERANCE
from .quarterly import prior_label

KINDS = ("preview", "recap")
ROWS = (("revenue_cr", "Revenue", "Rs Cr"), ("ebitda_cr", "EBITDA", "Rs Cr"), ("ebitda_margin", "EBITDA margin", "%"),
        ("eps", "EPS", "Rs"))
NO_CONSENSUS = "No quarterly consensus on record: add a sourced consensus.quarters block to analyst_inputs.json."
NO_ESTIMATE = "no earlier estimate on record"
METHOD = ("Full-year model figure less the quarters of the year already reported, allocated to the remaining "
          "quarters by last year's seasonality (revenue and EBITDA by last year's quarterly revenue, EPS by last "
          "year's quarterly EPS).")
_MON = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


# --------------------------------------------------------------------------- #
# quarters
# --------------------------------------------------------------------------- #
def shift_quarter(label, n: int) -> Optional[str]:
    """'Jun 2026' shifted by ``n`` quarters ('Sep 2026' for n = 1); None when the label is not a month and year."""
    key = results_day.quarter_key(label)
    if key is None:
        return None
    idx = key[0] * 12 + key[1] - 1 + 3 * n
    return f"{_MON[idx % 12]} {idx // 12}"


def next_quarter(label) -> Optional[str]:
    return shift_quarter(label, 1)


def quarter_of_year(fin, label) -> Optional[int]:
    """1-4: the quarter's place in the fiscal year, from the annual year-end month (Mar: Jun = 1 ... Mar = 4)."""
    key = results_day.quarter_key(label)
    if key is None:
        return None
    end = results_day._MONTHS.get(str(fin.period_labels[-1])[:3].title(), 3)
    return ((key[1] - end - 1) % 12) // 3 + 1


def fiscal_quarters(fin, label) -> List[str]:
    """The four quarter labels of the fiscal year ``label`` belongs to, in order."""
    first = shift_quarter(label, 1 - quarter_of_year(fin, label))
    return [shift_quarter(first, i) for i in range(4)]


def _qval(fin, key: str, label) -> Optional[float]:
    vals = (fin.quarters or {}).get(key) or []
    for i, lab in enumerate(fin.quarter_labels or []):
        if results_day.quarter_key(lab) == results_day.quarter_key(label) and i < len(vals):
            return vals[i]
    return None


def fy_label(fy: Optional[int]) -> Optional[str]:
    return f"FY{fy % 100:02d}E" if fy is not None else None


def quarter_estimate(fin, label, fy_estimates: Optional[dict]) -> dict:
    """Model estimate of quarter ``label`` from the full-year figures ``fy_estimates`` ({revenue_cr, ebitda_cr,
    eps}) of its fiscal year (see the module docstring). Figures that cannot be allocated are None, with a note."""
    label = shift_quarter(label, 0)
    qs = fiscal_quarters(fin, label)
    i = qs.index(label) if label in qs else 0
    before, remaining = qs[:i], qs[i:]
    ly = [prior_label(x) for x in remaining]
    fy = fy_estimates or {}
    notes: List[str] = []

    def alloc(name, fy_key, key, weight_key):
        if fy.get(fy_key) is None:
            return None
        ytd = [_qval(fin, key, x) for x in before]
        if any(v is None for v in ytd):
            notes.append(f"{name}: {', '.join(x for x, v in zip(before, ytd) if v is None)} not reported, so the "
                         "year-to-date cannot be taken out of the full-year figure.")
            return None
        w = [_qval(fin, weight_key, x) for x in ly]
        if any(v is None or v <= 0 for v in w):
            notes.append(f"{name}: last year's quarters ({', '.join(ly)}) are not all reported with a positive "
                         f"{'EPS' if weight_key == 'eps' else 'revenue'}, so there is no seasonality to allocate by.")
            return None
        return (float(fy[fy_key]) - sum(ytd)) * w[0] / sum(w)

    rev = alloc("Revenue", "revenue_cr", "sales", "sales")
    ebitda = alloc("EBITDA", "ebitda_cr", "ebitda", "sales")
    eps = alloc("EPS", "eps", "eps", "eps")
    return {"revenue_cr": rev, "ebitda_cr": ebitda, "ebitda_margin": ebitda / rev if rev and ebitda is not None else None,
            "eps": eps, "reported_ytd": before, "remaining": remaining, "notes": notes}


# --------------------------------------------------------------------------- #
# rows
# --------------------------------------------------------------------------- #
def verdict(actual: Optional[float], est: Optional[float], kind: str, cfg: Optional[dict] = None) -> str:
    """'beat', 'in line' or 'miss' of ``actual`` against ``est``; 'n/a' when either is missing. ``kind`` 'pp' (a
    margin: ``point_tolerance_pp``) or 'rel' (Rs Cr and EPS: ``point_tolerance_rel`` of the estimate)."""
    if actual is None or est is None:
        return "n/a"
    tol = dict(DEFAULT_TOLERANCE, **((cfg or {}).get("guidance_scoring") or {}))
    slack = tol["point_tolerance_pp"] if kind == "pp" else abs(est) * tol["point_tolerance_rel"]
    diff = actual - est
    if abs(diff) <= slack + 1e-12:
        return "in line"
    return "beat" if diff > 0 else "miss"


def _diff(a: Optional[float], b: Optional[float], pp: bool) -> Optional[float]:
    if a is None or b is None:
        return None
    if pp:
        return a - b
    return a / b - 1 if b > 0 else None


def _figures(fin, label) -> Dict[str, Optional[float]]:
    s, e = _qval(fin, "sales", label), _qval(fin, "ebitda", label)
    return {"revenue_cr": s, "ebitda_cr": e, "ebitda_margin": e / s if s and e is not None else None,
            "eps": _qval(fin, "eps", label)}


def _with_margin(vals: Optional[dict]) -> Optional[dict]:
    if not vals:
        return None
    out = {k: (float(vals[k]) if vals.get(k) is not None else None) for k in ("revenue_cr", "ebitda_cr", "eps")}
    out["ebitda_margin"] = (out["ebitda_cr"] / out["revenue_cr"]
                            if out["revenue_cr"] and out["ebitda_cr"] is not None else None)
    return out


def _rows(kind: str, model: dict, cons: Optional[dict], actual: Optional[dict], year_ago: dict, cfg) -> List[dict]:
    rows = []
    for key, item, unit in ROWS:
        pp = key == "ebitda_margin"
        m, c = model.get(key), (cons or {}).get(key)
        a = (actual or {}).get(key) if kind == "recap" else None
        y = year_ago.get(key)
        main = a if kind == "recap" else m
        recap = kind == "recap"
        rows.append({"key": key, "item": item, "unit": unit, "model": m, "consensus": c, "actual": a,
                     "year_ago": y, "yoy": _diff(main, y, pp), "vs_model": _diff(a, m, pp) if recap else None,
                     "vs_consensus": _diff(main, c, pp),
                     "verdict_model": verdict(a, m, "pp" if pp else "rel", cfg) if recap else None,
                     "verdict_consensus": verdict(a, c, "pp" if pp else "rel", cfg) if recap else None})
    return rows


def _quarter_consensus(res, label) -> Tuple[Optional[dict], Optional[str]]:
    """The sourced ``consensus.quarters`` entry for the quarter and its source text, or (None, None)."""
    from .analyst_inputs import source_text

    block = getattr(getattr(res, "analyst", None), "consensus", None) or {}
    for key, vals in (block.get("quarters") or {}).items():
        if results_day.quarter_key(key) == results_day.quarter_key(label) and isinstance(vals, dict):
            src = source_text(block["source"]) + (f"; consensus as of {block['as_of']}" if block.get("as_of") else "")
            return _with_margin(vals), src
    return None, None


def _annual_consensus(res) -> Optional[List[dict]]:
    from .consensus import to_summary

    s = to_summary(getattr(res, "consensus", None))
    return s["rows"] if s else None


def _run_estimates(res, fy: Optional[int]) -> Optional[dict]:
    F, lab = res.forecast, fy_label(fy)
    if lab not in F.year_labels:
        return None
    i = F.year_labels.index(lab)
    return {"revenue_cr": float(F.lines["sales"][i]), "ebitda_cr": float(F.lines["ebitda"][i]),
            "eps": float(F.lines["eps"][i])}


def _base(res, kind: str, label: Optional[str]) -> dict:
    fin = res.fin
    fy = fin.quarter_fy(label) if label else None
    n = quarter_of_year(fin, label) if label else None
    return {"symbol": fin.symbol, "name": fin.name, "kind": kind,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "report_stage": "final" if res.is_final else "draft", "quarter": label,
            "fiscal_year": f"FY{fy % 100:02d}" if fy is not None else None,
            "quarter_of_year": f"Q{n}" if n else None}


def _finish(res, note: dict, model: dict, actual: Optional[dict], notes: List[str]) -> dict:
    label = note["quarter"]
    cons, src = _quarter_consensus(res, label) if label else (None, None)
    year_ago = _figures(res.fin, prior_label(label)) if label else {}
    note["rows"] = _rows(note["kind"], model, cons, actual, year_ago, res.cfg)
    note["consensus_source"] = src
    note["consensus_note"] = None if cons else NO_CONSENSUS
    note["annual_consensus"] = _annual_consensus(res)
    note.setdefault("what_changed", None)
    note["notes"] = notes + list(model.get("notes") or [])
    note["text"] = note_lines(note)
    return note


def build_preview(res) -> dict:
    """The preview of the quarter after the last one Screener shows, on this run's forecast."""
    from .history import latest_quarter

    latest = latest_quarter(res.fin)
    label = next_quarter(latest) if latest else None
    note = _base(res, "preview", label)
    if label is None:
        note["model_basis"] = None
        return _finish(res, note, {}, None, ["Screener shows no quarterly results, so there is no quarter to preview."])
    fy = res.fin.quarter_fy(label)
    fy_est = _run_estimates(res, fy)
    notes = [] if fy_est else [f"{fy_label(fy)} is not a forecast year of this run, so there is no model estimate."]
    model = quarter_estimate(res.fin, label, fy_est)
    note["model_basis"] = {"source": "this run's forecast", "as_of": note["generated_at"],
                           "fiscal_year_estimate": fy_label(fy), "fy_estimates": fy_est, "method": METHOD,
                           "reported_ytd": model["reported_ytd"], "remaining": model["remaining"]}
    return _finish(res, note, model, None, notes)


def build_recap(res, old_state: Optional[dict], preview: Optional[dict], new_summary: Optional[dict]) -> dict:
    """The recap of the latest reported quarter. ``old_state`` = ``results_day.known_state`` and ``preview`` =
    ``load_preview``, both taken BEFORE this run; ``new_summary`` = the summary this run wrote."""
    from .history import latest_quarter

    label = latest_quarter(res.fin)
    note = _base(res, "recap", label)
    notes: List[str] = []
    if old_state and new_summary:
        note["what_changed"] = results_day.what_changed(old_state, new_summary)
    if label is None:
        note["model_basis"] = None
        return _finish(res, note, {}, None, ["Screener shows no quarterly results, so there is no quarter to recap."])
    lab = fy_label(res.fin.quarter_fy(label))
    pb = (preview or {}).get("model_basis") or {}
    fy_est, basis = None, None
    if preview and results_day.quarter_key(preview.get("quarter")) == results_day.quarter_key(label) \
            and pb.get("fy_estimates"):
        fy_est, basis = pb["fy_estimates"], f"earnings preview of {preview.get('generated_at')}"
    elif old_state and results_day.is_newer(label, old_state.get("latest_quarter")) \
            and (old_state.get("estimates") or {}).get(lab):
        fy_est = old_state["estimates"][lab]
        basis = (f"earlier result ({old_state.get('source')} of {old_state.get('as_of')}, built on "
                 f"{old_state.get('latest_quarter')})")
    else:
        notes.append(f"Model estimate: {NO_ESTIMATE} for {label} (no earnings preview of the quarter and no earlier "
                     "result built before it was reported).")
    model = quarter_estimate(res.fin, label, fy_est) if fy_est else {}
    note["model_basis"] = {"source": basis, "fiscal_year_estimate": lab, "fy_estimates": fy_est, "method": METHOD,
                           "reported_ytd": model.get("reported_ytd"), "remaining": model.get("remaining")}
    return _finish(res, note, model, _figures(res.fin, label), notes)


# --------------------------------------------------------------------------- #
# text and files
# --------------------------------------------------------------------------- #
def fmt_value(v: Optional[float], key: str) -> str:
    if v is None:
        return "n/a"
    if key == "ebitda_margin":
        return f"{v:.1%}"
    return f"{v:,.2f}" if key == "eps" else f"{v:,.0f}"


def fmt_change(v: Optional[float], key: str) -> str:
    if v is None:
        return "n/a"
    return f"{v * 100:+.1f} pp" if key == "ebitda_margin" else f"{v:+.1%}"


def _with_unit(v, key) -> str:
    s = fmt_value(v, key)
    if s == "n/a" or key == "ebitda_margin":
        return s
    return f"Rs {s}" + (" Cr" if key != "eps" else "")


def note_lines(note: dict) -> List[str]:
    kind = note["kind"]
    lines = [f"Earnings {kind}: {note.get('name') or note['symbol']} ({note['symbol']}), {note.get('quarter') or 'n/a'}"
             + (f" ({note['quarter_of_year']} {note['fiscal_year']})" if note.get("quarter_of_year") else "")]
    for r in note.get("rows") or []:
        k = r["key"]
        if kind == "preview":
            lines.append(f"{r['item']}: model {_with_unit(r['model'], k)}, consensus {_with_unit(r['consensus'], k)} "
                         f"(model vs consensus {fmt_change(r['vs_consensus'], k)}), year ago "
                         f"{_with_unit(r['year_ago'], k)} (model YoY {fmt_change(r['yoy'], k)})")
        else:
            lines.append(f"{r['item']}: actual {_with_unit(r['actual'], k)} vs model {_with_unit(r['model'], k)} "
                         f"({fmt_change(r['vs_model'], k)}, {r['verdict_model']}) vs consensus "
                         f"{_with_unit(r['consensus'], k)} ({fmt_change(r['vs_consensus'], k)}, "
                         f"{r['verdict_consensus']}); YoY {fmt_change(r['yoy'], k)}")
    lines.append(note["consensus_note"] or f"Quarterly consensus: {note.get('consensus_source')}")
    mb = note.get("model_basis") or {}
    if mb.get("fy_estimates"):
        lines.append(f"Model basis: {mb.get('fiscal_year_estimate')} ({mb.get('source')}). {METHOD}")
    for r in note.get("annual_consensus") or []:
        k = "eps" if str(r["key"]).startswith(("eps", "target")) else ""
        lines.append(f"Annual consensus, {r['item']}: model {fmt_value(r.get('model'), k)} vs consensus "
                     f"{fmt_value(r.get('consensus'), k)} ({fmt_change(r.get('difference'), '')}; {r.get('source')})")
    lines += [f"Note: {n}" for n in note.get("notes") or []]
    for line in (note.get("what_changed") or {}).get("text") or []:
        lines.append(f"What changed: {line}")
    return lines


def note_paths(output_dir, symbol: str, kind: str) -> Tuple[Path, Path]:
    out = Path(output_dir)
    return out / f"{symbol}_earnings_{kind}.json", out / f"{symbol}_earnings_{kind}.pdf"


def quarter_preview_path(output_dir, symbol: str, quarter: str) -> Path:
    """The per-quarter copy of a preview (``<SYMBOL>_earnings_preview_<Mon_YYYY>.json``): a later preview of the
    next quarter replaces ``<SYMBOL>_earnings_preview.json`` but not this copy, which the recap looks up first."""
    return Path(output_dir) / f"{symbol}_earnings_preview_{re.sub(r'[^A-Za-z0-9]+', '_', str(quarter)).strip('_')}.json"


def load_preview(output_dir, symbol: str, quarter: Optional[str] = None) -> Optional[dict]:
    """The last preview written for the ticker, or (``quarter``) the preview of that quarter; None if absent."""
    path = (note_paths(output_dir, symbol, "preview")[0] if quarter is None
            else quarter_preview_path(output_dir, symbol, quarter))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("kind") != "preview":
        return None
    if quarter is not None and results_day.quarter_key(data.get("quarter")) != results_day.quarter_key(quarter):
        return None
    return data


def write_note(output_dir, symbol: str, note: dict, res, make_pdf: bool = True) -> dict:
    """Write the note's JSON (and its one-page PDF); returns the paths written ({json, pdf}). A preview with a
    quarter also writes its per-quarter copy (``quarter_preview_path``)."""
    jpath, ppath = note_paths(output_dir, symbol, note["kind"])
    jpath.write_text(json.dumps(note, indent=2, ensure_ascii=False), encoding="utf-8")
    if note["kind"] == "preview" and note.get("quarter"):
        quarter_preview_path(output_dir, symbol, note["quarter"]).write_text(
            json.dumps(note, indent=2, ensure_ascii=False), encoding="utf-8")
    pdf = None
    if make_pdf:
        from .report.earnings_note import write_note_pdf

        pdf = str(write_note_pdf(ppath, note, res))
    return {"json": str(jpath), "pdf": pdf}
