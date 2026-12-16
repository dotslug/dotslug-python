"""Official Python SDK for the Dotslug domain & username availability API.

Check one brand name across 30 curated TLDs and 30 username platforms with 3-state verdicts
(``available`` / ``taken`` / ``uncertain``) and neutral 7-registrar pricing.
"""

from ._version import __version__
from .client import (
    DEFAULT_BASE_URL,
    DEFAULT_TIMEOUT,
    AsyncDotslugClient,
    BatchResult,
    CheckResult,
    DotslugClient,
    Usage,
)
from .exceptions import (
    APIError,
    AuthenticationError,
    DotslugError,
    InsufficientCreditsError,
    RateLimitError,
)
from .helpers import (
    available_domains,
    available_handles,
    best_three_year_quote,
    taken_domains,
    taken_handles,
    three_year_total_usd,
    uncertain_domains,
    uncertain_handles,
)
from .types import (
    AvailabilityStatus,
    BatchCheckResponse,
    DomainAvailabilityResult,
    HandleAvailabilityResult,
    HandlePlatform,
    HandlePreset,
    NameCheckMeta,
    NameCheckResponse,
    NameCheckSummary,
    RefundStatus,
    RegistrarId,
    RegistrarPriceQuote,
    TldPreset,
)

__all__ = [
    "__version__",
    "DEFAULT_BASE_URL",
    "DEFAULT_TIMEOUT",
    "DotslugClient",
    "AsyncDotslugClient",
    "CheckResult",
    "BatchResult",
    "Usage",
    "DotslugError",
    "APIError",
    "AuthenticationError",
    "InsufficientCreditsError",
    "RateLimitError",
    "three_year_total_usd",
    "best_three_year_quote",
    "available_domains",
    "taken_domains",
    "uncertain_domains",
    "available_handles",
    "taken_handles",
    "uncertain_handles",
    "AvailabilityStatus",
    "TldPreset",
    "HandlePreset",
    "HandlePlatform",
    "RefundStatus",
    "RegistrarId",
    "RegistrarPriceQuote",
    "DomainAvailabilityResult",
    "HandleAvailabilityResult",
    "NameCheckSummary",
    "NameCheckMeta",
    "NameCheckResponse",
    "BatchCheckResponse",
]
