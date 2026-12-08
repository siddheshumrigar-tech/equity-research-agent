"""Input and access rules of the tool server. Standard library only.

* ``normalise_ticker``  the strict symbol pattern (a ticker becomes part of a file name, a URL and a command line)
* ``check_filing_urls`` ``https://`` ``.xml`` results-filing URLs on the allow-listed exchange hosts
* ``confine``           resolve a path and refuse anything outside its base directory
* ``TokenSet``          bearer tokens, compared in constant time
* ``RateLimiter``       sliding-window limit on job starts, per token
* ``check_size``        size cap for narrative / analyst-inputs content
"""
from __future__ import annotations

import hashlib
import hmac
import math
import re
import threading
import time
from collections import deque
from pathlib import Path, PurePosixPath
from typing import Callable, Deque, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

from ..filings import ALLOWED_HOSTS


class SecurityError(Exception):
    """A request broke an access rule. ``code`` is the machine-readable error code returned to the caller."""

    def __init__(self, code: str, message: str, **extra):
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra


# --------------------------------------------------------------------------- #
# ticker
# --------------------------------------------------------------------------- #
# The engine accepts [A-Z0-9&\-_.]{1,20} after upper-casing. The server is stricter at the edges: the first
# character must be a letter or digit (so a ticker can never look like a command-line flag or a hidden file) and
# ".." is refused. Path separators, spaces, NUL and every other character are outside the pattern.
TICKER_RE = re.compile(r"[A-Z0-9][A-Z0-9&\-_.]{0,19}")
_EXCHANGE_SUFFIXES = (".NS", ".BO")


def normalise_ticker(ticker) -> str:
    """Upper-case, drop a ``.NS`` / ``.BO`` suffix (as the CLI does) and check the pattern; raises SecurityError."""
    if not isinstance(ticker, str):
        raise SecurityError("invalid_ticker", "ticker must be a string such as 'TATATECH'.")
    sym = ticker.strip().upper()
    for suffix in _EXCHANGE_SUFFIXES:
        if sym.endswith(suffix):
            sym = sym[: -len(suffix)]
            break
    if not TICKER_RE.fullmatch(sym) or ".." in sym or sym.endswith("."):
        raise SecurityError("invalid_ticker",
                            "ticker must be an NSE symbol: 1-20 characters from A-Z, 0-9, & - _ . starting with a "
                            "letter or digit (for example TATATECH, M&M, BAJAJ-AUTO).")
    return sym


check_ticker = normalise_ticker
MAX_BATCH_TICKERS = 50


def check_batch_tickers(tickers) -> List[str]:
    """Validate ``tickers`` for ``start_batch``: 1-50 NSE symbols, validated and deduplicated preserving order."""
    if isinstance(tickers, (str, bytes)) or not isinstance(tickers, (list, tuple)):
        raise SecurityError("invalid_ticker",
                            f"tickers must be a non-empty list of 1 to {MAX_BATCH_TICKERS} NSE symbols.")
    if not 1 <= len(tickers) <= MAX_BATCH_TICKERS:
        raise SecurityError("invalid_ticker",
                            f"tickers must contain 1 to {MAX_BATCH_TICKERS} symbols (got {len(tickers)}).")
    seen = set()
    out: List[str] = []
    for raw in tickers:
        sym = check_ticker(raw)
        if sym not in seen:
            seen.add(sym)
            out.append(sym)
    return out


def check_fresh_hours(fresh_hours) -> float:
    """Validate ``fresh_hours`` for ``start_batch``: finite non-negative number."""
    if isinstance(fresh_hours, bool) or not isinstance(fresh_hours, (int, float)):
        raise SecurityError("invalid_argument", "fresh_hours must be a non-negative number.")
    val = float(fresh_hours)
    if not math.isfinite(val) or val < 0.0:
        raise SecurityError("invalid_argument", "fresh_hours must be 0 or more.")
    return val

MAX_FILING_URLS = 10
MAX_FILING_URL_LENGTH = 2048


