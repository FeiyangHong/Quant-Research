# M12 local-gap continuation: independent pre-collection review

Status: **PASS_BOUNDED_CONTINUATION_ENGINEERING**. This permits the frozen
collection and, after source integrity checks, conditional price research;
it does not certify completed collection or any real result. Reviewer is
non-author AI agent `activation_review`, never human signoff.

The continuation plan/config were frozen at
`9255de392de089983140db9667cca65def1f1311` before this review's
new tests and any continuation source requests. The old M12 result baseline
`b0f219439cc789a09a0d04f387b1820ea5eb0dbd` and its rejected full-collection
gate remain unchanged. This review edits only its new test and this report;
it issues no source/SDK/authentication requests and computes no real IC.

## Design and interpretation

`M12_LOCAL_GAPS_V1` retains the original economic F10, monthly clocks,
development/observed-validation periods and final-holdout closure. The new
eligibility version explicitly uses the 105 daily increments on
`D-125..D-21`; descriptive trend/risk missingness no longer excludes an
otherwise valid primary pair. This is a registered dependency correction,
not a window, direction, product or outcome-selected change. The label uses
the entry day's `close/open` and 19 subsequent `close/preclose` increments.
All 20 source rows, flags and statuses and tradable endpoints remain required.

For the invented otherwise-complete panel with only 2017-01-26 removed:
January/February F10 values remain mathematically known but necessary anchor
or amount information is unknown; March–July F10 is unknown; August–October
primary pairs recover even though the 200-day trend is unknown. December
2016's future label crosses the gap and stays unknown. This finite local
effect does not establish that the currently uncollected history exists.

Historical monthly membership must remain separate from price availability.
Unknown members, unresolved `302` identities and missing dates cannot be
treated as an empty pool, permission, normal ineligibility or a zero return.
The 252 threshold means observed source rows, not statutory listing age;
when global collection holes explain insufficient observations, source
coverage uncertainty must be reported explicitly rather than described as
proven economic immaturity. The integration owner is retaining that
distinction in the new reader; it does not change the threshold.

The frozen schedule completes the month-end membership stage before four
fixed contiguous daily calendar shards. Different shard speeds or a cutoff
can create nonrandom coverage. Every planned query must be terminally
accounted for, including NOT_ATTEMPTED, FAILED and ISOLATED_EXHAUSTED;
unattempted blocks are not a single isolated missing date. Preserve all
108 months and both periods, with NaNs and source counts, and do not compress
the time axis or choose successful months by outcomes. Eight pairs only
permit calculating a cross-sectional statistic; they do not establish
full-market coverage. No full-exchange/PIT-census claim follows.

## Independent arithmetic and refusal oracles

New file: `review_code/m12/test_partial_independent.py`. Inputs are invented
constant prices plus hand-selected perturbations and the existing frozen
calendar. Expected arithmetic is written using independent Decimal products
and specified calendar dependence, not derived from production outputs.

The 13 checks cover:

- Exact 2017 missing-date month propagation and restoration of primary pairs
  while descriptive trend remains unknown.
- Both ends of the 105-increment F10 dependency; missing prices after its
  endpoint and unrelated OHLC/reference fields cannot expand that dependency.
- A missing or nonpositive required close/reference remains UNKNOWN and is
  never imputed as a zero increment.
- A label of `1.1 * 1.05 - 1 = 0.155` despite an unused entry-day reference
  and unused interior OHLC fields being absent. Interior suspension and
  future ST remain counted, without changing anchor eligibility.
- Missing label rows, unknown statuses and suspended endpoints still refuse
  pairing; missing monthly membership and unknown identities remain unknown.
- Future price changes cannot alter prior anchor features/qualification;
  development-crossing labels are purged and final-holdout labels censored.
- Shared four-worker request reservations are durable before grants; a
  common cap applies across workers. Completion order does not change bytes.
  Duplicate or wrong-owner completions are rejected; in-flight byte overage
  is fully recorded before new requests stop. Interrupted calls retain their
  consumed request and explicitly unknown response bytes.

Verified command and result:

```powershell
& 'F:\QuantTrade\Quant-Research\.venv\Scripts\python.exe' -m pytest -q review_code/m12/test_partial_independent.py
```

**13 passed in 14.17 seconds, 0 skipped**. After the collector's final
reason-label change, only its three affected accounting/refusal oracles were
rerun; no new statistical test grid or real performance run was introduced.

## Independent existing-archive and scheduling check

The reviewer read only the existing final sample_v2 receipt and its
hash-bound inheritance. The new collector retains **77 source attempts,
16 connect / 61 send and 6,435,928 decoded response bytes**. The inherited
receipt SHA256 remains
`88b4a78db8e21a0e83014226731ca9b47a372a430fa3b2e95786081a838aa5c2`.
New dispatches are **2,528 distinct jobs: 105 month-end universes and 2,423
daily dates**, divided into fixed slot sizes 630/634/632/632. Their union is
exactly the planned keys less inherited records and the excluded exhausted
date. There are no duplicated jobs. Successful old records are reused;
2017-01-26 is not dispatched again. Old files and failure history are retained.

The reviewer identified three implementation safeguards during source
review; the author implemented them before collection: runtime may shrink
but cannot exceed the registered 14,400 seconds; the new child manifest marks
2017-01-26 ISOLATED_EXHAUSTED while retaining its old status and attempts;
and terminal coverage must contain exactly the fixed planned identities,
not merely agree on whichever subset happens to be present. No pre-fix test
failure is fabricated. Parent-only fsynced counter/ledger writes precede
child grants, and unknown interrupted body sizes are not refunded as known
zero or silently resumed. Four SDK processes are transport workers, not
four human workers or four additional AI review sessions.

## Reviewed fingerprints and remaining boundary

| File | SHA256 |
|---|---|
| `scripts/m12_continue_collect.py` | `70b2976527a57fc03ad972f85403f91341b5102d3a97d89f4fcafa70c8ab674b` |
| `src/quant_research/market_price_volume_partial.py` | `759d61ea07f0a156ef2bddb51963be3b6aac5df3580785c168a1617766e12026` |
| `review_code/m12/test_partial_independent.py` | `0d5bff1393070dc88f11127f160ca97bfbeeaad209f3e80381991ae7e08a49dc` |
| `docs/M12_CONTINUATION_PLAN.md` | `e92d1431c6fef8e52331532d53311cf794987b6e71e7df84dd73ea2cb672b4f2` |
| `configs/m12_continuation.json` | `57992d8532acf51ac2b72adba20f0c60dee9c6c4a354959c9aae2c59ee286879` |

The integration reader, final real source receipts, date-level coverage,
conditional ICs/intervals and final budget consumption still require their
actual post-run evidence. The final source may be partial and the research
may be statistically insufficient. No positive outcome is a continuation
condition, and no outcome authorizes further collection or parameter changes.

Observed active review interval: **2026-12-01 17:04:21–17:11:35 UTC**,
**7 minutes 14 seconds**, including tool waits. This is additive agent
session time, not human work time. The final targeted accounting rerun was
**3 passed / 10 deselected in 1.11 seconds**. The reviewer now releases the
active session before the long collection; there is no reviewer source
polling or background market request.
