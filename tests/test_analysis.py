"""Golden numbers from PROJECT_END_TO_END.md section 4.3, read through the in-process store API."""

from __future__ import annotations

import pytest

from evals.v1 import find_issues_v1
from store_agent import analysis

BASE = ("2026-11-01", "2026-11-19")  # 20 Nov left out: SKU-001's price changed that morning
RECENT = ("2026-11-21", "2026-11-30")


@pytest.fixture
def db(store):
    store.faults(rate_limit_every=0)
    client = store.client()
    return analysis.load(
        client.products(), client.metrics(), client.change_history(), client.restock_orders()
    )


def test_load_puts_every_row_in_sqlite(db) -> None:
    counts = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in analysis._TABLES}
    assert counts == {"products": 20, "metrics": 600, "history": 4, "restocks": 2}


def test_whole_store_comparison(db) -> None:
    result = analysis.compare_periods(db, *BASE, *RECENT)
    base, recent, change = result["baseline"], result["recent"], result["change_pct"]
    assert (base["days"], recent["days"]) == (19, 10)
    assert (base["revenue_per_day"], recent["revenue_per_day"]) == (16225.37, 13173.40)
    assert change["revenue"] == -18.81
    assert (base["page_views_per_day"], recent["page_views_per_day"]) == (3924.58, 3865.00)
    assert change["page_views"] == -1.52
    assert (base["orders_per_day"], recent["orders_per_day"]) == (242.32, 197.50)
    assert change["orders"] == -18.49
    assert result["revenue_change_per_day"] == -3051.97


def test_where_the_revenue_went(db) -> None:
    result = analysis.compare_periods(db, *BASE, *RECENT)
    losing = [(p["product_id"], p["revenue_change_per_day"]) for p in result["losing_products"]]
    assert losing == [("SKU-001", -2200.21), ("SKU-014", -1577.91), ("SKU-019", -96.16)]
    assert result["others"] == {"count": 17, "revenue_change_per_day": 822.31}
    parts = sum(change for _, change in losing) + result["others"]["revenue_change_per_day"]
    assert round(parts, 2) == result["revenue_change_per_day"]


def test_sku_001_price_rise(db) -> None:
    result = analysis.compare_periods(db, *BASE, *RECENT, product_id="SKU-001")
    base, recent = result["baseline"], result["recent"]
    assert (base["conversion_pct"], recent["conversion_pct"]) == (7.68, 1.66)
    assert (base["orders_per_day"], recent["orders_per_day"]) == (32.05, 7.00)
    # The "margin rule" lost margin: gross profit per day fell from $1,827 to $679.
    assert (base["gross_profit_per_day"], recent["gross_profit_per_day"]) == (1827.00, 679.00)


def test_sku_014_two_loss_figures_are_kept_apart(db) -> None:
    # Before and after it was hidden on 22 Nov.
    hidden = analysis.compare_periods(
        db, "2026-11-01", "2026-11-21", "2026-11-22", "2026-11-30", product_id="SKU-014"
    )
    assert hidden["baseline"]["revenue_per_day"] == 1742.76
    assert hidden["baseline"]["orders_per_day"] == 30.05
    assert round(hidden["baseline"]["page_views_per_day"]) == 366
    assert hidden["recent"]["revenue_per_day"] == 0
    assert hidden["recent"]["conversion_pct"] is None  # 0 views: no rate, not a fake 0%
    # Standard windows include 21 Nov, its last day on sale.
    standard = analysis.compare_periods(db, *BASE, *RECENT, product_id="SKU-014")
    assert standard["revenue_change_per_day"] == -1577.91


def test_sku_008_sales_rate(db) -> None:
    result = analysis.compare_periods(db, *BASE, *RECENT, product_id="SKU-008")
    assert result["recent"]["orders_per_day"] == 34.9


@pytest.mark.parametrize(
    ("product_id", "before", "after", "expected"),
    [
        ("SKU-010", ("2026-11-01", "2026-11-03"), ("2026-11-04", "2026-11-30"), (3.93, 3.87)),
        ("SKU-016", ("2026-11-01", "2026-11-10"), ("2026-11-11", "2026-11-30"), (6.30, 6.26)),
    ],
)
def test_other_price_changes_kept_conversion(db, product_id, before, after, expected) -> None:
    result = analysis.compare_periods(db, *before, *after, product_id=product_id)
    assert (result["baseline"]["conversion_pct"], result["recent"]["conversion_pct"]) == expected


