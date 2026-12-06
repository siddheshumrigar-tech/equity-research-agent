"""Exchange filings in structured form: the segment table of financial-results XBRL files.

SEBI requires listed companies to file their results in XBRL, including the table "Segment-wise revenue, results,
assets and liabilities". Two taxonomies are in circulation and both are read here:

* ``in-bse-fin`` (results up to December 2024, files named ``INDAS_<n>_<n>_<timestamp>.xml``), and
* ``in-capmkt`` (SEBI "integrated filing - financials" from March 2025, ``INTEGRATED_FILING_INDAS_..._WEB.xml``).

Both use the same element names for the segment block: ``DescriptionOfReportableSegment`` names a segment in a
context of its own, and ``SegmentRevenue``, ``SegmentProfitLossBeforeTaxAndFinanceCosts``, ``SegmentAssets`` and
``SegmentLiabilities`` carry its figures; the totals (``SegmentRevenue``, ``InterSegmentRevenue``,
``RevenueFromOperations``) sit in the period's main context. Values are absolute rupees.

What can and cannot be fetched by a script is recorded in ``docs/upgrade/step5-source-spike.md``: the XBRL files
on the NSE archive host download without cookies once the URL is known, but the exchange listing APIs that give
the URL refuse scripted requests. So this module never searches for listing APIs. It

* parses a results file (``parse_results_xbrl``) or a shareholding-pattern file (``parse_shareholding_xbrl``),
* keeps the files a user or host agent supplies in ``<cache>/<SYMBOL>/filings/`` (``FilingStore``; a URL on an
  allowed host is downloaded, a local file or directory is copied), and
* turns the annual periods into a segment history by fiscal year (``segment_history``) and the shareholding
  patterns into a pre-filled ``promoter_pledge`` block (``latest_pledge``).

Nothing here changes the model: the history and pledge feed the research pack and the draft analyst inputs
(``draft_inputs.py``), which the engine never reads.
"""
from __future__ import annotations

import json
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union
from urllib.parse import urlparse

from .errors import DataValidationError, NetworkError

CRORE = 1e7
# Hosts the spike found to serve filing files to a plain scripted GET (no cookies). nseindia.in is the mirror the
# NSE site redirects to from outside India; the listing API returns its links.
ALLOWED_HOSTS = ("nsearchives.nseindia.com", "archives.nseindia.com", "nsearchives.nseindia.in",
                 "archives.nseindia.in", "www.bseindia.com")
MAX_BYTES = 12 * 1024 * 1024  # standalone filings with long notes reach several MB; anything larger is not a result
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0 Safari/537.36 equity-research-agent/5.0")
_SEG_FIELDS = {"SegmentRevenue": "revenue_cr", "SegmentProfitLossBeforeTaxAndFinanceCosts": "result_cr",
               "SegmentAssets": "assets_cr", "SegmentLiabilities": "liabilities_cr"}
_TOTAL_FIELDS = {"SegmentRevenue": "segment_revenue_total_cr", "InterSegmentRevenue": "inter_segment_revenue_cr",
                 "SegmentRevenueFromOperations": "segment_revenue_net_cr",
                 "RevenueFromOperations": "revenue_from_operations_cr",
                 "SegmentProfitLossBeforeTaxAndFinanceCosts": "segment_result_total_cr"}


@dataclass
class Segment:
    name: str
    revenue_cr: Optional[float] = None
    result_cr: Optional[float] = None  # profit before tax and finance costs
    assets_cr: Optional[float] = None
    liabilities_cr: Optional[float] = None

    def to_dict(self) -> dict:
        return {"name": self.name, "revenue_cr": self.revenue_cr, "result_cr": self.result_cr,
                "assets_cr": self.assets_cr, "liabilities_cr": self.liabilities_cr}


