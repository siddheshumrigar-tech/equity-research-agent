# Equity Research Agent: Upgrade Roadmap

Exported from the planning document on 4 December 2026. The tracker next to this file ([TRACKER.md](TRACKER.md)) records progress.

**Status, 8 December 2026:** All eight roadmap steps (1, 2, 2b, 3, 4, 5, 6, 7) are **100% complete**. Core PRs #3–#10 are merged on `main`, and eight conflict-free pull requests (#11–#16, #19, #20) complete every remaining task, open issue, review finding (`PR4_REVIEW` and `PR9_REVIEW`), real NSE sector fixture, live-formula `Scenarios` sheet, and live Screener/CCIL verification. Merge #11–#16 in any order, then #19 (after #11) and #20 (after #12).


## Summary and build order

The roadmap is 33 working sessions across eight steps. Version 4, 4 December 2026: closes five gaps found in review and settles the two open bank questions.

| Order | Step | Sessions | Why here |
|---|---|---|---|
| 1 | Foundation: CI that cannot skip the Excel checks, failing test, pinned dependencies, insurer rejection | 1.5 | Every later step relies on a trusted test run |
| 2 | Hermes tool server and packaging | 2.5 | Small, independent of banks, and lets your cloud Hermes agent run everything after it |
| 2b | Quality flags and guidance record | 1.5 | Cheap, improves every report at once, and guidance only gains value once it has been recorded for a few quarters |
| 3 | Split the Excel writer into per-sheet modules | 1.5 | Banks add several sheets; the file is already 3,434 lines |
| 4 | Bank and NBFC coverage | 7.5 | Largest coverage gap; rejected today with exit code 3 |
| 5 | Automated research inputs | 5 | Makes the bottom-up build the default, which coverage mode needs |
| 6 | Coverage mode, data resilience and guidance scoring | 6 | Only useful once most tickers run unattended; retries built with the batch runner |
| 7 | Valuation depth | 7.5 | Refinement; highest value once coverage is wide |
| | **Total** | **33** | |

**How to read the estimates.** A session is one focused working block of the kind the repo's own v2 plan used (24 tasks in 14 sessions). The figures are my judgement from reading the code, not measurements. Treat each as plus or minus 30%, and the research-heavy steps (5 and 7) as the least certain.

**State of the repo today.** 410 of 411 tests pass on Python 3.11, with 3 skipped. The suite takes about 7 minutes. There is no CI. The engine makes no LLM calls, and this roadmap keeps it that way.

**Change log**

| Version | Change | Effect on sessions |
|---|---|---|
| 2 | Hermes server moved ahead of the Excel split and banks | None |
| 2 | Advances check done; bank step gains an optional sourced "bank build" block | Banks 6 to 6.5 |
| 2 | Data resilience merged into coverage mode | Step 8 removed; coverage 3.5 to 4.5 |
| 2 | Capital goods and defence template replaces telecom | Valuation depth 7 to 7.5 |
| 3 | Quality and governance flags, pledge input and guidance record added as step 2b | Plus 1.5 |
| 3 | Guidance scoring added to step 6 | Coverage 4.5 to 6 |
| 4 | CI installs LibreOffice and fails when no recalculation engine is present; insurers and financial holding companies rejected | Foundation 1 to 1.5 |
| 4 | Draft and render run as jobs with a status tool | Hermes 2 to 2.5 |
| 4 | Standalone base plus subsidiaries at market value for bank groups; classification by industry and Deposits row; bank scenarios defined | Banks 6.5 to 7.5 |


## Step 1. Foundation (1.5 sessions)

