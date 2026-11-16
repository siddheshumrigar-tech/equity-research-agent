# Handoff: equity research agent v2 (updated 16-Nov-2026)

Read this first in a new session, then the plan:
[2026-11-16-institutional-v2-plan.md](2026-11-16-institutional-v2-plan.md). It holds the audit findings with code
locations, the decisions agreed with the user, the success criteria and the full guidance for each task. Earlier work
(v1) is in [2026-11-11-institutional-upgrade-design.md](2026-11-11-institutional-upgrade-design.md) and the numbers in
[baseline.md](baseline.md).

## Current state

* Repository: `d:\Antigravity 2.0\Equity Research Agent\equity-research-agent`. The workspace root is the parent folder,
  so use absolute paths.
* v1 (16 tasks, 136 tests) is committed and pushed on `main`, HEAD `0f36110` ("fix: one ratio definition shared by the
  PDF and the Excel model"). The working tree was clean before this handoff and the plan file were written; those two
  files are the only uncommitted changes.
* v2 has not started. **Next: Session 1 (Tasks 1-3).** Task 1 creates `feature/institutional-v2` from `main` and makes
  its first commit with these two files.
* The user approved the plan and asked for every task to be done, taking the plan's recommended option at each
  decision. The aim is a report an institutional investment committee can use as decision support.

## Task tracker

Update this table after every task (status, commit hash, one line on what changed and the effect on the numbers).

| # | Task | Status | Commit | Notes |
|---|---|---|---|---|
| 1 | Branch, TCS and RELIANCE fixtures, results snapshot | not started | | |
| 2 | Exact tax, minority, attributable profit, exceptional and adjusted figures | not started | | |
| 3 | One market snapshot (price, date, 52-week range) and consistent tokens | not started | | |
| 4 | Quarterly sheet and FY1 anchored on reported quarters | not started | | |
| 5 | Driver paths to long-run anchors; Drivers history as formulas | not started | | |
| 6 | Capex = maintenance + growth, depreciation cap, CWIP ratio, fade reinvestment | not started | | |
| 7 | Lease, minority and share-count schedules; one EV definition | not started | | |
| 8 | DCF from the valuation date | not started | | |
| 9 | Partial P/E reversion, trimmed peers, multi-segment guard | not started | | |
| 10 | Full-stress scenarios, reverse DCF and target sensitivity in Excel | not started | | |
| 11 | Flag titles, Checks sheet, live Cover | not started | | |
| 12 | Revenue-build framework, consumer template, generic fallback | not started | | |
| 13 | IT services and autos templates | not started | | |
| 14 | Multi-segment template and sum-of-the-parts (RELIANCE) | not started | | |
| 15 | Excel formula integrity and workbook hygiene (incl. cached values) | not started | | |
| 16 | Dashboard fixes | not started | | |
| 17 | Valuation Summary football field and implied multiples; Ratios sheet | not started | | |
| 18 | PDF layout without forced blank space | not started | | |
| 19 | Exhibit registry, analyst-inputs table, market share | not started | | |
| 20 | Narrative completeness, computed risk impacts, lint, review status | not started | | |
| 21 | Chart and number formatting | not started | | |
| 22 | Contents, bookmarks, change in estimates, target history | not started | | |
| 23 | Refresh host-agent research for all 5 tickers | not started | | |
| 24 | Validation, before/after table, docs, release | not started | | |

## Session plan

Work is split into sessions to keep context (and credits) small. Each session does only its tasks, then commits,
updates the tracker, marks the session done here and stops. The next session is the first row not marked done.

| Session | Tasks | Size | Notes | Done |
|---|---|---|---|---|
| 1 | 1, 2, 3 | medium | Fixtures, exact tax / minority / EPS, one market snapshot | |
| 2 | 4, 5 | medium-large | Both reshape the forecast drivers (FY1 anchor, paths to anchors) | |
| 3 | 6, 7 | large | Reinvestment and schedules; balance sheet must still balance | |
| 4 | 8, 9 | medium | Valuation date, partial P/E reversion, trimmed peers | |
| 5 | 10, 11 | large | Ask the user about installing LibreOffice at the start (UAC prompt) | |
| 6 | 12 | large | Revenue-build framework alone | |
| 7 | 13, 14 | large | IT services, autos, multi-segment and SOTP | |
| 8 | 15 | medium-large | Workbook hygiene and cached values | |
| 9 | 16, 17 | medium | Show dashboard and Valuation Summary screenshots | |
| 10 | 18, 19 | medium | Show rendered PDF pages | |
| 11 | 20, 21 | medium-large | Show rendered PDF pages | |
| 12 | 22 | medium | Contents, bookmarks, change in estimates | |
| 13 | 23 | large (research) | If context runs short, split by ticker: TCS + TATATECH, MARUTI + ASIANPAINT, RELIANCE | |
| 14 | 24 | medium | Ask before merging or pushing | |

## Context budget rules (every session)

1. Read this file fully. From the plan, read only "Decisions agreed with the user", "Success criteria", the sections for
   this session's tasks and the matching lines in "Findings and code locations". Do not re-audit; verify only the code
   you change.
2. Find code with `grep_search` or `read_code` with a selector, then read line ranges. Never read a large file whole
   (`excel_writer.py`, `dashboard.py`, `valuation.py`, `report/charts.py` are long).
3. While working, run only the affected test files: `python -m pytest -q -x --tb=short tests/<file>.py`. Run the full
   suite once before each commit, detached, with output to a log; read only the summary line and failures.
4. Look at rendered PNG pages only in layout tasks, and only the pages that changed.
5. Keep chat replies short: no code listings, no long command output.
6. If a session runs long before its tasks are done, finish the current task, commit, update the tracker and stop.

## Working rules

1. One task at a time, in order. Write or adjust tests first, keep the full suite green, then commit with a short
   conventional message (`feat:`, `fix:`, `test:`, `docs:`) on `feature/institutional-v2`.
2. After each task, update the tracker above and add any open issue under "Open issues". This is what lets a new
   session resume after a context reset.
3. Keep the CLI, exit codes, output file names and `write_pdf(path, res)` signature. The engine makes no LLM calls.
4. Every new valuation or forecast item is a live Excel formula with an Excel-vs-Python parity test.
5. Layout work (Tasks 16-22): render pages to PNG and show them to the user.
6. Do not add features beyond the plan. When the plan leaves a choice open, take the option that is most defensible to
   an institutional reviewer and record it in the notes column.
7. Ask the user before: installing LibreOffice (Windows UAC prompt), merging or pushing, deleting anything not created
   by this work, or changing a decision listed in the plan.
8. Keep the SEBI disclaimers. The report must state whether a human analyst reviewed it.

## Practical notes

* **Shell:** PowerShell on Windows; use `;` between commands, not `&&`. `execute_pwsh` runs in a shared terminal; a new
  command can interrupt one still running, and output is often garbled. Start anything longer than a few seconds
  detached, then poll its output files:
  `Start-Process -FilePath python -ArgumentList '"<script>"','ARG' -WorkingDirectory '<repo>' -WindowStyle Hidden`.
  `control_pwsh_process` processes exit immediately here.
* **`read_file` may return a cached copy**; pass `offset: 0` with a different `limit` to force a fresh read.
* **Helper scripts in `output/checkpoint/` (temporary, gitignored):** `_render.py SYMS...` (drafts + PNGs + tests),
  `_final.py SYM [fixture]` (both CLI steps into `output/checkpoint/final/`, PNGs in `final/pages/<SYM>/`),
  `_final_all.py` (all 5 then the test suite into `final/_pytest.log`), `_t.py [pytest args]` (tests into `_t.log`),
  `_final_table.py`.
* **Excel parity:** recalculation uses the `formulas` package (`tests/recalc.py`); LibreOffice is not installed.
* **Fixtures:** `tests/fixtures/screener/<SYM>/` uses the runtime cache layout; `ScreenerClient(cache_dir=...,
  offline=True)`. Live cache for TCS, RELIANCE and all peers is in `cache/` (11-12 Nov 2026 data).
* **Host-agent files:** `output/agent/<SYM>_narrative.json` and `_analyst_inputs.json` (gitignored). The test fixture
  `tests/fixtures/agent/TATATECH_narrative.json` exercises every narrative section.
* **Outputs:** current results are in `output/checkpoint/final/`; files directly in `output/` are stale.
* `EQUITY_AGENT_NO_HISTORY` (set in `tests/conftest.py`) stops the CLI writing run history; Task 22 reuses it.
* Style references: `..\HUL_Equity_Research_Report_Page_01..25.png` and `..\Tesla Financial model copy-1.xlsx`.

## Open issues

* None yet.

## v1 summary (for the before/after table)

Decisions from v1 that still hold: the host agent writes `narrative.json` and `analyst_inputs.json`, every input
sourced and labelled; Indian broker front page with data sidebar, risk-reward box and bull / base / bear page; brand
colour darkened to WCAG 4.5:1 on white; ratings BUY / ADD / REDUCE / SELL on 12-month expected total return (BUY >= 15%,
ADD >= 5%, REDUCE >= -5%); target weights 50% DCF / 25% P/E / 25% EV/EBITDA; banks and NBFCs out of scope.

Final v1 calls (live data, 12-Nov-2026, with analyst inputs):

| Stock | CMP | DCF 12m | P/E value | EV/EBITDA value | Target | Upside | Rating | TV % EV | Flags |
|---|---|---|---|---|---|---|---|---|---|
| TCS | 2,472 | 2,598 | 4,275 | 2,957 | 3,107 | +25.7% | BUY | 54% | YTD_GROWTH_GAP |
| MARUTI | 13,185 | 11,773 | 23,829 | 21,231 | 17,151 | +30.1% | BUY | 54% | DRIVER_CLAMPED, YTD_GROWTH_GAP |
| TATATECH | 676 | 272 | 928 | 780 | 563 | -16.7% | SELL | 48% | DCF_RELATIVE_DIVERGENCE, YTD_GROWTH_GAP |
| RELIANCE | 1,335 | 418 | 1,690 | 648 | 794 | -40.5% | SELL | 61% | DCF_RELATIVE_DIVERGENCE, EXTREME_UPSIDE, YTD_GROWTH_GAP |
| ASIANPAINT | 2,550 | 502 | 3,387 | 1,823 | 1,553 | -39.1% | SELL | 45% | DCF_RELATIVE_DIVERGENCE |

Source: `output/checkpoint/final/_collect.txt`.