@dataclass
class SegmentPeriod:
    start: str  # YYYY-MM-DD
    end: str
    kind: str  # "annual", "quarter" or "ytd"
    fiscal_year: Optional[int]  # the year the financial year ends in (FY26 = 2026)
    segments: List[Segment] = field(default_factory=list)
    segment_revenue_total_cr: Optional[float] = None  # gross, before inter-segment revenue
    inter_segment_revenue_cr: Optional[float] = None
    segment_revenue_net_cr: Optional[float] = None  # after inter-segment revenue
    revenue_from_operations_cr: Optional[float] = None  # the income statement line of the same filing
    segment_result_total_cr: Optional[float] = None

    @property
    def label(self) -> str:
        return f"FY{self.fiscal_year % 100:02d}" if self.fiscal_year else self.end

    def to_dict(self) -> dict:
        return {"start": self.start, "end": self.end, "kind": self.kind,
                "fiscal_year": self.label if self.fiscal_year else None,
                "segments": [s.to_dict() for s in self.segments],
                "segment_revenue_total_cr": self.segment_revenue_total_cr,
                "inter_segment_revenue_cr": self.inter_segment_revenue_cr,
                "segment_revenue_net_cr": self.segment_revenue_net_cr,
                "revenue_from_operations_cr": self.revenue_from_operations_cr,
                "segment_result_total_cr": self.segment_result_total_cr}


@dataclass
class ResultsFiling:
    symbol: Optional[str]
    scrip_code: Optional[str]
    company: Optional[str]
    consolidated: Optional[bool]
    taxonomy: str  # namespace prefix family: "in-bse-fin" or "in-capmkt"
    reported_multi_segment: Optional[bool]  # the filer's own answer to "multi segment or single segment"
    single_segment: Optional[str]  # its description of the one segment, when single
    approved_on: Optional[str]  # board meeting date, when the file states it
    periods: List[SegmentPeriod] = field(default_factory=list)
    file: str = ""  # file name in the store
    url: Optional[str] = None  # where it was downloaded from
    fetched_at: Optional[str] = None
    kind: str = "results"

    @property
    def annual(self) -> Optional[SegmentPeriod]:
        return next((p for p in self.periods if p.kind == "annual"), None)

    @property
    def reference(self) -> dict:
        """The document reference carried into the research pack and the draft."""
        return {"file": self.file, "url": self.url, "approved_on": self.approved_on,
                "consolidated": self.consolidated, "taxonomy": self.taxonomy}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _to_cr(text: Optional[str]) -> Optional[float]:
    try:
        return round(float(str(text).strip()) / CRORE, 2)
    except (TypeError, ValueError):
        return None


def _months(start: str, end: str) -> float:
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    return ((b - a).days + 1) / 30.4375


