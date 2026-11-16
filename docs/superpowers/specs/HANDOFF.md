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
  PDF and the Excel model").
* **Next: Session 8 (Task 15): Excel formula integrity and workbook hygiene, incl. cached values, on
  `feature/institutional-v2` (HEAD `56316b2` plus the tracker commit).**
* The user approved the plan and asked for every task to be done, taking the plan's recommended option at each
  decision. The aim is a report an institutional investment committee can use as decision support.

## Task tracker

Update this table after every task (status, commit hash, one line on what changed and the effect on the numbers).

| # | Task | Status | Commit | Notes |
|---|---|---|---|---|
| 1 | Branch, TCS and RELIANCE fixtures, results snapshot | done | `6b1cb26` | Branch off `0f36110` (plan commit `d39a52d`). Fixtures copied from `cache/` incl. RELIANCE `website.html` (brand colour). `tests/fixtures/baseline_snapshot.json` (offline, no analyst inputs): TCS 3,108 BUY, RELIANCE 794 SELL, TATATECH 501 SELL, ASIANPAINT 1,373 SELL. 146 tests. No git identity is configured; commits pass the repo's existing author with `git -c user.name=... -c user.email=...`. |
| 2 | Exact tax, minority, attributable profit, exceptional and adjusted figures | done | `b8fe2ea` | `net_profit` stays PAT (before minorities); new lines `minority_share` (Screener sign), `profit_attributable`, `exceptional_items_at`, `adjusted_pat`, forecast `eps` / `eps_adj`. EPS, P/E history and NTM EPS, dividends and reserves use attributable profit; forecast minority interest accrues the minority share (balance sheet still balances). Tax driver = (adj. PBT - adj. PAT) / adj. PBT. Missing "Minority share" alone is normal (no minorities), no warning. Offline effect: RELIANCE minorities 15.6% of PAT, P/E value 1,690 -> 1,443, target 794 -> 731; TCS 3,108 -> 3,100; others within 1%. 153 tests. |
| 3 | One market snapshot (price, date, 52-week range) and consistent tokens | done | `970b2eb` | `market_data.MarketSnapshot` on `RunResult.snapshot`; `apply_snapshot` re-prices `fin` (shares kept) so valuation, tables and Excel share one price. 52-week range: unadjusted yfinance daily highs / lows (new cache fields), else Screener High / Low, widened to contain the price; technicals take price, date and range from it. `PRICE_DATE_LAG` (MEDIUM, `checks.price_lag_days` = 3). Sidebar "Price date" row; Cover price date and 52-week rows; dashboard price label carries the date. WACC and Ke at 1 decimal in tokens and the WACC table; `roe` token was already the latest-FY ratio; `Valuation.pe_median` and summary `median_pe` removed; summary adds `price_date`, `price_source`, `high_52w`, `low_52w`. Fixture numbers unchanged (Screener price is the newer one); TCS 52-week now 3,350 / 1,976 everywhere (technical page showed 3,187 / 1,961). 162 tests. |
| 4 | Quarterly sheet and FY1 anchored on reported quarters | done | `3cf5aaa` | `quarterly.fy1_anchor` (needs >= 1 FY1 quarter, its year-earlier quarter and all 4 FY0 quarters); `Drivers.paths` (`DriverPath` start / scale / ref / years) and `Drivers.fy1`; override still wins. Choice: bull / bear offsets apply only to the unreported part of FY1 (growth x remaining-LY / FY0 revenue, margin x remaining / FY1E revenue). Reverse DCF drops the path (one flat rate). Excel "Quarterly" sheet after Income Statement: last 12 quarters, YoY / QoQ / margin, TTM, FY1 block; Drivers G7 / G9 link to it. HIGH `FY1E_BELOW_TTM`, `IMPLIED_REMAINING_DECLINE` (remaining-quarter YoY < 0 and > `ytd_gap_pp` below YTD); the TATATECH sample override (12%) raises both, so the narrative fixture answers them. PDF "FY27E: year to date + remaining quarters = full year" table. MARUTI financials fixture added (`fin_maruti`). Offline effect: YTD_GROWTH_GAP gone everywhere; TCS 3,100 -> 3,271 BUY, RELIANCE 731 -> 998, TATATECH 501 -> 606, ASIANPAINT 1,373 -> 1,581 (all SELL). 170 tests. |
| 5 | Driver paths to long-run anchors; Drivers history as formulas | done | `5ae4d4a` | `drivers.long_run_anchors` / `Drivers.anchors`; config `anchors` (company_years 10, peer_years 5, peer_iqr_k 1.5, growth_cap 0.20, margin_years 10, glide_to_year 5, method). For growth and margin, base / bull / bear = anchor +/- offset; `historical` stays the 3-yr figure; FY1 start = quarters, else the clamped 3-yr figure (`Driver.clamp_value`, scale 1; DRIVER_CLAMPED only then). Peers fetched before drivers; analyst terminal growth is the floor. Peer CAGR (`peers.revenue_cagr`) needs all 5 yearly growth rates; `peers.tukey_fences` (QUARTILE.INC) reusable in Task 9. Choice: an analyst input pins its year and the straight line resumes from it to the anchor. Other income driver now (other income - exceptional items) / revenue on the Income Statement lines (<= 1 Cr/yr vs Screener "Other income normal"). Drivers sheet: B = history formulas over statement rows, C = anchor cells for growth / margin, D / E = offset formulas (new scenario offset, capex multiple, glide-year and growth-cap inputs appended to the input block), G:K straight-line formulas, anchor block with peer table, Tukey fences and FY1 start / offset-share cells (link to Quarterly). PDF: drivers table shows every forecast year; forecasts-vs-history table adds the 10-year column and the anchors; scenario rows say "long run"; reverse-DCF notes compare with the forecast revenue CAGR (`model_engine.forecast_revenue_cagr`). Tokens: `growth_forecast` = forecast revenue CAGR, `margin_forecast` = forecast average margin; new `growth_fy1`, `margin_fy1`, `growth_long_run`, `margin_long_run`. Research pack drivers carry `base_per_year`. Offline effect (growth path / target): TCS 12.6% -> 10.6%, 3,271 -> 3,682 BUY (EXTREME_UPSIDE); RELIANCE 28.6% -> 15.6%, 998 -> 1,564 BUY (was SELL); TATATECH 31.0% -> 20.0% (cap; peers IKS / NETWEB / AFFLE at 39-73%), 606 -> 791 BUY (was SELL); ASIANPAINT 17.5% -> 10.7% (SIRCA trimmed), 1,581 -> 1,854 SELL. TV share now 58-67%. 180 tests. |
| 6 | Capex = maintenance + growth, depreciation cap, CWIP ratio, fade reinvestment | done | `3cfb4d0` | Decision 7 incl. the lease forecast (moved here from Task 7: the capex split needs it). `capex_pct` driver replaced by `sales_to_capital` (5-yr median revenue / (net block + CWIP - lease liabilities), bounds 0.5-20x), `capex_mult` (scenario x0.9 / x1.1), `cwip_ratio`, `retire_rate`, `lease_add_pct`, `lease_repay_rate`; config `reinvestment` block, `ronic_cap` 0.40, `cwip_years` removed. Capex = (non-lease dep x (1 + g) + max(0, delta revenue) / S2C) x multiple; lease dep proxy = lease principal repaid (Screener "Financial liabilities", new line `lease_repaid`); dep = MIN(rate x opening gross, opening net); retirements leave gross and acc. dep; CWIP = MIN(ratio x capex, opening + capex). New leases add to the block and lease liabilities (non-cash), principal repaid in CFF; FCFF and the year-5 reinvestment rate deduct new leases. Fade: reinvestment rate glides from year 5 to g / RONIC; RONIC rule capped (analyst RONIC not). `ROIC_CAPPED` (MEDIUM) when ROIC > `roic_cap` or the RONIC rule > `ronic_cap`. Excel: PP&E rebuilt (capex build, ratios), new "Schedules" sheet (leases) after Balance Sheet, CF lease row, DCF lease / reinvestment-rate rows, RONIC cap in summary and sensitivity; Scenarios capex = forecast average. PDF Exhibit 40 adds the reinvestment-rate row. Offline effect: TCS net block 31,343 -> 51,369 (was falling), FCFF FY31E 83,165 -> FY32F 89,961, RONIC 55.7% -> 40%, target 3,682 -> 3,594 BUY; RELIANCE 1,564 BUY -> 1,029 SELL (FY27 growth 28.6% at S2C 0.82 -> capex 4.6 lakh Cr, FCFF negative to FY32, TV 163%); TATATECH 791 BUY -> 712 ADD; ASIANPAINT 1,854 -> 1,843 SELL. 205 tests. |
| 7 | Lease, minority and share-count schedules; one EV definition | done | `c1f7fae` | Lease schedule came with Task 6. Minority roll-forward = opening + share of profit - dividends to minorities (choice: share x the group dividend payout; new line `minority_dividends`, financing outflow). Debt excl. leases held flat; Excel net-new-borrowing inputs (0) feed long-term borrowings and CFF. Shares = attributable profit / reported EPS (FY0) when within 5% of market cap / price, else market cap / price with a warning; market cap = shares x price (`fin.market_cap_reported` keeps Screener's), `fin.shares_basis`. `ratios.enterprise_value` = market cap + borrowings incl. leases + minority - cash - investments, on the latest reported balance sheet (`fin.latest_bs`, Sep 2026 half-year) for `current_ev`, the subject snapshot and peers (`Peer.bs_date`, `borrowings`, `cash`, `investments`, `minority_interest` from the peer's Other Liabilities schedule); exit multiple = current EV / TTM EBITDA. Excel "Schedules" adds debt, minority, share-count and current-EV blocks; Balance Sheet minority and long-term debt, Drivers shares / market cap and the DCF exit multiple link to it; CF row for minority dividends. Offline effect: shares TCS 362.45 -> 361.81 Cr, RELIANCE 1,354.17 -> 1,353.24, ASIANPAINT 96.21 -> 95.92; current EV now includes minority (RELIANCE +1.88 lakh Cr, EV/EBITDA 10.2x); targets TCS 3,600 BUY, RELIANCE 1,030 SELL, TATATECH 712 ADD, ASIANPAINT 1,848 SELL. 216 tests. |
| 8 | DCF from the valuation date | done | `7d346d3` | Stub s = `ntm_weight` (actual days / 365 to FY1 end); `DCFInputs.stub`, `year_fraction` [s, 1, ...]; periods = s / 2, then s + t - 1.5; PV = FCFF x share x DF; TV on the year-10 factor as before; exit cross-check discounted at s + 4. Bridge: `valuation.bridge_date` / `valuation_bridge` = latest reported balance sheet dated on or before the valuation date (Sep 2026 half-year), else the annual one (choice: no look-ahead, so a FY0-end date reproduces the old DCF exactly). WACC debt weight still on the annual balance sheet. Reverse DCF, WACC x g and growth x margin grids, scenarios use the same stub and bridge. Excel: Drivers inputs `vdate`, `fy1_end` (appended), NTM weight = `MIN(1, IF(vdate >= end, 0, YEARFRAC(vdate, end, 3)))`; DCF rows "share of year" and period formulas, summary valuation date / stub / bridge-date rows, bridge cells link to the Schedules current-EV block, sensitivity helper uses the period row. PDF DCF table adds the share-of-year row; bridge row names the balance-sheet date; appendix method text. Summary adds `fy1_share_after_valuation_date`, `bridge_balance_sheet`. Offline effect (16-Nov, s = 0.37): TCS 3,600 -> 3,685 BUY, RELIANCE 1,030 -> 1,109 SELL, TATATECH 712 -> 710 ADD, ASIANPAINT 1,848 -> 1,857 SELL. 222 tests. |
| 9 | Partial P/E reversion, trimmed peers, multi-segment guard | done | `c124b65` | New line `profit_for_pe` = Screener "Profit for PE" (attributable excl. exceptional; fallback attributable - exceptional AT), `fin.ttm["profit_for_pe"]`; IS row. P/E history on it (share count via `pe_share_count`). `valuation.current_pe` = market cap / TTM Profit for PE (TCS 16.4x = Screener's P/E), else FY0. `pe_band`: years > 2x median dropped, base = current + 50% x (median - current), bear / bull per Decision 2; `Valuation.pe_band`, `pe_median` / `pe_current` / `pe_base`; `pe_mean` / `pe_sd` now of the kept years; `pe_low` / `pe_high` = bear / bull multiple x NTM EPS. `PeerSet.trimmed` -> `PeerMultiple` (0-100x, balance sheet within `peer_bs_max_gap_months` 3 of the subject's, unknown dates kept, then Tukey 1.5 x IQR; median, q1, q3 of kept); bull / bear scenarios use q3 / q1 and the bull / bear P/E. Config `relative` and `multi_segment` (symbols RELIANCE, ITC, GRASIM, ADANIENT, LT; choice: config list, since Screener has no segment data). HIGH `MULTI_SEGMENT_NO_SOTP` when listed and no analyst SOTP; EV/EBITDA weight 0 unless `peers.analyst_selected`. Excel: Peers balance-sheet / aligned / valid / kept / status columns and a trim block (QUARTILE, which equals QUARTILE.INC: openpyxl writes QUARTILE.INC without the `_xlfn.` prefix and it evaluates to #NAME?), Valuation Summary P/E block as formulas (share count, kept row, medians, current, reversion, base / bear / bull, active-scenario CHOOSE), active-scenario peer multiple, guard cell zeroing the EV weight. PDF: peer table marks excluded peers (*) with reasons and the trimmed median; ratios-vs-peers EV/EBITDA uses the trimmed set; P/E chart shows median, now and target multiple; method table, football field (bear-bull P/E, 25th-75th peer), front page and appendix text. Tokens `median_pe`, `current_pe`, `target_pe`; summary / research pack add the P/E band, peer percentiles, excluded peers and the guard. Offline effect: TCS 3,685 -> 3,419 BUY (P/E 22.1x vs mean 27.7x; PERSISTENT trimmed), RELIANCE 1,109 -> 1,148 SELL (guard: DCF 2/3, P/E 1/3), TATATECH 710 ADD -> 678 REDUCE (NETWEB trimmed), ASIANPAINT 1,857 -> 1,698 SELL (53.3x vs 62.8x). 230 tests. |
| 10 | Full-stress scenarios, reverse DCF and target sensitivity in Excel | done | `76628de` | LibreOffice 26.8 was already installed (`tests/recalc.py` uses it when present, so earlier parity runs used it too); no install needed. Spike (`output/checkpoint/_dt_spike*.py`): LibreOffice evaluates xlsx data tables only one dependency level deep (2D tables, chained formulas and blank-input fallbacks return the base value), so per the plan the Scenarios sheet and the reverse-DCF grid are a "snapshot at build" with live stale checks (Scenarios "Scenario snapshot status", "Reverse-DCF snapshot status"); implied growth is a live interpolation on the 1 pp grid at the live price (within 0.2 pp of the Python bisection). Config `scenarios.wacc_offset` (-1 / +1 pp), `terminal_growth_offset` (+0.5 / -1 pp), `terminal_growth_rf_margin` 0.25 pp (choice: a higher g stays 0.25 pp below rf, never below base; every g <= scenario WACC - 1 pp; Ke for the 12-month roll unchanged). `valuation.scenario_rates`; the active scenario now drives WACC, g, P/E multiple and peer percentile in Python too (`Valuation.wacc_base`, `terminal_growth_base`; `ScenarioValue.wacc`, `terminal_growth`). Drivers "Scenario valuation inputs" block (WACC offset, g offset, rf margin, P/E base / bull / bear, peer median / p75 / p25, Active = CHOOSE($C$4,...)); CAPM & WACC rows 16-21 (base, offset, used); Valuation Summary P/E and EV/EBITDA used link to it. Valuation Summary section 6: target grids WACC x g and P/E x NTM EPS as live formulas (`target_grid_wacc_g`, `target_grid_pe_eps`, `PE_STEPS` +/-20%, `EPS_STEPS` +/-10%). HIGH `BEAR_ABOVE_PRICE`. PDF scenario table adds WACC and terminal growth rows; summary scenarios add both. Offline effect: base targets unchanged (TCS 3,419, RELIANCE 1,148, TATATECH 678, ASIANPAINT 1,698); bear / bull now TCS 2,271 / 4,700, RELIANCE 579 / 2,130, TATATECH 418 / 964, ASIANPAINT 1,074 / 2,515; no fixture raises BEAR_ABOVE_PRICE. 247 tests. |
| 11 | Flag titles, Checks sheet, live Cover | done | `d808f9e` | `checks.FLAG_TITLES` (all 16 codes), `flag_title`, `plural`; `Flag.title`, `to_dict` adds `title`; "(s)" gone from flag and quarterly messages; PDF flags block and front-page flag list use the titles. Excel "Checks" sheet after Scenarios: integrity checks (balance every year, CFO + CFI + CFF = net cash flow in reported years within 2 Cr (new Cash Flow `cash_check` row), forecast net block >= 0, WACC - g >= 1 pp, weights used sum to 1, bear <= base <= bull, scenario snapshot check, Quarterly FY0 four quarters vs annual within 1% when anchored, growth anchor between floor and cap, margin anchor <= 1 - COGS) and MODEL CHECKS master cell. Choice: only integrity checks set the master; TV share, the reverse-DCF snapshot and the model flags are listed as credibility items (flag rows show "answered" / "awaiting response" from `narrative.flag_responses`, passed to `write_model` as `flag_responses`), so the master is OK on every fixture while high flags stay visible. Balance-sheet cash is not reconciled with the cash flow: Screener's "Cash Equivalents" differs from the cash-flow cash (TCS -1,824 to +3,262 Cr a year). Cover is filled last: price, market cap, scenario, target, upside, return, rating, model checks and flag status are live links; contents list adds Quarterly, Schedules, Checks. Dashboard W1:X1 "Model checks" with green / red formatting. `recalc_asian` moved to `conftest.py`. No number changes. 257 tests. |
| 12 | Revenue-build framework, consumer template, generic fallback | done | `a2afbec` | `equity_agent/revenue_build.py`: `REGISTRY` of `Template` (key, sector / industry substrings, `KPI`s with units and ranges, `growth` (Python) and `excel_growth` (Excel expression on KPI cells), formula text); `consumer` and `generic` now, Tasks 13-14 add IT services, autos, multi-segment. `detect_template` from Screener sector / industry (ASIANPAINT "Consumer Durables / Paints" -> consumer; TCS, TATATECH, RELIANCE, MARUTI -> generic until Tasks 13-14); `revenue_build.template` overrides. Input `analyst_inputs.revenue_build.segments[].kpis.<kpi>` = {history, forecast, source}; structural validation in `validate_analyst_inputs` (template, KPI set, source per KPI, >= 3 history years, FYxx labels, ranges, generic takes no segments, conflict with a `sales_growth` override is an error); `build_revenue` checks history years are reported and include FY0, forecast covers every forecast year, base-year segments within 2% of reported revenue (exit 6 otherwise). Choices: the reconciling item keeps its base-year share of the segment total; the build becomes `sales_growth` overrides (`Override.kind = "build"`) for every year, so bull / bear add the full growth offset on top (as for analyst overrides, also in FY1); FY1 lint (> 3% vs `quarterly` FY1 estimate) is a warning and a PDF note, not a flag. Fallback: `FALLBACK_WARNING` in `res.warnings` / `summary.json` (`summary.revenue_build`), PDF note in Forecasts vs history, Excel note sheet. Research pack `revenue_build` (detected template, required KPIs, rules, all templates). Excel "Revenue Build" sheet after Cost Breakdown (segments, reconciliation, base-case growth, active-scenario revenue = prev x (1 + base growth + Drivers F - C)); Income Statement forecast revenue links to it; Drivers growth year cells link to its base growth (green); Checks adds the base-year gap; Cover contents. PDF exhibit "Revenue build by segment". AGENT.md documents the block. Sample `tests/fixtures/agent/ASIANPAINT_analyst_inputs.json` (labelled sample data): FY27-31 revenue growth 7.9-9.9%, FY1 8.1% below the quarter estimate (lint fires), target 1,698 -> 1,454 SELL with the sample inputs. No change to fixture numbers without inputs. 277 tests. |
| 13 | IT services and autos templates | done | `aedcffb` | Framework: a template's growth rule now sees this year's and last year's KPI values (base-year history in FY1) with company KPIs merged in; `KPI.project` / `excel_project` for history-only KPIs the build forecasts (US$ revenue); `Template.company_kpis` (input `revenue_build.company_kpis`); `CrossCheck` (lint, not a block); `UNIT_TEXT`. `it_services` (sector "Information Technology", industries software & consulting / IT enabled services: TCS, TATATECH): per segment `revenue_cr`, `usd_revenue_mn` (projected: last year x (1 + cc + cross-currency)), `cc_growth`; company `cross_currency`, `usdinr`, `headcount`, `revenue_per_employee_lakh`; growth = (US$ x USD/INR) / last year's - 1; cross-check headcount x revenue per employee / 100 vs build revenue, lint above 5% (forecast years). `autos` (industries passenger cars, 2/3 wheelers, CVs, tractors; components stay generic): `revenue_cr`, `units`, `revenue_per_unit_growth`; growth = units / last year's x (1 + RPU growth) - 1. Choice: any segment may be `"kind": "other"` (`revenue_cr` + sourced `revenue_growth`), so spares / services (about 8% of MARUTI) reconcile within 2%. Zero base-year divisor is an input error. Excel Revenue Build: Company KPIs block, projected US$ rows as formulas, cross-check rows; PDF exhibit adds company KPIs and cross-check rows; analyst-inputs table lists company KPIs; research pack lists company KPIs, cross-check and the other-segment kind. MARUTI fixture now complete (market, peers, assets copied from `cache/`, 11-12 Nov). Samples `tests/fixtures/agent/TCS_analyst_inputs.json` (BFSI / other verticals) and `MARUTI_analyst_inputs.json` (domestic, exports, spares), labelled sample data: TCS 3,419 -> 2,993 BUY, MARUTI 15,507 BUY -> 9,898 SELL with the sample inputs. No change without inputs (TCS / TATATECH / MARUTI fallback note now names their template). 289 tests. |
| 14 | Multi-segment template and sum-of-the-parts (RELIANCE) | done | `56316b2` | `multi_segment` template, detected from config `multi_segment.symbols` (`detect_template(..., multi_segment)`, `build_revenue(..., multi_segment=)`): per segment `revenue_cr`, `revenue_growth`, `ebitda_margin`; no "other" segments (`Template.allows_other`); `Template.margin_kpi`. Segment EBITDA = revenue x margin; eliminations = reported - segment EBITDA in FY0, held at that share of segment EBITDA (`RevenueBuild.elim_ratio`; lint above 5%, `EBITDA_LINT`); the build sets the EBITDA margin (`Override.kind = "build"`, bull / bear margin offset on top; an `ebitda_margin` override with it is an input error). SOTP on the build: every `sotp.segments[]` names a `build_segment` with sourced `multiple` and `stake` (structural checks in `analyst_inputs`; `revenue_build.link_sotp` checks each build segment is valued once, exit 6 otherwise; mixing with static entries is an error). `valuation.linked_sotp`: segment EV = NTM segment EBITDA x multiple, minority = (1 - stake) x EV, eliminations at the EBITDA-weighted average multiple (stake 1), net cash = cash + investments - borrowings once (no book minority). Choice: the active scenario and the bull / bear scenario values scale segment EBITDA by that scenario's NTM EBITDA / the build's (`Valuation.sotp_scale`), so the linked SOTP is the target in every scenario (static SOTP keeps the old blend scenarios). Excel: Revenue Build segment EBITDA rows and an EBITDA block (segments, reported, eliminations, base-case EBITDA and margin; Drivers margin cells link to it, green); Valuation Summary section 4 as formulas (scale, NTM EBITDA from the build, multiple / stake inputs, EV, minority, attributable EV, net cash, value per share); Scenarios target / return rows follow the target when linked. PDF: build exhibit adds segment EBITDA, eliminations, EBITDA and margin; method table shows multiple, NTM EBITDA, stake and attributable EV per segment. Summary `valuation.sotp_on_revenue_build`, `sotp_segments`. Identity test: all stakes 100% at one multiple = EV/EBITDA method + book minority / shares. Sample `tests/fixtures/agent/RELIANCE_analyst_inputs.json` (O2C, oil and gas, retail, digital; labelled sample data): RELIANCE 1,148 SELL -> 1,663 BUY (bear / bull 1,451 / 1,890), MULTI_SEGMENT_NO_SOTP answered by the SOTP. No change without inputs. 300 tests. |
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
| 1 | 1, 2, 3 | medium | Fixtures, exact tax / minority / EPS, one market snapshot | done |
| 2 | 4, 5 | medium-large | Both reshape the forecast drivers (FY1 anchor, paths to anchors) | done |
| 3 | 6, 7 | large | Reinvestment and schedules; balance sheet must still balance | done |
| 4 | 8, 9 | medium | Valuation date, partial P/E reversion, trimmed peers | done |
| 5 | 10, 11 | large | LibreOffice was already installed; no install needed | done |
| 6 | 12 | large | Revenue-build framework alone | done |
| 7 | 13, 14 | large | IT services, autos, multi-segment and SOTP | done |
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
* **Excel parity:** `tests/recalc.py` recalculates with LibreOffice 26.8 (installed at `C:\Program Files\LibreOffice`),
  else the `formulas` package. Each LibreOffice recalculation takes about 10 s. LibreOffice does not evaluate xlsx data
  tables reliably (Task 10 spike), so the workbook has none.
* **Fixtures:** `tests/fixtures/screener/<SYM>/` uses the runtime cache layout; `ScreenerClient(cache_dir=...,
  offline=True)`. Live cache for TCS, RELIANCE and all peers is in `cache/` (11-12 Nov 2026 data).
* **Host-agent files:** `output/agent/<SYM>_narrative.json` and `_analyst_inputs.json` (gitignored). The test fixture
  `tests/fixtures/agent/TATATECH_narrative.json` exercises every narrative section.
* **Outputs:** current results are in `output/checkpoint/final/`; files directly in `output/` are stale.
* `EQUITY_AGENT_NO_HISTORY` (set in `tests/conftest.py`) stops the CLI writing run history; Task 22 reuses it.
* Style references: `..\HUL_Equity_Research_Report_Page_01..25.png` and `..\Tesla Financial model copy-1.xlsx`.

## Open issues

* Fixture market caches (11-12 Nov) have no unadjusted daily close / high / low, so offline runs use Screener's High
  / Low and dividend-adjusted closes for technicals (with a warning). Online runs refresh any cache without
  `price_close_unadj`, including once under `--render`; Task 23 picks this up.
* `PRICE_DATE_LAG` uses the valuation date (today), so fixture runs show it once today is more than 3 trading days
  after 11-12 Nov 2026. Tests that assert flags pass a fixed date. Exchange holidays are not modelled.
* Screener's quarterly table has no minority split: the PDF quarterly table shows exact tax (PBT - PAT) and PAT, and
  EPS on attributable profit. Task 4 decides the Quarterly sheet.
* Cached peer snapshots (fixtures and `cache/`, fetched before Task 7) have no minority interest or `bs_date`, so
  their EVs exclude minorities; a fresh peer fetch reads the Other Liabilities schedule (Task 23: refresh peers).
* The DCF counts FY1 FCFF from the valuation date, but the bridge is on the Sep 2026 balance sheet, so cash flow
  between the balance-sheet date and the valuation date (about 7 weeks) is in neither. The WACC debt weight still uses
  the annual balance sheet.
* Long-run growth anchors follow Screener's same-industry peers: TATATECH's (IKS, NETWEB, AFFLE) push it to the 20%
  cap and RELIANCE's refiners grow 14-23% a year from the FY21 trough. Task 9 trims only the EV/EBITDA multiples
  (the growth anchor already had its own Tukey trim); Task 13 (IT services template) and Task 23 (analyst
  `peer_symbols`) revisit this.
* Cached peer snapshots have no `bs_date`, so the balance-sheet alignment filter keeps every fixture peer; it bites
  after the Task 23 peer refresh.
* RELIANCE now has HIGH `MULTI_SEGMENT_NO_SOTP` (EV/EBITDA weight 0); its narrative must answer it, and Task 14 /
  Task 23 supply the SOTP. The multi-segment list is in `config/market.json` (`multi_segment.symbols`).
* The Scenarios sheet columns B-D and the reverse-DCF grid are stored values (snapshot at build) with stale-check
  cells; only the active-scenario column, the implied growth and the target grids are live. The Checks sheet counts
  the scenario snapshot in MODEL CHECKS; the reverse-DCF snapshot is a credibility item (stale whenever C4 is not the
  build scenario). Task 15 (cached values) may revisit this.
* Growth capex applies the 5-year sales-to-capital to all revenue growth, including inorganic (TATATECH FY27 +31%
  after an acquisition: capex 34 -> 491 Cr) and price-driven growth (RELIANCE FY27 +28.6%: capex 1.2 -> 4.6 lakh Cr,
  CWIP 2.4 -> 6.9 lakh Cr at its 2.0x CWIP / capex ratio). Revenue-build templates (Tasks 12-14) and sourced analyst
  `sales_to_capital` / `capex_mult` overrides (Task 23) are the levers.
* Revenue build: all five templates exist (Tasks 12-14), but only labelled sample inputs are in the fixtures, so live
  runs show the fallback warning until Task 23 supplies sourced KPIs (TCS / TATATECH IT services, MARUTI autos,
  ASIANPAINT consumer, RELIANCE multi-segment with a linked SOTP). The sample RELIANCE build's FY27 is 15.4% below the
  quarter-based estimate (lint); MARUTI's sample moves it to SELL. Real inputs should be checked against these lints.
* Linked SOTP (Task 14): scenarios move the SOTP only through NTM EBITDA (scale); WACC / g offsets and the target
  sensitivity grids do not change it (every grid cell shows the SOTP, as for the static SOTP). A static SOTP
  (`value_cr` / `metric_value_cr`) still deducts book minority and leaves the scenarios on the blend.
* Revenue-build samples: ASIANPAINT's FY27 is 8.1% below the quarter-based estimate (YTD +17.5%). Historical KPI
  values (volume, price / mix, cc growth, units, RPU growth) are shown but not reconciled with segment revenue growth;
  base-year US$ revenue x USD/INR is not checked against INR revenue.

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
