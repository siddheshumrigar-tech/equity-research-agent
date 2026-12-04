"""Results-day refresh: has Screener reported a new quarter since the last run of a ticker, and what changed.

``check`` compares the last quarter of Screener's quarterly table with the quarter the last result was built on
(the ticker's ``summary.json``; else the last record in ``history/<SYMBOL>.jsonl``; else the cached page). Online,
the page is fetched fresh into a temporary folder, so the cache that ``--render`` relies on is not touched by the
check; offline, the cached page is read (useful when a cache was refreshed elsewhere, and for tests).

When the quarter is new the caller re-runs the ticker with fresh data and ``what_changed`` compares the earlier
state with the new summary: latest quarter, FY1 / FY2 revenue, EBITDA and EPS, target, rating, flags raised and
cleared, and guidance entries scored for the first time. The note is written as
``<SYMBOL>_what_changed.json`` (machine-readable) and ``<SYMBOL>_what_changed.md`` (to read).

Nothing here feeds the model; every figure in the note is a model output or a reported Screener number.
"""
from __future__ import annotations

import json
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from . import history
from .errors import EquityAgentError

_MONTHS = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
_LAB = re.compile(r"([A-Za-z]{3})\w*\s+(\d{4})")
SCORED = ("met", "beaten", "missed")


def quarter_key(label) -> Optional[Tuple[int, int]]:
    """'Sep 2026' -> (2026, 9); None when it is not a month and year."""
    m = _LAB.match(str(label or "").strip())
    if not m or m.group(1).title() not in _MONTHS:
        return None
    return int(m.group(2)), _MONTHS[m.group(1).title()]


def is_newer(candidate, known) -> bool:
    a, b = quarter_key(candidate), quarter_key(known)
    return a is not None and b is not None and a > b


def note_paths(output_dir, symbol: str) -> Tuple[Path, Path]:
    out = Path(output_dir)
    return out / f"{symbol}_what_changed.json", out / f"{symbol}_what_changed.md"


# --------------------------------------------------------------------------- #
# what we knew, what Screener shows
# --------------------------------------------------------------------------- #
def _guidance_status(scoring) -> dict:
    return {f"{e.get('metric')}|{e.get('label')}|{e.get('period')}": e.get("status")
            for e in ((scoring or {}).get("entries") or [])}


