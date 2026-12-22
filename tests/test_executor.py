from __future__ import annotations

from typing import Any

import httpx
import pytest

from store_agent.client import StoreClient
from store_agent.executor import apply_change
from store_agent.policy import PriceChange, RestockChange, StatusChange

PRICE_FIX = PriceChange(product_id="SKU-001", price=99.00, reason="undo CHG-003")
STATUS_FIX = StatusChange(product_id="SKU-014", status="active", reason="undo CHG-004")
RESTOCK_FIX = RestockChange(product_id="SKU-008", quantity=384, reason="3 days of cover")


class Recorder:
    """Wraps the HTTP client and records every request actually sent, 429s included."""

    def __init__(self, http: Any, lose_response_for: tuple[str, str] | None = None) -> None:
        self.http = http
        self.sent: list[tuple[str, str, int]] = []
        self.lose_response_for = lose_response_for

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        response = self.http.request(method, path, **kwargs)
        self.sent.append((method, path, response.status_code))
        if (method, path) == self.lose_response_for:
            raise httpx.ReadTimeout("response lost after the store handled the request")
        return response

    def count(self, method: str, path: str, status: int | None = None) -> int:
        return sum(
            1 for m, p, s in self.sent if (m, p) == (method, path) and status in (None, s)
        )


def recorded(store, **kwargs: Any) -> tuple[StoreClient, Recorder]:
    recorder = Recorder(store.http, **kwargs)
    return StoreClient(recorder, sleep=store.sleep), recorder


def snapshot(store) -> tuple:
    store.faults(rate_limit_every=0)
    get = store.http.get
    return (get("/products").json(), get("/restock-orders").json(), get("/change-history").json())


@pytest.mark.parametrize("change", [PRICE_FIX, STATUS_FIX, RESTOCK_FIX])
def test_rejected_change_sends_nothing(store, change) -> None:
    before = snapshot(store)
    client, recorder = recorded(store)
    result = apply_change(client, change, approved=False)
    assert result.outcome == "rejected"
    assert recorder.sent == []
    assert snapshot(store) == before


def test_blocked_change_writes_nothing(store) -> None:
    before = snapshot(store)
    client, recorder = recorded(store)
    result = apply_change(client, RestockChange(product_id="SKU-019", quantity=100, reason="r"), True)
    assert result.outcome == "blocked"
    assert "RO-002" in result.detail
    assert all(method == "GET" for method, _, _ in recorder.sent)
    assert snapshot(store) == before


def test_policy_is_checked_again_on_fresh_data(store) -> None:
    """Allowed when proposed, but another order appeared before the write: blocked."""
    store.faults(rate_limit_every=0)
    store.http.post("/restock-orders", json={"product_id": "SKU-008", "quantity": 10})
    result = apply_change(store.client(), RESTOCK_FIX, approved=True)
    assert result.outcome == "blocked"
    assert "RO-003" in result.detail
    assert len(store.http.get("/restock-orders").json()) == 3


def test_first_write_silent_failure_is_retried_once(store) -> None:
    store.faults(rate_limit_every=0, silent_price_fail_mode="first_write")
    client, recorder = recorded(store)
    result = apply_change(client, PRICE_FIX, approved=True)
    assert (result.outcome, result.write_attempts) == ("verified", 2)
    assert (result.before, result.after) == ("139.00", "99.00")
    assert recorder.count("PATCH", "/products/SKU-001/price") == 2
    assert store.http.get("/products/SKU-001").json()["price"] == 99.00


def test_always_silent_failure_is_reported_as_failed(store) -> None:
    store.faults(rate_limit_every=0, silent_price_fail_mode="always")
    client, recorder = recorded(store)
    result = apply_change(client, PRICE_FIX, approved=True)
    assert (result.outcome, result.write_attempts) == ("failed", 2)
    assert (result.before, result.after) == ("139.00", "139.00")
    assert recorder.count("PATCH", "/products/SKU-001/price") == 2  # never loops
    assert store.http.get("/products/SKU-001").json()["price"] == 139.00


@pytest.mark.parametrize(("lag", "outcome"), [(0.0, "verified"), (2.0, "verified"),
                                              (30.0, "unverified")])  # fmt: skip
def test_status_lag(store, lag: float, outcome: str) -> None:
    store.faults(rate_limit_every=0, status_lag_seconds=lag)
    client, recorder = recorded(store)
    result = apply_change(client, STATUS_FIX, approved=True)
    assert result.outcome == outcome
    assert recorder.count("PATCH", "/products/SKU-014/status") == 1  # sent once, then only polled
    if outcome == "unverified":
        assert result.after == "hidden"
        store.sleep(lag)  # it was queued, not lost: it still lands later
        assert store.http.get("/products/SKU-014").json()["status"] == "active"


@pytest.mark.parametrize("every", [2, 3, 5, 7])
def test_all_three_fixes_under_rate_limiting(store, every: int) -> None:
    store.faults(rate_limit_every=every)  # first_write and 2 s lag stay on
    client, recorder = recorded(store)
    results = [apply_change(client, c, approved=True) for c in (PRICE_FIX, STATUS_FIX, RESTOCK_FIX)]
    assert [r.outcome for r in results] == ["verified"] * 3, [r.detail for r in results]
    assert any(status == 429 for _, _, status in recorder.sent)
    assert recorder.count("POST", "/restock-orders", status=201) == 1
    assert recorder.count("PATCH", "/products/SKU-014/status", status=200) == 1
    store.faults(rate_limit_every=0)
    orders = store.http.get("/restock-orders").json()
    assert len(orders) == 3 and orders[-1]["quantity"] == 384


def test_timeout_during_restock_post_is_unverified_and_not_resent(store) -> None:
    store.faults(rate_limit_every=0)
    client, recorder = recorded(store, lose_response_for=("POST", "/restock-orders"))
    result = apply_change(client, RESTOCK_FIX, approved=True)
    assert result.outcome == "unverified"
    assert recorder.count("POST", "/restock-orders") == 1
    # The store did create it, which is exactly why a blind re-send would double the order.
    assert len(store.http.get("/restock-orders").json()) == 3


def test_failed_read_before_write_is_failed_and_writes_nothing(store) -> None:
    store.faults(rate_limit_every=0)
    client, recorder = recorded(store)
    result = apply_change(client, PriceChange(product_id="SKU-999", price=10, reason="r"), True)
    assert result.outcome == "failed"
    assert "404" in result.detail
    assert all(method == "GET" for method, _, _ in recorder.sent)
