---
inclusion: fileMatch
fileMatchPattern: "output/**/*.json"
---

# Writing the narrative and analyst inputs

Use this when you act as the host agent and write `output/<SYMBOL>_narrative.json` or
`output/<SYMBOL>_analyst_inputs.json`. The full contract is in `AGENT.md`; these are the rules that most often fail
the render.

By default, run step 2 as a team (`AGENT.md` 3e). Four researchers work in parallel and write notes to
`output/research/<SYMBOL>/notes/`. One writer then writes both files and renders. A fresh checker then does the check
pass (`AGENT.md` 4a) and the final render. Copy the research pack to `output/research/<SYMBOL>/research_pack.draft.json`
before the first render. Every agent in the team follows the rules below.

1. Read `output/<SYMBOL>_research_pack.json` first: `flags_to_answer`, `tokens`, `drivers`, `narrative_schema`,
   `analyst_inputs_schema`, `revenue_build.detected_template` and `required_kpis`.
2. Research primary sources first: annual report, earnings-call transcripts, investor presentations, exchange
   filings (the pack's `documents.items` lists the links). Then industry and news sources. If the pack says
   `analyst_inputs_draft.written`, complete `<SYMBOL>_analyst_inputs.draft.json` and save it without the `draft`
   and `_draft` keys as `<SYMBOL>_analyst_inputs.json`; the draft itself is never read (see `AGENT.md` 3b).
3. Be specific to the company. Generic sector statements alone are not acceptable.
4. Cite every fact with `[n]` matching `sources[].id`. Each source has type, title, url or document, and date.
5. Never type model numbers. Use tokens such as `{{target_price}}`, `{{wacc}}`, `{{revenue_latest}}`.
6. Change numbers only in `analyst_inputs.json`, each entry with a `source`. Percentages are decimals (0.12).
7. Frameworks you include must be complete: 5 Porter forces, 6 PESTLE factors (including Legal), at least 3 points
   per SWOT quadrant, and `esg` with separate `environmental`, `social` and `governance` texts. Otherwise exit 6.
   The same holds for market sizing and the value chain (`AGENT.md` 3): every `market_sizing.markets[]` row has a
   `level` (TAM, SAM or SOM), a base year and value taken from the cited research, and `source_ids` that exist in
   `sources[]` (never estimate a market size; the engine computes only the CAGR); `value_chain` has at least 2
   stages, each with a cited description and `company_role` present, partial or absent. Sources of type
   `channel_check` or `expert_call` are allowed, but an expert call never carries material non-public information.
8. Each risk has a `shock` `{driver, delta, years}` or an `impact_on_tp_pct` between -0.9 and 0.9.
9. Answer every high flag in `flag_responses`, or fix the inputs and render again. Flags with category `company`
   question the company (cash conversion, receivables, promoter stake, other income, pledge): answer with the cause.
   Record management guidance in `guidance` and the promoter pledge in `promoter_pledge` (both sourced, see `AGENT.md`).
10. Never add the `review` block. Only a human analyst adds it.
11. A bank or an NBFC (`company.company_type` = `lender` in the pack) uses the lender contract (`AGENT.md` 3c): the
    pack's own `tokens` (`{{net_interest_income_latest}}`, `{{cost_of_equity}}`, `{{current_pb}}`; no
    `{{revenue_latest}}` or `{{wacc}}`), the lender exhibit keys in `narrative_rules.thesis_exhibits`, risk shocks
    only on `narrative_rules.risk_shock_drivers`, and in the analyst inputs `bank_build` / `bank_group` instead of
    `driver_overrides`, `revenue_build`, `sotp`, `peers` and `segments` (those are rejected).

After writing, run `python generate_equity_report.py --ticker <SYMBOL> --render`. Then do the check pass in
`AGENT.md` 4a. It covers inputs and outside assumptions, flags, tokens, typed numbers, stale facts and citations, and
consistency. Correct the errors, render again, and pass `summary.json` rating, target, flags, warnings,
`narrative_lint` and `check.md` on to the user.
