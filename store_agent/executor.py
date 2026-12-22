"""The only code that writes. Order is fixed: approval, fresh read, policy again, write, read-back."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from store_agent.client import StoreClient, StoreError
from store_agent.policy import Change, PriceChange, RestockChange, StatusChange, cents, check

Outcome = Literal["verified", "failed", "unverified", "blocked", "rejected"]

MAX_PRICE_WRITES = 2
STATUS_TIMEOUT_S = 6.0
STATUS_POLL_S = 0.5


class Result(BaseModel):
    change: Change
    outcome: Outcome
    detail: str
    before: str | None = None
    after: str | None = None
    write_attempts: int = 0


def apply_change(store: StoreClient, change: Change, approved: bool) -> Result:
    """Apply one change. Never raises a StoreError: every path ends in an honest outcome."""
    if not approved:
        return Result(change=change, outcome="rejected", detail="not approved by a human")
    try:
        product = store.product(change.product_id)
        open_orders = [o for o in store.restock_orders() if o["status"] == "open"]
    except StoreError as error:
        return Result(change=change, outcome="failed", detail=f"read before write failed: {error}")
    violations = check(change, product, open_orders)
    if violations:
        return Result(change=change, outcome="blocked", detail="; ".join(violations))
    try:
        return _write(store, change, product)
    except StoreError as error:
        return Result(
            change=change,
            outcome="unverified",
            detail=f"write may have been sent but could not be confirmed: {error}",
        )


def _write(store: StoreClient, change: Change, product: dict) -> Result:
    if isinstance(change, PriceChange):
        return _apply_price(store, change, product)
    if isinstance(change, StatusChange):
        return _apply_status(store, change, product)
    return _apply_restock(store, change)


def _apply_price(store: StoreClient, change: PriceChange, product: dict) -> Result:
    """PATCH, read back, compare. The store can return 200 and drop the write, so retry once."""
    path = f"/products/{change.product_id}/price"
    body = {"price": change.price, "reason": change.reason}
    attempts, matched = 0, False
    while not matched and attempts < MAX_PRICE_WRITES:
        attempts += 1
        store.request("PATCH", path, json=body)
        actual = store.product(change.product_id)["price"]
        matched = cents(actual) == cents(change.price)
    detail = "read-back matches" if matched else "store returned 200 but the price did not change"
    return Result(
        change=change,
        outcome="verified" if matched else "failed",
        detail=detail,
        before=f"{product['price']:.2f}",
        after=f"{actual:.2f}",
        write_attempts=attempts,
    )


def _apply_status(store: StoreClient, change: StatusChange, product: dict) -> Result:
    """PATCH once, then poll. A second PATCH would restart the propagation timer."""
    body = {"status": change.status, "reason": change.reason}
    store.request("PATCH", f"/products/{change.product_id}/status", json=body)
    waited = 0.0
    actual = store.product(change.product_id)["status"]
    while actual != change.status and waited < STATUS_TIMEOUT_S:
        store.sleep(STATUS_POLL_S)
        waited += STATUS_POLL_S
        actual = store.product(change.product_id)["status"]
    matched = actual == change.status
    detail = f"read-back after {waited:.1f}s of polling"
    if not matched:
        detail += "; the change is queued and may still land, so it was not re-sent"
    return Result(
        change=change,
        outcome="verified" if matched else "unverified",
        detail=detail,
        before=product["status"],
        after=actual,
        write_attempts=1,
    )


def _apply_restock(store: StoreClient, change: RestockChange) -> Result:
    """POST once: every POST creates a new order, so it is never re-sent."""
    body = {"product_id": change.product_id, "quantity": change.quantity, "reason": change.reason}
    order = store.request("POST", "/restock-orders", json=body)
    found = next((o for o in store.restock_orders() if o["id"] == order["id"]), None)
    if found is None:
        outcome, detail = "unverified", f"{order['id']} was created but is not listed yet"
    elif found["status"] == "open" and found["quantity"] == change.quantity:
        outcome, detail = "verified", f"{found['id']} is open for {found['quantity']} units"
    else:
        outcome, detail = "failed", f"{found['id']} is {found['status']} for {found['quantity']}"
    return Result(
        change=change,
        outcome=outcome,
        detail=detail,
        before="no open order",
        after=f"{order['id']}: {found['quantity'] if found else '?'} units",
        write_attempts=1,
    )
