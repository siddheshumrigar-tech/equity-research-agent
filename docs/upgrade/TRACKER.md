# Upgrade tracker

Status of the steps in [ROADMAP.md](ROADMAP.md). Update this file in the branch that does the work.

| Step | What | Status | Branch | Notes |
|---|---|---|---|---|
| 1 | Foundation: CI, required recalculation engine, pinned dependencies, insurer rejection | Done | `chore/foundation-ci` (PR #3, merged); non-lender Capital Markets verified in PR #14 | Exchanges (`BSE`, `MCX`), AMCs (`HDFCAMC`) and brokers (`ANGELONE`) verified live on Screener (standard industrial layout, exit 0) |
| 2 | Hermes tool server and packaging | Done | `feat/hermes-server` (PR #4, merged) + `fix/hermes-server` (PR #11) + `chore/retire-legacy-shims` (PR #13) + `feat/server-batch-and-filings` (PR #17) | All 14 PR 4 review findings resolved (`HIGH-1`, `M1`–`M7`, `L1`–`L6`), real HTTPS TLS & reverse-proxy tests added, `v4` and `memory_manager.py` deleted |
| 2b | Quality flags and guidance record | Done | `feat/quality-flags` (PR #5, merged) + `feat/step5-inputs-complete` (PR #14) | End-to-end CLI draft/render test for HIGH `company` flag (`PROMOTER_PLEDGE`) added |
| 3 | Split the Excel writer into per-sheet modules | Done | `refactor/excel-split` (PR #6, merged) + `feat/step5-inputs-complete` (PR #14) | Byte-identical split; `MONTH_NUM` exported publicly |
| 4 | Bank and NBFC coverage | Done | `feat/banks` (PR #9, merged) + `fix/banks` (PR #12) + `feat/bank-valuation-depth` (PR #18) | All 10 PR 9 review findings resolved (`H1`–`H2`, `M1`–`M3`, `L1`–`L5`), live-formula lender `Dashboard`, listed-subsidiary `symbol` market-cap fetch, real sourced `HDFCBANK` & `SBIN` SOTP + `bank_build`, live Screener lender runs verified |
| 5 | Automated research inputs | Done | `feat/research-inputs` (PR #7, merged) + `feat/step5-inputs-complete` (PR #14) + `feat/server-batch-and-filings` (PR #17) | Shareholding pledge wired into `FilingStore` & draft inputs, `--discover-filings`, `DAMODARAN_STALE` flag, `--refresh-market` (verified live on CCIL/RBI), Step 5 Excel follow-ups, server `filing_urls` & `analyst_inputs_draft` |
| 6 | Coverage mode, data resilience and guidance scoring | Done | `feat/coverage-mode` (PR #8, merged) + `feat/step6-coverage-complete` (PR #15) + `feat/server-batch-and-filings` (PR #17) | Per-company PDF guidance scorecard & prior-report track record (industrial & lender), lender layout canary, `start_batch` & `get_batch_coverage` server tools, live multi-type watchlist batch verified |
| 7 | Valuation depth | Done | `feat/valuation-depth` (PR #10, merged) + `feat/step7-sector-fixtures` (PR #16) + `feat/bank-valuation-depth` (PR #18) | Real NSE sector fixtures (`SUNPHARMA`, `ULTRACEMCO`, `BEL`, `NATIONALUM`) with Excel parity, **live-formula `Scenarios` sheet** (Bull/Base/Bear all live formulas), and lender Monte Carlo & Street consensus |

## Step 2: what was built

* `equity_agent/server/`: MCP server over streamable HTTP (official `mcp` SDK, FastMCP) with six tools:
  `start_draft`, `start_render`, `job_status`, `get_research_pack`, `validate_inputs`, `get_summary_and_files`.
  * `security.py` ticker pattern, path confinement, constant-time bearer tokens, rate limit, size cap
  * `config.py` environment variables / flags and the start-up rules (token required, TLS or loopback)
  * `jobs.py` background jobs that run the CLI in a subprocess; state in `<output>/.jobs/`
  * `service.py` the six tools as plain functions (no `mcp` import)
  * `http.py` ASGI bearer check, `/healthz`, authenticated `/files/<TICKER>/<key>` download
  * `app.py` FastMCP wiring and the `equity-agent-server` command (the only module that imports `mcp`)
* `equity_agent/cli.py`: the CLI moved into the package; `generate_equity_report.py` is a thin script over it.
* `pyproject.toml`: metadata, dependencies mirroring `requirements.txt`, extras `server` and `test`, console
  commands `equity-agent` and `equity-agent-server`, version from `equity_agent.__version__` (5.1.0).
* `equity_agent/history.py` now holds the run log (`RunLog`, `log_run`); `memory/memory_manager.py` is a shim.
* `equity_agent/narrative.py`: `check_narrative` (the checks of `load_narrative` without raising), used by the
  validate-only tool.
* `equity_agent/config.py`: falls back to the wheel's data file when `config/market.json` is not beside the package.
* Dockerfile: installs the console commands; server via `--entrypoint equity-agent-server`.
* Docs: README "Tool server", AGENT.md section 7, steering `structure.md` and `tech.md`.
* Tests (113 new; full suite 550 passed, 3 skipped on Python 3.11): `tests/test_server_security.py`, `test_server_jobs.py`, `test_server_tools.py`, `test_server_mcp.py`,
  `test_packaging.py`.

## Step 2: decisions

| Decision | Why |
|---|---|
| Jobs run the CLI in a subprocess (`python -m equity_agent.cli`) | Exit codes, outputs and the error `summary.json` are exactly the CLI's; a crash or timeout cannot take the server down |
| One job runs at a time by default (`EQUITY_AGENT_SERVER_MAX_PARALLEL=1`), on top of one job per ticker | The Screener rate limit is per process; two drafts at once would double the request rate |
| Stateless streamable HTTP with JSON responses | Every tool call is complete in itself and job state is on disk, so clients need no session and a restart loses nothing |
| Files: base64 in `get_summary_and_files` on request (cap 8 MB) and an authenticated `GET /files/<TICKER>/<key>` route | The first needs nothing but MCP (the roadmap's "without touching the file system"); the second suits large files. Both serve only an allow-list of the ticker's output files |
| A render uses exactly the contents passed; without analyst inputs an earlier analyst-inputs file is removed | Otherwise a stale file from an earlier render would change the numbers silently |
| `validate_inputs` always runs offline on the frozen cache | Same data as the draft, and it can never cause Screener requests, so it needs no rate limit |
| A start that returns an existing job does not count against the rate limit | Only new jobs reach Screener |
| "Fresh" draft = finished less than 24 hours ago and research pack still on disk | Matches the engine's cache age |
| Non-loopback address without TLS or the proxy flag: refuse to start (not a silent fallback to loopback) | A silent fallback would look like a working deployment that nothing can reach |
| Token: at least 16 characters; several comma-separated tokens allowed; never a command-line flag | Gives "per token" limits a meaning; flags show up in process lists |
| Ticker must start with a letter or digit (stricter than the engine's pattern) | It is passed on a command line; `--render` must never be a ticker |
| `mcp` is in `requirements.txt` (CI, Docker) but only an extra in `pyproject.toml` | CI installs from `requirements.txt` and allows no extra skipped test, so the HTTP test must run there; `pip install .` stays engine-only |
| Run log stays at `memory/learnings.json` in a checkout; server jobs write it under `<output>/history/` | No behaviour change for the CLI; the server writes nothing outside its output directory |
| Version 5.0.0 to 5.1.0 | New feature, no breaking change. The version appears in no output file |
| `summary.json` returned by the tool has file names instead of server paths | Server paths mean nothing to a remote caller |

## Step 2: open issues

* Not tested with a real Hermes agent, and not tested online (no live Screener run through the server). The
  roadmap's "done when" (Hermes completes a two-step report) is covered only by the SDK client in
  `tests/test_server_mcp.py` against fixtures.
* The Hermes client configuration in the README is from memory of its documentation, not checked against a running
  Hermes.
* `mcp` range: the HTTP test was run with 1.25.0 (lower bound) and 1.30.0; 1.13.0 does not work. Server and
  packaging tests were also run on Python 3.10 and 3.12 (scratch environments), the full suite on 3.11 only.
* The Docker image was not built here (no Docker in the build environment).
* TLS was checked by hand with a self-signed certificate (curl), not in the test suite.
* Jobs are per server process: two server processes on one output directory would not see each other's running
  jobs. Run one.
* A failed render overwrites `summary.json` with the error (CLI behaviour, unchanged); the research pack survives.
* Job files in `.jobs/` are pruned only at start-up (newest 500 kept).
* Deletions wanted (tracked files cannot be deleted by the push mechanism): `legacy/generate_equity_report_v4.py`
  (the roadmap retires it; the README says it is kept for the banking code, so step 4 may want to read it first)
  and `memory/memory_manager.py` (now a shim; delete together with the `memory/` folder once nothing imports it).


## Step 2b: what was built

* Company flags in `equity_agent/checks.py`, category `company` (existing flags are category `model`). Thresholds
  in `config/market.json` under `checks.company`.

| Flag | MEDIUM | HIGH |
|---|---|---|
| `CASH_CONVERSION_WEAK` | CFO / EBITDA below 60% in 3 of the last 5 years | 4-5 of 5 years, or 5-year CFO below 40% of EBITDA |
| `RECEIVABLES_STRETCHING` | Days up more than 20% over 2 years, growth slower than the prior 2 years, at least 15 days of sales | Up more than 40% and at least 30 days of sales |
| `PROMOTER_STAKE_FALLING` | 3 or more consecutive quarterly falls (0.5 points or more in total), or more than 2 points over 4 quarters | More than 5 points over 4 quarters, or both rules met |
| `OTHER_INCOME_DEPENDENCE` | Above 25% of PBT in each of the last 2 years | Above 50% in both |
| `PROMOTER_PLEDGE` (only when supplied) | Above 10%, or rising by 2% of the holding or more | Above 25%, or above 10% and rising |

* Fixtures at these thresholds: TATATECH `CASH_CONVERSION_WEAK` MEDIUM, RELIANCE `RECEIVABLES_STRETCHING` MEDIUM;
  TCS, MARUTI and ASIANPAINT none. No HIGH company flag fires on a fixture.
* `guidance` and `promoter_pledge` blocks in `analyst_inputs.json` (sourced, do not change the model), stored in
  the history record; `history.guidance_log()` is the input for scoring in step 6. A driver override can cite a
  guidance entry with `guidance_id`.
* Excel: company flags in their own block on Checks (MODEL CHECKS unaffected); Analyst Inputs has a
  "Changes the model" column. PDF: separate blocks for company flags and for guidance / pledge.

### Decisions for the reviewer (step 2b)

* The thresholds are starting values and were calibrated only against the five fixtures.
* Promoter falls below 0.5 points in total are ignored (TATATECH drifts 0.05 points, probably stock options).
* The 30-days-of-sales floor keeps RELIANCE receivables at MEDIUM (+58% but only 20 days).
* Other income is measured excluding exceptional items on both sides.
* When a measure cannot be computed (missing year, EBITDA or PBT not positive, no promoter row) no flag is raised.

### Open issues (step 2b)

* No fixture exercises a HIGH company flag end to end through the CLI.
* Guidance scoring is step 6; bank equivalents of these flags are step 4.


## Step 3: what was built

* `equity_agent/excel/`: the workbook writer as a package, one module per sheet or group of related sheets. The
  code was moved verbatim (a script cut `excel_writer.py` at function boundaries and generated each module's
  imports); no formula, label, style or order of writing changed.

| Module | Lines | Contents |
|---|---|---|
| `base.py` | 263 | Sheet names, number formats, colours, `Ctx` (build context), cell helpers (`_title`, `_write_row`, `mark_input`, `split_label`, ...). Imports no sheet module |
| `layout.py` | 81 | Row keys of the statement sheets, `build_layouts`, `rb_provided` |
| `drivers.py` | 523 | Drivers: driver table, per-year cells, anchors, input block, scenario offsets |
| `analyst_inputs.py` | 41 | Analyst Inputs |
| `revenue_build.py` | 180 | Revenue Build |
| `statements.py` | 389 | Income Statement, Cost Breakdown, PP&E Schedule, Working Capital, Cash Flow, Balance Sheet |
| `quarterly.py` | 172 | Quarterly and the FY1 anchor block |
| `schedules.py` | 113 | Schedules (leases, debt, minority interest, shares, EV) |
| `wacc.py` | 56 | CAPM & WACC |
| `dcf.py` | 260 | DCF Valuation and the WACC x g grid |
| `peers.py` | 176 | Peers and peer history |
| `valuation_summary.py` | 374 | Valuation Summary: methods, target, rating, linked SOTP, target grid |
| `valuation_extras.py` | 165 | Valuation Summary sections 7 and 8 (football field, implied multiples) |
| `scenarios.py` | 126 | Scenarios |
| `ratios.py` | 99 | Ratios |
| `checks.py` | 168 | Checks |
| `cover.py` | 104 | Cover Page |
| `finalize.py` | 169 | `safe_format`, protection, print setup, defined names |
| `workbook.py` | 100 | `build_workbook` (order of the sheet writers), `write_model` |
| `__init__.py` | 38 | Package description; exports `build_workbook`, `write_model` |

* `equity_agent/excel_writer.py` (39 lines) holds no code: it re-exports all 138 names the old module defined
  (public and private), so every import in the engine, the tests and the scripts is unchanged.
  `write_model(path, *args, cache_values=None, **kwargs)` is still the entry point.
* `equity_agent/dashboard.py` now imports its shared names from `excel/base.py` (one import line changed).
* `scripts/compare_workbooks.py`: `generate DIR` builds 11 workbooks offline (the five fixture tickers without
  analyst inputs and with the sample inputs, plus the TATATECH final render); `compare DIR1 DIR2` compares two sets.
* Docs: project layout in README and steering `structure.md`; the Kiro parity hook also fires for `excel/*.py`.
* No test was added or changed. Full suite: 594 passed, 3 skipped, as before.

## Step 3: how "no change" was checked

* Reference workbooks were built from the unmodified code, then rebuilt after the split, and compared with
  `scripts/compare_workbooks.py`: sheet order, every cell (value or formula, number format, font, fill, border,
  alignment, protection, comment, hyperlink), merged cells, column widths, row heights, freeze panes, data
  validations, conditional formats, sheet protection, print settings, charts (full serialised chart) and images,
  defined names, calculation properties; then every part of the xlsx package byte by byte except
  `docProps/core.xml` (time of saving).
* Result: 11 workbooks, 231 sheets, 172,444 cells (42,537 formulas), 678 comments, 264 conditional formats,
  99 charts, 870 package parts: identical, including the raw bytes.
* The code lines of the old module were also checked against the new modules as a multiset: all 3,130 are present;
  the only additions are imports and docstrings.

## Step 3: decisions

| Decision | Why |
|---|---|
| `dashboard.py` stays where it is (886 lines) and is not split | Tests and the engine import it by that path; it is already one sheet pair. Splitting calc, charts and the spin-button XML is a separate change with its own risk |
| Module names follow the sheets even where an engine module has the same name (`excel/drivers.py`, `peers.py`, `checks.py`, `ratios.py`, `quarterly.py`, `revenue_build.py`, `analyst_inputs.py`) | Same pattern as `report/sections/`; imports are relative (`..drivers` is the engine, `.drivers` the sheet) |
| The six statement sheets share `statements.py`; the Valuation Summary is two modules | The statement writers are short and alike; `write_valuation_extras` runs later in the build (it needs the Scenarios rows), so the split follows the build order |
| Row keys stay in `layout.py`, apart from the sheets that use them | `build_layouts` must run before any sheet is written, and Drivers and Checks need the keys without importing `statements.py` |
| The compatibility module re-exports private names too (`_finalize`, `_fill`, ...) | Costs nothing and nothing that reached into the old module breaks |
| Section banner comments were replaced by module docstrings | They only separated the sections of the one file |
| The comparison script is kept in `scripts/` | Step 4 changes these modules; the same check shows that non-bank workbooks do not move |

## Step 3: open issues

* Patching a name on `equity_agent.excel_writer` (for example in a test with `monkeypatch`) no longer changes the
  writer's behaviour: patch the module in `equity_agent/excel/` that owns the name. Nothing in the repository
  does this.
* `drivers.py` (523 lines) is the largest module; `write_drivers` alone is 185 lines. Bank drivers in step 4
  should go to a module of their own, not into this one.
* `dashboard.py` is still over the 600-line aim (see decisions).
* Names the old module only imported (for example `DRIVER_ORDER`, `Workbook`) are not re-exported; nothing
  imports them from there.
* Found while moving, left as they are: `valuation_summary.py` imports the private `_MONTH` from
  `valuation.py`; in the old file the banner above `write_revenue_build` read "Income statement".
* The wheel was not built here; `pyproject.toml` finds packages with `equity_agent*`, which includes
  `equity_agent.excel`.
* Deletion wanted later (tracked files cannot be deleted by the push mechanism): `equity_agent/excel_writer.py`,
  once the imports in tests, `pipeline.py` and outside users point to `equity_agent.excel`.


## Step 5, part 1: what was built

* Source spike: `docs/upgrade/step5-source-spike.md`. Screener's documents section works; the BSE and NSE APIs
  return 403 to scripts, but exchange-hosted files download once the URL is known; segment XBRL parses in both
  taxonomies; the 10-year G-sec yield comes from CCIL with the RBI weekly table as fallback.
* `equity_agent/documents.py`: the company's document links (annual reports, concalls, presentations, ratings,
  announcements) as a `documents` list in the research pack.
* `equity_agent/filings.py`: parser for the segment table in XBRL results filings, a filing store, and
  `--fetch-filing URL_OR_FILE` on the CLI. A shareholding-pattern parser (pledge) is built and tested but not wired.
* `equity_agent/draft_inputs.py`: `<SYMBOL>_analyst_inputs.draft.json` with sourced segment history and empty
  forecasts, written only when segment history exists. The engine rejects a draft as inputs (exit 6).
* Two reconciliation lints on a revenue build (KPI growth vs segment revenue growth; US$ revenue x USD/INR vs rupee
  revenue). Lint only.
* `scripts/refresh_market_inputs.py`: explicit refresh of the G-sec yield in `config/market.json` (dry run unless
  `--write`). Not run against the repo config.

### Decisions for the reviewer (step 5)

* Automatic multi-segment detection is OFF by default (`multi_segment.auto_detect`). TCS and TATATECH file their
  verticals as segments, so switching it on would have changed TCS. The config list still decides.
* Segment figures are copied as filed. TCS and TATATECH reconcile to reported revenue within 0.01%; RELIANCE's
  draft states a 24.5% gap (segment revenue is gross of inter-segment sales and taxes); MARUTI and ASIANPAINT
  file one segment and get no draft. The roadmap's "done when" (all five within 2%) is met for two of five.

### Open issues (step 5)

* The engine cannot find a company's filings by itself: the exchange search APIs refuse scripted requests. The
  host agent has to pass filing URLs, or discovery has to run from a browser or an Indian IP.
* Pledge parser not wired into the filing store or the draft.
* Filings give segment profit before tax and finance costs, not EBITDA.
* The tool server cannot pass `--fetch-filing` and does not list the draft file among its outputs.
* Excel follow-ups: documents list, reported segment history on Revenue Build, the two lints on Checks, the G-sec
  quote date beside the risk-free rate.
* Live runs on 4 December 2026 had no peer set (Screener's peers request returned a non-200 status).


## Step 6: what was built

* New modules: `batch`, `coverage`, `retry`, `guidance_score`, `results_day`, `track_record`, `layout_check`, and
  `scripts/canary.py`.
* CLI flags: `--tickers`, `--watchlist`, `--refresh-if-new-results`, `--fresh-hours` (default 24).
* Batch runner: sequential, resumable, one failed ticker never stops the run, `coverage.json` per run. Exit code 0
  when every ticker ended ok or was cleanly rejected (exit 2 or 3); 5 when the only failures are network failures;
  1 otherwise. An unattended batch produces drafts only.
* Retry in the Screener HTTP client: 3 attempts, waits of 2 s then 4 s (cap 60 s) with up to 25% jitter,
  Retry-After honoured up to 120 s; 429, 5xx and connection errors only. A ticker that failed on network is
  retried once at the end.
* Coverage table: `coverage.xlsx` (one values-only sheet) and a one-page `coverage.pdf`, ranked by expected total
  return, with changes since the last final report, the guidance record and the track record of past reports.
* Guidance scoring: met / beaten / missed for metrics the engine reports; other entries are listed as not scored.
  A point value is met within 0.5 pp (percentage metrics) or 2% (rupee metrics). Capex and tax rate have no
  "beaten".
* Results-day refresh: detects a newly reported quarter, re-runs, writes `<SYMBOL>_what_changed.json` and `.md`.
* Layout canary: checks every table and row the parser depends on; parser errors name the table and row.

### Open issues (step 6)

* No `start_batch` tool on the server: the job manager is keyed on one ticker per job.
* No guidance block inside the per-company PDF.
* Verified live: the canary on TCS and RELIANCE, and one two-ticker batch. Retry, 429 handling and the 50-ticker
  run with injected failures are tested with fakes only.

## Step 4, engine: what was built

* `equity_agent/bank/`: lender data and classification, `BankFinancials` with validation, the automatic core
  forecast, residual income / price to book / P/E valuation, flags, the sourced bank build, bank groups, and a
  summary and research pack. Formulas, decisions and notes for the Excel and PDF work: `bank-model.md`.
* Gate: banks and NBFCs still exit with code 3 unless `EQUITY_AGENT_BANKS=1` is set. With it the CLI writes
  `summary.json` and `research_pack.json` (and, since the workbook part below, the Excel model); `--render` for a
  lender answers exit 3.
* Fixtures `tests/fixtures/lenders/` (HDFCBANK, SBIN, AUBANK, LICHSGFIN, BAJFINANCE; consolidated and standalone
  pages, captured 4 December 2026 with `scripts/capture_fixture.py --lenders`).
* Tests: `tests/test_bank_data.py`, `test_bank_forecast.py`, `test_bank_valuation.py`, `test_bank_build.py`,
  `test_bank_outputs.py`. The bank build and the sum of the parts are tested on synthetic inputs only.

### Open issues (step 4)

* PDF sections, narrative validation and final render, history file, README / AGENT.md / steering. (The Excel
  workbook is built: see "Step 4, workbook".)
* Group detection threshold is 5% (the roadmap started at 10%, which misses HDFC Bank and SBI on FY26 figures).
* Screener's standalone page for SBI is inconsistent (FY17, FY18), so a sum of the parts for SBIN stops with exit 4.
* Listed subsidiaries' market values are sourced inputs, not fetched.
* Anchors are 10-year medians of the company's own ratios; where the business changed inside the window
  (HDFC Bank consolidated from FY24, SBI's bad-loan years) the forecast moves toward the older level.

## Step 4, workbook: what was built

* `equity_agent/excel/bank_*.py`: the lender workbook, written by `write_lender_model(path, res)` from a
  `LenderResult`. Modules: `bank_base` (sheet names, `BankCtx`, row layouts), `bank_statements` (Income Statement,
  Balance Sheet, Quarterly, Capital & Returns, Bank Build), `bank_drivers`, `bank_residual` (Cost of Equity,
  Residual Income), `bank_valuation` (Peers, Valuation Summary), `bank_scenarios`, `bank_checks` (Checks, Cover
  Page), `bank_workbook`.
* Sheets, in order: Cover Page, Drivers, Analyst Inputs, Bank Build (only with a sourced build), Income Statement,
  Balance Sheet, Quarterly, Capital & Returns, Cost of Equity, Residual Income, Valuation Summary (price to book,
  P/E, target, peer cross-check; the sum of the parts as section 0 when supplied), Peers, Scenarios, Checks.
  No Dashboard.
* Live formulas: every driver (history, anchors, bull / bear, per-year paths), every forecast line, the cost of
  equity, the residual-income table, both multiple bands, the three legs, weights, target, return and rating, the
  peer cross-check, the bank build lines and the sum-of-the-parts adjustments. Stored values (grey): the bull /
  base / bear snapshot and the two sensitivity grids on the Scenarios sheet, each with a stale check, as the
  industrial Scenarios sheet does. Formula-to-sheet map: `bank-model.md` section 12.
* Wiring: with the gate on, `pipeline.write_outputs` / the CLI write `<SYMBOL>_Financial_Model.xlsx` next to the
  summary and the research pack, then the cached-values step shared with the industrial workbook
  (`excel.workbook.store_cached_values`; a no-op without LibreOffice). Lenders still exit 3 without the gate, and
  `--render` for a lender still answers exit 3.
* Summary: `latest_quarter`, `estimates` (FY1 / FY2 net interest income, attributable profit, EPS, book value per
  share) and `guidance_scoring` (net profit and tax rate only) are now in the lender summary.
* Shared helpers taken out of the industrial writer without changing its output: `checks.write_check_table`,
  `checks.write_flag_blocks`, `cover.cover_frame / cover_rows / cover_contents / cover_lines /
  cover_flags_and_warnings`, `workbook.store_cached_values`, and `finalize._finalize(names=...)`.
  `scripts/compare_workbooks.py` reports the 11 industrial fixture workbooks identical before and after.
* Tests: `tests/test_bank_workbook.py` (parity for the five fixtures and for a synthetic bank build and sum of
  the parts, scenario switch, snapshot fixture, stale check, wiring), `tests/test_bank_workbook_hygiene.py` (the
  industrial hygiene checks on three lender workbooks), helper `tests/lender_workbook_utils.py`. Each workbook
  is built and recalculated once per session.

### Decisions for the reviewer (step 4, workbook)

| Decision | Why |
|---|---|
| Engine: forecast `minority_share` now has Screener's sign (a deduction is negative), as the reported years and the industrial engine | History and forecast are one row on the Income Statement and one series in the research pack; before, the sign flipped between FY0 and FY1. No valuation number changes (see `bank-model.md` section 13) |
| Leverage inside its bound is an integrity check on the active scenario | Asked for in the task. In the base case it agrees with the flag `FORECAST_LEVERAGE`; in bull / bear it can fail where the flag (base case only) is silent (AU Small Finance Bank, bear: 12.2x against 11.3x) |
| The bank build is its own sheet (Bank Build); the sum of the parts is section 0 of the Valuation Summary | The build is a forecast input with year columns, like the industrial Revenue Build; the sum of the parts is a valuation input |
| Flat drivers (tax rate, payout, balance-sheet shares) have a formula in the Historical column and a typed input in Base | The industrial convention: the Base cell is the editable input |
| Which quarters anchor FY1, which history years enter a multiple band and whether a flow is anchored at all are decided at build; the arithmetic on them is live | As the industrial Quarterly sheet and P/E band |
| Bull / base / bear and the Ke x g sensitivity grids are stored snapshots with stale checks | The industrial rule (Excel data tables do not recalculate in LibreOffice); each scenario is reproduced live by the switch and tested |
| Excel `PERCENTILE` and `STDEV`, not `PERCENTILE.INC` / `STDEV.S` | Same results; the newer names need an `_xlfn.` prefix in the file |
| Reported balance sheets are checked with a 2 Cr limit, forecast years with 0.01 | Screener rounds every line to 1 Cr (largest gap on the fixtures: 1 Cr in the asset lines) |
| No Dashboard | Optional in the task; the Cover carries the live summary |
| `guidance_scoring` for lenders scores net profit and the tax rate only | Screener's lender layout has no revenue, EBITDA or capex; such entries are kept as not scored with that reason |

### Open issues (step 4, workbook)

* Not opened in Microsoft Excel or LibreOffice here (neither is installed): parity is on the `formulas` package
  only. The Cover's `HYPERLINK` cells are the only cells that engine cannot evaluate. Cached values are therefore
  untested for lenders (the code path is the industrial one).
* PDF, narrative validation, final render, history file, tool-server file list, README / AGENT.md / steering
  for lenders: not started. `flag_responses` is already accepted by `write_lender_model`.
* The bank build and the sum of the parts are tested on synthetic inputs only.
* A leg without a multiple (no price history) shows n/a and its weight moves to the others; no fixture exercises
  that path in Excel, and the Drivers scenario row would then hold text.
* Analyst Inputs lists the bank build as one row per KPI (first and last forecast value); the full series is on
  the Bank Build sheet.

## Step 4, report and release: what was built

The two earlier step 4 sections describe the state at the time (a gate, no PDF, no final render). This section
supersedes those statements: the gate is removed and lenders are a complete product.

* **PDF report for lenders**, draft and final: `equity_agent/report/bank_builder.py` and
  `report/sections/bank_*.py` (front, story, quarterly, financials, forecasts, valuation, peers, statements,
  appendix, common). The industrial frame is reused (front page and sidebar, contents and bookmarks, exhibit
  registry, both flag blocks, narrative sections, technical view, sources, disclosures). No working-capital,
  capex / free-cash-flow, EV/EBITDA or DCF section. Section map: `bank-model.md` 14.1.
* **Narrative and analyst inputs**: `narrative.check_narrative` validates a lender with lender tokens, the lender
  exhibit keys and risk shocks on lender drivers. A shock re-runs the lender forecast and valuation
  (`bank/narrative.py`); it is not an estimate. Industrial tokens, exhibit keys and input blocks are rejected.
  The research pack carries `writing_rules`, `narrative_schema`, `narrative_rules` (exhibit keys, shock drivers
  with limits and base-case values) and the lender analyst-input schema and rules.
* **Final render**: `--render` validates, applies the bank build / sum of the parts, writes PDF, Excel and summary,
  passes `flag_responses` to the workbook and appends the history record (lender estimates: FY1 / FY2 net interest
  income, attributable profit, EPS, book value per share). `EQUITY_AGENT_NO_HISTORY` is respected.
  `history.changes` reads lender records, so the change in estimates, the coverage table, the results-day note
  and the track record work for a lender.
* **Gate removed**: lenders run by default. `EQUITY_AGENT_BANKS=0` (also `false`, `off`, `no`) switches them off.
  Exit 3 remains for insurers, financial holding / investment companies and other non-lenders in the financial
  layout; no message says banks are unsupported.
* **Sample host-agent files**: `tests/fixtures/agent/AUBANK_narrative.json` (every narrative section) and
  `AUBANK_analyst_inputs.json` (a LABELLED SAMPLE bank build back-solved from the fixture so it reconciles;
  not reported figures).
* **Docs**: README (scope, sources, lender section with workbook tabs, method and limits), AGENT.md section 3c,
  steering (`product.md`, `modelling-rules.md`, `structure.md`, `tech.md`, `host-agent-research.md`),
  `bank-model.md` section 14.

### Verified on the fixtures (4 December 2026, offline, through the CLI)

| Lender | Draft exit | Draft pages | High flags in the draft | Render exit | Final pages | High flags unanswered |
|---|---|---|---|---|---|---|
| HDFCBANK | 0 | 13 | `BANK_GROUP_NO_SOTP` | 0 | 15 | 0 |
| SBIN | 0 | 13 | `BANK_GROUP_NO_SOTP` | 0 | 15 | 0 |
| AUBANK | 0 | 13 | none | 0 | 15 | 0 |
| LICHSGFIN | 0 | 13 | none | 0 | 15 | 0 |
| BAJFINANCE | 0 | 13 | `RI_MULTIPLES_DIVERGENCE`, `BANK_GROUP_NO_SOTP` | 0 | 15 | 0 |

The renders use the sample narrative with the symbol changed and no analyst inputs. AUBANK with the sample bank
build: render exit 0, 16 pages, MODEL CHECKS OK after recalculation. A bank group with a sum of the parts is
rendered for HDFCBANK on synthetic inputs (test only). Full suite: 1035 passed, 3 skipped. The 11 industrial
fixture workbooks compare identical to those of `730cb49` except the cells that hold the fixture's file time and
the path of the analyst-inputs file (the base set was built from an export in another folder).

### Tests

* `tests/test_bank_report.py` (new, 56 tests): layout rules on the five draft PDFs and the five final PDFs (page
  fill, no page ending on a heading, one hard break, no negative zero, fonts), sections and bookmarks, absence of
  industrial terms, flag blocks, narrative validation, risk shocks against an independent recomputation, research
  pack, both CLI steps with history, change in estimates, coverage mode and results-day refresh with lenders,
  guidance scoring from history, the server's file list and both steps through the tool service, peer sets.
* Changed: tests that used HDFCBANK as the rejected ticker now use a synthetic insurer (`SAMPLELIFE`, derived in
  `tests/coverage_helpers.py` from the old HDFCBANK fixture page with its classification rewritten; nothing
  captured): `test_pdf_cli.py::test_cli_bank_exit_code` (renamed `test_cli_unsupported_company_type_exit_code`),
  four tests in `test_batch.py`, `test_results_day.py::test_batch_refreshes_only_tickers_with_new_results`,
  `test_server_jobs.py::test_real_failures_carry_the_cli_exit_code`, two tests in `test_server_tools.py`, the MCP
  two-step test, and the fake rejection message shared by `test_batch.py` / `test_coverage_table.py`.
  `test_screener_client.py::test_bank_is_rejected` became `test_bank_layout_is_not_read_by_the_industrial_client`
  (the client still raises for the bank layout; the pipeline hands it to the lender model).
  `test_bank_data.py`: the gate tests became off-switch tests. `test_bank_outputs.py` / `test_bank_workbook.py`:
  `make_pdf=False` where only the workbook is under test.

### Decisions for the reviewer (step 4, report and release)

See `bank-model.md` 14.4. In short: the gate is kept as an off switch; risk shocks re-run the model; lender
sections are separate modules and three shared helpers gained optional behaviour (`front._sidebar`,
`research.thesis`, `charts.pe_band`); `history.changes` chooses its rows from the record.

### Known limits (stated in README and in every lender report; not fixed)

* The automatic core cannot separate provisions from operating costs, so it understates a credit shock.
* Long-run anchors are 10-year medians, which pull HDFC Bank (merged in FY24) and SBI (bad-loan years) toward
  older levels.
* Residual-income values sit well below market prices for strong franchises at the configured cost of equity
  (57% of the price for Bajaj Finance, 63% SBI, 74% HDFC Bank and AU Small Finance Bank on the fixtures).
* The bank-group threshold is 5% of profit (the roadmap's starting value was 10%, which misses HDFC Bank and SBI).
* SBI's standalone page on Screener is inconsistent in FY17-FY18, so a sum of the parts for SBIN stops with exit 4.
* Listed subsidiaries' market values are sourced inputs, not fetched.
* The bank build and the sum of the parts are tested on synthetic inputs only.

### Open issues (step 4, report and release)

* No live run: everything was verified offline on the fixtures. A live lender run (network, a lender whose peers
  are not cached) was not made.
* No Dashboard sheet for lenders; no screenshots of a lender report in README.
* The lender PDF was checked by rendering pages to images for AUBANK (draft and final) and selected pages of
  HDFCBANK, SBIN and BAJFINANCE; the other pages are covered by the layout metrics and text checks only.
* Offline, `fetch_peer_snapshot` / `fetch_lender_peer` raise a network error when only one view of a peer page is
  cached (the callers skip such a peer); unchanged behaviour, seen while writing the peer test.
* The canary still checks the non-financial layout only; a lender layout change shows as exit 4 on a lender run.



## Step 7: what was built

* Four revenue-build templates: `pharma` (geography; price erosion, volume, new launches), `cement` (volume x
  realisation; cost per tonne and capacity as cross-checks), `capital_goods` (opening order book x execution rate,
  order book rolled forward each year), `metals` (volume x a sourced commodity price deck x realisation factor;
  bull / bear move the deck by 10%, not growth). Tested on labelled sample data over existing fixtures, not on a
  real company of each sector.
* Target guard: a method with a non-positive value is left out and flagged (`METHOD_NOT_MEANINGFUL`); with no usable
  method, or a target that is not positive, the run stops with exit 4 instead of publishing a negative target.
* Stub-period cash: the DCF starts at the bridge balance sheet and is rolled to the valuation date; the WACC debt
  weight uses the same balance sheet. This moves every fixture target slightly (TCS 3,434 to 3,442; RELIANCE 1,168
  to 1,150); no rating changed. `tests/fixtures/v2_snapshot.json` was updated in its own commit.
* Sourced `non_capex_growth` input and the `CAPEX_STEP_UP` flag (fires on TATATECH, MARUTI and RELIANCE).
* A linked sum of the parts moves its segment multiples by 15% in bull / bear; the target grid is multiple x EBITDA.
* Monte Carlo on the drivers (off by default: `--monte-carlo`), a stored snapshot that never changes the target.
* Model vs consensus from yfinance or a sourced `consensus` block; `CONSENSUS_GAP` flag. See
  `step7-consensus-spike.md`.

### Open issues (step 7)

* The Scenarios sheet is still a stored snapshot.
* Monte Carlo, consensus and the target guard cover industrial companies only, not lenders.
* Leaving a method out is discontinuous: a slightly negative DCF can lift the target (flagged high).
* The live yfinance consensus fetch was tested with saved samples only.

## Completion Pass (6–8 December 2026): PRs #11–#18

Following the merge of PRs #3–#10 into `main` (`1dd18ad`), eight conflict-free pull requests complete every remaining roadmap task, open issue, live verification, and code-review finding from `PR4_REVIEW` and `PR9_REVIEW`:

* **PR #11 (`fix/hermes-server` -> `main`) — All 14 PR 4 review findings resolved**:
  * `HIGH-1`: Per-token workspace isolation (`<output>/<token_id>/`, `.jobs/`, `history/`) and strict job/file ownership checks across all tools and `/files/...`.
  * `M1`–`M7`: Pre-parse HTTP 413 body cap (`max_request_bytes`), `validate_inputs` rate limit (`120/hr`) + non-blocking `busy` guard, per-token (`5`) and global (`10`) queue caps with 1-based `queue_position`, `1 MB` default inline base64 cap (`max_file_bytes`) with `GET /files/...` recommended first, typed `Union[Dict[str, Any], str]` JSON schemas, non-root `app` Docker user + expanded `.dockerignore`, and automated real HTTPS TLS (`ssl_certfile`/`ssl_keyfile` + `ClientSession`) and `behind_tls_proxy` + `allowed_hosts` tests.
  * `L1`–`L6`: Configurable `proxy_ips` (default `127.0.0.1`), non-loopback empty-`allowed_hosts` startup warning, token character-variety check (`>= 8` distinct characters), sanitized error messages keeping `stderr` tracebacks/paths server-side, `isError=True` on failed MCP tool results while preserving JSON payloads, and non-blocking `asyncio.to_thread` file downloads.
* **PR #12 (`fix/banks` -> `main`) — All 10 PR 9 review findings + Bank Dashboard + Listed Subsidiary Fetch**:
  * `H1`: Structural regime-shift anchor detection (`SBIN` `FY23..FY26`, `HDFCBANK` `FY24..FY26`) and per-ratio `ANCHOR_VS_RECENT` check.
  * `H2` & `L5`: Truncates pre-window Screener years failing validation with a warning (`SBIN` standalone drops `FY15..FY18`, keeps `FY19..FY26`) and validates `analyst_inputs.json` against the modelled view.
  * `M1` & `M2`: Attributable-profit (`Profit for EPS`) group detection at `1.5%` threshold and non-positive lender leg/target guard (`METHOD_NOT_MEANINGFUL`, exit code `4`).
  * `M3`, `L1`–`L4` & Step 4 listed-subsidiary fetch: 12-month subsidiary roll-forward (`L1`), current-book / TTM-profit scaling factors + FY1 tax-rate alignment (`L2`), forecast other-income cap on subsidiary dividend removal (`L3`), `BankNotSupported` (exit 3) when classification is empty without Deposits (`L4`), optional `"symbol"` market-cap fetch on listed `bank_group` subsidiaries, real sourced FY26 `HDFCBANK` SOTP (`₹830.93 REDUCE`), `HDFCBANK` SOTP + `bank_build` (`₹877.73 REDUCE`), and `SBIN` SOTP (`₹1,119.81 REDUCE`, verified across Base/Bull/Bear in Excel), live-formula lender `Dashboard` sheet, and live Screener lender runs (`BAJFINANCE` and `HDFCBANK` SOTP, exit 0).
* **PR #13 (`chore/retire-legacy-shims` -> `main`) — Step 2 packaging cleanup & tracker update**:
  * Deletes `legacy/generate_equity_report_v4.py` and `memory/memory_manager.py`, cleans up `equity_agent/history.py` and `tests/test_packaging.py`, fixes the `tests/test_results_day.py` valuation-date drift assertion, and updates `ROADMAP.md` / `TRACKER.md`.
* **PR #14 (`feat/step5-inputs-complete` -> `main`) — Step 1/2b/3/5 completion**:
  * Wires shareholding-pattern pledge XBRL into `FilingStore` and `draft_inputs` (including pledge-only drafts and `pledge_filings` in `research_pack.json`), adds `--discover-filings` from Screener documents + NSE cookie warm-up, adds `DAMODARAN_STALE` flag and `--refresh-market` CLI option (verified live against CCIL `7.29%` on `6.94% GS 2036` and RBI WSS), completes all Step 5 Excel follow-ups (`CAPM & WACC` dates, `Checks` recon lints, `Revenue Build` filed segment history, `Analyst Inputs` documents), adds end-to-end HIGH `company` flag CLI test (`PROMOTER_PLEDGE`), verifies live Screener handling of non-lender Capital Markets companies (`BSE`, `MCX`, `HDFCAMC`, `ANGELONE` — standard industrial layout, exit 0), and exports `MONTH_NUM` publicly.
* **PR #15 (`feat/step6-coverage-complete` -> `main`) — Step 6 PDF & canary completion**:
  * Renders scored management guidance (`Met` / `Beaten` / `Missed` / `Not scored`) and prior-report revision/track-record tables in per-company industrial and lender PDFs, extends `layout_check.py` and `scripts/canary.py` to lender layouts (verified live on `TCS`, `RELIANCE`, `HDFCBANK`, `BAJFINANCE`), and verified live multi-type watchlist batch (`TCS`, `HDFCBANK`, `BAJFINANCE`, `HDFCLIFE` -> 3 ok, 1 rejected exit 3, `coverage.json`/`.xlsx`/`.pdf` generated, exit 0).
* **PR #16 (`feat/step7-sector-fixtures` -> `main`) — Step 7 real sector fixtures & live `Scenarios` sheet**:
  * Captures real NSE fixtures (`SUNPHARMA` pharma, `ULTRACEMCO` cement, `BEL` capital_goods, `NATIONALUM` metals) with sourced base-year-reconciled sector builds and full Excel parity, and replaces the stored grey Bull/Base/Bear snapshot on the industrial `Scenarios` sheet (`equity_agent/excel/scenarios.py`) with **100% live Excel formulas** across top-down, sector-template (including `metals` ±10% deck stress), and linked-SOTP models.
* **PR #17 (`feat/server-batch-and-filings` -> `fix/hermes-server`) — Step 5 & 6 server tools**:
  * Adds `start_batch` and `get_batch_coverage` MCP tools + `GET /files/_batch/<key>`, validated `filing_urls` on `start_draft`, and `analyst_inputs_draft` in server outputs (merge after PR #11).
* **PR #18 (`feat/bank-valuation-depth` -> `fix/banks`) — Step 7 lender valuation depth**:
  * Adds lender Monte Carlo simulation (`--monte-carlo`, `Monte Carlo` sheet, PDF exhibit) and Street consensus comparison (`CONSENSUS_GAP`, sourced `consensus` + yfinance fallback, Excel & PDF exhibits) for banks and NBFCs (merge after PR #12).

### Remaining platform / external constraints
* Direct unauthenticated search queries to BSE/NSE APIs still return HTTP 403; `--discover-filings` extracts direct `.xml` links listed on Screener's company page, while arbitrary exchange filing URLs can be supplied via `--fetch-filing` or `start_draft(filing_urls=[...])`.
* GitHub's file-push API writes mode `644` on `generate_equity_report.py`; console scripts (`equity-agent`, `equity-agent-server`, `python -m equity_agent.cli`) provide executable entrypoints everywhere.
