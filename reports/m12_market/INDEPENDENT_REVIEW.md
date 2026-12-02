# M12 independent engineering and final source review

Final milestone status: **ENGINEERING_VERIFIED; SOURCE_SAMPLE_PARTIAL;
FULL_COLLECTION_AND_PRICE_RESEARCH_NOT_ADMITTED**. See the final archived-source
review below. No M12 IC or account was run.

Initial engineering-stage status: **PASS_SYNTHETIC_ENGINEERING_ORACLES;
REAL_SOURCE_ADMISSION_NOT_REVIEWED_AT_THAT_STAGE**.
Reviewer: non-author AI agent `activation_review`; not a human acceptance.
Observed review interval: 2026-12-01 15:57:25 UTC to the 16:06:46 UTC hash
checkpoint, followed by this report's closeout. These are agent-session
checkpoints, not human work hours. No provider request, SDK authentication,
new real price read, real IC calculation or account run was performed by this
reviewer. The active review ends after this finite engineering stage; any
source/output verification requires a later explicitly identified handoff.

## Frozen scope and design judgment

Initial registration commit:
`5402b0af67cf8aa0cbae0bae9df3516cf279e80f`. The subsequently observed checkout
HEAD was `1cebedc1963bc35d82a37fbc995b2449fa4ffd7b`; exact implementation
fingerprints below identify the reviewed bytes, including worktree files.

M12 is **exploratory after observed M11**, with a distinct
`EX_REFERENCE_CHAIN_PRICE_PROXY`. It is neither an exact reproduction of
M11's vendor-adjusted series nor an investor total-return account. Given the
documented ex-reference meaning of `preclose`, a normalized chain using
`close/preclose` and `open/preclose` can support the registered price-only
features and labels without making every per-stock corporate-action-factor
request a global prerequisite. The previous strict equivalence failure stays
a failure; limited prior-source arithmetic evidence cannot be relabeled as
complete historical PIT equivalence.

The only primary feature remains F10 with lags 21 and 126. Trend 200,
volatility 60 and amount 20 remain descriptive; no inverse momentum,
additional filter, parameter search or account is introduced. Development
and observed validation retain their separate calendar grids and original
holdout boundary. The financial-case human gate does not apply to a study
with no financial inputs; original R2/R3 gates are unchanged.

The identity denominator is the **provider's historical main-board/ChiNext
frame**, not an independently certified exhaustive exchange roster. Every
monthly snapshot's availability, identity doubts, feature eligibility and
label availability must be reported separately. Missing membership is not
an empty pool. Unknown `302` codes do not receive permission from their
current name or from an assumed code mapping. Missing future observations
after exit are not zero returns or cash outcomes.

## Independent expected values and tests

File: `review_code/m12/test_market_price_independent.py`. Inputs are entirely
invented arrays, prices, identities and a calendar with an artificial closure.
No expected value is copied from a real market result or obtained by calling
the production rank function.

- **Ex-reference arithmetic:** a last-day raw close of 101 against an
  ex-reference of 99, following otherwise flat quotes of 100, gives label
  `Decimal(101)/Decimal(99)-1 = 2/99`. Using yesterday's actual close would
  incorrectly give 1%. The example also verifies D+1 release, D+2 open and
  D+21 close using supplied trading days, not weekdays.
- **Scale invariance:** multiplying every raw OHLC/reference value by
  `2**24` leaves F10, trend, volatility and labels exactly unchanged. This
  guards against manufacturing distinct signal ranks from price denomination.
- **Segment isolation:** both a missing day and a nonpositive reference
  break the chain. A 50-day restarted segment does not supply a 127/200/61-day
  feature window, even when more than 252 raw observations exist overall.
- **Causal separation:** a future gap censors its label without changing
  anchor features; appending future quotes does not alter an earlier signal.
- **Identity lifecycle:** a pre-IPO nonmember does not acquire a historical
  first-observation date from future prices. An exit retains the old month
  with an unknown label and subsequent nonmember rows, with no zero filling.
- **Unknown permission:** `sz.302132` remains `UNKNOWN_IDENTITY`, never a
  paired observation even when its invented prices are numerically complete.
