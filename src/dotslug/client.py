"""Sync and async HTTP clients for the Dotslug domain & username availability API."""

from __future__ import annotations

import ipaddress
import math
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterator, List, Mapping, Optional, Sequence
from urllib.parse import urlsplit

import httpx

from ._version import __version__
from .exceptions import (
    APIError,
    AuthenticationError,
    DotslugError,
    InsufficientCreditsError,
    RateLimitError,
)
from .types import BatchCheckResponse, HandlePlatform, HandlePreset, NameCheckResponse, TldPreset

DEFAULT_BASE_URL = "https://dotslug.com"
DEFAULT_TIMEOUT = 60.0
CHECK_PATH = "/api/v1/check"
SDK_USER_AGENT = f"dotslug-python/{__version__}"
API_KEY_ENV = "DOTSLUG_API_KEY"

MAX_BATCH_SIZE = 50
MAX_DEEP_SOCIAL_BATCH_SIZE = 10
DEEP_SOCIAL_PLATFORMS = frozenset({"producthunt", "instagram", "reddit", "linkedin"})


# --------------------------------------------------------------------------- results


@dataclass(frozen=True)
class Usage:
    """Quota metadata parsed from ``X-Dotslug-*`` response headers (``None`` when absent)."""

    remaining: Optional[int] = None
    plan: Optional[str] = None
    units_charged: Optional[int] = None
    refund_status: Optional[str] = None
    warning: Optional[str] = None

    @classmethod
    def from_headers(cls, headers: httpx.Headers) -> Usage:
        refund_status = (headers.get("x-dotslug-refund-status") or "").strip() or None
        return cls(
            remaining=_parse_int(headers.get("x-dotslug-remaining")),
            plan=headers.get("x-dotslug-plan") or None,
            units_charged=_parse_int(headers.get("x-dotslug-units-charged")),
            refund_status=refund_status,
            warning=headers.get("x-dotslug-warning") or None,
        )


@dataclass(frozen=True)
class CheckResult:
    """One name check. ``data`` is the raw ``NameCheckResponse``; ``usage`` holds quota headers.

    Item access is forwarded to ``data`` (``result["domains"]``).
    """

    data: NameCheckResponse
    usage: Usage = field(default_factory=Usage)

    def __getitem__(self, key: str) -> Any:
        return self.data[key]  # type: ignore[literal-required]

    @property
    def domains(self) -> list:
        return list(self.data.get("domains", []))

    @property
    def handles(self) -> list:
        return list(self.data.get("handles", []))

    @property
    def summary(self) -> Mapping[str, int]:
        return self.data["summary"]


@dataclass(frozen=True)
class BatchResult:
    """A batch check. ``data`` is the raw ``BatchCheckResponse``; ``usage`` holds quota headers.

    Iterating yields each ``NameCheckResponse``; ``len()`` is the number of results.
    """

    data: BatchCheckResponse
    usage: Usage = field(default_factory=Usage)

    def __getitem__(self, key: str) -> Any:
        return self.data[key]  # type: ignore[literal-required]

    def __iter__(self) -> Iterator[NameCheckResponse]:
        return iter(self.data["results"])

    def __len__(self) -> int:
        return len(self.data["results"])

    @property
    def results(self) -> List[NameCheckResponse]:
        return list(self.data["results"])


# --------------------------------------------------------------------------- parsing


