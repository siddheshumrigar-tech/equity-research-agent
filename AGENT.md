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
supported. Banks and NBFCs ("lenders") are supported through a lender model: the steps and files are the same,
the contract differs in the ways listed in section 3c. Insurers and financial holding / investment companies
(including investment companies that use Screener's bank layout) are rejected (exit code 3).

## 2. Step 1 - draft run

```bash
pip install -r requirements.txt          # first time only
python generate_equity_report.py --ticker <SYMBOL>
```

Writes to `output/`: the Excel model, a **draft** PDF (watermarked), `<SYMBOL>_summary.json`
and `<SYMBOL>_research_pack.json`. When results filings were supplied (section 3b) it also writes
`<SYMBOL>_analyst_inputs.draft.json`.

## 3. Step 2 - research and write two files

**By default step 2 runs as a team of agents: four researchers in parallel, one writer and one checker (section
3e).** This section is the contract every agent in the team follows.

Read `<SYMBOL>_research_pack.json`. It contains the model numbers, the **flags you must
answer** (`flags_to_answer`), peers, quarterly results, shareholding, technicals, the
`tokens` you may use in text, and the schemas (`narrative_schema`, `analyst_inputs_schema`).

Research the company from primary sources first (annual report, earnings-call transcripts,
investor presentations, exchange filings), then industry and news sources. The pack's `documents.items` lists
the links Screener.in has for the company (recent exchange announcements, annual reports, credit-rating
rationales, earnings-call transcripts, presentations and recordings; each with `type`, `title`, `date` or
`period`, `url`): start there. `scripted_download` says whether a plain scripted request to that host worked when
the sources were tested (`ok`, `blocked` such as tcs.com, or `untested`); open blocked links in a browser. Then write:

* `output/<SYMBOL>_narrative.json` (required): headline, at least three thesis points,
  company overview, business model, management, industry, market share, market sizing and
  value chain (see "Market sizing and value chain" below), Porter's five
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
  segment values, segment revenue shares and catalysts; plus two records that change no number,
  `guidance` and `promoter_pledge` (section 3a).
* `revenue_build` in the same file (recommended): a bottom-up revenue forecast on the
  sector template named in the research pack (`revenue_build.detected_template`,
  `required_kpis`). Consumer: per segment `revenue_cr` history plus `volume_growth` and
  `price_mix_growth` history and forecasts; growth = (1 + volume)(1 + price/mix) - 1.
  IT services: per segment `revenue_cr`, `usd_revenue_mn` (history only; the build grows it
  at cc growth + cross-currency) and `cc_growth`; once for the company, under
  `revenue_build.company_kpis`, `cross_currency`, `usdinr` (average rate), `headcount` and
  `revenue_per_employee_lakh` (history and forecasts); headcount x revenue per employee is a
  cross-check (lint above 5%). Autos: per segment (domestic, exports) `revenue_cr`, `units`
  and `revenue_per_unit_growth`. Pharma: per geography (India, US, rest of world; API as its
  own segment or `"kind": "other"`) `revenue_cr`, `volume_growth` (base business),
  `price_growth` (price change of the base business; for the US the price erosion, a negative
  number; for a segment reported in rupees it includes the currency effect, say so in the
  source) and `new_launch_contribution` (growth points from new launches and introductions,
  net of lost exclusivities); growth = (1 + volume)(1 + price) - 1 + new launches. Cement: per
  segment `revenue_cr`, `volume_mt` (million tonnes) and `realisation_per_tonne` (Rs);
  growth = volume x realisation / last year's - 1; once for the company, under
  `revenue_build.company_kpis`, `capacity_mt` and `ebitda_per_tonne`. Three lints: segment
  volume above capacity, EBITDA per tonne x volume / revenue more than 3 points away from the
  model's EBITDA margin (override `ebitda_margin` with a source if the per-tonne view is
  right), and volume x realisation / 10 more than 2% away from segment revenue in the last
  reported year. Capital goods and defence (order-book driven): per segment `revenue_cr`,
  `order_book_cr` (closing order book, history only), `order_inflow_cr` and
  `execution_rate` (revenue / opening order book); revenue = opening order book x execution
  rate and the build rolls the order book forward every year (closing = opening + inflow -
  revenue). Lints: an execution rate above 100%, a negative order book, book-to-bill (inflow /
  revenue) outside 0.3-3.0, and a reported order book that does not follow the roll-forward
  within 5% (cancellations or revaluation). Bull / bear add the growth offset to revenue; the
  order book shown is the base case. Metals: per segment `revenue_cr`, `volume_mt`,
  `price_deck` (a commodity price per year in Rs per tonne, history and forecast, with the
  deck's source; convert a US$ deck at the deck's own exchange rate) and `realisation_factor`
  (segment revenue per tonne / deck price: premium, product mix, discounts); growth = volume x
  deck x factor / last year's - 1, with the same 2% level lint as cement. For metals only,
  bull and bear move the price deck by +/-10% (`config/market.json`
  `scenarios.price_deck_stress`) in every forecast year instead of adding 3 points to revenue
  growth (a segment of kind `other` and the history are not moved); margin, capex, WACC and
  multiples move as for every company. Multi-segment (symbols in `config/market.json`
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
   fix the inputs and render again. This includes high **company** flags (section 3a).

**Source types.** `sources[].type` in the narrative and `source.type` in every analyst input is one of
`annual_report`, `concall`, `investor_presentation`, `exchange_filing`, `news`, `website`, `regulator`,
`industry_report`, `other`, `channel_check` and `expert_call`; each source also needs a title, a url or document
reference and a date (YYYY-MM-DD). `channel_check` (dealers, distributors, customers, suppliers) and `expert_call`
(an industry expert or former employee) record primary research you or the user did; they are validated, cited and
listed like any other source, and the disclosures then add a sentence that some facts come from channel checks or
expert calls, cannot be checked against public documents and use no material non-public information. **An expert
call must not carry material non-public information** (SEBI (Prohibition of Insider Trading) Regulations, 2015):
never record unpublished results, orders, guidance or deals from a current insider. Give the document reference
(for example "Expert call notes, 2026-11-12, former plant head") instead of a url when there is none, and never a
person's private contact details.

**Market sizing and value chain (optional).** The engine cannot size a market, so these two blocks come only from
sourced research:

```json
"market_sizing": {"text": "How the market is defined and what drives it [3]",
                  "markets": [{"market": "India installed solar capacity", "level": "TAM",
                               "metric": "GW installed (grid-scale and rooftop)", "base_year": "FY26",
                               "base_value": 150.26, "target_year": "2030", "target_value": 280,
                               "source_ids": [3, 4]}]},
"value_chain": {"text": "Where value is captured [5]",
                "stages": [{"stage": "Solar cell", "description": "What happens here and the company's position [1]",
                            "company_role": "partial", "key_players": ["Company A", "Company B"]},
                           {"stage": "Module", "description": "... [1]", "company_role": "present"}]}
```

* `market_sizing.markets[]`: `level` is `TAM`, `SAM` or `SOM`; `base_year` and `target_year` are `FY30` or `2030`;
  `base_value` > 0; a `target_year` must come after `base_year` and needs a `target_value` > 0 (a target value needs
  a target year). `source_ids` lists at least one `sources[].id`, and every id must exist. Take every value from
  the cited research and keep its unit and scope in `metric`; never estimate a market size yourself. The engine
  computes only the CAGR between base and target; the first row's metric becomes the exhibit title ("Market size").
* `value_chain.stages[]`: at least 2 stages, each with `stage`, `description` and `company_role` (`present`,
  `partial` or `absent`); `key_players` is optional (a text or a list of names). Descriptions cite `[n]`.
* `text` and descriptions go through the same token, citation and number checks as every other section. Both blocks
  are exhibits in "Industry and competitive position" (also for lenders). An invalid block stops the render (exit 6).

## 3a. Flags, guidance and promoter pledge

**Two families of flags.** Every flag in `flags_to_answer`, `all_flags` and `summary.flags` has a `category`:

* `model`: the flag questions the model (terminal value share, DCF vs multiples, bear case above the price, ...).
  Answer by defending the inputs or changing them.
* `company`: the flag questions the company's earnings quality or governance. Answer with the **cause**, from
  primary sources. The codes are also listed in `flag_categories.company_flags` (pack) and
  `flags_by_category.company` (summary).

High company flags are in `flags_to_answer` and need a `flag_responses` entry exactly like high model flags; medium
ones are shown to the reader and need no answer. Thresholds are in `config/market.json` under `checks.company`.

| Code | Medium | High | What to check |
|---|---|---|---|
| `CASH_CONVERSION_WEAK` | CFO / EBITDA below 60% in 3 of the last 5 years | 4 or 5 of the 5 years, or 5-year CFO below 40% of EBITDA | Working capital build, taxes paid, revenue recognised ahead of cash |
| `RECEIVABLES_STRETCHING` | Receivable days up more than 20% over 2 years while 2-year revenue growth slowed (not below 15 days of sales) | Up more than 40% and at least 30 days of sales | Credit terms, customer mix, late collections |
| `PROMOTER_STAKE_FALLING` | Promoter holding down in 3+ consecutive quarters (at least 0.5 points in total), or down more than 2 points over 4 quarters | Down more than 5 points over 4 quarters, or both rules met | The cause. Benign: an offer for sale to meet the minimum public shareholding, or dilution from a share issue (QIP, preferential issue, merger, stock options). A market sale by the promoter is the case that matters |
| `OTHER_INCOME_DEPENDENCE` | Other income (excluding exceptional items) above 25% of profit before tax in each of the last 2 years | Above 50% in both years | What the other income is and whether it recurs |
| `PROMOTER_PLEDGE` | Pledged share of the promoter holding above 10%, or up by 2% of the holding or more | Above 25%, or above 10% and rising | What the borrowing funds; the lender's cover |
| `ALTMAN_DISTRESS` | Altman Z (or Z'') in the distress zone in the latest year | Distress in each of the last 2 years | Which component drives it (Scores sheet, or `scores.series` in the research pack): thin working capital, losses, leverage; refinancing and covenants |
| `BENEISH_MANIPULATION` | Beneish M above -1.78 in the latest year | Above -1.78 in each of the last 2 years | The index that moved (receivables, margins, soft assets, accruals); revenue recognition and capitalised costs in the annual report |
| `OHLSON_DISTRESS` | Ohlson bankruptcy probability 50% or more in the latest year | 50% or more in each of the last 2 years | Losses, liabilities against assets, liquidity; debt maturities and funding |
| `ACCRUALS_HIGH` | Sloan accruals ratio above +10% in the latest year | Above +25%, or above +10% in each of the last 2 years | Why profit ran ahead of cash: working-capital build, other assets, capitalised items |
| `MONTIER_CSCORE_HIGH` | Montier C 5 or more in the latest year (receivable days, inventory days and other assets count only a rise of at least 1 day) | 5 or more in each of the last 2 years | The triggered tests (profit vs CFO, receivable and inventory days, other assets, depreciation rate, asset growth) and whether acquisitions explain them |
| `PIOTROSKI_WEAK` | Piotroski F 2 or less in the latest year | Never | Which tests failed (profit, cash flow, leverage, liquidity, dilution, margin, turnover) |

**Promoter pledge (you supply it).** Screener has no pledge figure, so the engine checks `PROMOTER_PLEDGE` only
when `analyst_inputs.json` carries a sourced entry. Look the figure up in the exchange shareholding-pattern filing:

```json
"promoter_pledge": {"pledged_share": 0.12, "as_of": "2026-09-30",
                    "previous_share": 0.08, "previous_as_of": "2026-06-30",
                    "source": {"type": "exchange_filing", "title": "Shareholding pattern, Sep 2026",
                               "url": "https://...", "date": "2026-10-21"}}
```

`pledged_share` = pledged promoter shares / promoter shares, a decimal between 0 and 1. `previous_share` and
`previous_as_of` are optional (they let the flag see a rise). Supply 0 when the filing shows no pledge. The entry
changes no number.

**Guidance record.** Record what management guided in `analyst_inputs.json`. It changes no number; each final
render stores it in `output/history/<SYMBOL>.jsonl` (`guidance`), and a later version scores it against reported
figures. It is listed in the workbook (Analyst Inputs sheet, "Changes the model: no") and in the PDF drivers
appendix as a record.

```json
"guidance": [
  {"id": "g1", "metric": "revenue_growth", "period": "FY27", "low": 0.10, "high": 0.12, "unit": "pct",
   "date_given": "2026-10-15",
   "source": {"type": "concall", "title": "Q2 FY27 earnings call", "url": "https://...", "date": "2026-10-15"}},
  {"metric": "other", "label": "Store openings", "period": "FY27", "value": 120, "unit": "stores",
   "date_given": "2026-10-15", "source": {"type": "investor_presentation", "title": "...", "url": "https://...",
                                          "date": "2026-10-15"}}
]
```

* `metric`: `revenue_growth`, `ebitda_margin`, `tax_rate` (unit `pct`, decimals), `capex` (`cr` or
  `pct_of_revenue`), `revenue`, `ebitda`, `net_profit` (`cr`). These are scoreable. `other` needs a `label` and a
  free-text `unit`; it is stored and marked not scoreable.
* `period`: a fiscal year (`FY27` or `FY27E`), a quarter (`Q3 FY27`), a half (`H1 FY27`) or nine months (`9M FY27`).
* Give either `value` or a `low` / `high` range. `date_given` is the date management said it (YYYY-MM-DD).
* `id` is optional (`g1`, `g2`, ... by position). `note` is optional. `source` is required.
* A driver override that rests on guidance may name `"guidance_id": "g1"` instead of repeating the `source`. For a
  full-year point value of `revenue_growth`, `ebitda_margin` or `tax_rate` it may also leave out `years` (the guided
  value is used for that year); for a range, give `years` with the value you chose.

## 3b. Segment filings and the draft analyst inputs

The engine reads the segment table (revenue, result, assets and liabilities by segment) from the XBRL file of a
results filing, but it cannot find the filings: the exchange listing pages refuse scripts. You supply them.

1. Open the company's results on nseindia.com (Corporate filings > Financial results for periods up to December
   2024, Integrated filing > Financials from March 2025). Take the XBRL link of the **consolidated fourth-quarter**
   filing of each of the last three years (the fourth-quarter file holds the full year); use standalone files only
   when the research pack says `company.consolidated` is false. Links look like
   `https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_<...>_WEB.xml`.
