# Bank and NBFC model: every driver, forecast line and valuation leg as a formula

Step 4 of the roadmap: the engine, the Excel workbook and the report. This is the specification the lender sheets
and the lender report were built from. Every formula below is what `equity_agent/bank/` computes; the test files
`tests/test_bank_*.py` recompute most of them independently.

Status: complete and released. Python engine, Excel workbook (section 12 maps every formula to its sheet), PDF
report, narrative validation with risk shocks, final `--render` with the history file (section 14). Lenders run by
default; `EQUITY_AGENT_BANKS=0` switches lender coverage off (a lender then exits with code 3). Insurers and
financial holding / investment companies always exit with code 3.

Notation: FY0 = last reported year, t = 1..5 the forecast years (FY1..FY5), `x_t` a value in year t, Rs Cr unless
stated. "Screener" = the public company page and its schedules.

## 1. Modules and the result object

| Module | Content |
|---|---|
| `bank/__init__.py` | The off switch `lenders_enabled()` (`EQUITY_AGENT_BANKS=0`; lenders run by default) |
| `bank/data.py` | `fetch_lender` (both views + schedules), `classify_lender`, `LenderRaw`, `Classification` |
| `bank/financials.py` | `BankFinancials`, `build_bank_financials`, `validate` |
| `bank/drivers.py` | `BankDrivers` (a `drivers.Drivers` subclass), `BankAnchors`, `FlowAnchor`, `build_bank_drivers` |
| `bank/forecast.py` | `run_bank_forecast` -> `BankForecast` |
| `bank/valuation.py` | `residual_income`, `historical_pb`, `compute_bank_valuation` -> `BankValuation` |
| `bank/monte_carlo.py` | `LenderMonteCarloResult`, `simulate`, `for_run`, `dispersions` (Step 7 stored simulation; off by default) |
| `bank/consensus.py` | `validate_lender_consensus`, `compare_lender_consensus`, `lender_gap_flag` (`CONSENSUS_GAP`) |
| `bank/checks.py` | `run_bank_checks`, `leverage_bound` |
| `bank/build.py` | Analyst inputs for lenders: `bank_build` (`BankBuild`), `bank_group` (`GroupSOTP`), `consensus`, `detect_group` |
| `bank/peers.py` | Peer P/B and ROE snapshot (`LenderPeerSet`), cross-check only |
| `bank/narrative.py` | `LENDER_THESIS_EXHIBITS`, `shock_drivers`, `lender_shocked_target`, `lender_narrative_schema` (section 14) |
| `bank/pipeline.py` | `analyse_lender` -> `LenderResult`; `write_lender_outputs`, `lender_summary_dict`, `build_lender_pack`, `lender_tokens`, `lender_history_record` |

`LenderResult` (what the Excel and PDF writers receive; `is_lender = True`):

| Field | Type | Use |
|---|---|---|
| `fin` | `BankFinancials` | Reported history of the view that is modelled (`fin.view`) |
| `classification` | `Classification` | bank / nbfc and why |
| `drivers` | `BankDrivers` | `value(key, scenario, t)` gives every per-year driver; `bank_anchors`, `flows`, `paths`, `overrides`, `build` |
| `forecast` | `BankForecast` | Base case; `scenario_forecasts["base"|"bull"|"bear"]` holds all three |
| `valuation` | `BankValuation` | All three legs, target, scenarios, sensitivity grids, `group` detail |
| `detection` | `GroupDetection` | Consolidated vs standalone profit test |
| `build`, `group`, `analyst` | optional | Sourced bank build, sum of the parts, raw inputs (incl. optional `consensus`) |
| `monte_carlo`, `consensus` | optional | Step 7 context-only simulation (`LenderMonteCarloResult`, None unless enabled) and street comparison dict |
| `flags`, `warnings`, `peers`, `market`, `snapshot`, `technicals`, `palette`, `documents`, `cfg` | | As for industrial companies |
| `narrative`, `report_*`, `history`, `history_record`, `history_previous`, `estimate_changes`, `history_path` | | As on `pipeline.RunResult` (final render, PDF layout metrics, estimate history) |

The scenario switch works as in the industrial model: `drivers.value(key, scenario, t)` is the only place a
scenario enters the forecast, and `valuation.scenarios[s]` holds each scenario's legs.

## 2. Data (`BankFinancials.lines`, all reported or exact sums)

Profit and loss (Screener row -> key):

| Key | Source |
|---|---|
| `interest_earned` | Revenue |
| `interest_expended` | Interest |
| `nii` | `interest_earned - interest_expended` |
| `expenses` | Expenses (operating costs **and provisions**; Screener does not separate them) |
| `employee_cost`, `other_expenses` | Expenses schedule (amounts); `other_expenses = expenses - employee_cost` |
| `depreciation` | Depreciation |
| `operating_cost` | `expenses + depreciation` (the numerator of the combined expense ratio) |
| `financing_profit` | Financing Profit (reported; used only to validate) |
| `other_income`, `exceptional_items`, `other_income_normal` | Other Income; schedule "Exceptional items"; the difference |
| `pbt`, `net_profit` | Profit before tax, Net Profit |
| `tax` | `pbt - net_profit` (exact) |
| `minority_share`, `profit_attributable`, `profit_for_pe`, `exceptional_items_at`, `adjusted_pat` | Net Profit schedule: "Minority share", "Profit for EPS", "Profit for PE", "Exceptional items AT"; `adjusted_pat = net_profit - exceptional_items_at` |
| `dividend_payout` | Dividend Payout % / 100 |
| `fin.eps` | EPS in Rs |

Balance sheet: `equity_capital`, `reserves`, `total_equity` (= the two), `deposits` (0 when the row is absent:
every NBFC; `fin.deposits_reported` says which), `borrowings` (row "Borrowing"), `funding` (= deposits +
borrowings), `other_liabilities`, `total_liabilities`, `fixed_assets`, `cwip`, `investments`, `other_assets`,
`total_assets`, `minority_interest` and `cash` (schedules; information only).

"Loans n Advances" is never read: it holds the loan book only in the latest half-year column.

Shares = `profit_attributable_0 / EPS_0`; market cap = shares x price (Screener's market cap / price is kept when
the two differ by more than 5%). `fin.latest_bs` = the latest balance sheet column (half-year when Screener has
one): label, equity capital, reserves, `total_equity`, deposits, borrowings, total assets.

Quarters (`fin.quarters`): `interest_earned`, `interest_expended`, `expenses`, `other_income`, `depreciation`, `pbt`,
`net_profit`, `eps`, `gross_npa`, `net_npa` (percent). Screener shows the full NPA series on one page only (usually
standalone); the page with more reported quarters is used and `fin.npa_view` names it.

Validation (`validate`; tolerance of the industrial model: a gap above max(Rs 2 Cr, 0.5% of interest earned) is a
warning, and stops the run when it is also above 5% of the larger of the figure and interest earned; 1% for
balance-sheet totals):

