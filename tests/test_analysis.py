"""Golden numbers from PROJECT_END_TO_END.md section 4.3, read through the in-process store API."""

from __future__ import annotations

import pytest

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
    flagged = [issue["product_id"] for issue in analysis.find_issues_v1(db)]
    # The weaknesses are expected: SKU-008's stockout risk is missed, SKU-019 is already handled.
    assert flagged == ["SKU-001", "SKU-014", "SKU-019"]