- **Whole-month ranking:** two separately supplied eight-stock blocks each
  have within-block IC +1, while their pooled ranks give
  `1 - 6*(16*64)/(16*(16**2-1)) = -43/85`. The accumulator returns **-43/85**,
  proving that these chunks are pooled before ranking instead of averaging
  their misleading block ICs.
- **Unknown denominator:** missing monthly membership produces a null
  historical denominator and explicit membership-unknown count, not zero.
- **Period boundaries:** cross-2021 development labels are purged; the
  2024-end label is censored; actual 2025 input dates are rejected.

Command:

```powershell
& 'F:\QuantTrade\Quant-Research\.venv\Scripts\python.exe' -m pytest -q review_code/m12/test_market_price_independent.py
```

Result: **12 passed in 8.37 seconds, zero skips, zero warnings.** These are
engineering tests, not financial case cards, human signatures or real Alpha
experiments.

## Findings resolved before real IC

The initial code review identified two correctness risks. The author fixed
them before this review's first test execution; no pre-fix red test run is
claimed or fabricated.

1. An unknown membership denominator was emitted as the observed count zero.
   `n_historical_members` now preserves null; `n_observed_member_rows` provides
   a separate count without turning unknown into known-empty.
2. Logarithms of absolute price levels and a raw-price-dependent starting
   scale could introduce rounding-dependent ranks under a pure unit change.
   The chain now uses log ratios and a fixed unit starting scale per segment.
   The strict binary-rescaling oracle passes.

## Streaming and memory boundary

The reviewed accumulator does not retain an all-market daily DataFrame or
the entire string-heavy monthly observation table. Each security contributes
one 108-row grid; monthly paired values are retained as double arrays until
the full-month rank calculation. Four descriptive features are also stored
as numeric arrays. A numeric-payload upper estimate is
`6 * 108 * 8 * N = 5184 * N` bytes: approximately **24.7 MiB for 5,000
identities**, before dictionaries, SQLite, temporary quantile/bootstrap
arrays and dataframe overhead. This is source-level capacity reasoning,
not a measured end-to-end process RSS benchmark.

The production caller must read one security from the on-disk store and
append its observations to disk. Concatenating the whole market before
calling the convenience `pool_summary` wrapper would discard the streaming
benefit. Daily source ingestion, SQLite/cache sizes, original-source integrity
and OHLC consistency remain the collector/runner's responsibility. This
module review does not certify those unreviewed source stages.

## Exact reviewed fingerprints

| File | SHA256 |
|---|---|
| `src/quant_research/market_price_volume.py` | `40bc0a5514ac0b3ba00d39d0375b912433888d1b77d3b71e4f82add772c3117f` |
| `src/quant_research/price_volume.py` (shared rank/bootstrap helpers) | `245b2af980b6ca236654bb18d6700d6e945c492f723a073532d2ca0319a44832` |
| `review_code/m12/test_market_price_independent.py` | `5db9f1ec6a6ce9cb86358efda9084a775752e85e50ab89db81206433b2e5607b` |
| `docs/M12_PLAN.md` | `2ed3fb28b4f2c9ab6c60256ac8e1923ebb85aff474ec26e6fdb7a90637418357` |
| `configs/m12_market.json` | `8dbfff63d39801aac7d52bc961b598534cdb6b40ebf6e7e31f01f3f8392a82fa` |

Final production provenance must also bind the imported shared helpers.
No changes were made to `STRATEGY_SPEC.md` or other frozen research files.
This stage contributes **0 source calls, 0 authentications, 0 real-price/IC
reads, 0 accounts, 0 human acceptances and 0 production-source edits**.

## Final bounded transport / sample-admission review

Reviewed the registered transport amendment at commit
`1217f64b9f97eb968707f7cc76b89774cd5f9912` before the second sample's source
requests. This is a continuation of the same M12 budget, not a new pilot or
new research definition. The review began at **2026-12-01 16:13:17 UTC**;
the final review clock was observed at **16:25:39 UTC** (12 minutes 22 seconds).
The elapsed active agent session includes tool waits, is not
human work time, and is additive to the earlier engineering-review session.

**Verdict: PASS_BOUNDED_TRANSPORT_CONTINUATION.** This permits only the
already registered sample continuation; it does not establish daily-source
capability, full historical coverage, any IC result or account performance.
The sample admission gate must still pass before a full collection.

