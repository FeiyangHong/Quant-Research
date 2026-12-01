# M11 independent design and synthetic-oracle review

Reviewer: non-author AI agent `activation_review`; not human acceptance.
Review started 2026-12-01 14:27:25 UTC. Initial registered plan commit:
`a785b845d41c067680f1f5af3cf8fab664d8cf52`.

## Scope and separation

This review concerns `PRICE_SIGNAL_RESEARCH_NOT_ACCOUNT_PERFORMANCE` only.
During the initial pre-result phase, no provider authentication, new source
request, real price/label/IC result read, or account-performance execution was
performed by this reviewer. The later frozen-derived-output check is documented
separately below. The initial reviewer reads the registered design and source code and constructs wholly
invented prices and a synthetic calendar for independent numerical checks.
The expected values are not copied from production output or market results.

The new user-authorized price study is distinct from R2/R3. Its lack of
financial inputs means the original 20-financial-case human gate does not
apply to this study. Original R2 gates and zero real-account status remain.
The absence of a validated corporate-action/tax/exit ledger prevents account
performance claims, but does not by itself prevent the registered price-proxy
study. No raw adjusted price ratio is described as an achievable cash profit.

## Design findings before actual results

1. The historical supplier roster is explicitly `AUDIT_ONLY_NOT_PIT`. Hash
   sampling is fixed before long-price analysis and does not replace an
   independently complete contemporaneous market roster. Keeping every
   selected security, including difficult/ceased identities, is required.
   Inference is limited to the supplied historical frame and fixed sample.
2. F10's algebra is reused on supplier backward-adjusted price. This does
   not make that price an audited, individually taxed total-return series.
   Two fixed-prefix checks are useful finite checks, not proof of every
   security's complete adjustment-vintage chain.
3. Future-label availability can select the observed pairs. Missing exit
   values, endpoint suspensions and other unavailable labels must retain
   security/month reasons and denominators. Mean RankIC and its interval
   describe observable pairs/months, not the outcomes of all initial stocks.
4. The reviewer raised the development-end label crossing before numerical
   results. The author/root clarified that 2021-end labels extending into
   2022 are purged; 2024-end labels requiring the holdout are censored. These
   months must remain in the calendar output rather than disappear.
5. Ties need average-rank Spearman. The block bootstrap must sample the
   original monthly positions, including missing months, not compress the
   observed IC values into a fictitiously continuous series. The six-month
   block and observed-validation interval are descriptive finite choices;
   neither converts the observed validation years into a blind test.
6. A positive price RankIC would not establish turnover, costs, tradability,
   after-tax return or deployable Alpha. Negative or inconclusive findings
   do not authorize a different sample, signal window or qualification rule.

## Independent oracles

File: `review_code/m11/test_price_signal_independent.py`.

- Hand-ranked tied observations have centered cross-product 40.75 and both
  rank sums of squares 41.5, so expected IC is exactly `40.75 / 41.5`.
- Pairwise NaN/infinity removal cannot create eight complete pairs, and a
  constant signal cannot acquire a non-null correlation.
- An independent scalar loop constructs circular blocks over all calendar
  months and checks percentile bounds, valid draws and undefined draws.
- Fewer than 12 observed months cannot be rescued by empty calendar slots.
- Invented exponential prices give closed-form F10 `105 / 10000` and the
  20-trading-day endpoint proxy `expm1(19 / 10000)`.
- Thirty +1% and thirty -1% simple daily returns give annualized sample
  volatility `sqrt(252 * 0.006 / 59)`, independently checking the return count
  and the `ddof=1` convention.
- A deliberately omitted weekday checks trading-day rather than weekday
  offsets. Modifying D+1 quotes must not change D's signal or eligibility.
- Unknown amount remains unknown rather than becoming a known liquidity
  failure. Cross-period and final-holdout labels retain explicit statuses.

## Execution record

**PASS_IMPLEMENTATION_ORACLES; no independent raw-vendor re-audit.**

The initial nine synthetic checks passed. The first shell-default Python run
used Anaconda and reported two pandas deprecation warnings; it is not the
locked-environment acceptance record. The checks were repeated with the
project's locked Python before closeout. During the one finite review round,
two additional source-gate weaknesses were identified from `scripts/m11_run.py`:

1. The original prefix comparison removed non-finite cells from its maximum
   difference calculation but compared only the NaN masks. A prefix open of
   `+inf` opposite a finite full-history open could be ignored while another
   matching finite cell made the check pass. Root added explicit infinity
   rejection; a wholly invented local archive now produces the specific
   prefix blocker.
