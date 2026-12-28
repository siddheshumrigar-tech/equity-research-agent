"""MCP wiring and the ``equity-agent-server`` command. The only module that needs the optional ``mcp`` package.

    EQUITY_AGENT_SERVER_TOKEN=... equity-agent-server            (or: python -m equity_agent.server)

Transport: streamable HTTP at ``/mcp``, stateless, JSON responses. Stateless because every tool call is complete
in itself (jobs live in the job manager, on disk), so a client needs no session and a server restart loses nothing.

No ``from __future__ import annotations`` here: FastMCP reads the tool functions' annotations at registration, and
``Context`` is imported inside ``build_mcp`` so that importing this module does not need the ``mcp`` package.
"""
import argparse
import json
import logging
import sys
from typing import Any, Dict, List, Optional, Union

from .. import __version__
from .config import ENV, ENV_TOKEN, ConfigError, ServerConfig, is_loopback
from .http import SCOPE_KEY, BearerAuth, current_token_id
from .security import SecurityError, normalise_ticker
from .service import ToolService, fail

INSTRUCTIONS = """Equity Research Agent tool server (Indian NSE stocks; educational research, not investment advice).

Two-step flow, without touching the server's file system:
1. start_draft(ticker, refresh=False, filing_urls=None, pptx=False) -> job id. Poll job_status(job_id) until
   'done' (a draft can take minutes). Optional filing_urls (https:// .xml on NSE/BSE archive hosts) pre-fills
   <SYMBOL>_analyst_inputs.draft.json (key 'analyst_inputs_draft' in get_summary_and_files). pptx=true also
   writes the pitch deck <SYMBOL>_Pitch_Deck.pptx (key 'pptx'; start_render takes pptx too).
2. get_research_pack(ticker): numbers, flags_to_answer, tokens and the schemas for the two files you write.
3. Research the company, then write narrative JSON (required) and analyst inputs JSON (optional).
   validate_inputs(ticker, narrative, analyst_inputs) returns every error and lint in seconds; fix and repeat.
4. start_render(ticker, narrative, analyst_inputs) -> job id. Poll job_status until 'done'.
5. get_summary_and_files(ticker): summary.json content and the output file list. Download binary outputs
   (pdf, excel) via GET /files/<TICKER>/<key> with the same bearer token; inline base64 include_content is
   capped at 1 MB by default (configurable via EQUITY_AGENT_SERVER_MAX_FILE_BYTES).

Coverage mode (drafts only across 1-50 symbols):
- start_batch(tickers, refresh=False, refresh_if_new_results=False, fresh_hours=24.0, sector_report=False)
  -> job id. sector_report=true also writes sector_report.json / sector_report.pdf.
- Poll job_status(job_id) until 'done', then call get_batch_coverage() for coverage.json and
  coverage_json / coverage_excel / coverage_pdf / sector_report_json / sector_report_pdf files (or download
  GET /files/_batch/<key>).

A failed job carries the CLI exit code: 2 symbol not found, 3 company type not supported (insurers,
financial holding / investment companies; banks and NBFCs run through the lender model),
4 data validation failed, 5 network failure, 6 narrative or analyst inputs invalid, 1 other error.
Never type model numbers in the narrative: use the tokens from the research pack."""


def _token_id(ctx) -> str:
    """Id of the bearer token behind this tool call (set by ``http.BearerAuth``); raises if unauthenticated."""
    try:
        request = ctx.request_context.request
        tid = request.scope.get(SCOPE_KEY) if request is not None else None
        if tid:
            return tid
    except Exception:
        pass
    tid = current_token_id.get()
    if tid:
        return tid
    raise SecurityError("unauthorized", "Missing authenticated bearer token.")


