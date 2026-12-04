# Upgrade tracker

Status of the steps in [ROADMAP.md](ROADMAP.md). Update this file in the branch that does the work.

| Step | What | Status | Branch | Notes |
|---|---|---|---|---|
| 1 | Foundation: CI, required recalculation engine, pinned dependencies, insurer rejection | Done | `chore/foundation-ci` (pull request 3) | |
| 2 | Hermes tool server and packaging | Done | `feat/hermes-server` | See below |
| 2b | Quality flags and guidance record | Done | `feat/quality-flags` (stacked on `feat/hermes-server`) | See below |
| 3 | Split the Excel writer into per-sheet modules | Not started | | |
| 4 | Bank and NBFC coverage | Not started | | |
| 5 | Automated research inputs | Not started | | |
| 6 | Coverage mode, data resilience and guidance scoring | Not started | | |
| 7 | Valuation depth | Not started | | |

## Step 2: what was built

* `equity_agent/server/`: MCP server over streamable HTTP (official `mcp` SDK, FastMCP) with six tools:
  `start_draft`, `start_render`, `job_status`, `get_research_pack`, `validate_inputs`, `get_summary_and_files`.
  * `security.py` ticker pattern, path confinement, constant-time bearer tokens, rate limit, size cap
  * `config.py` environment variables / flags and the start-up rules (token required, TLS or loopback)
  * `jobs.py` background jobs that run the CLI in a subprocess; state in `<output>/.jobs/`
  * `service.py` the six tools as plain functions (no `mcp` import)
  * `http.py` ASGI bearer check, `/healthz`, authenticated `/files/<TICKER>/<key>` download
  * `app.py` FastMCP wiring and the `equity-agent-server` command (the only module that imports `mcp`)
* `equity_agent/cli.py`: the CLI moved into the package; `generate_equity_report.py` is a thin script over it.
* `pyproject.toml`: metadata, dependencies mirroring `requirements.txt`, extras `server` and `test`, console
  commands `equity-agent` and `equity-agent-server`, version from `equity_agent.__version__` (5.1.0).
* `equity_agent/history.py` now holds the run log (`RunLog`, `log_run`); `memory/memory_manager.py` is a shim.
* `equity_agent/narrative.py`: `check_narrative` (the checks of `load_narrative` without raising), used by the
  validate-only tool.
* `equity_agent/config.py`: falls back to the wheel's data file when `config/market.json` is not beside the package.
* Dockerfile: installs the console commands; server via `--entrypoint equity-agent-server`.
* Docs: README "Tool server", AGENT.md section 7, steering `structure.md` and `tech.md`.
* Tests (113 new; full suite 550 passed, 3 skipped on Python 3.11): `tests/test_server_security.py`, `test_server_jobs.py`, `test_server_tools.py`, `test_server_mcp.py`,
  `test_packaging.py`.

## Step 2: decisions