def check_filing_urls(filing_urls) -> List[str]:
    """Validate optional ``filing_urls`` for ``start_draft``: at most 10 ``https://`` ``.xml`` URLs on
    ``filings.ALLOWED_HOSTS`` (no local paths, arbitrary hosts, credentials, non-default ports, queries or flags)."""
    if filing_urls is None:
        return []
    if isinstance(filing_urls, (str, bytes)) or not isinstance(filing_urls, (list, tuple)):
        raise SecurityError("invalid_filing_url",
                            "filing_urls must be a list of https:// .xml URLs on the exchange archive hosts.")
    if len(filing_urls) > MAX_FILING_URLS:
        raise SecurityError("invalid_filing_url",
                            f"filing_urls accepts at most {MAX_FILING_URLS} URLs (got {len(filing_urls)}).")
    seen = set()
    out: List[str] = []
    for raw in filing_urls:
        if not isinstance(raw, str) or any(ch in raw for ch in ("\r", "\n", "\x00")):
            raise SecurityError("invalid_filing_url", "Each filing URL must be a single-line https:// .xml URL.")
        url = raw.strip()
        if not url or len(url) > MAX_FILING_URL_LENGTH or url.startswith("-") or not url.startswith("https://"):
            raise SecurityError("invalid_filing_url",
                                f"Filing URL must start with https:// on {', '.join(ALLOWED_HOSTS)}.")
        if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in url):
            raise SecurityError("invalid_filing_url", "Filing URL must not contain whitespace or control characters.")
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.username is not None or parsed.password is not None:
            raise SecurityError("invalid_filing_url",
                                f"Filing URL must use https:// on {', '.join(ALLOWED_HOSTS)}.")
        try:
            port = parsed.port
        except ValueError as exc:
            raise SecurityError("invalid_filing_url", "Filing URL has an invalid port.") from exc
        if port is not None or parsed.hostname not in ALLOWED_HOSTS or "@" in parsed.netloc:
            raise SecurityError("invalid_filing_url",
                                f"Filing URL host must be one of: {', '.join(ALLOWED_HOSTS)}.")
        if parsed.query or parsed.fragment or not parsed.path.startswith("/"):
            raise SecurityError("invalid_filing_url",
                                "Filing URL must point directly to an .xml file without query or fragment.")
        segments = parsed.path.split("/")
        if ".." in segments or "." in segments:
            raise SecurityError("invalid_filing_url", "Filing URL path must not contain '.' or '..'.")
        filename = PurePosixPath(parsed.path).name
        if not filename.lower().endswith(".xml") or len(filename) <= 4:
            raise SecurityError("invalid_filing_url", "Filing URL must end in .xml.")
        if url not in seen:
            seen.add(url)
            out.append(url)
    return out


# --------------------------------------------------------------------------- #
# paths
# --------------------------------------------------------------------------- #
def confine(base, *parts) -> Path:
    """``base / parts`` fully resolved (symlinks followed); raises SecurityError unless it is ``base`` or below."""
    root = Path(base).resolve()
    for part in parts:
        text = str(part)
        if "\x00" in text:
            raise SecurityError("path_not_allowed", "path contains a NUL byte.")
        if Path(text).is_absolute():
            raise SecurityError("path_not_allowed", "absolute paths are not accepted.")
    target = root.joinpath(*[str(p) for p in parts]).resolve()
    if target != root and root not in target.parents:
        raise SecurityError("path_not_allowed", "path is outside the server's output directory.")
    return target


# --------------------------------------------------------------------------- #
# content size
# --------------------------------------------------------------------------- #
def check_size(name: str, text: str, limit: int) -> int:
    """Byte length of ``text`` (UTF-8); raises SecurityError when it is over ``limit``."""
    n = len(text.encode("utf-8", errors="replace"))
    if n > limit:
        raise SecurityError("content_too_large", f"{name} is {n:,} bytes; the limit is {limit:,} bytes.")
    return n


# --------------------------------------------------------------------------- #
# error message sanitisation
# --------------------------------------------------------------------------- #
_ABS_POSIX_PATH_RE = re.compile(r"(?:(?<=^)|(?<=[\s('\"\[=:]))/(?:[A-Za-z0-9._-]+/)+[A-Za-z0-9._-]+")
_ABS_WIN_PATH_RE = re.compile(r"\b[A-Za-z]:\\(?:[^\\\s:'\",)\]]+\\)*[^\\\s:'\",)\]]+")


def sanitize_error_message(message: str, *roots, fallback: str = "Engine error.") -> str:
    """Strip multi-line Python tracebacks and server filesystem paths from an error string before returning it."""
    text = (message or "").strip()
    if not text or "Traceback (most recent call last):" in text:
        return fallback
    for root in roots:
        if not root:
            continue
        for candidate in {str(root), str(Path(root).resolve())}:
            if not candidate or candidate in ("/", ".", "\\"):
                continue
            for sep in ("/", "\\"):
                text = text.replace(candidate.rstrip("/\\") + sep, "")
            text = text.replace(candidate, "<path>")
    text = _ABS_POSIX_PATH_RE.sub("<path>", text)
    text = _ABS_WIN_PATH_RE.sub("<path>", text)
    return text