2. Run the draft with them (a downloaded `.xml` path works as well as a URL):

```bash
python generate_equity_report.py --ticker <SYMBOL> --fetch-filing <url1> --fetch-filing <url2> --fetch-filing <url3>
```

   The files are kept in `cache/<SYMBOL>/filings/` and read on every later run. They change no number.
3. Read `segments_reported` in the research pack: the history by fiscal year with the filing each year came from,
   and `detection` (whether the latest year has two or more segments of at least 10% of segment revenue).
   `detection.multi` reports what the company files; it does **not** make the company multi-segment in the model
   (an IT company files its verticals as segments). The model's multi-segment list is `config/market.json`
   `multi_segment.symbols`; `multi_segment.auto_detect` (off by default) lets detection supplement it for sectors
   without a template of their own.
4. When segment history was found the engine writes `output/<SYMBOL>_analyst_inputs.draft.json` (also in the pack
   under `analyst_inputs_draft.content`): a `revenue_build` on the detected template with every segment's
   `revenue_cr` history filled and sourced to the filings, every other KPI and every forecast empty, and a
   `_draft` block with a `todo` list and the `reconciliation` of the segment total with reported revenue per year.
   * **The engine never reads the draft.** A path ending in `.draft.json` is refused, and any analyst inputs that
     still carry `draft` or `_draft` fail validation (exit 6).
   * Complete it: fill the missing KPIs and forecasts with sources, check every pre-filled figure against the
     filing, delete `draft` and `_draft`, set `prepared_by` and `as_of`, and save it as
     `<SYMBOL>_analyst_inputs.json`. That is the confirmation.
   * Figures are copied as filed. Segment revenue is gross of inter-segment sales and, for some companies, of
     taxes collected; when `_draft.base_year_reconciles` is false (RELIANCE: 24% above reported revenue) replace
     `revenue_cr` with net external segment revenue from the annual report, or the build will be rejected by the
     2% rule. Segment result is profit before tax and finance costs, not EBITDA; it is given under each
     segment's `_reported` for reference only.
   * No draft is written without segment history (single-segment filers, no filings supplied) or when your
     analyst inputs already hold a revenue build.

