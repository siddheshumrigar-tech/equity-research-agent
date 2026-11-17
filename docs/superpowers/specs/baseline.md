
## Before (fixtures, offline)

| Symbol | CMP | DCF | P/E value | Target | Upside | Rating | TV % EV | DCF / P/E |
|---|---|---|---|---|---|---|---|---|
| TATATECH | 676 | 250 | 650 | 370 | -45.3% | SELL | 72% | 0.38 |
| ASIANPAINT | 2,550 | 543 | 2,784 | 1,215 | -52.3% | SELL | 73% | 0.20 |

## Before (live data, 11-Nov-2026)

| Symbol | CMP | DCF | P/E value | Target | Upside | Rating | TV % EV | DCF / P/E |
|---|---|---|---|---|---|---|---|---|
| TCS | 2,472 | 2,735 | 3,782 | 3,049 | +23.3% | STRONG ACCUMULATE | 76% | 0.72 |
| RELIANCE | 1,335 | 201 | 1,408 | 563 | -57.8% | SELL | 68% | 0.14 |
| ASIANPAINT | 2,550 | 543 | 2,784 | 1,215 | -52.3% | SELL | 73% | 0.20 |
| TATATECH | 676 | 250 | 650 | 370 | -45.3% | SELL | 72% | 0.38 |
| MARUTI | 13,185 | 8,621 | 17,771 | 11,366 | -13.8% | REDUCE | 71% | 0.49 |

## After Tasks 2-11 (live data, 12-Nov-2026, no analyst inputs)

| Symbol | CMP | DCF | P/E value | Target | Upside | Rating | TV % EV | DCF / P/E |
|---|---|---|---|---|---|---|---|---|
| TCS | 2,472 | 2,386 | 4,275 | 3,107 | +25.7% | BUY | 54% | 0.56 |
| RELIANCE | 1,335 | 371 | 1,690 | 794 | -40.5% | SELL | 61% | 0.22 |
| ASIANPAINT | 2,550 | 407 | 2,952 | 1,374 | -46.1% | SELL | 43% | 0.14 |
| TATATECH | 676 | 219 | 812 | 500 | -26.0% | SELL | 47% | 0.27 |
| MARUTI | 13,185 | 10,191 | 22,941 | 16,624 | +26.1% | BUY | 54% | 0.44 |

## Final (live data, 12-Nov-2026, with the host agent's sourced analyst inputs)

Analyst inputs in `output/agent/`: FY27 revenue growth for ASIANPAINT (12.6%), TATATECH (19.8%) and MARUTI (19.2%),
each from first-half FY27 results plus second-half guidance or volume trend; segments and catalysts. No inputs change
TCS or RELIANCE numbers (no sum-of-the-parts for Reliance; see its flag responses).

| Symbol | CMP | DCF | P/E value | Target | Upside | Rating | TV % EV | DCF / P/E |
|---|---|---|---|---|---|---|---|---|
| TCS | 2,472 | 2,386 | 4,275 | 3,107 | +25.7% | BUY | 54% | 0.56 |
| RELIANCE | 1,335 | 371 | 1,690 | 794 | -40.5% | SELL | 61% | 0.22 |
| ASIANPAINT | 2,550 | 452 | 3,387 | 1,553 | -39.1% | SELL | 45% | 0.13 |
| TATATECH | 676 | 244 | 928 | 563 | -16.7% | SELL | 48% | 0.26 |
| MARUTI | 13,185 | 10,489 | 23,829 | 17,151 | +30.1% | BUY | 54% | 0.44 |

## v2 before / after (17-Nov-2026)

v1 = `main` at `0f36110`; v2 = `feature/institutional-v2`. Ratings: BUY >= 15% expected total return, ADD >= 5%,
REDUCE >= -5%, else SELL (unchanged from v1).

### Same data, no analyst inputs (offline fixtures, 11-12 Nov data)

v1 from `tests/fixtures/baseline_snapshot.json` (commit `d39a52d`); v2 from `tests/fixtures/v2_snapshot.json`
(`python scripts/snapshot_results.py --out tests/fixtures/v2_snapshot.json`, valuation date 17-Nov-2026). Values in ₹
per share; DCF is the 12-month value.

| Symbol | CMP | DCF v1 / v2 | P/E value v1 / v2 | EV/EBITDA value v1 / v2 | Target v1 / v2 | Rating v1 / v2 | TV % EV v1 / v2 |
|---|---|---|---|---|---|---|---|
| TCS | 2,472 | 2,598 / 3,477 | 4,278 / 3,679 | 2,958 / 3,045 | 3,108 / 3,419 | BUY / BUY | 54% / 60% |
| RELIANCE | 1,335 | 418 / 645 | 1,690 / 2,158 | 649 / 867 | 794 / 1,150 | SELL / SELL | 61% / 144% |
| TATATECH | 676 | 244 / 430 | 812 / 978 | 703 / 877 | 501 / 679 | SELL / REDUCE | 47% / 72% |
| ASIANPAINT | 2,550 | 451 / 861 | 2,951 / 3,112 | 1,640 / 1,959 | 1,373 / 1,698 | SELL / SELL | 43% / 64% |