**Status, 4 December 2026:** in review as [pull request 3](https://github.com/siddheshumrigar-tech/equity-research-agent/pull/3). Done: insurer and holding-company rejection, the required recalculation engine setting, the contents-page test, dependency bounds, the Python version check, and a fix for Screener's new two-level classification path (found during the work). Outstanding: the CI workflow file is written but must be added to the branch by hand, because the GitHub integration cannot write workflow files. The first CI run will be the first test with LibreOffice and with Python 3.10 and 3.12.



Small fixes that make every later step safer.

| Task | Detail |
|---|---|
| CI | GitHub Actions running the suite on Python 3.10, 3.11 and 3.12 for every push and pull request. The repo has none today. |
| CI must run the Excel checks | `tests/conftest.py` skips the parity fixtures when neither LibreOffice nor the `formulas` package is present, and seven more tests skip the same way. CI installs LibreOffice and sets a variable that turns "no recalculation engine" into a failure. CI also fails if the count of skipped tests is above the expected number. These parity tests are the only guard that step 3 changes no numbers. |
| Insurers and holding companies | **Bug found 4 December 2026.** `is_bank_layout` does not catch insurers or financial holding companies, so they are not rejected. A draft run returned status ok for HDFCLIFE (BUY, target 3,034 against a price of 576) and BAJAJFINSV (BUY, target 12,062 against 1,779). Reject Screener's "Insurance" sector and "Holding Company" industry with exit code 3, with a test for each. |
| Failing test | `test_contents_page_lists_sections_with_pages` reads page numbers as 31, 42, 43 instead of 3, 4, 4. This looks like the PDF text extractor joining a page number to the next line, so it is probably the test and not the report. I have not confirmed that. |
| Dependency pins | `requirements.txt` has only lower bounds. Add upper bounds or a lock file, since the test above is likely a library-version difference. |
| Python version | The README says 3.10+, but a 3.9 install fails only at import time inside reportlab. Fail early with a clear message. |

Running parity through LibreOffice adds about 10 seconds per workbook, so the CI run will be longer than the 7 minutes measured here with the `formulas` package.

**Done when:** the suite is green in CI on all three Python versions with no unexpected skips, and HDFCLIFE and BAJAJFINSV exit with code 3.


## Step 2. Hermes tool server and packaging (2.5 sessions)

Today a host agent has to shell out to the CLI and read files from `output/`. A tool server lets your cloud Hermes agent call the engine directly. The tools do not depend on the company type, so adding banks later does not change the server.

| Task | Sessions | Detail |
|---|---|---|
| Tool server | 2 | An MCP server over HTTP with six tools (below). The exit codes map to structured errors. Add it to the Dockerfile. |
| Packaging | 0.5 | `pyproject.toml`, an `equity-agent` console command and a version number. Retire `legacy/generate_equity_report_v4.py` (3,774 lines) and fold `memory/memory_manager.py` into `history.py`, since both log runs. |

**Tools**

| Tool | Returns |
|---|---|
| Start draft | A job id, at once |
| Start render | A job id, at once |
| Job status | Queued, running, done or failed, with the exit code and error |
| Get research pack | The pack for a finished draft |
| Validate narrative and analyst inputs | Errors and lint, without rendering |
| Get summary and files | The summary and file links for a finished job |

**Why jobs.** A draft makes about one Screener request a second, plus one for each peer page, so it can run for minutes, and many MCP clients give up on a tool call sooner than that. A render is slow too: the LibreOffice pass alone is about 10 seconds, before the PDF. Both therefore start a job and return an id.

**Job rules**

* One job per ticker at a time. Draft and render both write to `output/` and the cache, so two at once would corrupt each other.
* Job state is written to disk, so a server restart does not lose a finished result.
* Starting a draft for a ticker with a fresh finished draft returns the existing job unless a refresh is asked for.

The validate-only tool stays the most useful addition. It lets the host agent fix narrative errors in a loop without waiting for a full render.

**Protection (agreed)**

* Bearer token, HTTPS only, and tools read and write only inside `output/`.
* The ticker is checked against a strict symbol pattern, because it becomes part of a file path and a URL.
* The narrative and analyst inputs are passed as content, not as file paths, so a caller cannot point the server at another file.
* A rate limit per token. An open endpoint could get the server's address blocked by Screener.

**Done when:** Hermes completes a two-step report through the server without touching the file system, and a draft that takes longer than the client's tool timeout still finishes and can be collected.


## Step 2b. Quality flags and guidance record (1.5 sessions)

Three additions that reuse what the repo already has: the `Flag` class in `checks.py`, the `flags_to_answer` list in the research pack, and the history files in `output/history/`.

| Task | Sessions | Detail |
|---|---|---|
| Earnings-quality and governance flags | 1 | New flags with titles, thresholds in `config/market.json`, a row each on the Excel Checks sheet, and tests. |
| Guidance record | 0.5 | A sourced `guidance` block in the analyst inputs, stored with each final render. Scoring comes in step 6. |

**Flags to start with**

| Flag | Rule (thresholds are starting points) | Data |
|---|---|---|
| Weak cash conversion | CFO / EBITDA below 60% in 3 of the last 5 years | Already parsed |
| Receivables stretching | Receivable days up more than 20% over 2 years while revenue growth slows | Already parsed |
| Promoter stake falling | Down in 3 or more consecutive quarters, or by more than 2 points in a year | Already parsed: Screener gives 12 quarters by holder class |
| Other income dependence | Other income above 25% of profit before tax for 2 years | Already parsed |
| Promoter pledge | Pledged share of promoter holding above a set level, or rising | Not on Screener (below) |

**Three design points**

* **Severity.** Every HIGH flag forces a written answer. If all five are HIGH on first trigger, many companies will carry two or three and the answers will turn into boilerplate. I would make a flag HIGH only when it is persistent or severe, and MEDIUM otherwise.
* **A separate category.** Today's flags question the model (terminal value share, bear above price). These question the company. The summary and the PDF should list them separately so a reader can tell the two apart.
* **Benign causes.** A falling promoter stake can be an offer for sale to meet the minimum public float, or dilution from a share issue. The flag message should say this, so the host agent checks the cause before answering.

These flags are for non-financial companies. Cash conversion and receivable days mean little for a lender. The bank equivalents (rising gross NPA, falling coverage) belong in step 4.

**Pledge data (checked 4 December 2026).** The public Screener page has no pledge figure. I searched the pages for VEDL, ADANIPORTS, JSWSTEEL and TCS and found the word nowhere. I did not confirm the current pledge level of those four, but the page has no field for it. Pledge therefore becomes a sourced host-agent input: value, date and source, with the flag raised only when it is supplied. The exchange shareholding-pattern filing carries the figure, so step 5 could fill it automatically if the document fetcher can reach those filings.

**Guidance record: why now.** A guidance tracker is only useful once there are a few quarters of recorded guidance to score. Recording is cheap, so it starts here. Each entry holds the metric, the period, a value or range, the date given and the source. An analyst driver override that rests on guidance should point to its guidance entry, so the same statement is not typed twice.

**Done when:** the five fixture tickers run with the new flags, each flag has a test for firing and not firing, and a final render stores a guidance entry in the history file.


## Step 3. Split the Excel writer (1.5 sessions)

`equity_agent/excel_writer.py` is 3,434 lines with 61 top-level functions. Bank coverage will add new statement, driver and valuation sheets. Splitting first keeps that work reviewable.

* Move each sheet to its own module under `equity_agent/excel/`, following the pattern already used for `equity_agent/report/sections/`.
* Keep `write_model(...)` as the single entry point so nothing outside changes.
* No number may change. The existing parity tests and `tests/fixtures/v2_snapshot.json` are the guard.

**Done when:** the suite passes unchanged and no module is over about 600 lines.


## Step 4. Bank and NBFC coverage (7.5 sessions)

Banks and NBFCs are rejected today by `is_bank_layout` in `screener_client.py`. They need a separate model because the statements and the valuation method differ.

**Data checks (4 December 2026, live Screener)**

| Item | Finding |
|---|---|
| Advances | Not usable. A "Loans n Advances" line exists in the Other Assets schedule, but it is near zero in all 12 annual years and holds the loan book only in the latest half-year column. In annual years the loans sit inside "Other asset items". Consolidated and standalone behave the same (HDFCBANK, SBIN, BAJFINANCE). |
| Provisions | Not split. The expense schedule has only "Employee Cost" and "Other Expenses", so credit cost and cost to income cannot be separated. |
| Available | Interest earned, interest expended, total expenses, other income, tax, net profit, EPS, equity, reserves, deposits, borrowing, investments, total assets, and gross and net NPA percentages by quarter. |
| Classification | Neither signal works alone (table below). |

**Bank or NBFC: classification**

| Company | Screener industry | Deposits row |
|---|---|---|
| HDFCBANK | Banks, Private Sector Bank | Yes |
| AUBANK | Banks, Other Bank | Standalone yes, consolidated **no** |
| UJJIVANSFB | Standalone: Banks, Other Bank. Consolidated: **empty** | Yes |
| LICHSGFIN | Finance, Housing Finance Company | No |
| BAJFINANCE, MUTHOOTFIN | Finance, NBFC | No |
| PFC | Finance, Financial Institution | No |

The rule: Screener's sector "Banks" means bank weights; sector "Finance" with a lender industry means NBFC weights. When the industry is empty, read the other view (standalone or consolidated), then fall back to the Deposits row. When the two signals disagree, the run records a warning. Small finance banks take bank weights and housing finance companies take NBFC weights. Tests cover every row above.

**Two-layer design.** The valuation can be fully automatic, because residual income needs only book value, ROE, payout and cost of equity. The forecast cannot be loan-driven from Screener alone.

* **Automatic core:** growth in total assets, net interest income as a share of average assets, other income, one combined expense ratio (operating costs and provisions together), tax and payout.
* **Optional sourced bank build** from the host agent: advances, provisions, cost to income, CASA, capital adequacy and slippages. When supplied it replaces the core drivers. Without it the report says so.

**Bull and bear cases**

| Driver | Without a bank build | With a bank build |
|---|---|---|
| Growth | Total asset growth, plus or minus | Loan growth, plus or minus |
| Spread | Net interest income / average assets, plus or minus | Net interest margin, plus or minus |
| Costs and credit | Combined expense ratio. It is the only place a credit cycle can show, so bear and bull use the company's own 10-year range (for example the 75th and 25th percentile), not a fixed offset | Credit cost and cost to income stressed separately |
| Valuation | Cost of equity plus or minus 1 point; price to book and P/E at their bear and bull values | Same |

The combined ratio understates a credit shock, because good years for operating costs can hide bad years for provisions. The report states this whenever the automatic core is used.

**Valuation weights (decided)**

| | Residual income | Price to book | P/E |
|---|---|---|---|
| Banks | 60% | 25% | 15% |
| NBFCs | 50% | 20% | 30% |

The price to book leg is the company's own five-year price to book with partial reversion, cross-checked against peers' price to book and ROE (decided). It is not the justified formula, which would repeat the residual income assumptions.

**Bank groups: standalone plus subsidiaries (decided)**

For banks with large subsidiaries (HDFC Bank, ICICI Bank, SBI, Kotak), the bank is valued on standalone figures and the subsidiaries are added at value, as a sum-of-the-parts. This reuses the sourced sum-of-the-parts block that already exists in the analyst inputs.

* **Detection:** automatic, when consolidated profit exceeds standalone profit by more than a set share. Screener has both views, so no list is needed. A group without a sourced sum-of-the-parts gets a HIGH flag and is valued on consolidated figures, the same pattern as `MULTI_SEGMENT_NO_SOTP`.
* **Inputs from the host agent, each sourced:** the stake in each subsidiary, a value for each unlisted subsidiary, and the holding-company discount.
* **Listed subsidiaries:** market value fetched at the valuation date and shown as an input cell in Excel.
* **Double counting:** the bank's standalone book value already holds its investment in the subsidiaries at cost. That cost must come out of the book value used for residual income and price to book, and subsidiary dividends out of standalone profit. This is the part most likely to go wrong and needs its own identity test.

| Task | Sessions | Detail |
|---|---|---|
| Parser, data model and classification | 1 | Read the bank layout into a `BankFinancials` model with the same validation rule: stop on missing or inconsistent data. Fixtures for a private bank, a public-sector bank, a small finance bank, a housing finance company and an NBFC. |
| Automatic core forecast and scenarios | 1 | The asset-based drivers and the bull and bear rules above, with FY1 anchored on reported quarters. |
| Bank build block | 1 | Schema, validation, sourcing rules and reconciliation for the host-agent inputs. |
| Valuation | 1 | Three methods, two weight sets, new credibility flags (for example ROE below cost of equity with a premium to book). |
| Bank groups | 1 | Detection, standalone base, subsidiary sum-of-the-parts, the double-counting adjustment and its test. |
| Excel | 1.5 | Bank statement, driver and valuation sheets as live formulas, dashboard cards, parity tests. |
| PDF, research pack, docs | 1 | Bank sections and charts, asset-quality exhibit from the quarterly NPA figures, tokens and schemas, AGENT.md and README. |

**Insurers and financial holding companies stay out of scope** (exit code 3, enforced from step 1).

**Done when:** one company of each of the five kinds runs through both steps with exit code 0 and MODEL CHECKS OK, with and without a bank build, and one bank group runs with a subsidiary sum-of-the-parts.


## Step 5. Automated research inputs (5 sessions)

The revenue build and sum-of-the-parts work only when the host agent hand-writes segment KPIs. Without them the report says "Revenue build not provided; top-down growth used". Multi-segment companies are a hard-coded list of five symbols in `config/market.json`.

The engine stays free of LLM calls. It extracts what is in structured form and hands the rest to the host agent with document and page references.

| Task | Sessions | Detail |
|---|---|---|
| Document fetcher | 1 | Collect links to annual reports, concall transcripts, investor presentations and exchange announcements, cache the files, and list them in the research pack. |
| Segment extraction | 2 | Read the segment table from quarterly results filings (revenue, results and assets by segment). Use it to detect multi-segment companies, replacing the config list, and to pre-fill segment revenue history. |
| Draft analyst inputs | 1 | Write a `<SYMBOL>_analyst_inputs.draft.json` with history filled and sourced and forecasts left blank. The host agent completes it. Nothing in a draft changes the model until it is confirmed. |
| Reconciliation checks | 0.5 | Two gaps noted in the handoff: historical KPIs are not reconciled with segment revenue growth, and base-year US$ revenue times USD/INR is not checked against rupee revenue. |
| Market input refresh | 0.5 | `config/market.json` is dated 11 November 2026 and typed by hand. Refresh the G-sec yield on each run and flag the Damodaran premium when a newer table exists. |

**Main risk:** the handoff notes that tcs.com and some exchange mirrors return 403 to scripted downloads. I have not tested which filing sources are reliably reachable, and segment extraction depends on that. I would spend the first half session on a spike before committing to the two-session estimate.

**Done when:** the five existing fixture tickers get a pre-filled draft whose base-year segments reconcile to reported revenue within 2%.


## Step 6. Coverage mode, data resilience and guidance scoring (6 sessions)

The tool runs one ticker at a time. Coverage mode turns it into something that maintains a list. Data resilience is built here, because retry and back-off are what let a long batch survive.

| Task | Sessions | Detail |
|---|---|---|
| Batch runner with resilience | 1.5 | `--tickers` and `--watchlist FILE`, resumable, with one result per ticker and a `coverage.json`. Retry and back-off for network failures, which today exit with code 5. One failed ticker does not stop the run. |
| Layout canary and clearer errors | 0.5 | A daily test against two live tickers, so a Screener layout change is found before a batch. Errors name the table and row that moved. |
| Coverage table | 1 | An Excel sheet and a one-page PDF ranking the list by expected return, with rating, target, flags and changes since the last report. |
| Results-day refresh | 1 | Detect a newly reported quarter, re-run, and produce a short "what changed" note from the estimate history already stored in `output/history/`. |
| Guidance scoring | 1.5 | When results arrive, score each recorded guidance entry (from step 2b) against the reported figure: met, beaten or missed, and by how much. Show a management track record in the PDF and the coverage table. |
| Track record | 0.5 | Compare past targets and ratings in the history files with what the share price did afterwards. |

**Limit on guidance scoring.** The engine can score only metrics it reports itself: revenue growth, margins, capex, tax rate. Guidance on volumes, store openings or order inflow can be scored only if the host agent supplies the actual figure with a source. The report should show such entries as "not scored" and not drop them.

**Limit on batches.** An unattended batch produces drafts. Final reports still need a narrative from the host agent, so coverage mode pairs with the Hermes server from step 2.

A second data source stays out of scope. It would break the rule that every historical figure is a reported Screener number or an exact sum of them.

**Done when:** a 50-ticker watchlist runs end to end, survives injected network failures, and produces the ranking table; and a recorded guidance entry is scored after a new quarter is loaded.


## Step 7. Valuation depth (7.5 sessions)

| Task | Sessions | Detail |
|---|---|---|
| Sector templates | 3.5 | Four new revenue-build templates on the existing `Template` framework (below). Each needs a fixture ticker and parity tests. |
| Known model gaps | 2 | From the handoff's open issues: cash flow between the balance-sheet date and the valuation date is in neither the DCF nor the bridge; growth capex is applied to acquired and price-driven growth; linked sum-of-the-parts ignores the WACC and terminal growth offsets in scenarios; the Scenarios sheet is a stored snapshot, not live. |
| Monte Carlo | 1 | Sample the drivers around the base path and report the distribution of the target and the probability of beating the share price. Python only, shown in Excel as a snapshot, because LibreOffice does not evaluate data tables reliably. |
| Consensus comparison | 1 | Show the model's estimates and target against the street. |

**Templates, in build order**

| Template | Sessions | Build | Notes |
|---|---|---|---|
| Pharma | 0.75 | Revenue by geography; US price erosion and new launches | Widest list of names |
| Cement | 0.75 | Volume x realisation per tonne, less cost per tonne | Cleanest and most predictive |
| Capital goods and defence | 1 | Opening order book x execution rate, plus order inflow | The only stock-and-flow template: the order book must roll forward each year, so it is the heaviest. L&T is on the multi-segment list today and would stay there. Bharat Forge is closer to auto components and fits less well. |
| Metals | 1 | Volume x realisation, with a sourced commodity price deck | Built last. Bull and bear should move the price deck, not growth by 3 points, or the scenarios will understate the range. |

Telecom is dropped: three names, and Indus Towers needs a different model.

**Uncertain item:** consensus data. I have not checked how well yfinance covers analyst estimates for NSE stocks. If coverage is thin, consensus becomes a sourced host-agent input and the task shrinks to half a session.


## Open questions and assumptions

**Assumptions I made**

* The engine stays free of LLM calls and the host-agent contract in AGENT.md does not break.
* The stable interfaces in the steering docs hold: CLI flags, exit codes, output file names and `write_pdf(path, res)`. Exit code 3 narrows to insurers and financial holding companies after step 4.
* Every new forecast or valuation item gets a live Excel formula and a parity test, as the repo's definition of done requires.

**Decided on 4 December 2026**

* Order: Foundation, Hermes server, quality flags and guidance record (2b), Excel split, banks, then automated inputs, coverage mode and valuation depth.
* Bank weights 40 / 30 / 30 and NBFC weights 40 / 25 / 35. Insurers out.
* Price to book leg: own five-year history with partial reversion, cross-checked against peers.
* Bank groups: standalone base plus subsidiaries at value as a sum-of-the-parts.
* Classification: Screener industry first, Deposits row as the cross-check.
* Templates: pharma, cement, capital goods and defence, metals. Telecom dropped.
* Hermes server: draft and render as jobs; bearer token, HTTPS only, confined to `output/`.
* CI installs LibreOffice and fails when no recalculation engine is present.

**Resolved / Verified (6–8 December 2026)**

* Quality-flag severities and thresholds implemented and calibrated in `config/market.json` (`checks.company`), with end-to-end CLI draft/render coverage for HIGH `company` flags (`PROMOTER_PLEDGE`) in PR #14.
* Bank group detection updated in PR #12 (`M1`) to compare attributable profit (`Profit for EPS`) at a `1.5%` threshold (`HDFCBANK` `+1.81%`, `SBIN` `+4.08%`, `BAJFINANCE` `+6.81%`, `ICICIBANK` `+8.10%` detected; `LICHSGFIN` `+0.16%` and `AUBANK` `-7.30%` not detected), with real sourced FY26 SOTPs for `HDFCBANK` and `SBIN` and automatic Screener market-cap resolution via `"symbol"`.
* GitHub write access, CI with LibreOffice + Python 3.10/3.11/3.12, CCIL/RBI G-sec yield refresh, yfinance NSE consensus coverage (documented in `step7-consensus-spike.md`), live lender & multi-type batch runs, and non-lender Capital Markets companies (`BSE`, `MCX`, `HDFCAMC`, `ANGELONE` — standard industrial layout, exit 0) are all verified.