These lints check a revenue build and are passed on in `summary.warnings` (they never block a render):
`Revenue build history: ...` when the growth implied by a segment's historical KPIs differs from its reported
revenue growth by more than 2 points in any year (also when a reported order book does not follow opening + inflow
- revenue), `Revenue build level check: ...` (cement, metals: volume x realisation against segment revenue),
`Revenue build check: ...` (a template check outside its range: cement utilisation and EBITDA per tonne, capital
goods execution rate, order book and book-to-bill), and `Revenue build currency check: ...` (IT services) when
US$ revenue x average USD/INR differs from rupee revenue by more than 2% in the base year. Fix the series or
explain the gap to the user.

## 3c. Banks and NBFCs (lenders)

The research pack of a lender says so: `company.company_type` is `"lender"`, `company.lender_type` is `"bank"` or
`"nbfc"`, and `summary.company_type` is `"lender"`. Read `how_to_use`, `writing_rules`, `narrative_schema`,
`narrative_rules`, `analyst_inputs_schema` and `analyst_inputs_rules` in the pack: they are the lender versions and
are complete, so both files can be written from the pack alone. Everything in sections 2 to 5 applies, except:

**What the model is.** Forecast: total assets (a growth driver), net interest income, other income and ONE combined
expense ratio (operating costs, provisions and depreciation), each as a share of average total assets; net worth
grows with retained profit; funding is the balancing item. Valuation: residual income (60% for a bank, 50% for an
NBFC), the lender's own five-year price to book (25% / 20%) and its own P/E (15% / 30%). There is no revenue,
EBITDA, free cash flow, WACC, DCF or EV/EBITDA. Formulas: `docs/upgrade/bank-model.md`.

**Tokens.** Use only the tokens in the pack's `tokens`. Shared names mean the same (`{{target_price}}`,
`{{rating}}`, `{{price}}`, `{{upside}}`, `{{expected_total_return}}`, `{{cost_of_equity}}`, `{{beta}}`,
`{{terminal_growth}}`, `{{pe_value}}`, `{{current_pe}}`, `{{target_pe}}`, `{{roe}}`, `{{eps_latest}}`,
`{{bull_value}}`, `{{base_value}}`, `{{bear_value}}`, `{{latest_fy}}`, `{{fy1}}`, the return and holding tokens).
Lender tokens: `{{lender_type}}`, `{{residual_income_value}}`, `{{residual_income_value_12m}}`, `{{pb_value}}`,
`{{subsidiaries_value}}`, `{{current_pb}}`, `{{median_pb}}`, `{{target_pb}}`, `{{book_value_per_share}}`,
`{{interest_earned_latest}}`, `{{net_interest_income_latest}}`, `{{net_profit_latest}}`,
`{{attributable_profit_latest}}`, `{{net_worth_latest}}`, `{{total_assets_latest}}`, `{{roa}}`, `{{leverage}}`,
`{{nii_to_assets_latest}}`, `{{expense_ratio_latest}}`, `{{asset_growth_fy1}}`, `{{asset_growth_long_run}}`,
`{{nii_to_assets_long_run}}`, `{{expense_ratio_long_run}}`, `{{roe_fy1}}`, `{{roe_final}}`, `{{net_profit_fy1}}`,
`{{net_profit_fy2}}`, `{{eps_ntm}}`, `{{gross_npa_latest}}`, `{{gross_npa_quarter}}`. Industrial tokens
(`{{revenue_latest}}`, `{{ebitda_latest}}`, `{{wacc}}`, `{{dcf_value}}`, `{{ev_ebitda_value}}`, `{{roic}}` ...)
are unknown tokens for a lender and stop the render.

