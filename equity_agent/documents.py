"""Primary-source document links from the "Documents" section of the Screener.in company page.

The page ``screener_client.py`` already downloads and caches lists the company's recent exchange announcements,
annual reports, credit-rating rationales and earnings calls (transcript, presentation, recording). This module
turns that section into a plain list for the research pack, so the host agent starts from primary sources
instead of a web search:

    {"type": "annual_report", "title": "Annual Report 2026", "date": None, "period": "FY26",
     "url": "https://www.bseindia.com/xml-data/corpfiling/AttachHis/....pdf", "host": "www.bseindia.com",
     "provider": "bse", "scripted_download": "ok"}

Nothing is downloaded here: the list costs no extra request. ``scripted_download`` records what the source spike
(``docs/upgrade/step5-source-spike.md``) found for the link's host: ``ok`` (a plain GET returned the file),
``blocked`` (the host refuses scripts; open it in a browser) or ``untested``.

Dates are taken from the page as written. Announcements carry a full timestamp. Credit ratings carry "20 Aug" for
the current year and "25 Aug 2025" for earlier ones; a year-less date is completed from the newest announcement
timestamp on the same page, and left empty when the page has none. Annual reports have a year only (``period``).
"""
from __future__ import annotations

import re
from datetime import date
from typing import Dict, List, Optional
from urllib.parse import urlparse

from bs4 import BeautifulSoup

BASE_URL = "https://www.screener.in"
DOC_TYPES = ("announcement", "annual_report", "credit_rating", "concall_transcript", "investor_presentation",
             "concall_recording", "concall_notes", "announcements_index")
# What a scripted GET got from each host during the spike (December 2026).
HOST_ACCESS = {"www.bseindia.com": "ok", "archives.nseindia.com": "ok", "nsearchives.nseindia.com": "ok",
               "www.icra.in": "ok", "www.youtube.com": "ok", "youtu.be": "ok", "www.tcs.com": "blocked",
               "www.nseindia.com": "blocked", "api.bseindia.com": "blocked"}
_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                           "nov", "dec"))}
_DAY_MONTH = re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3})[a-z]*\.?(?:\s+(\d{4}))?")
_MONTH_YEAR = re.compile(r"\b([A-Za-z]{3})[a-z]*\s+(\d{4})\b")
_CONCALL_LINKS = {"transcript": "concall_transcript", "ppt": "investor_presentation", "rec": "concall_recording",
                  "notes": "concall_notes"}


def _text(node) -> str:
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip()


def _absolute(href: str) -> str:
    return BASE_URL + href if href.startswith("/") else href


def _doc(kind: str, title: str, url: str, **extra) -> dict:
    host = urlparse(url).hostname or ""
    doc = {"type": kind, "title": title, "date": None, "period": None, "url": url, "host": host,
           "provider": None, "scripted_download": HOST_ACCESS.get(host, "untested")}
    doc.update(extra)
    return doc


def _day_month(text: str, reference: Optional[date]) -> Optional[str]:
    """'25 Aug 2025' -> 2025-08-25. '20 Aug' -> the latest 20 August on or before ``reference``; None without it."""
    m = _DAY_MONTH.search(text)
    if not m or m.group(2).lower() not in _MONTHS:
        return None
    day, month = int(m.group(1)), _MONTHS[m.group(2).lower()]
    try:
        if m.group(3):
            return date(int(m.group(3)), month, day).isoformat()
        if reference is None:
            return None
        d = date(reference.year, month, day)
        if d > reference:
            d = date(reference.year - 1, month, day)
        return d.isoformat()
    except ValueError:
        return None


