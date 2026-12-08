"""Refresh the India 10-year G-sec yield in ``config/market.json``. Runs only when asked.

``config/market.json`` is typed by hand; the risk-free rate in it is the 10-year G-sec yield less India's default
spread. This module fetches the yield, shows old against new and, only with ``write=True``, edits the file:
``gsec_10y_yield``, ``gsec_10y_source``, ``risk_free_rate`` (= yield - ``india_default_spread``),
``risk_free_source`` and ``as_of``. Nothing else in the file is touched and its layout is kept.

It never runs unless asked (``--refresh-market`` on the CLI, or ``scripts/refresh_market_inputs.py``): a normal
report run must give the same numbers from the same cache, and a yield that moved between the draft and the final
render would break that. The staleness flags (``STALE_MARKET_INPUTS`` and ``DAMODARAN_STALE``) stay as reminders.

Sources, in order (``docs/upgrade/step5-source-spike.md``):

1. CCIL "Tenorwise Indicative Yields" (the clearing house's daily page): the Government of India security in the
   9Y-10Y bucket, with its date. One GET, plain HTML table.
2. RBI Weekly Statistical Supplement, "10-Year G-Sec Par Yield (FBIL)": weekly, used when CCIL fails.

The equity risk premium and the default spread come from Damodaran's country risk table, which this module does
not fetch; ``damodaran_note`` says when the table named in the config is old enough to check for a newer one.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable, List, Optional

from bs4 import BeautifulSoup

from .errors import DataValidationError, NetworkError

CCIL_URL = "https://www.ccilindia.com/web/ccil/tenorwise-indicative-yields"
RBI_URL = "https://www.rbi.org.in/Scripts/BS_NSDPDisplay.aspx?param=4"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0 Safari/537.36 equity-research-agent/5.0")
YIELD_BOUNDS = (0.03, 0.15)  # a 10-year G-sec yield outside 3%-15% is a parsing error, not a market move
MAX_AGE_DAYS = 10  # a quote older than this is refused (the page stopped updating)
MAX_MOVE = 0.015  # a change of more than 1.5 points against the config needs --force
DAMODARAN_MAX_AGE_DAYS = 200  # the table is updated every January and July
_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                           "nov", "dec"))}


@dataclass
class GsecQuote:
    yield_: float  # decimal, e.g. 0.0730
    as_of: str  # YYYY-MM-DD, the date the source gives for the quote
    security: str  # e.g. "6.94% GS 2036" or "10-Year G-Sec Par Yield (FBIL)"
    source: str  # short name
    url: str

    @property
    def source_text(self) -> str:
        d = date.fromisoformat(self.as_of)
        return (f"India 10-year G-sec yield {self.yield_:.2%} on {d.day}-{d.strftime('%b-%Y')} "
                f"({self.source}: {self.security})")


def _cells(tr) -> List[str]:
    return [re.sub(r"\s+", " ", c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"], recursive=False)]


def parse_ccil(html: str) -> GsecQuote:
    """The central-government security in the 9Y-10Y bucket of CCIL's tenorwise indicative yields table."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", id="dtTable")
    rows = [_cells(tr) for tr in (table.find_all("tr") if table is not None else [])]
    for cells in rows:
        if len(cells) < 4:
            continue
        when, tenor, security, ytm = cells[:4]
        if tenor.upper().replace(" ", "") not in ("9Y-10Y", "10Y") or not re.search(r"\bGS\s+20\d\d\b", security):
            continue  # state loans ("... SGS 2036") share the 10Y label and are not the benchmark
        if re.search(r"\bSGS\b", security):
            continue
        try:
            as_of = datetime.strptime(when, "%d-%m-%Y").date().isoformat()
            value = float(ytm) / 100
        except ValueError as exc:
            raise DataValidationError(f"CCIL yields table: cannot read '{when}' / '{ytm}' ({exc}).") from exc
        return GsecQuote(value, as_of, security, "CCIL tenorwise indicative yields", CCIL_URL)
    raise DataValidationError("CCIL yields table has no Government of India security in the 9Y-10Y bucket; the "
                              "page layout may have changed.")