### Independent receipt reconciliation

The stopped local v1 receipt was read, not rerun:
`F:/QuantTrade/Quant-Research/data/raw_m12/sample_v1/SOURCE_RECEIPT.json`,
SHA256 `c6aeb06a0ac4a18de8eaf25fb21a6ba2200895c07de2917e361ae8531dc613f7`.
Its ledger has **56 START and 56 unique matching END records**, with no
unfinished request: **14 connect, 42 send_msg, 56 cumulative attempts and
885,126 saved decoded-response bytes**. Source/index/ledger/manifest hashes
were checked. These byte counters do not claim full network-wire traffic.

Six universe queries succeeded. The six daily queries dated 2015-01-05,
2016-01-04, 2017-01-26, 2018-11-16, 2020-07-31 and 2022-04-08 each consumed
two failed sends. Daily 2023-07-18 consumed only one actual send: its manifest's
second dispatch was blocked by the budget before sending. No successful
decoded daily response was present. Those local 12-second failures do not
prove that the vendor lacks the dataset or that a longer registered timeout
will succeed.

The final production `_inherit` was invoked read-only on that exact receipt
and the registered new config. It retained all 56 attempts and 885,126 bytes.
`next_attempt` returned null for every successful universe query, ordinal 3
for the six explicitly authorized daily third attempts, and ordinal 3 for
2023-07-18's *second actual* query. The retained unsent dispatch is correctly
marked `query_attempt_consumed=false`. No successful query needs to be
repeated and no failure history was deleted.

The sample cap is now cumulative 96, allowing at most 40 additional source
attempts after v1; the overall source-equivalent cap remains 3,200. The sole
config exception requires the exact old receipt hash, sample stage, old/new
sample caps 56/96, and unchanged remaining research settings. The new idle
timeout is 25 seconds and the total message deadline 60 seconds. Those are
transport settings, not market assumptions or outcome-selected parameters.

### Risks found and concrete negative checks

Source review found that hashes alone did not establish raw-to-projection
semantic equality or reconcile cumulative usage with the ledger. The authors
repaired the checks before this review's negative regressions were executed;
no fabricated pre-fix failing run is claimed.

The independent tests now include these invented-input checks:

- A changed price projection is rejected even when its own hashes and index
  are recomputed; a correctly matching projection is accepted and excludes
  the supplied unrelated valuation field.
- Duplicate securities, mismatched raw request date, and a universe response
  echoing another date are rejected despite internally matching new hashes.
- Negative, NaN, infinite and over-cap active-session hours cannot bypass the
  cumulative resource gate.
- Lowering any of the saved request, connect, send or response-byte totals is
  rejected against the intact ledger. Duplicate END or a consumed request
  without END is rejected rather than silently credited back.
- Successful queries are never retried; the six registered third attempts
  stop after that attempt; an ordinary query remains capped at two actual
  attempts even when an earlier dispatch ordinal was never sent.

The final accounting code also binds session-start counters to the archived
and original ancestor receipt and rejects changed ancestor bytes. This was
checked in source and through the actual v1 inheritance; no new real request
was issued to test it. The production gate additionally rejects nonpositive
or nonfinite observed response durations before extrapolating collection
cost; that final guard was source-reviewed, not claimed as a new independent
timing experiment.

Reproducible independent command, from the repository root:

```powershell
& 'F:\QuantTrade\Quant-Research\.venv\Scripts\python.exe' -m pytest -q review_code/m12/test_market_price_independent.py
```

Observed result: **28 passed in 7.58 seconds, 0 skipped**: the original 12
arithmetic/clock/pool oracles plus 9 gate and 7 accounting/retry cases. The
expected arithmetic and cumulative totals are hand-specified; the tests do
not obtain expected outputs from the implementation under test. Synthetic
fixtures remain synthetic and do not substitute for real source admission.

### Limited final runner source review