def known_state(output_dir, symbol: str) -> Optional[dict]:
    """The last result for a ticker: its summary.json when that is a successful run, else the last history
    record (final renders). None when there is neither."""
    try:
        summ = json.loads((Path(output_dir) / f"{symbol}_summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        summ = None
    if isinstance(summ, dict) and summ.get("status") == "ok":
        v = summ.get("valuation") or {}
        by = summ.get("flags_by_category") or {}
        return {"source": "summary", "as_of": summ.get("generated_at"), "report_stage": summ.get("report_stage"),
                "latest_quarter": summ.get("latest_quarter"), "estimates": summ.get("estimates") or {},
                "target": v.get("target_price"), "rating": v.get("rating"), "price": summ.get("price"),
                "flags": {"model": list(by.get("model") or []), "company": list(by.get("company") or [])},
                "guidance": _guidance_status(summ.get("guidance_scoring"))}
    records = history.per_date(history.load(history.history_path(output_dir, symbol))) if history.enabled() else []
    if records:
        rec = records[-1]
        fl = rec.get("flags") or {}
        return {"source": "history", "as_of": rec.get("date"), "report_stage": "final",
                "latest_quarter": rec.get("latest_quarter"), "estimates": rec.get("estimates") or {},
                "target": rec.get("target"), "rating": rec.get("rating"), "price": rec.get("price"),
                "flags": {"model": list(fl.get("model") or []), "company": list(fl.get("company") or [])},
                "guidance": {}}
    return None


def page_latest_quarter(html: str, symbol: str = "") -> Optional[str]:
    """Last column of the quarterly table of a Screener company page, or None when the page has no figures."""
    from .screener_client import parse_company_page

    tables = parse_company_page(html, symbol)["tables"]
    q, pl = tables.get("quarters"), tables.get("profit-loss")
    if q is None or not q.headers:
        return None
    if pl is None or not any(pl.has_data(row) for row in ("Sales", "Revenue")):
        return None  # an empty consolidated page: the standalone page is the one in use
    labels = [h for h in q.headers if quarter_key(h)]
    return labels[-1] if labels else None


def _latest_from_client(client, symbol: str) -> Optional[str]:
    for consolidated in (True, False):
        html = client.fetch_page(symbol, consolidated=consolidated)
        if html is None:
            continue
        label = page_latest_quarter(html, symbol)
        if label:
            return label
    return None


def cached_latest_quarter(cache_dir, symbol: str) -> Optional[str]:
    """Latest quarter on the cached Screener page (any age); None when nothing usable is cached."""
    from .screener_client import ScreenerClient

    try:
        return _latest_from_client(ScreenerClient(cache_dir=cache_dir, offline=True), symbol)
    except EquityAgentError:
        return None


def screener_latest_quarter(symbol: str, cache_dir, offline: bool = False, client_factory=None) -> Optional[str]:
    """Latest quarter Screener shows now. Online: a fresh page fetched into a temporary folder (one or two
    requests; the real cache is left alone). Offline: the cached page. Raises NetworkError when unreachable."""
    if offline:
        return cached_latest_quarter(cache_dir, symbol)
    from .screener_client import ScreenerClient

    with tempfile.TemporaryDirectory(prefix="equity-agent-probe-") as tmp:
        client = (client_factory or ScreenerClient)(cache_dir=tmp, refresh=True)
        return _latest_from_client(client, symbol)


def check(symbol: str, output_dir, cache_dir, offline: bool = False,
          probe: Optional[Callable[[str], Optional[str]]] = None) -> dict:
    """``{"new", "run", "known_quarter", "known_source", "screener_quarter", "reason"}``.

    ``new``: Screener shows a later quarter than the last result. ``run``: the ticker should run (new results, or
    no earlier result to keep). A check that cannot reach Screener reports ``new`` false with the reason."""
    state = known_state(output_dir, symbol)
    known, source = (state or {}).get("latest_quarter"), (state or {}).get("source")
    if known is None:
        cached = cached_latest_quarter(cache_dir, symbol)
        if cached:
            known, source = cached, (f"{source}+cache" if source else "cache")
    res = {"symbol": symbol, "new": False, "run": state is None, "known_quarter": known, "known_source": source,
           "screener_quarter": None, "reason": None, "checked_at": datetime.now().isoformat(timespec="seconds")}
    try:
        latest = (probe or (lambda s: screener_latest_quarter(s, cache_dir, offline)))(symbol)
    except EquityAgentError as exc:
        res.update(error=True, exit_code=exc.exit_code,
                   reason=f"Screener could not be checked ({exc.__class__.__name__}: {exc}); earlier result kept.")
        return res
    res["screener_quarter"] = latest
    if latest is None:
        res["reason"] = "Screener's quarterly table could not be read; earlier result kept."
    elif known is None:
        res["reason"] = f"No earlier quarter on record to compare {latest} with."
    elif is_newer(latest, known):
        res.update(new=True, run=True, reason=f"Screener shows {latest}; the last result ({source}) was built on {known}.")
    else:
        res["reason"] = f"No new results: Screener's latest quarter is {latest}, the last result ({source}) has {known}."
    if state is None:
        res["reason"] = (res["reason"] or "") + " No earlier result for this ticker: a normal run is needed."
    return res


# --------------------------------------------------------------------------- #
# the note
# --------------------------------------------------------------------------- #
def what_changed(old: dict, new_summary: dict, checked: Optional[dict] = None) -> dict:
    """Old vs new after a refresh. ``old`` is ``known_state`` taken BEFORE the re-run; ``new_summary`` the
    summary.json the re-run wrote."""
    v = new_summary.get("valuation") or {}
    cur = {"estimates": new_summary.get("estimates") or {}, "target": v.get("target_price"), "rating": v.get("rating")}
    rows = history.changes({"estimates": old.get("estimates") or {}, "target": old.get("target"),
                            "rating": old.get("rating")}, cur)
    by = new_summary.get("flags_by_category") or {}
    new_flags = {k: list(by.get(k) or []) for k in ("model", "company")}
    old_flags = old.get("flags") or {}
    raised = {k: [c for c in new_flags[k] if c not in (old_flags.get(k) or [])] for k in new_flags}
    cleared = {k: [c for c in (old_flags.get(k) or []) if c not in new_flags[k]] for k in new_flags}
    was = old.get("guidance") or {}
    scored = [e for e in ((new_summary.get("guidance_scoring") or {}).get("entries") or [])
              if e.get("status") in SCORED
              and was.get(f"{e.get('metric')}|{e.get('label')}|{e.get('period')}") not in SCORED]
    sym = new_summary.get("symbol")
    note = {
        "symbol": sym, "name": new_summary.get("name"), "generated_at": datetime.now().isoformat(timespec="seconds"),
        "trigger": "new_results", "report_stage": new_summary.get("report_stage"),
        "compared_with": {"source": old.get("source"), "as_of": old.get("as_of"),
                          "report_stage": old.get("report_stage")},
        "latest_quarter": {"old": old.get("latest_quarter") or (checked or {}).get("known_quarter"),
                           "new": new_summary.get("latest_quarter")},
        "price": {"old": old.get("price"), "new": new_summary.get("price")},
        "estimates": [r for r in rows if r["key"] not in ("target", "rating")],
        "target": next(r for r in rows if r["key"] == "target"),
        "rating": next(r for r in rows if r["key"] == "rating"),
        "flags": {"new": raised, "cleared": cleared},
        "guidance_scored": scored,
        "check": checked,
    }
    note["text"] = note_lines(note)
    return note


def _fmt(x, key="") -> str:
    if x is None:
        return "n/a"
    if isinstance(x, (int, float)):
        return f"{x:,.2f}" if key in ("eps", "target", "bvps") else f"{x:,.0f}"
    return str(x)


def _chg(c) -> str:
    return f" ({c:+.1%})" if isinstance(c, (int, float)) else ""


def note_lines(note: dict) -> List[str]:
    q = note["latest_quarter"]
    cw = note["compared_with"]
    lines = [f"Latest quarter: {q['old'] or 'n/a'} -> {q['new'] or 'n/a'} (compared with the "
             f"{cw.get('report_stage') or ''} {cw.get('source')} of {cw.get('as_of')})".replace("  ", " ")]
    for r in note["estimates"]:
        unit = "" if r["key"] in ("eps", "bvps") else " Cr"
        lines.append(f"{r['item']}: Rs {_fmt(r['old'], r['key'])}{unit} -> Rs {_fmt(r['new'], r['key'])}{unit}"
                     f"{_chg(r['change'])}")
    t, r = note["target"], note["rating"]
    lines.append(f"12-month target: Rs {_fmt(t['old'], 'target')} -> Rs {_fmt(t['new'], 'target')}{_chg(t['change'])}")
    lines.append(f"Rating: {r['old'] or 'n/a'} -> {r['new']}" + (f" ({r['change']})" if r.get("change") else ""))
    for label, block in (("New flags", note["flags"]["new"]), ("Cleared flags", note["flags"]["cleared"])):
        codes = [f"{c} ({fam})" for fam in ("model", "company") for c in block.get(fam, [])]
        lines.append(f"{label}: {', '.join(codes) if codes else 'none'}")
    if note["guidance_scored"]:
        for e in note["guidance_scored"]:
            guided = (f"{e['value']:g}" if e.get("value") is not None else f"{e.get('low'):g} to {e.get('high'):g}")
            lines.append(f"Guidance scored: {e.get('label')} {e.get('period')} guided {guided}, reported "
                         f"{e.get('actual'):g} ({e.get('actual_period')}): {e['status']}")
    else:
        lines.append("Guidance scored: none")
    return lines


def note_markdown(note: dict) -> str:
    head = f"# {note.get('name') or note['symbol']} ({note['symbol']}): what changed after new results"
    stage = ("This is a DRAFT refresh: the report needs a narrative and --render to become final."
             if note.get("report_stage") != "final" else "Final report.")
    return "\n".join([head, "", f"Generated {note['generated_at']}. {stage}", ""]
                     + [f"- {line}" for line in note["text"]]) + "\n"


def write_note(output_dir, symbol: str, note: dict) -> dict:
    """Write the two note files; returns their names (relative to the output folder)."""
    jpath, mpath = note_paths(output_dir, symbol)
    jpath.write_text(json.dumps(note, indent=2, ensure_ascii=False), encoding="utf-8")
    mpath.write_text(note_markdown(note), encoding="utf-8")
    return {"json": jpath.name, "markdown": mpath.name}