def parse_rbi(html: str) -> GsecQuote:
    """'10-Year G-Sec Par Yield (FBIL)' for the latest week in the RBI weekly rates table."""
    soup = BeautifulSoup(html, "html.parser")
    for table in soup.find_all("table"):
        rows = [(tr, _cells(tr)) for tr in table.find_all("tr")]
        head = next((i for i, (_, c) in enumerate(rows) if c and c[0].startswith("Item/Week Ended")), None)
        row = next((c for _, c in rows if c and c[0].startswith("10-Year G-Sec Par Yield")), None)
        if head is None or row is None or head + 1 >= len(rows):
            continue
        years = [c for c in rows[head][1][1:] if re.fullmatch(r"20\d\d", c)]
        dates = rows[head + 1][1]
        m = re.match(r"([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})$", dates[-1]) if dates else None
        try:
            if not years or m is None:
                raise ValueError("week header not found")
            as_of = date(int(years[-1]), _MONTHS[m.group(1).lower()], int(m.group(2))).isoformat()
            value = float(row[-1]) / 100
        except (ValueError, KeyError) as exc:
            raise DataValidationError(f"RBI weekly rates table: cannot read the latest week ({exc}).") from exc
        return GsecQuote(value, as_of, "10-Year G-Sec Par Yield (FBIL)", "RBI Weekly Statistical Supplement", RBI_URL)
    raise DataValidationError("RBI weekly rates table has no '10-Year G-Sec Par Yield (FBIL)' row; the page layout "
                              "may have changed.")


SOURCES = (("ccil", CCIL_URL, parse_ccil), ("rbi", RBI_URL, parse_rbi))


def _http_get(url: str, timeout: float = 30.0) -> str:
    import requests

    try:
        resp = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT,
                                                           "Accept-Language": "en-IN,en;q=0.9"})
    except requests.RequestException as exc:
        raise NetworkError(f"Could not reach {url}: {exc}") from exc
    if resp.status_code != 200:
        raise NetworkError(f"HTTP {resp.status_code} from {url}")
    return resp.text


def fetch_gsec_yield(get: Optional[Callable[[str], str]] = None, today: Optional[date] = None,
                     sources=SOURCES) -> GsecQuote:
    """The current yield from the first source that answers with a plausible, recent quote.

    ``get(url) -> html`` is the HTTP call (tests pass a stub). Raises ``NetworkError`` / ``DataValidationError``
    naming every source that failed; it never falls back to a guess."""
    get = get or _http_get
    today = today or date.today()
    problems: List[str] = []
    for name, url, parse in sources:
        try:
            quote = parse(get(url))
            check_quote(quote, today)
            return quote
        except (NetworkError, DataValidationError) as exc:
            problems.append(f"{name}: {exc}")
    kind = NetworkError if all("Could not reach" in p or "HTTP " in p for p in problems) else DataValidationError
    raise kind("No usable 10-year G-sec yield. " + " | ".join(problems))


def check_quote(quote: GsecQuote, today: date) -> None:
    lo, hi = YIELD_BOUNDS
    if not lo <= quote.yield_ <= hi:
        raise DataValidationError(f"yield {quote.yield_:.4f} outside {lo:.0%}-{hi:.0%}")
    age = (today - date.fromisoformat(quote.as_of)).days
    if age > MAX_AGE_DAYS:
        raise DataValidationError(f"quote dated {quote.as_of} is {age} days old (limit {MAX_AGE_DAYS})")
    if age < -1:
        raise DataValidationError(f"quote dated {quote.as_of} is in the future")


def damodaran_note(cfg: dict, today: Optional[date] = None) -> Optional[str]:
    """A reminder when the Damodaran table named in the config is old. The table itself is not fetched."""
    today = today or date.today()
    text = f"{cfg.get('equity_risk_premium_source', '')} {cfg.get('india_default_spread_source', '')}"
    m = re.search(r"\(([A-Za-z]{3})[a-z]*\.?\s+(20\d\d)\)", text)
    if not m or m.group(1).lower() not in _MONTHS:
        return ("The equity risk premium and default spread sources name no table date; check Damodaran's country "
                "risk table (updated every January and July).")
    table = date(int(m.group(2)), _MONTHS[m.group(1).lower()], 1)
    age = (today - table).days
    if age <= DAMODARAN_MAX_AGE_DAYS:
        return None
    return (f"The equity risk premium ({cfg.get('equity_risk_premium', 0):.2%}) and default spread "
            f"({cfg.get('india_default_spread', 0):.2%}) are from Damodaran's {m.group(1)} {m.group(2)} table, "
            f"{age} days old. A newer table probably exists (updated every January and July): check "
            "https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datafile/ctryprem.html and update "
            "equity_risk_premium, india_default_spread and their sources by hand.")