2. A payload and receipt could agree on a shortened query interval, retain
   matching hashes, and still disagree with the frozen configuration. Root
   added frozen interval, adjustment and daily-frequency checks. An invented
   archive with only the query start changed is now rejected for the
   preregistered interval mismatch.

The author corrected both before the new regression tests' first execution.
There is no preserved pre-fix failing test run, and this report does not claim
one. These are code-review findings followed by independent negative
regressions. A matching unmodified archive passes the same gate, so the
negative checks do not succeed merely because all archives are rejected.

Final command, after the author's last finite-label protection change:

```powershell
& 'F:\QuantTrade\Quant-Research\.venv\Scripts\python.exe' -m pytest -q review_code/m11/test_price_signal_independent.py
```

An initial acceptance run had 12 passing checks. The root then requested
finite source-gap and archived-continuation protections before any real IC
was read. Final result after those checks: **19 passed in 6.78 seconds;
zero skips and zero warnings.** The final reviewed implementation fingerprints
are recorded below. Environment: Python 3.9.19, NumPy 1.26.4,
pandas 2.2.3, pytest 8.3.5.

Reviewed worktree checkpoint HEAD was
`dba9361769ddb64b42fd74c5598f1fd0e68a06e0`; exact reviewed bytes below bind
the uncommitted implementation as well. Delivery provenance must identify
the eventual commit rather than pretend this checkpoint already contained
every new file.

| Reviewed file | SHA256 |
|---|---|
| `src/quant_research/price_volume.py` | `245b2af980b6ca236654bb18d6700d6e945c492f723a073532d2ca0319a44832` |
| `scripts/m11_run.py` | `b98f793da7ca5c55207da0dffee2a4196ad65314987583d073607b86f3c0e359` |
| `configs/m11_price_volume.json` | `11791faa8a950ad0161cc5f5b200a7d84d22336750e6d8153a40370ea056d5f6` |
| `docs/M11_PLAN.md` | `f9ae970f72101152666e3f29f36feedf9f372e201db0818714f22ecff5a7f51b` |
| `review_code/m11/test_price_signal_independent.py` | `97a8090c2f523ba51fef51b334946f6bad8a2c771de86fe20305e1cb0b6f090f` |

### Partial-source clarification before real IC

A transport gap is not evidence of an ineligible security, a zero return or
a cash decision. The original plan already required all fixed security/month
slots and an unchanged minimum of eight observed pairs. The reviewer accepts
conditional price diagnostics with missing source queries **only** when the
two fixed prefixes and hard identity/clock/hash/semantic checks pass. They
remain `PARTIAL_SOURCE_CONDITIONAL_OBSERVED_SAMPLE`, not confirmation of the
entire frozen cohort. A malformed/rejected source response stays a hard
blocker. No names, windows, thresholds or inference endpoints change.

Additional independent synthetic tests verify that an entirely absent
security retains all 108 rows as source-unknown with null labels; no
insufficient-listing-history assertion, replacement or zero label occurs.
Failed payload rows do not enter analysis. Missing required prefixes and
`RESPONSE_REJECTED` remain blocking. Archived continuation has a passing
control and rejects an altered prior-receipt hash or a cumulative budget
reset. The runner accepts inherited raw paths only when the bound prior
receipt lists the same path/hash, rather than trusting arbitrary siblings.

The runner checks source/config/payload identity, hashes and local paths;
keeps raw and adjusted state/amount/volume aligned; retains missing-query
blockers; and writes derived observations, monthly IC, audit and provenance.
The reviewed export path does not serialize raw OHLC price panels. These
checks do not authenticate a supplier's complete historical PIT archive or
replace actual source inspection. No real source or signal result was read
in that pre-result phase. Source requests, SDK authentication, real accounts
and human financial signoffs contributed by this reviewer remain zero.

## Frozen real-output consistency check

This separately authorized review started at **2026-12-01 14:56:08 UTC**, after
the first and only production analysis had been frozen. Calculation and the
machine-readable check completed at **15:00:13 UTC**. This is an independent
review of derived observations and output accounting, not a second production
analysis or an independent retrieval of vendor raw data.

Result: **PASS_FROZEN_OUTPUT_CONSISTENCY_ONLY**. The research itself remains
**PARTIAL_SOURCE_CONDITIONAL_OBSERVED_SAMPLE / INCONCLUSIVE**.

