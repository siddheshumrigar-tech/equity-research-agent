# Step 5 source spike: what a script can fetch

Run on 4 December 2026 from the build machine (a cloud host outside India), with `requests` and `curl`, a
desktop Chrome User-Agent, at most about one request per second per site. A site that refused three or four
requests in a row was not probed further. "Browser" below means one check with a real Chromium session, used only
to learn whether an endpoint exists and to collect sample files; the engine cannot do that.

Tickers used: TCS (most probes), RELIANCE, TATATECH, MARUTI, ASIANPAINT (sample filings), and two end-to-end
live runs of the CLI (TATATECH with three filing URLs, LT without filings).

## Result in one table

| # | Source | Scripted access | Build on it? |
|---|---|---|---|
| a | Screener.in company page, "Documents" section | Works (already cached by the engine) | Yes: `equity_agent/documents.py` |
| a | Screener "Raw PDF" links of the quarterly table | Redirects to the login page | No |
| a | Files the documents link to: bseindia.com PDFs, NSE archive zips, icra.in | Work | Links listed; download not built |
| a | Company sites (tcs.com) | 403 | No: host agent opens them in a browser |
| b | BSE APIs (`api.bseindia.com`): announcements, shareholding, company header | 403 (Akamai), every attempt | No |
| b | BSE site pages (`www.bseindia.com/corporates/...`) | 200 but an empty script shell; data comes from the blocked API | No |
| c | NSE site and APIs (`www.nseindia.com/api/...`) | 403 (Akamai), with and without cookies | No |
| c | NSE archive host (`nsearchives.nseindia.com`): XBRL, PDFs, RSS feeds | Works, no cookies | Yes, when the URL is known |
| d | Segment table in results XBRL | File download works; finding the URL does not | Parser built; URL supplied by the user or host agent |
| d | Segment table in results PDFs | Not attempted (no PDF text library in the project; Screener's PDF links need a login) | No |
| e | 10-year G-sec yield: CCIL tenorwise indicative yields | Works | Yes: primary source of `equity_agent/market_refresh.py` |
| e | 10-year G-sec yield: RBI weekly rates table (FBIL par yield) | Works | Yes: fallback |
| e | Trading Economics, Investing.com | 200 with the figure in page text | Not used (commercial pages, no stable structure) |
| e | worldgovernmentbonds.com, Yahoo, Stooq, FRED | Placeholder / 404 / script challenge / timeout | No |
| f | Promoter pledge in the shareholding-pattern XBRL | File works when the URL is known; pledged and promoter share counts read from a sample | Parser built; not wired into the draft |

## a. Screener.in documents

* `https://www.screener.in/company/TCS/consolidated/`: 200, HTML, 331 KB. The section `<section id="documents">`
  is in the live page and in all six fixture pages (TATATECH, ASIANPAINT, TCS, RELIANCE, MARUTI, HDFCBANK) with
  four blocks: Announcements (5 recent, each with a timestamp and a one-line summary), Annual reports (up to 15
  years), Credit ratings (6) and Concalls (transcript, PPT and recording links per call; 12 to 48 calls).
* `https://www.screener.in/company/source/quarter/3365/9/2026/` (the "Raw PDF" link under each quarter): 302 to
  `/register/?next=...`. Needs a Screener login, so the results PDFs are not reachable through Screener.
* Linked files, one request per host:

| Host | Example | Result |
|---|---|---|
| `www.bseindia.com` | `/stockinfo/AnnPdfOpen.aspx?Pname=<guid>.pdf` | 302 to `/xml-data/corpfiling/AttachHis/<guid>.pdf`, then 200 `application/pdf` (723 KB) |
| `www.bseindia.com` | `/xml-data/corpfiling/AttachHis/<guid>.pdf` (annual report) | 206 on a range request, `application/pdf` |
| `archives.nseindia.com` | `/annual_reports/AR_49_TCS_2012_2013_....zip` | 206, `application/zip` |
| `www.icra.in` | `/Rationale/ShowRationaleReport/?Id=145048` | 200, HTML |
| `www.tcs.com` | `/content/dam/tcs/investor-relations/.../Q2 2026-27 Fact Sheet.pdf` | 403 (confirms the earlier note) |
| `youtu.be`, `www.youtube.com` | call recordings | 200, HTML |

  Other company and rating-agency hosts (ril.com, marutisuzuki.com, asianpaints.com, crisil.com, careratings.com,
  indiaratings.co.in) were not requested; the document list marks them `untested`.

**Recommendation.** Parse the section from the cached page (no extra request) and list the links in the research
pack. Built. Downloading and caching the files was left out: exchange-hosted PDFs do download, but the host agent
reads documents itself and a 50 MB annual report in the cache helps nobody until something in the engine reads
PDFs.

## b. BSE

| URL pattern | Result |
|---|---|
| `https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w?pageno=1&strCat=-1&strPrevDate=20260901&strScrip=532540&strSearch=P&strToDate=20261204&strType=C&subcategory=-1` | 403, Akamai "Access Denied" HTML (426 bytes). Same with `Referer` / `Origin` set to bseindia.com, after loading the home page in the same session, and with `curl --http2` and full Chrome headers |
| `https://api.bseindia.com/BseIndiaAPI/api/shpSecSummery_New/w?qtrid=&scripcode=532540` | 403, same page |
| `https://api.bseindia.com/BseIndiaAPI/api/ComHeadernew/w?quotetype=EQ&scripcode=532540&seriesid=` | 403, same page |
| `https://www.bseindia.com/` | 200, 16.8 KB script shell |
| `https://www.bseindia.com/corporates/results.aspx?Code=532540&...`, `shpSecurities.aspx?scripcd=532540&qtrid=131.00`, `shpPromoterNGroup.aspx?...`, `Comp_Resultsnew.aspx` | 301 to the extension-less path, then the same 16.8 KB shell: no data in the HTML |

Stopped after four refusals from the API host. **Not reliable; do not build on the BSE API.** The files on
`www.bseindia.com` (PDFs, and by extension `XBRLFILES/...xml`) are served, but their names carry a timestamp or
GUID that only the API gives.

## c. NSE

| URL pattern | Result |
|---|---|
| `https://www.nseindia.com/` | 403 (Akamai). From this host the site also redirects to `www.nseindia.in` |
| `https://www.nseindia.com/companies-listing/corporate-filings-financial-results` (to collect cookies) | 301 to `.in`, then 403; cookies `_abck`, `bm_sz` were set |
| `https://www.nseindia.com/api/corporates-financial-results?index=equities&symbol=TCS&period=Quarterly` with those cookies and a Referer | 403. `curl --http2` with full Chrome headers: 301 and nothing usable |
| `https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv` (and `archives.nseindia.com`) | 200, `text/csv`, 187 KB |
| `https://nsearchives.nseindia.com/content/RSS/Financial_Results.xml`, `Integrated_Filing_Financials.xml`, `Shareholding_Pattern.xml`, `Online_announcements.xml`, `Annual_Reports.xml` | 200, RSS. The last ~20 filings across all companies, with the XBRL / PDF link of each |
| `https://nsearchives.nseindia.com/corporate/xbrl/INDAS_<id>_<id>_<ddmmyyyyhhmmss>.xml` | 200, `application/xml`, 45-95 KB (results up to December 2024) |
| `https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_<id>_<ddmmyyyyhhmmss>_WEB.xml` | 200, `application/xml`, 50-110 KB (integrated filing, from March 2025) |
| `https://nsearchives.nseindia.com/corporate/xbrl/SHP_<id>_<ddmmyyyyhhmmss>_WEB.xml` | 200, `application/xml`, about 350 KB |

In a real browser the listing endpoints answer (200, JSON) and return the archive links:
`/api/corporates-financial-results?index=equities&symbol=RELIANCE&period=Quarterly` (130 rows, results up to
December 2024, field `xbrl`) and
`/api/integrated-filing-results?index=equities&symbol=RELIANCE&period_ended=all&type=Integrated%20Filing-%20Financials`
(fields `qe_Date`, `consolidated`, `type_Sub` Original / Revision, `xbrl`). From outside India the links point to
`nsearchives.nseindia.in`; the same path on `nsearchives.nseindia.com` works.

**Conclusion.** The archive host is reliable and needs nothing special. The listing API is not reachable by a
script from here, so the engine cannot find a company's filings by itself. The RSS feeds are a rolling window of
all companies (about 20 items), useful for a results-day watcher that polls (step 6), useless for looking up one
company's last three years.

## d. Segment data

The results XBRL carries the full SEBI segment table. Checked on 15 consolidated fourth-quarter filings (FY24,
FY25, FY26 of the five fixture tickers) and four small-company filings from the RSS feed:

* Two taxonomies, same element names: `in-bse-fin` (namespace `http://www.bseindia.com/xbrl/fin/2020-03-31/...`,
  up to December 2024) and `in-capmkt` (`http://www.sebi.gov.in/xbrl/2026-01-31/in-capmkt`, integrated filing).
* `IsCompanyReportingMultisegmentOrSingleSegment` ("Multi segment" / "Single segment"), `DescriptionOfSingleSegment`.
* Per segment, in a context of its own: `DescriptionOfReportableSegment`, `SegmentRevenue`,
  `SegmentProfitLossBeforeTaxAndFinanceCosts`, `SegmentAssets`, `SegmentLiabilities`. Totals in the period's main
  context: `SegmentRevenue`, `InterSegmentRevenue`, `SegmentRevenueFromOperations`, `RevenueFromOperations`.
* Values are absolute rupees whatever `LevelOfRounding` says (RELIANCE FY24 revenue from operations
  `9144720000000` = Rs 914,472 Cr).
* A fourth-quarter file holds the quarter (context `OneD`) and the full year (`FourD`).
* **Trap:** in the older taxonomy every context carries the quarter's dates, including `FourD`. The real period
  is in the facts `DateOfStartOfReportingPeriod` / `DateOfEndOfReportingPeriod`. The parser uses the facts.

What the fixtures' filings say:

| Ticker | Filed as | Segments | Segment total vs Screener revenue (FY24 / FY25 / FY26) |
|---|---|---|---|
| TCS | Multi segment | 6 industry verticals | 0.00% / 0.00% / 0.00% |
| TATATECH | Multi segment | Services, Technology solutions | 0.00% / +0.01% / -0.01% |
| RELIANCE | Multi segment | O2C, Oil and Gas, Retail, Digital Services, Others | +23.4% / +23.9% / +24.5% |
| MARUTI | Single segment | none ("no reportable segments") | n/a |
| ASIANPAINT | Single segment | none ("Paints and Home Décor") | n/a |

Three findings that shaped the build:

1. **"Multi segment" in the filing does not mean "businesses in different industries".** TCS and TATATECH file
   as multi-segment. Feeding the flag straight into `multi_segment` would have moved TCS to the multi-segment
   template, zeroed its EV/EBITDA weight and raised a high flag. Detection is therefore reported, and changes the
   model only behind an opt-in config switch and only for sectors without a template of their own.
2. **RELIANCE's segment revenue is gross**: before inter-segment sales (Rs 138,114 Cr in FY26) and including
   taxes collected. Net of inter-segment it is still 11% above Screener's revenue. The 2% rule of the revenue
   build cannot be met from the filing alone; the draft says so and leaves the fix to the host agent. Nothing is
   netted or scaled by the engine.
3. **Segment result is profit before tax and finance costs**, not EBITDA, so the multi-segment template's
   `ebitda_margin` cannot be pre-filled. The result is passed along as a reference only.

Roadmap "done when" (the five fixtures get a draft whose base-year segments reconcile within 2%): met for TCS and
TATATECH; RELIANCE gets a draft that states a 24.5% gap; MARUTI and ASIANPAINT get no draft because they report
one segment and the KPIs their templates need (units, volume growth) are not in any structured filing.

**Recommendation.** Keep the split: parser and draft in the engine, URL discovery outside it. Built:
`--fetch-filing URL_OR_FILE` downloads from the archive host (or copies a file) into
`cache/<SYMBOL>/filings/`; every run reads what is there.

## e. India 10-year G-sec yield

| Source | URL | Result | Verdict |
|---|---|---|---|
| CCIL, Tenorwise Indicative Yields | `https://www.ccilindia.com/web/ccil/tenorwise-indicative-yields` | 200, HTML, 146 KB. `<table id="dtTable">` with Date, Tenor Bucket, Security, YTM (%). Row `03-12-2026 / 9Y-10Y / 6.94% GS 2036 / 7.2967` | **Primary.** Official, daily, dated, one request, plain table. Mind the `10Y` row, which is a state loan (SGS) |
| RBI Weekly Statistical Supplement, ratios and rates | `https://www.rbi.org.in/Scripts/BS_NSDPDisplay.aspx?param=4` | 200, HTML, 115 KB. Row "10-Year G-Sec Par Yield (FBIL)": 7.32 for the week ended 27 Nov 2026 | **Fallback.** Official but weekly, and the date is split over two header rows |
| Trading Economics | `https://tradingeconomics.com/india/government-bond-yield` | 200, 498 KB; 7.35% on 4 Dec in page text | Not used: commercial page, figure only in prose and script data |
| Investing.com | `https://www.investing.com/rates-bonds/india-10-year-bond-yield` | 200, 834 KB | Not used, same reason |
| worldgovernmentbonds.com | `/bond-historical-data/india/10-years/` | 200 but values are `----` placeholders filled by script | No |
| Yahoo Finance | `query1.finance.yahoo.com/v8/finance/chart/^IN10YT=RR` | 404 "No data found" | No |
| Stooq | `stooq.com/q/d/l/?s=10yiny.b&i=d` | 200 with a JavaScript proof-of-work page | No |
| FRED | `fred.stlouisfed.org/graph/fredgraph.csv?id=INDIRLTLT01STM` | Read timeout (25 s) | No (and monthly) |
| FBIL | `https://www.fbil.org.in/` | 200, 1.5 KB script shell | No |

The CCIL figure (7.30%) and the config's Trading Economics figure are the same series to within a few basis
points on a given day (Trading Economics showed 7.35% intraday on 4 December; CCIL's row is the previous close).

**Recommendation.** CCIL first, RBI second, never a guess. Built in `equity_agent/market_refresh.py` and wired
into the CLI behind `--refresh-market` (also runnable standalone via `scripts/refresh_market_inputs.py`) and the
low-severity model flag `DAMODARAN_STALE` (> 200 days or missing table date). A dry run and a write were tested
live against a copy of the config on 4 December 2026 (7.22% of 11 Nov to 7.30% of 3 Dec; risk-free rate 5.35% to
5.43%); the repository config was not touched.

**Re-verified live on 8 December 2026** (`scripts/refresh_market_inputs.py`, dry run):
* **CCIL** (`tenorwise-indicative-yields`): HTTP 200. Benchmark row `07-12-2026 / 9Y-10Y / 6.94% GS 2036` gave
  `gsec_10y_yield = 0.0729` (7.29%, vs 0.0722 on 11 Nov 2026) and `risk_free_rate = 0.0542` (5.42% = 7.29% -
  1.87% India default spread). `damodaran_note` flagged the `Jan 2026` country risk table at 341 days old.
  Nothing was written to `config/market.json`.
* **RBI Weekly Statistical Supplement** (`BS_NSDPDisplay.aspx?param=4`): HTTP 200, parsed cleanly (`7.32%` for
  week ended `2026-11-27`, `10-Year G-Sec Par Yield (FBIL)`). Note that because the Friday WSS reports the prior
  week's Friday, the quote was 11 days old on Tuesday 8 December (1 day past `MAX_AGE_DAYS = 10` when CCIL is
  bypassed; CCIL's daily series is 1 day old and serves as primary).

## f. Promoter pledge

* The shareholding-pattern XBRL (`in-bse-shp` taxonomy, `SHP_<id>_<timestamp>_WEB.xml` on the NSE archive host)
  downloads like the results files. Two files from the RSS feed were read: one without a pledge (Allcargo
  Logistics, 30 Sep 2026) and one with (Simplex Infrastructures, 30 Nov 2026).
* Yes/no elements in context `MainI`: `WhetherAnySharesHeldByPromotersAreEncumberedUnderPledged`,
  `...EncumberedUnderNonDisposalUndertaking`, `...EncumberedOtherThanByWayOfPledgeOrNDU`.
* Counts in context `ShareholdingOfPromoterAndPromoterGroup_ContextI`: `NumberOfShares` (promoter holding),
  `NumberOfSharesEncumberedUnderPledged`, `NumberOfSharesEncumbered` (all encumbrances; equal to the pledge count in the sample) and
  `EncumberedShareUnderPledgedAsPercentageOfTotalNumberOfShares`. For Simplex: 9,421,636 pledged of 30,200,267
  promoter shares = 31.2%, which is the filing's own percentage and exactly the `pledged_share` definition of
  `analyst_inputs.promoter_pledge`. A file that answers "no" carries no count elements.
* `DateOfReport` gives the as-of date.
* Finding a company's file has the same problem as the results: the NSE listing API
  (`/api/corporate-share-holdings-master?index=equities&symbol=...`, not tested) sits behind the same wall, and
  the BSE shareholding API returned 403.

**Partly built.** `filings.parse_shareholding_xbrl` reads the pledge from a file (tested on both samples). It is
not wired in: the filing store accepts results filings only and the draft does not pre-fill `promoter_pledge`.
`promoter_pledge` stays a host-agent input for now.

## What the next attempt should try

1. **Discovery by the host agent or a browser tool.** The listing endpoints work in a real browser. A host agent
   with a browser can call them and pass the `xbrl` links to `--fetch-filing`. A small helper that prints the two
   API URLs for a symbol would save it the navigation.
2. **Run from an Indian IP.** The redirect to `nseindia.in` and the blanket 403 suggest geography plays a part.
   Repeat rows b and c from a machine in India before concluding the APIs are closed to scripts everywhere.
3. **RSS watcher** for step 6 (results-day refresh): poll `Integrated_Filing_Financials.xml` every few minutes
   and match on company name; it carries the XBRL link the moment a company files.
4. **Pledge:** let the filing store take shareholding files next to results files, pre-fill `promoter_pledge`
   in the draft from `parse_shareholding_xbrl` (two consecutive quarters give `previous_share`), and decide whether
   non-disposal undertakings and other encumbrances count (the parser reads pledges only).
5. **PDF route** only if XBRL discovery stays closed: the BSE results PDF behind Screener's "Raw PDF" needs a
   Screener login; the announcement PDFs listed under Documents sometimes are the results. Needs a PDF text
   library (new dependency) and tolerant table parsing; scanned filings will not work.
6. **Live Screener peers.** Not part of this step, but seen in both live runs: the peers request
   (`/api/company/<warehouse-id>/peers/`) returned a non-200 (405 to a plain GET), so the live peer set was empty
   and EV/EBITDA was left out. The fixtures are unaffected. Worth checking before step 6's layout canary.

## Tracker notes (for whoever updates TRACKER.md)

* Step 5 status: first part done on `feat/research-inputs` (source spike, documents, segment parser and store,
  draft analyst inputs, reconciliation lints, market refresh). Open: automatic discovery of filings, wiring the
  pledge parser into the draft, EBITDA by segment, Excel follow-ups.
* New files: `equity_agent/documents.py`, `filings.py`, `draft_inputs.py`, `market_refresh.py`;
  `scripts/refresh_market_inputs.py`, `scripts/trim_filing_sample.py`; `tests/fixtures/filings/` (15 trimmed real
  results filings and two shareholding patterns), `tests/fixtures/market/` (two trimmed pages).
* No new dependency.

## Non-lender financials verification

Live check on 8 December 2026 via `ScreenerClient` and `pipeline.analyse(...)` (into a temporary cache, removed
after the check) for four NSE-listed non-lender financial companies across exchanges, asset management and
stockbroking (resolving the Step 1 open question in `ROADMAP.md`):

| Symbol | Company | Screener `sector_path` (both views) | Statement layout | `unsupported_financial` | `analyse(...)` result |
|---|---|---|---|---|---|
| `BSE` | BSE Ltd | `Capital Markets` / `Exchange and Data Platform` | Standard industrial (`Sales`, `Operating Profit`, `Fixed Assets`; `is_bank_layout = False`) | `None` | Exit 0 (industrial model, consolidated; price Rs 4,056.90, target Rs 3,741.25, SELL) |
| `MCX` | Multi Commodity Exchange of India Ltd | `Capital Markets` / `Exchange and Data Platform` | Standard industrial (`is_bank_layout = False`) | `None` | Exit 0 (industrial model, consolidated; price Rs 4,118.50, target Rs 6,061.80, BUY) |
| `HDFCAMC` | HDFC Asset Management Company Ltd | `Capital Markets` / `Asset Management Company` | Standard industrial (`is_bank_layout = False`) | `None` | Exit 0 (industrial model, consolidated; price Rs 2,640.80, target Rs 1,720.21, SELL) |
| `ANGELONE` | Angel One Ltd | `Capital Markets` / `Stockbroking & Allied` | Standard industrial (`is_bank_layout = False`) | `None` | Exit 0 (industrial model, consolidated; price Rs 387.00, target Rs 325.90, SELL) |

All three sub-industries (`Exchange and Data Platform`, `Asset Management Company`, `Stockbroking & Allied`) sit
under Screener's `Capital Markets` sector, report in the standard operating/industrial statement layout rather
than the bank layout, and run end to end through the industrial 3-statement + DCF/multiples engine with exit code
0. If Screener ever switched any of these `Capital Markets` paths to the bank statement layout,
`bank.data.kind_from_path` rejects them cleanly with `BankNotSupported` (exit 3) instead of applying bank or NBFC
weights.
