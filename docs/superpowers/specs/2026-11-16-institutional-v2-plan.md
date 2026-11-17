# Institutional-grade equity research agent, v2: plan

Status: approved by the user on 16-Nov-2026. Progress is tracked in [HANDOFF.md](HANDOFF.md). The v1 design and its
results are in [2026-11-11-institutional-upgrade-design.md](2026-11-11-institutional-upgrade-design.md) and
[baseline.md](baseline.md).

## Goal

Make the Excel model and the PDF report good enough for an institutional investment committee to use as decision
support:

* every number traces to a reported figure, a live formula or a sourced analyst input;
* the forecast and the valuation hold up under review (no flat averages, no mechanical mean reversion, real downside);
* the presentation has no errors, repeats or wasted pages.

The output stays model-generated research. It keeps the SEBI disclaimers and states whether a human analyst reviewed
it. A human analyst should sign off before an investment decision.

## Problem (audit of 16-Nov-2026)

The audit covered the final TCS report page by page (`output/checkpoint/final/pages/TCS/`), the Excel dashboard
screenshot (`docs/assets/screenshots/tcs_excel_dashboard.png`), the run logs for all 5 tickers and the code that writes
both files.

**Model and valuation (affect both files and change ratings)**

1. Every forecast driver is one flat 3-year average for all 5 years (TCS: +5.8% growth and 26.7% margin every year).
   ASIANPAINT's 3-year CAGR is 1.0%, so its DCF is Rs 452 vs CMP Rs 2,550 (SELL -39%). The DCF-vs-multiples flag fires
   for 3 of 5 stocks.
2. FY1 ignores reported quarters. TCS H1 FY27 revenue 72,275 + 73,188 = 145,463 (+12.6% YoY), yet FY27E 282,513 is
   below TTM 283,248 (implies H2 down about 0.6% YoY). Only a MEDIUM flag.
3. Depreciation (on gross block, includes right-of-use assets) exceeds capex (% of revenue, excludes lease additions);
   lease liabilities are held flat. TCS net block falls 31,343 -> 17,403 while revenue grows 32%; net reinvestment is
   negative for 5 years and flips positive in the first fade year (FCFF 66,120 -> 63,785). ROIC hits the 100% cap, so
   terminal RONIC is 55.7%.
4. P/E = full reversion to the 5-year mean (TCS 27.7x vs 16.4x trailing). This alone makes TCS a BUY; at a partial
   reversion the call is closer to ADD (est.).
5. Scenarios reuse the same multiples, WACC and terminal growth. TCS bear value Rs 2,624 is above CMP Rs 2,472.
6. Actual-year tax = PBT x Screener's rounded integer tax %; the error lands in "Minority, associates & other"
   (TCS -201, -192, -221, +201, +316) and feeds the minority driver. EPS is before minority interest.
7. Peers: Screener's first 6 same-industry companies, filter 0-100x only, no outlier trimming. RELIANCE is valued on
   refiners at 5.3x EV/EBITDA. Football field uses the full min-max peer range (TCS 9x-34x).
8. The DCF is dated at the last fiscal year-end (31-Mar-26) but compared with today's price (about 5% low on TCS, est.).
9. Exceptional items stay in history (TCS FY26 other income -124 Cr; P/E history uses reported EPS).
10. Free cash flow series splice actual CFO - capex with forecast FCFF (PDF Exhibit 25, Dashboard FCF chart).
11. Two prices (2,472 Screener, 2,475 yfinance) and two 52-week ranges (3,187 / 1,961 vs 3,350 / 1,976).

**Excel**

