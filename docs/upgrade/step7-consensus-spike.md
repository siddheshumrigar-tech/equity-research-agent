# Step 7 spike: analyst consensus from yfinance for NSE stocks

Run on 4 December 2026 with yfinance 1.8.0 (the version in the project environment), one `Ticker` object per
symbol, 2 seconds between symbols, seven symbols. Question from the roadmap: is yfinance coverage of analyst data
good enough to fetch consensus automatically, or must it be a sourced host-agent input?

## Result

Coverage is good enough to fetch. Every symbol tried, including two mid caps and a recently listed company,
returned a full set of targets, the analyst count, a recommendation and EPS and revenue estimates for two fiscal
years, all in rupees.

| Symbol | Target mean | Median | Low - high | Analysts | Recommendation | EPS: current FY / next FY (analysts) | Revenue, Rs Cr: current FY / next FY (analysts) |
|---|---|---|---|---|---|---|---|
| TCS.NS | 2,415 | 2,400 | 1,920 - 3,266 | 41 | buy (2.27) | 154.0 / 160.7 (35 / 37) | 293,138 / 306,677 (42) |
| RELIANCE.NS | 1,610 | 1,600 | 1,280 - 1,890 | 25 | strong buy (1.35) | 68.6 / 73.1 (26) | 1,263,937 / 1,262,798 (22) |
| MARUTI.NS | 14,542 | 14,519 | 11,600 - 17,518 | 38 | strong buy (1.47) | 406.7 / 546.6 (35) | 216,465 / 239,756 (39) |
| TATATECH.NS | 758 | 713 | 535 - 1,340 | 14 | hold (3.21) | 19.0 / 23.2 (15) | 6,930 / 7,811 (15) |
| ASIANPAINT.NS | 2,765 | 2,850 | 1,925 - 3,300 | 34 | buy (2.18) | 53.8 / 60.7 (34) | 41,735 / 44,988 (32) |
| POLICYBZR.NS | 1,454 | 1,390 | 1,050 - 2,275 | 23 | buy (2.04) | 23.6 / 28.4 (19) | 9,034 / 9,382 (22) |
| KPITTECH.NS | 607 | 580 | 470 - 846 | 21 | hold (2.58) | 20.7 / 29.3 (17) | 6,791 / 7,382 (19) |

Where the fields are:

