"""The shared secret in `X-API-Key`. The API is reachable through a public tunnel."""

import secrets

from fastapi import HTTPException, Security
from fastapi.security import APIKeyHeader

from app.config import get_settings

_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def require_api_key(key: str | None = Security(_header)) -> None:
    expected = get_settings().api_key
    # Bytes, because compare_digest refuses non-ASCII text. An unset key lets nobody in.
    if not (expected and key and secrets.compare_digest(key.encode(), expected.encode())):
        raise HTTPException(
            status_code=401,
            detail="missing or wrong X-API-Key",
            headers={"WWW-Authenticate": "APIKey"},
        )