1. Not all live formulas, although the README says so: Scenarios bull/bear and probability-weighted value are pasted;
   P/E-history prices and share counts are pasted (shares worked back from the engine's own P/E); the "Fade years"
   input does nothing; rating thresholds are literals; Cover values are static text; Drivers history is pasted.
2. No cached values (only `fullCalcOnLoad`), so previews and pandas show blanks.
3. `IFERROR(...,0)` hides errors as zeros; the working-capital glide gives `#VALUE!` when last-year days are "n/a".
4. Dashboard: share box labels end in " -", "Market Cap (₹ C" truncated, tiny Sector text, STATUS row unfilled, no
   upside; cost cards coloured as if higher is better; "Revenue Growth Y-o-Y" plots levels; the pie sums to revenue +
   other income and shows 0% slices; Material Cost 43 Cr bar for TCS; E6 does not drive the revenue or FCF charts.
5. No print setup, protection or named ranges; labels cut off in column A; Analyst Inputs formats any value under 5 as
   a percentage; "-0.0" in some cells.
6. Missing vs a professional model: revenue build, quarterly sheet, checks sheet, target sensitivity and football field
   on Valuation Summary, reverse DCF in Excel, debt / lease / minority schedules.
7. Some tests assert current defects (`T2:V6` merge, `W7 == "STATUS"`, the "Revenue Growth Y-o-Y" title).

**PDF**

1. Repeated charts: "Revenue and EBITDA margin" on page 1, Exhibit 7 and Exhibit 19; "Cash generation" as Exhibits 4
   and 9 (thesis `exhibit` keywords redraw existing charts).
2. Wasted pages: p11 about 90% blank (one catalyst row), p5, p13 and p15 40-50% blank.
3. Exhibit 36 "Analyst inputs" lists catalysts (change no numbers), prints raw URLs, narrow Value column.
4. Percent axes repeat labels (28%, 28%, 28%, 27%); "400k" for ₹ Cr; DuPont axes without units; peer lines clipped.
5. Technical page: bullets say support -7.1%, table says +7.6%.
6. PESTLE missing "Legal"; the validator never checks completeness of PESTLE, Porter, SWOT or ESG.
7. "Market share" is share of 7 listed peers; same text in every row; chart repeats the table.
8. Risk impacts on the target are agent guesses, never checked against the bear case.
9. Football field: wrong 52-week range, full min-max peer band, CMP / Target labels on top of their lines.
10. "-0.0", "Ytd Growth Gap", "quarter(s)"; raw URLs and the logo CDN URL in sources; narrative lint never shown;
    headings can be orphaned; no table of contents or bookmarks; no change in estimates or target-price history.

**Housekeeping**

* Files directly in `output/` are stale (`TCS_summary.json` still says STRONG ACCUMULATE). Current results are in
  `output/checkpoint/final/`.
* Offline test fixtures cover only TATATECH and ASIANPAINT (plus HDFCBANK for the bank rejection), so lease,
  exceptional-item and conglomerate cases are untested.

## Decisions agreed with the user

1. **Scope:** fix everything above, in phases: model first, then Excel, then PDF. Ratings will change.
2. **P/E:** base multiple = current + 50% of the gap to the 5-year median P/E, on EPS excluding exceptional items, with
   years above 2x the median excluded. Bear = min(current, base - 1 SD); bull = max(current, base + 1 SD).
3. **EV/EBITDA:** Tukey-trimmed (1.5 x IQR) peer median in the base case; 25th percentile in the bear case and 75th
   percentile in the bull case.
4. **Scenario stress:** WACC +1 pp bear / -1 pp bull; terminal growth -1 pp bear / +0.5 pp bull, capped below the
   risk-free rate; growth, margin, capex and RONIC offsets as today. All settings in `config/market.json`.
5. **FY1:** reported year-to-date + last year's remaining quarters x (1 + YTD YoY growth); EBITDA on the YTD margin.
   An analyst override wins.
6. **Years 2-5:** straight-line glide from FY1 to long-run anchors. Growth anchor = average of the 10-year company CAGR
   and the trimmed peer-median 5-year growth, bounded between terminal growth and 20%. Margin anchor = 10-year company
   median EBITDA margin.
7. **Reinvestment:** capex = maintenance (non-lease depreciation x (1 + growth)) + growth (delta revenue /
   sales-to-capital, 5-year median, bounded). Depreciation capped at opening net block, with retirements. CWIP held as
   a ratio to capex. Lease additions and liabilities forecast. Fade-stage reinvestment glides from the year-5 rate to
   g / RONIC.
8. **Tax and EPS:** tax = PBT - net profit; minority from Screener "Minority share"; EPS on "Profit for EPS"; adjusted
   PAT = "Profit excl Excep"; exceptional items from the other-income and net-profit schedules.
9. **DCF timing:** discount from the valuation date (stub FY1, latest reported balance sheet).
10. **Consistency:** one price, one price date, one 52-week range everywhere. One FCF definition: CFO - capex in charts;
    FCFF only in the DCF.
11. **Revenue build:** 5 fixed sector templates (IT services, autos, consumer, multi-segment, generic). The host agent
    supplies at least 3 reported years plus each forecast year, every KPI sourced. The base year must match reported
    revenue within 2%; a smaller gap is shown as a reconciling line. Missing inputs fall back to top-down growth, with
    a warning in `summary.json` and the PDF.
12. **New features:** Excel Quarterly, Schedules, Ratios, Checks and Revenue Build sheets; target sensitivity, football
    field, implied multiples and reverse DCF in Excel; PDF table of contents and bookmarks, change in estimates and
    target-price history.
13. **Git:** v1 is already committed and pushed on `main` (HEAD `0f36110` on 16-Nov-2026, working tree clean). All v2
    work happens on a new branch `feature/institutional-v2` off `main`, one commit per task with tests green.
14. **Tests:** offline fixtures for TATATECH, ASIANPAINT, TCS and RELIANCE; live two-step runs for all 5 tickers at
    the end.
15. **Unchanged:** CLI, exit codes, output file names, `write_pdf(path, res)` signature. The engine makes no LLM calls.
    Every new valuation or forecast item is a live Excel formula with an Excel-vs-Python parity test.

## Success criteria

* All tests pass; Excel matches Python for every new item.
* No exhibit appears twice; no "-0.0" anywhere; every PDF page except the last (and the one before the statements) is
  at least 60% filled; no page ends on a heading.
* One price, price date and 52-week range across the report and the workbook.
* Every high flag answered; every Checks-sheet item passes on the fixtures.
* A before/after ratings table for all 5 tickers in `baseline.md` and this spec.

## Findings and code locations

Line numbers come from the audit and are approximate (+/-2).

**Model**

* Flat drivers: `drivers.py` `WINDOW = 3`; `Drivers.value` varies by year only for `dso` / `dio` / `dpo` (glide) and
  analyst overrides. `model_engine.py:78` `cur["sales"] = prev["sales"] * (1 + dv("sales_growth", t))`.
* Reinvestment: `model_engine.py:85` depreciation on prior gross block; `:95` capex = sales x `capex_pct`; `:97-98`
  CWIP drains over `cwip_years`; `:103-105` investments, minority, borrowings, lease liabilities, equity capital and
  loans held flat. `valuation.py` fade stage `reinv = nopat * gk / rk`; ROIC capped at `roic_cap` 1.0.
* Tax / minority: `financials.py:286` `L["tax"] = [round(p * t, 2) ...]`; `:288` `minority_other` residual.
* Relative valuation: `valuation.py:400-407` `_relative_values` uses `pe_mean * eps`; `:459` `statistics.mean`;
  `:539` scenarios call `_relative_values` with the same `pe_mean` and `peer_mult`; `pe_low` / `pe_high` computed but
  unused. `Valuation.pe_median` returns the mean.
* DCF timing: discount periods `j + 0.5` from the fiscal year-end; bridge from the Mar balance sheet; `ntm_weight`
  used only for NTM earnings.
* Peers: `peers.py` takes Screener's same-industry first `max_peers`; `EV_EBITDA_RANGE = (0, 100)` is the only filter.
* Checks: `checks.py` `YTD_GROWTH_GAP` is MEDIUM; message says "quarter(s)"; no FY1E-below-TTM, ROIC-capped or
  bear-above-price checks.
* Prices: technicals use yfinance auto-adjusted closes (`market_data.py` `_series`, `technicals.py` 52-week from
  `close[-252:]`); football field uses Screener High / Low (`financials.py` `high_52`, `low_52`).
* Shares = market cap / price (`financials.py` about 93-96), held constant.
* Tokens: `narrative.py` `"wacc": _pct(v.wacc, 2)`; `"roe"` token gives 51.8% vs 49.0% FY26 ROE.
* FCF splice: `report/metrics.py:38` `out["fcf"] = list(L["fcf"]) + list(F["fcff"])`; same in the Excel Cash Flow
  `fcf` row and `dashboard.py` `build_calc`.

**Excel** (`excel_writer.py`, `dashboard.py`)

* Pasted values: `write_scenarios` (`_put(..., color=GREY)`), P/E history price and shares in
  `write_valuation_summary`, `write_cover` strings, Drivers history columns.
* Fade-years input on Drivers has no effect (DCF uses a literal `k / nfade`).
* `_rating_formula` embeds thresholds; g cap `C16-0.01` and other constants are literals.
* `IFERROR(...,0)` in Income Statement growth / margins / tax rate, Cost Breakdown, PP&E, Balance Sheet ratios, DCF
  EBIT margin, Dashboard_Calc.
* `wb.calculation = CalcProperties(fullCalcOnLoad=True)`; no cached values, names, protection or print setup.
* Dashboard: `build_dashboard` share box rows with " -" labels, column W width 13, `T2:V6` merge and fill
  `range(2, 7)`; `CARDS` without a direction flag; revenue chart series = `lay.hist + 1` (levels); pie slices
  `=MAX(0, ...)`; FCF actual + forecast series joined at the last actual year.
* Data validation exists on Drivers C4 (`1,2,3`) and Dashboard E6.

**PDF** (`equity_agent/report/`)

* `builder.py:45-72` hard `PageBreak` after story charts, narrative, assumptions, valuation, technical, risks and
  statements; `CondPageBreak(300)` / `(260)` / `(200)`.
* `layout.py` `Exhibits.make(..., keep=True)` wraps every exhibit in `KeepTogether`; `common.pair()` puts exhibits in
  one table cell; `front.py` `KeepInFrame(..., mode="shrink")` with a fixed 118 pt chart.
* `sections/research.py` `THESIS_EXHIBITS` and `_thesis_chart` redraw charts shown elsewhere; `_market_share` builds a
  table and a chart from the same data.
* `analyst_inputs.py` `entries()` appends segments and catalysts; `source_text()` includes the URL;
  `sections/appendix.py` renders `rationale - source`.
* `charts.py` percent formatters `f"{v:.0f}%"`; `_k` formats `400k`; `small_multiples` no units or floor;
  `peer_history` lets peers run off the panel; football labels centred on their lines.
* `sections/technical.py` `_vs()` = price / level - 1 in the table; bullets use level / price - 1.
* `narrative.py` `validate_narrative` rejects only unknown PESTLE / SWOT / Porter keys; `impact_on_tp_pct` unchecked;
  `exhibit` unchecked; lint stored on `Narrative.lint` and never rendered.
* `sections/valuation.py` `flags_block` title-cases codes ("Ytd Growth Gap").
* No table of contents, bookmarks, change in estimates or target history anywhere in the package.

**Data available** (verified in `cache/TCS/consolidated/`)

* `schedule_profit-loss_net_profit.json`: "Minority share" (FY24 -191, FY26 -244), "Exceptional items AT" (FY26
  -3,131), "Profit excl Excep" (FY26 52,585), "Profit for EPS" (FY24 45,908, FY26 49,210), "Profit for PE".
* `schedule_profit-loss_other_income.json`: "Exceptional items" pre-tax (FY26 -4,176), "Other income normal"
  (FY26 4,052).
* Screener has no segment, volume, headcount or constant-currency data; revenue-build KPIs must come from the host
  agent through `analyst_inputs.json` (extend the existing `segments` and `sotp` blocks).
* Lease liabilities (TCS): 9,392 (Mar-25), 11,283 (Mar-26), 11,808 (Sep-26).

## Solution

```mermaid
flowchart LR
    A[Screener + yfinance] --> B[Financials: exact tax, minority,<br/>exceptional items, adjusted EPS]
    B --> C[Market snapshot:<br/>one price, date, 52w range]
    B --> D[FY1 anchored on<br/>reported quarters]
    K[analyst_inputs:<br/>KPIs, segments, SOTP, shocks] --> E
    D --> E[Revenue build template<br/>or top-down path to anchors]
    E --> F[3-statement forecast +<br/>capex, lease, minority schedules]
    F --> G[DCF from valuation date]
    F --> H[Relative: partial P/E reversion,<br/>trimmed peers, SOTP]
    G --> I[Full-stress scenarios]
    H --> I
    I --> J[Checks + flags]
    J --> L[Excel: live formulas, Checks,<br/>Quarterly, Schedules, Revenue Build, Ratios]
    J --> M[PDF: contents, no repeats,<br/>change in estimates]
    N[narrative: complete frameworks,<br/>review status] --> M
    M --> O[Run history]
    O --> M
```

## Tasks

Each task ends with the full test suite green, a demo the user can see, a commit, and an update to the tracker in
HANDOFF.md.

### Phase 0: Baseline

**Task 1: Branch, TCS and RELIANCE fixtures, results snapshot**

* Create `feature/institutional-v2` from `main` (`0f36110`). First commit: this plan and the updated HANDOFF.md.
* Copy `cache/TCS` and `cache/RELIANCE` (page, schedules, market, assets / logo, `peers/peers.json`) into
  `tests/fixtures/screener/<SYM>/` in the layout `scripts/capture_fixture.py` writes. Copying keeps the 11-12 Nov data
  instead of refetching.
* Add `res_tcs` and `res_reliance` (and built / recalc variants as needed) to `tests/conftest.py`.
* Add `scripts/snapshot_results.py`: runs the 4 fixtures offline and writes `tests/fixtures/baseline_snapshot.json`
  (target, rating, DCF, DCF 12m, P/E value, EV/EBITDA value, TV share, flags). It is the "before" record for the final
  table, not a test assertion.
* Tests: TCS and RELIANCE load offline and `write_outputs` succeeds; full suite green.
* Demo: test count and the snapshot contents.

### Phase 1: Reported data

**Task 2: Exact tax, minority, attributable profit, exceptional and adjusted figures**

* `financials.py`: tax = PBT - net profit; `minority_share` from "Minority share"; `profit_attributable` from "Profit
  for EPS"; pre-tax exceptional items from the other-income schedule, after-tax from the net-profit schedule;
  `adjusted_pat` = "Profit excl Excep". Any associate / rounding residual above 1 Cr -> warning. Missing schedules ->
  current method plus a warning.
* `drivers.py`: tax rate on adjusted PBT; `minority_pct` = minority / PAT. `model_engine.py`: EPS on attributable
  profit.
* Excel Income Statement rows: exceptional items, reported tax, PAT, minority, attributable profit, adjusted PAT,
  reported and adjusted EPS. PDF statements, key financials, quarterly tables and tokens use them.
* Tests: TCS FY24 tax 15,898, minority -191, attributable 45,908; FY26 adjusted PAT 52,585; parity; existing ratio
  parity still passes.

**Task 3: One market snapshot and consistent tokens**

* `market_data.py` `MarketSnapshot`: CMP = newer of Screener price (timestamped at fetch) and yfinance last unadjusted
  close; 52-week high / low from unadjusted daily highs and lows; technical levels on unadjusted closes.
* Use it in the PDF sidebar, technical page, football field and tokens, and in the Excel share box.
* `PRICE_DATE_LAG` flag when the price is more than 3 trading days older than the report date.
* Tokens: `wacc` 1 decimal; `roe` = latest FY ROE from `ratios.annual`; replace the `pe_median` name (mean vs median).
* Tests: the same 52-week text on page 1, the technical page and the football field; every token equals its table
  value.

### Phase 2: Forecast engine

**Task 4: Quarterly sheet and FY1 anchored on reported quarters**

* FY1 revenue = YTD + same quarters last year x (1 + YTD YoY); FY1 EBITDA = YTD EBITDA + remaining revenue x YTD
  margin. Only when at least one FY1 quarter is reported; analyst override wins.
* Excel "Quarterly" sheet: last 12 quarters, YoY, QoQ, TTM, YTD block and the FY1 calculation as live formulas; Drivers
  FY1 links to it.
* HIGH checks `FY1E_BELOW_TTM` and `IMPLIED_REMAINING_DECLINE`. PDF Exhibit 18 shows YTD + remaining = FY1E.
* Tests: TCS FY1E = 145,463 + H2 FY26 x 1.126 and >= TTM; MARUTI seasonality kept; parity.

**Task 5: Driver paths to long-run anchors**

* Growth and EBITDA margin glide linearly from FY1 to the anchor by year 5 (decision 6). `anchors` section in
  `market.json` with method notes.
* Drivers sheet: history columns as `AVERAGE` formulas over statement rows; anchor cells; G:K interpolation formulas;
  bull / bear offsets as formulas. PDF Exhibits 32 and 35 updated.
* Tests: monotonic paths; overrides win; parity every year.

**Task 6: Consistent capex, depreciation, CWIP and fade reinvestment**

* Decision 7. `ROIC_CAPPED` flag; `ronic_cap` in config. PP&E and DCF sheets updated; reinvestment-rate row in PDF
  Exhibit 40.
* Tests: TCS net block FY31E >= FY26A; FCFF FY31E -> FY32F within 10%; reinvestment >= 0 when growth > 0; parity.

**Task 7: Lease, minority and share-count schedules**

* Lease additions from lease-liability changes and lease payments (financing cash-flow schedule), else grow with
  revenue; lease liability roll-forward. Minority roll-forward: opening + share of profit - minority dividends.
* One EV definition including minority interest for the company, current EV and peers (align balance-sheet dates).
* Shares = attributable profit / reported EPS.
* Excel "Schedules" sheet (debt, lease, minority, shares) linked to the Balance Sheet.
* Tests: balance check every year; roll-forwards; parity.

### Phase 3: Valuation

**Task 8: DCF from the valuation date**

* Valuation-date input; periods from that date; only the remaining fraction of FY1 FCFF; net debt from the latest
  reported balance sheet (half-year when available). Mid-year convention and 12-month roll kept. Excel valuation-date
  cell and `YEARFRAC` periods.
* Tests: valuation date = fiscal year-end reproduces the old result; parity.

**Task 9: Partial P/E reversion, trimmed peers, multi-segment guard**

* Decisions 2-3. Peers: Tukey trim, 25th / 75th percentiles, aligned dates. HIGH flag `MULTI_SEGMENT_NO_SOTP`; while
  open, peer EV/EBITDA weight = 0 unless the agent supplies a peer set.
* Excel: Peers helper columns with `QUARTILE.INC`, trimmed `MEDIAN` and percentiles as formulas; reversion formula on
  Valuation Summary. PDF Exhibits 28-29 mark excluded peers.
* Tests: TCS base P/E per formula; outliers excluded; RELIANCE flagged; parity.

**Task 10: Full-stress scenarios, reverse DCF, target sensitivity**

* Every scenario input on Drivers uses `CHOOSE($C$4, base, bull, bear)` (P/E, EV/EBITDA percentile, WACC offset, g
  offset, RONIC share, growth, margin, capex).
* Spike: Scenarios sheet, reverse-DCF grid and target sensitivity grids (WACC x g on the target; P/E x NTM EPS) as Excel
  data tables (openpyxl `DataTableFormula`), verified with LibreOffice (install needs the user's UAC approval). If no
  engine evaluates data tables, keep stored values labelled "snapshot at build" with a stale-check cell.
* HIGH flag `BEAR_ABOVE_PRICE`.
* Tests: bear < base < bull for every fixture; C4 switch matches Python for all three cases; data tables match Python
  when supported.

**Task 11: Checks, flag titles, live cover**

* `FLAG_TITLES` map in `checks.py` for every code; correct pluralisation.
* Excel "Checks" sheet: balance, cash reconciliation in actual years, net block >= 0, WACC > g, TV share limit, weights
  sum to 1, scenario order, plus the credibility flags and a master status cell shown on Cover and Dashboard. Cover
  values as live links.
* Tests: each check fires on a synthetic case; master cell OK on fixtures; every flag code has a title.

### Phase 4: Revenue build

**Task 12: Framework, consumer template, generic fallback**

* `equity_agent/revenue_build.py`: template registry (key, sector / industry matchers, KPIs with units, forecast
  function, Excel writer). Detection from Screener sector / industry; `template` input overrides.
* `analyst_inputs.revenue_build`: `template`, `history` (>= 3 reported years), `forecast`, source per KPI. Validation:
  sources, history length, base year within 2% of reported revenue. Lint when build FY1 differs from the quarter anchor
  by more than 3% (the build wins).
* Consumer template: per segment, growth = (1 + volume)(1 + price/mix) - 1.
* Generic fallback warning "Revenue build not provided; top-down growth used" in `summary.json` and the PDF. Research
  pack lists the template and required KPIs.
* Excel "Revenue Build" sheet; Income Statement revenue links to it. PDF exhibit in forecasts. AGENT.md schema.
* Tests: validation cases; ASIANPAINT with fixture inputs; parity; fallback warning.

**Task 13: IT services and autos templates**

* IT services: US$ revenue x (1 + cc growth + cross-currency) x USD/INR (sourced); headcount x revenue per employee
  cross-check, lint above 5%.
* Autos: domestic and export units x average revenue per unit, with growth in revenue per unit.
* Sample inputs in `tests/fixtures/agent/`, labelled as sample data.
* Tests: formulas, parity, cross-check lint.

**Task 14: Multi-segment template and sum-of-the-parts (RELIANCE)**

* Segment revenue growth and EBITDA margin; consolidated EBITDA = sum of segments + eliminations.
* SOTP: segment EV = forward EBITDA x sourced multiple; consolidated net debt subtracted once; minorities deducted as
  (1 - stake) x segment EV, not at book. Excel segment build and SOTP block as formulas.
* Tests: identity (all stakes 100%, consolidated multiple -> SOTP = EV method); parity.

### Phase 5: Excel presentation

**Task 15: Formula integrity and workbook hygiene**

* `NA()` or "n/a" instead of 0 in `IFERROR`; `N()` around the glide base; fade-years input read-only and labelled;
  thresholds and constants as input cells; unit field on Analyst Inputs; formats without "-0.0"; "₹ Cr" in headers;
  long definitions in cell comments, wider column A; named ranges (Scenario, SelectedYear, WACC, g, Target, Shares);
  calculation sheets locked without a password, inputs unlocked; print areas and titles, Dashboard on one landscape
  page; one input style.
* Cached values: move `tests/recalc.py` logic to `equity_agent/recalc.py`; recalc and re-save with LibreOffice when
  available; Dockerfile installs LibreOffice.
* Tests: no `IFERROR(...,0)`; inputs styled; names, print areas, protection set; cached values present with LibreOffice.

**Task 16: Dashboard fixes**

* Share box (no " -", wider labels, industry only, fill through STATUS, add upside, rating and checks status);
  `good_when_up` on cards with a grey default; revenue bars + growth line; 100% stacked "where revenue goes" with
  slices under 3% grouped and other income shown; expense items under 1% into "Other"; CFO - capex for actual and
  forecast with a break at the boundary; E6 drives every chart and shows A / E. Update tests that assert old defects.
* Tests: series match titles; colour rules; E6 drives all charts.

**Task 17: Valuation Summary additions and Ratios sheet**

* Football-field chart (floating bars) and implied multiples at the target (P/E, EV/EBITDA, FCF yield, P/B).
* "Ratios" sheet: DuPont, ROIC, per-share data, multiples by year at CMP and at the target.
* Tests: ratios match `ratios.py`; charts anchored.

### Phase 6: PDF

**Task 18: Layout without forced blank space**

* Hard break only before Financial statements; `CondPageBreak(~120)` elsewhere; `KeepTogether` only for exhibits under
  45% of the frame; tables split with repeated headers; `keepWithNext` on h1-h3; page-1 chart sized to the space
  left; page-fill metrics in `res.report_layout` via `afterFlowable`.
* Tests: page fill >= 60% (except last and the one before the statements) for all 4 fixtures; no page ends on a
  heading.

**Task 19: Exhibit registry, analyst-inputs table, market share**

* Canonical chart keys; a repeat prints "see Exhibit N". New thesis keys: quarterly margin trend, revenue build / KPI,
  segment mix, cc vs reported growth, peer valuation scatter. Validator rejects unknown keys.
* Exhibit 36 lists only model-changing inputs, short sources, new title. One market-share exhibit with the metric in
  the title; shares must sum to 100% or less.
* Tests: unique exhibit titles; no catalysts in Exhibit 36.

**Task 20: Narrative rigour, computed risk impacts, lint, review status**

* Complete frameworks when present: 6 PESTLE factors, 5 Porter forces, >= 3 SWOT bullets per quadrant, separate E / S /
  G. Incomplete framework in a final render -> exit 6.
* Risk `shock` `{driver, delta, years}`: the model re-runs and computes the impact on the target. Plain percentages
  are range-checked and labelled "analyst estimate". Lint `RISK_IMPACT_EXCEEDS_BEAR`.
* `narrative_lint` in `summary.json` and the draft PDF. Narrative `review` block `{reviewed_by, role, date}`; without
  it the disclosures say "Not reviewed by a human analyst". AGENT.md updated.
* Tests: validator cases; shock impact = manual re-run; lint in summary; disclosures follow review status.

**Task 21: Charts and number formatting**

* Percent axes: locator with decimals from the tick step, minimum 4 pp span. ₹ units in axis labels, never "k".
  DuPont units, spans and end labels. Peer history 10th-90th percentile band. Football field offset labels, IQR band,
  P/E band from scenario multiples. Exhibit 25 one FCF definition. Shared `fmt_pct` / `fmt_pp` without "-0.0". One
  technical sign convention. Hyperlinked source domains; no logo CDN line. Fail loudly without DejaVu. `bold_rows`
  works.
* Tests: unique ticks for a 2 pp span; no "-0.0" in any fixture text; no "http" outside the sources page; technical
  bullets match the table.

**Task 22: Contents, bookmarks, change in estimates, target history**

* Contents page after the front page; PDF bookmark per h1 (`multiBuild`).
* Each final render appends to `output/history/<SYM>.jsonl` (FY1 / FY2 revenue, EBITDA, EPS, target, rating, date),
  skipped when `EQUITY_AGENT_NO_HISTORY` is set (tests set it in `conftest.py`).
* "Change in estimates" table (old, new, % change) and target / rating history over the share price.
* Tests: a second render shows correct changes; bookmarks = sections; nothing written with the env var set.

### Phase 7: Research and release

**Task 23: Refresh host-agent research for all 5 tickers**

* Update `output/agent/*_narrative.json` and `*_analyst_inputs.json` from primary sources: complete frameworks;
  revenue-build KPIs with >= 3 years of history (TCS and TATATECH: cc growth, US$ revenue, headcount from quarterly
  fact sheets; MARUTI: units and revenue per unit; ASIANPAINT: volume and value growth; RELIANCE: segment revenue and
  EBITDA plus sourced SOTP multiples); risks as shocks; responses to every new HIGH flag; review block left empty.
* Tests: both CLI steps exit 0 for all 5 with zero unanswered high flags.

**Task 24: Validation, docs, release**

* Full suite; live two-step runs for all 5; before / after table (baseline snapshot and v1 live table vs new) in
  `baseline.md` and this spec; README, AGENT.md and HANDOFF updated; regenerate `output/` and the docs screenshots;
  semantic review of the branch diff; final commit. Ask the user before merging or pushing.

## Risks and dependencies

* Excel data tables (Task 10) and cached values (Task 15) need LibreOffice to verify; installing it shows a UAC prompt.
* Tasks 23-24 need network access; multi-year KPI history is a large research effort.
* Ratings change on purpose; the final table explains each change.
* Task 4 to 9 each move numbers; keep the baseline snapshot and record the effect of each task in HANDOFF.md.

## Results: before / after (Task 24, 17-Nov-2026)

v1 = `main` at `0f36110`; v2 = `feature/institutional-v2`. Ratings: BUY >= 15% expected total return, ADD >= 5%,
REDUCE >= -5%, else SELL (unchanged from v1).

### Same data, no analyst inputs (offline fixtures, 11-12 Nov data)

v1 from `tests/fixtures/baseline_snapshot.json` (commit `d39a52d`); v2 from `tests/fixtures/v2_snapshot.json`
(`python scripts/snapshot_results.py --out tests/fixtures/v2_snapshot.json`, valuation date 17-Nov-2026). Values in ₹
per share; DCF is the 12-month value.

| Symbol | CMP | DCF v1 / v2 | P/E value v1 / v2 | EV/EBITDA value v1 / v2 | Target v1 / v2 | Rating v1 / v2 | TV % EV v1 / v2 |
|---|---|---|---|---|---|---|---|
| TCS | 2,472 | 2,598 / 3,477 | 4,278 / 3,679 | 2,958 / 3,045 | 3,108 / 3,419 | BUY / BUY | 54% / 60% |
| RELIANCE | 1,335 | 418 / 645 | 1,690 / 2,158 | 649 / 867 | 794 / 1,150 | SELL / SELL | 61% / 144% |
| TATATECH | 676 | 244 / 430 | 812 / 978 | 703 / 877 | 501 / 679 | SELL / REDUCE | 47% / 72% |
| ASIANPAINT | 2,550 | 451 / 861 | 2,951 / 3,112 | 1,640 / 1,959 | 1,373 / 1,698 | SELL / SELL | 43% / 64% |

On the same data the v2 engine values all four higher. The DCF rises most: FY1 comes from reported quarters, years
2-5 glide to long-run anchors instead of repeating the 3-year average, capex is maintenance + growth at the 5-year
sales-to-capital ratio, and cash flows are discounted from the valuation date. The terminal value share rises with it
(the fade now reinvests to g / RONIC with RONIC capped at 40%). RELIANCE has no sum-of-the-parts without inputs, so
the multi-segment guard sets the EV/EBITDA weight to 0, and its forecast FCFF stays negative to FY32 (TV 144% of EV,
flagged). P/E uses partial reversion (current + 50% of the gap to the 5-year median, years above 2x the median
dropped) on Screener "Profit for PE"; EV/EBITDA uses the Tukey-trimmed peer median.

### Live final calls: v1 (12-Nov) vs v2 (17-Nov), both with the host agent's sourced analyst inputs

v1 from the v1 summary in [HANDOFF.md](HANDOFF.md) (`output/checkpoint/final/_collect.txt` at the time); v2 from
`output/<SYMBOL>_summary.json` (live cache of 17-Nov-2026, both CLI steps, cached Excel values). v2 bear / bull are
the full-stress scenario targets.

| Symbol | CMP v1 / v2 | DCF v1 / v2 | P/E value v1 / v2 | EV/EBITDA value v1 / v2 | Target v1 / v2 | Upside v1 / v2 | Rating v1 / v2 | v2 bear / bull | v2 flags |
|---|---|---|---|---|---|---|---|---|---|
| TCS | 2,472 / 2,407 | 2,598 / 2,893 | 4,275 / 3,382 | 2,957 / 2,777 | 3,107 / 2,986 | +25.7% / +24.1% | BUY / BUY | 1,942 / 4,197 | ROIC_CAPPED |
| MARUTI | 13,185 / 12,625 | 11,773 / 8,657 | 23,829 / 14,332 | 21,231 / 13,595 | 17,151 / 11,311 | +30.1% / -10.4% | BUY / SELL | 7,878 / 16,539 | DRIVER_CLAMPED, YTD_GROWTH_GAP |
| TATATECH | 676 / 660 | 272 / 245 | 928 / 804 | 780 / 745 | 563 / 510 | -16.7% / -22.8% | SELL / SELL | 315 / 723 | DCF_RELATIVE_DIVERGENCE, YTD_GROWTH_GAP |
| RELIANCE | 1,335 / 1,367 | 418 / 555 | 1,690 / 1,598 | 648 / 673 | 794 / 1,696 | -40.5% / +24.1% | SELL / BUY | 1,477 / 1,931 | DCF_RELATIVE_DIVERGENCE, BEAR_ABOVE_PRICE, YTD_GROWTH_GAP |
| ASIANPAINT | 2,550 / 2,625 | 502 / 724 | 3,387 / 2,897 | 1,823 / 1,800 | 1,553 / 1,536 | -39.1% / -41.5% | SELL / SELL | 971 / 2,289 | DCF_RELATIVE_DIVERGENCE, EXTREME_UPSIDE |

Every high flag is answered in the narrative; narrative lint is empty; MODEL CHECKS is OK in all five workbooks. No
narrative has a human review block, so every report says "Not reviewed by a human analyst".

Why each call changed:

* **TCS (BUY, unchanged).** The P/E value falls from 4,275 to 3,382: the base multiple is 21.9x (current 15.9x plus
  half the gap to the 27.9x five-year median) instead of the historical average. The DCF rises (reinvestment from
  sales-to-capital, RONIC capped at 40%, valuation-date discounting). Revenue now comes from an IT-services build in
  US$ constant currency (2.5% cc growth in FY27, 4-5.5% after), 3.5% below the quarter-based FY27 estimate because of
  the rupee assumption.
* **MARUTI (BUY to SELL).** v1 used a 19.2% FY27 growth override; v2 builds revenue from units and net sales per unit
  on the post-GST-cut price base, 7.7% below the quarter-based FY27 estimate. Lower NTM earnings cut the P/E value
  (23,829 to 14,332) and the EV/EBITDA value (trimmed peer median 16.3x, MERCURYEV excluded); the DCF falls to 8,657.
  The price also fell 4%.
* **TATATECH (SELL, unchanged).** The IT-services build (services in US$, ES-Tec in the first half) replaces the 19.8%
  override; NETWEB is trimmed from the peer set. All three methods fall a little.
* **RELIANCE (SELL to BUY).** v1 blended a DCF depressed by refinery-style reinvestment with an EV/EBITDA value against
  refiners. v2 treats it as a multi-segment company: the target is a sum-of-the-parts linked to a four-segment revenue
  and EBITDA build (O2C 8x, oil and gas 5x, Retail 30x, Digital 15x NTM EBITDA; stakes 100% / 100% / 83.6% / 66.43%).
  The bear case (1,477) is above the price, answered in the narrative as a holding-company discount. The 5x oil and
  gas multiple and both stakes are the least well sourced inputs (see the open issues in HANDOFF.md).
* **ASIANPAINT (SELL, unchanged).** The DCF rises (502 to 724) and the P/E value falls (3,387 to 2,897; base 54.0x vs
  a 57.2x median and 50.9x now), leaving the target about the same. Downside above 40% raises EXTREME_UPSIDE, answered
  in the narrative.

The same tables are in [baseline.md](baseline.md).
