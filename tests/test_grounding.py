"""Grounding: numbers in the final answer must come from tool results, checked in code."""

from __future__ import annotations

import pytest

from store_agent.grounding import ungrounded_numbers

EVIDENCE = [{"revenue_change_pct": -18.81, "stock": 105, "rate": 34.9, "cost": 10752.0},
            "Revenue is down about 20%"]  # fmt: skip


@pytest.mark.parametrize("prose", [
    "Revenue fell 18.81%, about 18.8% or 19%.",  # rounded at the precision shown
    "SKU-008 has 105 units at 34.9 a day; restock costs $10,752.",  # thousands separator
    "CHG-003 on 2026-11-20T06:00:00Z and RO-002 for SKU-019.",  # IDs and dates are not figures
    "The manager said about 20%.",  # the request counts as evidence
])  # fmt: skip
def test_grounded_text_passes(prose: str) -> None:
    assert ungrounded_numbers(prose, EVIDENCE) == []


def test_invented_and_misrounded_numbers_are_caught() -> None:
    prose = "Revenue fell 18.9% (really 18.81%) and 3.2 days of cover remain."
    assert ungrounded_numbers(prose, EVIDENCE) == ["18.9", "3.2"]


def test_unicode_hyphens_and_thin_spaces_are_read_like_ascii() -> None:
    # Seen live from openai/gpt-oss-120b: non-breaking hyphens in IDs and dates, thin spaces in numbers.
    prose = "SKU\u2011008 on 2026\u201111\u201120: $10\u202f752 for 105 units, \u221218.81\u202f%."
    assert ungrounded_numbers(prose, EVIDENCE) == []