def parse_documents(html, as_of: Optional[str] = None) -> List[dict]:
    """The document links of a Screener company page (``html`` text or a parsed ``BeautifulSoup``).

    ``as_of`` (YYYY-MM-DD) completes year-less dates; by default the newest announcement timestamp on the page.
    Returns an empty list when the page has no documents section (older cached pages, some listings)."""
    soup = html if isinstance(html, BeautifulSoup) else BeautifulSoup(html, "html.parser")
    section = soup.find("section", id="documents")
    if section is None:
        return []
    docs: List[dict] = []
    stamps = sorted(t["datetime"][:10] for t in section.find_all("time") if re.match(r"\d{4}-\d{2}-\d{2}",
                                                                                     t.get("datetime", "")))
    ref_text = as_of or (stamps[-1] if stamps else None)
    reference = date.fromisoformat(ref_text) if ref_text else None

    for box in section.find_all("div", class_="documents"):
        classes = box.get("class") or []
        head = box.find("h3")
        heading = _text(head).lower() if head else ""
        if "annual-reports" in classes or heading.startswith("annual report"):
            for li in box.find_all("li"):
                a = li.find("a", href=True)
                if a is None:
                    continue
                title = _text(a)
                year = re.search(r"(?:19|20)\d{2}", title)
                src = li.find("span")
                prov = re.sub(r"^from\s+", "", _text(src).lower()) if src else None
                docs.append(_doc("annual_report", title, _absolute(a["href"]),
                                 period=f"FY{int(year.group(0)) % 100:02d}" if year else None, provider=prov))
        elif "credit-ratings" in classes or heading.startswith("credit rating"):
            for li in box.find_all("li"):
                a = li.find("a", href=True)
                if a is None:
                    continue
                sub = a.find("div")
                detail = _text(sub) if sub else ""
                title = _text(a)
                if detail and title.endswith(detail):
                    title = title[: -len(detail)].strip()
                prov = re.search(r"from\s+(\S+)", detail)
                docs.append(_doc("credit_rating", title or "Rating update", _absolute(a["href"]),
                                 date=_day_month(detail, reference), provider=prov.group(1).lower() if prov else None,
                                 date_text=detail or None))
        elif "concalls" in classes or heading.startswith("concall"):
            for li in box.find_all("li"):
                when = li.find("div")
                period = _text(when) if when else ""
                my = _MONTH_YEAR.search(period)
                for a in li.find_all("a", href=True):
                    kind = _CONCALL_LINKS.get(_text(a).lower())
                    if kind is None:
                        continue
                    label = {"concall_transcript": "Earnings call transcript",
                             "investor_presentation": "Investor presentation",
                             "concall_recording": "Earnings call recording",
                             "concall_notes": "Earnings call notes"}[kind]
                    docs.append(_doc(kind, f"{label}, {period}" if period else label, _absolute(a["href"]),
                                     period=period or None,
                                     date=(f"{my.group(2)}-{_MONTHS[my.group(1).lower()]:02d}"
                                           if my and my.group(1).lower() in _MONTHS else None)))
        else:  # announcements
            for li in box.find_all("li"):
                a = li.find("a", href=True)
                if a is None:
                    continue
                sub = a.find("div")
                detail = _text(sub) if sub else ""
                title = _text(a)
                if detail and title.endswith(detail):
                    title = title[: -len(detail)].strip()
                t = a.find("time")
                stamp = (t.get("datetime") or "")[:10] if t is not None else ""
                summary = re.sub(r"^.*?\s-\s", "", detail, count=1) if " - " in detail else ""
                docs.append(_doc("announcement", title, _absolute(a["href"]),
                                 date=stamp if re.match(r"\d{4}-\d{2}-\d{2}$", stamp) else None,
                                 provider="bse" if "bseindia" in a["href"] else None, summary=summary or None))
            for a in box.find_all("a", class_="button", href=True):
                if "corp-announcements" in a["href"]:
                    docs.append(_doc("announcements_index", "All exchange announcements (BSE)", a["href"],
                                     provider="bse", scripted_download="blocked"))  # a script-rendered page
    return docs


def documents_summary(docs: List[dict]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for d in docs:
        out[d["type"]] = out.get(d["type"], 0) + 1
    return out


_EMBEDDED_XML_URL = re.compile(r"https://[^\s\"'<>()]+?\.xml\b", re.I)


def discover_filing_urls(documents: List[dict]) -> List[str]:
    """Direct ``https://`` XBRL (``.xml``) URLs on ``filings.ALLOWED_HOSTS`` found in parsed Screener ``documents``."""
    from pathlib import Path
    from .filings import ALLOWED_HOSTS

    urls: List[str] = []
    seen = set()
    for doc in documents or []:
        if not isinstance(doc, dict):
            continue
        candidates = []
        if doc.get("url"):
            candidates.append(str(doc["url"]).strip())
        for key in ("summary", "title"):
            text = str(doc.get(key) or "")
            if ".xml" in text.lower():
                candidates.extend(_EMBEDDED_XML_URL.findall(text))
        for raw_url in candidates:
            parsed = urlparse(raw_url)
            if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
                continue
            if not Path(parsed.path).name.lower().endswith(".xml"):
                continue
            if raw_url not in seen:
                seen.add(raw_url)
                urls.append(raw_url)
    return urls


def research_pack_block(docs: List[dict]) -> dict:
    """The ``documents`` entry of the research pack."""
    return {
        "how_to_use": "Primary-source links from the Screener.in company page (no extra request). Start the "
                      "research here: the latest annual report, the last four earnings-call transcripts and "
                      "presentations, and the credit-rating rationale. Cite what you use in narrative.json "
                      "sources. 'scripted_download' says whether a plain scripted GET of the host worked when "
                      "the sources were tested (ok / blocked / untested); open blocked links in a browser.",
        "count": len(docs),
        "by_type": documents_summary(docs),
        "items": docs,
    }