Frozen local analysis code commit:
`7196f9f6b81995f459aac1ba84a163be07ffb7db`. The root identified public code
commit `035680981b13fa0c4c8f23d2255a86c69b54d5c9` as its publication
counterpart; this reviewer did not make a separate network lookup of that
commit. The verifier independently checks the production file hashes in
`PROVENANCE.json` against this checkout, and checks all seven frozen output
artifact hashes. The final runner SHA256 is
`59644d14c0db2a42b80dc73a7c8b481cebd51f74f156478c3daa606356c1e1a2`;
the price module remains
`245b2af980b6ca236654bb18d6700d6e945c492f723a073532d2ca0319a44832`.
The final runner exports 17 significant digits; parsing uses
`float_precision='round_trip'` to preserve the published numerical values.

### Independently checked assertions

- All **20 frozen instruments × 108 months = 2,160** distinct observation
  slots exist. Each monthly row retains the same 20-security denominator.
- SciPy 1.13.1 `spearmanr` independently recomputes each valid monthly IC
  from eligible, valid-label observations. All 108 monthly results/statuses
  agree; the maximum absolute numerical difference is
  **1.1102230246251565e-16**, below the fixed numerical tolerance `1e-12`.
  This is numerical verification, not another significance test.
- The independent arithmetic mean uses valid IC months equally and agrees
  with each reported period mean. No full-period pooled endpoint replaces
  the registered validation question.
- **sz.000786, sz.000923, sz.002513 and sz.300383** lack at least one required
  source panel. All **432** associated observations remain `UNKNOWN` with
  `UNKNOWN_SOURCE_QUERY` and null labels; none is replaced, assigned a zero
  label, or treated as known insufficient listing history.
- **sh.600393** retains all 108 months. After the source-reported final quote
  of **2023-07-18**, all **18** later monthly anchors retain unknown eligibility
  and null labels. This verifies preservation of missing post-exit outcomes;
  it does **not** verify the legal delisting date, liquidation value or cash
  recovery. Its missing outcomes are not losses of zero.
- **2021-12** has 16 `PURGED_CROSS_PERIOD` and four source-unknown rows;
  **2024-12** has 16 `CENSORED_HOLDOUT` and four source-unknown rows. Both months
  remain in the complete calendar, with zero pairs and null IC. All non-null
  labels stay within their own period and no date after 2024 enters the check.
- All 2,160 release/open/close dates match the registered trading-day offsets
  from the frozen calendar. The real-account count remains zero.

| Period | Valid IC months / calendar months | Independent mean RankIC | Existing 95% interval, read only |
|---|---:|---:|---:|
| Development 2016–2021 | 71 / 72 | 0.006897976367736105 | [-0.0517229194445433, 0.06618784071029343] |
| Observed validation 2022–2024 | 35 / 36 | -0.06926644783787643 | [-0.17657857767232768, 0.036503871128871115] |

The bootstrap was **not** rerun; these are the original registered intervals.
They both cross zero. The nearly zero development mean and negative validation
mean do not establish stable positive ranking evidence. They also do not prove
that every momentum model fails. The conditional observations, source gaps,
finite sample and unobserved exit values remain material limits. No finding
here measures trading-cost-adjusted returns, profits or deployable Alpha.

The published source audit records 55 successful queries and seven failed
queries, with 116 observable request equivalents and 13,027,611 saved response
bytes. These are inspected audit entries, not a reviewer re-count from raw
network traffic. This review adds **zero provider requests, zero SDK
authentications, zero raw-source-file reads, zero accounts and zero additional
bootstrap/significance computations**.

### Reproduction and machine-readable evidence

```powershell
python review_code/m11/verify_frozen_outputs.py --results reports/m11_price_volume
```

The script reads only the frozen derived artifacts, configuration, source code
hashes and existing calendar fixture, then emits JSON to stdout. It imports
SciPy's rank implementation rather than the production rank function. Initial
verification used `--results runs/m11_price_volume/v1`; the public directory
must contain byte-identical copied artifacts.

- Checker: `review_code/m11/verify_frozen_outputs.py`, SHA256
  `40933728fcad7d67a593d8ebb028e046c5e964686fde2c839ec4c8f1bd2ef7e0`.
- Machine record: `reports/m11_price_volume/INDEPENDENT_OUTPUT_CHECK.json`, SHA256
  `d89b4d02b8ee87ea930f6f5fe8da68b75bc540a33303dff06e3757be363de8a0`.
- Frozen data-version hash:
  `04821a3c9db4b4754c536063888478034ec93eba80c28dbfcda53bc1e93e3b66`.
