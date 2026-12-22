"""The V1 detector, kept here only as the baseline that V2 is measured against."""

from __future__ import annotations

import sqlite3

from store_agent.analysis import Row, _pct_change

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
