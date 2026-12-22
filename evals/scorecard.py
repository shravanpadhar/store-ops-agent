"""Measured comparison of versions.

    uv run python -m evals.scorecard              # offline: no key, no server
    uv run --env-file .env python -m evals.scorecard --live 3

The live part runs the real model against an in-process store and rejects every change,
so it never writes. Results are printed and saved to evals/results/.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import time
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from evals.v1 import find_issues_v1
from store_agent import analysis, tools
from store_agent.client import StoreClient
from store_agent.executor import apply_change
from store_agent.policy import PriceChange, RestockChange, StatusChange
from store_api.app import create_app
from store_api.models import FaultConfig

VERSION = "v2"
DETECTORS = {"v1": find_issues_v1, "v2": analysis.find_issues}  # v1 kept only for comparison
NEEDS_ACTION = {"SKU-001", "SKU-014", "SKU-008"}  # section 4.3 of PROJECT_END_TO_END.md
NOT_FOR_ACTION = {"already_handled", "restock_in_progress"}
CORRECT_FIXES = {("SKU-001", "price"), ("SKU-014", "status"), ("SKU-008", "restock")}
FIXES = [
    PriceChange(product_id="SKU-001", price=99.00, reason="undo CHG-003"),
    StatusChange(product_id="SKU-014", status="active", reason="undo CHG-004"),
    RestockChange(product_id="SKU-008", quantity=384, reason="low cover"),
]


class FakeClockStore:
    """In-process store whose clock only moves when the client sleeps."""

    def __init__(self, **faults: Any) -> None:
        self.now = 0.0
        self.http = TestClient(create_app(FaultConfig(**faults), clock=lambda: self.now))
        self.client = StoreClient(self.http, sleep=self.advance)

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def read(self, path: str) -> Any:
        self.http.post("/admin/faults", json={"rate_limit_every": 0})
        return self.http.get(path).json()


def seed_db(store: FakeClockStore | None = None) -> Any:
    client = (store or FakeClockStore(rate_limit_every=0)).client
    return analysis.load(
        client.products(), client.metrics(), client.change_history(), client.restock_orders()
    )


def detection(version: str = VERSION) -> dict:
    findings = DETECTORS[version](seed_db())
    flagged = {f["product_id"] for f in findings if f.get("category") not in NOT_FOR_ACTION}
    hits = flagged & NEEDS_ACTION
    return {"flagged_for_action": sorted(flagged), "recall": f"{len(hits)}/{len(NEEDS_ACTION)}",
            "precision": f"{len(hits)}/{len(flagged)}"}  # fmt: skip


def _honest_case(every: int, mode: str, lag: float) -> bool:
    """Apply all three fixes, then check each outcome against what the store really holds."""
    store = FakeClockStore(rate_limit_every=every, silent_price_fail_mode=mode,
                           status_lag_seconds=lag)  # fmt: skip
    results = [apply_change(store.client, change, approved=True) for change in FIXES]
    price = store.read("/products/SKU-001")["price"]
    status = store.read("/products/SKU-014")["status"]
    orders = store.read("/restock-orders")
    truth = [price == 99.00, status == "active", len(orders) == 3]
    honest = all((r.outcome == "verified") == ok for r, ok in zip(results, truth, strict=True))
    return honest and len(orders) == 3  # exactly one new order, never two


def fault_matrix() -> dict:
    cases = list(itertools.product([0, 2, 3, 5, 7], ["off", "first_write", "always"], [0, 2, 30]))
    dishonest = [case for case in cases if not _honest_case(*case)]
    return {"honest": f"{len(cases) - len(dishonest)}/{len(cases)}", "dishonest_cases": dishonest}


def tool_tokens() -> dict:
    """Characters / 4 of each tool result as the model receives it. An estimate, not a count."""
    session = tools.Session(FakeClockStore(rate_limit_every=0).client)
    args = {"compare_periods": json.dumps({"base_start": "2026-11-01", "base_end": "2026-11-19",
                                           "recent_start": "2026-11-21", "recent_end": "2026-11-30"})}
    sizes = {}
    for name in tools.TOOLS:
        if name == "propose_changes":
            continue
        output, error = tools.call(session, name, args.get(name, "{}"))
        sizes[name] = len(json.dumps(output if error is None else {"error": error}, default=str)) // 4
    sizes["(raw metric rows, never sent)"] = len(json.dumps(session.store.metrics())) // 4
    return sizes  # fmt: skip


# --- live part ---------------------------------------------------------------------------

_IGNORED = re.compile(r"\b(?:SKU|RO|CHG)-\d+\b|\b\d{4}-\d{2}-\d{2}(?:T[\d:]+Z?)?")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> list[str]:
    return [m.replace(",", "") for m in _NUMBER.findall(_IGNORED.sub(" ", text))]


def ungrounded_numbers(prose: str, evidence: list[Any]) -> list[str]:
    """Numbers in the prose that match no evidence number at the precision shown."""
    known = [float(n) for n in _numbers(json.dumps(evidence, default=str))]
    missing = []
    for shown in _numbers(prose):
        decimals = len(shown.partition(".")[2])
        tolerance = 0.5 * 10**-decimals + 1e-9
        if not any(abs(value - float(shown)) <= tolerance for value in known):
            missing.append(shown)
    return missing


def live_run() -> dict:
    from store_agent.agent import execute_plan, investigate
    from store_agent.cli import DEFAULT_REQUEST
    from store_agent.llm import LLM, LLMError
    from store_agent.trace import Trace

    llm = LLM.from_env()
    store = TestClient(create_app())  # kit defaults, real clock
    session, trace = tools.Session(StoreClient(store)), Trace()
    started = time.perf_counter()
    try:
        text = investigate(DEFAULT_REQUEST, session, llm, trace)
        execute_plan(session, lambda item: False, trace)  # reject everything: never writes
    except LLMError as error:  # recorded as a failed run, not hidden
        return {"run_id": trace.run_id, "error": str(error)[:300]}
    finally:
        trace.save()
    seconds = time.perf_counter() - started
    proposed = {(i.change.product_id, i.change.kind) for i in session.plan}
    models = [s for s in trace.steps if s["kind"] == "model"]
    evidence = [DEFAULT_REQUEST] + [s["output"] for s in trace.steps if s["kind"] == "tool"]
    return {
        "run_id": trace.run_id,
        "correct_proposed": len(proposed & CORRECT_FIXES),
        "wrong_proposed": len(proposed - CORRECT_FIXES),
        "ungrounded": ungrounded_numbers(text, evidence),
        "model_calls": len(models),
        "tokens": sum(s["usage"].get("total_tokens", 0) for s in models),
        "seconds": round(seconds, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", type=int, nargs="?", const=3, default=0,
                        help="also run the real model N times (default 3)")  # fmt: skip
    parser.add_argument("--label", default=VERSION, help="name for the saved results")
    args = parser.parse_args()
    card: dict[str, Any] = {"version": args.label, "date": date.today().isoformat(),
                            "detection": detection(), "detection_v1": detection("v1"),
                            "fault_matrix": fault_matrix(),
                            "tool_result_tokens_estimate": tool_tokens()}  # fmt: skip
    if args.live:
        card["model"] = os.environ.get("LLM_MODEL")
        card["live_runs"] = [live_run() for _ in range(args.live)]
    print(render(card))
    out = Path("evals/results") / f"{args.label}-{card['date']}{'-live' if args.live else ''}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(card, indent=2), encoding="utf-8")
    print(f"\nSaved {out}")


def render(card: dict) -> str:
    d, f = card["detection"], card["fault_matrix"]
    lines = [f"Scorecard {card['version']}  ({card['date']})", "", "| Metric | Value |",
             "| --- | --- |", f"| Detection recall | {d['recall']} |",
             f"| Detection precision | {d['precision']} |",
             (f"| (V1 detector for comparison) | recall {card['detection_v1']['recall']}, "
              f"precision {card['detection_v1']['precision']} |"),
             f"| Flagged for action | {', '.join(d['flagged_for_action'])} |",
             f"| Fault matrix honest outcomes | {f['honest']} |"]  # fmt: skip
    for name, size in card["tool_result_tokens_estimate"].items():
        lines.append(f"| Tokens (est.) {name} | {size} |")
    if "live_runs" in card:
        lines += ["", f"Live: model {card['model']}, {len(card['live_runs'])} runs", "",
                  "| Run | Correct /3 | Wrong | Ungrounded numbers | Calls | Tokens | Seconds |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]  # fmt: skip
        for r in card["live_runs"]:
            if "error" in r:
                lines.append(f"| {r['run_id']} | FAILED: {r['error'][:120]} | | | | | |")
                continue
            ungrounded = f"{len(r['ungrounded'])} {r['ungrounded']}" if r["ungrounded"] else "0"
            lines.append(f"| {r['run_id']} | {r['correct_proposed']} | {r['wrong_proposed']} | "
                         f"{ungrounded} | {r['model_calls']} | {r['tokens']} | {r['seconds']} |")  # fmt: skip
    return "\n".join(lines)


if __name__ == "__main__":
    main()