**Thesis exhibit keys** (`narrative_rules.thesis_exhibits`): `nii_profit`, `roe`, `roa_tree`, `asset_growth`,
`asset_quality`, `pb_band`, `leverage`, `peers_pb_roe`, `price`. The industrial keys (`rev_ebitda`, `margins`,
`fcf`, `wc_days`, `peers_pe`, `quarterly_margin`, `revenue_build`, `segment_mix`, `cc_growth`, `peer_scatter`)
fail validation.

**Risks.** A `shock` re-runs the lender model (forecast, residual income, price to book and P/E) with one driver
moved in the named forecast years; every other driver and year keeps its value. The accepted drivers, their units
and the largest change are in `narrative_rules.risk_shock_drivers`:

| Driver | What it is | Largest change |
|---|---|---|
| `asset_growth` | Growth in total assets (loan growth with a bank build) | 0.20 |
| `nii_ratio` | Net interest income / average total assets | 0.03 |
| `other_income_ratio` | Other income / average total assets | 0.02 |
| `expense_ratio` | Operating costs and provisions / average total assets. Without a bank build this is the only way a credit shock enters. Not accepted with a bank build | 0.03 |
| `cost_to_income` | Only with a bank build | 0.20 |
| `credit_cost` | Provisions / average advances. Only with a bank build | 0.05 |
| `tax_rate`, `dividend_payout` | | 0.15, 0.50 |

All are fractions: `{"driver": "expense_ratio", "delta": 0.003, "years": ["FY27E", "FY28E"]}` raises costs and
provisions by 0.3% of average total assets in two years. A plain `impact_on_tp_pct` works as for other companies.

**Analyst inputs.** `driver_overrides`, `revenue_build`, `sotp`, `peers` and `segments` are rejected for a lender
(exit 6, with the reason). `terminal.growth` (not `terminal.ronic`), `catalysts`, `guidance` and `promoter_pledge`
work as usual; for a lender only `net_profit` and `tax_rate` guidance is scored. Two lender blocks:

* `bank_build` (optional, recommended): replaces the automatic core drivers. `basis` must be the view the model
  uses (`lender.view_modelled` in the pack: `consolidated` or `standalone`). KPIs under `kpis`, each with a
  `source`, a `history` of at least 3 reported years including the last (`{"FY24": ..., "FY25": ..., "FY26": ...}`)
  and a value for every forecast year:

  | KPI | History | Forecast field | Unit |
  |---|---|---|---|
  | `advances` | Year-end advances | `growth` (loan growth) | Rs Cr; growth as a decimal |
  | `net_interest_margin` | Reported NIM | `forecast` | Decimal (0.035) |
  | `cost_to_income` | Operating costs / (net interest income + other income) | `forecast` | Decimal |
  | `credit_cost` | Provisions / average advances | `forecast` | Decimal |

  Optional `info` items (history and source only; they change no number): `casa_ratio`, `capital_adequacy`,
  `slippages`. The base year must reconcile with the reported figures or the run stops with exit 6 and says which
  check failed: advances 30%-100% of total assets; NIM x average total assets against reported net interest income
  within a calibration of 0.70-1.10 (NIM is quoted on interest-earning assets); pre-provision profit from the
  build within 5% of reported profit before tax and exceptional items + credit cost x average advances. With a
  build, bull / bear stress cost to income (-/+ 2 points) and credit cost (x 0.75 / x 1.5) separately, and the
  flag `LENDER_CORE_FORECAST` goes away.
* `bank_group` (for a bank with large subsidiaries; needed to clear the high flag `BANK_GROUP_NO_SOTP`, raised
  when consolidated attributable profit exceeds standalone attributable profit by more than 1.5%):
  `investment_in_subsidiaries_cost_cr`, `subsidiary_dividends_cr` (the last reported year) and
  `holding_company_discount`, each `{"value", "source"}`, and `subsidiaries[]` with `name`, `stake` (0-1),
  `listed`, `value_cr` (the value of 100% of the subsidiary: its market capitalisation on the valuation date when
  listed; a sourced estimate with `method` when unlisted) and `source`. For a listed subsidiary you may give its
  NSE `symbol` (e.g. `"HDFCLIFE"`, `"SBILIFE"`) instead of `value_cr`: the engine reads the market cap from its
  Screener page (cache, or live; offline with no cached page the run stops with exit 5, it never guesses) and
  notes it in the source. The bank is then valued on Screener's STANDALONE figures: the cost comes out of net
  worth, the dividends out of profit (never more than the year's forecast other income), the bank's own multiples
  are scaled to the bank alone (on the current P/B's net worth and the current P/E's earnings), and the
  subsidiaries are added at stake x value x (1 - discount), rolled forward 12 months with the residual-income
  factor (1 + Ke - dividend yield). Worked, sourced examples: `tests/fixtures/lenders_real/`. A `bank_build` supplied with a `bank_group` must be on the
  `standalone` basis and its history years are checked against the standalone view's kept years (pre-window
  Screener years outside the trailing 5-year window that fail accounting identities, such as SBIN standalone
  FY17-FY18, are dropped automatically with a warning).
* `consensus` (optional, comparison only — never changes the base forecast, target or rating): Yahoo Finance
  analyst consensus (`targetMeanPrice`, `numberOfAnalystOpinions`, current/next fiscal year EPS matched on
  year-ago EPS) is read automatically from `market.consensus` when present. To supply or override street targets
  and lender estimates (`net_interest_income`, `profit_attributable`, `eps`), add a sourced `consensus` block in
  `<SYMBOL>_analyst_inputs.json` using either flat keys (`target_price`, `target_low`, `target_high`,
  `analyst_count`, `rating`, `as_of`, `fy1_nii_cr`, `fy2_nii_cr`, `fy1_net_profit_cr`, `fy2_net_profit_cr`,
  `fy1_eps`, `fy2_eps`, `source`) or `estimates: {"FY27": {"nii_cr", "net_profit_cr", "eps"}}`. Each sourced
  figure overrides market data row by row.
* **Monte Carlo (`--monte-carlo` / `EQUITY_AGENT_MONTE_CARLO=1`).** Off by default; when enabled, runs 2,000
  seeded draws around the base lender forecast (`asset_growth`, `nii_ratio`, `other_income_ratio`,
  `expense_ratio` calibrated from historical SD clamped to `bank.monte_carlo.sd_bounds`, plus `cost_of_equity`),
  discarding non-positive targets (`valid_trials`) and writing the stored `Monte Carlo` sheet, PDF exhibit, and
  `monte_carlo` block in `summary.json` and `research_pack.json` without changing the target or rating.

**Flags** (answer every high one in `flag_responses`; thresholds in `config/market.json` under `bank`):