def _parse_int(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        return int(raw.strip())
    except ValueError:
        return None


def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _build_api_exception(response: httpx.Response) -> APIError:
    status_code = response.status_code
    retry_after = _parse_int(response.headers.get("retry-after"))
    usage = Usage.from_headers(response.headers)

    body: Any = None
    try:
        body = response.json()
    except (ValueError, UnicodeDecodeError, RecursionError, httpx.HTTPError):
        body = None

    error_obj = body.get("error") if isinstance(body, dict) else None
    if isinstance(error_obj, dict):
        message = _str_or_none(error_obj.get("message")) or f"Dotslug API returned HTTP {status_code}."
        if retry_after is None:
            retry_after = _int_or_none(error_obj.get("retryAfter"))
        kwargs: dict[str, Any] = {
            "code": _str_or_none(error_obj.get("code")),
            "agent_hint": _str_or_none(error_obj.get("agentHint")),
            "upgrade_url": _str_or_none(error_obj.get("upgradeUrl")),
            "account_url": _str_or_none(error_obj.get("accountUrl")),
            "remaining": _int_or_none(error_obj.get("remaining")),
            "requested_units": _int_or_none(error_obj.get("requestedUnits")),
            "recommended_pack": _str_or_none(error_obj.get("recommendedPack")),
        }
        response_body: Any = body
    else:
        try:
            text = response.text.strip()
        except (UnicodeDecodeError, RecursionError, httpx.HTTPError):
            text = ""
        message = text[:200] if text else f"Dotslug API returned HTTP {status_code}."
        kwargs = {}
        response_body = body if body is not None else (text or None)

    kwargs.update(
        status_code=status_code,
        retry_after=retry_after,
        usage=usage,
        response_body=response_body,
    )

    if status_code == 401:
        return AuthenticationError(message, **kwargs)
    if status_code == 402:
        return InsufficientCreditsError(message, **kwargs)
    if status_code == 429:
        return RateLimitError(message, **kwargs)
    return APIError(message, **kwargs)


def _decode(response: httpx.Response) -> dict[str, Any]:
    if response.status_code >= 400:
        raise _build_api_exception(response)
    usage = Usage.from_headers(response.headers)
    try:
        data = response.json()
    except (ValueError, UnicodeDecodeError, RecursionError, httpx.HTTPError) as exc:
        try:
            raw_preview = response.text[:200] or None
        except (UnicodeDecodeError, RecursionError, httpx.HTTPError):
            raw_preview = None
        raise APIError(
            f"Dotslug API returned invalid JSON (HTTP {response.status_code}).",
            status_code=response.status_code,
            usage=usage,
            response_body=raw_preview,
        ) from exc
    if not isinstance(data, dict):
        raise APIError(
            f"Unexpected response from Dotslug API: expected a JSON object, got {type(data).__name__}.",
            status_code=response.status_code,
            usage=usage,
            response_body=data,
        )
    return data


_MAX_SAFE_INT = (2**53) - 1
_VALID_STATUSES = frozenset({"available", "taken", "uncertain"})
_VALID_DOMAIN_METHODS = frozenset({"rdap", "whois", "dns", "upstream", "cache"})
_VALID_HANDLE_METHODS = frozenset({"http", "registry", "api", "xfeed", "h" + "op", "proxy", "cache", "skipped"})
_VALID_REGISTRARS = frozenset({"cloudflare", "porkbun", "spaceship", "dynadot", "namecheap", "namecom", "godaddy"})
_VALID_HANDLE_PLATFORMS = frozenset({
    "x", "github", "npm", "pypi", "youtube", "bluesky", "telegram", "discord",
    "gitlab", "huggingface", "dockerhub", "crates", "rubygems", "homebrew", "devto", "hackernews",
    "substack", "medium", "figma", "dribbble", "gumroad", "linktree", "buymeacoffee", "producthunt",
    "tiktok", "twitch", "pinterest", "instagram", "reddit", "linkedin",
})
_VALID_HANDLE_CATEGORIES = frozenset({"core", "dev", "creator", "social"})
_VALID_HANDLE_TIERS = frozenset({"direct", "xfeed", "deep_proxy"})
_VALID_TLD_PRESETS = frozenset({"core", "brand", "tech", "creator", "all"})
_VALID_HANDLE_PRESETS = frozenset({"core", "dev", "creator", "social", "all"})
_VALID_TLD_RE = re.compile(r"[a-z]{2,24}")
_UTC_DATETIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z")
_ASCII_PRINTABLE_URL_RE = re.compile(r"[\x21-\x7e]+")
_RAW_HTTP_AUTH_RE = re.compile(r"https?://([^/?#]+)(?:[/?#]|$)", re.IGNORECASE)
_DNS_LABEL_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_NUMERIC_OR_HEX_LABEL_RE = re.compile(r"(?:\d+|0x[0-9a-fA-F]+)", re.IGNORECASE)
_NUMERIC_DOT_RE = re.compile(r"[\d.]+")
_STRICT_IPV4_RE = re.compile(r"(?:0|[1-9]\d{0,2})(?:\.(?:0|[1-9]\d{0,2})){3}")
_SUMMARY_FIELDS = (
    "availableDomains",
    "takenDomains",
    "uncertainDomains",
    "availableHandles",
    "takenHandles",
    "uncertainHandles",
)


def _is_non_negative_finite(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        fval = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(fval) and fval >= 0


def _is_non_negative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= _MAX_SAFE_INT


def _is_valid_ipv4(host: str) -> bool:
    if not _STRICT_IPV4_RE.fullmatch(host):
        return False
    try:
        ipaddress.IPv4Address(host)
        return True
    except ValueError:
        return False


def _is_valid_dns_host(host: str) -> bool:
    trimmed = host[:-1] if host.endswith(".") else host
    if not trimmed or len(trimmed) > 253 or ".." in trimmed:
        return False
    labels = trimmed.split(".")
    if not all(_DNS_LABEL_RE.fullmatch(label) for label in labels):
        return False
    return not _NUMERIC_OR_HEX_LABEL_RE.fullmatch(labels[-1])


def _is_http_url(value: Any) -> bool:
    if not isinstance(value, str) or not _ASCII_PRINTABLE_URL_RE.fullmatch(value):
        return False
    auth_match = _RAW_HTTP_AUTH_RE.match(value)
    if not auth_match:
        return False
    authority = auth_match.group(1)
    if "@" in authority:
        return False
    raw_host = authority
    if authority.startswith("["):
        close_idx = authority.find("]")
        if close_idx <= 1:
            return False
        raw_host = authority[: close_idx + 1]
        if "%" in raw_host:
            return False
        rest = authority[close_idx + 1 :]
        if rest:
            if not re.fullmatch(r":\d+", rest):
                return False
            p = int(rest[1:])
            if p < 1 or p > 65535:
                return False
    elif ":" in authority:
        colon_idx = authority.find(":")
        if colon_idx == 0 or authority.find(":", colon_idx + 1) != -1:
            return False
        port_str = authority[colon_idx + 1 :]
        if not re.fullmatch(r"\d+", port_str):
            return False
        p = int(port_str)
        if p < 1 or p > 65535:
            return False
        raw_host = authority[:colon_idx]
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    host = parsed.hostname
    if not host or "%" in host:
        return False
    if raw_host.startswith("["):
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            return False
    elif _NUMERIC_DOT_RE.fullmatch(raw_host) or _NUMERIC_DOT_RE.fullmatch(host):
        return _is_valid_ipv4(raw_host) and _is_valid_ipv4(host)
    elif _is_valid_ipv4(raw_host) and _is_valid_ipv4(host):
        return True
    elif not _is_valid_dns_host(raw_host) or not _is_valid_dns_host(host):
        return False
    return port is None or 1 <= port <= 65535


def _is_iso_datetime(value: Any) -> bool:
    if not isinstance(value, str) or not _UTC_DATETIME_RE.fullmatch(value):
        return False
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        return False
    return parsed.tzinfo is not None


def _is_valid_quote(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    registrar = value.get("registrar")
    tld = value.get("tld")
    return (
        isinstance(registrar, str)
        and registrar in _VALID_REGISTRARS
        and isinstance(value.get("registrarName"), str)
        and bool(value.get("registrarName"))
        and isinstance(tld, str)
        and bool(_VALID_TLD_RE.fullmatch(tld))
        and _is_non_negative_finite(value.get("firstYearUsd"))
        and _is_non_negative_finite(value.get("renewalUsd"))
        and value.get("currency") == "USD"
        and isinstance(value.get("atCost"), bool)
        and _is_http_url(value.get("buyUrl"))
        and ("note" not in value or isinstance(value["note"], str))
    )


def _is_valid_summary(value: Any) -> bool:
    return isinstance(value, dict) and all(_is_non_negative_int(value.get(k)) for k in _SUMMARY_FIELDS)


def _is_valid_meta(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    tld_preset = value.get("tldPreset")
    handle_preset = value.get("handlePreset")
    return (
        ("tldPreset" not in value or (isinstance(tld_preset, str) and tld_preset in _VALID_TLD_PRESETS))
        and ("handlePreset" not in value or (isinstance(handle_preset, str) and handle_preset in _VALID_HANDLE_PRESETS))
        and ("deepSocialIncluded" not in value or isinstance(value["deepSocialIncluded"], bool))
        and ("unitsCharged" not in value or _is_non_negative_int(value["unitsCharged"]))
    )


def _is_valid_domain_result(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    tld = value.get("tld")
    status = value.get("status")
    method = value.get("method")
    registrars = value.get("registrars")
    return (
        isinstance(value.get("domain"), str)
        and bool(value.get("domain"))
        and isinstance(tld, str)
        and bool(_VALID_TLD_RE.fullmatch(tld))
        and isinstance(status, str)
        and status in _VALID_STATUSES
        and isinstance(method, str)
        and method in _VALID_DOMAIN_METHODS
        and isinstance(value.get("cached"), bool)
        and _is_iso_datetime(value.get("checkedAt"))
        and _is_non_negative_finite(value.get("latencyMs"))
        and isinstance(registrars, list)
        and all(_is_valid_quote(q) for q in registrars)
        and "cheapestFirstYear" in value
        and (value["cheapestFirstYear"] is None or _is_valid_quote(value["cheapestFirstYear"]))
        and "cheapestRenewal" in value
        and (value["cheapestRenewal"] is None or _is_valid_quote(value["cheapestRenewal"]))
        and "vaneformSlug" in value
        and (value["vaneformSlug"] is None or isinstance(value["vaneformSlug"], str))
        and "vaneformUrl" in value
        and (value["vaneformUrl"] is None or _is_http_url(value["vaneformUrl"]))
        and ("reason" not in value or isinstance(value["reason"], str))
    )


def _is_valid_handle_result(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    platform = value.get("platform")
    status = value.get("status")
    method = value.get("method")
    category = value.get("category")
    tier = value.get("tier")
    return (
        isinstance(platform, str)
        and platform in _VALID_HANDLE_PLATFORMS
        and isinstance(value.get("platformLabel"), str)
        and bool(value.get("platformLabel"))
        and isinstance(value.get("handle"), str)
        and bool(value.get("handle"))
        and isinstance(status, str)
        and status in _VALID_STATUSES
        and _is_http_url(value.get("profileUrl"))
        and isinstance(method, str)
        and method in _VALID_HANDLE_METHODS
        and isinstance(value.get("cached"), bool)
        and _is_iso_datetime(value.get("checkedAt"))
        and _is_non_negative_finite(value.get("latencyMs"))
        and ("category" not in value or (isinstance(category, str) and category in _VALID_HANDLE_CATEGORIES))
        and ("tier" not in value or (isinstance(tier, str) and tier in _VALID_HANDLE_TIERS))
        and ("reason" not in value or isinstance(value["reason"], str))
    )


def _is_valid_single_result(data: Any, expected_name: Optional[str] = None) -> bool:
    if not isinstance(data, dict):
        return False
    query = data.get("query")
    slug = data.get("slug")
    req_tld = data.get("requestedTld")
    domains = data.get("domains")
    handles = data.get("handles")
    return (
        isinstance(query, str)
        and bool(query.strip())
        and (expected_name is None or query == expected_name)
        and isinstance(slug, str)
        and bool(slug.strip())
        and "requestedTld" in data
        and (req_tld is None or (isinstance(req_tld, str) and bool(_VALID_TLD_RE.fullmatch(req_tld))))
        and _is_valid_summary(data.get("summary"))
        and _is_iso_datetime(data.get("checkedAt"))
        and _is_non_negative_finite(data.get("durationMs"))
        and isinstance(domains, list)
        and all(_is_valid_domain_result(item) for item in domains)
        and isinstance(handles, list)
        and all(_is_valid_handle_result(item) for item in handles)
        and ("meta" not in data or _is_valid_meta(data["meta"]))
    )


def _validate_single_response(
    data: dict[str, Any], expected_name: str, usage: Usage
) -> dict[str, Any]:
    if not _is_valid_single_result(data, expected_name):
        raise APIError(
            "Unexpected name-check response shape from Dotslug API.",
            status_code=200,
            usage=usage,
            response_body=data,
        )
    return data


def _validate_batch_response(
    data: dict[str, Any], expected_names: Sequence[str], usage: Usage
) -> dict[str, Any]:
    results = data.get("results")
    count = data.get("count")
    expected_count = len(expected_names)
    if (
        isinstance(count, bool)
        or not isinstance(count, int)
        or count != expected_count
        or not _is_non_negative_finite(data.get("durationMs"))
        or not isinstance(results, list)
        or len(results) != expected_count
        or not all(
            _is_valid_single_result(item, expected_name)
            for item, expected_name in zip(results, expected_names)
        )
    ):
        raise APIError(
            f"Unexpected batch response from Dotslug API: expected {expected_count} ordered result(s).",
            status_code=200,
            usage=usage,
            response_body=data,
        )
    return data


# --------------------------------------------------------------------------- request building


def _string_list(value: Sequence[str], field_name: str) -> list[str]:
    if isinstance(value, (str, bytes)):
        raise TypeError(f"{field_name} must be a list of strings, not a single string.")
    items = list(value)
    if not all(isinstance(item, str) for item in items):
        raise TypeError(f"Every entry in {field_name} must be a string.")
    return items


def _require_name(name: str) -> str:
    if not isinstance(name, str):
        raise TypeError("name must be a string.")
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("name must not be empty.")
    return cleaned


def _require_names(names: Sequence[str]) -> list[str]:
    items = _string_list(names, "names")
    cleaned = [_require_name(item) for item in items]
    if not cleaned:
        raise ValueError("names must contain at least one name.")
    return cleaned


def _options(
    *,
    tlds: Sequence[str] | None,
    handles: Sequence[HandlePlatform] | Sequence[str] | None,
    tld_preset: TldPreset | str | None,
    handle_preset: HandlePreset | str | None,
    deep_social: bool | None,
    include_domains: bool | None,
    include_handles: bool | None,
    force_refresh: bool | None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if tlds is not None:
        body["tlds"] = [t.strip().lstrip(".").lower() for t in _string_list(tlds, "tlds")]
    if handles is not None:
        body["handles"] = _string_list(handles, "handles")
    if tld_preset is not None:
        body["tldPreset"] = tld_preset
    if handle_preset is not None:
        body["handlePreset"] = handle_preset
    if deep_social is not None:
        body["deepSocial"] = bool(deep_social)
    if include_domains is not None:
        body["includeDomains"] = bool(include_domains)
    if include_handles is not None:
        body["includeHandles"] = bool(include_handles)
    if force_refresh is not None:
        body["forceRefresh"] = bool(force_refresh)
    return body


def _has_deep_social_targets(
    deep_social: bool | None,
    handles: Sequence[HandlePlatform] | Sequence[str] | None,
    handle_preset: HandlePreset | str | None,
    include_handles: bool | None,
) -> bool:
    if include_handles is False:
        return False
    if handles is not None:
        return any(str(item).strip().lower() in DEEP_SOCIAL_PLATFORMS for item in handles)
    if handle_preset is not None:
        return bool(deep_social) and handle_preset in ("creator", "social", "all")
    return False


def _chunk_size(
    deep_social: bool | None,
    handles: Sequence[HandlePlatform] | Sequence[str] | None,
    handle_preset: HandlePreset | str | None,
    include_handles: bool | None,
    chunk_size: int | None,
) -> int:
    limit = (
        MAX_DEEP_SOCIAL_BATCH_SIZE
        if _has_deep_social_targets(deep_social, handles, handle_preset, include_handles)
        else MAX_BATCH_SIZE
    )
    if chunk_size is None:
        return limit
    if not isinstance(chunk_size, int) or chunk_size < 1:
        raise ValueError("chunk_size must be a positive integer.")
    return min(chunk_size, limit)


_REFUND_STATUS_RANK = {
    "open": 1,
    "refund_uncertain": 2,
    "debit_uncertain": 3,
}


def _pick_higher_refund_status(a: Optional[str], b: Optional[str]) -> Optional[str]:
    if not a:
        return b
    if not b:
        return a
    return b if _REFUND_STATUS_RANK.get(b, 0) > _REFUND_STATUS_RANK.get(a, 0) else a


def _merge_usage(usages: Sequence[Usage]) -> Usage:
    units: int | None = None
    refund_status: str | None = None
    for usage in usages:
        if usage.units_charged is not None:
            units = (units or 0) + usage.units_charged
        refund_status = _pick_higher_refund_status(refund_status, usage.refund_status)
    last = usages[-1]
    return Usage(
        remaining=last.remaining,
        plan=last.plan,
        units_charged=units,
        refund_status=refund_status,
        warning=last.warning,
    )


def _merge_batches(parts: list[tuple[dict[str, Any], Usage]]) -> BatchResult:
    results: list[Any] = []
    duration = 0.0
    for data, _usage in parts:
        results.extend(data["results"])
        duration += float(data["durationMs"])
    merged: dict[str, Any] = {"results": results, "count": len(results), "durationMs": duration}
    return BatchResult(
        data=merged,  # type: ignore[arg-type]
        usage=_merge_usage([usage for _, usage in parts]),
    )


class _BaseDotslugClient:
    """Shared configuration for the sync and async clients."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float | httpx.Timeout | None = DEFAULT_TIMEOUT,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        resolved = api_key if api_key is not None else os.environ.get(API_KEY_ENV, "")
        resolved = resolved.strip()
        cleaned_base = base_url.strip().rstrip("/")
        if not cleaned_base:
            raise ValueError("base_url must not be empty.")

        self._api_key: str | None = resolved or None
        self._base_url = cleaned_base
        self._timeout = timeout
        merged = {
            "Accept": "application/json",
            "User-Agent": SDK_USER_AGENT,
        }
        if self._api_key:
            merged["Authorization"] = f"Bearer {self._api_key}"
        if headers:
            merged.update(headers)
        self._headers = merged

    @property
    def base_url(self) -> str:
        """Configured API base URL without trailing slash."""
        return self._base_url

    @property
    def has_api_key(self) -> bool:
        """``True`` when requests are authenticated; ``False`` means anonymous (15 units/24h per IP, batch <= 3)."""
        return self._api_key is not None


class DotslugClient(_BaseDotslugClient):
    """Synchronous Dotslug client.

    ``api_key`` defaults to the ``DOTSLUG_API_KEY`` environment variable. Without a key the
    client runs anonymously (15 Core units / 24h per IP, batch <= 3).
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float | httpx.Timeout | None = DEFAULT_TIMEOUT,
        headers: Mapping[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        super().__init__(api_key, base_url=base_url, timeout=timeout, headers=headers)
        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            self._client = httpx.Client(timeout=self._timeout, transport=transport)
            self._owns_client = True

    def __enter__(self) -> DotslugClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP client if this instance created it."""
        if self._owns_client:
            self._client.close()

    def _post(self, body: dict[str, Any]) -> tuple[dict[str, Any], Usage]:
        try:
            response = self._client.post(f"{self._base_url}{CHECK_PATH}", json=body, headers=self._headers)
            return _decode(response), Usage.from_headers(response.headers)
        except DotslugError:
            raise
        except httpx.TimeoutException as exc:
            raise DotslugError(f"Dotslug request timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise DotslugError(f"Dotslug request failed: {exc}") from exc

    def check(
        self,
        name: str,
        *,
        tlds: Sequence[str] | None = None,
        handles: Sequence[HandlePlatform] | Sequence[str] | None = None,
        tld_preset: TldPreset | str | None = None,
        handle_preset: HandlePreset | str | None = None,
        deep_social: bool | None = None,
        include_domains: bool | None = None,
        include_handles: bool | None = None,
        force_refresh: bool | None = None,
    ) -> CheckResult:
        """Check one name across domains and handles (``POST /api/v1/check``)."""
        cleaned_name = _require_name(name)
        body = {"name": cleaned_name}
        body.update(
            _options(
                tlds=tlds,
                handles=handles,
                tld_preset=tld_preset,
                handle_preset=handle_preset,
                deep_social=deep_social,
                include_domains=include_domains,
                include_handles=include_handles,
                force_refresh=force_refresh,
            )
        )
        data, usage = self._post(body)
        return CheckResult(data=_validate_single_response(data, cleaned_name, usage), usage=usage)  # type: ignore[arg-type]

    def check_batch(
        self,
        names: Sequence[str],
        *,
        tlds: Sequence[str] | None = None,
        handles: Sequence[HandlePlatform] | Sequence[str] | None = None,
        tld_preset: TldPreset | str | None = None,
        handle_preset: HandlePreset | str | None = None,
        deep_social: bool | None = None,
        include_domains: bool | None = None,
        include_handles: bool | None = None,
        force_refresh: bool | None = None,
    ) -> BatchResult:
        """Check up to 50 names in one request (anonymous <= 3, free key <= 5, prepaid <= 50; <= 10 with deep_social)."""
        cleaned = _require_names(names)
        if len(cleaned) > MAX_BATCH_SIZE:
            raise ValueError(f"check_batch accepts at most {MAX_BATCH_SIZE} names; use check_all() to chunk.")
        body: dict[str, Any] = {"names": cleaned}
        body.update(
            _options(
                tlds=tlds,
                handles=handles,
                tld_preset=tld_preset,
                handle_preset=handle_preset,
                deep_social=deep_social,
                include_domains=include_domains,
                include_handles=include_handles,
                force_refresh=force_refresh,
            )
        )
        data, usage = self._post(body)
        return BatchResult(data=_validate_batch_response(data, cleaned, usage), usage=usage)  # type: ignore[arg-type]

    def check_all(
        self,
        names: Sequence[str],
        *,
        chunk_size: int | None = None,
        tlds: Sequence[str] | None = None,
        handles: Sequence[HandlePlatform] | Sequence[str] | None = None,
        tld_preset: TldPreset | str | None = None,
        handle_preset: HandlePreset | str | None = None,
        deep_social: bool | None = None,
        include_domains: bool | None = None,
        include_handles: bool | None = None,
        force_refresh: bool | None = None,
    ) -> BatchResult:
        """Check any number of names, sending sequential batches of 50 (10 with deep_social).

        Pass ``chunk_size`` to match a lower plan limit (3 anonymous, 5 free key). Results are merged
        in order; ``usage.units_charged`` is summed and the other usage fields come from the last batch.
        """
        cleaned = _require_names(names)
        size = _chunk_size(deep_social, handles, handle_preset, include_handles, chunk_size)
        parts: list[tuple[dict[str, Any], Usage]] = []
        usages: list[Usage] = []
        for start in range(0, len(cleaned), size):
            try:
                batch = self.check_batch(
                    cleaned[start : start + size],
                    tlds=tlds,
                    handles=handles,
                    tld_preset=tld_preset,
                    handle_preset=handle_preset,
                    deep_social=deep_social,
                    include_domains=include_domains,
                    include_handles=include_handles,
                    force_refresh=force_refresh,
                )
            except DotslugError as exc:
                if usages:
                    exc.completed_usage = _merge_usage(usages)
                raise
            except Exception as exc:
                completed = _merge_usage(usages) if usages else None
                raise DotslugError(f"Dotslug check_all failed: {exc}", completed_usage=completed) from exc
            parts.append((dict(batch.data), batch.usage))
            usages.append(batch.usage)
        return _merge_batches(parts)


class AsyncDotslugClient(_BaseDotslugClient):
    """Asynchronous Dotslug client (same options and methods as :class:`DotslugClient`)."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float | httpx.Timeout | None = DEFAULT_TIMEOUT,
        headers: Mapping[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(api_key, base_url=base_url, timeout=timeout, headers=headers)
        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            self._client = httpx.AsyncClient(timeout=self._timeout, transport=transport)
            self._owns_client = True

    async def __aenter__(self) -> AsyncDotslugClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying HTTP client if this instance created it."""
        if self._owns_client:
            await self._client.aclose()

    async def _post(self, body: dict[str, Any]) -> tuple[dict[str, Any], Usage]:
        try:
            response = await self._client.post(
                f"{self._base_url}{CHECK_PATH}", json=body, headers=self._headers
            )
            return _decode(response), Usage.from_headers(response.headers)
        except DotslugError:
            raise
        except httpx.TimeoutException as exc:
            raise DotslugError(f"Dotslug request timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise DotslugError(f"Dotslug request failed: {exc}") from exc

    async def check(
        self,
        name: str,
        *,
        tlds: Sequence[str] | None = None,
        handles: Sequence[HandlePlatform] | Sequence[str] | None = None,
        tld_preset: TldPreset | str | None = None,
        handle_preset: HandlePreset | str | None = None,
        deep_social: bool | None = None,
        include_domains: bool | None = None,
        include_handles: bool | None = None,
        force_refresh: bool | None = None,
    ) -> CheckResult:
        """Check one name across domains and handles (``POST /api/v1/check``)."""
        cleaned_name = _require_name(name)
        body = {"name": cleaned_name}
        body.update(
            _options(
                tlds=tlds,
                handles=handles,
                tld_preset=tld_preset,
                handle_preset=handle_preset,
                deep_social=deep_social,
                include_domains=include_domains,
                include_handles=include_handles,
                force_refresh=force_refresh,
            )
        )
        data, usage = await self._post(body)
        return CheckResult(data=_validate_single_response(data, cleaned_name, usage), usage=usage)  # type: ignore[arg-type]

    async def check_batch(
        self,
        names: Sequence[str],
        *,
        tlds: Sequence[str] | None = None,
        handles: Sequence[HandlePlatform] | Sequence[str] | None = None,
        tld_preset: TldPreset | str | None = None,
        handle_preset: HandlePreset | str | None = None,
        deep_social: bool | None = None,
        include_domains: bool | None = None,
        include_handles: bool | None = None,
        force_refresh: bool | None = None,
    ) -> BatchResult:
        """Check up to 50 names in one request (anonymous <= 3, free key <= 5, prepaid <= 50; <= 10 with deep_social)."""
        cleaned = _require_names(names)
        if len(cleaned) > MAX_BATCH_SIZE:
            raise ValueError(f"check_batch accepts at most {MAX_BATCH_SIZE} names; use check_all() to chunk.")
        body: dict[str, Any] = {"names": cleaned}
        body.update(
            _options(
                tlds=tlds,
                handles=handles,
                tld_preset=tld_preset,
                handle_preset=handle_preset,
                deep_social=deep_social,
                include_domains=include_domains,
                include_handles=include_handles,
                force_refresh=force_refresh,
            )
        )
        data, usage = await self._post(body)
        return BatchResult(data=_validate_batch_response(data, cleaned, usage), usage=usage)  # type: ignore[arg-type]

    async def check_all(
        self,
        names: Sequence[str],
        *,
        chunk_size: int | None = None,
        tlds: Sequence[str] | None = None,
        handles: Sequence[HandlePlatform] | Sequence[str] | None = None,
        tld_preset: TldPreset | str | None = None,
        handle_preset: HandlePreset | str | None = None,
        deep_social: bool | None = None,
        include_domains: bool | None = None,
        include_handles: bool | None = None,
        force_refresh: bool | None = None,
    ) -> BatchResult:
        """Check any number of names, sending sequential batches of 50 (10 with deep_social)."""
        cleaned = _require_names(names)
        size = _chunk_size(deep_social, handles, handle_preset, include_handles, chunk_size)
        parts: list[tuple[dict[str, Any], Usage]] = []
        usages: list[Usage] = []
        for start in range(0, len(cleaned), size):
            try:
                batch = await self.check_batch(
                    cleaned[start : start + size],
                    tlds=tlds,
                    handles=handles,
                    tld_preset=tld_preset,
                    handle_preset=handle_preset,
                    deep_social=deep_social,
                    include_domains=include_domains,
                    include_handles=include_handles,
                    force_refresh=force_refresh,
                )
            except DotslugError as exc:
                if usages:
                    exc.completed_usage = _merge_usage(usages)
                raise
            except Exception as exc:
                completed = _merge_usage(usages) if usages else None
                raise DotslugError(f"Dotslug check_all failed: {exc}", completed_usage=completed) from exc
            parts.append((dict(batch.data), batch.usage))
            usages.append(batch.usage)
        return _merge_batches(parts)