@dataclass
class Proposal:
    old: dict  # the five keys before
    new: dict  # the five keys after
    quote: GsecQuote
    notes: List[str]
    blocked: Optional[str] = None  # why the change needs force

    @property
    def changed(self) -> bool:
        return self.old != self.new

    def table(self) -> str:
        lines = [f"{'key':<20} {'old':<12} new"]
        for k in ("as_of", "gsec_10y_yield", "risk_free_rate"):
            lines.append(f"{k:<20} {str(self.old.get(k)):<12} {self.new[k]}")
        lines.append(f"gsec_10y_source      {self.old.get('gsec_10y_source')}")
        lines.append(f"                  -> {self.new['gsec_10y_source']}")
        lines.append(f"risk_free_source     {self.old.get('risk_free_source')}")
        lines.append(f"                  -> {self.new['risk_free_source']}")
        return "\n".join(lines)


_KEYS = ("as_of", "gsec_10y_yield", "gsec_10y_source", "risk_free_rate", "risk_free_source")


def propose(cfg: dict, quote: GsecQuote, today: Optional[date] = None) -> Proposal:
    """Old and new values of the keys a refresh sets. ``cfg`` is the raw content of market.json."""
    spread = cfg.get("india_default_spread")
    if not isinstance(spread, (int, float)):
        raise DataValidationError("config has no india_default_spread; the risk-free rate cannot be derived.")
    y = round(quote.yield_, 4)
    rf = round(y - spread, 4)
    new = {"as_of": quote.as_of, "gsec_10y_yield": y, "gsec_10y_source": quote.source_text, "risk_free_rate": rf,
           "risk_free_source": f"INR risk-free rate = 10Y G-sec yield {y:.2%} - India default spread {spread:.2%} "
                               "(Damodaran method; avoids counting country risk twice with the total ERP)"}
    old = {k: cfg.get(k) for k in _KEYS}
    notes: List[str] = []
    blocked = None
    old_y = cfg.get("gsec_10y_yield")
    if isinstance(old_y, (int, float)) and abs(y - old_y) > MAX_MOVE:
        blocked = (f"The yield moved {abs(y - old_y):.2%} against the config ({old_y:.2%} -> {y:.2%}), more than "
                   f"{MAX_MOVE:.1%}: check the source page, then repeat with --force.")
    g = cfg.get("terminal_growth")
    if isinstance(g, (int, float)) and rf <= g:
        notes.append(f"The new risk-free rate {rf:.2%} is not above terminal growth {g:.2%}; review terminal_growth.")
    notes.append("as_of now dates the G-sec yield. The other market inputs (equity risk premium, default spread) "
                 "keep their own dates in their source texts and were not refreshed.")
    d = damodaran_note(cfg, today)
    if d:
        notes.append(d)
    return Proposal(old=old, new=new, quote=quote, notes=notes, blocked=blocked)


def _json_literal(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def apply_to_text(text: str, new: dict) -> str:
    """Replace the top-level values of ``new``'s keys in the JSON text, keeping every other byte.

    Each key must appear exactly once at the top level as ``  "key": value,`` on its own line (how
    config/market.json is written); otherwise the file is left alone and an error says which key."""
    for key, value in new.items():
        pattern = re.compile(r'^(  "' + re.escape(key) + r'":\s*)(.*?)(,?)[ \t]*$', re.M)
        hits = pattern.findall(text)
        if len(hits) != 1:
            raise DataValidationError(f"config: expected one top-level \"{key}\" line, found {len(hits)}; file not "
                                      "changed.")
        text = pattern.sub(lambda m: m.group(1) + _json_literal(value) + m.group(3), text, count=1)
    json.loads(text)  # still valid JSON
    return text


def refresh(config_path: str | Path, write: bool = False, force: bool = False,
            get: Optional[Callable[[str], str]] = None, today: Optional[date] = None) -> Proposal:
    """Fetch the yield and work out the change; edit ``config_path`` only when ``write`` is true."""
    path = Path(config_path)
    text = path.read_text(encoding="utf-8")
    cfg = json.loads(text)
    quote = fetch_gsec_yield(get=get, today=today)
    prop = propose(cfg, quote, today)
    if write and prop.changed:
        if prop.blocked and not force:
            raise DataValidationError(prop.blocked)
        updated = apply_to_text(text, prop.new)
        check = json.loads(updated)
        for k, v in prop.new.items():
            if check.get(k) != v:
                raise DataValidationError(f"config: {k} was not written as intended; file not changed.")
        path.write_text(updated, encoding="utf-8")
    return prop