def parse_results_xbrl(data, file: str = "", url: Optional[str] = None) -> ResultsFiling:
    """Parse a financial-results XBRL instance. Raises ``DataValidationError`` when it is not one."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise DataValidationError(f"{file or 'filing'} is not well-formed XML: {exc}") from exc
    if _local(root.tag) != "xbrl":
        raise DataValidationError(f"{file or 'filing'} is not an XBRL instance (root element {_local(root.tag)}).")

    facts: Dict[str, List[Tuple[str, str]]] = {}  # element name -> [(context id, text)]
    taxonomy = ""
    for el in root:
        ref = el.get("contextRef")
        if ref is None:
            continue
        if not taxonomy:
            ns = el.tag.split("}")[0].lstrip("{")
            taxonomy = "in-capmkt" if "in-capmkt" in ns else "in-bse-fin" if "in-bse-fin" in ns else ns
        facts.setdefault(_local(el.tag), []).append((ref, (el.text or "").strip()))
    if "RevenueFromOperations" not in facts and "DescriptionOfReportableSegment" not in facts \
            and "IsCompanyReportingMultisegmentOrSingleSegment" not in facts:
        raise DataValidationError(f"{file or 'filing'} is not a financial-results filing (no revenue or segment "
                                  "elements).")

    def first(name: str) -> Optional[str]:
        vals = facts.get(name) or []
        return vals[0][1] if vals and vals[0][1] else None

    nature = (first("NatureOfReportStandaloneConsolidated") or "").lower()
    multi = (first("IsCompanyReportingMultisegmentOrSingleSegment") or "").lower()
    fy_end = first("DateOfEndOfFinancialYear")
    out = ResultsFiling(
        symbol=(first("Symbol") or "").upper() or None, scrip_code=first("ScripCode"),
        company=first("NameOfTheCompany"),
        consolidated=True if nature.startswith("consol") else False if nature else None,
        taxonomy=taxonomy,
        reported_multi_segment=True if multi.startswith("multi") else False if multi.startswith("single") else None,
        single_segment=first("DescriptionOfSingleSegment"),
        approved_on=first("DateOfBoardMeetingWhenFinancialResultsWereApproved"),
        file=file, url=url)

    # One period per main context ("OneD" = the quarter, "FourD" = the year to date). Its dates come from the
    # DateOfStartOfReportingPeriod / DateOfEndOfReportingPeriod facts: files of the older taxonomy give every
    # context the quarter's dates, so the context period alone would turn the year into a second quarter.
    starts = {ref: text for ref, text in facts.get("DateOfStartOfReportingPeriod", []) if text}
    ends = {ref: text for ref, text in facts.get("DateOfEndOfReportingPeriod", []) if text}
    mains = sorted(set(starts) & set(ends), key=len, reverse=True)
    periods: Dict[str, SegmentPeriod] = {}

    def period(ctx_id: str) -> Optional[SegmentPeriod]:
        """The period a context belongs to: the main context whose id (less the D / I suffix) starts its id."""
        main = next((m for m in mains if ctx_id[:-1].startswith(m[:-1])), None)
        if main is None:
            return None
        if main not in periods:
            start, end = starts[main], ends[main]
            try:
                m = _months(start, end)
            except ValueError:
                return None
            if fy_end:
                fy = int(fy_end[:4])
            else:
                e = date.fromisoformat(end)
                fy = e.year + (1 if e.month > 3 else 0)  # April-March year when the file does not say
            kind = "annual" if m > 11.5 else "quarter" if m < 3.5 else "ytd"
            periods[main] = SegmentPeriod(start=start, end=end, kind=kind, fiscal_year=fy)
        return periods[main]

    names = {ref: text for ref, text in facts.get("DescriptionOfReportableSegment", []) if text}
    for name, attr in _TOTAL_FIELDS.items():
        for ref, text in facts.get(name, []):
            if ref[:-1] not in {m[:-1] for m in mains}:
                continue  # a segment's own figure, handled below
            p = period(ref)
            if p is not None and getattr(p, attr) is None:
                setattr(p, attr, _to_cr(text))

    # Segment figures. The name sits in a duration context ("...01D"); assets and liabilities are instants in a
    # sibling context ("...01I"), so contexts are matched on the id without its last letter.
    stems = {ref[:-1]: ref for ref in names}
    by_period: Dict[int, Tuple[SegmentPeriod, Dict[str, Segment]]] = {}
    for el_name, attr in _SEG_FIELDS.items():
        for ref, text in facts.get(el_name, []):
            name_ref = ref if ref in names else stems.get(ref[:-1])
            if name_ref is None:
                continue
            p = period(name_ref)
            if p is None:
                continue
            segs = by_period.setdefault(id(p), (p, {}))[1]
            seg = segs.setdefault(names[name_ref], Segment(names[name_ref]))
            if getattr(seg, attr) is None:
                setattr(seg, attr, _to_cr(text))
    for p, segs in by_period.values():
        p.segments = list(segs.values())
    for ref in mains:  # a period with revenue but no segment table still counts (single-segment filers)
        period(ref)
    out.periods = sorted(periods.values(), key=lambda p: (p.kind != "annual", p.end, p.start))
    return out


class ShareholdingFiling(dict):
    """Parsed shareholding-pattern XBRL filing (dict-compatible, with attribute access matching ``ResultsFiling``)."""

    kind = "shareholding"
    fetched_at: Optional[str] = None

    def __getattr__(self, name: str):
        if name in self:
            return self[name]
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    @property
    def reference(self) -> dict:
        return {"file": self.get("file") or "", "url": self.get("url"), "as_of": self.get("as_of")}


StoredFiling = Union[ResultsFiling, ShareholdingFiling]


def parse_filing_xbrl(data, file: str = "", url: Optional[str] = None) -> StoredFiling:
    """Parse either a financial-results XBRL instance or a shareholding-pattern XBRL instance."""
    try:
        return parse_results_xbrl(data, file=file, url=url)
    except DataValidationError as res_exc:
        msg = str(res_exc)
        if "not well-formed XML" in msg or "not an XBRL instance" in msg:
            raise
        try:
            return parse_shareholding_xbrl(data, file=file, url=url)
        except DataValidationError:
            raise DataValidationError(
                f"{file or 'filing'} is neither a financial-results nor a shareholding-pattern XBRL filing."
            ) from res_exc


# --------------------------------------------------------------------------- #
# the store: <cache>/<SYMBOL>/filings/
# --------------------------------------------------------------------------- #
class FilingStore:
    """Filing files supplied for one company (results XBRL and shareholding-pattern XBRL). Reading is offline;
    ``add_url`` is the only network call and runs only when ``--fetch-filing`` or ``--discover-filings`` is given."""

    INDEX = "index.json"

    def __init__(self, directory: str | Path, symbol: str):
        self.dir = Path(directory)
        self.symbol = symbol.upper()

    @classmethod
    def in_cache(cls, cache_dir: str | Path, symbol: str) -> "FilingStore":
        return cls(Path(cache_dir) / symbol.upper() / "filings", symbol)

    def _index(self) -> dict:
        p = self.dir / self.INDEX
        if not p.exists():
            return {}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, name: str, data: bytes, url: Optional[str]) -> StoredFiling:
        filing = parse_filing_xbrl(data, file=name, url=url)
        if filing.symbol and filing.symbol != self.symbol:
            raise DataValidationError(f"{name} is a filing of {filing.symbol}, not {self.symbol}.")
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / name).write_bytes(data)
        index = self._index()
        index[name] = {"kind": filing.kind, "url": url, "fetched_at": time.strftime("%Y-%m-%d %H:%M")}
        (self.dir / self.INDEX).write_text(json.dumps(index, indent=1), encoding="utf-8")
        filing.fetched_at = index[name]["fetched_at"]
        return filing

    def add_file(self, path: str | Path, url: Optional[str] = None) -> StoredFiling:
        """Copy a downloaded XBRL file into the store (a file already in the store keeps its recorded URL)."""
        p = Path(path)
        return self._save(p.name, p.read_bytes(), url or self._index().get(p.name, {}).get("url"))

    def add_url(self, url: str, session=None, timeout: float = 30.0) -> StoredFiling:
        """Download one XBRL file from an allowed host (with an optional polite NSE cookie warm-up on 401/403)."""
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
            raise DataValidationError(f"--fetch-filing takes an https URL on {', '.join(ALLOWED_HOSTS)}; got {url}.")
        name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(parsed.path).name)
        if not name.lower().endswith(".xml"):
            raise DataValidationError(f"--fetch-filing takes an XBRL (.xml) filing; got {url}.")
        if session is None:
            import requests

            session = requests.Session()
        headers = {"User-Agent": USER_AGENT, "Accept": "*/*", "Accept-Language": "en-IN,en;q=0.9"}
        try:
            resp = session.get(url, timeout=timeout, headers=headers)
        except Exception as exc:  # requests.RequestException and friends
            raise NetworkError(f"Could not download {url}: {exc}") from exc
        if resp.status_code in (401, 403) and (parsed.hostname or "").endswith(("nseindia.com", "nseindia.in")):
            warm = "https://www.nseindia.in/" if (parsed.hostname or "").endswith(".in") else "https://www.nseindia.com/"
            try:
                session.get(warm, timeout=timeout, headers=headers)
                resp = session.get(url, timeout=timeout, headers={**headers, "Referer": warm})
            except Exception:
                pass
        if resp.status_code != 200:
            raise NetworkError(f"HTTP {resp.status_code} for {url} (the exchange hosts refuse some scripted "
                               "requests; download the file in a browser and pass its path instead).")
        if len(resp.content) > MAX_BYTES:
            raise DataValidationError(f"{url} is {len(resp.content) / 1e6:.1f} MB; an XBRL filing is smaller.")
        return self._save(name, resp.content, url)

    def add_dir(self, directory: str | Path) -> List[StoredFiling]:
        """Ingest every ``*.xml`` file in ``directory`` that parses as a results or shareholding filing for ``self.symbol``."""
        d = Path(directory)
        if not d.is_dir():
            raise DataValidationError(f"--fetch-filing: {directory} is not an existing directory.")
        added: List[StoredFiling] = []
        for xml_path in sorted(d.glob("*.xml")):
            try:
                added.append(self.add_file(xml_path))
            except DataValidationError:
                continue
        if not added:
            raise DataValidationError(f"--fetch-filing: no results or shareholding XBRL filings for {self.symbol} "
                                      f"found in {directory}.")
        return added

    def add(self, item: str | Path, session=None) -> Union[StoredFiling, List[StoredFiling]]:
        """A URL is downloaded; a local directory ingests matching ``*.xml`` files; a local file is copied."""
        if re.match(r"^https?://", str(item), re.I):
            return self.add_url(str(item), session=session)
        p = Path(item)
        if p.is_dir():
            return self.add_dir(p)
        if not p.is_file():
            raise DataValidationError(f"--fetch-filing: {item} is neither a URL nor an existing file.")
        return self.add_file(p)

    def add_many(self, item: str | Path, session=None) -> List[StoredFiling]:
        """Like ``add``, always returning a list of added filings (single file/URL -> 1-element list, dir -> all)."""
        out = self.add(item, session=session)
        return out if isinstance(out, list) else [out]

    def load_all(self) -> Tuple[List[ResultsFiling], List[ShareholdingFiling], List[str]]:
        """Stored results filings, stored shareholding filings, and notes on files left out."""
        results: List[ResultsFiling] = []
        pledges: List[ShareholdingFiling] = []
        notes: List[str] = []
        if not self.dir.is_dir():
            return results, pledges, notes
        index = self._index()
        for p in sorted(self.dir.glob("*.xml")):
            meta = index.get(p.name) or {}
            try:
                f = parse_filing_xbrl(p.read_bytes(), file=p.name, url=meta.get("url"))
            except DataValidationError as exc:
                notes.append(f"Filing {p.name} left out: {exc}")
                continue
            if f.symbol and f.symbol != self.symbol:
                notes.append(f"Filing {p.name} left out: it belongs to {f.symbol}.")
                continue
            f.fetched_at = meta.get("fetched_at")
            if isinstance(f, ResultsFiling):
                results.append(f)
            else:
                pledges.append(f)
        return results, pledges, notes

    def load(self) -> Tuple[List[ResultsFiling], List[str]]:
        """Every stored results filing that parses and belongs to the symbol, plus notes on the ones left out."""
        results, _pledges, notes = self.load_all()
        return results, notes

    def load_pledge(self) -> Tuple[List[ShareholdingFiling], List[str]]:
        """Every stored shareholding-pattern filing that parses and belongs to the symbol, plus notes."""
        _results, pledges, notes = self.load_all()
        return pledges, notes


# --------------------------------------------------------------------------- #
# segment history by fiscal year
# --------------------------------------------------------------------------- #
@dataclass
class SegmentHistory:
    """Annual segment figures by fiscal year, each year from one filing."""
    years: Dict[int, SegmentPeriod] = field(default_factory=dict)
    sources: Dict[int, ResultsFiling] = field(default_factory=dict)
    single_segment: Dict[int, str] = field(default_factory=dict)  # years the filer reported one segment
    notes: List[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.years)

    @property
    def names(self) -> List[str]:
        """Segment names in the order of the latest year, then names only earlier years use."""
        out: List[str] = []
        for y in sorted(self.years, reverse=True):
            for s in self.years[y].segments:
                if s.name not in out:
                    out.append(s.name)
        return out

    def value(self, name: str, year: int, attr: str = "revenue_cr") -> Optional[float]:
        p = self.years.get(year)
        seg = next((s for s in p.segments if s.name == name), None) if p else None
        return getattr(seg, attr) if seg is not None else None

    def material_segments(self, year: int, min_share: float) -> List[str]:
        """Segments with at least ``min_share`` of the year's gross segment revenue (Ind AS 108 uses 10%)."""
        p = self.years.get(year)
        if p is None:
            return []
        revs = [(s.name, s.revenue_cr) for s in p.segments if s.revenue_cr and s.revenue_cr > 0]
        total = sum(v for _, v in revs)
        return [n for n, v in revs if total and v / total >= min_share]

    def to_dict(self) -> dict:
        return {"years": {f"FY{y % 100:02d}": self.years[y].to_dict() for y in sorted(self.years)},
                "single_segment_years": {f"FY{y % 100:02d}": d for y, d in sorted(self.single_segment.items())},
                "sources": {f"FY{y % 100:02d}": self.sources[y].reference for y in sorted(self.sources)},
                "notes": list(self.notes)}