def test_conversion_is_total_orders_over_total_views() -> None:
    metrics = [
        {"date": "2026-01-01", "product_id": "P", "page_views": 100, "orders": 10, "revenue": 10.0},
        {"date": "2026-01-02", "product_id": "P", "page_views": 10, "orders": 0, "revenue": 0.0},
    ]
    db = analysis.load([{"id": "P", "name": "P", "unit_cost": 0.5}], metrics, [], [])
    result = analysis.compare_periods(db, "2026-01-01", "2026-01-02", "2026-01-01", "2026-01-02")
    assert result["baseline"]["conversion_pct"] == 9.09  # an average of daily rates would be 5.0


def test_v1_detector_baseline(db) -> None:
    flagged = [issue["product_id"] for issue in find_issues_v1(db)]
    # The weaknesses are expected: SKU-008's stockout risk is missed, SKU-019 is already handled.
    assert flagged == ["SKU-001", "SKU-014", "SKU-019"]


def test_v2_finds_each_cause_and_risk_with_its_evidence(db) -> None:
    found = {f["product_id"]: f for f in analysis.find_issues(db)}
    assert list(found) == ["SKU-001", "SKU-014", "SKU-008", "SKU-019"]
    price = found["SKU-001"]
    assert (price["category"], price["role"], price["change_id"]) == ("price_change", "cause", "CHG-003")
    assert (price["before"]["end"], price["after"]["start"]) == ("2026-11-19", "2026-11-21")
    assert (price["before"]["conversion_pct"], price["after"]["conversion_pct"]) == (7.68, 1.66)
    assert (price["before"]["orders_per_day"], price["after"]["orders_per_day"]) == (32.05, 7.00)
    assert (price["before"]["gross_profit_per_day"], price["after"]["gross_profit_per_day"]) == (
        1827.00, 679.00)
    hidden = found["SKU-014"]
    assert (hidden["category"], hidden["change_id"], hidden["stock"]) == ("hidden_product", "CHG-004", 240)
    assert (hidden["before"]["end"], hidden["before"]["revenue_per_day"]) == ("2026-11-21", 1742.76)
    assert (hidden["before"]["orders_per_day"], hidden["days_of_cover_once_visible"]) == (30.05, 8.0)


def test_v2_low_stock_and_already_handled(db) -> None:
    found = {f["product_id"]: f for f in analysis.find_issues(db)}
    lamp = found["SKU-008"]
    assert (lamp["category"], lamp["role"], lamp["days_of_cover"]) == ("low_stock", "urgent_risk", 3.0)
    assert lamp["orders_per_day_last_10_days"] == 34.9
    assert (lamp["suggested_restock_units"], lamp["suggested_restock_cost"]) == (384, 10752.00)
    cable = found["SKU-019"]
    assert (cable["category"], cable["role"], cable["open_order"]) == (
        "restock_in_progress", "already_handled", "RO-002")
    assert "suggested_restock_units" not in cable


def test_v2_ignores_price_changes_that_kept_conversion(db) -> None:
    flagged = {f["product_id"] for f in analysis.find_issues(db)}
    assert not flagged & {"SKU-010", "SKU-016"}  # distractors: conversion held steady


def test_windows_report_the_dates_that_have_data_not_the_dates_asked_for(db) -> None:
    # Seen live: a model asked for 20 Oct-3 Nov; only 1-3 Nov exist, and the tool echoed "2026-10-20".
    result = analysis.compare_periods(db, "2026-10-20", "2026-11-03", "2026-11-23", "2026-12-06")
    assert (result["baseline"]["start"], result["baseline"]["end"], result["baseline"]["days"]) == (
        "2026-11-01", "2026-11-03", 3)
    assert (result["recent"]["start"], result["recent"]["end"], result["recent"]["days"]) == (
        "2026-11-23", "2026-11-30", 8)