def build_mcp(service: ToolService, cfg: ServerConfig):
    """A FastMCP server with the eight tools registered."""
    import anyio
    from mcp.server.fastmcp import Context, FastMCP
    from mcp.server.transport_security import TransportSecuritySettings
    from mcp.types import CallToolResult, TextContent

    if cfg.allowed_hosts:
        hosts = list(cfg.allowed_hosts)
        security = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts,
                                             allowed_origins=[f"https://{h}" for h in hosts]
                                             + [f"http://{h}" for h in hosts])
    elif is_loopback(cfg.host):
        security = None  # SDK default: only localhost Host headers are accepted
    else:  # public address: the Host header is the proxy's or the certificate's name, unknown here
        logging.getLogger(__name__).warning(
            "Binding to non-loopback address %s with %s unset: DNS-rebinding and Origin header checks are disabled. "
            "Set %s (for example, your public hostname) in production.",
            cfg.host, ENV["allowed_hosts"], ENV["allowed_hosts"],
        )
        security = TransportSecuritySettings(enable_dns_rebinding_protection=False)

    mcp = FastMCP("equity-research-agent", instructions=INSTRUCTIONS, host=cfg.host, port=cfg.port,
                  streamable_http_path="/mcp", stateless_http=True, json_response=True,
                  transport_security=security)

    def _tool_result(res: dict):
        if res.get("ok") is False:
            return CallToolResult(
                content=[TextContent(type="text", text=json.dumps(res, indent=2, ensure_ascii=False))],
                isError=True,
            )
        return res

    async def call(ctx, fn, *args, **kwargs) -> dict:
        try:
            tid = _token_id(ctx)
        except SecurityError as exc:
            return _tool_result(fail(exc.code, exc.message, **exc.extra))
        res = await anyio.to_thread.run_sync(lambda: fn(*args, token_id=tid, **kwargs))
        return _tool_result(res)

    @mcp.tool()
    async def start_draft(ticker: str, ctx: Context, refresh: bool = False,
                          filing_urls: Optional[List[str]] = None, pptx: bool = False) -> dict:
        """Step 1. Start a draft run for an NSE symbol (e.g. TATATECH): downloads Screener.in and market data,
        builds the model, a watermarked draft report and the research pack. Optional `filing_urls` (up to 10
        https:// .xml results-filing URLs on the NSE/BSE archive hosts) ingests XBRL segment tables and writes
        `<SYMBOL>_analyst_inputs.draft.json`. `pptx=true` also writes `<SYMBOL>_Pitch_Deck.pptx` (key 'pptx';
        non-financial companies only). Returns a job id at once; poll job_status. If a job for the ticker is
        already running, or a draft finished in the last 24 hours (without `filing_urls` or `pptx`), that job is
        returned instead (started=false); pass refresh=true to force new data."""
        return await call(ctx, service.start_draft, ticker, refresh=refresh, filing_urls=filing_urls, pptx=pptx)

    @mcp.tool()
    async def start_render(ticker: str, narrative: Union[Dict[str, Any], str], ctx: Context,
                           analyst_inputs: Optional[Union[Dict[str, Any], str]] = None, pptx: bool = False) -> dict:
        """Step 2. Start the final render from the draft's cached data. `narrative` is the CONTENT of
        <SYMBOL>_narrative.json (a JSON object or a JSON string), `analyst_inputs` optionally the content of
        <SYMBOL>_analyst_inputs.json. File paths are not accepted. The render uses exactly what is passed: without
        analyst_inputs, none are applied. `pptx=true` also writes the pitch deck `<SYMBOL>_Pitch_Deck.pptx` (key
        'pptx'). Returns a job id at once; poll job_status (exit code 6 = inputs invalid). Run validate_inputs
        first."""
        return await call(ctx, service.start_render, ticker, narrative, analyst_inputs, pptx=pptx)

    @mcp.tool()
    async def start_batch(tickers: List[str], ctx: Context, refresh: bool = False,
                          refresh_if_new_results: bool = False, fresh_hours: float = 24.0,
                          sector_report: bool = False) -> dict:
        """Start a coverage-mode batch run (drafts only) for 1-50 NSE symbols. Runs tickers sequentially in the
        background and writes per-ticker draft outputs plus `coverage.json`, `coverage.xlsx` and `coverage.pdf`;
        `sector_report=true` also writes `sector_report.json` / `sector_report.pdf` (keys `sector_report_json`,
        `sector_report_pdf`). Returns a job id at once; poll job_status, then call get_batch_coverage. Refused with
        `job_already_running` if a batch or a single-ticker job for any requested ticker is already active."""
        return await call(ctx, service.start_batch, tickers, refresh=refresh,
                          refresh_if_new_results=refresh_if_new_results, fresh_hours=fresh_hours,
                          sector_report=sector_report)

    @mcp.tool()
    async def job_status(job_id: str, ctx: Context) -> dict:
        """Status of a job: queued, running, done or failed, with the CLI exit code and a structured error
        (code, type, message) when it failed. `interrupted` is true when a server restart cut the job off."""
        return await call(ctx, service.job_status, job_id)

    @mcp.tool()
    async def get_research_pack(ctx: Context, ticker: Optional[str] = None, job_id: Optional[str] = None) -> dict:
        """The research pack (research_pack.json) of a finished draft, by ticker or job id: model numbers,
        flags_to_answer, tokens, drivers, and the schemas and writing rules for the narrative and analyst
        inputs."""
        return await call(ctx, service.get_research_pack, ticker, job_id)

    @mcp.tool()
    async def validate_inputs(ticker: str, ctx: Context,
                              narrative: Optional[Union[Dict[str, Any], str]] = None,
                              analyst_inputs: Optional[Union[Dict[str, Any], str]] = None) -> dict:
        """Check narrative and / or analyst-inputs CONTENT (JSON object or JSON string) against the model without
        rendering. Applies the same validation as the render and returns every error (each would stop the render
        with exit code 6) and the narrative lint. Uses cached data only, so a finished draft is needed. Takes a
        few seconds; use it in a loop until valid=true."""
        try:
            tid = _token_id(ctx)
            normalise_ticker(ticker)
            if service.validate_limiter.retry_after(tid) > 0:
                service.validate_limiter.hit(tid)
        except SecurityError as exc:
            return _tool_result(fail(exc.code, exc.message, **exc.extra))
        if service._validate_lock.locked():
            return _tool_result(fail("busy", "Validation is currently busy; retry shortly.", retry_after=2))
        res = await anyio.to_thread.run_sync(
            lambda: service.validate_inputs(ticker, narrative, analyst_inputs, token_id=tid)
        )
        return _tool_result(res)

    @mcp.tool()
    async def get_summary_and_files(ctx: Context, ticker: Optional[str] = None, job_id: Optional[str] = None,
                                    include_content: Optional[List[str]] = None) -> dict:
        """summary.json content (rating, target, flags, warnings, narrative_lint) and the list of the ticker's
        output files with size and SHA-256, by ticker or job id. Download binary outputs (pdf, excel) first via
        GET /files/<TICKER>/<key> with the same bearer token; inline base64
        include_content=["analyst_inputs_draft", ...] is capped at 1 MB by default (configurable via
        EQUITY_AGENT_SERVER_MAX_FILE_BYTES)."""
        return await call(ctx, service.get_summary_and_files, ticker, job_id, include_content)

    @mcp.tool()
    async def get_batch_coverage(ctx: Context, include_content: Optional[List[str]] = None) -> dict:
        """Read `coverage.json` and list the available batch coverage files (`coverage_json`, `coverage_excel`,
        `coverage_pdf`, and with sector_report `sector_report_json`, `sector_report_pdf`) in this token's workspace. Pass `include_content=["coverage_pdf", "coverage_excel"]` to
        receive base64 content (size-capped), or download `GET /files/_batch/<key>` with the same bearer token."""
        return await call(ctx, service.get_batch_coverage, include_content)

    return mcp


