import asyncio
import json
from typing import Any, Callable, Dict, List

import httpx
import pytest

import dotslug
from dotslug import (
    APIError,
    AsyncDotslugClient,
    AuthenticationError,
    DotslugClient,
    DotslugError,
    InsufficientCreditsError,
    RateLimitError,
    available_domains,
    best_three_year_quote,
    three_year_total_usd,
    uncertain_handles,
)


def quote(registrar: str, first: float, renewal: float, at_cost: bool = False) -> Dict[str, Any]:
    return {
        "registrar": registrar,
        "registrarName": registrar.title(),
        "tld": "com",
        "firstYearUsd": first,
        "renewalUsd": renewal,
        "currency": "USD",
        "atCost": at_cost,
        "buyUrl": f"https://{registrar}.example/buy",
    }


def name_response(name: str) -> Dict[str, Any]:
    return {
        "query": name,
        "slug": name,
        "requestedTld": None,
        "domains": [
            {
                "domain": f"{name}.com",
                "tld": "com",
                "status": "available",
                "method": "rdap",
                "cached": False,
                "checkedAt": "2026-12-16T00:00:00.000Z",
                "latencyMs": 120,
                "registrars": [quote("porkbun", 11.08, 11.08), quote("cloudflare", 10.44, 10.44, True)],
                "cheapestFirstYear": quote("cloudflare", 10.44, 10.44, True),
                "cheapestRenewal": quote("cloudflare", 10.44, 10.44, True),
                "vaneformSlug": None,
                "vaneformUrl": None,
            },
            {
                "domain": f"{name}.ai",
                "tld": "ai",
                "status": "taken",
                "method": "dns",
                "cached": True,
                "checkedAt": "2026-12-16T00:00:00.000Z",
                "latencyMs": 3,
                "registrars": [],
                "cheapestFirstYear": None,
                "cheapestRenewal": None,
                "vaneformSlug": None,
                "vaneformUrl": None,
            },
        ],
        "handles": [
            {
                "platform": "github",
                "platformLabel": "GitHub",
                "handle": name,
                "status": "uncertain",
                "profileUrl": f"https://github.com/{name}",
                "method": "api",
                "cached": False,
                "checkedAt": "2026-12-16T00:00:00.000Z",
                "latencyMs": 50,
                "reason": "timeout",
            }
        ],
        "summary": {
            "availableDomains": 1,
            "takenDomains": 1,
            "uncertainDomains": 0,
            "availableHandles": 0,
            "takenHandles": 0,
            "uncertainHandles": 1,
        },
        "checkedAt": "2026-12-16T00:00:00.000Z",
        "durationMs": 200,
        "meta": {"unitsCharged": 1},
    }


QUOTA_HEADERS = {
    "X-Dotslug-Remaining": "14",
    "X-Dotslug-Plan": "anonymous",
    "X-Dotslug-Units-Charged": "1",
}


class Recorder:
    def __init__(self, handler: Callable[[Dict[str, Any]], httpx.Response]) -> None:
        self.requests: List[httpx.Request] = []
        self.bodies: List[Dict[str, Any]] = []
        self._handler = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content)
        self.bodies.append(body)
        return self._handler(body)


def echo_handler(body: Dict[str, Any]) -> httpx.Response:
    if "names" in body:
        payload = {
            "results": [name_response(n) for n in body["names"]],
            "count": len(body["names"]),
            "durationMs": 10,
        }
        headers = dict(QUOTA_HEADERS, **{"X-Dotslug-Units-Charged": str(len(body["names"]))})
        return httpx.Response(200, json=payload, headers=headers)
    return httpx.Response(200, json=name_response(body["name"]), headers=QUOTA_HEADERS)


@pytest.fixture(autouse=True)
def _no_env_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DOTSLUG_API_KEY", raising=False)


def make_client(handler: Callable[[Dict[str, Any]], httpx.Response] = echo_handler, **kwargs: Any):
    recorder = Recorder(handler)
    client = DotslugClient(transport=httpx.MockTransport(recorder), **kwargs)
    return client, recorder


