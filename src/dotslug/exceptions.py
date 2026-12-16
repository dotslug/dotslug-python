"""Exceptions for the Dotslug Python SDK."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .client import Usage


class DotslugError(Exception):
    """Base exception for all errors raised by the Dotslug SDK."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        agent_hint: str | None = None,
        upgrade_url: str | None = None,
        account_url: str | None = None,
        remaining: int | None = None,
        requested_units: int | None = None,
        recommended_pack: str | None = None,
        retry_after: int | None = None,
        usage: Usage | None = None,
        completed_usage: Usage | None = None,
        response_body: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.agent_hint = agent_hint
        self.upgrade_url = upgrade_url
        self.account_url = account_url
        self.remaining = remaining
        self.requested_units = requested_units
        self.recommended_pack = recommended_pack
        self.retry_after = retry_after
        self.usage = usage
        self.completed_usage = completed_usage
        self.response_body = response_body

    def __str__(self) -> str:
        if self.status_code is not None and self.code:
            return f"[{self.status_code} {self.code}] {self.message}"
        if self.status_code is not None:
            return f"[{self.status_code}] {self.message}"
        return self.message


class APIError(DotslugError):
    """Raised when the Dotslug API returns an error HTTP response (400, 413, 500, ...)."""


class AuthenticationError(APIError):
    """HTTP 401: ``api_key_required``, ``invalid_api_key`` or ``api_keys_unavailable``."""


class InsufficientCreditsError(APIError):
    """HTTP 402: ``quota_exceeded``, ``batch_upgrade_required``, ``deep_social_upgrade_required``, ``db_unavailable``."""


class RateLimitError(APIError):
    """HTTP 429: ``rate_limit_exceeded``. ``retry_after`` holds the wait in seconds when provided."""
