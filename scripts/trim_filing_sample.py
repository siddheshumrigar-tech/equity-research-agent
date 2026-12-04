"""Cut a financial-results XBRL file down to the facts ``equity_agent/filings.py`` reads, for a test sample.

    python scripts/trim_filing_sample.py downloaded.xml tests/fixtures/filings/SYMBOL/downloaded.xml

Keeps the root element with its namespaces, the general information, revenue from operations, the segment table
and the contexts and units those facts use. Values are not changed. A full filing is 50-110 KB; the sample is
about a fifth of that.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

KEEP = {"ScripCode", "Symbol", "ISIN", "NameOfTheCompany", "DateOfStartOfFinancialYear", "DateOfEndOfFinancialYear",
        "DateOfBoardMeetingWhenFinancialResultsWereApproved", "LevelOfRounding",
        "LevelOfRoundingUsedInFinancialStatements", "ReportingQuarter", "TypeOfReportingPeriod",
        "NatureOfReportStandaloneConsolidated", "WhetherResultsAreAuditedOrUnaudited",
        "IsCompanyReportingMultisegmentOrSingleSegment", "DescriptionOfSingleSegment",
        "DateOfStartOfReportingPeriod", "DateOfEndOfReportingPeriod", "RevenueFromOperations",
        "DescriptionOfReportableSegment", "SegmentRevenue", "InterSegmentRevenue", "SegmentRevenueFromOperations",
        "SegmentProfitLossBeforeTaxAndFinanceCosts", "SegmentFinanceCosts", "SegmentProfitBeforeTax",
        "SegmentAssets", "SegmentLiabilities"}
_FACT = re.compile(r"<([\w-]+):(\w+)\s[^>]*?contextRef=\"([^\"]+)\"[^>]*?(?:/>|>.*?</\1:\2>)", re.S)
_CONTEXT = re.compile(r"<xbrli:context id=\"([^\"]+)\".*?</xbrli:context>", re.S)
_UNIT = re.compile(r"<xbrli:unit id=\"([^\"]+)\".*?</xbrli:unit>", re.S)


def trim(text: str) -> str:
    head = re.match(r"(?s)(.*?<xbrli:xbrl\b[^>]*>)", text)
    if head is None:
        raise SystemExit("not an XBRL instance")
    schema = re.search(r"<link:schemaRef[^>]*/>", text)
    facts = [m for m in _FACT.finditer(text) if m.group(2) in KEEP]
    used = {m.group(3) for m in facts}
    units = {u for m in facts for u in re.findall(r"unitRef=\"([^\"]+)\"", m.group(0))}
    parts = [head.group(1), "<!-- Trimmed test sample (scripts/trim_filing_sample.py): general information, revenue "
                            "from operations and the segment table only. Values unchanged. -->"]
    if schema:
        parts.append(schema.group(0))
    parts += [m.group(0) for m in _CONTEXT.finditer(text) if m.group(1) in used]
    parts += [m.group(0) for m in _UNIT.finditer(text) if m.group(1) in units]
    parts += [m.group(0) for m in facts]
    parts.append("</xbrli:xbrl>")
    return "\n".join(parts) + "\n"


def main(argv) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    src, dst = Path(argv[0]), Path(argv[1])
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(trim(src.read_text(encoding="utf-8")), encoding="utf-8")
    print(f"{src.name}: {src.stat().st_size:,} -> {dst.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
