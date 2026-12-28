# Equity Research Agent (NSE/BSE)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)

**Turn an NSE ticker into a broker-style equity research report, a live Excel valuation model and a DCF, built on reported Screener.in financials and live market data.**

<table>
  <tr>
    <td width="50%"><img src="docs/assets/screenshots/maruti_report_page1.png" alt="Maruti Suzuki (MARUTI) research report, page 1"></td>
    <td width="50%"><img src="docs/assets/screenshots/tcs_report_page1.png" alt="Tata Consultancy Services (TCS) research report, page 1"></td>
  </tr>
  <tr>
    <td align="center"><sub>Maruti Suzuki (MARUTI), page 1</sub></td>
    <td align="center"><sub>Tata Consultancy Services (TCS), page 1</sub></td>
  </tr>
</table>

<sub>Real-data snapshots from a live run on 17 November 2026. Figures change with each run.</sub>

Give it an NSE symbol and it returns, built from **reported Screener.in data**:

1. **An Excel financial model** with a Tesla-style executive Dashboard in the company's own brand colour, a
   3-statement model (reported actuals + 5-year forecast formulas) anchored on the reported quarters, a revenue
   build by segment, lease / debt / minority / share-count schedules, a 3-stage DCF from the valuation date,
   valuation summary with football field and target sensitivity, peers, scenarios, ratios and a Checks sheet. Every
   valuation and forecast item is a live formula, and the file is saved with calculated values.
2. **A broker-style PDF research report** (front page with rating, target and data sidebar, contents and bookmarks,
   story in charts, quarterly results, financial analysis, multi-year peer comparison, valuation with scenarios,
   change in estimates and target-price history, technical view, financial health scorecard, financial statements,
   sources and disclosures)
   that uses the same numbers.
3. **A `summary.json`** and a **`research_pack.json`** for the AI agent (Claude, Hermes, Codex, Cursor) that ran it.

**Annual-report cover page.** When the company's newest annual report is linked under Screener's Documents (a BSE
filing), the PDF opens with an extra cover page: the artwork of that report's cover page, with our own title panel
(company, NSE symbol, report title, stage, date, rating, CMP and target) and a credit line naming the source page.
Only the cover's raster artwork is used; its title and year ("Annual Report 2025-26") are vector text on top of it and
are left out (words that are part of the picture itself, such as signage in a photograph, stay). Transparent parts
of a cut-out artwork are filled with the artwork's own edge or mean colour, since the vector background under it is
not part of the raster. A collage cover (several photos over a vector background, as on HUL's) is rebuilt from its
placed images at their positions, on the page's background colour (the colour of its largest filled vector shape,
else white); vector text, logos and gradients are not drawn. A filing without a designed cover (a scan, text-only first pages), no link, a filing over
60 MB, an offline run with nothing cached or any error gives the usual first page. The result is cached in
`cache/<SYMBOL>/assets/ar_cover.json` and `ar_cover.jpg` (the downloaded PDF is deleted); a filing that cannot be
read or is too large is cached as having no cover. `EQUITY_AGENT_AR_COVER=0` switches it off.

**Banks and NBFCs** ("lenders") go through the same two steps and get the same files from a lender model:
net interest income, return on assets and leverage instead of revenue, EBITDA and free cash flow; residual income,
price to book and P/E instead of a DCF and EV/EBITDA. See [Banks and NBFCs (lenders)](#banks-and-nbfcs-lenders).

The tool makes no LLM calls. The host agent researches the company and writes the qualitative sections
(`<SYMBOL>_narrative.json`, every fact cited) and, optionally, sourced changes to the forecast
(`<SYMBOL>_analyst_inputs.json`); the second run renders the final report. No login, API key or browser is
needed. See [AGENT.md](AGENT.md) for the instructions an AI agent follows.

```bash
pip install -r requirements.txt
python generate_equity_report.py --ticker TATATECH            # step 1: draft PDF, Excel, research pack
# the host agent writes output/TATATECH_narrative.json (+ optional output/TATATECH_analyst_inputs.json)
python generate_equity_report.py --ticker TATATECH --render   # step 2: final report from the same cached data
```

Without a narrative the PDF is a watermarked draft with an automatic, number-only summary and none of the
qualitative sections (thesis, company overview, industry, Porter's five forces, SWOT, PESTLE and ESG, risks and
catalysts, corporate actions).

## How the agent works

Equity Research Agent pairs two agents. The Python engine does all the number work. A host AI agent (Claude, Codex, Cursor, Hermes or similar) does the research and writes the commentary. The engine makes no LLM calls. The host agent refers to model numbers by token, and it changes a number only through a sourced analyst input.

```mermaid
flowchart LR
    A["Screener.in and yfinance"] --> B["Step 1: draft run"]
    B --> C["Host AI agent: research and write"]
    C --> D["Step 2: final render"]
    D --> E["Excel model, PDF report, summary.json"]
```

**Step 1: draft run.** The engine downloads the company's Screener.in page and yfinance prices, then:

* checks the reported data. A run that fails validation stops with exit code 4 instead of filling gaps.
* takes one market snapshot (price, price date, 52-week range) used everywhere.
* sets the first forecast year from the reported quarters, then glides growth and margin to long-run anchors (company
  history and trimmed peer growth). A sourced revenue build by segment (IT services, autos, consumer, multi-segment,
  pharma, cement, capital goods and metals templates) replaces top-down growth when the host agent supplies the KPIs.
* forecasts five years in base, bull and bear cases (full stress: growth, margin, capex, WACC, terminal growth,
  multiples).
* values the company with a 3-stage DCF from the valuation date, P/E against its own five-year history (partial
  reversion to the median) and EV/EBITDA against the trimmed peer median. The weights are 50/25/25, unless a sourced
  sum-of-the-parts replaces the blend (required for multi-segment companies).
* runs credibility checks, for example a terminal value above 75% of enterprise value, a target more than 40% away
  from the share price or a bear case above the price.
* for a bank or an NBFC, runs the lender model instead of the five bullets above (forecast on total assets,
  valuation on residual income, price to book and P/E, lender flags); the files and the steps are the same.
* writes a watermarked draft PDF, the Excel model, `summary.json` and `research_pack.json`. The research pack
  lists the company's primary-source documents (annual reports, call transcripts, presentations, credit ratings,
  announcements) from the Screener page.
* when results filings were supplied with `--fetch-filing`, reads their segment table and writes
  `<SYMBOL>_analyst_inputs.draft.json`: segment revenue history filled and sourced, forecasts empty. The engine
  never reads a draft; the host agent completes and confirms it.

**Between the steps: research.** The host agent reads `research_pack.json`, which holds the model numbers, the flags it must answer, peers, quarterly results, shareholding and technicals. It researches from primary sources first (annual report, earnings-call transcripts, investor presentations, exchange filings). Then it writes:

* `<SYMBOL>_narrative.json`: thesis, company overview, industry, market sizing (TAM / SAM / SOM, each row sourced) and the value chain, Porter's five forces, SWOT, PESTLE, ESG, risks (each with a model shock or an estimated impact on the target), corporate actions and the sources list. Every fact carries a citation. Frameworks that are present must be complete.
* `<SYMBOL>_analyst_inputs.json` (optional): sourced changes to forecast drivers, terminal growth, the peer list, a revenue build by segment, sum-of-the-parts segments and catalysts; and two records that change no number: management `guidance` and the `promoter_pledge` figure. For a lender: a sourced bank build (advances, net interest margin, cost to income, credit cost) and, for a bank group, the sum-of-the-parts inputs; the industrial blocks are rejected.

**Step 2: final render.** `--render` reuses the cached data, so the numbers match the draft. It validates the narrative, applies the analyst inputs and writes the final files. Each final render also appends a line to `output/history/<SYMBOL>.jsonl`, which the next report uses for the change in estimates and the target-price history. The host agent then reads `summary.json` and passes the rating, target, flags and warnings on to the user.

**The research runs as a team by default.** Four researchers work in parallel, one each on business and segments,
industry and peers, governance and flags, and risks and catalysts, and write sourced notes. One writer then writes
both files from the notes and renders. A fresh checker then checks every number, flag and citation, corrects the
errors it finds and does the final render. In blind tests on three companies this team's report ranked first every
time. It took about twice as long as one agent (about 45 minutes per report) and about 3.5 times the cost. A host
that cannot start other agents runs the same phases itself. See [AGENT.md](AGENT.md) sections 3e and 4a.

### Guardrails

* **Numbers come from data.** Narrative text uses tokens such as `{{target_price}}`. Unknown tokens and citations are errors, and an uncited number raises a lint warning.
* **Changes need sources.** Each analyst input must cite a source. Entries without one are rejected.
* **Primary research is disclosed.** Two source types record the analyst's own primary research: `channel_check`
  (dealers, distributors, customers, suppliers) and `expert_call` (an industry expert or former employee). They go
  through the same validation, citation and sources-page paths as the other types (`annual_report`, `concall`,
  `investor_presentation`, `exchange_filing`, `news`, `website`, `regulator`, `industry_report`, `other`), in the
  narrative `sources[]` and in every analyst-input `source`. When any source has one of these two types, the
  disclosures add: "Some facts come from channel checks or expert calls (primary research recorded by the analyst);
  they cannot be checked against public documents, and no material non-public information is used." An expert call
  must not carry material non-public information (SEBI Prohibition of Insider Trading Regulations, 2015).
* **Market sizes come from sources.** `market_sizing` rows need `source_ids` that exist in `sources[]`, and the
  host agent never estimates a market size itself; the engine computes only the CAGR.