1. `interest_earned - interest_expended - expenses = financing_profit`
2. `financing_profit + other_income - depreciation = pbt`
3. `total_assets = total_liabilities`
4. `fixed_assets + cwip + investments + other_assets = total_assets`
5. `equity_capital + reserves + deposits + borrowings + other_liabilities = total_liabilities`

A missing required row, a blank required cell, fewer than 3 or non-consecutive annual years, no price, or net
worth <= 0 also stop the run (exit 4). If hard per-year identity errors occur strictly before the trailing
5-year clean window ending in FY0 (leaving at least 5 consecutive clean years, e.g. FY19-FY26 on SBIN
standalone after dropping FY15-FY18), those earlier years are dropped with a warning.

View: consolidated, unless Screener's consolidated figures end earlier than the standalone ones (AU Small Finance
Bank: consolidated stops in FY17), then standalone. With a sourced `bank_group`: standalone.

Classification (`classify_lender`): any level of Screener's path equal to "Banks" (or an industry ending in
"Bank") -> bank; an industry containing NBFC / "Non Banking Financial" / "Housing Finance" / "Financial
Institution" / "Microfinance" -> NBFC; empty path -> the other view's path; both empty -> Deposits row present
-> bank (warning), else exit 3 (`BankNotSupported`: with no industry and no Deposits row it may be a holding or
investment company; NBFC weights are only given for a lender industry, review L4). Disagreement between industry and Deposits row -> warning, the industry decides.
Insurers and holding / investment companies -> exit 3 before anything else; any other industry in the financial
layout (brokers, exchanges) -> exit 3.

## 3. Drivers (`BankDrivers.items`; config `bank.anchors`, `bank.scenarios`)

History ratio of year k (AA_k = (TA_k + TA_{k-1}) / 2), `bank.drivers.history_ratios`:

    asset_growth_k        = TA_k / TA_{k-1} - 1
    nii_ratio_k           = nii_k / AA_k
    other_income_ratio_k  = other_income_normal_k / AA_k
    expense_ratio_k       = operating_cost_k / AA_k

Window W = up to the last 10 of these yearly values (`drivers.bank_anchors.history`). When `bank.anchors.regime_shift`
is enabled (default) and W has at least `2 x min_regime_years` (6) years, candidate splits with at least 3 years on
each side are tested across `nii_ratio`, `other_income_ratio`, `expense_ratio` and `pre_tax_roa`: if the median shift
is at least `abs_min` (50 bps) and at least `mad_mult` (6.0x) the average pre/post median absolute deviation (floored
at `mad_floor` = 5 bps), W shortens to the post-shift regime (`FY24..FY26` for `HDFCBANK`, `FY23..FY26` for `SBIN`)
and `drivers.bank_anchors.regime_shift` records the break.

### 3.1 Path drivers: FY1 value, then a straight line to the long-run value in FY5

`value(key, s, t)` for t = 0..4 (t = 0 is FY1), exactly `drivers.Drivers.value`:

    FY1:   start + (LR_s - LR_base) x scale
    t>=1:  FY1 value + (LR_s - FY1 value) x t / 4

| Key | Long run, base (LR) | Bull | Bear | FY1 `start` | `scale` |
|---|---|---|---|---|---|
| `asset_growth` | MIN(MEDIAN(W), MEDIAN(last 3 years)), bounded to [terminal growth, 20%] | LR + 2 pts | LR - 2 pts | `(TA_H1 / TA_0)^2 - 1` when Screener has a balance sheet exactly 6 months after FY0 (else MEDIAN(last 3 years)); clamped to [-5%, 35%] | 0.5 with the half-year balance sheet, else 1 |
| `nii_ratio` | MEDIAN(W) | LR x 1.06 | LR x 0.94 | FY1E NII / AA_1 | unreported share |
| `other_income_ratio` | MEDIAN(W) | = base | = base | FY1E other income / AA_1 | unreported share |
| `expense_ratio` | MEDIAN(W) | PERCENTILE.INC(W, 25%) | PERCENTILE.INC(W, 75%) | FY1E (expenses + depreciation) / AA_1 | unreported share |

`AA_1 = TA_0 x (1 + asset_growth FY1 base / 2)`.