def test_single_check_maps_options_and_usage() -> None:
    client, rec = make_client()
    with client:
        result = client.check(
            "launchgrid",
            tlds=["com", ".AI"],
            handles=["github"],
            handle_preset="core",
            deep_social=False,
            include_domains=True,
            force_refresh=None,
        )
    req = rec.requests[0]
    assert req.method == "POST"
    assert str(req.url) == "https://dotslug.com/api/v1/check"
    assert rec.bodies[0] == {
        "name": "launchgrid",
        "tlds": ["com", "ai"],
        "handles": ["github"],
        "handlePreset": "core",
        "deepSocial": False,
        "includeDomains": True,
    }
    assert result["slug"] == "launchgrid"
    assert result.summary["availableDomains"] == 1
    assert result.usage == dotslug.Usage(remaining=14, plan="anonymous", units_charged=1, warning=None)
    assert [d["domain"] for d in available_domains(result)] == ["launchgrid.com"]
    assert [h["platform"] for h in uncertain_handles(result.data)] == ["github"]


def test_anonymous_headers_and_user_agent() -> None:
    client, rec = make_client()
    with client:
        assert client.has_api_key is False
        client.check("x", handles=[])
    headers = rec.requests[0].headers
    assert "authorization" not in headers
    assert headers["user-agent"] == f"dotslug-python/{dotslug.__version__}"
    assert rec.bodies[0]["handles"] == []


def test_api_key_from_env_and_custom_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOTSLUG_API_KEY", "dsl_live_test")
    client, rec = make_client(base_url="https://staging.example/", headers={"X-Extra": "1"})
    with client:
        client.check("x")
    req = rec.requests[0]
    assert req.headers["authorization"] == "Bearer dsl_live_test"
    assert req.headers["x-extra"] == "1"
    assert str(req.url) == "https://staging.example/api/v1/check"


def test_injected_httpx_client_is_not_closed() -> None:
    rec = Recorder(echo_handler)
    http = httpx.Client(transport=httpx.MockTransport(rec))
    with DotslugClient(api_key="dsl_live_k", client=http) as client:
        client.check("x")
    assert not http.is_closed
    assert rec.requests[0].headers["authorization"] == "Bearer dsl_live_k"
    http.close()


def test_batch_check() -> None:
    client, rec = make_client()
    with client:
        batch = client.check_batch(["a", "b", "c"], tld_preset="core", handle_preset="core")
    assert rec.bodies[0] == {"names": ["a", "b", "c"], "tldPreset": "core", "handlePreset": "core"}
    assert len(batch) == 3
    assert [r["slug"] for r in batch] == ["a", "b", "c"]
    assert batch.usage.units_charged == 3


def test_batch_rejects_over_50_and_bad_input() -> None:
    client, _ = make_client()
    with client:
        with pytest.raises(ValueError):
            client.check_batch([f"n{i}" for i in range(51)])
        with pytest.raises(TypeError):
            client.check_batch("abc")
        with pytest.raises(TypeError):
            client.check("abc", tlds="com")
        with pytest.raises(ValueError):
            client.check("  ")


def test_check_all_chunks_by_50_and_10_with_deep_social() -> None:
    client, rec = make_client()
    names = [f"n{i}" for i in range(120)]
    with client:
        merged = client.check_all(names, tld_preset="core")
    assert [len(b["names"]) for b in rec.bodies] == [50, 50, 20]
    assert merged["count"] == 120
    assert [r["slug"] for r in merged] == names
    assert merged.usage.units_charged == 120

    client, rec = make_client()
    with client:
        client.check_all(names[:25], handle_preset="all", deep_social=True)
    assert [len(b["names"]) for b in rec.bodies] == [10, 10, 5]
    assert all(b["deepSocial"] is True for b in rec.bodies)

    client, rec = make_client()
    with client:
        client.check_all(names[:25], deep_social=True)
    assert [len(b["names"]) for b in rec.bodies] == [25]

    client, rec = make_client()
    with client:
        client.check_all(names[:25], handle_preset="all", deep_social=True, include_handles=False)
    assert [len(b["names"]) for b in rec.bodies] == [25]

    client, rec = make_client()
    with client:
        client.check_all(names[:12], handles=["instagram"])
    assert [len(b["names"]) for b in rec.bodies] == [10, 2]

    client, rec = make_client()
    with client:
        client.check_all(names[:7], chunk_size=3)
    assert [len(b["names"]) for b in rec.bodies] == [3, 3, 1]


