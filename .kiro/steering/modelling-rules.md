---
inclusion: fileMatch
fileMatchPattern: "equity_agent/**/*.py"
---

# Modelling rules for engine code

Apply these whenever you edit the engine.

## Data

* Historical figures come only from Screener.in (consolidated, falling back to standalone) or exact sums of them.
* Tax = PBT - net profit. Minority from Screener "Minority share". EPS on "Profit for EPS"; P/E on "Profit for PE".
* Shares = attributable profit / reported EPS.
* EV = market cap + borrowings incl. leases + minority - cash - investments, on the latest reported balance sheet.
* One market snapshot (price, price date, 52-week range) everywhere in the PDF, workbook and tokens.

## Forecast

* FY1 = reported YTD + last year's remaining quarters x (1 + YTD YoY growth); EBITDA on the YTD margin.
* Years 2-5 glide linearly to long-run anchors (growth: average of 10-year company CAGR and trimmed peer-median 5-year
  growth, bounded between g and 20%; margin: 10-year median EBITDA margin).
* Capex = non-lease depreciation x (1 + growth) + new revenue / 5-year sales-to-capital (new revenue less a sourced
  `non_capex_growth` share of opening revenue, 0 by default). Depreciation capped at the
  opening net block.
* A sourced analyst input or revenue build overrides the top-down path for the years it covers.

## Valuation

* 3-stage FCFF DCF from the bridge balance sheet (latest reported on or before the valuation date; WACC debt weight on
  the same one), value rolled to the valuation date at Ke - dividend yield: stub FY1, 5 explicit years, 5 fade years toward g / RONIC (RONIC capped at
  40%), value-driver terminal value, rolled forward 12 months.
* P/E: current + 50% of the gap to the 5-year median (years above 2x the median dropped), on NTM EPS.
* EV/EBITDA: Tukey-trimmed (1.5 x IQR) peer median; 25th / 75th percentile in bear / bull.
* Target weights 50 / 25 / 25 from config; a sourced SOTP replaces the blend; multi-segment companies without one get
  no EV/EBITDA weight and a high flag.
* A method with a non-positive value per share is left out of the blend (weight to the others, flag
  `METHOD_NOT_MEANINGFUL`); no usable method or a target <= 0 stops the run (DataValidationError, exit 4). Never a
  negative target.
* Ratings on 12-month expected total return: BUY >= 15%, ADD >= 5%, REDUCE >= -5%, else SELL.
* A linked SOTP moves in bull / bear through NTM EBITDA and its segment multiples (`scenarios.sotp_multiple_stress`,
  or sourced `multiple_bull` / `multiple_bear`); with a SOTP target the target grid is multiple x EBITDA.
* Scenarios stress growth, margin, capex, WACC, terminal growth and multiples. Bear must stay below base, base below
  bull.
* The Scenarios sheet is live (industrial workbook): `Scenarios!B5:D16` (bull / base / bear) are formulas over one
  calculation block per scenario below the reverse-DCF grid (`excel/scenarios.py`): per-year drivers from the
  Drivers scenario columns (base C, bull D, bear E; paths, glides, analyst and Revenue Build overrides as on
  Drivers), the forecast as `model_engine.run_forecast`, the 3-stage DCF, NTM P/E and EV/EBITDA, the positive-leg
  blend or the linked SOTP. A price-deck template (metals) replicates the Revenue Build at the scenario's stress.
  Only Drivers, Revenue Build, statement and valuation input cells are read (never column F or C4), so an edited
  input moves all three columns; the check row compares column E (model sheets) with the active scenario's block.
  Use only functions LibreOffice and the `formulas` package both evaluate (no `IFERROR(..., 0)`, XLOOKUP or
  `_xlfn.`). Probabilities (B17:D17) are inputs. The reverse-DCF grid stays a snapshot.

* Monte Carlo (`equity_agent/monte_carlo.py`) and consensus (`equity_agent/consensus.py`) are context only: they never
  change the forecast, the target or the rating. The Monte Carlo sheet is a stored snapshot (as the reverse-DCF grid).

## Lenders (banks and NBFCs): `equity_agent/bank/`, formulas in `docs/upgrade/bank-model.md`

* Classification: Screener sector "Banks" (incl. small finance banks) = bank; a lending industry inside "Finance"
  (NBFC, housing finance, financial institution, microfinance) = NBFC; the Deposits row is the cross-check. Insurers
  and holding / investment companies exit 3 before anything is modelled.
* Data: net interest income = interest earned - interest expended; "Expenses" holds operating costs AND provisions
  (never split them by assumption); depreciation is added to expenses; net worth = equity capital + reserves.
  "Loans n Advances" is never read. The view with the later last year is modelled; standalone with a `bank_group`.
* Forecast: asset growth, net interest income, other income and the combined expense ratio as shares of average
  total assets. FY1 from the reported quarters and the half-year balance sheet; a straight line to the 10-year
  median by FY5. Net worth = opening + attributable profit - dividends; funding is the plug. No equity issuance,
  no growth cap, no circular reference: leverage is an output with a flag.
* A sourced `bank_build` (advances, NIM, cost to income, credit cost) replaces the core drivers and must reconcile
  with the base year (exit 6 otherwise). A sourced `bank_group` values the bank on standalone figures and adds
  the subsidiaries at value; the cost of the investment comes out of net worth and the dividends out of profit.
* Valuation: residual income (5 explicit + 5 fade years, excess return fading to a share of its year-5 level),
  own 5-year price to book and own P/E by the industrial reversion rule. Weights 40 / 30 / 30 for banks and
  40 / 25 / 35 for NBFCs from config. Peers' price to book x ROE is a cross-check and a flag, never a leg.
* Scenarios: asset growth +/- 2 points, spread +/- 6% of its anchor, expense ratio at its own 25th / 75th
  percentile (with a build: cost to income and credit cost separately), cost of equity -/+ 1 point, multiples.
* Risk shocks in the narrative re-run the lender model on the drivers in `bank.narrative.shock_drivers`.
* The lender workbook (`excel/bank_*.py`) and the lender report (`report/bank_builder.py`,
  `report/sections/bank_*.py`) read only `LenderResult`; do not branch inside industrial sheets or sections where
  the content differs. Parity: `tests/test_bank_workbook.py`; report: `tests/test_bank_report.py`.
* Known limits, stated in README and the report, not to be papered over: the core understates a credit shock;
  10-year medians lag a changed business; residual income sits below the price for strong franchises.

## Definition of done for an engine change

1. The Excel workbook has the matching live formula.
2. `python -m pytest tests/test_parity.py` passes, plus the tests for the touched module.
3. No "-0.0" in any output and no `IFERROR(..., 0)`.
4. README / AGENT.md updated if the method or the host-agent contract changed.
