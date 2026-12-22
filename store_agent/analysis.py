"""All store arithmetic: the four API responses go into in-memory SQLite and are summed there."""

from __future__ import annotations

import sqlite3
from typing import Any

Row = dict[str, Any]

_TABLES = {
    "products": (
        "id", "name", "category", "price", "unit_cost", "stock", "status", "supplier_max_restock",
    ),
    "metrics": ("date", "product_id", "page_views", "add_to_carts", "orders", "revenue"),
    "history": (
        "id", "timestamp", "product_id", "actor", "field", "old_value", "new_value", "note",
    ),
    "restocks": (
        "id", "product_id", "quantity", "unit_cost", "total_cost", "status", "created_at", "reason",
    ),
}  # fmt: skip

_WINDOW_SQL = """
SELECT SUM(m.page_views) AS views, SUM(m.orders) AS orders, SUM(m.revenue) AS revenue,
       SUM(m.revenue - m.orders * p.unit_cost) AS gross_profit
FROM metrics m JOIN products p ON p.id = m.product_id
WHERE m.date BETWEEN :start AND :end AND (:product_id IS NULL OR m.product_id = :product_id)
"""

_BY_PRODUCT_SQL = """
SELECT p.id AS product_id, p.name,
       SUM(CASE WHEN m.date BETWEEN :bs AND :be THEN m.revenue ELSE 0 END) AS base_revenue,
       SUM(CASE WHEN m.date BETWEEN :rs AND :re THEN m.revenue ELSE 0 END) AS recent_revenue
FROM products p LEFT JOIN metrics m ON m.product_id = p.id
WHERE :product_id IS NULL OR p.id = :product_id
GROUP BY p.id ORDER BY p.id
"""


def load(
    products: list[Row], metrics: list[Row], history: list[Row], restocks: list[Row]
) -> sqlite3.Connection:
    """Put the four API responses into in-memory tables. Unknown fields are ignored."""
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    for table, rows in zip(_TABLES, (products, metrics, history, restocks), strict=True):
        columns = _TABLES[table]
        db.execute(f"CREATE TABLE {table} ({', '.join(columns)})")
        placeholders = ", ".join(f":{c}" for c in columns)
        db.executemany(
            f"INSERT INTO {table} VALUES ({placeholders})",
            [{c: row.get(c) for c in columns} for row in rows],
        )
    return db


def _days(db: sqlite3.Connection, start: str, end: str) -> int:
    sql = "SELECT COUNT(DISTINCT date) FROM metrics WHERE date BETWEEN ? AND ?"
    return db.execute(sql, (start, end)).fetchone()[0]


def _pct_change(old: float | None, new: float | None) -> float | None:
    if old is None or new is None or old == 0:
        return None
    return round((new - old) / old * 100, 2)


def _window(db: sqlite3.Connection, start: str, end: str, product_id: str | None) -> Row:
    days = _days(db, start, end)
    if days == 0:
        raise ValueError(f"no metrics between {start} and {end}")
    raw = db.execute(_WINDOW_SQL, {"start": start, "end": end, "product_id": product_id}).fetchone()
    views, orders = raw["views"] or 0, raw["orders"] or 0
    return {
        "start": start,
        "end": end,
        "days": days,
        "page_views_per_day": views / days,
        "orders_per_day": orders / days,
        "revenue_per_day": (raw["revenue"] or 0) / days,
        "gross_profit_per_day": (raw["gross_profit"] or 0) / days,
        # Conversion is total orders over total views, never an average of daily rates.
        "conversion_pct": orders / views * 100 if views else None,
    }


def _rounded(window: Row) -> Row:
    return {k: round(v, 2) if isinstance(v, float) else v for k, v in window.items()}


def _revenue_breakdown(db: sqlite3.Connection, base: Row, recent: Row, product_id: str | None) -> Row:
    params = {
        "bs": base["start"], "be": base["end"], "rs": recent["start"], "re": recent["end"],
        "product_id": product_id,
    }  # fmt: skip
    losing, others, other_count = [], 0.0, 0
    for row in db.execute(_BY_PRODUCT_SQL, params):
        before = row["base_revenue"] / base["days"]
        after = row["recent_revenue"] / recent["days"]
        if after < before:
            losing.append({
                "product_id": row["product_id"],
                "name": row["name"],
                "baseline_revenue_per_day": round(before, 2),
                "recent_revenue_per_day": round(after, 2),
                "revenue_change_per_day": round(after - before, 2),
            })  # fmt: skip
        else:
            others += after - before
            other_count += 1
    losing.sort(key=lambda item: item["revenue_change_per_day"])
    return {
        "losing_products": losing,
        "others": {"count": other_count, "revenue_change_per_day": round(others, 2)},
    }


def compare_periods(
    db: sqlite3.Connection,
    base_start: str,
    base_end: str,
    recent_start: str,
    recent_end: str,
    product_id: str | None = None,
) -> Row:
    """Per-day totals for two inclusive date windows, their % changes, and who lost revenue."""
    base = _window(db, base_start, base_end, product_id)
    recent = _window(db, recent_start, recent_end, product_id)
    change = {
        key.removesuffix("_per_day").removesuffix("_pct"): _pct_change(base[key], recent[key])
        for key in ("page_views_per_day", "orders_per_day", "revenue_per_day", "conversion_pct")
    }
    return {
        "product_id": product_id,
        "baseline": _rounded(base),
        "recent": _rounded(recent),
        "change_pct": change,
        "revenue_change_per_day": round(recent["revenue_per_day"] - base["revenue_per_day"], 2),
        **_revenue_breakdown(db, base, recent, product_id),
    }


_V1_SQL = """
WITH last AS (SELECT MAX(date) AS d FROM metrics)
SELECT p.id AS product_id, p.name,
       SUM(CASE WHEN m.date > date(last.d, '-10 days') THEN m.revenue ELSE 0 END) AS recent,
       SUM(CASE WHEN m.date <= date(last.d, '-10 days') THEN m.revenue ELSE 0 END) AS prior
FROM products p JOIN metrics m ON m.product_id = p.id, last
WHERE m.date > date(last.d, '-20 days')
GROUP BY p.id ORDER BY p.id
"""


def find_issues_v1(db: sqlite3.Connection) -> list[Row]:
    """Baseline detector, simple on purpose: last 10 days against the 10 before, revenue down >20%."""
    issues = []
    for row in db.execute(_V1_SQL):
        change = _pct_change(row["prior"], row["recent"])
        if change is not None and change < -20:
            issues.append({
                "product_id": row["product_id"],
                "name": row["name"],
                "prior_10d_revenue": round(row["prior"], 2),
                "recent_10d_revenue": round(row["recent"], 2),
                "revenue_change_pct": change,
            })  # fmt: skip
    return issues
