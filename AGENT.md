# Equity Research Agent - instructions for AI agents (Hermes, Claude, Codex, Cursor)

Use this repository when a user asks for an equity research report, financial model,
valuation or "dashboard like the Tesla model" for an **Indian listed company (NSE/BSE)**.
The tool builds every number from reported data. **You** (the host agent) write the
qualitative research and may adjust drivers, but only with sources.

## 1. Identify the NSE symbol

The tool needs the exact symbol used in the Screener.in URL
(`https://www.screener.in/company/<SYMBOL>/`). Examples: Tata Technologies `TATATECH`,
Asian Paints `ASIANPAINT`, Reliance Industries `RELIANCE`, Infosys `INFY`. If you are not
sure, look it up on nseindia.com or ask the user. US and other non-Indian stocks are not
supported; banks, NBFCs, insurers and financial holding / investment companies are rejected (exit code 3).

## 2. Step 1 - draft run

```bash
pip install -r requirements.txt          # first time only
python generate_equity_report.py --ticker <SYMBOL>
```

Writes to `output/`: the Excel model, a **draft** PDF (watermarked), `<SYMBOL>_summary.json`
and `<SYMBOL>_research_pack.json`.

## 3. Step 2 - research and write two files

Read `<SYMBOL>_research_pack.json`. It contains the model numbers, the **flags you must
answer** (`flags_to_answer`), peers, quarterly results, shareholding, technicals, the
`tokens` you may use in text, and the schemas (`narrative_schema`, `analyst_inputs_schema`).

Research the company from primary sources first (annual report, earnings-call transcripts,
investor presentations, exchange filings), then industry and news sources. Then write:

