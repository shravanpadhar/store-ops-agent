"""Metamorphic tests: the detector must follow the data, not the seed's product IDs."""

from __future__ import annotations

import copy

import pytest

from store_agent import analysis


@pytest.fixture
def raw(store) -> dict:
    store.faults(rate_limit_every=0)
    client = store.client()
    return {"products": client.products(), "metrics": client.metrics(),
            "history": client.change_history(), "restocks": client.restock_orders()}  # fmt: skip


def findings(raw: dict) -> list[dict]:
    db = analysis.load(raw["products"], raw["metrics"], raw["history"], raw["restocks"])
    return analysis.find_issues(db)


def test_renamed_ids_move_the_findings_with_them(raw) -> None:
    # Reverse the numbering so sort order changes too: SKU-001 -> ITEM-20, SKU-020 -> ITEM-01.
    rename = {p["id"]: f"ITEM-{21 - n:02d}" for n, p in enumerate(raw["products"], start=1)}
    renamed = copy.deepcopy(raw)
    for product in renamed["products"]:
        product["id"] = rename[product["id"]]
    for table in ("metrics", "history", "restocks"):
        for row in renamed[table]:
            row["product_id"] = rename[row["product_id"]]
    expected = {rename[f["product_id"]]: {**f, "product_id": rename[f["product_id"]]}
                for f in findings(raw)}  # fmt: skip
    actual = {f["product_id"]: f for f in findings(renamed)}
    assert actual == expected
    assert len(actual) == 4


def test_healthy_store_gives_zero_findings(raw) -> None:
    healthy = copy.deepcopy(raw)
    healthy["metrics"] = [m for m in raw["metrics"] if m["date"] <= "2026-11-19"]
    for product in healthy["products"]:
        product.update(status="active", stock=1000)
        if product["id"] == "SKU-001":
            product["price"] = 99.0
    healthy["history"] = [h for h in raw["history"] if h["id"] not in {"CHG-003", "CHG-004"}]
    healthy["restocks"] = []
    assert len(healthy["history"]) == 2  # the two harmless price changes stay in
    assert findings(healthy) == []
