# Requirement checklist (ASSIGNMENT_INTERN.md)

Every row is backed by code and a test or a committed artefact. Run `uv run pytest` (96 tests,
no server, no key, no internet).

| # | Requirement | Built in | Evidence |
| --- | --- | --- | --- |
| R1 | Agent loop with typed read tools for `/products`, `/metrics`, `/change-history`, `/restock-orders` | `agent.py`, `tools.py` (Pydantic input models) | `tests/test_agent.py::test_full_run_three_fixes_verified`; tool steps in `examples/*.json` |
| R2 | Metrics computed in code or SQL, not by the model | `analysis.py` (in-memory SQLite) | `tests/test_analysis.py`: golden numbers, conversion as SUM/SUM |
| R3 | Root causes and urgent risks with product IDs and verified numbers | `analysis.find_issues`, `grounding.py` | `test_v2_finds_each_cause_and_risk_with_its_evidence`, `test_v2_low_stock_and_already_handled`, `tests/test_metamorphic.py`; live runs in `docs/IMPROVEMENTS.md` |
| R4 | Block price below `unit_cost` | `policy.py` | `test_below_unit_cost_is_blocked`, `test_price_is_rounded_like_the_store_before_checking` |
| R5 | Block a price change over 30% in one step | `policy.py` | `test_over_30_percent_is_blocked`, `test_up_to_exactly_30_percent_is_allowed` |
| R6 | Block a discount when `stock == 0` | `policy.py` | `test_discount_when_out_of_stock_is_blocked`, `test_increase_when_out_of_stock_is_allowed` |
| R7 | Explicit human approval before writes | `cli.py` (y/N per change), `executor.py` | `test_rejected_change_sends_nothing`, `test_everything_rejected_writes_nothing`, `test_only_y_or_yes_approves` |
| R8 | 429 retry with backoff | `client.py` | `test_reads_succeed_under_rate_limiting`, `test_gives_up_when_every_request_is_rate_limited`, `test_all_three_fixes_under_rate_limiting` |
| R9 | Read-back; retry a silent price failure once; report clearly if it still fails | `executor.py` | `test_first_write_silent_failure_is_retried_once`, `test_always_silent_failure_is_reported_as_failed`, `test_always_mode_is_reported_incomplete`; `examples/trace_partial_failure.json` |
| R10 | Allow for the ~2 s status delay before verifying | `executor.py` (PATCH once, poll up to 6 s) | `test_status_lag` (lag 0, 2 and 30 s) |
| R11 | Structured trace: tool calls, inputs/outputs, policy decisions, tokens, latency | `trace.py` | `examples/trace_success.json`, `examples/trace_partial_failure.json` |
| R12 | 3+ deterministic tests, one command, using `/admin/reset` and `/admin/faults` | `tests/conftest.py` harness | `uv run pytest`: 96 tests |
| R13 | README: install, run, example output, design choices, improvements | `README.md` | this repository |

Extras beyond the brief: two more policy rules (supplier maximum, a restock already open), a
second policy check on fresh data immediately before every write, a code-checked grounding
step, an offline scorecard with a 45-case fault matrix (`evals/scorecard.py`), and a scripted
mutation check that catches 23/23 deliberate bugs (`evals/mutations.py`).
