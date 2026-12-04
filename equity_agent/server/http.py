"""ASGI wrapper around the MCP application. Standard library only (no ``mcp`` / ``starlette`` import).

Every HTTP request must carry ``Authorization: Bearer <token>``; the check runs before anything else and uses a
constant-time comparison (``security.TokenSet``). Two routes are answered here, the rest goes to the wrapped app:

* ``GET /healthz``                 no token; returns ``{"status": "ok"}`` only (for load balancers and Docker)
* ``GET /files/<TICKER>/<key>``    token required; one of the ticker's output files (key or file name as listed by
                                   ``get_summary_and_files``). Nothing outside the output directory can be named.

The id of the token that made the request is stored in ``scope["equity_agent.token_id"]`` and in the context
variable ``current_token_id`` for the rate limit.
"""
from __future__ import annotations

import contextvars
import json
from typing import Optional

from .security import SecurityError, TokenSet, normalise_ticker, token_workspace
from .service import output_file

current_token_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("equity_agent_token_id", default=None)
SCOPE_KEY = "equity_agent.token_id"
CHUNK = 1 << 16


async def _send_json(send, status: int, body: dict, headers=()) -> None:
    data = json.dumps(body).encode("utf-8")
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode()),
                            (b"cache-control", b"no-store"), *headers]})
    await send({"type": "http.response.body", "body": data})


def _header(scope, name: bytes) -> Optional[str]:
    for key, value in scope.get("headers") or ():
        if key.lower() == name:
            return value.decode("latin-1")
    return None


class BearerAuth:
    """ASGI middleware: bearer check, health route and the authenticated download route."""

    def __init__(self, app, tokens: TokenSet, output_dir=None):
        self.app = app
        self.tokens = tokens
        self.output_dir = output_dir

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind == "lifespan":
            return await self.app(scope, receive, send)
        if kind != "http":  # websockets are not part of the streamable HTTP transport
            if kind == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return None
        path = scope.get("path", "")
        if path == "/healthz" and scope.get("method") in ("GET", "HEAD"):
            return await _send_json(send, 200, {"status": "ok"})
        tid = self.tokens.identify_header(_header(scope, b"authorization"))
        if tid is None:
            return await _send_json(send, 401, {"error": "unauthorized",
                                                "message": "Send 'Authorization: Bearer <token>'."},
                                    headers=[(b"www-authenticate", b'Bearer realm="equity-agent"')])
        scope[SCOPE_KEY] = tid
        reset = current_token_id.set(tid)
        try:
            if path.startswith("/files/") and self.output_dir is not None:
                return await self._download(scope, send, tid)
            return await self.app(scope, receive, send)
        finally:
            current_token_id.reset(reset)

    async def _download(self, scope, send, tid: str):
        if scope.get("method") not in ("GET", "HEAD"):
            return await _send_json(send, 405, {"error": "method_not_allowed"}, headers=[(b"allow", b"GET, HEAD")])
        parts = scope["path"][len("/files/"):].split("/")
        try:
            if len(parts) != 2 or not parts[1]:
                raise SecurityError("not_found", "Use /files/<TICKER>/<key>.")
            sym = normalise_ticker(parts[0])
            ws = token_workspace(self.output_dir, tid)
            found = output_file(ws, sym, parts[1])
        except SecurityError as exc:
            status = 404 if exc.code == "not_found" else 400
            return await _send_json(send, status, {"error": exc.code, "message": exc.message})
        if found is None:
            return await _send_json(send, 404, {"error": "not_found",
                                                "message": "Not one of this ticker's output files."})
        path, name, media = found
        size = path.stat().st_size
        filename = name.rsplit("/", 1)[-1].replace('"', "")
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", media.encode()), (b"content-length", str(size).encode()),
                                (b"content-disposition", f'attachment; filename="{filename}"'.encode("latin-1", "replace")),
                                (b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff")]})
        if scope.get("method") == "HEAD":
            return await send({"type": "http.response.body", "body": b""})
        sent = 0
        with path.open("rb") as fh:
            while sent < size:
                chunk = fh.read(min(CHUNK, size - sent))
                if not chunk:
                    break
                sent += len(chunk)
                await send({"type": "http.response.body", "body": chunk, "more_body": sent < size})
        if sent < size:  # the file shrank while it was being sent: close the body
            await send({"type": "http.response.body", "body": b"", "more_body": False})
