"""Server configuration: environment variables (and matching command-line flags), plus the start-up rules.

The server refuses to start without a bearer token, and it serves plain HTTP on a non-loopback address only when
it is told that a TLS-terminating proxy sits in front of it. See ``ServerConfig.validate``.
"""
from __future__ import annotations

import ipaddress
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Mapping, Optional, Tuple

from .security import MIN_TOKEN_DISTINCT, MIN_TOKEN_LENGTH, TokenSet, parse_tokens

ENV_TOKEN = "EQUITY_AGENT_SERVER_TOKEN"
ENV = {
    "host": "EQUITY_AGENT_SERVER_HOST",
    "port": "EQUITY_AGENT_SERVER_PORT",
    "tls_cert": "EQUITY_AGENT_SERVER_TLS_CERT",
    "tls_key": "EQUITY_AGENT_SERVER_TLS_KEY",
    "behind_tls_proxy": "EQUITY_AGENT_SERVER_BEHIND_TLS_PROXY",
    "proxy_ips": "EQUITY_AGENT_SERVER_PROXY_IPS",
    "allowed_hosts": "EQUITY_AGENT_SERVER_ALLOWED_HOSTS",
    "output_dir": "EQUITY_AGENT_OUTPUT_DIR",
    "cache_dir": "EQUITY_AGENT_CACHE_DIR",
    "offline": "EQUITY_AGENT_SERVER_OFFLINE",
    "rate_limit": "EQUITY_AGENT_SERVER_RATE_LIMIT",
    "rate_window": "EQUITY_AGENT_SERVER_RATE_WINDOW",
    "max_validates_per_hour": "EQUITY_AGENT_SERVER_MAX_VALIDATES_PER_HOUR",
    "max_input_bytes": "EQUITY_AGENT_SERVER_MAX_INPUT_BYTES",
    "max_request_bytes": "EQUITY_AGENT_SERVER_MAX_REQUEST_BYTES",
    "max_file_bytes": "EQUITY_AGENT_SERVER_MAX_FILE_BYTES",
    "draft_ttl": "EQUITY_AGENT_SERVER_DRAFT_TTL",
    "job_timeout": "EQUITY_AGENT_SERVER_JOB_TIMEOUT",
    "max_parallel": "EQUITY_AGENT_SERVER_MAX_PARALLEL",
    "max_queued_per_token": "EQUITY_AGENT_SERVER_MAX_QUEUED_PER_TOKEN",
    "max_queued": "EQUITY_AGENT_SERVER_MAX_QUEUED",
}
_TRUE = ("1", "true", "yes", "on")


class ConfigError(Exception):
    """The configuration does not allow the server to start."""


def is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def default_root() -> Path:
    """Same rule as the CLI: the source checkout when running from one, otherwise the working directory."""
    src = Path(__file__).resolve().parents[2]
    return src if (src / "generate_equity_report.py").exists() else Path.cwd()


def _flag(value) -> bool:
    return str(value or "").strip().lower() in _TRUE


