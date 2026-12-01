"""Authentication — the single place token checks happen (AGENTS.md rule 3).

Guarded surface: changes to this file (and `pulse/server.py` routing) should be
human-reviewed. Never inline auth checks in route handlers.
"""
from __future__ import annotations

import hmac
import os


class AuthError(Exception):
    """Raised when a request fails authentication. Carries an HTTP status."""

    def __init__(self, message: str, status: int = 401) -> None:
        super().__init__(message)
        self.status = status


def expected_token() -> str | None:
    """The API token from the environment. None means auth is not configured."""
    token = os.environ.get("PULSE_API_TOKEN", "")
    return token or None


def require_token(provided: str | None) -> None:
    """Validate a provided token against the configured one (constant-time).

    Raises AuthError(401) when the token is missing or wrong.
    Raises AuthError(503) when the server has no token configured — failing
    closed is deliberate: an unconfigured server must not accept writes.
    """
    expected = expected_token()
    if expected is None:
        raise AuthError("server auth is not configured (PULSE_API_TOKEN unset)", status=503)
    if not provided:
        raise AuthError("missing bearer token", status=401)
    if not hmac.compare_digest(provided, expected):
        raise AuthError("invalid bearer token", status=401)


def bearer_from_header(header_value: str | None) -> str | None:
    """Extract the token from an `Authorization: Bearer <token>` header."""
    if not header_value:
        return None
    parts = header_value.split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1]
    return None
