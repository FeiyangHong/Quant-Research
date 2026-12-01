# M12 independent pre-result engineering review

Status: **PASS_SYNTHETIC_ENGINEERING_ORACLES; REAL_SOURCE_ADMISSION_NOT_REVIEWED**.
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