| Code | Family | Severity | Meaning |
|---|---|---|---|
| `RI_MULTIPLES_DIVERGENCE` | model | high | Residual income and the average of the price-to-book and P/E values are more than 2x apart |
| `METHOD_NOT_MEANINGFUL` | model | high (`residual_income`) / medium (`pb`, `pe`) | A valuation leg is not positive and is excluded from the blend (when no leg is positive or the target <= 0, the run stops with exit 4) |
| `EXTREME_UPSIDE`, `BEAR_ABOVE_PRICE`, `SCENARIO_ORDER` | model | high | As for other companies |
| `BANK_GROUP_NO_SOTP` | model | high | A bank group valued on consolidated figures; supply `bank_group` or explain |
| `CONSENSUS_GAP` | model | medium / high | Model target is >= 20% from street consensus (medium), or >= 35% with >= 5 analysts (high); explain what the model assumes vs the street |
| `FORECAST_LEVERAGE` | model | medium; high above the absolute ceiling | The forecast needs more leverage than the bound; the message states the net-worth shortfall |
| `LENDER_CORE_FORECAST` | model | medium | No bank build: provisions are inside the expense ratio, which understates a credit shock |
| `ANCHOR_VS_RECENT` | model | medium / high | Individual anchor ratios (`nii_ratio`, `other_income_ratio`, `expense_ratio`) or combined pre-tax ROA diverge from the last 3 years |
| `PB_PEER_DIVERGENCE`, `LENDER_PEERS_MISSING` | model | medium / low | Own price to book against peers adjusted for ROE |
| `ROE_BELOW_COE_PREMIUM` | company | medium; high when persistent | ROE below the cost of equity while the stock trades above book |
| `GROSS_NPA_RISING` | company | medium / high | Gross NPA % rising over the last 4 to 8 quarters |
| `PROMOTER_STAKE_FALLING`, `PROMOTER_PLEDGE` | company | as for other companies | |

**What to research for a lender** (none of it is on Screener; cite it): advances and their mix, deposits and CASA,
net interest margin, cost to income, credit cost, slippages and provision coverage, capital adequacy, and for a
group the subsidiaries. Say in the narrative when the report runs on the automatic core. The Excel workbook
includes an executive `Dashboard` sheet (all live formulas and four charts) right after `Cover Page`.

**Result.** `summary.json` has the usual keys plus `company_type` and `lender` (classification, view modelled,
history ratios, anchors, leverage bound, asset quality, the bank build with its reconciliation, group detection and
the sum of the parts). `valuation` has `residual_income_value_12m`, `pb_value`, `pe_value`, `core_value`,
`subsidiaries_value` and the lender `weights`; `estimates` and the history record hold FY1 / FY2
`net_interest_income`, `profit_attributable`, `eps` and `bvps`. A sample pair of files (labelled as a sample, not
research) is in `tests/fixtures/agent/AUBANK_narrative.json` and `AUBANK_analyst_inputs.json`.

## 3d. Valuation depth: optional sourced inputs

**Growth that needs no growth capex (`non_capex_growth`).** The model sizes growth capex as the increase in
revenue / the 5-year sales-to-capital ratio, for all revenue growth. When part of a year's growth is acquired (a
business already bought and paid for, so the price is on the reported balance sheet) or price-driven (a commodity
price, a tariff or price increase), say so with a sourced driver override; that part is taken out of the
growth-capex base for the year (maintenance capex still grows with revenue):

```json
{"driver": "non_capex_growth", "years": {"FY27": 0.20},
 "rationale": "Revenue of X, acquired in June 2026 for Rs 1,200 Cr in cash, about 20 points of FY27 growth",
 "source": {"type": "exchange_filing", "title": "...", "url": "...", "date": "2026-06-15"}}
```

The value is points of that year's revenue growth as a decimal (0.20 = 20 points), between 0 and 1. Do not use it
for an acquisition that is not yet paid for. The medium flag `CAPEX_STEP_UP` tells you when to look: a forecast year's
capex is more than 3x the average of the last 3 reported years and no such input is given. If the capacity really
must be built, leave the input out and say why in the narrative.

**Scenario multiples of a sum of the parts.** With a sum of the parts on the multi-segment build
(`sotp.segments[].build_segment`), the bull and bear cases apply the scenario's NTM segment EBITDA and move every
segment multiple by +15% / -15% (`config/market.json` `scenarios.sotp_multiple_stress`). When you have a sourced
view of a segment's range (for example the trading range of its listed peers), add `multiple_bull` (at least the
base multiple) and `multiple_bear` (positive, at most the base multiple) to that segment's entry; they replace the
percentage for that segment and are covered by the entry's `source`. The base case and the target do not change.

**Consensus (`consensus`).** The engine fetches Yahoo Finance analyst data with the market data when it can
(target, analyst count, recommendation, EPS and revenue for two fiscal years; no EBITDA) and shows the model next
to it. Consensus never changes a model number. If you have a better or newer source, or EBITDA estimates, add a
sourced block to `analyst_inputs.json`; every figure you give replaces the market-data figure for that row:

```json
"consensus": {"as_of": "2026-11-30", "target": 3400, "target_low": 2900, "target_high": 4100, "analysts": 38,
              "rating": "buy",
              "estimates": {"FY27": {"revenue_cr": 293000, "ebitda_cr": 78000, "eps": 154.0},
                            "FY28": {"revenue_cr": 307000, "eps": 161.0}},
              "source": {"type": "other", "title": "...", "url": "https://...", "date": "2026-11-30"}}
```

Give a `target` or at least one estimate; years are forecast years (`FY27`), amounts in Rs Cr, EPS in Rs.

**Quarterly consensus (`consensus.quarters`).** The earnings preview and recap (section 5) compare a quarter with
the consensus only when this block carries it: a map from a quarter label (month and year, `"Dec 2026"`) to
`{revenue_cr, ebitda_cr, eps}`, validated like `estimates` and covered by the block's `source`. Quarters count
toward "a target or at least one estimate". Yahoo is not used for quarters (it does not name the quarter).

```json
"consensus": {"as_of": "2026-12-20",
              "quarters": {"Dec 2026": {"revenue_cr": 74500, "ebitda_cr": 19800, "eps": 38.5}},
              "source": {"type": "news", "title": "...", "url": "https://...", "date": "2026-12-20"}}
```

Add it only with a dated public source for that quarter (a published poll or estimate), and never back out a
figure from a "missed estimates by X%" headline. Without it the note says "No quarterly consensus on record" and
the consensus columns are n/a; that is not an error.
`CONSENSUS_GAP` (low above 15%, medium above 30%) tells you when the model target is far from the street: say in
the narrative what the model assumes that the street does not. Do not move inputs just to close the gap.

**Monte Carlo.** Add `--monte-carlo` to the draft and the render command (or set `EQUITY_AGENT_MONTE_CARLO=1`)
to get the distribution of the 12-month target around the base case (2,000 draws on revenue growth, EBITDA
margin, capex, WACC and terminal growth; fixed seed). It is a stored result shown in the PDF, the workbook
("Monte Carlo" sheet, labelled as a snapshot) and `summary.json`; it never changes the target or the rating.

