"""Typed response shapes for the Dotslug API (mirrors https://dotslug.com/openapi.json)."""

from typing import List, Literal, Optional, TypedDict

AvailabilityStatus = Literal["available", "taken", "uncertain"]
"""3-state verdict. ``uncertain`` means the check could not prove either way; never treat it as available."""

TldPreset = Literal["core", "brand", "tech", "creator", "all"]
HandlePreset = Literal["core", "dev", "creator", "social", "all"]
Plan = Literal["anonymous", "free", "prepaid"]
RefundStatus = Literal["open", "refund_uncertain", "debit_uncertain"]

RegistrarId = Literal[
    "cloudflare",
    "porkbun",
    "spaceship",
    "dynadot",
    "namecheap",
    "namecom",
    "godaddy",
]

HandlePlatform = Literal[
    "x",
    "github",
    "npm",
    "pypi",
    "youtube",
    "bluesky",
    "telegram",
    "discord",
    "gitlab",
    "huggingface",
    "dockerhub",
    "crates",
    "rubygems",
    "homebrew",
    "devto",
    "hackernews",
    "substack",
    "medium",
    "figma",
    "dribbble",
    "gumroad",
    "linktree",
    "buymeacoffee",
    "producthunt",
    "tiktok",
    "twitch",
    "pinterest",
    "instagram",
    "reddit",
    "linkedin",
]

HandleCategory = Literal["core", "dev", "creator", "social"]
HandleTransportTier = Literal["direct", "xfeed", "deep_proxy"]


class _RegistrarPriceQuoteRequired(TypedDict):
    registrar: RegistrarId
    registrarName: str
    tld: str
    firstYearUsd: float
    renewalUsd: float
    currency: Literal["USD"]
    atCost: bool
    buyUrl: str


class RegistrarPriceQuote(_RegistrarPriceQuoteRequired, total=False):
    """Neutral registrar price quote (USD, no affiliate links)."""

    note: str


class _DomainAvailabilityResultRequired(TypedDict):
    domain: str
    tld: str
    status: AvailabilityStatus
    method: str
    cached: bool
    checkedAt: str
    latencyMs: float
    registrars: List[RegistrarPriceQuote]
    cheapestFirstYear: Optional[RegistrarPriceQuote]
    cheapestRenewal: Optional[RegistrarPriceQuote]
    vaneformSlug: Optional[str]
    vaneformUrl: Optional[str]


class DomainAvailabilityResult(_DomainAvailabilityResultRequired, total=False):
    """Availability verdict and registrar pricing for one domain."""

    reason: str


class _HandleAvailabilityResultRequired(TypedDict):
    platform: HandlePlatform
    platformLabel: str
    handle: str
    status: AvailabilityStatus
    profileUrl: str
    method: str
    cached: bool
    checkedAt: str
    latencyMs: float


class HandleAvailabilityResult(_HandleAvailabilityResultRequired, total=False):
    """Availability verdict for one username/handle platform."""

    category: HandleCategory
    tier: HandleTransportTier
    reason: str


class NameCheckSummary(TypedDict):
    availableDomains: int
    takenDomains: int
    uncertainDomains: int
    availableHandles: int
    takenHandles: int
    uncertainHandles: int


class NameCheckMeta(TypedDict, total=False):
    tldPreset: TldPreset
    handlePreset: HandlePreset
    deepSocialIncluded: bool
    unitsCharged: int


class _NameCheckResponseRequired(TypedDict):
    query: str
    slug: str
    requestedTld: Optional[str]
    domains: List[DomainAvailabilityResult]
    handles: List[HandleAvailabilityResult]
    summary: NameCheckSummary
    checkedAt: str
    durationMs: float


class NameCheckResponse(_NameCheckResponseRequired, total=False):
    """Result for one candidate name (``POST /api/v1/check`` with ``name``)."""

    meta: NameCheckMeta


class BatchCheckResponse(TypedDict):
    """Result for a batch (``POST /api/v1/check`` with ``names``)."""

    results: List[NameCheckResponse]
    count: int
    durationMs: float