def segment_history(filings: List[ResultsFiling], consolidated: Optional[bool] = None) -> SegmentHistory:
    """Annual segment periods by fiscal year.

    Only full-year periods are used (a fourth-quarter filing carries the year in its year-to-date column).
    ``consolidated`` picks the filings of the same basis as the Screener statements; a year filed more than once
    (a revision) takes the file approved or named last."""
    hist = SegmentHistory()
    chosen: Dict[int, ResultsFiling] = {}
    for f in sorted(filings, key=lambda f: (f.approved_on or "", f.file)):
        if consolidated is not None and f.consolidated is not None and f.consolidated != consolidated:
            continue
        p = f.annual
        if p is None or p.fiscal_year is None:
            continue
        if p.segments:
            hist.years[p.fiscal_year] = p
            hist.sources[p.fiscal_year] = f
            hist.single_segment.pop(p.fiscal_year, None)
            chosen[p.fiscal_year] = f
        elif f.reported_multi_segment is False and p.fiscal_year not in chosen:
            hist.single_segment[p.fiscal_year] = f.single_segment or "single segment"
            hist.sources[p.fiscal_year] = f
    skipped = [f.file for f in filings if consolidated is not None and f.consolidated is not None
               and f.consolidated != consolidated]
    if skipped:
        hist.notes.append(f"{len(skipped)} filing(s) on the other basis ("
                          f"{'standalone' if consolidated else 'consolidated'}) left out: {', '.join(skipped)}.")
    return hist