## 3e. Step 2 as a team (default)

Run step 2 as three phases, each with its own agent. In blind tests on HINDUNILVR, TCS and SBIN (December 2026) the
team's report ranked first in all five comparisons (42-43 of 45 points against 30-36 for one agent, with or without a
longer research brief). It costs about 3.5 times the credits of one agent and takes about twice as long (about 45
minutes per report).

**Working folder:** `<output>/research/<SYMBOL>/`, where `<output>` is the step-1 output folder (`output/` by
default). First copy `<SYMBOL>_research_pack.json` there as `research_pack.draft.json`: `--render` overwrites the pack,
and the checker needs the draft `flags_to_answer`.

1. **Researchers (four, in parallel).** Each reads the research pack and this file, researches one area and writes
   notes to `notes/<file>` in the working folder:

   | Notes file | Area |
   |---|---|
   | `business-segments.md` | Business and segments, segment revenue and the KPIs for the revenue build (`revenue_build.detected_template`, `required_kpis`); for a lender advances, NIM, cost to income, credit cost, CASA, capital adequacy and subsidiaries with stakes and values for `bank_group`. Management guidance and its track record |
   | `industry-peers.md` | Industry size, growth and structure, regulation, market share, competitors and peers, evidence for every Porter force and PESTLE factor |
   | `governance-flags.md` | Management and board, capital allocation, governance and ESG. The cause of every flag in `flags_to_answer` and `all_flags`, from primary sources. Promoter holding and pledge from the shareholding-pattern filing |
   | `risks-catalysts-news.md` | Risks, each with a proposed shock on a driver from the pack (`drivers`; for a lender `narrative_rules.risk_shock_drivers`) or an estimated impact, and a mitigant. Catalysts with dates, recent news, corporate actions |

   Write notes, not report prose. Each entry gives the fact, its numbers verbatim with unit, period and basis
   (standalone or consolidated) and a source (type, title, url or document, date). End with open questions.
   Researchers do not write `narrative.json` or `analyst_inputs.json`, do not run `generate_equity_report.py` (only
   step 1 fetches Screener and BSE data into the cache; reading an exchange filing as a source is fine) and do not edit
   each other's notes.
2. **Writer (after all four researchers).** Reads the four notes files and the pack, researches any gaps itself, and
   owns the thesis, the rating discussion and every section. Where two notes disagree, it chooses one and says why.
   It writes both files under the section 3 rules, checks that assumptions taken from outside series (exchange rates,
   commodity prices, interest rates) are close to their current level, and runs `--render` until exit 0.
3. **Checker (a fresh agent, after the writer).** Does the check pass in section 4a and the final render.

The agents work through these files only: notes to the writer, the writer's files to the checker.

**Without a team.** A host that cannot start other agents runs the same phases itself, in order: notes by area into
the same files, then the writing, then the check pass as a separate pass. For a quick screen of many companies (or
when the user asks for a quick report), one agent may write the report directly, but the check pass (section 4a)
is never skipped. A coverage batch (section 6) gives drafts only: run the team for each ticker you publish.

## 4. Step 3 - final render

```bash
python generate_equity_report.py --ticker <SYMBOL> --render
```

Re-uses the cached data (numbers do not move between draft and final), applies the analyst
inputs, validates the narrative and writes the final Excel, PDF and summary.

## 4a. Check pass - before you share the report

A render with exit 0 and empty `narrative_lint` can still carry wrong figures, stale facts and citations that do not
support their claim; lint checks form, not truth. After the writer's final render, an agent that did not write the
text checks both files: the checker in the team (section 3e). A host that cannot start another agent does it itself
as a separate pass.