* **Flags need answers.** Every high-severity flag needs a written response in the narrative, or the host agent must fix the inputs and render again. This covers both families: flags on the model and flags on the company's earnings quality and governance.
* **Scores are diagnostics.** The financial health scores (Altman, Piotroski, Beneish, Ohlson, Sloan, Montier, Graham number, Magic Formula) and their six company flags never change the valuation, the rating or the target.
* **Analyst inputs are labelled.** The Excel and PDF outputs mark them as analyst inputs, so readers can tell them apart from reported figures.
* **Review status is stated.** Every report says whether a human analyst reviewed it (a `review` block in the narrative); until then the PDF lists the narrative checks for the reviewer.
* **Scope.** Non-financial companies, banks and NBFCs are covered. Insurers and financial holding / investment
  companies (including investment companies that use Screener's bank layout) are rejected with exit code 3:
  neither an operating-company DCF nor the lender model values them. Brokers, exchanges and asset managers in
  the financial layout are rejected the same way.

### Example output

The TCS summary from the 17 November 2026 run, trimmed:

```json
{
  "symbol": "TCS",
  "report_stage": "final",
  "price": 2407.0,
  "price_date": "2026-11-17",
  "valuation": {
    "dcf_value_12m": 2893.38,
    "pe_value": 3381.82,
    "ev_ebitda_value": 2776.58,
    "target_price": 2986.29,
    "upside": 0.2407,
    "expected_total_return": 0.2673,
    "rating": "BUY",
    "target_method": "blend",
    "weights": {"dcf": 0.5, "pe": 0.25, "ev_ebitda": 0.25},
    "scenarios": {"bear": {"target": 1942.21}, "base": {"target": 2986.29}, "bull": {"target": 4197.26}}
  },
  "high_flags_unanswered": [],
  "reviewed_by_human": false
}
```

### Limits

* The engine covers NSE-listed non-financial companies, banks and NBFCs; insurers and financial holding /
  investment companies are out of scope (exit code 3). Use the symbol from the Screener.in URL.
* The lender model has its own limits (provisions are not separated from operating costs without a sourced bank
  build; residual-income values sit below market prices for strong franchises): see
  [Limits of the lender model](#limits-of-the-lender-model).
* It reads Screener.in pages and yfinance data. If Screener changes its page layout, the run fails loudly and names
  the table and row; `python scripts/canary.py` checks the layout against two live tickers.
* A list of tickers (`--tickers`, `--watchlist`) produces drafts only; see "Coverage mode".
* The output is model-generated research for education. It is not investment advice or a SEBI-registered research report.

For the full host-agent contract, read [AGENT.md](AGENT.md).

## Where the numbers come from

| Data | Source |
|---|---|
| Annual P&L, balance sheet, cash flow, ratios (8-12 years) | Screener.in public company page (consolidated, falls back to standalone) |
| Expense split (material, employee, other ...), receivables, inventory, cash, payables, borrowings split, gross block, capex, dividends | Screener.in schedules (the data behind the `+` rows) |
| Price, market cap, 52-week range, P/E, face value | Screener.in |
| Beta (Blume-adjusted, vs Nifty 50), 2 years of daily prices (charts, technicals), month-end prices for the P/E history | yfinance |
| Peers: Screener's peer table, each peer's page on the same definitions, 5 years of ratios from their annual statements | Screener.in |
| Risk-free rate, equity risk premium, terminal growth, rating bands, target weights | `config/market.json` (with sources and as-of date) |
| Qualitative research, sourced driver overrides, sum-of-the-parts, segments, catalysts | The host agent (`narrative.json`, `analyst_inputs.json`), each item with a source |
| Brand colour | Company logo (Screener logo, then website icon, then Google favicon); fallback green `70AD47` |

Every historical figure is a reported number or an exact sum of reported numbers. If Screener data is missing or its
totals do not add up, the run stops with a clear error instead of filling gaps. Responses are cached for 24 hours in
`./cache` and requests are rate-limited to about one per second. Screener has no official API; if its page layout
changes, the run fails loudly.

Banks and NBFCs use Screener's bank / financial statement format and are read by the lender model
(`equity_agent/bank/`):

| Lender data | Source |
|---|---|
| Interest earned and expended, expenses (operating costs and provisions together), other income, depreciation, profit before tax, net profit, EPS, dividend payout (8-12 years) | Screener.in company page, consolidated and standalone (both are read) |
| Employee cost, exceptional items, minority share, profit for EPS / for P/E | Screener.in schedules |
| Equity capital, reserves, deposits, borrowings, other liabilities, investments, fixed assets, total assets; the latest half-year balance sheet | Screener.in balance sheet |
| Gross and net NPA % by quarter | Screener.in quarterly table (shown on one page only, usually standalone; the report says which) |
| Bank or NBFC | Screener's industry classification, cross-checked with the Deposits row |
| Peers' price to book, P/E and return on equity | Screener.in peer table and each peer's page (lenders only) |
| Advances, net interest margin, cost to income, credit cost, CASA, capital adequacy, slippages; subsidiaries' stakes and values | NOT on Screener in a usable form: the host agent supplies them with sources (`bank_build`, `bank_group`) |

Screener does not separate provisions from operating costs and has no usable history of advances ("Loans n
Advances" holds the loan book only in the latest half-year column), so neither is read as history.

Insurers and financial holding / investment companies are rejected (exit code 3), matched on Screener's industry
classification. `EQUITY_AGENT_BANKS=0` switches lender coverage off (a bank or NBFC then exits with code 3).

## The Excel model

![TCS Excel dashboard, FY26](docs/assets/screenshots/tcs_excel_dashboard.png)

<sub>Dashboard tab of the TCS model from the 17 November 2026 run, exported from Excel. Every figure is a live formula
and matches the PDF report.</sub>

| Tab | What it holds |
|---|---|
| Cover Page | Summary with live links (price, target, upside, rating, model checks, model and company flag status), data sources, contents, data warnings |
| Dashboard | Banner with logo, **Financial Year** selector (E6), 7 KPI cards (Revenue, COGS, OPEX, Gross Profit, Net Profit, ROA, ROE) with change vs prior year, share box (industry, market cap, price with date, 12-month target, upside, rating, model checks) and 8 charts: Revenue Growth, Expense Breakup, Where Revenue Goes, Margins, P&L Waterfall, Trade Cycle, Liquidity Ratios, Free Cash Flow (CFO - capex) |
| Drivers | Historical drivers as formulas over the statements, long-run anchors (company and trimmed peer figures), Base / Bull / Bear offsets, scenario switch in C4, per-year straight-line paths (analyst overrides shaded orange with a source comment), valuation and scenario inputs |
| Analyst Inputs | Every applied analyst input with its value, unit, the model value it replaced, rationale and source, and whether it changes the model (guidance and the promoter pledge are records only) |
| Cost Breakdown | Screener expense schedule with COGS / operating-expense classification |
| Revenue Build | Segment KPIs by sector template, reconciliation to reported revenue, base-case growth and the active-scenario revenue (or a note when the fallback is used) |
| Income Statement, Quarterly | Reported actuals (blue) and forecast formulas (black); the last 12 quarters with YoY / QoQ, TTM and the FY1 estimate from year to date + remaining quarters |
| PP&E Schedule, Working Capital, Cash Flow, Balance Sheet | Capex = maintenance + growth (sales-to-capital), depreciation capped at the opening net block, CWIP ratio; cash comes from the cash-flow statement, so the balance check is real (no plug) |
| Schedules, Ratios | Leases, debt, minority interest, share count and current EV; DuPont, ROIC, ROCE, net debt / EBITDA, DSCR (reported years), per-share figures and multiples by year at the current price and at the target (P/E, P/B, EV/EBITDA, EV/Sales, P/S, EV/EBIT, earnings yield, PEG, FCF and dividend yield) |
| Scores | Financial health scores for every reported year, each component a live formula on the statement sheets: Altman Z (original, manufacturers: X1-X5) or Z'' (non-manufacturers: X1-X4), chosen per company and stated on the sheet with the reason; Piotroski F (9 tests); Beneish M (8 indices); Ohlson O and its bankruptcy probability (9 components); Sloan accruals ratio; Montier C (6 tests); Graham number and price / Graham number; Magic Formula earnings yield and return on capital; zones; a locked block with every coefficient and cut-off |
| Capital Allocation | Operating leverage for every year (DOL, incremental EBITDA margin, 3-year return on incremental invested capital) and, for the reported years, how cash from operations was used (capex, acquisitions, net treasury investments, other investing, dividends, lease principal, net debt repaid, interest, equity raised, other financing incl. buybacks, net change in cash), each use as a share of CFO, and the totals and window ROIIC over the last 5 reported years; live formulas on the Income Statement, Ratios and Cash Flow sheets |
| CAPM & WACC, DCF Valuation | Cost of capital, 3-stage FCFF DCF from the bridge balance sheet, rolled to the valuation date (stub first year, 5 explicit + 5 fade years, value-driver terminal value), equity bridge on the latest reported balance sheet, roll-forward, WACC x g sensitivity |
| DDM Valuation | Two-stage dividend discount cross-check: forecast EPS, DPS and payout, the DCF's stub and mid-year timing at the cost of equity, the terminal dividend from the final-year ROE, the value today and in 12 months against the price and the target; live formulas on the Ratios, Balance Sheet, CAPM & WACC and DCF sheets. Not part of the target or the rating |
| Valuation Summary | DCF, P/E with partial reversion, EV/EBITDA vs the trimmed peer median, sum-of-the-parts, weights, target, expected total return, rating; target grids (WACC x g, P/E x EPS), football field and implied multiples |
| Peers | Snapshot on one set of definitions with the trim (balance-sheet date, 0-100x, Tukey fences) and live medians, and 5 fiscal years of growth, margins, ROE and ROCE for the company and each peer |
| Scenarios | Bull / base / bear values and the probability-weighted value, reverse DCF, with snapshot checks |
| Checks | Integrity checks (balance sheet, cash flow, net block, WACC - g, weights, scenario order, quarters vs annual, anchors) behind the MODEL CHECKS cell, plus the credibility items, the model flags and, in their own block, the company quality and governance flags (neither block feeds MODEL CHECKS) |
| Dashboard_Calc (hidden) | INDEX/MATCH lookups by the selected year that feed the Dashboard |

Change E6 on the Dashboard to see any year (reported or forecast). Change Drivers!C4 to switch scenario; only the
forecast years change. Input cells are blue on yellow (orange for sourced analyst inputs); every sheet is protected
without a password. The workbook is saved with calculated values (LibreOffice recalculates it at build when
installed) and recalculates when opened.

## Method

* **Reported figures**: tax = PBT - net profit; minority share from Screener "Minority share"; EPS, P/E history,
  dividends and reserves on profit attributable to shareholders; P/E on Screener "Profit for PE" (excluding
  exceptional items). Shares = attributable profit / reported EPS; EV = market cap + borrowings incl. leases +
  minority - cash - investments on the latest reported balance sheet.
* **Forecast drivers**: FY1 = reported year to date + last year's remaining quarters x (1 + YTD growth), EBITDA on
  the YTD margin. Years 2-5 glide in a straight line to long-run anchors: growth = average of the 10-year company CAGR
  and the Tukey-trimmed peer-median 5-year growth, bounded between terminal growth and 20%; margin = 10-year median
  EBITDA margin. Capex = non-lease depreciation x (1 + growth) + new revenue / 5-year sales-to-capital; depreciation
  capped at the opening net block, with retirements; CWIP as a ratio to capex; leases, minority interest and share
  count forecast in schedules. Working-capital days glide from the last reported year. Bull / bear: growth +/-3 pp,
  EBITDA margin +/-1.5 pp, capex x0.9 / x1.1, WACC -/+1 pp, terminal growth +0.5 / -1 pp (below the risk-free rate),
  P/E and peer multiples at their bull / bear values. Sourced analyst inputs replace individual years.
* **Revenue build** (optional, sourced by the host agent): 9 sector templates (IT services: US$ revenue from
  constant-currency growth and USD/INR, headcount cross-check; autos: units x revenue per unit; consumer: volume and
  price / mix; multi-segment: segment revenue and EBITDA margin with a linked sum-of-the-parts; generic fallback).
  * Pharma: revenue by geography; growth = (1 + base volume) x (1 + price change, US price erosion) - 1 + new launches.
  * Cement: volume (mn tonnes) x realisation per tonne; lints on utilisation above 100% and on EBITDA per tonne against
    the model's EBITDA margin.
  * Capital goods and defence: revenue = opening order book x execution rate; the order book rolls forward (opening +
    order inflow - revenue); lints on execution rate, a negative book and book-to-bill.
  * Metals: volume x sourced commodity price deck x realisation factor; bull / bear move the price deck by +/-10%
    (`scenarios.price_deck_stress`) instead of revenue growth by 3 points.
  At least 3 reported years per KPI; the base year must match reported revenue within 2%. Without it the model uses
  top-down growth and says so in the PDF and `summary.json`.
* **Valuation**: Ke = Rf + Blume beta x ERP; WACC on market-cap and borrowing weights (borrowings of the latest
  reported balance sheet, the one the equity bridge uses). 3-stage DCF discounted from that balance-sheet date (stub
  first year from there, so the cash generated between the balance sheet and the valuation date is counted once), the
  value per share then rolled to the valuation date at Ke - dividend yield: FCFF for 5 explicit years, 5 fade years (growth to g, reinvestment to
  g / RONIC, RONIC capped at 40%), value-driver terminal value, rolled forward 12 months. P/E: base multiple = current
  + 50% of the gap to the 5-year median (years above 2x the median dropped), bear = min(current, base - 1 SD),
  bull = max(current, base + 1 SD), on NTM EPS. EV/EBITDA: Tukey-trimmed (1.5 x IQR) peer median on NTM EBITDA (25th /
  75th percentile in the bear / bull case). Target = 50% DCF + 25% P/E + 25% EV/EBITDA (renormalised when a method is
  missing); a sourced sum-of-the-parts replaces the blend, and multi-segment companies without one get no EV/EBITDA
  weight and a high flag. Rating on 12-month expected total return (upside + dividend yield): BUY >= +15%,
  ADD >= +5%, REDUCE >= -5%, else SELL. Also: a probability-weighted value, a reverse DCF, an exit-multiple
  cross-check, target sensitivity grids, a football field and the multiples implied by the target.
* **No negative or meaningless target.** A method whose value per share is not positive (a negative DCF equity
  value, P/E on negative NTM EPS, EV/EBITDA on negative NTM EBITDA or below net debt) is left out of the blend, its
  weight goes to the methods that remain and a `METHOD_NOT_MEANINGFUL` flag is raised (high for the DCF, medium for
  a multiple). When no method is usable, or the target is still not positive, the run stops with exit code 4 and a
  message that the company cannot be valued by these methods: no report, target or rating is written. The workbook
  mirrors it (the method shows n/a, a target guard cell, rating "NOT RATED", a Checks row).
* **Growth capex on acquired or price-driven growth.** Growth capex applies the 5-year sales-to-capital ratio to all
  revenue growth. A sourced analyst input, `driver_overrides` with driver `non_capex_growth` (points of that year's
  growth, e.g. `{"FY27": 0.20}`), marks growth that needs no new capacity (revenue of a business already bought and
  paid for, or growth from a price increase) and takes it out of the growth-capex base: growth capex =
  max(0, increase in revenue - non_capex_growth x opening revenue) / sales-to-capital. It is 0 without the input, so
  nothing changes by default. `CAPEX_STEP_UP` (medium) fires when a base-case forecast year's capex is more than 3x
  the average of the last 3 reported years (`checks.capex_step_multiple`) and no such input is given.
* **Sum of the parts in scenarios.** A sum of the parts on the revenue build (linked SOTP) moves in bull / bear
  through the scenario's NTM segment EBITDA and through its multiples: every segment multiple x 1.15 / x 0.85
  (`scenarios.sotp_multiple_stress`), or the segment's sourced `multiple_bull` / `multiple_bear`. The WACC and
  terminal-growth offsets cannot enter a multiple-based value directly; the multiple is where they show. When a sum
  of the parts is the target method, the target sensitivity grid is the SOTP at segment multiples +/-10% and 20%
  against NTM EBITDA +/-5% and 10% (workbook, live, and PDF) instead of WACC x g and P/E x EPS grids that would
  repeat one number. The Scenarios sheet columns B-D and the reverse-DCF grid stay a stored snapshot with stale
  checks (LibreOffice does not evaluate data tables, and three live scenarios would triple the model).
* **Monte Carlo on the drivers** (optional: `--monte-carlo`, `EQUITY_AGENT_MONTE_CARLO=1` or `monte_carlo.enabled`
  in `config/market.json`; off by default). 2,000 draws with a fixed seed sample revenue growth, EBITDA margin, capex,
  WACC and terminal growth around the base path and re-run the forecast, the DCF and the multiples with the engine's
  own functions (about 0.4 s per ticker). A bull / bear offset is read as 1.3 standard deviations (1 SD: growth
  2.3 pp, margin 1.15 pp, capex 7.7%, WACC 0.77 pp, terminal growth 0.38 pp up / 0.77 pp down); growth and margin
  shocks are correlated 0.3; P/E and EV/EBITDA multiples are held at the base case. Reported: mean, median, 5th /
  25th / 75th / 95th percentile of the 12-month target, the probability that it is above the share price and the
  probability of each rating band, in `summary.json` (`valuation.monte_carlo`), the research pack, a PDF exhibit (histogram)
  and a "Monte Carlo" sheet that is a stored snapshot with a stale check. It never changes the target or the rating.
* **Model vs consensus** (comparison only; consensus never changes a model number). Yahoo Finance analyst data
  (mean / median / high / low target, number of analysts, recommendation, EPS and revenue for the current and next
  fiscal year; no EBITDA) is fetched and cached with the market data when available; a sourced `consensus` block in
  `analyst_inputs.json` replaces it row by row. Each row is labelled "market data" or "analyst input" with its
  source and date. Shown in the PDF valuation section, on the Analyst Inputs sheet (consensus as values, model and
  difference live) and in `summary.json` (`valuation.consensus`). `CONSENSUS_GAP` flags a model target more than 15% (low)
  or 30% (medium) from the consensus target. Spike: `docs/upgrade/step7-consensus-spike.md`.
* **One definition per ratio** (`equity_agent/ratios.py`), used by the PDF, the Excel formulas, the peer tables and
  the narrative tokens; `tests/test_parity.py` recalculates the workbook and checks every year.
  ROE = net profit / average equity, ROA = net profit / average total assets, ROCE = (PBT + interest) / average
  (equity + borrowings); DSO, DIO and DPO on year-end balances. Screener's own headline ratios are not shown next to
  them, because they use a different method.
* **Cost of revenue** follows each company's cost mix. Material and manufacturing items are COGS. When they average
  under 30% of total expenses over the last three years (IT, engineering and other service businesses), employee
  cost is counted in COGS as well, so gross margin and inventory days stay meaningful.
* **Free cash flow** is CFO - capex in every chart and table; FCFF appears only in the DCF.
* **Credibility checks** flag a terminal value above 75% of EV, DCF and multiples more than 2x apart, a target more
  than 40% from the price, negative FCFF, capped returns, a bear case above the price, an unreachable reverse DCF,
  clamped drivers, stale market inputs or price, year-to-date growth far from the forecast, an FY1 below trailing
  revenue or implying a decline in the remaining quarters, and a multi-segment company without a sum of the parts.
  The host agent must answer every high-severity flag in the narrative.
* **Company quality flags** are a second family (category `company`; the checks above are category `model`). They
  question the company, not the model, and are listed in their own block in `summary.json`
  (`flags_by_category`), the research pack, the Checks sheet and the PDF. They never change a number or the
  MODEL CHECKS cell. A flag is medium on first trigger and high only when persistent or severe, because every high
  flag needs a written answer. Thresholds and their rationale are in `config/market.json` under `checks.company`;
  a rule that cannot be measured on the reported data raises nothing.

  | Flag | Medium | High |
  |---|---|---|
  | `CASH_CONVERSION_WEAK` | CFO / EBITDA below 60% in 3 of the last 5 years | In 4 or 5 of the 5 years, or 5-year CFO below 40% of EBITDA |
  | `RECEIVABLES_STRETCHING` | Receivable days up more than 20% over 2 years while the 2-year revenue CAGR is below that of the 2 years before; not raised below 15 days of sales | Up more than 40% and at least 30 days of sales |
  | `PROMOTER_STAKE_FALLING` | Promoter holding down in 3 or more consecutive quarters (ending in the latest or the previous quarter, at least 0.5 points in total), or down more than 2 points over 4 quarters | Down more than 5 points over 4 quarters, or both medium rules met |
  | `OTHER_INCOME_DEPENDENCE` | Other income (excluding exceptional items) above 25% of profit before tax in each of the last 2 years | Above 50% in both years |
  | `PROMOTER_PLEDGE` | Pledged share of the promoter holding above 10%, or up by 2% of the holding or more | Above 25%, or above 10% and rising |
  | `ALTMAN_DISTRESS` | Altman Z (or Z'') in the distress zone in the latest year | Distress in each of the last 2 years |
  | `BENEISH_MANIPULATION` | Beneish M above -1.78 in the latest year | Above -1.78 in each of the last 2 years |
  | `OHLSON_DISTRESS` | Ohlson bankruptcy probability 50% or more in the latest year | 50% or more in each of the last 2 years |
  | `ACCRUALS_HIGH` | Sloan accruals ratio above +10% in the latest year | Above +25%, or above +10% in each of the last 2 years |
  | `MONTIER_CSCORE_HIGH` | Montier C 5 or more in the latest year (receivable days, inventory days and other assets count only a rise of at least 1 day) | 5 or more in each of the last 2 years |
  | `PIOTROSKI_WEAK` | Piotroski F 2 or less in the latest year | Never (a ranking signal, not distress) |

  The promoter-stake message names the benign causes (an offer for sale to meet the minimum public shareholding,
  dilution from a share issue) so the cause is checked before the flag is answered. Screener has no pledge figure,
  so `PROMOTER_PLEDGE` is checked only when the host agent supplies a sourced `promoter_pledge` in the analyst
  inputs. These flags are for non-financial companies. The six score flags read the financial health scores below
  (persistence window `checks.company.score_flag_years`, 2 years); a latest year that is n/a raises nothing.
* **Financial health scores** (`equity_agent/scores.py`, composed from the ratio definitions of `ratios.py`;
  non-financial companies only, banks and NBFCs have none). Reported years only; shown on the Scores sheet (every
  year) and in the PDF scorecard (the last `scores.scorecard_years` = 5 years, the latest zone and one computed line
  per score) with a one-line summary on page 1. They never change the valuation, the rating or the target.
  * Altman Z (1968): 1.2 X1 + 1.4 X2 + 3.3 X3 + 0.6 X4 + 1.0 X5 with X1 = working capital / TA, X2 = reserves / TA,
    X3 = (PBT + interest) / TA, X4 = market value of equity / total liabilities, X5 = revenue / TA; safe above 2.99,
    distress below 1.81. Altman Z'' (1995): 6.56 X1 + 3.26 X2 + 6.72 X3 + 1.05 X4 with X4 = book equity / total
    liabilities; safe above 2.60, distress below 1.10.
  * Altman version per company (`scores.altman_variant`): a manufacturing sector template (autos, consumer,
    pharma, cement, metals, capital goods) gives Z, except civil construction; IT services gives Z''. Without a
    template: Z when the cost basis is goods and neither sector nor industry names a non-manufacturing activity
    (retail, trading, services, logistics, real estate, ...), else Z''. Only the chosen version is computed and
    shown, with the reason.
  * Piotroski F (2000): 9 tests (profit, CFO, ROA rising, CFO above profit, borrowings / TA not rising, current
    ratio rising, no equity issued, gross margin rising, asset turnover rising); strong 8-9, weak 0-2.
  * Beneish M (1999): -4.84 + 0.920 DSRI + 0.528 GMI + 0.404 AQI + 0.892 SGI + 0.115 DEPI - 0.172 SGAI + 4.679 TATA
    - 0.327 LVGI; likely manipulator above -1.78, unlikely at or below -2.22.
  * Ohlson O (1980): nine components (size, TL / TA, WC / TA, CL / CA, liabilities above assets, NI / TA, funds from
    operations / TL, two years of losses, change in net income); probability = exp(O) / (1 + exp(O)); low below
    3.8%, high at 50% or more.
  * Sloan (1996) balance-sheet accruals ratio = [change in (CA - cash) - change in (CL - short-term borrowings) -
    depreciation] / average TA; zones on the sign, like the `ACCRUALS_HIGH` flag: safe within +/-10%, warning
    above +10%, danger above +25% (positive accruals: profit ahead of cash), cash-backed below -10% (negative
    accruals are not a warning).
  * Montier C (2008): 6 warning signs (profit - CFO rising, receivable days rising, inventory days rising, other
    assets / revenue rising, depreciation / gross block falling, total assets up more than 10%); high at 5 or more.
    Materiality rule of this engine (not in Montier's paper): receivable days, inventory days and other assets /
    revenue (read as days of revenue, x 365) count as a warning only when they rose by at least
    `scores.montier.min_rise_days` = 1 day, so a move on an immaterial base (TCS inventory 0.05 -> 0.07 days) does
    not count.
  * Graham number = sqrt(22.5 x EPS x BVPS); price / Graham number at the current price (the scorecard row
    "Price at CMP / Graham number" divides today's price by each year's Graham number).
  * Greenblatt Magic Formula: earnings yield = operating EBIT / EV at the current price (against the 10-year G-sec
    yield), return on capital = operating EBIT / year-end operating invested capital.
  * n/a: a component whose input is missing or whose denominator is not positive, and then the score; every score
    in the first reported year (and the second for Piotroski); cash-flow components in a year without a cash flow
    statement. Config: cut-offs with their sources in `config/market.json` -> `scores` (`altman`, `piotroski`,
    `beneish`, `ohlson`, `sloan`, `montier`, `scorecard_years`); the Ohlson market inputs `scores.ohlson.usd_inr`
    and `scores.ohlson.price_level_index` (US GDP deflator, 1968 = 100) are sourced there (Ohlson is n/a without
    them).
  * Exported as `scores` in `summary.json` and the research pack: the Altman version and its reason, the year
    labels, every score and component by reported year (`series`), the zones by year (`zones`) and the Scores sheet
    label of every key (`row_labels`), so the host agent can see which component drives a score flag.
* **Operating leverage and capital allocation** (`equity_agent/capital_allocation.py` and
  `ratios.operating_leverage`; non-financial companies only). Shown on the Capital Allocation sheet, in the PDF
  section "Operating leverage and capital allocation" (directly after the financial health scorecard), on the deck
  and in `summary.json` (`capital_allocation`). It never changes the valuation, the rating or the target.
  * Degree of operating leverage (DOL) = (EBIT_t / EBIT_t-1 - 1) / (revenue_t / revenue_t-1 - 1) on operating EBIT;
    n/a when the earlier EBIT or revenue is not positive or revenue did not change.
  * Incremental EBITDA margin = change in EBITDA / change in revenue (n/a when revenue did not change).
  * 3-year ROIIC (return on incremental invested capital) = (NOPAT_t - NOPAT_t-3) / (IC_t - IC_t-3) on the ratio
    module's NOPAT and operating invested capital; n/a when either NOPAT is missing or invested capital did not grow.
    The window ROIIC uses the same formula from the first to the last year of the window.
  * Uses of cash from operations, per reported year, from Screener's reported cash-flow lines only, with an exact
    identity: CFO = capex + acquisitions (acquisition of companies, investment in subsidiaries and group companies) +
    net treasury investments (purchased - sold) + other investing (residual of CFI) + dividends + lease principal +
    net debt repaid (repayment - proceeds of borrowings; negative = net new borrowing) + interest paid + equity raised
    (shown as a negative use) + other financing (residual of CFF) + net change in cash. Each use is also shown as a
    share of CFO (n/a when CFO is not positive, including a year without a cash-flow statement). Totals and shares
    cover the last 5 reported years (`capital_allocation.WINDOW_YEARS`, a presentation window).
  * Buybacks: Screener has no buyback line (TCS's buybacks sit in "Other financing items"), so buybacks are inside
    the "other financing incl. buybacks" residual and are not shown on their own.
* **Dividend discount model (DDM), a cross-check only** (`valuation.dividend_discount`; DDM Valuation sheet, an
  exhibit in the PDF valuation section, a line on the deck's valuation slide, `summary.json` `valuation.ddm`). Like
  the exit-multiple, reverse-DCF, Monte Carlo and consensus views, it never enters the blend, the target or the
  rating (the target weights stay 50 / 25 / 25 from config). Two stages on the model's own forecast: DPS for the 5
  forecast years, timed like the DCF (stub share of FY1, mid-year periods from the bridge balance sheet) and
  discounted at Ke; terminal DPS = EPS5 x (1 + g) x (1 - g / ROE5), with ROE5 the final forecast year's ROE on
  average equity, and terminal value = DPS6 / (Ke - g) discounted with the year-5 factor. The value is rolled to
  the valuation date and 12 months ahead at Ke - dividend yield, as the DCF is. It is n/a with the reason when
  Ke - g is below the minimum spread (`min_wacc_g_spread`), ROE5 is not above g or EPS5 is not positive. A DDM
  values a low-payout growth company low (Waaree, dividend yield 0.2%, is mostly terminal value); the exhibit
  shows the PV split so the reader sees why. Non-financial companies only; the lender model is unchanged.
* **Earnings preview and recap** (`equity_agent/earnings_note.py`, `--earnings-preview` / `--earnings-recap`;
  non-financial companies only; JSON plus a one-page PDF). The quarter estimate follows one rule: for quarter q of
  fiscal year Y, the model's full-year figure for Y less the quarters of Y already reported, allocated to the
  remaining quarters by last year's seasonality, est(q) = (FY_E - reported YTD) x LY(q) / sum of LY(remaining).
  Revenue and EBITDA are allocated by last year's quarterly revenue, EPS by last year's quarterly EPS (n/a when one
  of those is missing or not positive). With FY1 anchored on the reported quarters this equals the anchor's own
  quarter. The preview takes FY_E from the current run. The recap takes it from the preview of that quarter in the
  output folder, else from the earlier result's estimates if that result was built before the quarter was
  reported, else it shows "no earlier estimate on record". Beat / in line / miss uses the guidance-scoring
  tolerances in config `guidance_scoring`: `point_tolerance_rel` (2%) for ₹ Cr and EPS and `point_tolerance_pp`
  (0.5 pp) for the EBITDA margin. Quarterly consensus comes only from a sourced `consensus.quarters` block in the
  analyst inputs (Yahoo does not name the quarter). Without one the consensus cells are n/a and the note says "No
  quarterly consensus on record: add a sourced consensus.quarters block to analyst_inputs.json"; nothing fails and
  no flag is raised. The annual FY1 / FY2 model-vs-consensus rows are listed when the run has them, and the recap
  adds what changed in the model (as in the results-day note).
* **Market sizing and value chain** (host-agent research, not engine numbers). The engine cannot size a market. The
  optional narrative blocks `market_sizing` (TAM / SAM / SOM rows, each with a base year and value, an optional
  target year and value and `source_ids` in `sources[]`) and `value_chain` (at least 2 stages, each with the
  company's role: present, partial or absent) come from sourced industry research through the narrative contract.
  The engine computes only the CAGR between the base and target values. Both are exhibits inside "Industry and
  competitive position" ("Market size" and "Value chain and the company's position"); their text goes through the
  same token, citation and number checks as the rest of the narrative. Lenders get them too.
* **Guidance record.** A sourced `guidance` block in the analyst inputs records what management guided (metric,
  period, value or range, unit, date given). It changes no number. Each final render stores it in
  `output/history/<SYMBOL>.jsonl`, so a later version can score guidance against reported figures; metrics the
  engine reports (revenue growth, EBITDA margin, tax rate, capex, revenue, EBITDA, net profit) are scoreable, and
  free-form `other` metrics are stored and marked not scoreable.
* **Technicals**: 50/200-day moving averages, RSI(14) with Wilder smoothing, support / resistance from swing closes,
  returns vs the Nifty 50, MACD(12, 26, 9) with its signal line, histogram and last cross, Bollinger Bands (20 days,
  2 SD) with %B (at the snapshot price, as the levels table) and bandwidth, and over the last 252 sessions the annualised volatility, the Sharpe ratio (against
  the config `risk_free_rate`) and the maximum drawdown with its peak and trough dates, all computed from daily
  closes. The lender report keeps the plain technical page.
* **Approximations** (labelled in the outputs): Screener does not split current and non-current items, so liquidity
  ratios use receivables + inventory + cash + other assets over payables + short-term borrowings + other liabilities.
  The financial health scores use the same current assets and liabilities, and: total liabilities = total assets -
  equity - minority interest; retained earnings = reserves (includes the securities premium); market value of
  equity = fiscal-year-end month-end price (yfinance) x that year's share count; SG&A = operating expenses; Beneish
  soft assets = other asset items + loans and advances; funds from operations = net profit + depreciation; "no
  equity issued" = Screener "Proceeds from shares" not positive; DSCR repayments = Screener "Repayment of
  borrowings" (gross, includes rolled-over short-term debt).
  Multi-segment companies are a configured list (`config/market.json`, `multi_segment.symbols`), because Screener
  has no segment data. Results filings supplied with `--fetch-filing` add the reported segment table to the
  research pack and say whether the company files two or more material segments; that changes the model only
  when `multi_segment.auto_detect` is switched on (off by default), and never for a sector with a template of
  its own, because an IT company files its verticals as segments.
* **Market inputs** are refreshed by hand or with `python scripts/refresh_market_inputs.py` (10-year G-sec yield
  from CCIL, RBI as fallback; dry run unless `--write`). A report run never refreshes them, so a draft and its
  final render use the same rates. After a refresh the fixture snapshots must be re-created.

## Banks and NBFCs (lenders)

A company in Screener's bank / financial layout that Screener classifies as a bank (sector "Banks", including small
finance banks) or as a lending NBFC (NBFC, housing finance, financial institution, microfinance) runs through
`equity_agent/bank/`. Both steps, every file name, the tokens-and-citations rules, the flags that need answers, the
history file, coverage mode and the tool server work as for a non-financial company. What differs:

**The report.** Same frame (front page with rating, target and data sidebar, contents and bookmarks, numbered
exhibits, flags in two families, sources, disclosures). Sections: story in charts (net interest income and profit,
ROE against the cost of equity, total assets and growth, margin on assets, price-to-book band, gross and net NPA),
quarterly results with gross and net NPA, financial analysis (return on assets x leverage), balance sheet,
funding and leverage, peers (price to book against ROE), forecasts against the record with the driver paths (and
the bank build when supplied), valuation (methods to target, cost of equity, residual-income table, own
price-to-book and P/E bands, sensitivities, football field, bull / base / bear, peer cross-check, the sum of the
parts when supplied, change in estimates, flags), technical view, the narrative sections, income statement and
balance sheet, data notes and methodology. There is no working-capital, capex / free-cash-flow, EV/EBITDA or DCF
section.

**The workbook** (`equity_agent/excel/bank_*.py`; every number a live formula, parity-tested):

| Tab | What it holds |
|---|---|
| Cover Page | Live summary (price, cost of equity, the three values, target, return, rating, MODEL CHECKS, flag status), sources, contents, flags, warnings |
| Dashboard | The standard dashboard of the other models with bank metrics: banner with logo, **Financial Year** selector (E6, with up / down button), 7 KPI cards (NII, Other Income, Op. Cost, PBT, Net Profit, ROA, ROE) with change vs prior year, share box and 8 charts: NII and growth, Funding Mix, Where Income Goes, Spread, P&L Waterfall, Quarterly Gross & Net NPA, Valuation Legs vs Price, ROE reported vs forecast |
| Drivers | Scenario switch (C4), the driver table (history, base / bull / bear, FY1-FY5 paths), the valuation inputs and the anchor block (anchor-window medians and percentiles, the FY1 anchors) |
| Analyst Inputs | Every applied input with its source |
| Bank Build | Only with a sourced build: advances, loan growth, margin, cost to income, credit cost, the lines they add and the base-year reconciliation |
| Income Statement, Balance Sheet, Quarterly | Reported years (blue) and forecast formulas; quarters with gross and net NPA and the FY1 estimate of each flow |
| Capital & Returns | Yearly driver ratios, ROE, ROA, leverage against its bound, per-share figures |
| Cost of Equity, Residual Income | CAPM, roll-forward, the 10-column residual-income table and the value per share |
| Valuation Summary | Own price-to-book and P/E bands, the three legs, weights, target, return, rating, the peer cross-check and, when supplied, the sum of the parts |
| Peers | Peer price to book, P/E and ROE with live medians |
| Scenarios | Bull / base / bear snapshot and the cost of equity x terminal growth grids, with stale checks |
| Checks | Integrity checks behind MODEL CHECKS, credibility items and both flag families (a final render marks answered flags) |
| Dashboard_Calc (hidden) | The live KPI strip (valuation legs, Ke, P/B), the 5 + 5 year performance table, quarterly NPA and the INDEX/MATCH lookups by the selected year that feed the Dashboard |

**Method.** Formulas for every line are in [docs/upgrade/bank-model.md](docs/upgrade/bank-model.md).

* **Forecast (automatic core).** Total assets grow with a growth driver; net interest income, other income and one
  combined expense ratio (operating costs, provisions and depreciation) are shares of average total assets. FY1 =
  year to date + last year's remaining quarters x (1 + year-to-date growth), and asset growth from the latest
  half-year balance sheet, annualised. Each ratio then moves in a straight line to its long-run anchor by FY5: the
  median of up to 10 years of the lender's own yearly ratio, shortened automatically to the post-shift regime when a
  persistent structural break (merger, consolidation change or credit-cycle cleanup) is detected (asset growth: the
  lower of the anchor-window and 3-year medians, between terminal growth and 20%). Net worth = opening +
  attributable profit - dividends; funding (deposits and borrowings) is the balancing item, so the balance sheet
  always balances. No equity is issued and growth is not
  capped: leverage is an output, checked against a bound (own 10-year high x 1.10, ceiling 20x for banks, 12x for
  NBFCs).
* **Bank build** (optional, sourced by the host agent): year-end advances and loan growth, net interest margin,
  cost to income and credit cost (provisions / average advances), each with at least 3 reported years and all five
  forecast years. It replaces the core growth, spread and expense drivers; bull / bear then stress cost to income
  and credit cost separately. The base year must reconcile with reported figures (margin x average assets against
  reported net interest income within a band; pre-provision profit within 5%) or the run stops with exit code 6.
  CASA, capital adequacy and slippages are information only.
* **Valuation.** Cost of equity = risk-free rate + Blume beta x equity risk premium. Residual income: attributable
  profit - cost of equity x opening net worth for 5 explicit years, 5 fade years (growth to terminal growth, the
  excess return competed away to 50% of its year-5 level, to zero when negative) and a terminal value; rolled to
  the valuation date and 12 months further at cost of equity - dividend yield. Price to book: current + 50% of the
  gap to the median fiscal-year-end multiple of the last 5 years, on book value per share 12 months ahead; P/E by
  the same rule on next-twelve-months EPS. Target = 40 / 30 / 30 for banks and 40 / 25 / 35 for NBFCs (residual
  income / price to book / P/E), renormalised over positive legs (`METHOD_NOT_MEANINGFUL` when a leg is not
  positive; exit code 4 when no leg is positive or the resulting target is not positive). Peers' price to book and
  ROE are a cross-check and a flag, never a leg. Rating bands as for non-financial companies.
* **Scenarios.** Asset growth +/- 2 points, the spread +/- 6% of its anchor, the expense ratio at the 25th / 75th
  percentile of the lender's anchor window (with a build: cost to income -/+ 2 points, credit cost x 0.75 / x 1.5),
  cost of equity -/+ 1 point, the bear / bull multiples.
* **Bank groups.** When consolidated attributable profit (`Profit for EPS`) exceeds standalone attributable profit
  by more than 1.5%, the lender is a group. Without inputs it is valued on consolidated figures and gets the high
  flag `BANK_GROUP_NO_SOTP`. With a sourced `bank_group` (investment in subsidiaries at cost, their dividends, each
  subsidiary's stake and value, the holding-company discount) the bank is valued on standalone figures, with the
  cost taken out of net worth and the dividends out of profit, and the subsidiaries are added at stake x value x
  (1 - discount). Earlier Screener years outside the recent 5-year window that fail accounting identities (such as
  SBI standalone FY17-FY18) are dropped with a warning so standalone sum of the parts can run cleanly.
* **Flags.** Model family: `RI_MULTIPLES_DIVERGENCE` (residual income and the multiples more than 2x apart),
  `METHOD_NOT_MEANINGFUL` (non-positive valuation leg excluded; high for residual income, medium for multiples),
  `EXTREME_UPSIDE`, `BEAR_ABOVE_PRICE`, `SCENARIO_ORDER`, `FORECAST_LEVERAGE`, `BANK_GROUP_NO_SOTP`,
  `CONSENSUS_GAP` (medium at >= 20% target gap vs consensus; high at >= 35% with >= 5 analysts),
  `LENDER_CORE_FORECAST` (medium, always present without a bank build), `ANCHOR_VS_RECENT` (checked per ratio as
  well as combined pre-tax ROA; medium or high), `PB_PEER_DIVERGENCE`.
  Company family: `ROE_BELOW_COE_PREMIUM` (ROE below the cost of equity while the stock trades above book),
  `GROSS_NPA_RISING`, `PROMOTER_STAKE_FALLING`, `PROMOTER_PLEDGE`. Thresholds are in `config/market.json` under
  `bank`.
* **Valuation depth (Monte Carlo and consensus, context only).** `--monte-carlo` (`EQUITY_AGENT_MONTE_CARLO=1`,
  off by default) runs 2,000 seeded draws on `asset_growth`, `nii_ratio`, `other_income_ratio`, `expense_ratio`
  and `cost_of_equity` around the base forecast, writing a stored `Monte Carlo` sheet and PDF target-distribution
  exhibit without changing the target or rating. Street consensus compares the model with Yahoo Finance analyst
  targets / EPS estimates and any sourced `consensus` block in `analyst_inputs.json` (`target_price`,
  `analyst_count`, `fy1_nii_cr`, `fy2_nii_cr`, `fy1_net_profit_cr`, `fy2_net_profit_cr`, `fy1_eps`, `fy2_eps`),
  shown on `Valuation Summary`, `Analyst Inputs` (when sourced) and the PDF report.
* **Risks in the narrative.** A risk `shock` re-runs the lender model with one driver moved in the named years
  (`asset_growth`, `nii_ratio`, `other_income_ratio`, `expense_ratio`, `tax_rate`, `dividend_payout`; with a bank
  build `cost_to_income` and `credit_cost` instead of `expense_ratio`).
* **History and coverage mode.** A final render records FY1 / FY2 net interest income, attributable profit, EPS and
  book value per share; the change in estimates, the coverage table and the results-day note use them. Guidance
  scoring covers net profit and the tax rate only.

### Limits of the lender model

* The automatic core cannot separate provisions from operating costs (Screener does not), so it understates a
  credit shock: good years for operating costs can hide bad years for provisions. A sourced bank build removes
  this; without one every report carries the flag `LENDER_CORE_FORECAST`.
* Long-run anchors are medians of up to 10 years of the lender's own ratios, shortened to the post-shift regime when
  a persistent break (such as HDFC Bank's FY24 merger or SBI's post-FY22 credit-cycle cleanup) exceeds the configured
  MAD threshold; gradual drift below that threshold is flagged by `ANCHOR_VS_RECENT`.
* Residual-income values sit well below market prices for high-multiple franchises at the configured cost of equity
  with excess returns fading by half over years 6-10. The flag `RI_MULTIPLES_DIVERGENCE` is raised when residual
  income is more than 2x away from the multiples (Bajaj Finance); the method is not tuned to the price.
* The bank-group threshold is 1.5% on attributable profit (`Profit for EPS`), calibrated because standalone profit
  already includes subsidiary dividends (FY26: HDFC Bank +1.81%, SBI +4.08%, Bajaj Finance +6.81%, ICICI Bank +8.10%).
* Listed subsidiaries' market values are sourced inputs, not fetched.
* The bank build and the sum of the parts are tested on synthetic inputs constructed from the fixtures.
* No guidance block inside the PDF body; Screener's cash-flow statement is not used for lenders.

## Command-line options

```
python generate_equity_report.py --ticker SYMBOL [--output-dir DIR] [--cache-dir DIR]
                                 [--refresh] [--offline] [--no-pdf] [--email ADDRESS]
                                 [--render] [--narrative PATH] [--analyst-inputs PATH]
                                 [--fetch-filing URL_OR_FILE ...] [--refresh-if-new-results]
                                 [--monte-carlo] [--pptx] [--earnings-preview | --earnings-recap]
python generate_equity_report.py --tickers A,B,C | --watchlist FILE      (coverage mode, drafts only)
                                 [--output-dir DIR] [--cache-dir DIR] [--refresh] [--offline] [--no-pdf]
                                 [--refresh-if-new-results] [--fresh-hours H] [--pptx] [--sector-report]
```

Exactly one of `--ticker`, `--tickers` and `--watchlist` is required. `--ticker` behaves as it always has.

Optional outputs (each one is off by default, so the default files do not change):

* `--pptx` also writes `<SYMBOL>_Pitch_Deck.pptx`, a 16:9 pitch deck built from the same numbers as the PDF. It
  works with `--ticker`, `--render`, `--no-pdf` and coverage mode (one deck per ticker). Non-financial companies
  only: a lender run prints a one-line note on stderr, writes no deck and keeps its exit code. The deck's disclosures
  slide carries the PDF's preparation text (who wrote the narrative and whether a human analyst reviewed it) and its
  interests statement; narrative `[n]` citation markers are left out of the slides (the PDF lists the sources). If
  the deck fails, the run still writes the research pack and the summary, `files.pptx` is null and `warnings` says
  why.
* `--earnings-preview` also writes `<SYMBOL>_earnings_preview.json` / `.pdf` before results: the model's estimate
  for the next quarter next to the year-ago quarter and the sourced quarterly consensus, plus a per-quarter copy
  `<SYMBOL>_earnings_preview_<Mon_YYYY>.json` that the recap of that quarter reads first (a later preview of the
  next quarter does not erase it). `--earnings-recap` writes
  `<SYMBOL>_earnings_recap.json` / `.pdf` after results: the latest quarter against the model's earlier estimate
  and the consensus, beat / in line / miss, and what changed. Both work with `--ticker` only and exclude each
  other. `--earnings-recap` may be combined with `--refresh-if-new-results` (the recap is then written only when a
  re-run happened); `--earnings-preview` may not. `--no-pdf` writes the JSON only. Non-financial companies only.
  A note that fails keeps the run's exit code (0): the error goes to stderr and to `earnings_note_error`
  (`kind`, `error`) in `<SYMBOL>_summary.json`.
* `--sector-report` (coverage mode only; refused with `--ticker`) also writes `sector_report.json` /
  `sector_report.pdf` next to `coverage.json`. See "Coverage mode".

Installed with `pip install .` (or `pip install -e .`), the same program is the `equity-agent` command;
`equity-agent --version` prints the version (`equity_agent.__version__`). `pip install ".[server]"` adds the tool
server.

`--render` is step 2: it reuses the cached data, requires `<SYMBOL>_narrative.json` and applies
`<SYMBOL>_analyst_inputs.json` when present (both default to the output folder).

`--fetch-filing` (repeatable) adds a results filing in XBRL to `cache/<SYMBOL>/filings/`: an `https` URL on the
exchange archive hosts (`nsearchives.nseindia.com`, `archives.nseindia.com`, `www.bseindia.com`) is downloaded,
a local `.xml` file is copied. The engine does not search for filings, because the exchange listing pages refuse
scripts (`docs/upgrade/step5-source-spike.md`); take the links from the company's financial-results page on
nseindia.com. The segment table feeds the research pack and `<SYMBOL>_analyst_inputs.draft.json`; it changes no
number. A file ending in `.draft.json`, or analyst inputs still marked `draft`, are rejected (exit 6).

Exit codes: 0 ok, 2 symbol not found, 3 company type not supported (insurers, financial holding / investment
companies and other non-lenders in the financial layout; banks and NBFCs run), 4 data validation failed, 5 network failure,
6 narrative / analyst inputs invalid or missing, 1 other.
Email uses `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` environment variables.

Module demos: `python -m equity_agent.screener_client TATATECH`, `python -m equity_agent.financials ASIANPAINT`,
`python -m equity_agent.model_engine TATATECH --scenario bull`, `python -m equity_agent.valuation TATATECH`,
`python -m equity_agent.brand TATATECH`.

## Coverage mode

Coverage mode maintains a list instead of one ticker. It runs a draft for each symbol, ranks the list and keeps a
record of what happened to every ticker.

```bash
python generate_equity_report.py --tickers TCS,TATATECH,ASIANPAINT
python generate_equity_report.py --watchlist watchlist.txt     # one symbol per line, '#' starts a comment
```

**A batch produces drafts only.** Nobody is there to write a narrative, so every report from a batch is a
watermarked draft and `coverage.json` says `"report_stage": "draft"`. A final report still needs the host agent:
write `<SYMBOL>_narrative.json` from the research pack and run `--ticker <SYMBOL> --render`, or use the tool
server. `--render`, `--narrative`, `--analyst-inputs`, `--fetch-filing` and `--email` are refused in coverage
mode. A `<SYMBOL>_analyst_inputs.json` already in the output folder is applied to that ticker's draft, as in a
single run.

How a batch runs:

* **One ticker after another.** Screener is rate-limited to about one request per second per process, so nothing
  runs in parallel. A first run takes about a minute per ticker (downloads, peers, workbook and PDF).
* **One failed ticker never stops the run.** Each ticker ends as `ok`, `rejected` (a clean answer that will not
  change on a retry: exit 2 symbol not found, exit 3 company type not supported) or `failed`
  (exit 1, 4, 5 or 6).
* **Resumable.** `coverage.json` is rewritten after every ticker. Run the same command again and tickers whose
  `ok` or `rejected` result is younger than 24 hours (`--fresh-hours`) are reused, not run; failed and missing
  ones run. `--refresh` runs everything again with fresh data. The file covers the list of the last run.
* **Network failures are retried twice over.** Every Screener request is tried up to 3 times with exponential
  back-off (2 s, 4 s, capped at 60 s), up to 25% jitter, and a `Retry-After` header is honoured up to 120 s
  (`equity_agent/retry.py`; HTTP 429 and 5xx and connection errors are retried, other 4xx are not). A ticker that
  still fails with exit 5 is run once more at the end of the batch, after a 30-second pause.

**Batch exit code:** `0` when every ticker ended `ok` or `rejected`; `5` when the only failures are network
failures (including a `--refresh-if-new-results` check that could not reach Screener); `1` when any ticker ended
in another error. A watchlist with an insurer in it therefore still exits 0, and the insurer is listed under
"Rejected" with the reason. Banks and NBFCs in a list run through the lender model and are ranked with the rest.

Files written to the output folder, besides each ticker's usual files:

| File | Content |
|---|---|
| `coverage.json` | Per ticker: `status`, `exit_code`, `error_type`, `message`, `rating`, `target`, `price`, `upside`, `expected_total_return`, `flags` by family (`model`, `company`) and `high_flags`, `files`, `started_at`, `finished_at`, `attempts`, `reused`, `report_stage`; plus `rank`, `change_since_last_report`, `guidance_track_record` and `track_record`. For the run: `counts`, `ranking`, `exit_code`, `exit_code_rule`, `hit_rates`, `complete` |
| `coverage.xlsx` | One formatted sheet (values, no formulas): the list ranked by expected total return with rating, target, price, upside, flags of both families (`!` marks high severity), the change since the ticker's previous report (target, rating, FY1 EPS), the guidance record and the track record; rejected and failed tickers listed separately with the reason; hit rates by rating |
| `coverage.pdf` | The same table on one landscape page (scaled down to fit when the list is long). Flags are the high-severity codes |
| `<SYMBOL>_what_changed.json` / `.md` | Only after a results-day refresh (below) |
| `sector_report.json` / `sector_report.pdf` | Only with `--sector-report` (below) |
| `<SYMBOL>_Pitch_Deck.pptx` | Only with `--pptx`, one per ok non-financial ticker |

**Sector report.** `--sector-report` turns the list into a sector view (`equity_agent/sector_report.py`), built
from the per-ticker summaries like the coverage table; it computes no valuation number or score of its own.

* Per company: rating, target, price, upside, expected total return and high flags; the summary's `key_ratios`
  (latest reported and FY1 revenue growth, EBITDA margin, net margin, ROE, ROCE, ROIC, net debt / EBITDA, P/E,
  EV/EBITDA, P/B, dividend yield, DOL, incremental EBITDA margin); the financial health columns, read from the
  company's own scores (`key_ratios.health`: the Altman version label and the latest Altman, Piotroski F, Beneish
  M, Ohlson probability, Sloan ratio and Montier C with their zones); and the final narrative's headline when there
  is one.
* Aggregates over the ok non-financial companies: sums of the latest reported revenue, EBITDA and net profit, the
  aggregate EBITDA margin (sum of EBITDA / sum of revenue), medians of P/E, EV/EBITDA, ROE, FY1 revenue growth and
  upside, and the rating counts. `fiscal_years` lists the companies by latest reported fiscal year; when they differ
  (a different year-end or a lagging annual column) `fiscal_year_note` says the sums mix years, and the PDF summary
  shows it.
* The title uses the most common Screener sector; when the list mixes sectors a note names the others (never an
  error). Banks and NBFCs are listed with the common fields and "n/a" ratio and health columns and are left out of
  the aggregates. Failed and rejected tickers are listed under `excluded` and left out.
* The PDF has a summary, the ranking, growth and profitability, valuation multiples, the financial health table,
  two charts and the high-severity flags. `--no-pdf` writes the JSON only. A sector-report failure is reported as
  `sector_report_error` in `coverage.json` and turns a batch exit code of 0 into 1.

**Changes since the previous report** compare the draft with the last final report in
`output/history/<SYMBOL>.jsonl`; a ticker that has never been rendered shows "no earlier report".

**Guidance scoring.** Guidance recorded in `analyst_inputs.json` (`guidance`) is stored with each final render.
Once Screener reports the period an entry covers, the entry is scored against the reported figure: `met` (inside
the range, or within 0.5 percentage points of a point value for a % metric and 2% for a ₹ Cr metric; config
`guidance_scoring`), `beaten` or `missed`, with the difference. Capex and the tax rate have no better side, so
outside the guidance is `missed` either way (`direction` says above or below). Scoreable metrics are the ones the
engine reports: revenue growth, revenue, EBITDA margin, EBITDA, net profit, capex and tax rate, for a fiscal year;
revenue, EBITDA, margin, net profit and revenue growth also for a quarter, half or nine months from Screener's
quarterly table. Entries with metric `other`, periods not reported yet, and quarterly capex or tax rate are listed
as `not_scored` with the reason, never dropped. The scores and the management track record (entries scored, met /
beaten / missed, average miss) are in `summary.json` and the research pack under `guidance_scoring` and in the
coverage table. Guidance never changes the model. The per-company PDF does not print the track record yet.

**Results-day refresh.** `--refresh-if-new-results` (with `--ticker`, `--tickers` or `--watchlist`) asks Screener
for the company page (one request, into a temporary folder so the report cache is untouched) and compares the
last quarter of its quarterly table with the quarter the last result was built on (`latest_quarter` in
`summary.json`, else the last history record, else the cached page). A newer quarter re-runs the ticker with
fresh data and writes `<SYMBOL>_what_changed.json` and `.md`: old and new latest quarter, FY1 / FY2 revenue,
EBITDA and EPS, target, rating, flags raised and cleared, and guidance scored for the first time. No newer
quarter: nothing is re-run and the outputs are left alone. The refreshed report is a draft.

**Track record.** For each past report in the history file: the share-price return from the report's price to
the latest close in the cached market data, whether the direction matched the rating (BUY / ADD followed by a
rise, REDUCE / SELL by a fall), whether the target was reached within a year, and hit rates by rating. It is a
price return (dividends excluded) and uses only prices already in `cache/<SYMBOL>/market/`; nothing is downloaded
for it.

**Layout canary.** `python scripts/canary.py` fetches two live tickers (TCS and RELIANCE by default) and checks
every table, row, expandable row and schedule item the parser depends on, the ratio list, the classification
path (two or four levels) and the peer table inside the page (`#peers-table-placeholder`). It exits 1 with a
message naming the missing table or row, 5 on a network failure, 0 when everything is there. Run it daily or
before a batch. It is not part of the test suite because it needs the network; its checks
(`equity_agent/layout_check.py`) are tested offline. The parser's own data-validation errors (exit 4) now name
the table and row as well.

Not built yet: the batch is not exposed through the tool server (see "Tool server" below).

## Tool server (MCP over HTTP)

A remote host agent (Hermes, Claude, Codex) can run the whole two-step flow through tool calls instead of a shell
and the file system. The server wraps the same CLI, so numbers, exit codes and output files are identical. It makes
no LLM calls.

```bash
pip install -r requirements.txt            # or: pip install ".[server]"
export EQUITY_AGENT_SERVER_TOKEN="$(openssl rand -hex 32)"
equity-agent-server                        # or: python -m equity_agent.server
# -> http://127.0.0.1:8765/mcp  (streamable HTTP, stateless, JSON responses)
```

### The eight tools

| Tool | Arguments | Returns |
|---|---|---|
| `start_draft` | `ticker`, `refresh` (optional), `filing_urls` (optional), `pptx` (optional) | A job id, at once. Step 1: data download, model, draft report, research pack, plus `<SYMBOL>_analyst_inputs.draft.json` when XBRL results filings are supplied and `<SYMBOL>_Pitch_Deck.pptx` with `pptx=true` |
| `start_render` | `ticker`, `narrative`, `analyst_inputs` (optional), `pptx` (optional) | A job id, at once. Step 2: final report from the cached data (and the pitch deck with `pptx=true`) |
| `start_batch` | `tickers`, `refresh`, `refresh_if_new_results`, `fresh_hours`, `sector_report` (optional) | A job id, at once. Coverage mode (drafts only) across 1-50 symbols; `sector_report=true` adds `sector_report.json` / `.pdf` |
| `job_status` | `job_id` | `queued` (with 1-based `queue_position`), `running`, `done` or `failed`, the CLI exit code and a structured error |
| `get_research_pack` | `ticker` or `job_id` | `research_pack.json` of a finished draft |
| `validate_inputs` | `ticker`, `narrative` and / or `analyst_inputs` | Every error and the narrative lint, without rendering |
| `get_summary_and_files` | `ticker` or `job_id`, `include_content` (optional) | `summary.json`, the file list (including `analyst_inputs_draft` when present), and file content on request |
| `get_batch_coverage` | `include_content` (optional) | `coverage.json`, the batch file list (`coverage_json`, `coverage_excel`, `coverage_pdf`, and `sector_report_json`, `sector_report_pdf` when written), and file content on request |

Every tool returns JSON with `ok`. A refusal (`ok: false`) is also marked `isError: true` in the MCP tool result
while still carrying `{"ok": false, "error": {"code": "...", "message": "..."}}` in `content[0].text`, with a
stable code (`invalid_ticker`, `invalid_filing_url`, `invalid_argument`, `job_already_running`, `rate_limited`,
`busy`, `queue_full`, `content_too_large`, `invalid_json`, `missing_content`, `job_not_found`, `job_not_finished`,
`not_found`, `draft_required`). A failed job carries the CLI exit code and its name:

| Exit code | `error.code` |
|---|---|
| 1 | `engine_error` |
| 2 | `symbol_not_found` |
| 3 | `company_type_not_supported` |
| 4 | `data_validation_failed` |
| 5 | `network_failure` |
| 6 | `inputs_invalid` |
| none | `timeout` (job ran longer than the limit) or `interrupted` (server restart) |

**Coverage mode and exchange filings on the server.** `start_batch` runs `--tickers` in the caller token's
isolated workspace (`1..50` validated symbols, deduplicated preserving order, with optional `refresh`,
`refresh_if_new_results` and `fresh_hours`); when finished, `get_batch_coverage` returns `coverage.json` and the
batch files (`coverage_json`, `coverage_excel`, `coverage_pdf`). On `start_draft`, optional `filing_urls` accepts
up to 10 `https://` `.xml` URLs on the allow-listed NSE/BSE archive hosts, bypasses 24-hour draft reuse so the
filings are ingested, and exposes `<SYMBOL>_analyst_inputs.draft.json` under key `analyst_inputs_draft`.
`pptx=true` on `start_draft` / `start_render` adds the fixed flag `--pptx` (the deck is file key `pptx`) and, on
`start_draft`, also bypasses the 24-hour draft reuse. `sector_report=true` on `start_batch` adds `--sector-report`.
Both are booleans, so no caller string reaches the command line. The `pptx` file is listed only when the ticker's
latest summary records it (`files.pptx`), and `sector_report_json` / `sector_report_pdf` only when the latest
`coverage.json` records them, so a copy left on disk by an earlier run is not served. The earnings preview and recap are CLI only: the
server has no single-ticker results-day tool, and a recap needs a run from before the results.

### Job flow

1. `start_draft("TATATECH")` (optionally with `filing_urls=[...]`) returns
   `{"job": {"job_id": ..., "status": "queued"}}` at once. A draft makes about one Screener request a second and
   can run for minutes, longer than most clients wait for a tool call, so it runs in the background.
2. Poll `job_status(job_id)` until `done` (or `failed`: read `exit_code` and `error`).
3. `get_research_pack`, research the company, write the narrative and optional analyst inputs (starting from
   `analyst_inputs_draft` when filings were supplied).
4. `validate_inputs` in a loop until `valid` is true. It applies the same checks as the render on cached data and
   answers in about a second.
5. `start_render` with the two contents, poll `job_status`, then `get_summary_and_files`.
6. For a coverage watchlist, call `start_batch(["TCS", "TATATECH"])`, poll `job_status(job_id)`, then call
   `get_batch_coverage`.

Job rules:

* **Per-token workspace isolation.** Each bearer token gets its own directory `<output-dir>/<token_id>/` (including
  its own `history/`, `coverage.*` and `.jobs/`), while the Screener HTTP cache stays shared. A token can inspect
  or download only its own jobs and output files; asking for another token's `job_id` returns `job_not_found`.
* One job per `(token_id, ticker)` at a time, and at most one active batch per token. Starting a batch while
  another batch or a single-ticker job for any ticker in `tickers` is active for that token — or starting a
  single-ticker job while an active batch for that token includes that ticker — is rejected with
  `job_already_running`. A repeated single-ticker start for a busy ticker returns that job with `started: false`
  and a `note`.
* A draft finished less than 24 hours ago for the same token (and with its research pack still on disk) is
  returned instead of a new run, unless `refresh` is true or `filing_urls` are supplied.
* One job runs at a time by default; others wait in the queue (`job_status` reports 1-based `queue_position` while
  `queued`). The queue is capped at 5 waiting jobs per token and 10 waiting jobs across the server by default,
  returning `queue_full` (without consuming a job-start rate-limit slot) when full.
* Job state is written to `<output-dir>/<token_id>/.jobs/<job id>.json` on every change. After a restart finished
  jobs are still there; jobs that were queued or running are marked `failed` with `interrupted: true`.
* A render uses exactly the contents passed to `start_render`. Without `analyst_inputs`, none are applied and an
  analyst-inputs file left by an earlier render in that token's workspace is removed.
* A failed render leaves `summary.json` with `"status": "error"`, as the CLI does.

### Getting the files

`get_summary_and_files` and `get_batch_coverage` list each output file with size, SHA-256 and modified time. Two
ways to fetch one:

* Over HTTP (recommended first, especially for binary outputs such as `pdf` and `excel`): `GET /files/<TICKER>/<key>`
  with the same `Authorization` header (keys: `excel`, `pdf`, `summary`, `research_pack`, `narrative`,
  `analyst_inputs`, `analyst_inputs_draft`, `history`, `pptx`), or `GET /files/_batch/<key>` for batch outputs
  (`coverage_json`, `coverage_excel`, `coverage_pdf`, `sector_report_json`, `sector_report_pdf`). Streams the file without inflating the model's context window.
* In the tool call: `include_content=[keys]` (or `["coverage_pdf", "coverage_excel"]` on `get_batch_coverage`)
  returns inline base64 content for small files up to `EQUITY_AGENT_SERVER_MAX_FILE_BYTES` (default 1 MB / `1048576`
  bytes; a full report PDF is typically ~1.2-1.3 MB, so fetch `pdf` and `excel` via `GET /files/...`, or raise
  `EQUITY_AGENT_SERVER_MAX_FILE_BYTES` if an MCP-only path is required).

Both serve only the known output files in the authenticated token's workspace; no other path can be named.

### Security

* **Bearer token (header-configured MCP clients only).** `EQUITY_AGENT_SERVER_TOKEN` is required (at least 16
  characters and at least 8 distinct characters; several tokens separated by commas, one per client). The server
  does not start without it. Every request, including downloads, must send `Authorization: Bearer <token>`; the
  comparison is constant-time. Static bearer authentication supports header-configured MCP clients (such as Hermes,
  Claude Code and Cursor configured with an `Authorization` header) and does **not** implement OAuth 2.1 dynamic
  discovery or protected-resource metadata. Only `GET /healthz` is open and returns `{"status": "ok"}`.
* **HTTPS, reverse-proxy trust and `ALLOWED_HOSTS`.** Give the server a certificate (`--tls-cert`, `--tls-key`)
  and it serves HTTPS itself. Or put it behind a TLS-terminating proxy and say so with
  `EQUITY_AGENT_SERVER_BEHIND_TLS_PROXY=1` (forwarded headers are trusted only from `EQUITY_AGENT_SERVER_PROXY_IPS`,
  default `127.0.0.1`). Without either it refuses any address except loopback (`127.0.0.1`, the default), where
  plain HTTP never leaves the machine. When binding to a non-loopback address, set
  `EQUITY_AGENT_SERVER_ALLOWED_HOSTS` (for example `equity.example.com`) to enforce DNS-rebinding (`Host` and
  `Origin` header) checks; leaving it unset on a non-loopback bind logs a start-up warning and disables those
  header checks.
* **Files and per-token isolation.** Tools, `GET /files/<TICKER>/<key>` and `GET /files/_batch/<key>` read and
  write only inside the caller token's `<output-dir>/<token_id>/` workspace (and the engine its shared cache
  directory). Paths are resolved, symlinks included, and anything outside is refused.
* **Ticker and filing URLs.** Tickers are checked against `[A-Z0-9][A-Z0-9&-_.]{0,19}` after upper-casing and
  dropping `.NS` / `.BO` (`..` refused; `start_batch` caps lists at 50 symbols). `filing_urls` accepts at most 10
  `https://` URLs ending in `.xml` on the allow-listed NSE/BSE archive hosts — local paths, arbitrary hosts,
  non-default ports, queries and CLI flags are rejected (`invalid_filing_url`).
* **Request and content size limits.** Raw HTTP request bodies (both `Content-Length` and chunked streams) are
  capped before JSON parsing at `EQUITY_AGENT_SERVER_MAX_REQUEST_BYTES` (default `2 * max_input_bytes + 65536` =
  1,114,112 bytes), returning HTTP 413 (`request_too_large`). The `narrative` and `analyst_inputs` arguments are
  passed as JSON content (an object or JSON string), each capped at `EQUITY_AGENT_SERVER_MAX_INPUT_BYTES` (default
  512 KB); file paths are rejected.
* **Rate limits and concurrency guards.** 20 new jobs per hour per token by default (returning an existing job or
  `queue_full` does not count). `validate_inputs` never uses the network, has its own limit of 120 calls per hour
  per token (`rate_limited` with `retry_after`), and returns `busy` (`retry_after: 2`) immediately without
  blocking worker threads if another validation is already running.
* **Container hardening.** The `Dockerfile` runs as an unprivileged `USER app` (`HOME=/home/app`) with ownership
  limited to `/app/output`, `/app/cache` and `/home/app`.

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `EQUITY_AGENT_SERVER_TOKEN` | none (required) | Bearer token(s), comma-separated (>=16 chars, >=8 distinct chars). Environment only, never a flag |
| `EQUITY_AGENT_SERVER_HOST` / `--host` | `127.0.0.1` | Bind address |
| `EQUITY_AGENT_SERVER_PORT` / `--port` | `8765` | Port |
| `EQUITY_AGENT_SERVER_TLS_CERT`, `EQUITY_AGENT_SERVER_TLS_KEY` / `--tls-cert`, `--tls-key` | none | Certificate and key files; the server then serves HTTPS |
| `EQUITY_AGENT_SERVER_BEHIND_TLS_PROXY` / `--behind-tls-proxy` | off | A TLS proxy is in front: allow plain HTTP on a non-loopback address |
| `EQUITY_AGENT_SERVER_PROXY_IPS` / `--proxy-ips` | `127.0.0.1` | Trusted proxy IP(s) or CIDR(s) for forwarded headers when `--behind-tls-proxy` is set |
| `EQUITY_AGENT_SERVER_ALLOWED_HOSTS` | none | Comma-separated `Host` header values to accept (DNS-rebinding and `Origin` check). Set this on non-loopback binds |
| `EQUITY_AGENT_OUTPUT_DIR` / `--output-dir` | `./output` | Root output folder; each token writes inside `<output-dir>/<token_id>/` |
| `EQUITY_AGENT_CACHE_DIR` / `--cache-dir` | `./cache` | Shared Screener / yfinance cache |
| `EQUITY_AGENT_SERVER_OFFLINE` / `--offline` | off | Run the engine on cached data only |
| `EQUITY_AGENT_SERVER_RATE_LIMIT`, `EQUITY_AGENT_SERVER_RATE_WINDOW` | `20`, `3600` | New jobs per window (seconds), per token |
| `EQUITY_AGENT_SERVER_MAX_VALIDATES_PER_HOUR` / `--max-validates-per-hour` | `120` | `validate_inputs` calls per hour, per token |
| `EQUITY_AGENT_SERVER_MAX_INPUT_BYTES` | `524288` | Size cap for the narrative and for the analyst inputs |
| `EQUITY_AGENT_SERVER_MAX_REQUEST_BYTES` / `--max-request-bytes` | `2 * max_input_bytes + 65536` | Raw HTTP request-body limit enforced before JSON parsing (413) |
| `EQUITY_AGENT_SERVER_MAX_FILE_BYTES` | `1048576` | Largest file returned inline as base64 (`include_content`); use `GET /files/<TICKER>/<key>` for binary outputs |
| `EQUITY_AGENT_SERVER_DRAFT_TTL` | `86400` | Seconds a finished draft counts as fresh |
| `EQUITY_AGENT_SERVER_JOB_TIMEOUT` | `1800` | Seconds before a running job is stopped |
| `EQUITY_AGENT_SERVER_MAX_PARALLEL` | `1` | Jobs running at once |
| `EQUITY_AGENT_SERVER_MAX_QUEUED_PER_TOKEN` / `--max-queued-per-token` | `5` | Maximum waiting jobs per token |
| `EQUITY_AGENT_SERVER_MAX_QUEUED` / `--max-queued` | `10` | Maximum waiting jobs across the server |

### Client configuration

Bearer authentication is for **header-configured MCP clients** (clients that send a static `Authorization: Bearer ...`
header on every request; OAuth 2.1 dynamic discovery is not used).

Hermes (`~/.hermes/config.yaml`; key names as in the Hermes Agent MCP documentation at the time of writing, check
your version):

```yaml
mcp_servers:
  equity_research:
    url: "https://equity.example.com/mcp"
    headers:
      Authorization: "Bearer ${EQUITY_AGENT_SERVER_TOKEN}"
    timeout: 120
```

Claude Code / Cursor (`.mcp.json`):

```json
{
  "mcpServers": {
    "equity-research": {
      "type": "http",
      "url": "https://equity.example.com/mcp",
      "headers": { "Authorization": "Bearer ${EQUITY_AGENT_SERVER_TOKEN}" }
    }
  }
}
```

Check a deployment with `curl`:

```bash
curl -s https://equity.example.com/mcp \
  -H "Authorization: Bearer $EQUITY_AGENT_SERVER_TOKEN" \
  -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"start_draft","arguments":{"ticker":"TATATECH"}}}'
```

## Docker / cloud

```bash
docker build -t equity-agent .
docker run --rm -v "$PWD/output:/app/output" equity-agent --ticker ASIANPAINT
```

The image includes LibreOffice Calc, so the workbook is saved with calculated values.

The same image runs the tool server; override the entry point. Behind a TLS-terminating proxy:

```bash
docker run -d -p 127.0.0.1:8765:8765 \
  -v "$PWD/output:/app/output" -v "$PWD/cache:/app/cache" \
  -e EQUITY_AGENT_SERVER_TOKEN="$(openssl rand -hex 32)" \
  -e EQUITY_AGENT_SERVER_BEHIND_TLS_PROXY=1 \
  -e EQUITY_AGENT_SERVER_ALLOWED_HOSTS="equity.example.com" \
  --entrypoint equity-agent-server equity-agent --host 0.0.0.0
```

Set `EQUITY_AGENT_SERVER_PROXY_IPS` (default `127.0.0.1`) to the proxy container's IP or bridge CIDR when the
reverse proxy reaches the container from a non-loopback address. With its own certificate instead: mount it
(`-v "$PWD/certs:/certs:ro"`), drop `EQUITY_AGENT_SERVER_BEHIND_TLS_PROXY`, keep `EQUITY_AGENT_SERVER_ALLOWED_HOSTS`
and add `--tls-cert /certs/fullchain.pem --tls-key /certs/privkey.pem`. Inside a container the server must bind to
`0.0.0.0`, which it accepts only with one of the two.

## Tests

```bash
python -m pytest
```

Tests run offline against saved Screener responses in `tests/fixtures/` (TATATECH, ASIANPAINT, TCS, RELIANCE,
MARUTI; refresh them with `python scripts/capture_fixture.py TATATECH ASIANPAINT HDFCBANK`) and, for lenders,
`tests/fixtures/lenders/` (HDFCBANK, SBIN, AUBANK, LICHSGFIN, BAJFINANCE, both views; `capture_fixture.py
--lenders`). The company type that is still rejected is tested with a synthetic insurer derived from a fixture
page (`tests/coverage_helpers.py`); `tests/fixtures/agent/AUBANK_*.json` are labelled sample host-agent files. Workbook formulas are
recalculated with LibreOffice when installed, otherwise with the `formulas` package, and compared to the Python
engine. Number formats are checked in Excel when it is installed (Windows, pywin32). Set `EQUITY_AGENT_CACHE_VALUES=0`
to skip saving calculated values and `EQUITY_AGENT_NO_HISTORY=1` to switch the estimate history and the run log
(`memory/learnings.json`; `EQUITY_AGENT_RUN_LOG_DIR` moves it) off.
The coverage-mode tests inject failures with fakes (a runner or engine that raises `NetworkError`, HTTP 429 with
`Retry-After`) and inject sleeping, so nothing waits; the results-day tests use two saved states of a fixture (the
earlier one is the fixture without its newest quarter column, `tests/coverage_helpers.py`).
The tool-server tests run real draft and render jobs against the fixtures; only `tests/test_server_mcp.py` needs the
`mcp` package (it starts the server on a loopback port and calls it with the SDK client).
CI (`.github/workflows/tests.yml`) runs the suite on Python 3.10, 3.11 and 3.12, with LibreOffice on 3.11. It sets
`EQUITY_AGENT_REQUIRE_RECALC` (`1`: any engine, `libreoffice`: LibreOffice), which turns a missing recalculation
engine into a failure instead of a skip, and fails on any unexpected skipped test.
`python scripts/snapshot_results.py` records the headline results for the fixtures
(`tests/fixtures/baseline_snapshot.json` is v1, `v2_snapshot.json` this version).
`python scripts/compare_workbooks.py generate DIR` builds the fixture workbooks and `... compare DIR1 DIR2`
compares two sets cell by cell (formulas, formats, styles, validations, protection, print setup, charts, names
and the raw file parts); use it before and after any refactor of `equity_agent/excel/`.

## Project layout

```
generate_equity_report.py   CLI (thin script; the program is equity_agent/cli.py)
pyproject.toml              package metadata; console commands equity-agent and equity-agent-server
equity_agent/               cli, screener_client, financials, quarterly, drivers, revenue_build, model_engine,
                            market_data, ratios, valuation, checks, peers, technicals, analyst_inputs,
                            narrative, research_pack, history, brand, dashboard, recalc, pdf_report, pipeline,
                            documents, filings, draft_inputs, market_refresh,
                            batch (coverage mode), coverage (coverage.xlsx / .pdf), retry, guidance_score,
                            results_day, track_record, layout_check, scores (financial health scores),
                            capital_allocation (uses of cash), earnings_note (earnings preview / recap),
                            sector_report (sector view of a coverage run),
                            excel_writer (re-exports equity_agent/excel/ for existing imports)
equity_agent/bank/          lender model: data (both views, bank / NBFC classification), financials, drivers,
                            forecast, valuation, checks, build (bank build, bank groups), peers, narrative
                            (exhibit keys, risk shocks), pipeline (analyse_lender, outputs, research pack)
equity_agent/excel/         workbook package, one module per sheet or group of sheets: base (sheet names, formats,
                            context, cell helpers), layout, drivers, analyst_inputs, revenue_build, statements,
                            quarterly, schedules, wacc, dcf, peers, valuation_summary, valuation_extras, scenarios,
                            ratios, scores, capital_allocation, ddm, checks, cover, finalize, workbook
                            (build_workbook, write_model); bank_* modules for the lender workbook
equity_agent/report/        PDF package: styles, layout, charts, metrics, builder, sections/ (incl. scorecard,
                            capital_allocation); deck (pitch deck .pptx); earnings_note (one-page earnings note
                            PDF); bank_builder and sections/bank_* for the lender report
equity_agent/server/        tool server: security, config, jobs, service (the six tools), http, app (MCP)
config/market.json          market inputs with sources
legacy/                     previous single-file generator (kept for the banking code)
scripts/                    capture_fixture, snapshot_results, baseline_report, compare_workbooks,
                            refresh_market_inputs, trim_filing_sample, canary (live layout check)
tests/                      offline tests + fixtures
.kiro/                      Kiro steering, specs and hooks
```

## Built with Kiro

The project predates Kiro. The first version (a single-file report and Excel generator) was written in
September 2026, and the 28 commits up to `567e911` (3 September 2026) come from that period. Kiro was first used on
this repository on 11 November 2026. Everything from `19358d4` (12 November 2026) onward was built in Kiro: 50 commits,
including the v1 institutional upgrade, the whole v2 engine and report rebuild (PR #2), the Dashboard year selector
and a Python 3.10-3.11 compatibility fix.

What Kiro was used for:

* **Specs.** Both upgrades started as a requirements, design and task plan agreed with the user before any code
  changed, then ran one task per commit with the tests green. They are in Kiro format under `.kiro/specs/`
  (`institutional-upgrade` for v1, `institutional-v2` for v2), with each task linked to its commit. The original
  working documents, including the 14-session handoff tracker, are in `docs/superpowers/specs/`.
* **Steering.** `.kiro/steering/` holds the product rules, the stack and commands, the module layout, modelling rules
  that load when engine code is open, and host-agent research rules that load when narrative JSON is open.
* **Hooks.** `.kiro/hooks/` runs the covering tests when an engine module is saved, checks Excel-vs-Python parity
  when calculation or workbook code changes, checks narrative and analyst-input files against the `AGENT.md` contract
  and renders them, keeps README and AGENT.md in step with the CLI and schemas, and validates `config/market.json`.
* **Host agent.** Kiro can act as the host research agent: it reads `research_pack.json`, researches primary
  sources and writes the cited narrative and analyst inputs that the `--render` step uses.

The `.kiro/` folder was added on 1 December 2026. The specs in it were converted from the design documents written
during the work, so their task lists are already complete.

## Disclaimer

Open-source educational modelling tool. It is not investment advice and not a research report under SEBI
(Research Analysts) Regulations, 2014. Check figures against company filings before acting on them.
