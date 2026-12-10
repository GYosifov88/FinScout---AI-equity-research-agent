"""The shared secret in `X-API-Key`. The API is reachable through a public tunnel.

`ApiGate` checks requests before routing, so a request without the key, or with a large or
chunked body, is answered without its body ever being read. `require_api_key` checks the key
again on every protected route, in case the gate is ever left out.
"""

import secrets

from fastapi import HTTPException, Security
from fastapi.security import APIKeyHeader
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import get_settings

OPEN_PATHS = frozenset({"/health"})  # so n8n can tell offline from refused
MAX_BODY_BYTES = 1024  # a request is a ticker and a flag
MIN_KEY_LENGTH = 32  # secrets.token_urlsafe(32) gives 43

_header = APIKeyHeader(name="X-API-Key", auto_error=False)
_REFUSED = "missing or wrong X-API-Key"
_CHALLENGE = {"WWW-Authenticate": "APIKey"}


def key_is_valid(key: bytes | None) -> bool:
    expected = get_settings().api_key
    # Bytes, because compare_digest refuses non-ASCII text. An unset key lets nobody in.
    return bool(expected and key and secrets.compare_digest(key, expected.encode()))


def require_api_key(key: str | None = Security(_header)) -> None:
    # Starlette decodes headers as Latin-1, so encoding back gives the bytes that were sent.
    if not key_is_valid(key.encode("latin-1") if key else None):
        raise HTTPException(status_code=401, detail=_REFUSED, headers=_CHALLENGE)


class ApiGate:
    """ASGI middleware: body size, then the key, for every path but `OPEN_PATHS`."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in OPEN_PATHS:
            await self.app(scope, receive, send)
            return
        refusal = _refusal(scope["headers"])
        if refusal:
            await refusal(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _refusal(headers: list[tuple[bytes, bytes]]) -> JSONResponse | None:
    lengths = [v for n, v in headers if n == b"content-length"]
    chunked = any(n == b"transfer-encoding" and b"chunked" in v.lower() for n, v in headers)
    keys = [v for n, v in headers if n == b"x-api-key"]

    # Size first: it needs no secret, and a large body is refused whoever sends it.
    if chunked or any(not v.isdigit() or int(v) > MAX_BODY_BYTES for v in lengths):
        detail = f"the request body must be at most {MAX_BODY_BYTES} bytes, and not chunked"
        return JSONResponse({"detail": detail}, status_code=413)
    if len(keys) != 1 or not key_is_valid(keys[0]):
        return JSONResponse({"detail": _REFUSED}, status_code=401, headers=_CHALLENGE)
    return None
