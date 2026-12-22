"""Mutation checks: break the code one line at a time and confirm that a test fails.

    uv run python -m evals.mutations

Each mutation replaces one exact snippet, runs the test suite, then restores the file's
original bytes. It ends by checking that `git diff` on store_agent/ is clean.
"""

import subprocess
import sys
from pathlib import Path

A, P, E, T, C = "agent", "policy", "executor", "tools", "client"
MUTATIONS = [  # (module, original snippet, mutated snippet, what the bug is)
    # The build file's list, Phase 6E
    (P, "if new < cost:", "if False:", "remove the cost check"),
    (P, "if abs(new - old) > old * MAX_PRICE_CHANGE:", "if abs(new - old) >= old * MAX_PRICE_CHANGE:",
     "change > to >= on 30%"),
    (P, 'Decimal("0.30")', 'Decimal("0.31")', "change 0.30 to 0.31"),
    (P, 'if new < old and product["stock"] == 0:', "if False:", "remove the stock check"),
    (E, "    if not approved:\n", "    if False:\n", "skip approval"),
    (E, "violations = check(change, product, open_orders)", "violations = []",
     "skip the second policy check"),
    (E, "MAX_PRICE_WRITES, STATUS_TIMEOUT_S, STATUS_POLL_S = 2,",
     "MAX_PRICE_WRITES, STATUS_TIMEOUT_S, STATUS_POLL_S = 1,", "allow one price attempt only"),
    (E, 'outcome="verified" if matched else "failed"', 'outcome="verified"',
     "always return verified (price)"),
    (E, 'outcome="verified" if matched else "unverified"', 'outcome="verified"',
     "always return verified (status)"),
    (E, "        store.sleep(STATUS_POLL_S)\n",
     ("        store.sleep(STATUS_POLL_S)\n"
      '        store.request("PATCH", f"/products/{change.product_id}/status", json=body)\n'),
     "re-PATCH status while polling"),
    (C, "if response.status_code != 429:", "if True:", "stop retrying 429"),
    (T, "        if not violations:\n            plan.append", "        if True:\n            plan.append",
     "let blocked proposals through"),
    (A, "if not missing or repaired:", "if True:", "skip the grounding repair"),
    (A, "elif len(verified) == len(approved):", "elif verified:",
     "print SUCCESS when only some changes verified"),
    # Earlier phases
    (P, "if change.quantity > product[\"supplier_max_restock\"]:", "if False:",
     "remove the supplier-max check"),
    (P, 'if order["product_id"] == change.product_id and order["status"] == "open":', "if False:",
     "remove the open-order check"),
    (P, "allow_inf_nan=False", "allow_inf_nan=True", "allow NaN prices"),
    (E, 'outcome="verified" if matched else "unverified"', 'outcome="verified" if matched else "failed"',
     "report a status timeout as failed"),
    (E, 'order = store.request("POST", "/restock-orders", json=body)',
     ('store.request("POST", "/restock-orders", json=body)\n'
      '    order = store.request("POST", "/restock-orders", json=body)'), "send the restock POST twice"),
    # V2 diagnosis and grounding
    ("analysis", "drop <= -30", "drop <= -90", "price-event threshold too loose"),
    ("analysis", "COVER_DAYS_FLAG, TARGET_COVER_DAYS = 7, 14", "COVER_DAYS_FLAG, TARGET_COVER_DAYS = 3, 14",
     "stock-cover threshold too tight"),
    ("analysis", '        if row["open_order"]:\n', "        if False:\n",
     "ignore open restock orders"),
    ("grounding", "tolerance = 0.5 * 10**-decimals", "tolerance = 5 * 10**-decimals",
     "grounding tolerance too loose"),
]  # fmt: skip


def run(module: str, old: str, new: str) -> bool:
    """Apply one mutation, run the tests, restore. Returns True if a test failed (caught)."""
    path = Path("store_agent") / f"{module}.py"
    original = path.read_bytes()
    text = original.decode("utf-8")
    if text.count(old) != 1:
        raise SystemExit(f"{path}: snippet not found exactly once: {old!r}")
    try:
        path.write_bytes(text.replace(old, new).encode("utf-8"))
        tests = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"],
                               capture_output=True, check=False)  # fmt: skip
        return tests.returncode != 0
    finally:
        path.write_bytes(original)


def main() -> None:
    print("| # | Mutation | Caught by a failing test? |\n| --- | --- | --- |")
    survived = 0
    for number, (module, old, new, label) in enumerate(MUTATIONS, start=1):
        caught = run(module, old, new)
        survived += not caught
        print(f"| {number} | {label} (`{module}.py`) | {'yes' if caught else '**NO: survived**'} |")
    clean = subprocess.run(["git", "diff", "--quiet", "--", "store_agent"], check=False).returncode == 0
    print(f"\n{len(MUTATIONS) - survived}/{len(MUTATIONS)} caught. git diff on store_agent/ clean: {clean}")
    if survived or not clean:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