The final `scripts/m12_run.py` was read without executing real research. It
requires the complete registered 2,431 daily and 108 month-end partition
identities, verifies receipt ancestry and accounting, binds the permitting
sample gate, checks raw query/status/schema and exact projected price values,
and rejects failed or missing required partitions before statistics. It
streams each daily partition into SQLite, then one security at a time into
the independently tested accumulator. Unknown identities remain explicit;
the reported coverage is the vendor historical frame, not independent proof
of an omission-free exchange roster. No new definite defect was identified
in this finite source review. No real complete-archive run or measured RSS
test is claimed.

### Final review fingerprints

These supersede only the earlier fingerprint for files actually changed;
the earlier review record remains intact.

| File | SHA256 |
|---|---|
| `scripts/m12_collect.py` | `1f0d0c975b21fcd4a1efaf797a99cf53a43805d021c369bdbc83cc3c07928521` |
| `scripts/m12_sample_gate.py` | `4275b3fa9a622463c6b2ad602e0dd75948f31b4e1a99d761d8f65331b76967f0` |
| `scripts/m12_run.py` | `9f28846922abcaac583218f5df257d1ecb5a6be110aa484c6efe0814e6012eda` |
| `review_code/m12/test_market_price_independent.py` | `0d57c2a6cef08dbb018b976f88e3c1838a4189ff553f921963baafd259276bf2` |
| `docs/M12_PLAN.md` | `895ea24832e7bd51a7ef9ce6d2bedf61c0f455ff5964086c8f4bd48ea7473862` |
| `configs/m12_market.json` | `641784fb4aeffb956d04f8c6fb488a628c428c3c6db0ac3e4c1d22b9abf2350f` |

This additional review contributes **0 source calls, 0 authentications,
0 real price/IC reads, 0 accounts and 0 human acceptances**. Local stopped
request receipts and failure evidence were read. Only this review and its
owned independent test file were edited. Source capability and any later
real result remain subject to their own observed evidence.

## Final archived-source milestone review

This later review was assigned after collection stopped. It began at
**2026-12-01 16:30:26 UTC**, against observed checkout
`cf8e727a7876fc6d122f34560f820dedfff1985b`. Unlike the earlier synthetic review,
it reads existing raw price rows solely for source integrity, coverage and
previous-retrieval comparison. It performs **0 new source requests,
0 authentications, 0 IC or return statistics and 0 accounts**.

**Stop conclusion: supported.** Seven of eight fixed daily samples and all
eight universe samples are complete. The remaining daily query exhausted
its registered retries, and the preregistered conservative full-download
time screen exceeds the remaining session budget. This demonstrates partial
working batch capability with an execution and time-budget gap, not that
historical daily data or this date are permanently unavailable.

### Independent accounting and source binding

The reviewer independently parsed both ledgers, paired each START with one
END with the same observable/query, checked contiguous IDs and source-file
hashes, summed decoded bytes and matched the second session's base to the
archived and original first receipt. Expected totals were not obtained from
the production accounting verifier.

| Archive | START / END | Session connect / send | Session decoded bytes | Cumulative attempts / bytes |
|---|---:|---:|---:|---:|
| `sample_v1` | 56 / 56 | 14 / 42 | 885,126 | 56 / 885,126 |
| `sample_v2` | 21 / 21 | 2 / 19 | 5,550,802 | 77 / 6,435,928 |

No completion is unmatched or duplicated. Cumulative connect/send counts
are **16/61**. The final receipt is `INCOMPLETE`, with 15 successful and one
failed planned query; neither the failure nor the receipt was relabelled.
The six previously successful universes were not requested again. Final
receipt SHA256:
`88b4a78db8e21a0e83014226731ca9b47a372a430fa3b2e95786081a838aa5c2`.
Its ancestor remains the recorded `c6aeb06a...613f7` receipt. Saved decoded
bytes exclude incomplete undecoded socket payload and do not measure wire
overhead or all filesystem copies.

All seven successful raw daily files were hash-checked and independently
projected by field name. Every stored projection matched exactly and
contained the allowed 13 fields. Response/query dates, success/error status,
unique IDs, raw adjustment flag 3 and all eight universe date echoes were
checked. OHLC ordering and nonnegative volume/amount passed for available
numeric values. Missing values remain missing, without zero filling.