def test_refund_status_header_and_batch_severity() -> None:
    statuses = iter(["refund_uncertain", "debit_uncertain", "open", ""])

    def handler(body: Dict[str, Any]) -> httpx.Response:
        if "names" in body:
            status = next(statuses)
            headers = dict(QUOTA_HEADERS, **{"X-Dotslug-Units-Charged": str(len(body["names"]))})
            if status:
                headers["X-Dotslug-Refund-Status"] = status
            return httpx.Response(
                200,
                json={"results": [name_response(n) for n in body["names"]], "count": len(body["names"]), "durationMs": 5},
                headers=headers,
            )
        headers = dict(QUOTA_HEADERS, **{"X-Dotslug-Refund-Status": "open"})
        return httpx.Response(200, json=name_response(body["name"]), headers=headers)

    client, _ = make_client(handler)
    with client:
        single = client.check("launchgrid")
        assert single.usage.refund_status == "open"
        merged = client.check_all([f"n{i}" for i in range(160)])
    assert merged.usage.refund_status == "debit_uncertain"

    err_client, _ = make_client(
        lambda _body: httpx.Response(
            500,
            json={"error": {"code": "internal_error", "message": "Settlement timed out."}},
            headers={
                "X-Dotslug-Plan": "prepaid",
                "X-Dotslug-Units-Charged": "3",
                "X-Dotslug-Refund-Status": "refund_uncertain",
            },
        )
    )
    with err_client:
        with pytest.raises(APIError) as exc_info:
            err_client.check("launchgrid")
    assert exc_info.value.usage is not None
    assert exc_info.value.usage.plan == "prepaid"
    assert exc_info.value.usage.units_charged == 3
    assert exc_info.value.usage.refund_status == "refund_uncertain"
    assert exc_info.value.completed_usage is None

    chunk_calls = 0

    def partial_handler(body: Dict[str, Any]) -> httpx.Response:
        nonlocal chunk_calls
        chunk_calls += 1
        if chunk_calls == 1:
            return httpx.Response(
                200,
                json={"results": [name_response(n) for n in body["names"]], "count": len(body["names"]), "durationMs": 5},
                headers={"X-Dotslug-Plan": "prepaid", "X-Dotslug-Units-Charged": "50", "X-Dotslug-Refund-Status": "debit_uncertain"},
            )
        return httpx.Response(
            402,
            json=structured("quota_exceeded"),
            headers={"X-Dotslug-Plan": "prepaid", "X-Dotslug-Remaining": "0", "X-Dotslug-Refund-Status": "open"},
        )

    partial_client, _ = make_client(partial_handler)
    with partial_client:
        with pytest.raises(InsufficientCreditsError) as partial_exc:
            partial_client.check_all([f"p{i}" for i in range(75)])
    assert partial_exc.value.usage is not None
    assert partial_exc.value.usage.refund_status == "open"
    assert partial_exc.value.completed_usage is not None
    assert partial_exc.value.completed_usage.units_charged == 50
    assert partial_exc.value.completed_usage.refund_status == "debit_uncertain"

    trunc_calls = 0

    def truncated_handler(body: Dict[str, Any]) -> httpx.Response:
        nonlocal trunc_calls
        trunc_calls += 1
        if trunc_calls == 1:
            return httpx.Response(
                200,
                json={"results": [name_response(n) for n in body["names"]], "count": len(body["names"]), "durationMs": 5},
                headers={"X-Dotslug-Units-Charged": "50", "X-Dotslug-Refund-Status": "refund_uncertain"},
            )
        return httpx.Response(200, json={"results": [name_response("only_one")], "count": 1, "durationMs": 5})

    trunc_client, _ = make_client(truncated_handler)
    with trunc_client:
        with pytest.raises(APIError) as trunc_exc:
            trunc_client.check_all([f"t{i}" for i in range(75)])
    assert trunc_exc.value.completed_usage is not None
    assert trunc_exc.value.completed_usage.units_charged == 50
    assert trunc_exc.value.completed_usage.refund_status == "refund_uncertain"

    net_calls = 0

    def transport_err_handler(request: httpx.Request) -> httpx.Response:
        nonlocal net_calls
        net_calls += 1
        body = json.loads(request.content)
        if net_calls == 1:
            return httpx.Response(
                200,
                json={"results": [name_response(n) for n in body["names"]], "count": len(body["names"]), "durationMs": 5},
                headers={"X-Dotslug-Units-Charged": "50"},
            )
        raise httpx.ConnectError("connection reset", request=request)

    net_client = DotslugClient(transport=httpx.MockTransport(transport_err_handler))
    with net_client:
        with pytest.raises(DotslugError) as net_exc:
            net_client.check_all([f"c{i}" for i in range(75)])
    assert net_exc.value.completed_usage is not None
    assert net_exc.value.completed_usage.units_charged == 50

    dup_client, _ = make_client(
        lambda _body: httpx.Response(
            200,
            json={"results": [name_response("a"), name_response("a")], "count": 2, "durationMs": 5},
        )
    )
    with dup_client:
        with pytest.raises(APIError):
            dup_client.check_batch(["a", "b"])

    bad_duration_client, _ = make_client(
        lambda _body: httpx.Response(
            200,
            json={**name_response("a"), "durationMs": True},
        )
    )
    with bad_duration_client:
        with pytest.raises(APIError):
            bad_duration_client.check("a")

    overflow_calls = 0

    def overflow_handler(body: Dict[str, Any]) -> httpx.Response:
        nonlocal overflow_calls
        overflow_calls += 1
        if overflow_calls == 1:
            return httpx.Response(
                200,
                json={"results": [name_response(n) for n in body["names"]], "count": len(body["names"]), "durationMs": 5},
                headers={"X-Dotslug-Units-Charged": "50", "X-Dotslug-Refund-Status": "refund_uncertain"},
            )
        return httpx.Response(
            200,
            json={"results": [name_response(n) for n in body["names"]], "count": len(body["names"]), "durationMs": 10**400},
        )

    overflow_client, _ = make_client(overflow_handler)
    with overflow_client:
        with pytest.raises(APIError) as overflow_exc:
            overflow_client.check_all([f"o{i}" for i in range(75)])
    assert overflow_exc.value.completed_usage is not None
    assert overflow_exc.value.completed_usage.units_charged == 50
    assert overflow_exc.value.completed_usage.refund_status == "refund_uncertain"

    bad_nested_client, _ = make_client(
        lambda _body: httpx.Response(
            200,
            json={
                **name_response("a"),
                "handles": [{"platform": "github", "platformLabel": "GitHub", "handle": "a", "status": "available", "method": "http", "cached": False, "checkedAt": "2026-12-16T00:00:00.000Z", "latencyMs": 1}],
            },
        )
    )
    with bad_nested_client:
        with pytest.raises(APIError):
            bad_nested_client.check("a")

    unhashable_calls = 0

    def unhashable_handler(body: Dict[str, Any]) -> httpx.Response:
        nonlocal unhashable_calls
        unhashable_calls += 1
        if unhashable_calls == 1:
            return httpx.Response(
                200,
                json={"results": [name_response(n) for n in body["names"]], "count": len(body["names"]), "durationMs": 5},
                headers={"X-Dotslug-Units-Charged": "50"},
            )
        bad = name_response(body["names"][0])
        bad["domains"][0]["status"] = []
        return httpx.Response(
            200,
            json={"results": [bad, *[name_response(n) for n in body["names"][1:]]], "count": len(body["names"]), "durationMs": 5},
        )

    unhashable_client, _ = make_client(unhashable_handler)
    with unhashable_client:
        with pytest.raises(APIError) as unhashable_exc:
            unhashable_client.check_all([f"u{i}" for i in range(75)])
    assert unhashable_exc.value.completed_usage is not None
    assert unhashable_exc.value.completed_usage.units_charged == 50

    bad_tld_client, _ = make_client(
        lambda _body: httpx.Response(200, json={**name_response("a"), "requestedTld": "x!"})
    )
    with bad_tld_client:
        with pytest.raises(APIError):
            bad_tld_client.check("a")

    offset_dt_client, _ = make_client(
        lambda _body: httpx.Response(200, json={**name_response("a"), "checkedAt": "2026-12-16T00:00:00+02:00"})
    )
    with offset_dt_client:
        with pytest.raises(APIError):
            offset_dt_client.check("a")

    trailing_nl_client, _ = make_client(
        lambda _body: httpx.Response(200, json={**name_response("a"), "requestedTld": "com\n"})
    )
    with trailing_nl_client:
        with pytest.raises(APIError):
            trailing_nl_client.check("a")

    for bad_url in (
        "https://bad host/",
        "https://:443/",
        "https://example.com:bad/",
        "https://example.com:0/",
        "https:///example.com",
        "https:example.com/path",
        "https://999.999.999.999/",
        "https://bücher.example/",
        "https://ex\tample.com/",
        "https://example.com/a b",
        "https://example.com/\n",
        "https://[fe80::1%eth0]/",
        "https://foo.123/",
        "https://foo.0x/",
        "https://foo.0X./",
        "https://0x/",
        f"https://{'a' * 63}.{'b' * 63}.{'c' * 63}.{'d' * 63}/",
    ):
        bad_url_res = name_response("a")
        bad_url_res["handles"][0]["profileUrl"] = bad_url
        bad_url_client, _ = make_client(lambda _body, payload=bad_url_res: httpx.Response(200, json=payload))
        with bad_url_client:
            with pytest.raises(APIError):
                bad_url_client.check("a")

    ipv6_res = name_response("a")
    ipv6_res["handles"][0]["profileUrl"] = "https://[::1]:443/ok"
    ipv6_client, _ = make_client(lambda _body: httpx.Response(200, json=ipv6_res))
    with ipv6_client:
        ok = ipv6_client.check("a")
    assert ok.handles[0]["profileUrl"] == "https://[::1]:443/ok"