def build_app(cfg: ServerConfig, service: Optional[ToolService] = None):
    """``(ASGI app, service)``: the MCP streamable-HTTP app behind the bearer check. ``cfg`` must be validated."""
    service = service or ToolService(cfg)
    mcp = build_mcp(service, cfg)
    return BearerAuth(mcp.streamable_http_app(), cfg.token_set(), output_dir=cfg.output_dir,
                      max_request_bytes=cfg.max_request_bytes), service


def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="equity-agent-server",
        description="Equity Research Agent tool server (MCP over streamable HTTP). The bearer token is read from "
                    f"the environment variable {ENV_TOKEN} only, never from the command line.")
    ap.add_argument("--version", action="version", version=f"equity-agent-server {__version__}")
    ap.add_argument("--host", help=f"bind address (default 127.0.0.1; env {ENV['host']})")
    ap.add_argument("--port", type=int, help=f"port (default 8765; env {ENV['port']})")
    ap.add_argument("--tls-cert", help=f"TLS certificate file; the server then serves HTTPS (env {ENV['tls_cert']})")
    ap.add_argument("--tls-key", help=f"TLS private key file (env {ENV['tls_key']})")
    ap.add_argument("--behind-tls-proxy", action="store_const", const=True,
                    help="a TLS-terminating proxy is in front: allow plain HTTP on a non-loopback address "
                         f"(env {ENV['behind_tls_proxy']}=1)")
    ap.add_argument("--proxy-ips",
                    help="trusted proxy IP(s) or CIDR(s) for forwarded headers when --behind-tls-proxy is set "
                         f"(default 127.0.0.1; env {ENV['proxy_ips']})")
    ap.add_argument("--output-dir", help=f"output folder; tools read and write only here (env {ENV['output_dir']})")
    ap.add_argument("--cache-dir", help=f"Screener / yfinance cache folder (env {ENV['cache_dir']})")
    ap.add_argument("--offline", action="store_const", const=True,
                    help=f"run the engine on cached data only (env {ENV['offline']}=1)")
    ap.add_argument("--max-request-bytes", type=int,
                    help=f"raw HTTP request-body limit in bytes (env {ENV['max_request_bytes']})")
    ap.add_argument("--max-validates-per-hour", type=int,
                    help=f"validate_inputs calls per hour per token (env {ENV['max_validates_per_hour']})")
    ap.add_argument("--max-queued-per-token", type=int,
                    help=f"maximum queued jobs per token (env {ENV['max_queued_per_token']})")
    ap.add_argument("--max-queued", type=int,
                    help=f"maximum queued jobs across the server (env {ENV['max_queued']})")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        import mcp  # noqa: F401
        import uvicorn
    except ImportError as exc:
        print(f"equity-agent-server: the tool server needs the 'mcp' package ({exc}). Install it with "
              f"'pip install \"equity-research-agent[server]\"' or 'pip install -r requirements-server.txt'.",
              file=sys.stderr)
        return 1
    try:
        cfg = ServerConfig.from_env(host=args.host, port=args.port, tls_cert=args.tls_cert, tls_key=args.tls_key,
                                    behind_tls_proxy=args.behind_tls_proxy, proxy_ips=args.proxy_ips,
                                    output_dir=args.output_dir, cache_dir=args.cache_dir, offline=args.offline,
                                    max_request_bytes=args.max_request_bytes,
                                    max_validates_per_hour=args.max_validates_per_hour,
                                    max_queued_per_token=args.max_queued_per_token,
                                    max_queued=args.max_queued).validate()
    except ConfigError as exc:
        print(f"equity-agent-server: {exc}", file=sys.stderr)
        return 2
    app, service = build_app(cfg)
    mode = ("HTTPS (own certificate)" if cfg.tls else
            "HTTP behind a TLS-terminating proxy" if cfg.behind_tls_proxy and not is_loopback(cfg.host) else
            "HTTP on loopback only")
    print(f"equity-agent-server {__version__}: {cfg.scheme}://{cfg.host}:{cfg.port}/mcp | {mode} | "
          f"{len(cfg.tokens)} token(s) | output {cfg.output_dir} | cache {cfg.cache_dir}", file=sys.stderr)
    try:
        uvicorn.run(app, host=cfg.host, port=cfg.port, ssl_certfile=cfg.tls_cert if cfg.tls else None,
                    ssl_keyfile=cfg.tls_key if cfg.tls else None, log_level="info", access_log=False,
                    proxy_headers=cfg.behind_tls_proxy,
                    forwarded_allow_ips=cfg.proxy_ips if cfg.behind_tls_proxy else None,
                    server_header=False)
    finally:
        service.jobs.shutdown()
    return 0


def run() -> None:
    """Console-script entry point (``equity-agent-server``)."""
    sys.exit(main())


if __name__ == "__main__":
    run()
