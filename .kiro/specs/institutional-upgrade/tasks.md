# Tasks: institutional-grade research report (v1)

All tasks are complete. They shipped in `19358d4` (12-Nov-2026) with follow-ups `67a1504`, `3f87493` and `0f36110`.

- [x] 1. Write the design spec and record a baseline with `scripts/baseline_report.py`
  - _Requirements: 1, 5_
- [x] 2. Fix modelling bugs: exit value at t = 5, minority share of profit, unadjusted prices and per-year share
  count in historical P/E, loans and advances as non-operating, year-1 working-capital glide, CWIP capitalised over
  2 years
  - _Requirements: 1_
- [x] 3. Wire credibility checks into `summary.json`, the PDF and the Excel cover
  - _Requirements: 2.1, 2.2, 2.3_
- [x] 4. Build the 3-stage DCF with fade years in Python and Excel
  - _Requirements: 1.1, 1.2, 6.1_
- [x] 5. Add Blume beta, the staleness flag, the 12-month target and total-return ratings
  - _Requirements: 1.3, 1.5, 1.6, 2.1_
- [x] 6. Add shareholding, technicals, price performance and the YTD vs FY1E check
  - _Requirements: 2.1, 5.2_
- [x] 7. Add peers and relative valuation with `Peers` and `Valuation Summary` sheets
  - _Requirements: 1.3, 6.1_
- [x] 8. Run full bull / base / bear scenarios and add the `Scenarios` sheet
  - _Requirements: 3.1, 3.2_
- [x] 9. Add `analyst_inputs.json` with sourced overrides and SOTP
  - _Requirements: 1.4, 4.4_
- [x] 10. Write the research pack and narrative schema and add `--render`
  - _Requirements: 4.1, 4.2, 4.3, 4.5, 4.6_
- [x] 11. Create the `equity_agent/report/` package and house style (brand colour with WCAG contrast)
  - _Requirements: 5.4_
- [x] 12. Build the front page (user checkpoint)
  - _Requirements: 5.1_
- [x] 13. Build the data-driven sections
  - _Requirements: 5.2, 5.3_
- [x] 14. Build the valuation, scenario and technical sections
  - _Requirements: 5.2, 3.2_
- [x] 15. Build the narrative sections
  - _Requirements: 5.2, 4.5_
- [x] 16. Write disclosures and docs and run the full validation on 5 tickers
  - _Requirements: 6.2, 6.3_
