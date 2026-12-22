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

Expected V1 detection score (measured by the scorecard in Phase 5): recall 2/3, precision 2/3.