| Date | Daily rows | Allowed main/ChiNext IDs matching same-day universe | Observed daily seconds |
|---|---:|---:|---:|
| 2015-01-05 | 2,595 | 2,594 | 11.720830 |
| 2016-01-04 | 2,811 | 2,810 | 12.445576 |
| 2017-01-26 | unknown | daily partition unavailable | final allowed attempt failed |
| 2018-11-16 | 3,563 | 3,562 | 34.686592 |
| 2020-07-31 | 3,923 | 3,779 | 18.505924 |
| 2022-04-08 | 4,687 | 4,279 | 28.999370 |
| 2023-07-18 | 5,020 | 4,476 | 51.973630 |
| 2024-12-31 | 5,122 | 4,540 | 32.410147 |

The **27,721 observed daily rows** were checked. All seven allowed-code sets
match the corresponding universe sets. Two same-vendor interfaces agreeing
does not certify an independent historical exchange census or original PIT
vintage. `sz.302132` appears on all seven dates and remains unresolved; no
permission or historical identity is inferred from its current code.
ST/suspended rows remain present: the 2020-07-31 panel includes 212 ST and
28 suspended rows. Missing volume/amount remain explicit on the 2015, 2016,
2022, 2023 and 2024 dates.

The four earlier M11 gap identities (`sz.000786`, `sz.000923`, `sz.002513`,
`sz.300383`) each have complete numeric rows on seven dates: **28 observed
cells and four unknown cells on the failed date**, not repaired full
histories. `sz.002513` is explicitly ST on 2020-07-31; presence does not
imply eligibility. Old M11 results were not changed or rerun.

The reviewer separately compared price fields from hash-bound raw entries
of old M11 receipt
`e4a9ec76409361ab2e11b44c9cba8f4edcf53b15ad4ad70d954212a464a9bd7a`.
Exact string or Decimal equality reproduced **116 overlapping rows and zero
differences**. This checks repeated-source consistency on observed dates;
it is not independent-vendor or all-history validation.

### Exact remaining failure and throughput interpretation

Daily `2017-01-26` retains all three failures. Its final attempt's ledger
request 61 records **75,920 received socket payload bytes, 23 recv calls,
first byte at 0.125 seconds and elapsed 31.188 seconds**, ending on the
registered **25-second idle timeout** without a complete decoded response.
Decoded bytes for that request are zero. The separate 60-second total
deadline did not end the request. A partial payload is not a valid daily
table, and no fourth request is authorized.

All 13 required fields remain unknown for that date's historical candidates.
This January 2017 month-end can affect anchor eligibility, chained features
and windows crossing the missing date. It cannot become an empty universe,
normal ineligibility or zero return. Full-history collection and IC/bootstrap
calculation therefore did not start.

Successful daily durations range **11.72–51.97 seconds**, median **29.00**,
mean **27.25**. Maximum sample duration plus the registered 25% margin and
fixed universe allowance gives **44.2308 estimated additional hours**. This
is a conservative resource screen, not consumed time, a confidence bound or
a guarantee. For context only, median linear scaling is 19.5826 hours for
2,431 daily partitions, or 19.9426 including the fixed 0.36-hour universe
allowance. This alternative is not substituted for the registered rule and
does not prove future throughput will stay unchanged.

The gate uses a separately recorded **3.2-hour upper consumption estimate**
against M12's 10 aggregate agent-hour limit; it is not measured human time.
Both the failed mandatory date and registered time screen justify stopping.
Request and decoded-byte caps themselves are not exhausted. The evidence
establishes batch responses on seven fixed dates, not admission of the
registered complete-history research within current retries and resources.

A later continuation requires explicit resolution of the failed partition
and a registered way to fit complete coverage into available time, such as
a demonstrably faster authorized batch/export capability or a separately
approved resource change. Unresolved identity and retrospective-vendor
limitations remain. No automatic pilot, fourth retry, source switch,
parameter change or Alpha/account experiment is authorized by this review.
No zero-valued IC, return or account record is fabricated.

Final review closeout clock: **2026-12-01 16:34:52 UTC**, **4 minutes
26 seconds** after this final session began. Only this report was edited
in the final source-review session. The existing 28 independent tests were
not unnecessarily rerun; their recorded engineering result remains intact.
The project's larger test-suite/CI results are reported by the integration
owner, not claimed here as a separate reviewer execution.