FY1E of a flow (the industrial FY1 rule, `FlowAnchor`; quarterly flow = Revenue - Interest for NII, Other Income,
Expenses + Depreciation; banks' quarterly Depreciation is 0 because it is inside Expenses, NBFCs show it):

    ytd          = sum of the FY1 quarters reported
    prior        = the same quarters of FY0
    remaining_ly = the FY0 quarters not yet reported for FY1
    FY1E         = ytd + remaining_ly x (ytd / prior)
    scale        = remaining_ly x (ytd / prior) / FY1E          (the unreported share of the year)

The anchor is not used for a flow (the 3-year average ratio is, scale 1) when a quarter is missing, any quarter
of that flow is <= 0, or ytd / prior - 1 is outside -50%..+100% (NBFCs' other income, which is close to zero).
Quarterly other income includes exceptional items; Screener does not show them by quarter.

The Excel sheet needs, per flow: the quarter values, ytd, prior, remaining, FY1E, the unreported share
(`drivers.flows[key].to_dict()`), and the 10 yearly ratios with MEDIAN / PERCENTILE.INC formulas.

### 3.2 Flat drivers (one value for all years and scenarios)

| Key | Value |
|---|---|
| `tax_rate` | MEDIAN over the last 3 years of `(pbt - exceptional_items - adjusted_pat) / (pbt - exceptional_items)`; clamp 0..40% |
| `minority_pct` | AVERAGE over the last 3 years of `-minority_share / net_profit` |
| `dividend_payout` | AVERAGE over the last 3 years of `dividend_payout` |
| `other_liab_share` | `other_liabilities_0 / TA_0` |
| `deposit_share` | `deposits_0 / (deposits_0 + borrowings_0)` (0 without a Deposits row) |
| `investment_share` | `investments_0 / TA_0` |
| `fixed_asset_share` | `(fixed_assets_0 + cwip_0) / TA_0` |
| `excess_return_share` | config `ronic_premium_share`: 0.50 base, 0.75 bull, 0.25 bear (valuation only) |

## 4. Forecast lines (`BankForecast.lines`, year t, opening = year t-1)

    total_assets        TA_t  = TA_{t-1} x (1 + asset_growth_t)
    avg_assets          AA_t  = (TA_t + TA_{t-1}) / 2
    nii                 NII_t = nii_ratio_t x AA_t
    other_income        OI_t  = other_income_ratio_t x AA_t
    operating_cost      C_t   = expense_ratio_t x AA_t                    (operating costs + provisions)
    pbt                       = NII_t + OI_t - C_t
    tax                       = MAX(pbt, 0) x tax_rate_t
    net_profit          PAT_t = pbt - tax
    minority_share            = -PAT_t x minority_pct_t                   (Screener sign: a deduction is negative)
    profit_attributable A_t   = PAT_t + minority_share
    dividends           D_t   = MAX(A_t, 0) x dividend_payout_t
    total_equity        E_t   = E_{t-1} + A_t - D_t                       (no new equity)
    other_liabilities   OL_t  = other_liab_share x TA_t
    funding             F_t   = TA_t - E_t - OL_t                         (balancing item)
    deposits                  = deposit_share x F_t
    borrowings                = F_t - deposits
    total_liabilities         = E_t + OL_t + F_t                          (= TA_t by construction)
    investments               = investment_share x TA_t
    fixed_assets              = fixed_asset_share x TA_t
    other_assets              = TA_t - investments - fixed_assets         (loans, cash, the rest)
    eps = A_t / shares;  dps = D_t / shares;  bvps = E_t / shares
    roe = A_t / ((E_t + E_{t-1}) / 2);  roe_opening = A_t / E_{t-1};  roa = PAT_t / AA_t;  leverage = TA_t / E_t

No iteration and no circular reference: equity depends on profit, profit on average assets, assets on the growth
driver. Funding is the plug, so the balance sheet balances in every year and scenario.

Leverage is an output. Bound (config `bank.leverage`): MIN(own highest year-end leverage of the last 10 years x
1.10, ceiling 20x for banks / 12x for NBFCs). Above it the flag `FORECAST_LEVERAGE` states the equity shortfall
`TA_t / bound - E_t`; the model does not issue equity or cap growth.

## 5. Bank build (optional, sourced; `analyst_inputs.json` -> `bank_build`)

Schema and units: docstring of `bank/build.py` and `analyst_inputs_schema` in the research pack. KPIs, each with a
source, at least 3 reported years including FY0, and a value for FY1..FY5: `advances` (history Rs Cr, forecast =
`growth`), `net_interest_margin`, `cost_to_income`, `credit_cost` (provisions / average advances). Information
only (history + source, no number changes): `casa_ratio`, `capital_adequacy`, `slippages`.

Base-year reconciliation (`make_build`; outside the limits the run stops with exit 6), ADV = average advances:

    advances share      a = advances_0 / TA_0                              must be 30%..100%
    calibration         k = nii_0 / (NIM_0 x AA_0)                         must be 0.70..1.10
    PPOP (build)          = (nii_0 + other_income_normal_0) x (1 - cost_to_income_0)
    PPOP (reported basis) = pbt_0 - exceptional_items_0 + credit_cost_0 x ADV_0
    gap                   = PPOP (build) / PPOP (reported basis) - 1       must be within +/- 5%

`k` exists because NIM is quoted on interest-earning assets, which Screener does not report; it converts the
sourced NIM into the model's ratio to total assets and is held in the forecast. `bank_build.basis` must be the
view the model uses.

Forecast with a build (replaces section 3.1 for growth, spread and costs; other income, tax, payout and the
balance-sheet shares are unchanged):

    asset_growth_t   = loan growth_t                (override, kind "build": advances / total assets held at a)
    advances_t       = a x TA_t                     (= advances_{t-1} x (1 + loan growth_t))
    avg_advances_t   = (advances_t + advances_{t-1}) / 2
    nii_ratio_t      = NIM_t x k                    (override)
    operating_income = NII_t + OI_t
    opex_t           = cost_to_income_t x operating_income_t
    ppop_t           = operating_income_t - opex_t
    provisions_t     = credit_cost_t x credit_cost_mult x avg_advances_t
    operating_cost_t = opex_t + provisions_t        (then pbt etc. as in section 4)

Scenarios with a build: loan growth +/- 2 pts and the spread +/- 6% of the long-run core anchor (the offsets of
the `asset_growth` and `nii_ratio` drivers stay on top of the overrides); `cost_to_income` -/+ 2 pts;
`credit_cost_mult` 0.75 (bull) / 1.5 (bear). Cost of equity and multiples as below.

## 6. Valuation (`BankValuation`; config `bank.target_weights`, `bank.pb`, `relative`, `ronic_premium_share`)

    Ke_base = risk_free_rate + beta x equity_risk_premium        (the industrial CAPM inputs and beta)
    Ke_s    = Ke_base - 1 pt (bull), + 1 pt (bear)
    g       = terminal_growth (config or the sourced terminal.growth); g <= Ke_s - 1 pt
    s       = YEARFRAC(valuation date, FY1 year end, actual/365), capped 0..1     (`ntm_weight`, as in the DCF)
    dy      = Screener dividend yield at the model price
    roll    = 1 + Ke_base - dy                                    (not changed by the scenario)

### 6.1 Residual income (`valuation.ri`, an `RIResult`)

Book B_0..B_5 = `total_equity` (FY0 reported, then forecast); A_t = `profit_attributable`.

    explicit t = 1..5:   RI_t = A_t - Ke x B_{t-1}
    fade k = 1..5:       g_k  = g5 + (g - g5) x k / 5,   g5 = asset_growth of FY5 (driver value)
                         f_k  = 1 + (share - 1) x k / 5,  f_0 = 1
                         share = excess_return_share if RI_5 > 0, else 0
                         RI_{5+k} = RI_{5+k-1} x (1 + g_k) x f_k / f_{k-1}
    terminal value       TV   = RI_10 x (1 + g) / (Ke - g)
    discount factor      df_t = 1 / (1 + Ke)^t,  t = 1..10       (year-end, valued at the FY0 year end)
    equity value FY0     V_0  = B_0 + SUM(RI_t x df_t) + TV x df_10
    per share today      ri_value     = V_0 / shares x roll^(1 - s)
    in 12 months         ri_value_12m = ri_value x roll

Why this terminal value: residual income above the cost of equity is competed away to `share` of its year-5 level
over five years (the lender analogue of the industrial RONIC rule `WACC + share x (ROIC - WACC)`); below the cost
of equity it converges to zero (the analogue of the RONIC floor at WACC); what is left grows with the book at g.
The fade is on residual income in rupees, so the value is linear in book and profit (section 7 relies on that).

### 6.2 Price to book

    P/B of fiscal year k   = month-end traded price at the year end / (total_equity_k / share count_k)
                             (last 5 years; share count as in the P/E history: profit / EPS when within 0.67x-1.5x
                             of today's count)
    current P/B            = market cap / net worth on the latest balance sheet dated on or before the valuation
                             date (`book_date`; the half-year sheet when there is one)
    band                   = valuation.pe_band(history, current, 0.5, 2.0): years above 2x the median dropped;
                             base = current + 50% x (median - current); bear = MIN(current, base - SD);
                             bull = MAX(current, base + SD)
    bvps_12m               = (s x B_1 + (1 - s) x B_2) / shares
    pb_value               = multiple_s x bvps_12m

Peer cross-check (`valuation.peer_check`; never a leg): peer median P/B x (company ROE / peer median ROE), ROE =
last year's net profit / average net worth for the company and every peer; peers with 0 < P/B < 25 and ROE > 0, at
least two. Flag `PB_PEER_DIVERGENCE` when base multiple / that figure is above 1.5 or below 1 / 1.5.

### 6.3 P/E

Exactly the industrial method: `valuation.historical_pe`, `current_pe` (market cap / TTM "Profit for PE"),
`pe_band`; `ntm_eps = (s x A_1 + (1 - s) x A_2) / shares`; `pe_value = multiple_s x ntm_eps`.

### 6.4 Target, rating, scenarios

    weights          banks 40 / 30 / 30, NBFCs 40 / 25 / 35 (residual income 12m / P/B / P/E), renormalised over
                     the legs that have a positive value (`usable_values`: non-positive legs are excluded and emit
                     `METHOD_NOT_MEANINGFUL`)
    core_value       = SUM(weight x leg)
    target_price     = core_value + subsidiaries_value            (subsidiaries only with a sum of the parts)
    target guard     if no valuation leg is positive or target_price <= 0 -> `DataValidationError` (exit 4)
    upside           = target / price - 1;  expected total return = upside + dy
    rating           BUY >= 15%, ADD >= 5%, REDUCE >= -5%, else SELL (config rating_thresholds)

Scenario s: forecast with `value(key, s, t)`, Ke_s, `excess_return_share_s`, the bear / bull P/B and P/E multiples.
`prob_weighted_value` = 25% bull + 50% base + 25% bear. `sensitivity_grid` = `ri_value` on Ke +/- 1 pt x g +/- 1 pt
(5 x 5), `target_grid` = the target on the same grid.

## 7. Bank groups (`detect_group`, `GroupSOTP`; `analyst_inputs.json` -> `bank_group`)

Detection: attributable profit (`Profit for EPS` in the Net Profit schedule, falling back to `Net Profit + Minority
share`, else `Net Profit`) of the last year on the consolidated page / on the standalone page - 1 > 1.5% (config
`bank.group.profit_excess_min`). Not measurable when one page is missing or out of date.
Detected and no `bank_group`: valued on consolidated figures, HIGH flag `BANK_GROUP_NO_SOTP`.

With `bank_group` (also accepted when not detected) the model runs on Screener's **standalone** figures and:

    C     = investment_in_subsidiaries_cost_cr                    (sourced)
    d     = subsidiary_dividends_cr / AA_0                        (sourced dividends of FY0, share of average assets)
    B'_t  = B_t - C                       t = 0..5                (net worth of the bank alone)
    A'_t  = A_t - MIN(d x AA_t, MAX(0, OI_t)) x (1 - tax_rate_t)   (profit without the subsidiaries' dividends;
                                                                   capped at the year's forecast other income, L3)
    subs  = SUM(stake_i x value_cr_i) x (1 - holding_company_discount)
    sigma = subs / market cap
    B_cur = net worth of the current P/B (latest half-year balance sheet on or before the valuation date, else FY0)
    E_cur = earnings of the current P/E (TTM profit for PE when positive, else FY0)
    P/B band x (1 - sigma) x B_cur / (B_cur - C);  P/E band x (1 - sigma) x E_cur / (E_cur - dividends_0 x (1 - tax_FY1))
    subs_ps_today = subs / shares;  subs_ps = subs_ps_today x (1 + Ke_base - dividend yield)   (12 months, L1)
    legs on B', A' as in section 6;  target = core_value + subs_ps

`value_cr` is the value of 100% of a subsidiary: its market capitalisation when listed, a sourced estimate with
`method` when unlisted. A listed subsidiary may give its NSE `symbol` (e.g. `"HDFCLIFE"`) and omit `value_cr`:
`bank.build.resolve_listed_values` reads `Market Cap` from the top ratios of its Screener page (the same on the
industrial and the bank layout, no model is run) through the run's `ScreenerClient` (cache first, live when
online), writes it into `value_cr` (an editable input cell on the Valuation Summary as usual) and appends
`(fetched market cap ₹... Cr for <SYM>)` to the source text. Offline with the page not cached the run stops with
`NetworkError` (exit 5); a page without a market cap is exit 6. Nothing is guessed. A `value_cr` given next to a
`symbol` is used as sourced and nothing is fetched.

The multiples are scaled because the price in the bank's own P/B and P/E history includes the subsidiaries;
without the scaling they would be counted in the multiple and again as parts. The factors use the same
denominators as the current multiples they scale (review L2) and the FY1 tax rate of the forecast. The legs fall
away (weights renormalise) when sigma >= 1 or C / dividends exceed current book / earnings. The subsidiaries are
rolled forward 12 months with the residual-income factor (review L1) because the legs are 12-month values; the
Valuation Summary shows `grp_ps_today` and `grp_ps` (= `grp_ps_today` x Cost of Equity `roll`). The dividend
removal can never exceed the year's forecast other income (review L3); the Residual Income row `g_removed` is
`MIN(g_ratio x AA_t, MAX(0, other income_t)) x (1 - tax_t)`.

Real, sourced inputs (review M3, `tests/fixtures/lenders_real/`; listed subsidiaries by `symbol`, captured
Screener pages of 2026-12-08 in `screener/`):

| File | Inputs (FY26, March 31, 2026 unless stated) | Target (fixtures, valuation date 2026-12-04) |
|---|---|---|
| `HDFCBANK_sotp_inputs.json` | cost Rs 13,348.72 Cr (Schedule 8), dividends Rs 2,242.21 Cr (Schedule 14); HDFC Life 50.21%, HDFC AMC 52.4%, HDB Financial 74.12% (by symbol), HDFC ERGO 50.3% (Rs 810 Cr PAT x 33.6x), HDFC Securities 94.01% (Rs 930 Cr PAT x 29.05x), other subsidiaries at 1.0x net assets; 20% discount | Rs 830.93 (REDUCE; sigma 11.7%, factors 0.904) |
| `HDFCBANK_build_inputs.json` | standalone build: advances, NIM on interest-earning assets 3.53%, cost to income 38.0% (opex Rs 72,660.33 Cr), credit cost 0.84% (provisions Rs 23,390 Cr incl. Rs 9,000 Cr floating); PPOP gap 0.0%, NIM calibration 0.88. Standalone basis: run it with the SOTP file | Rs 877.73 with the SOTP |
| `SBIN_sotp_inputs.json` | cost Rs 17,516.78 Cr, dividends Rs 4,957.74 Cr; SBI Life 55.33%, SBI Funds 55.46% (after the July 2026 IPO), SBI Cards 68.58%, Yes Bank 10.78% (by symbol), SBI General 73.87% (Rs 553 Cr PAT x 33.6x), overseas banking subsidiaries at carrying cost; 20% discount | Rs 1,119.81 (REDUCE; sigma 17.1%) |

The stakes are the latest disclosed (the annual reports as of March 31, 2026, SBI Funds after its IPO), not the
pre-IPO FY25 figures (HDB Financial 94.3%, SBI Funds 62%). Workbook parity of the SBIN case is tested in base,
bull and bear (`Drivers!C4` = 1, 2, 3). A live run (2026-12-08, `--no-pdf`, a fresh cache in
`/tmp/live_lender_check`) of BAJFINANCE (draft, automatic core) and of HDFCBANK with the SOTP file (market caps
fetched live by symbol) both exited 0 (HDFCBANK Rs 834.60 at a live price of Rs 872.50).

Identity tests (`tests/test_bank_build.py`):

1. C = 0, dividends = 0, a subsidiary worth 0: every leg, every scenario and the target equal the standalone-only
   valuation.
2. A subsidiary carried at C, valued at C, no discount, with after-tax dividends = Ke x C in every year (flat
   balance sheet so the amount is constant): `V_0(core) + C = V_0(standalone)` to 1e-12. Residual income charges
   Ke on the cost that is removed, so "valued at cost" is neutral exactly when the dividend earns Ke on that cost;
   counted twice the value would be C higher.
3. At 1.0x book, `B'_0 + C = B_0`.

Screener's standalone page for State Bank of India double-counts deposits in FY17 and FY18, while FY19-FY26 (8
consecutive years) pass every check: `validate()` drops FY15-FY18 with a warning so `bank_group` SOTP runs cleanly
on FY19-FY26.

## 8. Flags (`bank/checks.py`; titles in `checks.FLAG_TITLES`)

| Code | Family | Severity | Rule |
|---|---|---|---|
| `RI_MULTIPLES_DIVERGENCE` | model | high | `ri_value_12m` vs AVERAGE(P/B value, P/E value) differ more than 2x, or residual income <= 0 |
| `METHOD_NOT_MEANINGFUL` | model | high (`residual_income`) / medium (`pb`, `pe`) | A valuation leg is <= 0 and left out of the blend |
| `EXTREME_UPSIDE`, `BEAR_ABOVE_PRICE` | model | high | Industrial rules |
| `SCENARIO_ORDER` | model | high | Not bear <= base <= bull |
| `FORECAST_LEVERAGE` | model | medium; high above the absolute ceiling | Section 4 |
| `BANK_GROUP_NO_SOTP` | model | high | Section 7 |
| `CONSENSUS_GAP` | model | medium / high | Target gap vs street consensus >= 20% (medium), or >= 35% with >= 5 analysts (high) |
| `LENDER_CORE_FORECAST` | model | medium | No bank build: the combined expense ratio understates a credit shock |
| `ANCHOR_VS_RECENT` | model | medium / high | Per-ratio gap (`>= 25%` & `>= 35 bps` medium; `>= 40%` & `>= 75 bps` high) or combined pre-tax ROA gap (`> 25%` medium; `>= 50%` & `>= 50 bps` high) |
| `PB_PEER_DIVERGENCE` / `LENDER_PEERS_MISSING` | model | medium / low | Section 6.2 |
| `DRIVER_CLAMPED`, `STALE_MARKET_INPUTS`, `PRICE_DATE_LAG`, `BETA_DEFAULT` | model | as industrial | |
| `ROE_BELOW_COE_PREMIUM` | company | medium; high when persistent | ROE (attributable profit / average net worth) below Ke_base in the last year while P/B > 1; high when below in each of the last 3 years and in FY1 and FY2 |
| `GROSS_NPA_RISING` | company | medium / high | Latest gross NPA % >= 0.25 pts above four quarters earlier (medium); >= 1 pt above the low of the last 8 quarters, or up in each of the last 4 quarters by >= 0.25 pts in total (high). Latest unbroken run of quarters only; fewer than 5 quarters: nothing |
| `PROMOTER_STAKE_FALLING`, `PROMOTER_PLEDGE` | company | as industrial | |

## 9. Outputs of this run

`lender_summary_dict(res)`: the industrial top-level keys (`status`, `symbol`, `price`, `valuation`, `flags`,
`flags_by_category`, `high_flags_unanswered`, `peers`, `files`, `warnings`, `latest_quarter`, `estimates` (FY1 / FY2
net interest income, attributable profit, EPS, book value per share), `guidance_scoring` (net profit and tax rate
only; filled when the outputs are written), ...) plus `company_type: "lender"` and
`lender` (kind, classification, view, history ratios, anchors, FY1 anchor, leverage bound, asset quality, bank
build with its reconciliation, group detection and sum of the parts). `valuation` carries `residual_income_value`,
`residual_income_value_12m`, `pb_value`, `pe_value`, `core_value`, `subsidiaries_value`, `weights`, `target_price`,
`rating`, `scenarios`.

`build_lender_pack(res)`: `company`, `summary`, `flags_to_answer`, `all_flags`, `history`, `forecast`,
`scenario_forecasts`, `drivers` (base / bull / bear per year), `valuation_detail` (every row of section 6),
`lender`, `quarters`, `shareholding`, `peers`, `technicals`, `tokens` (`lender_tokens`), `analyst_inputs_schema`,
`analyst_inputs_rules`, `analyst_inputs_applied`, `history_record`, `documents`.

`write_lender_outputs(res, dir, make_pdf=True)` writes `<SYMBOL>_Financial_Model.xlsx` (section 12),
`<SYMBOL>_Equity_Research_Report.pdf` (section 14), `<SYMBOL>_summary.json` and `<SYMBOL>_research_pack.json`, and
for a final render appends the history record. The pack also carries `writing_rules`, `narrative_schema` and
`narrative_rules` (lender exhibit keys and risk-shock drivers).

The Excel workbook includes the standard `Dashboard` of the industrial models (`dashboard.dashboard_header`: banner,
year selector in E6, seven cards, share box; eight charts) with bank metrics, right after `Cover Page`
(`excel/bank_dashboard.py`). Its tables and the lookups by the selected year are on the hidden `Dashboard_Calc` sheet,
the last sheet.

## 10. Decisions taken in this run (for the reviewer)

| Decision | Why |
|---|---|
| Fixtures live in `tests/fixtures/lenders/`, not next to the industrial ones | The old `screener/HDFCBANK` page is used by existing tests (documents, exit 3); it is unchanged |
| Lender pages are saved with line indentation stripped (half the size); the capture refuses when the parsed page would differ | Ten pages at 240 KB each would have doubled the fixtures |
| The view with the later last year is modelled | AU Small Finance Bank's consolidated page stops in FY17 and has no book value |
| Long-run asset growth = MIN(10-year median, 3-year median), bounded g..20% | Medians so a merger year (HDFC Bank FY24, +59%) does not set the anchor; the minimum so a large balance sheet is not assumed to re-accelerate |
| FY1 asset growth from the half-year balance sheet, annualised | The only reported balance-sheet information after FY0; Screener has no year-earlier half-year sheet for a YoY rate |
| Tax rate = 3-year median (industrial: average) | HDFC Bank FY24 paid 14.5% (merger year) |
| NII, other income and the expense ratio all anchor on the same 10-year window | Mixed windows give absurd margins when the business changed (HDFC Bank consolidated includes insurance from FY24: other income and expenses both doubled). `ANCHOR_VS_RECENT` reports a large gap |
| Spread offset = 6% of the anchor, not fixed basis points | The same rule must fit a bank earning 2.7% on assets and an NBFC earning 11% |
| No equity issuance and no growth cap; leverage is flagged | Keeps the model free of circular references; the flag states the shortfall |
| Residual income fades in rupees to a share of its year-5 level | Simple formulas, linear in book and profit (needed for the sum-of-the-parts identity), same economics as the RONIC rule |
| Value rolled from the FY0 year end to the valuation date at Ke - dividend yield | One formula; FY1 is already anchored on the reported quarters |
| Group threshold 5%, not the roadmap's starting 10% | At 10% neither HDFC Bank (6.1%) nor SBI (8.3%) is detected on FY26 figures; at 5% Bajaj Finance (8.6%) is detected too |
| `LENDER_CORE_FORECAST` is medium, not high | It is always present without a build; high would force a written answer in every report |
| P/B and P/E multiples scaled by (1 - sigma) in a sum of the parts | The bank's own multiple history is on a price that includes the subsidiaries |
| Industrial input blocks (`driver_overrides`, `revenue_build`, `sotp`, `peers`, `segments`) are rejected for lenders | None of them maps to a lender driver; silent acceptance would look like an applied input |

## 11. Notes for the Excel worker

* Every driver value the forecast uses is `res.drivers.value(key, scenario, t)`; the inputs behind it are in
  `drivers.bank_anchors` (10 yearly ratios per driver, medians, percentiles, 3-year figures, half-year growth),
  `drivers.flows` (quarter sums), `drivers.paths[key]` (`start`, `scale`, `ref`, `years` = 4) and
  `drivers.overrides` (bank build). The formulas in section 3 reproduce it with MEDIAN, PERCENTILE.INC, MIN, MAX.
* `quartile()` in `bank/drivers.py` is PERCENTILE.INC. The P/B and P/E bands are the existing `pe_band` (the
  Valuation Summary sheet already writes that logic for P/E).
* The residual-income table has 10 columns (5 explicit, 5 fade); `RIResult` holds every row: `book_open`,
  `profit`, `capital_charge`, `ri`, `growth_fade`, `factor_fade`, `dfs`, `pvs`, `tv`, `pv_tv`, `equity_value`.
  `share` is 0 when RI_5 <= 0 (an IF on the year-5 cell).
* `s` (`valuation.ntm_weight`) is the DCF's YEARFRAC cell; `roll^(1 - s)` and `roll` are the two roll-forward
  factors.
* With a sum of the parts the three extra rows are `group["net_worth_core_cr"]` (B'), `group["profit_removed_cr"]`
  and `group["profit_core_cr"]` (A'), and the two multiple factors.
* With a bank build the forecast has six more lines (`advances`, `avg_advances`, `operating_income`, `opex`,
  `ppop`, `provisions`) and the `expense_ratio` driver is not used.
* Parity targets: `tests/fixtures/lenders_snapshot.json` (valuation date 2026-12-04, set through
  `cfg["valuation_date"]`); helpers in `tests/lender_utils.py`.
* (Engine run.) `equity_agent/excel/*`, `dashboard.py` and `report/*` were not touched; the workbook run added
  `equity_agent/excel/bank_*.py` (section 12). `pipeline.write_outputs` hands a `LenderResult` to
  `bank.pipeline.write_lender_outputs`, which writes the workbook and the two JSON files.

## 12. The Excel workbook: where each formula is (`equity_agent/excel/bank_*.py`)

`write_lender_model(path, res, flag_responses=None)` writes the workbook; `build_lender_workbook(res)` returns it
with `wb.lender_map = {"rows", "drow", "drv", "refs"}`: row numbers by sheet and key, Drivers rows, input cells
and named results. Locate cells through that map (the tests do), not through labels. Year columns: B = first
reported year, then one column per year (reported, then FY1..FY5); Drivers G:K = FY1..FY5. Scenario switch:
`Drivers!C4` (1 base, 2 bull, 3 bear); every scenario input has an Active cell `=CHOOSE($C$4, base, bull, bear)`.

| Sheet | Row block (keys in `lender_map["rows"][sheet]`) | Formula (section of this document) |
|---|---|---|
| Dashboard, Dashboard_Calc | Dashboard: cards F3:R3 and share box W1:W7 link Dashboard_Calc, 8 charts. Dashboard_Calc: `kpi_*` (C), `perf_*` (5 reported + 5 forecast columns B:K), `gross_npa` / `net_npa` (B:I), then `year` (B = Dashboard!E6), `card_*` (B selected, C prior, D change), `spread`, `funding`, `pie`, `wf`, `hist`, `roe_path`, `info` | Live formulas linking Valuation Summary, Cost of Equity, Residual Income, Drivers, Capital & Returns, Income Statement, Balance Sheet, Quarterly and Checks |
| Drivers | driver table, rows 7.. (`drow[key]`): Historical B, Base C, Bull D, Bear E, Active F, FY1..FY5 G:K | Section 3. Path drivers: G = start + (F - C) x scale; H:K = G + (F - G) x t / (glide year - 1). Flat drivers: `=$F`. With a build: Bank Build cell + (F - C) |
| Drivers | input block (`drv[key]`, column C): `rf`, `erp`, `beta`, `g`, `w_ri`, `w_pb`, `w_pe`, `ntm_w`, `div_yield`, `price`, `mcap`, `shares`, `growth_off`, `spread_share`, `pct_bull`, `pct_bear`, `ci_off`, `lev_headroom`, `lev_ceiling`, `vdate`, `fy1_end`, `min_spread`, `rating_0..2`, `share_lo`, `share_hi`, `stale_tol` | Inputs of sections 3, 4 and 6; `ntm_w` = s (YEARFRAC); shares = attributable profit / EPS of FY0 |
| Drivers | scenario valuation inputs `sc_ke`, `sc_pb`, `sc_pe` (C:F) | Section 6: Ke offset; P/B and P/E base / bull / bear linked from the Valuation Summary |
| Drivers | anchor block: `a_g_med`, `a_g_rec`, `a_floor`, `a_cap`, `a_growth`, `a_hy_ta`, `a_g_start`, `a_g_scale`, `a_aa1`; per ratio `a_<key>_med`, `_p25`, `_p75` (expense ratio), `_rec`, `_lr`, `_start`, `_scale` | Section 3.1: MEDIAN / PERCENTILE over Capital & Returns rows; FY1 start = Quarterly FY1E / AA_1 |
| Quarterly | data rows by quarter (incl. `gross_npa`, `net_npa`); per anchored flow `<key>_ytd`, `_prior`, `_growth`, `_remaining_ly`, `_remaining_fy1`, `_fy1`, `_scale`, `_fy0_quarters`, `_fy0_annual`, `_fy0_gap` (column B) | Section 3.1, FY1E of a flow |
| Income Statement | `nii`, `other_income_normal`, `operating_cost`, `pbt`, `tax`, `net_profit`, `minority_share`, `profit_attributable`, `dividends`, `eps`, `dps` (forecast columns) | Section 4. Reported years: Screener values; `nii`, `other_income_normal`, `operating_cost`, `tax`, `dividends` are sums of them |
| Balance Sheet | `total_assets`, `avg_assets`, `total_equity`, `other_liabilities`, `funding`, `deposits`, `borrowings`, `total_liabilities`, `investments`, `fixed_assets`, `other_assets`, `balance_check`, `asset_check` | Section 4 |
| Capital & Returns | `asset_growth`, `nii_ratio`, `other_income_ratio`, `expense_ratio`, `tax_rate_adj`, `minority_pct` (every year); `roe`, `roe_opening`, `roa`, `leverage`, `lev_bound`, `equity_shortfall`, `eps`, `dps`, `bvps`; bound block `lev_own_max`, `lev_own_bound`, `lev_limit` (column B) | Section 3 history ratios; section 4 returns and the leverage bound |
| Bank Build (with a build) | `advances`, `loan_growth`, `adv_share`, `nim`, `nii_ratio`, `cost_to_income`, `credit_cost`; `avg_advances`, `operating_income`, `opex`, `ppop`, `provisions`; reconciliation `calibration`, `ppop_build`, `ppop_reported`, `ppop_gap` (column B) | Section 5 |
| Cost of Equity | `ke_base`, `g_base`, `ke_off`, `ke`, `g`, `dy`, `roll`, `s`, `roll_stub` (column C) | Section 6: Ke, g, roll, roll^(1 - s) |
| Residual Income | table B:K (5 explicit, 5 fade): `book_open`, `profit`, `capital_charge`, `ri`, `growth_fade`, `factor_fade`, `df`, `pv`; column B: `share`, `sum_e`, `sum_f`, `tv`, `pv_tv`, `book0`, `equity`, `v_fy0`, `v_now`, `v_12m`, `tv_share`, `book_share`; with a sum of the parts `g_cost`, `g_ratio`, `g_book`, `g_profit`, `g_removed` | Section 6.1; section 7 (B', A') |
| Valuation Summary | section 0 (sum of the parts): `grp_gross`, `grp_disc`, `grp_value`, `grp_ps_today`, `grp_ps` (12 months), `grp_cost`, `grp_div`, `grp_ratio`, `grp_sigma`, `grp_pb_factor`, `grp_pe_factor` | Section 7 |
| Valuation Summary | sections 1 and 2, per `pb` / `pe`: history rows `_price`, `_den`, `_shares`, `_mult`, `_kept`; `_median`, `_mean`, `_sd`, `_current`, `_base`, `_bear`, `_bull`, `_base_used` (scaled in a sum of the parts); `bvps_12m`, `ntm_eps`, `pb_value`, `pe_value`, `_low`, `_high` (column C) | Sections 6.2 and 6.3 |
| Valuation Summary | section 3: `m_ri`, `m_pb`, `m_pe` (value B, weight C, weight used D, contribution E), `blend`, `subs` (E), `target`, `upside`, `etr`, `rating`, `weighted` (C) | Section 6.4 |
| Valuation Summary | section 4: `pc_pb`, `pc_roe`, `pc_co_roe`, `pc_implied`, `pc_own`, `pc_ratio`, `pc_max`, `pc_status`; section 5 (when consensus present): `cons_target`, `cons_nii_cr_fy1..2`, `cons_net_profit_cr_fy1..2`, `cons_eps_fy1..2`, `cons_upside` | Section 6.2 peer cross-check; Step 7 Model vs consensus (live model links, also on `Analyst Inputs` when sourced) |
| Scenarios | rows of `SCEN_KEYS`: stored bull B, base C, bear D; live E; `weighted`, `check`, `status`; `sens_ri`, `sens_target` grids, `sens_status` | Section 6.4. Columns B:D and the grids are values from the engine (grey) |
| Monte Carlo (when `--monte-carlo` / `EQUITY_AGENT_MONTE_CARLO=1`) | stored distribution stats (`p5`, `p10`, `p25`, `p50`, `p75`, `p90`, `p95`, `mean`, `std`, `prob_above_price`), live `check`, `price_check` and `status`, rating probabilities, sampled inputs, 30-bin histogram | `excel/bank_valuation_depth.py`; omitted when Monte Carlo is off |
| Checks | `bal`, `bal_rep`, `weights`, `order`, `snapshot`, `leverage`, `ke_g`, `a_growth` (+ `bb_calib`, `bb_ppop`, `bb_share`), `master`; credibility rows `tv`, `ri_mult`, `peer`, `sens`; `flags`, `company_flags` | Integrity checks; sections 4 and 8 |
| Cover Page | label in B, value in C | Live links: price, market cap, cost of equity, the three legs, target, upside, expected total return, rating, MODEL CHECKS, flag status; then sources, contents, flags, warnings |

Defined names: `Scenario` (Drivers!C4), `CostOfEquity`, `g`, `Target`, `Shares`.

Not formulas (decided when the workbook is built): which quarters anchor FY1 and whether a flow is anchored;
which fiscal years enter the P/B and P/E history; the half-year total assets, month-end prices, TTM earnings and
the latest net worth (reported figures, blue); the peer table; the scenario snapshot and the sensitivity grids.

For the PDF worker: every number a report needs is on `LenderResult`; the workbook adds none. `lender_map` gives
the cell of any figure for a cross-reference. A final render should pass the narrative's `flag_responses` to
`write_lender_model` (the Checks sheet then shows "answered").

## 13. Engine changes made with the workbook

| Change | Before | After | Numbers that move |
|---|---|---|---|
| Sign of the forecast `minority_share` line (`bank/forecast.py`) | `PAT x minority %` (positive), `profit_attributable = PAT - minority_share` | `-PAT x minority %` (Screener sign, as the reported years), `profit_attributable = PAT + minority_share` | Only that line: HDFCBANK FY27E 2,994.51 -> -2,994.51, FY31E 5,070.68 -> -5,070.68 (Rs Cr; `forecast.minority_share` in the research pack). Attributable profit, every valuation number and `tests/fixtures/lenders_snapshot.json` are unchanged |

## 14. Report, narrative and final render (`report/bank_builder.py`, `report/sections/bank_*.py`, `bank/narrative.py`)

`pipeline.analyse` catches the client's "bank layout" error (`exc.bank_layout`) and calls `analyse_lender`;
`pipeline.write_outputs`, `pipeline.summary_dict` and the CLI digest hand a `LenderResult` to the lender functions.
Nothing in the report computes a number of its own: `sections/bank_common.lender_metrics` only arranges reported
and forecast lines on the definitions of sections 3 and 4.

### 14.1 Report sections

The frame is the industrial report's (`ReportDoc`, front page layout and sidebar, contents and bookmarks, the
exhibit registry, `valuation.flags_block`, `appendix.disclosures`, the narrative sections of
`sections/research.py`, `technical.technical_view`). Lender sections, in order:

| Section | Module | Content (source on `LenderResult`) |
|---|---|---|
| Front page | `bank_front` | Headline, thesis points or the automatic summary, key financials (NII, other income, expenses, attributable profit, EPS, book value per share, P/E, P/B, ROE, ROA, yield), NII and ROE chart, the three legs to the target; sidebar with cost of equity / g |
| Story in charts | `bank_story` | Six charts: `nii_profit`, `roe`, `asset_growth`, `roa_tree`, `pb_band`, `asset_quality` (shareholding when Screener has no NPA series) |
| Quarterly results and asset quality | `bank_quarterly` | Last 8 quarters incl. gross and net NPA %, YoY growth chart (or the NPA chart when not yet drawn), FY1 = year to date + remaining quarters per flow (`drivers.flows`) |
| Financial analysis | `bank_financials.performance` | DuPont for a lender: NII + other income - expenses = PBT, - tax = ROA, x average leverage = ROE (all on average total assets) |
| Balance sheet, funding and leverage | `bank_financials.balance_sheet` | Structure table, leverage chart against `leverage_bound`, the bound table with the net-worth shortfall |
| Peer comparison | `bank_peers` | Peer P/B, P/E, ROE and medians; scatter of P/B against ROE; the cross-check in words |
| Forecasts vs history | `bank_forecasts` | Ratios: 10-year median, 3-year average, last year, FY1-FY5; summary forecast; driver table with bases; the bank build with its reconciliation; analyst inputs |
| Valuation | `bank_valuation` | Methods to target, sum of the parts (when supplied), cost of equity, residual-income bridge and table (section 6.1), P/B and P/E bands (6.2, 6.3), peer cross-check, Ke x g grids, football field, scenarios, change in estimates, flags |
| Technical view | industrial | Unchanged |
| Financial statements | `bank_statements` | Income statement, balance sheet, per-share data and ratios (5 reported + 5 forecast years; 4 or 3 reported years for the largest lenders so the figures fit) |
| Data notes | `bank_appendix` | Sources, classification, lender methodology, limits, warnings, narrative lint; then the industrial disclosures |

Not in a lender report: costs and working capital, capex and free cash flow, EV/EBITDA, the DCF, ROCE / ROIC.
Each chart has one key and is drawn once (`bank_common.lender_chart`); a later use prints "See Exhibit N".

### 14.2 Narrative validation and risk shocks

`narrative.check_narrative` passes a lender's tokens (`lender_tokens`), exhibit keys (`LENDER_THESIS_EXHIBITS`:
`nii_profit`, `roe`, `roa_tree`, `asset_growth`, `asset_quality`, `pb_band`, `leverage`, `peers_pb_roe`, `price`),
shock drivers and limits to `validate_narrative`. Everything else (citations, frameworks, flag responses, review,
lint) is the industrial validator.

Risk shock `{driver, delta, years}` (`lender_shocked_target`): the driver is pinned in every forecast year at its
base-case value (so the straight line to the anchor is unchanged), `delta` is added in the named years, then
`run_bank_forecast` and `compute_bank_valuation` (same valuation date, peers, group; no scenario extras) give the
shocked target. Impact = shocked target / target - 1.

| Driver | Unit | Largest \|delta\| | Available |
|---|---|---|---|
| `asset_growth` | fraction | 0.20 | always (loan growth with a build) |
| `nii_ratio` | fraction of average assets | 0.03 | always |
| `other_income_ratio` | fraction of average assets | 0.02 | always |
| `tax_rate`, `dividend_payout` | fraction | 0.15, 0.50 | always |
| `expense_ratio` | fraction of average assets | 0.03 | without a bank build |
| `cost_to_income` | fraction | 0.20 | with a bank build |
| `credit_cost` | fraction of average advances | 0.05 | with a bank build (moved on a copy of the build) |

`excess_return_share`, `minority_pct` and the balance-sheet shares are not shock drivers.

### 14.3 Final render and history

`--render`: `analyse_lender` (frozen cache, analyst inputs applied: bank build, bank group) -> `load_narrative` ->
`write_lender_outputs`. The workbook gets the narrative's `flag_responses` (Checks sheet: "answered"). Unless
`EQUITY_AGENT_NO_HISTORY` is set, the record

    {date, generated_at, symbol, company_type: "lender", price, price_date, target, rating, upside, latest_quarter,
     estimates: {FY1, FY2: {net_interest_income, profit_attributable, eps, bvps}}, analyst_inputs, guidance,
     promoter_pledge, flags: {model, company}, reviewed_by_human}

is appended to `<output>/history/<SYMBOL>.jsonl` after the outputs are written. `history.changes` picks the rows
from the record (`history.estimate_spec`: `LENDER_ESTIMATES` when the estimates carry `net_interest_income`), so
the change-in-estimates block, the coverage table's change column, the results-day note and the track record work
for a lender without a branch of their own.

### 14.4 Decisions taken in this run

| Decision | Why |
|---|---|
| The gate became an off switch (`EQUITY_AGENT_BANKS=0`) | Trivial to keep; a deployment that wants the old scope can have it |
| The client's bank-layout error carries `bank_layout = True`; only that error is handed to the lender model | An insurer in the industrial layout must keep its own rejection and must not be re-fetched as a lender |
| Risk shocks re-run the model (not estimates only) | The override mechanism of `drivers.Drivers.value` already pins a driver per year; the lender forecast and valuation are cheap to re-run |
| `expense_ratio` is the credit-shock driver without a build; `credit_cost` and `cost_to_income` with one | With a build the combined ratio is not used; without one credit cost does not exist in the model |
| Lender sections are their own modules. Three shared helpers changed, additively: `front._sidebar` prints "Cost of equity / g" for a lender (WACC for the rest), `research.thesis(chart_fn, exhibits)` and `charts.pe_band(decimals)` take optional arguments | Asked for; industrial output is unchanged (the defaults are the old behaviour) |
| Tables show 4 (3) reported years when total assets reach Rs 10 (50) lakh Cr | Seven- and eight-digit figures need wider columns (HDFC Bank, SBI) |
| A lender report does not contain the words DCF, EBITDA, EV/EBITDA, WACC, ROCE, ROIC, capex, working capital or free cash flow at all | Simplest proof that no industrial section leaked in; `tests/test_bank_report.py` asserts it on every lender PDF |
| Tests that used HDFCBANK as the rejected ticker use a synthetic insurer (`tests/coverage_helpers.py`) | A bank is no longer rejected; no insurer page is captured, the page is derived from the old HDFCBANK fixture with its classification rewritten |

