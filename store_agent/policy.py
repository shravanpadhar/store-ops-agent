"""Change models and the write policy. `check` is a pure function: no I/O, no prompt."""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

MAX_PRICE_CHANGE = Decimal("0.30")


class _Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class PriceChange(_Change):
    kind: Literal["price"] = "price"
    price: float = Field(gt=0, allow_inf_nan=False)


class StatusChange(_Change):
    kind: Literal["status"] = "status"
    status: Literal["active", "hidden"]


class RestockChange(_Change):
    kind: Literal["restock"] = "restock"
    quantity: int = Field(gt=0)


Change = Annotated[PriceChange | StatusChange | RestockChange, Field(discriminator="kind")]
_CHANGE = TypeAdapter(Change)


def parse_change(data: Any) -> PriceChange | StatusChange | RestockChange:
    """Validate model-supplied input. Raises pydantic.ValidationError."""
    return _CHANGE.validate_python(data)


def cents(value: float) -> Decimal:
    """Round the way the store does before comparing, so 41.996 is judged as 42.00."""
    return Decimal(str(round(value, 2))).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)


def _check_price(change: PriceChange, product: dict) -> list[str]:
    new, old, cost = cents(change.price), cents(product["price"]), cents(product["unit_cost"])
    violations = []
    if new < cost:
        violations.append(f"below_unit_cost: {new} < {cost}")
    if abs(new - old) > old * MAX_PRICE_CHANGE:
        violations.append(f"over_30_percent: {old} -> {new} is {(new - old) / old:+.1%}")
    if new < old and product["stock"] == 0:
        violations.append("discount_out_of_stock: stock is 0")
    return violations


def _check_restock(change: RestockChange, product: dict, open_orders: list[dict]) -> list[str]:
    violations = []
    if change.quantity > product["supplier_max_restock"]:
        violations.append(
            f"over_supplier_max: {change.quantity} > {product['supplier_max_restock']}"
        )
    for order in open_orders:
        if order["product_id"] == change.product_id and order["status"] == "open":
            violations.append(
                f"restock_already_open: {order['id']} for {order['quantity']} units"
            )
    return violations


def check(
    change: PriceChange | StatusChange | RestockChange, product: dict, open_orders: list[dict]
) -> list[str]:
    """Return every rule the change breaks against this product data. Empty means allowed."""
    if product["id"] != change.product_id:
        return [f"wrong_product: change is for {change.product_id}, data is for {product['id']}"]
    if isinstance(change, PriceChange):
        return _check_price(change, product)
    if isinstance(change, RestockChange):
        return _check_restock(change, product, open_orders)
    return []