# --------------------------------------------------------------------------- #
# bearer tokens
# --------------------------------------------------------------------------- #
MIN_TOKEN_LENGTH = 16
MIN_TOKEN_DISTINCT = 8
DEFAULT_TOKEN_ID = "default"
TOKEN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


def parse_tokens(raw: Optional[str]) -> Tuple[str, ...]:
    """Tokens from the environment value: one token, or several separated by commas (one per client)."""
    return tuple(t.strip() for t in (raw or "").split(",") if t.strip())


def token_id(token: str) -> str:
    """A short, non-reversible label for a token (logs, job records, rate-limit key). Never the token itself."""
    return "tok-" + hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]


def normalise_token_id(tid: Optional[str] = None) -> str:
    """Safe, deterministic workspace identifier for a token (or ``'default'`` for direct unit-test calls)."""
    if tid is None:
        return DEFAULT_TOKEN_ID
    if not isinstance(tid, str):
        raise SecurityError("path_not_allowed", "token_id must be a string.")
    val = tid.strip() or DEFAULT_TOKEN_ID
    if not TOKEN_ID_RE.fullmatch(val) or val == "history":
        raise SecurityError("path_not_allowed", "invalid token workspace identifier.")
    return val


def token_workspace(output_dir, tid: Optional[str] = None) -> Path:
    """Per-token output directory ``<output_dir>/<token_id>``, strictly confined inside ``output_dir``."""
    return confine(output_dir, normalise_token_id(tid))


class TokenSet:
    """The accepted bearer tokens. ``identify`` compares SHA-256 digests with ``hmac.compare_digest`` and always
    checks every configured token, so timing reveals neither a token's content nor its length."""

    def __init__(self, tokens: Iterable[str]):
        toks = [t for t in tokens if t]
        if not toks:
            raise ValueError("at least one bearer token is required")
        short = [t for t in toks if len(t) < MIN_TOKEN_LENGTH]
        if short:
            raise ValueError(f"bearer tokens must be at least {MIN_TOKEN_LENGTH} characters long")
        low_entropy = [t for t in toks if len(set(t)) < MIN_TOKEN_DISTINCT]
        if low_entropy:
            raise ValueError(
                f"bearer tokens have insufficient entropy: at least {MIN_TOKEN_DISTINCT} distinct characters "
                "are required (character variety check)"
            )
        self._digests = [(hashlib.sha256(t.encode("utf-8")).digest(), token_id(t)) for t in toks]

    def __len__(self) -> int:
        return len(self._digests)

    def identify(self, presented: Optional[str]) -> Optional[str]:
        """The token id when ``presented`` is an accepted token, else None."""
        digest = hashlib.sha256((presented or "").encode("utf-8", errors="replace")).digest()
        found = None
        for known, tid in self._digests:
            if hmac.compare_digest(digest, known):
                found = tid
        return found if presented else None

    def identify_header(self, authorization: Optional[str]) -> Optional[str]:
        """Token id for an ``Authorization: Bearer <token>`` header value, else None."""
        scheme, _, value = (authorization or "").partition(" ")
        if scheme.lower() != "bearer":
            value = ""
        return self.identify(value.strip())


# --------------------------------------------------------------------------- #
# rate limit
# --------------------------------------------------------------------------- #
class RateLimiter:
    """At most ``limit`` events per ``window`` seconds for each key (sliding window, in memory, thread-safe)."""

    def __init__(self, limit: int, window: float, clock: Callable[[], float] = time.monotonic,
                 label: str = "job-start"):
        self.limit = int(limit)
        self.window = float(window)
        self.label = label
        self._clock = clock
        self._events: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def _trim(self, key: str, now: float) -> Deque[float]:
        q = self._events.setdefault(key, deque())
        while q and now - q[0] >= self.window:
            q.popleft()
        return q

    def retry_after(self, key: str) -> float:
        """0 when another event is allowed now, else the seconds until one is."""
        with self._lock:
            now = self._clock()
            q = self._trim(key, now)
            return 0.0 if len(q) < self.limit else max(0.0, self.window - (now - q[0]))

    def hit(self, key: str) -> None:
        """Record an event; raises SecurityError('rate_limited') when the key is over its limit."""
        with self._lock:
            now = self._clock()
            q = self._trim(key, now)
            if len(q) >= self.limit:
                wait = max(0.0, self.window - (now - q[0]))
                raise SecurityError("rate_limited",
                                    f"{self.label} limit reached ({self.limit} per {self.window:.0f} s); "
                                    f"try again in {wait:.0f} s.",
                                    retry_after=max(1, int(math.ceil(wait))))
            q.append(now)
