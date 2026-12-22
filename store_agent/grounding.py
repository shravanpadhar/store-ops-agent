"""Checks that every number in the model's text appears in a tool result. Code, not a prompt."""

import json
import re
from typing import Any

_IGNORED = re.compile(r"\b(?:SKU|RO|CHG)-\d+\b|\b\d{4}-\d{2}-\d{2}(?:T[\d:]+Z?)?")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
# Models write "2026\u201111\u201101" (non-breaking hyphen) and "16\u202f249.67" (thin space).
_ASCII = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2212": "-", "\u202f": ",", "\u00a0": ","})


def _numbers(text: str) -> list[str]:
    return [m.replace(",", "") for m in _NUMBER.findall(_IGNORED.sub(" ", text.translate(_ASCII)))]


def ungrounded_numbers(prose: str, evidence: list[Any]) -> list[str]:
    """Numbers in the prose that match no evidence number at the precision shown (not which product)."""
    known = [float(n) for n in _numbers(json.dumps(evidence, default=str))]
    missing = []
    for shown in _numbers(prose):
        decimals = len(shown.partition(".")[2])
        tolerance = 0.5 * 10**-decimals + 1e-9
        if not any(abs(value - float(shown)) <= tolerance for value in known):
            missing.append(shown)
    return missing