On the same data the v2 engine values all four higher. The DCF rises most: FY1 comes from reported quarters, years
2-5 glide to long-run anchors instead of repeating the 3-year average, capex is maintenance + growth at the 5-year
sales-to-capital ratio, and cash flows are discounted from the valuation date. The terminal value share rises with it
(the fade now reinvests to g / RONIC with RONIC capped at 40%). RELIANCE has no sum-of-the-parts without inputs, so
the multi-segment guard sets the EV/EBITDA weight to 0, and its forecast FCFF stays negative to FY32 (TV 144% of EV,
flagged). P/E uses partial reversion (current + 50% of the gap to the 5-year median, years above 2x the median
dropped) on Screener "Profit for PE"; EV/EBITDA uses the Tukey-trimmed peer median.

### Live final calls: v1 (12-Nov) vs v2 (17-Nov), both with the host agent's sourced analyst inputs

v1 from the v1 summary in `HANDOFF.md` (`output/checkpoint/final/_collect.txt` at the time); v2 from
`output/<SYMBOL>_summary.json` (live cache of 17-Nov-2026, both CLI steps, cached Excel values). v2 bear / bull are
the full-stress scenario targets.

| Symbol | CMP v1 / v2 | DCF v1 / v2 | P/E value v1 / v2 | EV/EBITDA value v1 / v2 | Target v1 / v2 | Upside v1 / v2 | Rating v1 / v2 | v2 bear / bull | v2 flags |
|---|---|---|---|---|---|---|---|---|---|
| TCS | 2,472 / 2,407 | 2,598 / 2,893 | 4,275 / 3,382 | 2,957 / 2,777 | 3,107 / 2,986 | +25.7% / +24.1% | BUY / BUY | 1,942 / 4,197 | ROIC_CAPPED |
| MARUTI | 13,185 / 12,625 | 11,773 / 8,657 | 23,829 / 14,332 | 21,231 / 13,595 | 17,151 / 11,311 | +30.1% / -10.4% | BUY / SELL | 7,878 / 16,539 | DRIVER_CLAMPED, YTD_GROWTH_GAP |
| TATATECH | 676 / 660 | 272 / 245 | 928 / 804 | 780 / 745 | 563 / 510 | -16.7% / -22.8% | SELL / SELL | 315 / 723 | DCF_RELATIVE_DIVERGENCE, YTD_GROWTH_GAP |
| RELIANCE | 1,335 / 1,367 | 418 / 555 | 1,690 / 1,598 | 648 / 673 | 794 / 1,696 | -40.5% / +24.1% | SELL / BUY | 1,477 / 1,931 | DCF_RELATIVE_DIVERGENCE, BEAR_ABOVE_PRICE, YTD_GROWTH_GAP |
| ASIANPAINT | 2,550 / 2,625 | 502 / 724 | 3,387 / 2,897 | 1,823 / 1,800 | 1,553 / 1,536 | -39.1% / -41.5% | SELL / SELL | 971 / 2,289 | DCF_RELATIVE_DIVERGENCE, EXTREME_UPSIDE |

Every high flag is answered in the narrative; narrative lint is empty; MODEL CHECKS is OK in all five workbooks. No
narrative has a human review block, so every report says "Not reviewed by a human analyst".

Why each call changed:

* **TCS (BUY, unchanged).** The P/E value falls from 4,275 to 3,382: the base multiple is 21.9x (current 15.9x plus
  half the gap to the 27.9x five-year median) instead of the historical average. The DCF rises (reinvestment from
  sales-to-capital, RONIC capped at 40%, valuation-date discounting). Revenue now comes from an IT-services build in
  US$ constant currency (2.5% cc growth in FY27, 4-5.5% after), 3.5% below the quarter-based FY27 estimate because of
  the rupee assumption.
* **MARUTI (BUY to SELL).** v1 used a 19.2% FY27 growth override; v2 builds revenue from units and net sales per unit
  on the post-GST-cut price base, 7.7% below the quarter-based FY27 estimate. Lower NTM earnings cut the P/E value
  (23,829 to 14,332) and the EV/EBITDA value (trimmed peer median 16.3x, MERCURYEV excluded); the DCF falls to 8,657.
  The price also fell 4%.
* **TATATECH (SELL, unchanged).** The IT-services build (services in US$, ES-Tec in the first half) replaces the 19.8%
  override; NETWEB is trimmed from the peer set. All three methods fall a little.
* **RELIANCE (SELL to BUY).** v1 blended a DCF depressed by refinery-style reinvestment with an EV/EBITDA value against
  refiners. v2 treats it as a multi-segment company: the target is a sum-of-the-parts linked to a four-segment revenue
  and EBITDA build (O2C 8x, oil and gas 5x, Retail 30x, Digital 15x NTM EBITDA; stakes 100% / 100% / 83.6% / 66.43%).
  The bear case (1,477) is above the price, answered in the narrative as a holding-company discount. The 5x oil and
  gas multiple and both stakes are the least well sourced inputs (see HANDOFF open issues).
* **ASIANPAINT (SELL, unchanged).** The DCF rises (502 to 724) and the P/E value falls (3,387 to 2,897; base 54.0x vs
  a 57.2x median and 50.9x now), leaving the target about the same. Downside above 40% raises EXTREME_UPSIDE, answered
  in the narrative.
