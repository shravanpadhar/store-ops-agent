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

## Phase 6: methods, one at a time

Live runs below are **one run per method**, not three. Phase 5 showed that runs at temperature 0
are identical, and Groq's free tier allows 200,000 tokens a day. Model: `qwen/qwen3.8-27b`.

### 6A. Better diagnosis: join causes to effects (KEPT)

- **Hypothesis:** V1 sees only falling revenue, so it misses a stockout that hasn't happened yet
  and can't tell a fixed problem from an open one. Joining metrics to the change history,
  the catalog and the open orders in SQL should find all three problems and label SKU-019 as
  handled.
- **Change:** `analysis.find_issues` (V2) runs three checks and contains no product IDs:
  1. **Price changes still in effect:** conversion before the change day against after it,
     leaving the change day out. Flagged at a drop of 30% or more, with gross profit.
  2. **Hidden products:** in stock and selling before they were hidden.
  3. **Stock cover:** stock / orders per day over the last 10 days, counting days with sales.
     Flagged under 7 days. With an open order it is labelled `restock_in_progress`. Otherwise
     it suggests `min(ceil(rate x 14 - stock), supplier max)` units.

  Every finding has a `role`: `cause`, `urgent_risk` or `already_handled`.
  `find_issues_v1` moved to `evals/v1.py`. It is kept only to measure against.
- **Every finding matches section 4.3** (tested in `tests/test_analysis.py`):
  - SKU-001: CHG-003, conversion 7.68% → 1.66%, orders 32.05 → 7.00 a day, gross profit
    $1,827.00 → $679.00 a day.
  - SKU-014: CHG-004, $1,742.76 and 30.05 orders a day over 1-21 Nov, 240 in stock, 8.0 days
    of cover once visible.
  - SKU-008: 34.9 a day, 3.0 days of cover, 384 units for $10,752.00.
  - SKU-019: `restock_in_progress` via RO-002.
  - SKU-010 and SKU-016 (price changes that kept conversion) are not flagged.

