---
inclusion: always
---

# Tech stack and commands

## Stack

* Python 3.10+ (developed on 3.12).
* Data: `requests` + `beautifulsoup4` for Screener.in pages, `yfinance` for prices and beta.
* Excel: `openpyxl` writes the workbook. LibreOffice Calc (when installed) recalculates and saves cached values;
  otherwise the `formulas` package recalculates for tests.
* PDF: `reportlab` (platypus, `multiBuild` for contents and bookmarks), `matplotlib` charts, DejaVu fonts (required).
* PowerPoint: `python-pptx` (`>=1.0.0,<2`, a core dependency in `pyproject.toml` and `requirements.txt`) writes the
  pitch deck; only `equity_agent/report/deck.py` imports it, lazily, so the engine starts without it.
* Tests: `pytest`, offline against saved Screener responses in `tests/fixtures/`.
* Tool server (optional): the official `mcp` SDK (FastMCP, streamable HTTP) served by `uvicorn`. Only
  `equity_agent/server/app.py` imports it; the engine and the CLI run without it.
* Docker image with LibreOffice for cloud runs.

## Commands

```powershell
pip install -r requirements.txt
python generate_equity_report.py --ticker TATATECH            # step 1: draft
python generate_equity_report.py --ticker TATATECH --render   # step 2: final
equity-agent-server                                           # tool server (needs EQUITY_AGENT_SERVER_TOKEN)
python -m pytest                                              # full offline suite
python -m pytest tests/test_parity.py                         # Excel vs Python parity
python scripts/capture_fixture.py TATATECH ASIANPAINT HDFCBANK
python scripts/capture_fixture.py --lenders HDFCBANK SBIN AUBANK LICHSGFIN BAJFINANCE   # lender fixtures (both views)
python -m pytest tests/test_bank_workbook.py tests/test_bank_report.py   # lender workbook parity and lender report
python scripts/snapshot_results.py --out tests/fixtures/v2_snapshot.json
python generate_equity_report.py --ticker TCS --fetch-filing <XBRL url or file>   # segment table -> draft inputs
python scripts/refresh_market_inputs.py            # G-sec yield: old vs new (dry run); --write updates the config
python generate_equity_report.py --watchlist watchlist.txt    # coverage mode: drafts for a list, coverage.json / .xlsx / .pdf
python generate_equity_report.py --tickers TCS,MARUTI --refresh-if-new-results   # re-run only tickers with a new quarter
python generate_equity_report.py --ticker TATATECH --render --pptx            # also the pitch deck <SYMBOL>_Pitch_Deck.pptx
python generate_equity_report.py --ticker TCS --earnings-preview               # before results: next-quarter note
python generate_equity_report.py --ticker TCS --refresh-if-new-results --earnings-recap   # after results: recap note
python generate_equity_report.py --tickers TCS,TATATECH --sector-report        # coverage run + sector_report.json / .pdf
python scripts/canary.py                           # live layout check on two tickers (network; not a test)
```

Environment switches: `EQUITY_AGENT_CACHE_VALUES=0` skips saving calculated values, `EQUITY_AGENT_NO_HISTORY=1`
switches off the estimate history (set in `tests/conftest.py`), `EQUITY_AGENT_AR_COVER=0` switches off the
annual-report cover page. Email uses the `SMTP_*` variables.

## Engineering rules

* No LLM calls from the engine.
* One definition per ratio in `equity_agent/ratios.py`, shared by the PDF, Excel formulas, peer tables and tokens.
* Composite scores (Altman, Piotroski, Beneish, Ohlson, Sloan, Montier, Graham number, Magic Formula) are defined
  once in `equity_agent/scores.py` on the ratios of `ratios.py`; coefficients are module constants, cut-offs live in
  `config/market.json` -> `scores` with their sources. They never change a valuation number.
* Every new forecast or valuation item is a live Excel formula with an Excel-vs-Python parity test.
* No `IFERROR(..., 0)`: show `NA()` or "n/a" so errors stay visible.
* Market inputs (risk-free rate, ERP, terminal growth, rating bands, weights, scenario offsets) live in
  `config/market.json` with sources and an as-of date. Do not hard-code them.
* Network access is cached for 24 hours in `./cache` and rate-limited to about one request per second.
  Requests are retried with back-off, jitter and `Retry-After` (`equity_agent/retry.py`, 3 attempts); sleeping is
  injectable so tests never wait.
* Coverage mode runs tickers sequentially and produces drafts only. Batch exit code: 0 when every ticker ended ok
  or rejected (exit 2 or 3), 5 when the only failures are network failures, 1 otherwise.
* Guidance scoring, the track record and the coverage table are read-only views: they never change a model number.
* A report run fetches Screener and yfinance only, plus decorative brand assets (logo, annual-report cover image),
  which change no number. Exchange filings enter through `--fetch-filing`; market inputs
  change only through `scripts/refresh_market_inputs.py --write`. Neither happens implicitly, with one exception:
  the newest annual-report PDF linked on Screener is fetched implicitly (capped at 60 MB) only for its cover image.
  It is never read for numbers and is deleted after the image is extracted.
* A draft (`*_analyst_inputs.draft.json`, or any analyst inputs carrying `draft` / `_draft`) is never applied.
* Fail loudly with the documented exit code instead of guessing.
* Tests must run offline. New behaviour gets a test on the fixtures (TATATECH, ASIANPAINT, TCS, RELIANCE, MARUTI).
