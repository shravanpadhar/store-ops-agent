"""Checks that every number in the model's text appears in a tool result. Code, not a prompt."""

import json
import re
from typing import Any

_IGNORED = re.compile(r"\b(?:SKU|RO|CHG)-\d+\b|\b\d{4}-\d{2}-\d{2}(?:T[\d:]+Z?)?")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> list[str]:
    return [m.replace(",", "") for m in _NUMBER.findall(_IGNORED.sub(" ", text))]


def ungrounded_numbers(prose: str, evidence: list[Any]) -> list[str]:
    """Return numbers in the prose that match no evidence number at the precision shown.
    Known limit: proves a number exists in the evidence, not that it is about the right product."""
    known = [float(n) for n in _numbers(json.dumps(evidence, default=str))]
    missing = []
    for shown in _numbers(prose):
        decimals = len(shown.partition(".")[2])
        tolerance = 0.5 * 10**-decimals + 1e-9
        if not any(abs(value - float(shown)) <= tolerance for value in known):
            missing.append(shown)
    return missing