| Decision | Why |
|---|---|
| Jobs run the CLI in a subprocess (`python -m equity_agent.cli`) | Exit codes, outputs and the error `summary.json` are exactly the CLI's; a crash or timeout cannot take the server down |
| One job runs at a time by default (`EQUITY_AGENT_SERVER_MAX_PARALLEL=1`), on top of one job per ticker | The Screener rate limit is per process; two drafts at once would double the request rate |
| Stateless streamable HTTP with JSON responses | Every tool call is complete in itself and job state is on disk, so clients need no session and a restart loses nothing |
| Files: base64 in `get_summary_and_files` on request (cap 8 MB) and an authenticated `GET /files/<TICKER>/<key>` route | The first needs nothing but MCP (the roadmap's "without touching the file system"); the second suits large files. Both serve only an allow-list of the ticker's output files |
| A render uses exactly the contents passed; without analyst inputs an earlier analyst-inputs file is removed | Otherwise a stale file from an earlier render would change the numbers silently |
| `validate_inputs` always runs offline on the frozen cache | Same data as the draft, and it can never cause Screener requests, so it needs no rate limit |
| A start that returns an existing job does not count against the rate limit | Only new jobs reach Screener |
| "Fresh" draft = finished less than 24 hours ago and research pack still on disk | Matches the engine's cache age |
| Non-loopback address without TLS or the proxy flag: refuse to start (not a silent fallback to loopback) | A silent fallback would look like a working deployment that nothing can reach |
| Token: at least 16 characters; several comma-separated tokens allowed; never a command-line flag | Gives "per token" limits a meaning; flags show up in process lists |
| Ticker must start with a letter or digit (stricter than the engine's pattern) | It is passed on a command line; `--render` must never be a ticker |
| `mcp` is in `requirements.txt` (CI, Docker) but only an extra in `pyproject.toml` | CI installs from `requirements.txt` and allows no extra skipped test, so the HTTP test must run there; `pip install .` stays engine-only |
| Run log stays at `memory/learnings.json` in a checkout; server jobs write it under `<output>/history/` | No behaviour change for the CLI; the server writes nothing outside its output directory |
| Version 5.0.0 to 5.1.0 | New feature, no breaking change. The version appears in no output file |
| `summary.json` returned by the tool has file names instead of server paths | Server paths mean nothing to a remote caller |

## Step 2: open issues

* Not tested with a real Hermes agent, and not tested online (no live Screener run through the server). The
  roadmap's "done when" (Hermes completes a two-step report) is covered only by the SDK client in
  `tests/test_server_mcp.py` against fixtures.
* The Hermes client configuration in the README is from memory of its documentation, not checked against a running
  Hermes.
* `mcp` range: the HTTP test was run with 1.25.0 (lower bound) and 1.30.0; 1.13.0 does not work. Server and
  packaging tests were also run on Python 3.10 and 3.12 (scratch environments), the full suite on 3.11 only.
* The Docker image was not built here (no Docker in the build environment).
* TLS was checked by hand with a self-signed certificate (curl), not in the test suite.
* Jobs are per server process: two server processes on one output directory would not see each other's running
  jobs. Run one.
* A failed render overwrites `summary.json` with the error (CLI behaviour, unchanged); the research pack survives.
* Job files in `.jobs/` are pruned only at start-up (newest 500 kept).
* Deletions wanted (tracked files cannot be deleted by the push mechanism): `legacy/generate_equity_report_v4.py`
  (the roadmap retires it; the README says it is kept for the banking code, so step 4 may want to read it first)
  and `memory/memory_manager.py` (now a shim; delete together with the `memory/` folder once nothing imports it).


## Step 2b: what was built

* Company flags in `equity_agent/checks.py`, category `company` (existing flags are category `model`). Thresholds
  in `config/market.json` under `checks.company`.

| Flag | MEDIUM | HIGH |
|---|---|---|
| `CASH_CONVERSION_WEAK` | CFO / EBITDA below 60% in 3 of the last 5 years | 4-5 of 5 years, or 5-year CFO below 40% of EBITDA |
| `RECEIVABLES_STRETCHING` | Days up more than 20% over 2 years, growth slower than the prior 2 years, at least 15 days of sales | Up more than 40% and at least 30 days of sales |
| `PROMOTER_STAKE_FALLING` | 3 or more consecutive quarterly falls (0.5 points or more in total), or more than 2 points over 4 quarters | More than 5 points over 4 quarters, or both rules met |
| `OTHER_INCOME_DEPENDENCE` | Above 25% of PBT in each of the last 2 years | Above 50% in both |
| `PROMOTER_PLEDGE` (only when supplied) | Above 10%, or rising by 2% of the holding or more | Above 25%, or above 10% and rising |

* Fixtures at these thresholds: TATATECH `CASH_CONVERSION_WEAK` MEDIUM, RELIANCE `RECEIVABLES_STRETCHING` MEDIUM;
  TCS, MARUTI and ASIANPAINT none. No HIGH company flag fires on a fixture.
* `guidance` and `promoter_pledge` blocks in `analyst_inputs.json` (sourced, do not change the model), stored in
  the history record; `history.guidance_log()` is the input for scoring in step 6. A driver override can cite a
  guidance entry with `guidance_id`.
* Excel: company flags in their own block on Checks (MODEL CHECKS unaffected); Analyst Inputs has a
  "Changes the model" column. PDF: separate blocks for company flags and for guidance / pledge.

### Decisions for the reviewer (step 2b)

* The thresholds are starting values and were calibrated only against the five fixtures.
* Promoter falls below 0.5 points in total are ignored (TATATECH drifts 0.05 points, probably stock options).
* The 30-days-of-sales floor keeps RELIANCE receivables at MEDIUM (+58% but only 20 days).
* Other income is measured excluding exceptional items on both sides.
* When a measure cannot be computed (missing year, EBITDA or PBT not positive, no promoter row) no flag is raised.

### Open issues (step 2b)

* No fixture exercises a HIGH company flag end to end through the CLI.
* Guidance scoring is step 6; bank equivalents of these flags are step 4.
