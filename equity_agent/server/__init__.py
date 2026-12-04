"""Tool server: the engine as six MCP tools over HTTP for a remote host agent (Hermes, Claude, Codex).

Layout (only ``app.py`` needs the optional ``mcp`` package; everything else is plain standard library):

    security.py   ticker pattern, path confinement, bearer tokens (constant-time), rate limit, size caps
    config.py     ServerConfig from environment variables / command-line flags, start-up rules (token, TLS)
    jobs.py       background jobs that run the CLI in a subprocess; state persisted under <output>/.jobs
    service.py    the six tools as plain functions returning JSON-ready dicts
    http.py       ASGI wrapper: bearer check on every request, /healthz, authenticated /files download
    app.py        FastMCP wiring (streamable HTTP) and the ``equity-agent-server`` entry point

The server makes no LLM calls and changes no model numbers: jobs run the same CLI a host agent would run.
"""
from .config import ConfigError, ServerConfig
from .jobs import Job, JobManager
from .security import (RateLimiter, SecurityError, TokenSet, confine, normalise_ticker)
from .service import ToolService

__all__ = ["ConfigError", "ServerConfig", "Job", "JobManager", "RateLimiter", "SecurityError", "TokenSet", "confine",
           "normalise_ticker", "ToolService"]