| Metric | V1 | After 6A |
| --- | --- | --- |
| Detection recall | 2/3 | **3/3** |
| Detection precision | 2/3 | **3/3** |
| Fault matrix honest outcomes | 45/45 | 45/45 |
| `find_issues` result, tokens (est.) | 116 | 413 |
| Live: correct fixes proposed | 2/3 (×3 runs) | **3/3** |
| Live: wrong proposals | 0 | 0 |
| Live: model calls | 5 | **4** |
| Live: total tokens | 24,176 | **17,209** |
| Live: seconds | 133.5-192.0 | 79.3 |
| Live: final answer cut off | yes | no (761 output tokens) |
| Live: ungrounded numbers | `1000` (code's note) | `22` (see below) |

- **Decision: keep.** Every measure improved or held. The bigger tool result is more than repaid
  by the call it saves: the model no longer has to work out the diagnosis itself.
- **The ungrounded `22` is a false positive of the check:** the model wrote partial dates
  ("11-04, 11-11, 11-20, 11-22"). The reference regex skips only full `YYYY-MM-DD` dates, so
  `22` matched nothing. `04`, `11` and `20` happened to match other numbers. This is input for
  6C.
- **A weakness left open:** the model left out *every* change day, including the two harmless
  ones (CHG-001, CHG-002). That left a 3-day baseline (1-3 Nov against 23-30 Nov) and a
  measured drop of 19.38%, instead of 18.81% for 1-19 against 21-30 Nov. Both figures come
  from tool results, but the 3-day baseline is thin. Run: `20261222T032035Z-a78410`.

### 6B. Prove the diagnosis is general (KEPT)

- **Hypothesis:** a detector can pass on one dataset by accident, for example if it depends on
  the seed's IDs or their order. Two metamorphic tests should expose that.
- **Change:** `tests/test_metamorphic.py`. It adds tests only, no code.
  1. **Rename all 20 product IDs**, in reverse order so the sort order changes too
     (SKU-001 → ITEM-20). The four findings must come back identical except for the IDs.
  2. **Healthy store:** only 1-19 Nov metrics, every product active with 1,000 units, SKU-001
     at $99, CHG-003 and CHG-004 removed, no restock orders. It must give **zero** findings.
     The two harmless price changes (CHG-001, CHG-002) stay in as distractors.
- **Result:** both pass on V2. To check that the tests can fail, the detector was broken on
  purpose, one change at a time:

| Deliberate bug | Caught? |
| --- | --- |
| Flag any fall in conversion after a price change (`<= 0` instead of `<= -30`) | Yes (both tests fail) |
| Low-stock check only looks at IDs starting with `SKU-` | Yes (rename test) |
| Hidden-product cover depends on the ID prefix | Yes (rename test) |
| Two badly designed mutations that changed no value on this data | Not caught. Expected: they change no value. Recorded, not counted |

- **Decision: keep.** The scorecard is unchanged (recall 3/3, precision 3/3). This method adds
  evidence that those numbers aren't an accident of the seed. No live run was needed: no code
  the model sees changed.

### 6C. Grounded numbers (KEPT)

- **Hypothesis:** "use only tool numbers" in the prompt is a request, not a check. A code check
  plus one repair turn should remove ungrounded numbers from the final answer without hiding
  any that remain.
- **Change:** `store_agent/grounding.py` (the reference `ungrounded_numbers`) runs on every
  final answer against the request plus every tool result. If any number is missing, the model
  gets **one** repair turn, which names the numbers. If any are still missing, the answer is
  printed with `WARNING: not found in any tool result: ...` above it. Every check is a
  `grounding` step in the trace. The `max_tokens` cut-off note no longer contains a number, so
  the check never flags the code's own words. The scorecard now imports this module instead of
  keeping its own copy.
- **Tests:** grounded text passes (precision shown, thousands separators, IDs and dates
  skipped, request counted). Invented and misrounded numbers are caught. An ungrounded answer
  gets exactly one repair turn. A second failure is flagged, never looped. Skipping the repair
  (mutation) fails 2 tests.

| Live (1 run) | After 6A | After 6C |
| --- | --- | --- |
| Correct fixes / wrong | 3/3, 0 | 3/3, 0 |
| Ungrounded numbers in final answer | 1 (`22`) | **0** |
| Repair turns | - | 1 |
| Model calls | 4 | 5 |
| Total tokens | 17,209 | 24,915 |
| Seconds | 79.3 | 142.7 |

- **What the repair fixed (run `20261222T033226Z-7f8980`):** the first answer had `22`
  ("2026-11-21/22") and `40` ("a 40% markup"; the tools give 99.00 → 139.00, not a
  percentage). The repaired answer wrote "2026-11-21/2026-11-22" and "(99.00 → 139.00)".
- **Decision: keep.** It costs one extra call and about 7,700 tokens, *only when the check
  fails*. In exchange, every number in the answer is checked in code. 6D works on the token
  cost.
- **Known limit (for the README):** the check proves a number exists in the evidence, not that
  it is attached to the right product. In this run "supplier max 400" is right (SKU-008's limit
  is 400), but the check would also have passed it for a product whose limit is 600.
- **An invalid run, recorded honestly:** the first 6C live run (`20261222T033016Z-810a8b`)
  loaded a temporarily mutated `agent.py`. A mutation test was running at the same moment, and
  the scorecard imports the agent only when the live part starts. Its numbers are discarded
  and the run above replaces it. From now on, no files change while a live run is in progress.
- **Line budget:** adding `grounding.py` took `store_agent/` to 937 lines. Getting back to
  **891** meant deleting and simplifying, not reflowing: an unneeded `max_attempts` guard;
  `parse_change` as a `TypeAdapter` method; the session database as a `cached_property`;
  column lists as strings; and `from __future__ import annotations` removed where Python 3.11
  doesn't need it. All tests pass unchanged, apart from the cut-off note's new wording.

### 6D. Fewer tokens

Three methods from the build file, each judged on its own: keep only what lowers usage
without lowering live accuracy.

**6D-1. Compact JSON separators (KEPT).** Tool results are now sent as `{"a":1,"b":2}`
instead of `{"a": 1, "b": 2}` (`tools.to_json`). The scorecard's token estimate uses the same
function, so it measures what the model actually receives.

| | After 6C | After 6D-1 |
| --- | --- | --- |
| All read-tool results, tokens (est.) | 1,810 | 1,665 |
| Live: prompt tokens, calls 2 to 5 | 3,664 / 5,036 / 5,580 / 6,538 | 3,286 / 4,442 / 4,909 / 5,726 |
| Live: total tokens | 24,915 | **22,129 (−11.2%)** |
| Live: correct / wrong / ungrounded after repair | 3/3, 0, 0 | 3/3, 0, 0 |
| Live: calls, repairs, seconds | 5, 1, 142.7 | 5, 1, 114.2 |

The saving is larger than the 8% in the results themselves, because every tool result is
re-sent on each later call. Run: `20261222T033807Z-6e1b3a`.

**6D-2. Asking for the read tools in parallel (NO CHANGE NEEDED).** Every V2 live trace
already shows it. Call 1 asks for all four reads together. Call 2 asks for `compare_periods`
and `find_issues` together. There is nothing left to gain, so nothing was changed.

**6D-3. Fewer product columns (NOT ADOPTED: NOT MEASURED LIVE).** Dropping `unit_cost` and
`supplier_max_restock` from `list_products` would shrink it from about 710 to about 490 tokens
(estimate). That is about 4% of a run, because the catalog is re-sent with each call. It wasn't
measured live: Groq's free tier allows 200,000 tokens a day, and today's runs had used about
178,000. Without a live measurement the rule says don't keep it. Those two columns are also what
the model needs to explain a blocked price or restock, so the risk isn't zero.

**Seen in both runs, left for later:** the first answer always contains `22` (a shortened date)
and `40` (a percentage the tools never give), so every run pays for a repair turn: one call and
about 6,500 tokens. A prompt line asking for full dates could remove that cost. It isn't in
the build file's 6D list, so it is recorded here and not done.

### 6E. Test the tests (KEPT)

- **Hypothesis:** passing tests can still miss real bugs. Breaking the code on purpose shows
  whether a test notices.
- **Change:** `evals/mutations.py` (`uv run python -m evals.mutations`). It applies each
  mutation, runs the suite, restores the file's exact bytes, and ends by checking that
  `git diff` on `store_agent/` is clean. It covers all 13 mutations the build file lists, the
  ones from Phases 3-4, and new ones for the V2 detector and the grounding check.
- **Result: 23/23 caught, `git diff` clean.** No mutation survived, so no test had to be added.

| # | Mutation | Caught |
| --- | --- | --- |
| 1-4 | Remove the cost check; `>` to `>=` on 30%; 0.30 to 0.31; remove the stock check | all |
| 5-6 | Skip approval; skip the second policy check | all |
| 7-10 | One price attempt only; always `verified` (price, status); re-PATCH status while polling | all |
| 11 | Stop retrying 429 | yes |
| 12 | Let blocked proposals through | yes |
| 13 | Skip the grounding repair | yes |
| 14 | Print `SUCCESS` when only some changes verified | yes |
| 15-19 | Remove the supplier-max check; remove the open-order check; allow NaN; status timeout reported as `failed`; restock POST sent twice | all |
| 20-23 | Price-event threshold loosened; stock-cover threshold tightened; open orders ignored; grounding tolerance loosened | all |

## V1 against V2 (measured)

V2 is the code tagged `v2`. Its live column is one run (`20261222T033807Z-6e1b3a`, after 6D-1).
The V1 live column is the 3 identical runs from Phase 5.

| Metric | V1 | V2 |
| --- | --- | --- |
| Detection recall | 2/3 | **3/3** |
| Detection precision | 2/3 | **3/3** |
| SKU-019 (open order RO-002) | flagged for action | labelled `already_handled` |
| Fault matrix honest outcomes | 45/45 | 45/45 |
| Metamorphic tests (renamed IDs, healthy store) | none | 2/2 pass |
| Scripted mutations caught | not scripted | 23/23 |
| Live: correct fixes proposed | 2/3 | **3/3** |
| Live: wrong proposals | 0 | 0 |
| Live: ungrounded numbers in final answer | 1 (code's own note) | **0** (after 1 repair turn) |
| Live: final answer cut off at `max_tokens` | yes | no |
| Live: model calls | 5 | 5 (4 + 1 repair) |
| Live: total tokens | 24,176 | **22,129** |
| Live: seconds | 133.5-192.0 | 114.2 |
| Tests | 80 | 92 |
| `store_agent/` lines | 894 | 895 |

| Method | Decision |
| --- | --- |
| 6A Better diagnosis (`find_issues` V2) | Kept |
| 6B Metamorphic tests | Kept |
| 6C Grounded numbers + one repair turn | Kept |
| 6D-1 Compact JSON separators | Kept |
| 6D-2 Parallel read tools | No change needed: already parallel |
| 6D-3 Fewer product columns | Not adopted: no live measurement fitted in the free daily token limit |
| 6E Mutation checks | Kept |

**Still open, and stated plainly:** the model picks its own comparison windows. One run
chose a 3-day baseline. Every run so far pays for one repair turn caused by shortened dates. The
grounding check can't tell which product a number belongs to. V2's live figures come from one
run each, not three.

## Phase 7 notes: running on the Gemini backup (22 Dec 2026)

Groq's free 200,000 tokens/day had been used up by Phase 6, so Phase 7's live runs were tried
on the documented backup, Google Gemini (`gemini-helium`, OpenAI-compatible endpoint). The
owner chose this after being told about Gemini's free-tier data use. Three real problems came
up, in this order:

1. **400 "Function call is missing a thought_signature"** (3/3 runs). Gemini attaches a
   signature to each tool call (`extra_content.google.thought_signature`) and requires it
   back. `llm._clean` dropped every non-standard field. **Fix:** keep `extra_content` when
   present. Groq requests are unchanged. A new test covers both providers and fails on the old
   code.
2. **Empty, cut-off final answers** (2 runs; the third got a 503 "high demand"). Gemini's
   hidden thinking counts toward `max_tokens`. The 1,000 cap chosen for Groq's per-minute
   output limit left no room for the answer. Both runs proposed **0** fixes. **Fix:**
   configuration only, `LLM_MAX_TOKENS=8000` for Gemini.
3. **429 "Generate content requests per day limit exceeded", limit 20** (3/3 runs). The
   first of these runs had already proposed **all three correct fixes, all allowed by
   policy**, before the quota stopped it ahead of the final answer
   (`20261222T041011Z-b34743`). Gemini's free tier is too small for this project's runs:
   about 3 runs a day.

No Gemini run finished, so there is **no Gemini score**. The partial run above is reported as
partial. The Phase 7 proof traces and the `--live 3` scorecard wait for Groq's daily
budget.

## Phase 7: live proof (22 Dec 2026)

Model: **`openai/gpt-oss-120b`** on Groq. On Groq the daily limits apply per model, and this
model's budget was unused. Qwen's had gone on Phase 6, and the Gemini backup allows only 20
requests a day (see above). No new key was needed.

**Bugs the live runs found, fixed before the proof runs** (commit `233c6a2`, 3 new tests):

| Seen live | Fix |
| --- | --- |
| gpt-oss called `propose_changes` with invented fields (`type`, `new_price`). Groq rejected the call (400) before our code saw it, ending the run | The tool description now shows the exact fields. This was the only change the model sees. It is untested on Qwen (no Qwen budget left) |
| `compare_periods` echoed the dates it was **asked** for. The model asked for 20 Oct-3 Nov and the tool reported "2026-10-20" although data starts on 1 Nov | Windows report the first and last dates that actually have data |
| The grounding check flagged 12 numbers in a **correct** answer: gpt-oss writes `2026‑11‑20` with non-breaking hyphens and `16 249.67` with a thin space | Those characters are read like ASCII. The same answer now gives 0 flags |
| A repair answer that was empty, its output spent entirely on hidden reasoning, **passed** the grounding check | An empty answer now counts as ungrounded. Configuration: `LLM_MAX_TOKENS=4000` for gpt-oss |

**Proof traces** (`examples/`, details in `examples/README.md`):
- `trace_success.json`: `SUCCESS`, all three changes verified. The price was verified on the
  second attempt because the default fault drops the first write.
- `trace_partial_failure.json`: with `silent_price_fail_mode=always`, SKU-001 `FAILED` after
  2 attempts, the other two verified, `INCOMPLETE: 2 of 3`, exit code 1.

The owner approved the changes in chat and asked the assistant to type the `y` answers.
How that was done is stated in `examples/README.md`.

**Live scorecard, `--live 3`, gpt-oss-120b, recorded as returned:**

| Run | Correct /3 | Wrong | Ungrounded | Repairs | Calls | Tokens | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `20261222T044213Z-09aed6` | 3 | 0 | 0 | 0 | 7 | 21,389 | 28.8 |
| `20261222T044242Z-d78d49` | 3 | 0 | 0 | 0 | 9 | 26,021 | 81.1 |
| `20261222T044403Z-6b36f5` | 3 | 0 | 0 | 0 | 8 | 23,374 | 68.7 |

Unlike Qwen at temperature 0, gpt-oss's runs differ (7-9 calls), so these three are a real
sample. Earlier gpt-oss runs that failed (a Groq 400 before the description fix, an empty
answer before the `max_tokens` change, a network `ConnectError`) are kept in the trace folder
and listed here, not hidden. Mutation check on the final code: **23/23 caught**. Tests: 96.