@dataclass
class ServerConfig:
    tokens: Tuple[str, ...] = ()
    host: str = "127.0.0.1"
    port: int = 8765
    tls_cert: Optional[str] = None
    tls_key: Optional[str] = None
    behind_tls_proxy: bool = False  # plain HTTP on a public address is allowed only behind a TLS proxy
    proxy_ips: str = "127.0.0.1"  # trusted proxy IP(s)/CIDR(s) for forwarded headers when behind_tls_proxy is set
    allowed_hosts: Tuple[str, ...] = ()  # Host headers accepted (DNS-rebinding check); empty = SDK default
    output_dir: Path = Path("output")
    cache_dir: Path = Path("cache")
    offline: bool = False  # run the engine with --offline (cached data only); used by tests
    rate_limit: int = 20  # job starts ...
    rate_window: float = 3600.0  # ... per this many seconds, per token
    max_validates_per_hour: int = 120  # validate_inputs calls per hour, per token
    max_input_bytes: int = 512 * 1024  # narrative / analyst inputs content, each
    max_request_bytes: Optional[int] = None  # raw HTTP request body cap (defaults to 2 * max_input_bytes + 65536)
    max_file_bytes: int = 1 * 1024 * 1024  # largest file returned as base64 by get_summary_and_files (1 MB)
    draft_ttl: float = 24 * 3600.0  # a finished draft younger than this is reused (the engine's cache age)
    job_timeout: float = 1800.0  # a job running longer is stopped and marked failed
    max_parallel: int = 1  # jobs running at once (more than one multiplies the Screener request rate)
    max_queued_per_token: int = 5  # waiting jobs allowed per token
    max_queued: int = 10  # waiting jobs allowed across the whole server
    engine_cmd: List[str] = field(default_factory=lambda: [sys.executable, "-m", "equity_agent.cli"])
    _max_request_bytes_explicit: bool = field(default=False, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.max_request_bytes is None:
            self.max_request_bytes = 2 * int(self.max_input_bytes) + 65536
        else:
            self.max_request_bytes = int(self.max_request_bytes)
            self._max_request_bytes_explicit = True

    # ------------------------------------------------------------------ #
    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None, **overrides) -> "ServerConfig":
        """Environment values, then non-None ``overrides`` (command-line flags)."""
        env = os.environ if env is None else env
        root = default_root()
        cfg = cls(tokens=parse_tokens(env.get(ENV_TOKEN)), output_dir=root / "output", cache_dir=root / "cache")
        try:
            for name, var in ENV.items():
                raw = env.get(var)
                if raw is None or str(raw).strip() == "":
                    continue
                cfg._set(name, raw)
            for name, value in overrides.items():
                if value is not None:
                    cfg._set(name, value)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"invalid server setting: {exc}") from exc
        return cfg

    def _set(self, name: str, raw) -> None:
        if name in ("behind_tls_proxy", "offline"):
            value = raw if isinstance(raw, bool) else _flag(raw)
        elif name in ("port", "rate_limit", "max_validates_per_hour", "max_input_bytes", "max_request_bytes",
                      "max_file_bytes", "max_parallel", "max_queued_per_token", "max_queued"):
            value = int(raw)
        elif name in ("rate_window", "draft_ttl", "job_timeout"):
            value = float(raw)
        elif name in ("output_dir", "cache_dir"):
            value = Path(raw)
        elif name == "allowed_hosts":
            value = tuple(h.strip() for h in str(raw).split(",") if h.strip())
        elif name == "proxy_ips":
            value = str(raw).strip()
        else:
            value = str(raw)
        setattr(self, name, value)
        if name == "max_request_bytes":
            self._max_request_bytes_explicit = True
        elif name == "max_input_bytes" and not self._max_request_bytes_explicit:
            self.max_request_bytes = 2 * value + 65536

    # ------------------------------------------------------------------ #
    @property
    def tls(self) -> bool:
        return bool(self.tls_cert and self.tls_key)

    @property
    def scheme(self) -> str:
        return "https" if self.tls else "http"

    @property
    def jobs_dir(self) -> Path:
        return Path(self.output_dir) / ".jobs"

    def token_set(self) -> TokenSet:
        return TokenSet(self.tokens)

    def validate(self) -> "ServerConfig":
        """Apply the start-up rules; raises ConfigError. Resolves and creates the output and cache folders."""
        if not self.tokens:
            raise ConfigError(f"{ENV_TOKEN} is not set. The server does not start without a bearer token "
                              f"(at least {MIN_TOKEN_LENGTH} characters and {MIN_TOKEN_DISTINCT} distinct characters; "
                              f"for example: openssl rand -hex 32).")
        try:
            self.token_set()
        except ValueError as exc:
            raise ConfigError(f"{ENV_TOKEN}: {exc}.") from exc
        if not str(self.proxy_ips).strip():
            raise ConfigError("proxy_ips must not be empty.")
        if bool(self.tls_cert) != bool(self.tls_key):
            raise ConfigError("TLS needs both a certificate and a key "
                              f"({ENV['tls_cert']} and {ENV['tls_key']}).")
        if self.tls:
            for label, p in (("certificate", self.tls_cert), ("key", self.tls_key)):
                if not Path(p).is_file():
                    raise ConfigError(f"TLS {label} file not found: {p}")
        elif not is_loopback(self.host) and not self.behind_tls_proxy:
            raise ConfigError(
                f"Refusing to serve plain HTTP on {self.host}. Either give the server a certificate "
                f"({ENV['tls_cert']} / {ENV['tls_key']}), or set {ENV['behind_tls_proxy']}=1 when a TLS-terminating "
                f"proxy is in front of it, or bind to 127.0.0.1.")
        if not 0 < self.port < 65536:
            raise ConfigError(f"port {self.port} is out of range.")
        for name in ("rate_limit", "max_validates_per_hour", "max_input_bytes", "max_request_bytes",
                     "max_file_bytes", "max_parallel", "max_queued_per_token", "max_queued"):
            if getattr(self, name) < 1:
                raise ConfigError(f"{name} must be at least 1.")
        for name in ("rate_window", "draft_ttl", "job_timeout"):
            if getattr(self, name) <= 0:
                raise ConfigError(f"{name} must be positive.")
        self.output_dir = Path(self.output_dir).resolve()
        self.cache_dir = Path(self.cache_dir).resolve()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        return self