* `output/<SYMBOL>_narrative.json` (required): headline, at least three thesis points,
  company overview, business model, management, industry, market share, Porter's five
  forces (rating + evidence each), SWOT, PESTLE, ESG, risks (impact + mitigant),
  corporate actions, `flag_responses` for every high flag, and `sources`. Each thesis point
  may carry a one-sentence `summary` (used on page 1; otherwise `text` is used) and an
  `exhibit` chart key (`rev_ebitda`, `margins`, `fcf`, `roe`, `wc_days`, `peers_pe`, `price`,
  `quarterly_margin`, `revenue_build`, `segment_mix`, `cc_growth`, `peer_scatter`; listed with
  descriptions in the research pack under `narrative_rules.thesis_exhibits`) that puts a chart
  next to it. An unknown key fails validation. A chart already shown elsewhere is not drawn
  twice: the point prints "See Exhibit N" instead. `market_share` rows use one metric (it
  becomes the exhibit title) and are shares of the whole market, summing to 100% or less.
  Sections you leave out are left out of the PDF, but a framework you include must be
  complete: all 5 Porter forces, all 6 PESTLE factors, at least 3 points in every SWOT
  quadrant, and `esg` as an object with separate `environmental`, `social` and `governance`
  texts. An incomplete framework stops the render (exit 6). Each risk takes either a
  `shock` `{"driver": "sales_growth", "delta": -0.02, "years": ["FY27E", "FY28E"]}` (a driver
  key from the research pack's `drivers`, the change in its unit, the forecast years hit),
  for which the model re-runs and computes the impact on the target, or a plain
  `impact_on_tp_pct` (a fraction between -0.9 and 0.9), shown as an "analyst estimate".
  A risk that alone takes the target below the bear case raises the lint
  `RISK_IMPACT_EXCEEDS_BEAR`. Do not add the `review` block yourself: a human analyst who
  reviewed the report adds `{"reviewed_by", "role", "date"}`; without it the disclosures say
  "Not reviewed by a human analyst" and the PDF lists the narrative lint for the reviewer.
* `output/<SYMBOL>_analyst_inputs.json` (optional): per-year driver overrides (e.g.
  management growth guidance), terminal growth / RONIC, a peer list, sum-of-the-parts
  segment values, segment revenue shares and catalysts.
* `revenue_build` in the same file (recommended): a bottom-up revenue forecast on the
  sector template named in the research pack (`revenue_build.detected_template`,
  `required_kpis`). Consumer: per segment `revenue_cr` history plus `volume_growth` and
  `price_mix_growth` history and forecasts; growth = (1 + volume)(1 + price/mix) - 1.
  IT services: per segment `revenue_cr`, `usd_revenue_mn` (history only; the build grows it
  at cc growth + cross-currency) and `cc_growth`; once for the company, under
  `revenue_build.company_kpis`, `cross_currency`, `usdinr` (average rate), `headcount` and
  `revenue_per_employee_lakh` (history and forecasts); headcount x revenue per employee is a
  cross-check (lint above 5%). Autos: per segment (domestic, exports) `revenue_cr`, `units`
  and `revenue_per_unit_growth`. Multi-segment (symbols in `config/market.json`
  `multi_segment.symbols`, e.g. RELIANCE): per segment `revenue_cr`, `revenue_growth` and
  `ebitda_margin`; consolidated EBITDA = segments + eliminations (the base-year gap to
  reported EBITDA, held at its share), and the build sets the EBITDA margin (do not also
  override `ebitda_margin`). Its sum of the parts: every `sotp.segments[]` entry names a
  `build_segment` (each build segment once) with a sourced `multiple` (EV / NTM EBITDA) and
  `stake` (0-1); minorities are deducted as (1 - stake) x segment EV, not at book, and net
  debt once. Any other template: a segment with `"kind": "other"` (spares,
  services) takes `revenue_cr` and sourced `revenue_growth` only. Each KPI needs a `source`,
  at least 3 reported years (including the last one) and a value for every forecast year
  unless marked history only; segments must add up to reported revenue in the last reported
  year within 2%. The build replaces top-down growth (do not also override `sales_growth`).
  Without it the report says "Revenue build not provided; top-down growth used".

Writing rules (enforced or linted by `--render`):

1. Be specific to this company. Generic sector statements are not acceptable on their own.
2. Cite every fact with `[n]` matching `sources[].id` (each source: type, title, url or
   document, date). Unknown citations are errors.
3. Never type model numbers. Use tokens like `{{target_price}}`, `{{wacc}}`,
   `{{revenue_latest}}`. Unknown tokens are errors; uncited numbers produce lint warnings.
4. Change numbers only in `analyst_inputs.json`, each entry with a `source`. Entries
   without a valid source are rejected. Percentages are decimals (0.12, not 12).
5. Answer every high-severity flag in `flag_responses`: explain why the call stands, or
   fix the inputs and render again.

## 4. Step 3 - final render

```bash
python generate_equity_report.py --ticker <SYMBOL> --render
```

Re-uses the cached data (numbers do not move between draft and final), applies the analyst
inputs, validates the narrative and writes the final Excel, PDF and summary.

## 5. Read the result

Read `output/<SYMBOL>_summary.json`:

* `status`, `report_stage` (`draft` / `final`)
* `valuation.target_price`, `valuation.upside`, `valuation.expected_total_return`,
  `valuation.rating` (BUY / ADD / REDUCE / SELL; `verdict` is the same value),
  `valuation.target_method`, `valuation.weights`, `valuation.scenarios`
* `flags` and `high_flags_unanswered`
* `files.excel`, `files.pdf`, `files.research_pack`, `files.history` (final only)
* `change_in_estimates` (final only, null for the first report): `previous_date` and rows (FY1 /
  FY2 revenue, EBITDA, EPS, target, rating; old, new, change). Each final render appends one line
  to `output/history/<SYMBOL>.jsonl`; the report compares with the last report of an earlier date
  and plots the target and rating history over the share price. `EQUITY_AGENT_NO_HISTORY=1`
  switches history off (nothing read or written).
* `warnings`: data notes you must pass on to the user
* `narrative_lint` (final only): uncited numbers and `RISK_IMPACT_EXCEEDS_BEAR`; pass these on
  too, or fix the narrative and render again
* `risk_impacts` (per narrative risk: impact on the target, target if it happens, basis
  `model` or `analyst estimate`), `narrative_review` and `reviewed_by_human`

| Exit code | Meaning | What to do |
|---|---|---|
| 0 | Success | Share files, rating, target, return, flags and warnings |
| 2 | Symbol not found | Ask for the correct NSE symbol |
| 3 | Bank / NBFC / insurer / financial holding or investment company | Not supported yet |
| 4 | Screener data failed validation | Report the message; do not build numbers yourself |
| 5 | Network failure | Retry later |
| 6 | narrative.json / analyst_inputs.json invalid or missing | Fix the listed errors and run `--render` again |
| 1 | Unexpected error | Report the traceback |

## 7. Tool server (when you cannot run the CLI)

If you reach this project through its MCP tool server (`equity-agent-server`, see README "Tool server") instead of
a shell, the same two steps are tool calls. The contract above is unchanged: the same research pack, the same
`narrative.json` and `analyst_inputs.json` schemas and rules, the same exit codes. You pass the two files as
**content** (a JSON object or a JSON string), never as paths.

| Step | Tool call | Notes |
|---|---|---|
| 1 | `start_draft(ticker)` | Returns `job.job_id` at once. `started: false` means an existing job was returned (already running, or a draft from the last 24 hours); pass `refresh=true` for new data |
| | `job_status(job_id)` | Poll every few seconds until `status` is `done` or `failed`. A draft can take minutes |
| 2 | `get_research_pack(ticker)` | The research pack (section 3 above) |
| | `validate_inputs(ticker, narrative, analyst_inputs)` | Every error and lint without rendering, in about a second. Repeat until `valid` is true. Each entry in `narrative.errors` / `analyst_inputs.errors` would stop the render with exit code 6 |
| 3 | `start_render(ticker, narrative, analyst_inputs)` | Returns a job id; poll `job_status`. The render uses exactly what you pass: leave `analyst_inputs` out and none are applied |
| 4 | `get_summary_and_files(ticker)` | `summary` is `summary.json` (section 5). `files` lists the outputs; pass `include_content=["pdf", "excel"]` for base64 content, or download `GET /files/<TICKER>/<key>` with the same bearer token |

Rules for the server:

* Every tool result has `ok`. On `ok: false` read `error.code` and `error.message`; do not retry blindly.
  `rate_limited` means wait (the message says how long); `invalid_ticker` means ask the user for the NSE symbol.
* A failed job has `exit_code` and `error` (`code`, `type`, `message`). Use the exit-code table in section 5.
  `interrupted: true` means the server restarted: start the job again.
* One job per ticker at a time. If `start_render` returns `started: false`, your render was **not** started; wait
  for the job it returned and call `start_render` again.
* Send `Authorization: Bearer <token>` on every request. Never put the token in a narrative, a file or a reply.
* Pass `summary.warnings`, `flags`, `high_flags_unanswered` and `narrative_lint` on to the user, as with the CLI.

## 8. Method in one paragraph

FY1 comes from the reported quarters (year to date + last year's remaining quarters at the
YTD growth); years 2-5 glide to long-run growth and margin anchors (company history and
trimmed peer growth); a sourced revenue build replaces top-down growth. Capex is maintenance
+ growth at the 5-year sales-to-capital ratio. Bull / bear move growth, margin, capex, WACC,
terminal growth and the multiples. Valuation: 3-stage FCFF DCF from the valuation date (5
explicit years, 5 fade years toward g / RONIC, value-driver terminal value) rolled forward 12
months; P/E at current + 50% of the gap to the 5-year median on NTM EPS; EV/EBITDA at the
Tukey-trimmed peer median; weights 50 / 25 / 25 (config), or a sourced sum-of-the-parts
(required for the multi-segment list). Rating on expected total return: BUY >= 15%,
ADD >= 5%, REDUCE >= -5%, else SELL. Credibility checks flag, among others, a terminal value
above 75% of EV, DCF vs multiples more than 2x apart, |upside| above 40%, negative FCFF, a bear
case above the price, an FY1 below trailing revenue and a multi-segment company without a
sum of the parts; answer every high flag. Market inputs live in `config/market.json`; update
them when they go stale. The report is not investment advice.