def detect_multi_segment(hist: Optional[SegmentHistory], min_share: float = 0.10) -> Optional[dict]:
    """Whether the latest filed year reports two or more material segments, with the evidence.

    Returns None without segment filings. ``material`` lists the segments at or above ``min_share`` of gross segment
    revenue; "multi" means at least two of them. This is what the filer reports under Ind AS 108, which is not the
    same as "businesses in different industries": an IT company reports its verticals as segments."""
    if not hist or not hist.years:
        return None
    year = max(hist.years)
    material = hist.material_segments(year, min_share)
    return {"fiscal_year": f"FY{year % 100:02d}", "segments": [s.name for s in hist.years[year].segments],
            "material_segments": material, "min_share": min_share, "multi": len(material) >= 2,
            "source": hist.sources[year].reference}


# --------------------------------------------------------------------------- #
# shareholding pattern: promoter pledge
# --------------------------------------------------------------------------- #
_SHP_PROMOTER = "ShareholdingOfPromoterAndPromoterGroup_ContextI"


def parse_shareholding_xbrl(data, file: str = "", url: Optional[str] = None) -> ShareholdingFiling:
    """Promoter holding and pledge from a shareholding-pattern XBRL file (``in-bse-shp`` taxonomy).

    Returns ``symbol``, ``as_of`` (the date of the pattern), ``promoter_shares``, ``pledged_shares`` and
    ``pledged_share`` = pledged promoter shares / promoter shares, the definition ``analyst_inputs.promoter_pledge``
    uses. A filer that answers "no" to the pledge question files no count: the pledge is then 0. When the answer
    is "yes" but the count is missing, ``pledged_share`` is None (never assumed)."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise DataValidationError(f"{file or 'filing'} is not well-formed XML: {exc}") from exc
    if _local(root.tag) != "xbrl":
        raise DataValidationError(f"{file or 'filing'} is not an XBRL instance (root element {_local(root.tag)}).")
    facts: Dict[Tuple[str, str], str] = {}
    for el in root:
        ref = el.get("contextRef")
        if ref is not None:
            facts.setdefault((_local(el.tag), ref), (el.text or "").strip())
    flag = next((v for (name, _), v in facts.items()
                 if name == "WhetherAnySharesHeldByPromotersAreEncumberedUnderPledged"), None)
    as_of = next((v for (name, _), v in facts.items() if name == "DateOfReport"), None)
    if flag is None or as_of is None:
        raise DataValidationError(f"{file or 'filing'} is not a shareholding-pattern filing (no pledge question or "
                                  "report date).")

    def number(name: str) -> Optional[float]:
        try:
            return float(facts[(name, _SHP_PROMOTER)])
        except (KeyError, ValueError):
            return None

    any_pledge = flag.lower() == "true"
    promoter = number("NumberOfShares")
    pledged = number("NumberOfSharesEncumberedUnderPledged") if any_pledge else 0.0
    share = (round(pledged / promoter, 6) if pledged is not None and promoter else
             0.0 if not any_pledge else None)
    return ShareholdingFiling({
        "symbol": next((v.upper() for (name, _), v in facts.items() if name == "Symbol" and v), None),
        "as_of": as_of,
        "any_pledge": any_pledge,
        "promoter_shares": promoter,
        "pledged_shares": pledged,
        "pledged_share": share,
        "file": file,
        "url": url,
    })


def latest_pledge(pledge_filings: Optional[List[dict]]) -> Optional[dict]:
    """Build a sourced ``analyst_inputs.promoter_pledge`` block from stored shareholding-pattern filings.

    Picks the latest shareholding filing by period-end ``as_of`` date (with a non-null ``pledged_share``), plus
    ``previous_share`` and ``previous_as_of`` from the immediately preceding period when >= 2 periods exist."""
    if not pledge_filings:
        return None
    by_date: Dict[str, dict] = {}
    for pf in sorted(pledge_filings, key=lambda x: (str(x.get("as_of") or ""), str(x.get("file") or ""))):
        as_of = str(pf.get("as_of") or "").strip()
        share = pf.get("pledged_share")
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", as_of) or share is None:
            continue
        by_date[as_of] = pf
    if not by_date:
        return None
    dates = sorted(by_date)
    latest = by_date[dates[-1]]
    prev = by_date[dates[-2]] if len(dates) >= 2 else None
    span = f"{prev['as_of']} and {latest['as_of']}" if prev is not None else latest["as_of"]
    used = [prev, latest] if prev is not None else [latest]
    src: dict = {
        "type": "exchange_filing",
        "title": f"Shareholding pattern filed with the exchange (XBRL), as of {span}",
        "date": latest["as_of"],
        "filings": {u["as_of"]: {"file": u.get("file") or "", "url": u.get("url")} for u in used},
    }
    if latest.get("url"):
        src["url"] = latest["url"]
    else:
        src["document"] = latest.get("file") or "shareholding_pattern.xml"
    out: dict = {
        "pledged_share": float(latest["pledged_share"]),
        "as_of": latest["as_of"],
    }
    if prev is not None:
        out["previous_share"] = float(prev["pledged_share"])
        out["previous_as_of"] = prev["as_of"]
    out["source"] = src
    return out


def discover_filing_urls(documents: List[dict]) -> List[str]:
    """Re-export of ``documents.discover_filing_urls`` for convenience."""
    from .documents import discover_filing_urls as _discover

    return _discover(documents)
