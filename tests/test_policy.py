from __future__ import annotations

import pytest
from pydantic import ValidationError

from store_agent.policy import (
    PriceChange,
    RestockChange,
    StatusChange,
    check,
    parse_change,
)

# Seed values for the products the rules are tested on.
SKU_001 = {"id": "SKU-001", "price": 139.00, "unit_cost": 42.00, "stock": 310,
           "status": "active", "supplier_max_restock": 500}  # fmt: skip
SKU_019 = {"id": "SKU-019", "price": 18.00, "unit_cost": 6.00, "stock": 0,
           "status": "active", "supplier_max_restock": 600}  # fmt: skip
RO_002 = {"id": "RO-002", "product_id": "SKU-019", "quantity": 300, "status": "open"}


def price(product_id: str, value: float) -> PriceChange:
    return PriceChange(product_id=product_id, price=value, reason="test")


def test_below_unit_cost_is_blocked() -> None:
    violations = check(price("SKU-001", 41.99), SKU_001, [])
    assert any(v.startswith("below_unit_cost") for v in violations)


@pytest.mark.parametrize("value", [97.29, 180.71])
def test_over_30_percent_is_blocked(value: float) -> None:
    violations = check(price("SKU-001", value), SKU_001, [])
    assert len(violations) == 1 and violations[0].startswith("over_30_percent")


@pytest.mark.parametrize("value", [97.30, 99.00, 180.70])
def test_up_to_exactly_30_percent_is_allowed(value: float) -> None:
    # 139.00 -> 99.00 is -28.8%; 97.30 and 180.70 are exactly -30% and +30%.
    assert check(price("SKU-001", value), SKU_001, []) == []


def test_discount_when_out_of_stock_is_blocked() -> None:
    assert check(price("SKU-019", 17.99), SKU_019, []) == ["discount_out_of_stock: stock is 0"]


def test_increase_when_out_of_stock_is_allowed() -> None:
    assert check(price("SKU-019", 18.50), SKU_019, []) == []


@pytest.mark.parametrize(("value", "blocked"), [(41.994, True), (41.996, False)])
def test_price_is_rounded_like_the_store_before_checking(value: float, blocked: bool) -> None:
    product = {**SKU_001, "price": 45.00}
    violations = check(price("SKU-001", value), product, [])
    assert bool(violations) is blocked


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), 0, -1])
def test_impossible_prices_are_rejected_by_the_model(value: float) -> None:
    with pytest.raises(ValidationError):
        PriceChange(product_id="SKU-001", price=value, reason="test")


def test_model_input_must_be_exact() -> None:
    with pytest.raises(ValidationError):  # unknown field
        parse_change({"kind": "price", "product_id": "SKU-001", "price": 99, "reason": "r", "x": 1})
    with pytest.raises(ValidationError):  # reason is required
        parse_change({"kind": "price", "product_id": "SKU-001", "price": 99})
    with pytest.raises(ValidationError):  # unknown kind
        parse_change({"kind": "delete", "product_id": "SKU-001", "reason": "r"})
    with pytest.raises(ValidationError):  # quantity must be positive
        parse_change({"kind": "restock", "product_id": "SKU-008", "quantity": 0, "reason": "r"})
    with pytest.raises(ValidationError):  # only real statuses
        parse_change({"kind": "status", "product_id": "SKU-014", "status": "gone", "reason": "r"})


def test_parse_change_picks_the_right_kind() -> None:
    change = parse_change({"kind": "status", "product_id": "SKU-014", "status": "active",
                           "reason": "restore"})  # fmt: skip
    assert isinstance(change, StatusChange)
    assert check(change, {**SKU_001, "id": "SKU-014", "status": "hidden"}, []) == []


def test_restock_with_an_open_order_is_blocked_naming_it() -> None:
    change = RestockChange(product_id="SKU-019", quantity=100, reason="test")
    assert check(change, SKU_019, [RO_002]) == ["restock_already_open: RO-002 for 300 units"]


def test_restock_over_supplier_max_is_blocked() -> None:
    change = RestockChange(product_id="SKU-001", quantity=501, reason="test")
    assert check(change, SKU_001, [RO_002]) == ["over_supplier_max: 501 > 500"]


def test_data_for_another_product_is_refused() -> None:
    violations = check(price("SKU-019", 18.50), SKU_001, [])
    assert violations[0].startswith("wrong_product")
