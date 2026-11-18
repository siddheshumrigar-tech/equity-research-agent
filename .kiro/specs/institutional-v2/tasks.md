# Tasks: institutional-grade research agent, v2

All tasks are complete. Each one ended with the full test suite green and a commit on `feature/institutional-v2`,
merged to `main` through PR #2 (`49762ad`, 17-Nov-2026).

## Phase 0: Baseline

- [x] 1. Create the branch, add TCS and RELIANCE offline fixtures and the v1 results snapshot (`d39a52d`, `6b1cb26`)
  - _Requirements: 7.3_

## Phase 1: Reported data

- [x] 2. Exact tax, minority share, attributable profit, exceptional items and adjusted PAT (`b8fe2ea`)
  - _Requirements: 1.1, 1.2, 1.3_
- [x] 3. One market snapshot for price, price date and 52-week range; consistent tokens (`970b2eb`)
  - _Requirements: 1.4, 1.5_

## Phase 2: Forecast engine

- [x] 4. FY1 anchored on reported quarters, Quarterly sheet, FY1E checks (`3cf5aaa`)
  - _Requirements: 2.1, 2.2_
- [x] 5. Growth and margin glide to long-run anchors; Drivers history, anchors and offsets as formulas (`5ae4d4a`)
  - _Requirements: 2.3, 5.1_
- [x] 6. Capex = maintenance + growth, depreciation cap, CWIP ratio, lease forecast, fade reinvestment (`3cfb4d0`)
  - _Requirements: 2.4, 2.5_
- [x] 7. Debt, minority and share-count schedules; one EV definition for the company and peers (`c1f7fae`)
  - _Requirements: 2.6_

## Phase 3: Valuation

- [x] 8. DCF from the valuation date with a FY1 stub and `YEARFRAC` periods (`7d346d3`)
  - _Requirements: 3.1_
- [x] 9. Partial P/E reversion, Tukey-trimmed peers with percentiles, multi-segment guard (`c124b65`)
  - _Requirements: 3.2, 3.3, 3.4_
- [x] 10. Full-stress scenarios, `BEAR_ABOVE_PRICE`, live target sensitivity grids, reverse DCF (`76628de`)
  - _Requirements: 3.5, 3.6_
- [x] 11. Flag titles and plurals, Checks sheet with master status on Cover and Dashboard, live Cover links (`d808f9e`)
  - _Requirements: 5.4_

## Phase 4: Revenue build

- [x] 12. Revenue-build framework, consumer template, generic fallback, Revenue Build sheet and PDF exhibit (`a2afbec`)
  - _Requirements: 4.1, 4.2, 4.3_
- [x] 13. IT services and autos templates, other-segment kind, headcount cross-check (`aedcffb`)
  - _Requirements: 4.1, 4.2_
- [x] 14. Multi-segment build with segment EBITDA and SOTP with stake-based minorities (`56316b2`)
  - _Requirements: 4.4_

## Phase 5: Excel presentation

- [x] 15. Workbook hygiene: one input style, protection, names, print setup, no negative zero, cached values (`73e2803`)
  - _Requirements: 5.2, 5.3, 5.4_
- [x] 16. Dashboard fixes: share box, cost-aware card colours, revenue + growth chart, E6 drives all charts (`c699c2d`)
  - _Requirements: 5.5_
- [x] 17. Valuation Summary football field and implied multiples; Ratios sheet (`4305f60`)
  - _Requirements: 5.4_

## Phase 6: PDF

- [x] 18. Layout without forced blank space and page-fill metrics (`2e82363`)
  - _Requirements: 6.2_
- [x] 19. Exhibit registry, new thesis chart keys, analyst-inputs table, one market-share exhibit (`13218c3`)
  - _Requirements: 6.1_
- [x] 20. Complete narrative frameworks, risk shocks, `RISK_IMPACT_EXCEEDS_BEAR`, review status (`729c6d8`)
  - _Requirements: 6.4, 6.5, 6.6_
- [x] 21. Chart and number formatting: step-based axes, rupee units, one FCF definition, no "-0.0" (`b284197`)
  - _Requirements: 5.3, 6.1_
- [x] 22. Contents page, PDF bookmarks, estimate history, change in estimates and target history (`8f1c6a4`)
  - _Requirements: 6.3_

## Phase 7: Research and release

- [x] 23. Refresh host-agent research for all 5 tickers from primary sources (`c623ae3`)
  - _Requirements: 4.2, 6.4_
- [x] 24. Full validation, before / after tables, README, AGENT.md, screenshots (`28919e3`, `66ab8d6`)
  - _Requirements: 7.1_

## Follow-up

- [x] 25. Up / down spin button for the Dashboard financial year (E6) (`c2f0131`, 18-Nov-2026)
  - _Requirements: 5.5_
- [x] 26. Avoid a backslash in an f-string in `report/common.py` for Python < 3.12 (`14da81b`, 18-Nov-2026)
  - _Requirements: 7.1_
