"""Pure helpers for working with Dotslug check results (no network)."""

from __future__ import annotations

from typing import Any, List, Mapping, Optional, Union

from .types import (
    DomainAvailabilityResult,
    HandleAvailabilityResult,
    NameCheckResponse,
    RegistrarPriceQuote,
)

ResultLike = Union[NameCheckResponse, Mapping[str, Any], Any]


def three_year_total_usd(quote: Mapping[str, Any]) -> float:
    """Return ``firstYearUsd + 2 * renewalUsd`` rounded to cents."""
    return round(float(quote["firstYearUsd"]) + 2 * float(quote["renewalUsd"]), 2)


def best_three_year_quote(domain: Mapping[str, Any]) -> Optional[RegistrarPriceQuote]:
    """Return the registrar quote with the lowest 3-year cost for a domain result.

    Sorted by 3-year total, then renewal, then first year; at-cost registrars win ties.
    Returns ``None`` when the domain has no registrar quotes.
    """
    quotes = list(domain.get("registrars") or [])
    if not quotes:
        return None
    return min(
        quotes,
        key=lambda q: (
            three_year_total_usd(q),
            float(q["renewalUsd"]),
            float(q["firstYearUsd"]),
            0 if q.get("atCost") else 1,
        ),
    )


def _as_name_result(result: ResultLike) -> Mapping[str, Any]:
    data = getattr(result, "data", result)
    if not isinstance(data, Mapping):
        raise TypeError("Expected a NameCheckResponse dict or CheckResult.")
    return data


def _domains(result: ResultLike, status: str) -> List[DomainAvailabilityResult]:
    return [d for d in _as_name_result(result).get("domains", []) if d.get("status") == status]


def _handles(result: ResultLike, status: str) -> List[HandleAvailabilityResult]:
    return [h for h in _as_name_result(result).get("handles", []) if h.get("status") == status]


def available_domains(result: ResultLike) -> List[DomainAvailabilityResult]:
    """Domains with status ``available``."""
    return _domains(result, "available")


def taken_domains(result: ResultLike) -> List[DomainAvailabilityResult]:
    """Domains with status ``taken``."""
    return _domains(result, "taken")


def uncertain_domains(result: ResultLike) -> List[DomainAvailabilityResult]:
    """Domains with status ``uncertain`` (re-check later; never treat as available)."""
    return _domains(result, "uncertain")


def available_handles(result: ResultLike) -> List[HandleAvailabilityResult]:
    """Handles with status ``available``."""
    return _handles(result, "available")


def taken_handles(result: ResultLike) -> List[HandleAvailabilityResult]:
    """Handles with status ``taken``."""
    return _handles(result, "taken")


def uncertain_handles(result: ResultLike) -> List[HandleAvailabilityResult]:
    """Handles with status ``uncertain`` (re-check later; never treat as available)."""
    return _handles(result, "uncertain")