**Inputs:** the post-render `<SYMBOL>_summary.json` and `<SYMBOL>_research_pack.json`, `research_pack.draft.json` in
the working folder (its `flags_to_answer` are the draft's flags; the render overwrites the pack), the notes and the
cited sources.

**What to check, in this order.** If time runs short, finish the earlier items first and list what you did not check.

1. **Valuation and forecast inputs.** Every `analyst_inputs.json` entry matches its source (history values the cited
   filing, forecasts the guidance or source given). Assumptions taken from outside series (exchange rates, commodity
   prices, interest rates) are close to their current level, or the text says why not. A FY27 USD/INR of 95.5
   against a spot rate of about 92.4 made one test report unpublishable.
2. **Flags.** Every high flag in the final `summary.json` and in the draft `flags_to_answer` has a `flag_responses`
   entry that gives the cause. A response to a flag the final render cleared or downgraded may stay if it is still
   true.
3. **Tokens.** Each token is used for its own quantity (`{{margin_fy1}}` is not last year's margin). The pack gives
   token values, not definitions: when a token's meaning is not clear from its name and value, do not use it in a
   sentence that depends on a guess. Describe the quantity in words without typing the number, or leave it out.
4. **Typed numbers.** No model number is typed where a token exists (including `{{promoter_holding}}` and the lender
   tokens). Every typed figure matches its source: value, unit, period and basis.
5. **Stale facts and citations.** A status (a legal case pending, a deal completed, a term of office) is still
   current at the report date. Each `[n]` supports its claim and its date is right. Every `[n]` is in `sources`, and
   no source is one of the tool's own files (`analyst_inputs.json`, `summary.json`). Open primary sources first. A PDF
   that a text fetch cannot read goes in the list as not checked.
6. **Consistency.** The thesis agrees with the forecast (for example a slowing price element and the revenue growth
   path). The same figure is not given two values without saying why (standalone against consolidated). An upside or
   downside risk is not already in the base case. A risk sized as an analyst estimate matches its stated basis.

**What counts as an error:**
* a wrong value, unit, period or basis
* a claim its source does not make, including a company claim presented as an industry fact and a qualifier
  ("largest", "fastest") the source does not support
* a stale status
* a token used for another quantity, or a typed model number
* an inconsistency from item 6

A figure that is right on a different basis (turnover against revenue, standalone against consolidated) is an error
only when the text does not name its basis.

**How to correct.** Fix only errors; do not rewrite the argument or change the rating on your own view. A fix may
change an `analyst_inputs.json` entry (with its source) and may add a source when the cited one is stale. Write
`check.md` in the working folder: one table row per correction (location as the field path, before, after, reason)
and one line per item you could not check. Then run `--render` until exit 0 and pass the list on with the result
(section 5). In the tests this pass took 7-12 minutes and fixed 4-12 errors per report.
## 5. Read the result

Read `output/<SYMBOL>_summary.json`:

* `status`, `report_stage` (`draft` / `final`)
* `valuation.target_price`, `valuation.upside`, `valuation.expected_total_return`,
  `valuation.rating` (BUY / ADD / REDUCE / SELL; `verdict` is the same value),
  `valuation.target_method`, `valuation.weights`, `valuation.scenarios`
* `flags` (each with `category`: `model` or `company`), `flags_by_category` and `high_flags_unanswered`
* `guidance` and `promoter_pledge` (the records taken from the analyst inputs; empty / null when not supplied)
* `guidance_scoring`: every recorded guidance entry (this run's and those stored with earlier final renders)
  scored against the reported figure. `entries[]` have `status` `met`, `beaten`, `missed` or `not_scored` (with
  `reason`), `actual`, `actual_period`, `difference` and `direction`; `track_record` counts them (`scored`, `met`,
  `beaten`, `missed`, `not_scored`, `hit_rate`, `average_miss_pp`, `average_miss_pct`). Scoring never changes
  the model. Quote the track record when you write about management credibility; do not restate a `not_scored`
  entry as met or missed
* `valuation.monte_carlo` (null unless the run used `--monte-carlo` or `EQUITY_AGENT_MONTE_CARLO=1`): a stored simulation
  around the base case, `target_distribution` (mean, median, p5, p25, p75, p95),
  `probability_target_above_price` and `probability_by_rating`. It is context for the risk-reward discussion; it
  is not the target and does not change the rating
* `valuation.consensus` (null when there is none): `rows[]` with `item`, `model`, `consensus`, `difference` and `source`
  (`market data` = Yahoo Finance via yfinance, `analyst input` = your sourced block), `consensus_target`,
  `target_gap`, `consensus_upside`, `analysts`, `recommendation`. Comparison only
* `latest_quarter` (the last quarter in Screener's quarterly table) and `estimates` (FY1 / FY2 revenue, EBITDA
  and EPS of this run; for a lender net interest income, attributable profit, EPS and book value per share)
* `files.excel`, `files.pdf`, `files.research_pack`, `files.history` (final only), `files.analyst_inputs_draft`
  (null unless a draft was written, section 3b), `files.pptx` (null unless the run used `--pptx`)
* `capital_allocation` (non-financial companies): the window (`first`, `last`, `years`), `totals_cr` and
  `shares_of_cfo` of each use of cash from operations, the window `roiic`, and the latest `dol_latest`,
  `incremental_ebitda_margin_latest` and `roiic_3y_latest`. Tokens: `{{dol_latest}}`,
  `{{incremental_ebitda_margin_latest}}`, `{{roiic_3y_latest}}`, `{{capex_share_of_cfo}}`,
  `{{dividend_share_of_cfo}}`. Buybacks are inside "other financing" (Screener has no buyback line)
* `valuation.ddm` (non-financial companies): the dividend discount cross-check, `value`, `value_12m`,
  `payout_terminal`, `roe_terminal` and `reason` (set when it is n/a). Token `{{ddm_value_12m}}`. It is not part of
  the target or the rating; a low-payout company is valued low by it, so do not present it as a fair value
* `key_ratios` (non-financial companies; null for lenders): `latest` and `fy1` ratios (revenue growth, EBITDA and
  net margin, ROE, ROCE, ROIC, net debt / EBITDA, P/E, EV/EBITDA, P/B, dividend yield, DOL, incremental EBITDA
  margin) and `health` (the Altman version label and the latest scores and zones); `headline` is the final
  narrative's headline (null for a draft). The sector report reads both
* `scores` (non-financial companies; lenders have none; also top-level `scores` in the research pack): every
  health score and component by reported year, as on the Scores sheet. `variant` (`z` or `z2`), `variant_label`,
  `variant_reason`, `labels` (the reported years), `years_shown` (the PDF scorecard years), `series` (key ->
  value per year, null = n/a; e.g. `alt_x1`..`alt_x5`, `alt_z`, `pio_t1`..`pio_t9`, `ben_dsri`..`ben_tata`,
  `ohl_*`, `slo_ratio`, `mon_t1`..`mon_t6`, `gra_number`, `grb_ey`), `zones` (zone text per year) and
  `row_labels` (the Scores sheet label of every key). Read it to name the component behind a score flag before
  you answer it. Sloan zones are one-sided: Warning above +10%, Danger above +25%, Cash-backed below -10% (not a
  warning). Montier C2-C4 count only a rise of at least 1 day. The research pack rounds these values to 4
  decimals; the summary keeps 6.

**Optional outputs.**

* `--pptx` (with the draft or the `--render`) writes `<SYMBOL>_Pitch_Deck.pptx`, nine 16:9 slides from the same
  numbers as the PDF: title, investment summary, financial summary, valuation (with the DDM cross-check line),
  scenarios, operating leverage and capital allocation, financial health (only when the company has scores), risks
  and catalysts (from the narrative, else the high flags) and disclosures. Render the final narrative before you
  share a deck; a draft deck is marked DRAFT on every slide. Lenders get no deck (a note on stderr). The
  disclosures slide repeats the PDF's preparation text, including "Not reviewed by a human analyst" until the
  narrative has a `review` block, and the interests statement; `[n]` citation markers are dropped from the slides.
  A deck failure leaves `files.pptx` null with a line in `warnings`; the pack and the summary are still written.
* `--earnings-preview` writes `<SYMBOL>_earnings_preview.json` / `.pdf`: the next quarter (after the last one on
  Screener) with the model's quarter estimate, the year-ago quarter and YoY change, the quarterly consensus when
  `consensus.quarters` has it (section 3d), and the annual model-vs-consensus rows. Run it before results.
* `--earnings-recap` writes `<SYMBOL>_earnings_recap.json` / `.pdf`: the latest quarter's actual revenue, EBITDA,
  EBITDA margin and EPS against the model's earlier estimate and the consensus, `beat` / `in line` / `miss`
  (tolerances in config `guidance_scoring`), and what changed in the model. The earlier estimate comes from the
  preview of that quarter in the output folder, else from the last result built before the quarter was reported,
  else the note says "no earlier estimate on record". So run `--earnings-preview` before results and
  `--ticker <SYMBOL> --refresh-if-new-results --earnings-recap` into the same output folder after them. Each
  preview also keeps `<SYMBOL>_earnings_preview_<Mon_YYYY>.json`, so a later preview of the next quarter does not
  erase the estimate the recap needs. A failed note keeps exit 0 and sets `earnings_note_error` (`kind`, `error`)
  in the summary: check it before you quote a note.
* Both notes are model output, not research you wrote: quote their verdicts with the quarter and the basis
  (`model_basis.source`), and never fill a missing consensus with your own number.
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
| 3 | Insurer, financial holding / investment company, or another non-lender in the financial layout (broker, exchange, asset manager). Banks and NBFCs are supported | Tell the user the company type is not covered; do not retry |
| 4 | Screener data failed validation, or the company cannot be valued by these methods (no method gives a positive value, e.g. a loss-making company: the message says which) | Report the message; do not build numbers yourself. For "cannot be valued", sourced analyst inputs that give a path to positive free cash flow are the only lever |
| 5 | Network failure (after 3 attempts per request with back-off) | Retry later |
| 6 | narrative.json / analyst_inputs.json invalid or missing | Fix the listed errors and run `--render` again |
| 1 | Unexpected error | Report the traceback |

## 6. Coverage mode (a list of tickers)

```bash
python generate_equity_report.py --tickers TCS,TATATECH,ASIANPAINT
python generate_equity_report.py --watchlist watchlist.txt     # one symbol per line, '#' starts a comment
```

* **A batch gives you drafts, never final reports.** `coverage.json` says `"report_stage": "draft"`. To publish a
  ticker you still do steps 2 to 4 above for it: read its research pack, write its narrative (and analyst
  inputs), run `--ticker <SYMBOL> --render`. Do not present a batch draft as a finished report.
* Read `output/coverage.json` after the run. Per ticker: `status` (`ok`, `rejected`, `failed`), `exit_code`,
  `error_type`, `message`, `rating`, `target`, `price`, `upside`, `expected_total_return`, `flags.model`,
  `flags.company`, `high_flags`, `files`, `started_at`, `finished_at`, `attempts`, `reused`,
  `change_since_last_report` (target, rating and FY1 EPS against the last final report in the history file),
  `guidance_track_record` and `track_record` (past reports against the share price since). `ranking` is the list
  ordered by expected total return. `coverage.xlsx` and `coverage.pdf` show the same table.
* **Batch exit code:** 0 = every ticker ended `ok` or `rejected` (exit 2 symbol not found, exit 3 company type
  not supported: clean answers, listed with the reason); 5 = the only failures are network failures (run the
  same command again later); 1 = at least one ticker ended in another error (read its `message`). One failed
  ticker never stops the others.
* **Run it again to resume.** Results younger than 24 hours are reused (`--fresh-hours`); failed tickers run
  again; `--refresh` forces fresh data for all. Tickers run one at a time (Screener allows about one request per
  second), so allow about a minute per ticker on a first run.
* **Results day:** add `--refresh-if-new-results` (also works with `--ticker`). A ticker is re-run only when
  Screener shows a newer quarter than its last result; `<SYMBOL>_what_changed.md` / `.json` then lists old and
  new latest quarter, FY1 / FY2 revenue, EBITDA, EPS, target, rating, flags raised and cleared and the guidance
  entries scored for the first time. Use it as the starting point for an updated narrative; the refreshed report
  is a draft until you render it.
* Tell the user about every `rejected` and `failed` ticker with its reason; do not drop them from your answer.
* **Sector report:** add `--sector-report` to a `--tickers` / `--watchlist` run (it is refused with `--ticker`) for
  `sector_report.json` and `sector_report.pdf` next to `coverage.json`. It is a view of the per-ticker summaries
  and computes nothing new: per company the rating, target, upside, expected return, high flags, `key_ratios`
  (latest and FY1) and the financial health scores with zones read from the company's own scores; aggregates over
  the ok non-financial companies (sums of revenue, EBITDA and net profit, the aggregate EBITDA margin, medians of
  P/E, EV/EBITDA, ROE, FY1 growth and upside, rating counts). `aggregates.fiscal_year_note` is set when the
  companies' latest reported fiscal years differ (the sums then mix years; say so if you quote them). The title is
  the most common Screener sector and `sector_note` names any other sectors in the list. Lenders are listed with "n/a" ratio and health columns and are
  not in the aggregates; failed and rejected tickers are under `excluded`. Pick same-sector tickers (for example
  the company and its largest Screener peers by market cap) and say which tickers were left out and why. Like the
  batch, it is built on drafts; a ticker's `headline` appears only after that ticker's final render.
  `sector_report_error` in `coverage.json` means it was not written.
* `--pptx` in coverage mode writes a deck for each ok non-financial ticker (drafts).
* `--render`, `--narrative`, `--analyst-inputs`, `--fetch-filing`, `--email`, `--earnings-preview` and
  `--earnings-recap` work with `--ticker` only.
* A data-validation failure (exit 4) names the Screener table and row that is missing. If several tickers fail
  that way, the page layout has probably changed: `python scripts/canary.py` confirms it against two live
  tickers. Do not work around it by typing numbers.
* On the tool server, `start_batch(tickers, ..., sector_report=true)` runs the batch with the sector report
  (section 7).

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
* Optional outputs are booleans: `start_draft(ticker, pptx=true)` and `start_render(ticker, narrative,
  analyst_inputs, pptx=true)` also write the pitch deck (file key `pptx` in `get_summary_and_files`;
  `pptx=true` on `start_draft` skips the 24-hour draft reuse). `start_batch(tickers, refresh, refresh_if_new_results,
  fresh_hours, sector_report=true)` also writes the sector report; `get_batch_coverage` then lists
  `sector_report_json` and `sector_report_pdf`. The earnings preview and recap are CLI only.

## 8. Method in one paragraph

FY1 comes from the reported quarters (year to date + last year's remaining quarters at the
YTD growth); years 2-5 glide to long-run growth and margin anchors (company history and
trimmed peer growth); a sourced revenue build replaces top-down growth. Capex is maintenance
+ growth at the 5-year sales-to-capital ratio. Bull / bear move growth, margin, capex, WACC,
terminal growth and the multiples. Valuation: 3-stage FCFF DCF from the latest reported balance sheet, rolled to the valuation date (5
explicit years, 5 fade years toward g / RONIC, value-driver terminal value) rolled forward 12
months; P/E at current + 50% of the gap to the 5-year median on NTM EPS; EV/EBITDA at the
Tukey-trimmed peer median; weights 50 / 25 / 25 (config), or a sourced sum-of-the-parts
(required for the multi-segment list). Rating on expected total return: BUY >= 15%,
ADD >= 5%, REDUCE >= -5%, else SELL. Credibility checks flag, among others, a terminal value
above 75% of EV, DCF vs multiples more than 2x apart, |upside| above 40%, negative FCFF, a bear
case above the price, an FY1 below trailing revenue and a multi-segment company without a
sum of the parts; answer every high flag. Banks and NBFCs use the lender model instead (section 3c): assets-based
forecast, residual income / price to book / P/E. A method whose value is not positive (negative DCF equity
value, negative NTM EPS or EBITDA) is left out of the target and flagged (`METHOD_NOT_MEANINGFUL`, high for the
DCF); with no usable method the run stops with exit 4 instead of a negative target. A second family of flags (category `company`) questions the company's
earnings quality and governance: weak cash conversion, receivable days stretching, a falling promoter stake, profit
resting on other income and, when you supply it, promoter pledge; they change no number. Market inputs live in `config/market.json`; update
them when they go stale (`python scripts/refresh_market_inputs.py` shows the current 10-year G-sec yield against
the config and updates it only with `--write`; a report run never refreshes them). The report is not investment advice.
