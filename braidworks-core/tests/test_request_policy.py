"""One declared request policy per source, enforced in one shared place (#550)."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from braidworks.core import request_policy
from braidworks.core.http_pacing import PacedHTTPClient, parse_in_flight_limits, parse_rate_limits
from braidworks.core.request_policy import RequestPolicy, request_limits, request_stats


@pytest.fixture(autouse=True)
def fresh_limiters(monkeypatch):
    monkeypatch.setattr(request_policy, "_limiters", {})
    monkeypatch.delenv("BRAIDWORKS_RATE_LIMITS", raising=False)
    waits = []

    async def no_wait(seconds):
        waits.append(seconds)

    import braidworks.core.http_pacing as pacing

    monkeypatch.setattr(pacing, "_retry_sleep", no_wait)
    return waits


_real_sleep = asyncio.sleep


def _client(handler, *, policy, source="toy"):
    client = httpx.AsyncClient(base_url="https://x", transport=httpx.MockTransport(handler))
    return PacedHTTPClient(client, source, policy=policy)


def test_the_policy_validates_and_round_trips():
    policy = RequestPolicy(rate=3, rate_with_key=10, max_in_flight=4, chunk_size=250,
                           policy_url="https://example.org/limits")  # fmt: skip
    assert RequestPolicy.from_json(policy.to_json()) == policy
    assert policy.rate_for(has_key=True) == 10 and policy.rate_for() == 3
    for bad in ({"max_in_flight": 0}, {"chunk_size": 1.5}, {"rate": -1}, {"retry_statuses": (99,)}):
        with pytest.raises(ValueError):
            RequestPolicy(**bad)


def test_the_environment_sets_rate_and_in_flight():
    spec = "ncbi:api=3/4,string=1,uniprot=/2"
    assert parse_rate_limits(spec) == {"ncbi:api": 3.0, "string": 1.0}
    assert parse_in_flight_limits(spec) == {"ncbi:api": 4, "uniprot": 2}
    with pytest.raises(ValueError):
        parse_in_flight_limits("ncbi=3/0")


async def test_two_callers_share_one_source_limit():
    """Two steps asking one source at once must not each get its own limit."""
    active = peak = 0

    async def handler(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await _real_sleep(0.01)
        active -= 1
        return httpx.Response(200)

    policy = RequestPolicy(max_in_flight=3)
    first, second = _client(handler, policy=policy), _client(handler, policy=policy)
    await asyncio.gather(*(c.get("/q") for c in (first, second) for _ in range(8)))
    assert peak == 3


async def test_a_callers_cap_lowers_the_limit():
    active = peak = 0

    async def handler(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await _real_sleep(0.01)
        active -= 1
        return httpx.Response(200)

    client = _client(handler, policy=RequestPolicy(max_in_flight=5))
    with request_limits(max_in_flight=2):
        await asyncio.gather(*(client.get("/q") for _ in range(8)))
    assert peak == 2


async def test_a_busy_server_is_retried_and_its_retry_after_honoured(fresh_limiters):
    answers = iter([httpx.Response(503, headers={"Retry-After": "7"}), httpx.Response(200)])
    client = _client(lambda request: next(answers), policy=RequestPolicy())
    response = await client.get("/q")
    assert response.status_code == 200
    assert fresh_limiters == [7.0]
    stats = request_stats()["toy:api"]
    assert stats["requests"] == 2 and stats["retries"] == 1 and stats["throttled"] == 1


async def test_retries_stop_after_the_declared_attempts_and_return_the_last_answer():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(502)

    client = _client(handler, policy=RequestPolicy(retry_attempts=3))
    assert (await client.get("/q")).status_code == 502
    assert len(calls) == 3


async def test_a_not_found_is_an_answer_not_a_retry():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(404)

    client = _client(handler, policy=RequestPolicy())
    assert (await client.get("/q")).status_code == 404 and len(calls) == 1


async def test_network_errors_are_retried_then_raised():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ConnectError("down", request=request)

    client = _client(handler, policy=RequestPolicy(retry_attempts=2))
    with pytest.raises(httpx.ConnectError):
        await client.get("/q")
    assert len(calls) == 2


async def test_without_a_policy_nothing_is_retried():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503)

    client = PacedHTTPClient(
        httpx.AsyncClient(base_url="https://x", transport=httpx.MockTransport(handler)), "toy"
    )
    assert (await client.get("/q")).status_code == 503 and len(calls) == 1


def test_throttling_halves_the_limit_and_success_grows_it_back_but_never_above():
    limiter = request_policy.SourceLimiter(8)
    for _ in range(2):
        limiter.in_flight += 1
        limiter.release(throttled=True)
    assert limiter.allowed() == 2
    for _ in range(200):
        limiter.in_flight += 1
        limiter.release()
    assert limiter.allowed() == 8


def test_the_limit_works_across_separate_event_loops():
    """Each bw.get runs its own event loop; the shared limiter must not be bound to one."""

    async def once():
        client = _client(lambda request: httpx.Response(200), policy=RequestPolicy())
        return (await client.get("/q")).status_code

    assert asyncio.run(once()) == 200 and asyncio.run(once()) == 200


async def test_a_request_that_raises_anything_gives_its_slot_back():
    """A leaked slot blocks every later request once the limit is reached."""
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise ValueError("a bug in a handler")
        return httpx.Response(200)

    client = _client(handler, policy=RequestPolicy(max_in_flight=1))
    with pytest.raises(ValueError):
        await client.get("/q")
    response = await asyncio.wait_for(client.get("/q"), timeout=2)
    assert response.status_code == 200


async def test_a_cancelled_request_gives_its_slot_back():
    started = asyncio.Event()

    async def handler(request):
        started.set()
        await _real_sleep(10)
        return httpx.Response(200)

    client = _client(handler, policy=RequestPolicy(max_in_flight=1))
    task = asyncio.create_task(client.get("/slow"))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert request_policy._limiters[("toy", "api")].in_flight == 0


async def test_a_malformed_retry_after_falls_back_to_backoff(fresh_limiters):
    answers = iter([httpx.Response(503, headers={"Retry-After": "soon"}), httpx.Response(200)])
    client = _client(lambda request: next(answers), policy=RequestPolicy())
    assert (await client.get("/q")).status_code == 200
    assert len(fresh_limiters) == 1 and 0 <= fresh_limiters[0] <= 0.5


async def test_a_dropped_connection_is_retried():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.RemoteProtocolError("Server disconnected", request=request)
        return httpx.Response(200)

    client = _client(handler, policy=RequestPolicy())
    assert (await client.get("/q")).status_code == 200 and len(calls) == 2


async def test_failures_do_not_grow_the_limit():
    def handler(request):
        raise httpx.ConnectError("down", request=request)

    client = _client(handler, policy=RequestPolicy(max_in_flight=8, retry_attempts=3))
    limiter = request_policy.limiter_for("toy", "api", 8)
    limiter.limit = 2.0
    with pytest.raises(httpx.ConnectError):
        await client.get("/q")
    assert limiter.limit == 2.0


async def test_tests_and_ci_can_scale_the_real_wait(monkeypatch):
    import braidworks.core.http_pacing as pacing

    slept = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(pacing.asyncio, "sleep", fake_sleep)
    monkeypatch.setenv("BRAIDWORKS_RETRY_WAIT_SCALE", "0")
    await pacing._scaled_retry_sleep(7.0)
    monkeypatch.setenv("BRAIDWORKS_RETRY_WAIT_SCALE", "0.5")
    await pacing._scaled_retry_sleep(7.0)
    monkeypatch.delenv("BRAIDWORKS_RETRY_WAIT_SCALE")
    await pacing._scaled_retry_sleep(7.0)
    assert slept == [0.0, 3.5, 7.0]


def test_the_policy_url_must_be_text():
    with pytest.raises(ValueError):
        RequestPolicy(policy_url=5)


def test_the_cli_refuses_a_zero_in_flight_limit():
    from braidworks.core.cli import build_parser

    with pytest.raises(SystemExit):
        build_parser().parse_args(
            ["get", "x", "--have", "a", "--want", "b", "--max-in-flight", "0"]
        )


# --- an overall time limit for one request's retries (retry_budget) -------------------


def test_the_retry_budget_must_be_positive():
    assert RequestPolicy(retry_budget=90).retry_budget == 90
    for bad in (0, -1, float("inf"), True):
        with pytest.raises(ValueError, match="retry_budget"):
            RequestPolicy(retry_budget=bad)
    assert RequestPolicy.from_json(RequestPolicy(retry_budget=5).to_json()).retry_budget == 5


async def test_a_server_wait_past_the_budget_stops_without_retrying(fresh_limiters):
    from braidworks.core.http_pacing import RetryBudgetExceeded

    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503, headers={"Retry-After": "3600"})

    client = _client(handler, policy=RequestPolicy(retry_budget=90, max_retry_wait=90))
    with pytest.raises(RetryBudgetExceeded, match="budget.*503"):
        await client.get("/q")
    assert len(calls) == 1 and fresh_limiters == []


async def test_a_wait_within_the_budget_is_honoured(fresh_limiters):
    answers = iter([httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(200)])
    client = _client(lambda request: next(answers), policy=RequestPolicy(retry_budget=90))
    assert (await client.get("/q")).status_code == 200
    assert fresh_limiters == [3.0]


async def test_a_slow_request_is_cut_at_the_budget():
    from braidworks.core.http_pacing import RetryBudgetExceeded

    async def handler(request):
        await _real_sleep(1)
        return httpx.Response(200)

    client = _client(handler, policy=RequestPolicy(retry_budget=0.01))
    with pytest.raises(RetryBudgetExceeded, match="during request"):
        await client.get("/q")


def test_retry_budget_exceeded_is_an_http_error():
    from braidworks.core.http_pacing import RetryBudgetExceeded

    assert issubclass(RetryBudgetExceeded, httpx.HTTPError)