def structured(code: str, **extra: Any) -> Dict[str, Any]:
    error = {
        "code": code,
        "message": f"{code} message",
        "remaining": 0,
        "requestedUnits": 2,
        "upgradeUrl": "https://dotslug.com/pricing",
        "accountUrl": "https://dotslug.com/account",
        "recommendedPack": "starter_pack",
        "agentHint": "Ask the user to buy a pack.",
    }
    error.update(extra)
    return {"error": error}


@pytest.mark.parametrize(
    "status,code,exc_type",
    [
        (401, "invalid_api_key", AuthenticationError),
        (402, "quota_exceeded", InsufficientCreditsError),
        (402, "deep_social_upgrade_required", InsufficientCreditsError),
        (429, "rate_limit_exceeded", RateLimitError),
    ],
)
def test_structured_errors(status: int, code: str, exc_type: type) -> None:
    headers = {"Retry-After": "42"} if status == 429 else {}
    client, _ = make_client(lambda _b: httpx.Response(status, json=structured(code), headers=headers))
    with client, pytest.raises(exc_type) as info:
        client.check("x")
    err = info.value
    assert isinstance(err, APIError) and isinstance(err, DotslugError)
    assert err.status_code == status
    assert err.code == code
    assert err.message == f"{code} message"
    assert err.agent_hint == "Ask the user to buy a pack."
    assert err.upgrade_url == "https://dotslug.com/pricing"
    assert err.account_url == "https://dotslug.com/account"
    assert err.remaining == 0
    assert err.requested_units == 2
    assert err.recommended_pack == "starter_pack"
    assert err.retry_after == (42 if status == 429 else None)
    assert err.response_body["error"]["code"] == code


