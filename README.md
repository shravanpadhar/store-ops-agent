# Store Operations Agent

A manager asks why revenue fell. The agent investigates the mock store with typed read tools,
does all arithmetic in SQL and proposes fixes. Code checks each fix against policy, a human
approves it, and code writes it and reads it back to prove it took effect.

```
request -> agent loop (model + typed read tools)
              |  arithmetic happens in SQL, never in the model
              v
        propose_changes -> policy check --blocked--> back to the model
              |  allowed
              v
        human approval (y/N per change) --no--> rejected
              |  yes
              v
        executor: fresh read -> policy again -> write -> read back
              v
        results built by code + JSON trace
```

Mock store docs (the kit's original README): [docs/STORE_API.md](docs/STORE_API.md).
Brief: [ASSIGNMENT_INTERN.md](ASSIGNMENT_INTERN.md). Each requirement and its evidence:
[docs/REQUIREMENTS.md](docs/REQUIREMENTS.md).

Built with an AI coding assistant (the brief allows AI tools), following the phase-by-phase
plan in [docs/PROJECT_END_TO_END.md](docs/PROJECT_END_TO_END.md): each phase ended with its tests,
real output and a commit.

## Install, run, test

Needs [uv](https://docs.astral.sh/uv/). The LLM is any OpenAI-compatible API. The default is
Groq's free tier (key from https://console.groq.com/keys, no card).

**PowerShell**
```powershell
uv sync --extra dev
Copy-Item .env.example .env        # then open .env and paste your key
uv run store-api                    # terminal 1: the mock store on :8100
uv run --env-file .env store-agent  # terminal 2: the agent; answer y/N per change
uv run pytest                       # 96 tests: no server, no key, no internet
uv run ruff check .
```

**macOS / Linux**
```bash
uv sync --extra dev
cp .env.example .env               # then edit .env and paste your key
uv run store-api                   # terminal 1
uv run --env-file .env store-agent # terminal 2
uv run pytest
uv run ruff check .
```

Measurements: `uv run python -m evals.scorecard` (offline) and `--live 3` (uses the model,
rejects every change). Mutation check: `uv run python -m evals.mutations`. Each run writes
`traces/<run_id>.json`.

## A real run ([examples/trace_success.json](examples/trace_success.json))

Kit default faults: 429 on every 7th request, the first price write silently dropped, a 2 s
status lag. Model `openai/gpt-oss-120b`. Excerpt of the model's answer: its Unicode hyphens
and spaces are shown as ASCII, line breaks are added, and `...` marks a cut.

```
Root causes
1. SKU-001 – AeroPod Pro Wireless Earbuds – price was raised from $99.00 to $139.00
   (change CHG-003 on 2026-11-20). After the change conversion fell -78.39 %, cutting
   revenue by -$2 195.0 per day.
2. SKU-014 – ErgoStand Aluminum Laptop Riser – status changed from active to hidden
   (change CHG-004 on 2026-11-22). ... a loss of -$1 740.0 per day.
Urgent risks (not yet causes)
- SKU-008 – Luma Desk Lamp Pro – stock only 105 units gives 3 days of cover; suggested
  restock 384 units (cost $10 752.0).
Problems already being handled
- SKU-019 – Braided USB-C Cable 2m – out of stock but an open restock order RO-002 is in progress
```

The three proposed changes, as the approval prompts showed them. The first line of each is
written by code from fresh store data; evidence and reason are the model's. Each was answered `y`:

```
SKU-001 price: 139.00 -> 99.00 (-28.8%)
  Evidence: CHG-003 price change from 99.00 to 139.00; find_issues shows conversion drop.
  Reason: Price increase on 2026-11-20 cut conversion by 78%, causing $2195/day revenue loss.
  Apply this change? [y/N]

SKU-014 status: hidden -> active
  Evidence: CHG-004 status change to hidden; find_issues identifies as cause.
  Reason: Product hidden on 2026-11-22 eliminated $1740/day revenue.
  Apply this change? [y/N]

SKU-008 restock: 384 units x $28.00 = $10,752.00 (stock now 105)
  Evidence: find_issues low_stock category; suggested_restock_units 384.
  Reason: Stock only 105 units gives 3 days cover; risk of stockout affecting revenue.
  Apply this change? [y/N]
```

Results, built by code from read-backs:

```
RESULTS
  VERIFIED   price SKU-001: 139.00 -> 99.00  (read-back matches)
  VERIFIED   status SKU-014: hidden -> active  (read-back after 1.0s of polling)
  VERIFIED   restock SKU-008: no open order -> RO-003: 384 units  (RO-003 is open for 384 units)
SUCCESS
```

The price was verified on its **second** attempt: the store returned 200 for the first and
dropped it. The owner approved these changes in chat and the assistant typed the `y` answers;
[examples/README.md](examples/README.md) explains how.

## The failure case ([examples/trace_partial_failure.json](examples/trace_partial_failure.json))

The same run with `silent_price_fail_mode=always`:

```
RESULTS
  FAILED     price SKU-001: 139.00 -> 139.00  (store returned 200 but the price did not change)
  VERIFIED   status SKU-014: hidden -> active  (read-back after 1.0s of polling)
  VERIFIED   restock SKU-008: no open order -> RO-003: 384 units  (RO-003 is open for 384 units)
INCOMPLETE: 2 of 3 approved changes verified
```

The exit code is 1. `SUCCESS` is printed only if every approved change was verified.

## Policy (in code: `store_agent/policy.py`)

Checked when proposed, and again on fresh data immediately before the write:

1. Price below `unit_cost`: blocked. Prices are rounded to cents like the store first, so
   41.994 counts as 41.99.
2. Price change over 30% in one step: blocked. Exactly 30% is allowed ("more than 30%").
3. Price cut while `stock == 0`: blocked.
4. **Extra:** a restock above the product's `supplier_max_restock` is blocked.
5. **Extra:** a restock while an order for that product is already open is blocked, and the
   message names the order.

Model input is validated by Pydantic: unknown fields are rejected, prices must be positive and
NaN is refused. Blocked proposals go back to the model and are never shown to the human.

## Design choices

- **The model has no write tool.** It can only call `propose_changes`, which checks policy
  and stores a plan. `executor.py` is the only code that writes, and only for a change a human
  approved.
- **SQL does the arithmetic.** The four endpoints load into in-memory SQLite. The model
  never sees the 600 raw metric rows (about 18,000 tokens). It sees per-day totals and
  findings. The model cannot run SQL: the queries are fixed and parameterised.
- **`find_issues` joins causes to effects in code:** price changes still in effect that cut
  conversion by 30% or more, hidden products that were selling, and stock under 7 days of
  cover. Each finding is labelled `cause`, `urgent_risk` or `already_handled`. No product
  IDs appear in the code.
- **Results are built by code**, so a failed write can never be described as a success. A
  `200 OK` is never proof: only a read-back is.
- **A status change is sent once, then polled.** The store restarts its propagation timer on
  a second PATCH, so re-sending could stop it ever landing. On timeout it reports
  `unverified`, not `failed`. A restock POST is never re-sent either, because each POST
  creates an order.
- **Numbers are checked in code** (`grounding.py`): every number in the answer must appear in
  a tool result. If one doesn't, the model gets one repair turn, then the answer is printed
  under a WARNING.
- **Thin loop, one provider call** (`llm.py`, httpx). The provider changes through `.env`.
  Every run saves a JSON trace of model calls (with tokens), tool calls, policy decisions,
  approvals, writes and latency.

## V1 against V2 (measured, details in [docs/IMPROVEMENTS.md](docs/IMPROVEMENTS.md))

| Metric | V1 | V2 |
| --- | --- | --- |
| Detection recall / precision | 2/3, 2/3 | **3/3, 3/3** |
| Fault matrix: honest outcomes (429 × silent mode × lag) | 45/45 | 45/45 |
| Live: correct fixes proposed (`qwen/qwen3.8-27b`) | 2/3 | **3/3** |
| Live: numbers in the answer not found in any tool result | 1 | **0** |
| Live: tokens per run | 24,176 | **22,129** |
| Mutations caught (`evals/mutations.py`) | not scripted | **23/23** |

Phase 7 on `openai/gpt-oss-120b`, 3 live runs: 3/3 correct fixes, 0 wrong and 0 ungrounded
numbers in each run. The live figures come from a few runs on free tiers, not a large sample.

## Known limits

- The number check proves a number **exists** in the tool results, not that it belongs to the
  right product. It skips dates: in the run above, the model headed its windows
  "2026‑10‑23 → …" (its own request) though the data starts on 1 Nov.
- The model picks its own comparison windows. Some runs use a 3-day baseline and report
  −19.38% instead of −18.81% (1-19 Nov against 21-30 Nov). Both come from tool results.
- One CLI user. Approvals live only in that terminal session.
- The 384-unit restock assumes a 14-day cover target: the API gives no supplier lead time.
- The metrics never change after a fix, so the agent never claims revenue recovered.
- Free tiers are small. Groq's limits apply per model (200,000 tokens/day for Qwen, per its
  docs), and the Gemini backup allowed 20 requests/day. Another model on the same key works by changing `LLM_MODEL`
  (see `.env.example`).

## With more time

- Durable approvals (who approved what, when) instead of one terminal prompt.
- Supplier lead times, replacing the 14-day assumption.
- Idempotency keys on writes, so a timed-out restock could be safely retried.
- A scheduled re-check after each fix, to measure whether conversion actually recovered.
- Checking dates and product attribution in the grounding check, not just number presence.
