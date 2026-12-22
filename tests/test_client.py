from __future__ import annotations

import time

import httpx
import pytest

from store_agent.client import StoreClient, StoreError


def _read_everything(client: StoreClient) -> None:
    assert len(client.products()) == 20
    assert client.product("SKU-001")["price"] == 139.00
    assert len(client.metrics()) == 600
    assert any(e["id"] == "CHG-003" for e in client.change_history())
    assert {o["id"] for o in client.restock_orders()} >= {"RO-002"}


@pytest.mark.parametrize("every", [0, 2, 3, 5, 7])
def test_reads_succeed_under_rate_limiting(store, every: int) -> None:
    store.faults(rate_limit_every=every)
    client = store.client()
    started = time.perf_counter()
    for _ in range(2):  # 10 requests, so every setting up to 7 is actually hit
        _read_everything(client)
    assert time.perf_counter() - started < 5, "the injected sleep must not really wait"
    if every == 0:
        assert client.retries == 0
        assert store.slept == []
    else:
        assert client.retries >= 1
        assert len(store.slept) == client.retries
    # Each wait honours Retry-After (1 s) at least.
    assert all(s >= 1.0 for s in store.slept)


def test_gives_up_when_every_request_is_rate_limited(store) -> None:
    store.faults(rate_limit_every=1)
    client = store.client(max_attempts=5)
    with pytest.raises(StoreError, match="429"):
        client.products()
    assert client.retries == 4
    # max(Retry-After=1, 0.5 * 2**(attempt-1)) for attempts 1-4.
    assert store.slept == [1.0, 1.0, 2.0, 4.0]


def test_404_is_not_retried(store) -> None:
    store.faults(rate_limit_every=0)
    client = store.client()
    with pytest.raises(StoreError, match="404"):
        client.product("SKU-999")
    assert client.retries == 0
    assert store.slept == []


def test_422_is_not_retried(store) -> None:
    store.faults(rate_limit_every=0)
    client = store.client()
    with pytest.raises(StoreError, match="422"):
        client.request("GET", "/products", params={"status": "not-a-status"})
    assert client.retries == 0


def test_network_error_is_not_retried() -> None:
    calls = []

    def refuse(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        raise httpx.ConnectError("connection refused", request=request)

    slept: list[float] = []
    http = httpx.Client(transport=httpx.MockTransport(refuse), base_url="http://store.test")
    client = StoreClient(http, sleep=slept.append)
    with pytest.raises(StoreError, match="no response"):
        client.products()
    assert calls == ["/products"]
    assert slept == []
