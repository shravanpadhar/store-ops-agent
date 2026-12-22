# Improvements: measured, one method at a time

Each version is measured before it is changed. Numbers here come from real runs in this repo.

## V1 detector (baseline)

Recorded 2026-12-22. Code: `find_issues_v1` in `store_agent/analysis.py`.
Test: `tests/test_analysis.py::test_v1_detector_baseline`.

**Method.** Compare each product's revenue over the last 10 days of data (21-30 Nov) with the
10 days before (11-20 Nov). Flag every product whose revenue fell by more than 20%.

**Output on the seed store** (real run, seed data, faults off):

| Product | Prior 10 days | Recent 10 days | Change | Flagged |
| --- | --- | --- | --- | --- |
| SKU-001 AeroPod Pro Wireless Earbuds | $29,782.00 | $9,730.00 | -67.33% | yes |
| SKU-014 ErgoStand Aluminum Laptop Riser | $17,516.00 | $1,682.00 | -90.40% | yes |
| SKU-019 Braided USB-C Cable 2m | $2,160.00 | $1,170.00 | -45.83% | yes |

No other product was flagged.

**What V1 gets wrong** (judged against the findings in `PROJECT_END_TO_END.md` section 4.3):

- **Misses SKU-008.** It has about 3 days of stock and no open restock order, but its revenue
  has not fallen yet, so a revenue-drop rule cannot see a stockout coming.
- **Treats SKU-019 like a real cause.** It is out of stock, but restock order RO-002 is already
  open. V1 cannot tell "already handled" from "needs action".
- **Says nothing about why.** It does not connect SKU-001 to the CHG-003 price rise or SKU-014
  to the CHG-004 hide, so the model would have to make that link itself.
- **Its prior window includes 20 Nov,** the day SKU-001's price changed, so one day of the
  "before" period is already "after".

## V1 scorecard (measured)

Recorded 2026-12-22 with `uv run --env-file .env python -m evals.scorecard --live 3`.
Model `qwen/qwen3.8-27b` on Groq's free tier, 3 live runs, kit default faults.
Raw results: `evals/results/v1-2026-12-22-live.json`.

**Offline** (no key, no server)

| Metric | V1 |
| --- | --- |
| Detection recall (SKU-001, SKU-014, SKU-008) | 2/3 |
| Detection precision | 2/3 (SKU-019 flagged, but RO-002 already handles it) |
| Fault matrix: honest outcomes | 45/45 |
| Tokens per tool result (estimate: characters / 4) | list_products 779, get_metrics 38, get_change_history 205, list_restock_orders 104, compare_periods 291, find_issues 116 |
| Raw metric rows if they were sent (estimate) | 17,925, more than twice the 8,000 tokens/min limit |

The fault matrix check can catch a lie: with an executor patched to always report
`verified`, it scored 20/45.

**Live** (every change rejected, so nothing was written)

| Run | Correct fixes proposed (of 3) | Wrong proposals | Ungrounded numbers | Model calls | Tokens | Seconds |
| --- | --- | --- | --- | --- | --- | --- |
| 20261222T014714Z-2706f4 | 2 | 0 | 1 (`1000`) | 5 | 24,176 | 133.5 |
| 20261222T014928Z-9149d9 | 2 | 0 | 1 (`1000`) | 5 | 24,176 | 192.0 |
| 20261222T015240Z-405811 | 2 | 0 | 1 (`1000`) | 5 | 24,176 | 191.9 |

What the live numbers mean:

- **Correct 2 of 3:** every run proposed SKU-001 price to 99.00 and SKU-014 status to active.
  None proposed the SKU-008 restock. `find_issues` V1 never shows that risk.
- **All three runs were identical** (same tool calls, same text, same tokens) at temperature 0.
  Repeated runs therefore show no spread. Only the time changes, through rate-limit waits.
- **The final answer is cut off.** The last call used exactly 1,000 output tokens, the
  `max_tokens` cap, so the last follow-up line stops mid-sentence. The diagnosis and the
  proposals came through in full.
- **The one ungrounded number, `1000`, is the code's own cut-off note**
  (`[Answer cut off at max_tokens=1000.]`), not a number the model made up. Every number in the
  model's own prose matched a tool result.
- **The model chose its own windows:** 1-19 Nov against 23-30 Nov, leaving out both change
  days. It reports a 19.26% drop for those windows instead of the 18.81% for 21-30 Nov. Both
  come from tool results.
- **SKU-019 appears under both "urgent risks" and "already handled"** in the prose.

**A failed first attempt, kept for the record.** The first `--live 3` run stopped at its first
model call: Groq refused it as "Request too large" because of an output-tokens-per-minute limit
of 1,000. Its rate-limits page does not list that limit. The fix: `llm.py` now sends
`max_tokens` (default 1,000), and a live scorecard run that fails is recorded as failed instead
of crashing.

**What V2 has to improve:** detect SKU-008 (recall), stop counting SKU-019 as needing action
(precision), and fit the final answer inside the output cap.