def test_simple_error_is_api_error() -> None:
    body = {"error": {"code": "batch_limit_exceeded", "message": "Too many names"}}
    client, _ = make_client(lambda _b: httpx.Response(400, json=body))
    with client, pytest.raises(APIError) as info:
        client.check_batch(["a", "b", "c", "d"])
    err = info.value
    assert type(err) is APIError
    assert err.code == "batch_limit_exceeded"
    assert err.message == "Too many names"
    assert err.agent_hint is None


def test_non_json_error_uses_first_200_chars() -> None:
    text = "<html>" + "x" * 500
    client, _ = make_client(lambda _b: httpx.Response(502, text=text))
    with client, pytest.raises(APIError) as info:
        client.check("x")
    err = info.value
    assert err.status_code == 502
    assert err.code is None
    assert err.message == text[:200]


def test_invalid_json_success_raises() -> None:
    client, _ = make_client(lambda _b: httpx.Response(200, text="not json"))
    with client, pytest.raises(APIError):
        client.check("x")


def test_three_year_helpers() -> None:
    domain = name_response("a")["domains"][0]
    assert three_year_total_usd(quote("x", 10.0, 12.345)) == 34.69
    best = best_three_year_quote(domain)
    assert best is not None and best["registrar"] == "cloudflare"
    tie = {"registrars": [quote("porkbun", 10, 10), quote("cloudflare", 10, 10, True)]}
    assert best_three_year_quote(tie)["registrar"] == "cloudflare"
    assert best_three_year_quote(name_response("a")["domains"][1]) is None


def test_async_client_check_batch_and_errors() -> None:
    async def run() -> None:
        rec = Recorder(echo_handler)
        async with AsyncDotslugClient(api_key="dsl_live_a", transport=httpx.MockTransport(rec)) as client:
            single = await client.check("launchgrid", tld_preset="core")
            merged = await client.check_all([f"n{i}" for i in range(55)])
        assert single["slug"] == "launchgrid"
        assert single.usage.plan == "anonymous"
        assert merged["count"] == 55
        assert [len(b["names"]) for b in rec.bodies[1:]] == [50, 5]
        assert rec.requests[0].headers["authorization"] == "Bearer dsl_live_a"

        failing = httpx.MockTransport(
            lambda _r: httpx.Response(429, json=structured("rate_limit_exceeded"), headers={"Retry-After": "7"})
        )
        async with AsyncDotslugClient(transport=failing) as client:
            with pytest.raises(RateLimitError) as info:
                await client.check("x")
        assert info.value.retry_after == 7

    asyncio.run(run())