* `Ticker.info`: `targetMeanPrice`, `targetMedianPrice`, `targetHighPrice`, `targetLowPrice`,
  `numberOfAnalystOpinions`, `recommendationKey`, `recommendationMean`, `forwardEps` (the next fiscal year's EPS),
  `currency`. `Ticker.analyst_price_targets` repeats the targets.
* `Ticker.earnings_estimate` and `Ticker.revenue_estimate`: rows `0q`, `+1q`, `0y` (current fiscal year), `+1y`
  (next fiscal year) with `avg`, `low`, `high`, `numberOfAnalysts`, `yearAgoEps` / `yearAgoRevenue`, `currency`.
  Revenue is in rupees (divide by 1e7 for Rs Cr).
* Also present, not used: `eps_trend` (estimate 7 / 30 / 60 / 90 days ago), `recommendations_summary` (counts of
  strong buy / buy / hold / sell / strong sell for the last months), `growth_estimates`.

## Gaps and traps

1. **No EBITDA estimate.** Only EPS and revenue. EBITDA consensus can come only from the host agent's sourced block.
2. **The fiscal year is not named.** `0y` and `+1y` carry no year-end date. The engine therefore maps them to the
   model's FY1 and FY2 only when Yahoo's year-ago figure is the last reported year: year-ago revenue within 5% of
   reported revenue, else year-ago EPS within 5% of reported EPS (as reported or excluding exceptional items).
   Otherwise the estimates are left out and a note says so.
3. **One bad revenue base in five.** For RELIANCE the year-ago revenue is Rs 505,649 Cr against Rs 1,055,780 Cr
   reported for FY26 (Yahoo's revenue definition for the company differs), while its year-ago EPS (59.69) equals
   reported EPS exactly. The engine then matches the years on EPS, shows the EPS rows and drops the revenue rows,
   with a note. The other four match on revenue to within 0.03%.
4. **EPS is "normalized".** Year-ago EPS is 2% to 14% away from reported EPS where a year had exceptional items
   (TCS 145.5 against 136.0 reported and 144.6 excluding exceptional items). The comparison labels the row
   "normalised EPS".
5. **No date on the consensus itself.** Yahoo gives no "as of" for the mean target; the engine labels the data with
   its own fetch time. Targets can lag by weeks after results.
6. **The spike prices are the live Yahoo prices on 4 December**, not the fixture prices (11-12 November); the
   comparison in the reports uses the report's own price for the upside to the consensus target.
7. **Stability of the interface.** These are scraped Yahoo endpoints; fields have moved between yfinance versions
   before. The fetch is wrapped: any failure leaves the consensus empty and adds a warning, never an error.

## Decision

* Fetch consensus with the existing market-data fetch (`market_data.download_market_data`), store it in the same
  cache file (`cache/<SYMBOL>/market_data.json` -> `consensus`), label it "market data" with the Yahoo ticker and
  the fetch time. It is optional and never blocks a run (`EQUITY_AGENT_CONSENSUS=0` or `consensus.fetch: false`
  in `config/market.json` switches it off). A cache written before this change simply has no consensus until it
  is next refreshed; the offline fixtures therefore show none and their outputs do not change.
* Also accept a sourced `consensus` block in `analyst_inputs.json` (target, range, analysts, rating, FY estimates
  of revenue, EBITDA and EPS). Each figure it gives replaces the market-data figure for that row, and every row is
  labelled with its source.
* Consensus never changes a model number. A `CONSENSUS_GAP` flag (low above 15%, medium above 30%) says when the
  model target is far from the street.

Offline test samples (the fields the engine reads, trimmed): `tests/fixtures/consensus/TCS.json`,
`TATATECH.json`, `RELIANCE.json`.

## Addendum: Step 7 real sector fixtures (6 December 2026)

Live yfinance consensus captured alongside the four real NSE sector fixtures in `tests/fixtures/sectors/` (`pharma`,
`cement`, `capital_goods`, `metals`):

| Symbol | Sector template | Target mean | Median | Low - high | Analysts | Recommendation | EPS: current FY / next FY (analysts) | Revenue, Rs Cr: current FY / next FY (analysts) |
|---|---|---|---|---|---|---|---|---|
| SUNPHARMA.NS | `pharma` | 2,109 | 2,140 | 1,770 - 2,320 | 33 | buy (1.74) | 53.0 / 62.5 (32 / 29) | 64,781 / 72,284 (33 / 29) |
| ULTRACEMCO.NS | `cement` | 13,644 | 13,900 | 8,900 - 15,330 | 36 | strong buy (1.47) | 324.3 / 405.4 (32 / 33) | 103,096 / 114,345 (34 / 35) |
| BEL.NS | `capital_goods` | 497 | 509 | 347 - 550 | 32 | strong buy (1.28) | 9.6 / 11.2 (19 / 21) | 32,141 / 37,377 (21 / 21) |
| NATIONALUM.NS | `metals` | 388 | 385 | 315 - 465 | 14 | n/a (`None`) | 39.8 / 39.6 (13 / 13) | 21,058 / 21,640 (14 / 14) |

Observations on the four sector names:

* **100% fiscal-year base alignment.** All four tickers report `yearAgoRevenue` matching Screener's FY26 consolidated
  revenue to within 0.001% (`58,462.04` vs `58,462`, `88,511.53` vs `88,512`, `27,610.11` vs `27,610`, and `17,843.05`
  vs `17,843` Rs Cr), so `consensus.compare` maps `0y` and `+1y` cleanly to `FY27E` and `FY28E` with zero dropped
  estimate rows.
* **Missing recommendation string on PSU mid-caps.** `NATIONALUM.NS` (14 analysts) returned complete price targets and
  two-year EPS/revenue estimates, while `recommendationKey` and `recommendationMean` were `None`; `consensus.compare`
  keeps all five comparison rows (`target`, `revenue_cr_fy1`, `eps_fy1`, `revenue_cr_fy2`, `eps_fy2`) with
  `recommendation: None`.

## Addendum: live Scenarios sheet (closes Step 7)

The last open Step 7 item ("done except a live Scenarios sheet") is closed: the industrial `Scenarios` sheet no
longer stores grey bull / base / bear numbers. `Scenarios!B5:D16` are formulas over a self-contained calculation
block per scenario below the reverse-DCF grid (`equity_agent/excel/scenarios.py`): per-year drivers read from the
Drivers scenario columns (C / D / E) with the same path, glide, analyst-override and Revenue Build rules as Drivers;
the 5-year forecast of `model_engine.run_forecast` (opening balances from the statement sheets); the 3-stage stub
DCF with fade, RONIC and roll-forward; NTM P/E and peer EV/EBITDA; the positive-leg blend on the Valuation Summary
weights, or the linked SOTP (segment NTM EBITDA x scenario multiple x stake + eliminations + net cash). The metals
template replicates the Revenue Build price deck at +/- `price_deck_stress` per scenario, so its bull and bear move
the deck, not a growth offset. One recalculation evaluates all three scenarios.

Verified (recalculated with the `formulas` engine, `EQUITY_AGENT_REQUIRE_RECALC=1`): B5:D16 match
`valuation.scenarios` to Rs 0.01 (rates 1e-9) for TATATECH, TCS, RELIANCE, ASIANPAINT, the TATATECH final report
(linked SOTP) and the four real sector fixtures (SUNPHARMA, ULTRACEMCO, BEL, NATIONALUM); raising the equity risk
premium on Drivers and recalculating without a rebuild moves all three columns while the live check stays 0.00 (OK).
The probabilities are now input cells; the reverse-DCF grid remains a snapshot at build.
