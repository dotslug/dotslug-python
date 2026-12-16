# dotslug

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/dotslug/dotslug-python/blob/main/notebooks/domain_and_30_handle_brand_checker.ipynb)

Official Python SDK (sync + async) for the **[Dotslug](https://dotslug.com)** domain & username availability API.

Check candidate brand names across **30 curated TLDs** (+ any ICANN TLD) and **30 username platforms**, with strict **3-state verdicts** (`available` | `taken` | `uncertain`) and **neutral 7-registrar pricing** (zero affiliate links).

## Installation

Install directly from GitHub (`0.1.0` on PyPI `dotslug` is pending Trusted Publisher release):

```bash
pip install git+https://github.com/dotslug/dotslug-python
```

Once `0.1.0` is released to PyPI:

```bash
# pip install dotslug
```

Requires Python 3.9+ and `httpx>=0.27`.

## Quickstart (Sync & Async)

Anonymous requests work out of the box (15 Core units / 24h per IP, batch <= 3). For higher limits, create an API key (`dsl_live_...`) at [dotslug.com/account](https://dotslug.com/account) and set `DOTSLUG_API_KEY` or pass `api_key=...`.

```python
from dotslug import (
    DotslugClient,
    available_domains,
    best_three_year_quote,
    three_year_total_usd,
    uncertain_domains,
)

with DotslugClient() as client:
    result = client.check("launchgrid", tld_preset="core", handle_preset="core")

    print("Quota remaining:", result.usage.remaining, "Plan:", result.usage.plan)

    for domain in available_domains(result):
        best = best_three_year_quote(domain)
        if best:
            print(
                domain["domain"],
                best["registrarName"],
                f"3yr=${three_year_total_usd(best):.2f}",
                best["buyUrl"],
            )

    for domain in uncertain_domains(result):
        print("Re-check later (uncertain):", domain["domain"], domain.get("reason"))
```

### Async Client

```python
import asyncio
from dotslug import AsyncDotslugClient


async def main() -> None:
    async with AsyncDotslugClient() as client:
        result = await client.check("launchgrid", tlds=["com", "ai", "dev"], handles=["github", "x"])
        print(result.summary)


asyncio.run(main())
```

## Batch Checking & Chunking

`check_batch` checks up to 50 names in one `POST /api/v1/check` call (anonymous <= 3, free key <= 5, prepaid <= 50, or <= 10 with `deep_social=True`). `check_all` automatically chunks longer lists into sequential batches and merges the results:

```python
from dotslug import DotslugClient, available_domains

with DotslugClient() as client:
    batch = client.check_batch(["launchgrid", "shipframe", "namepulse"], tld_preset="core")
    for item in batch:
        print(item["slug"], [d["domain"] for d in available_domains(item)])

    # For > 50 names (or pass chunk_size=3 for anonymous, chunk_size=5 for free keys)
    all_results = client.check_all(["brand1", "brand2", "brand3", "brand4"], chunk_size=3, handles=[])
    print("Total checked:", all_results["count"], "Units:", all_results.usage.units_charged)
```

## 3-State Verdicts

Every domain and handle returns one of three explicit statuses:

- `available`: registry/platform confirmed the name is unregistered.
- `taken`: already registered or claimed.
- `uncertain`: upstream timeout, rate limit, or ambiguous response. Never treat `uncertain` as `available`; use `uncertain_domains(result)` / `uncertain_handles(result)` to isolate items that need a retry.

## Error Handling

All API errors inherit from `DotslugError` -> `APIError` and expose `status_code`, `code`, `message`, `agent_hint`, `upgrade_url`, `account_url`, `remaining`, `requested_units`, `recommended_pack`, `retry_after`, and `response_body`:

```python
from dotslug import (
    APIError,
    AuthenticationError,
    DotslugClient,
    InsufficientCreditsError,
    RateLimitError,
)

with DotslugClient() as client:
    try:
        # Metering follows resolved targets: pair deep_social=True with handle_preset="all"|"social"|"creator"
        # or pass explicit deep handles (producthunt, instagram, reddit, linkedin) to run Deep Social checks.
        result = client.check("launchgrid", handle_preset="all", deep_social=True)
    except AuthenticationError as exc:
        print("Check API key:", exc.code, exc.account_url)
    except InsufficientCreditsError as exc:
        print("Upgrade needed:", exc.code, exc.recommended_pack, exc.upgrade_url)
        if exc.agent_hint:
            print("Hint:", exc.agent_hint)
    except RateLimitError as exc:
        print(f"Rate limited; retry after {exc.retry_after}s")
    except APIError as exc:
        print(f"API error {exc.status_code} ({exc.code}): {exc.message}")
```

## AI Agent Tool Snippets (LangChain / CrewAI)

### LangChain

```python
from langchain_core.tools import tool
from dotslug import DotslugClient, available_domains, best_three_year_quote


@tool
def check_brand_availability(name: str) -> dict:
    """Check domain and handle availability for a candidate brand name via Dotslug."""
    with DotslugClient() as client:
        res = client.check(name, tld_preset="core", handle_preset="core")
        return {
            "summary": res.summary,
            "available_domains": [
                {"domain": d["domain"], "best_quote": best_three_year_quote(d)}
                for d in available_domains(res)
            ],
            "handles": [{"platform": h["platform"], "status": h["status"]} for h in res.handles],
        }
```

### CrewAI

```python
from crewai.tools import tool
from dotslug import DotslugClient


@tool("Dotslug Brand Availability Checker")
def check_candidate_names(names: list[str]) -> list[dict]:
    """Batch check domain and username availability for candidate brand names."""
    with DotslugClient() as client:
        return client.check_batch(names, tld_preset="core", handle_preset="core").results
```

## Plans, Metering & Links

- **Anonymous**: 15 units / 24h per IP, batch <= 3 (no API key required)
- **Free key**: 100 non-expiring signup units, batch <= 5, 20 req/min
- **Prepaid packs**: Launch `$5` = 2,500 units · Builder `$19` = 12,000 units · Scale `$49` = 40,000 units (batch <= 50)
- **Metering**: Based on resolved targets — Core (`<= 10` TLDs, `<= 8` non-deep handles, cached, zero deep targets) = 1 unit/name · Extended (`> 10` TLDs, `> 8` non-deep handles, or `force_refresh=True`) = 2 units/name (also applies if `deep_social=True` is sent alongside Extended TLDs/options while zero deep handles resolve, e.g. with default/`"core"`/`"dev"` handles or `include_handles=False`) · Deep Social (resolved handles include any of `producthunt`, `instagram`, `reddit`, `linkedin` via `handle_preset="all"|"social"|"creator"` + `deep_social=True`, or via explicit deep `handles`) = 3 units/name (4 with Extended) · all-uncertain = 0 units (`X-Dotslug-Refund-Status` reports unresolved settlement)
- **Links**: [Homepage](https://dotslug.com) · [Docs](https://dotslug.com/docs) · [OpenAPI](https://dotslug.com/openapi.json) · [Pricing](https://dotslug.com/pricing) · [API Keys](https://dotslug.com/account) · [MCP](https://dotslug.com/mcp) ([Setup](https://dotslug.com/mcp-server)) · CLI `npx github:dotslug/dotslug` ([github.com/dotslug/dotslug](https://github.com/dotslug/dotslug))

## License

[MIT](LICENSE)
