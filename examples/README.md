# Live proof traces

Both runs used the real CLI (`store_agent.cli.main`) against the kit's store server
(`uv run store-api`) on 22 Dec 2026, model `openai/gpt-oss-120b` on Groq's free tier.
Qwen's free daily budget had been used up during Phase 6.

| File | Store faults | Result |
| --- | --- | --- |
| `trace_success.json` | kit defaults: 429 every 7th request, first price write silently dropped, 2 s status lag | `SUCCESS`: all three changes verified by read-back. The price needed 2 attempts (the silent drop was caught). Exactly one new order (RO-003) |
| `trace_partial_failure.json` | as above, plus `silent_price_fail_mode: always` | `INCOMPLETE: 2 of 3 approved changes verified`. SKU-001 `FAILED` after 2 attempts ("store returned 200 but the price did not change"). Exit code 1 |

**How the approvals were given:** the owner approved all three changes in the chat. They
couldn't see the terminal tab, so they asked the assistant to type `y` at each prompt. A
throwaway driver replaced only the keyboard prompt in `cli.ask` with an automatic "y". The
approval text shown, the policy checks, the writes, the read-backs and the trace are the
unchanged CLI code. The approval steps in each trace show what was approved.

Checked: neither file contains an API key. After each run the store's own state matched the
RESULTS section (SKU-001 at $99.00 or still $139.00, SKU-014 active, one order RO-003 for 384).
