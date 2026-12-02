# Final independent M12 continuation review

**Final status: PASS_INDEPENDENT_NUMERICAL_AND_FIXED_SPOT_CHECKS;
RESEARCH_INCONCLUSIVE / VALIDATION_INSUFFICIENT.** One complete conditional
price study was verified; no account or after-cost Alpha was established.

Reviewer: non-author AI agent `activation_review`, not human signoff.
This review reads frozen source metadata and completed derived outputs only;
it makes no source request and changes no production code or original result.
Final numerical review was pending when the source-review sections below
were written; its completed findings are recorded in the final section.

## Frozen source and acquisition limitations

Final receipt SHA256:
`a1e80c8b872515ba3a757dd13287e2f881ee4fb310a582deada61b59518f9867`.
The source stopped at `SOURCE_ATTEMPT_LIMIT` before the unchanged absolute
deadline, with **3,192 charged requests**, 149 connect and 3,043 send calls.
The recovery session has independently matched **1,227 START/END records**
and **704,046,447 decoded bytes**. Adding the inherited counters reproduces
**1,527,936,176 charged bytes**, including the retained **88 charged but
unarchived bytes**. Actually archived known decoded bytes are 1,527,936,088;
historical interrupted response sizes remain explicitly unknown. The old
ordinary-accounting failure and its narrowly registered exception are not
erased by the final receipt.

| Registered partitions | Success | Failed | Interrupted | Isolated exhausted | Budget stop | Not attempted |
|---|---:|---:|---:|---:|---:|---:|
| 2,431 daily dates | 2,172 | 229 | 4 | 1 | 1 | 24 |
| 108 month-end universes | 107 | 1 | 0 | 0 | 0 | 0 |

This is not a dataset with only one missing trading day. All failed and
unattempted partitions must remain separate from economic ineligibility,
an empty universe and a zero return. Full-file source hashes were already
checked by the production admission; this review independently checked the
final receipt/index/ledger and failure payload hashes and did not repeat
gigabytes of completed source hashing unnecessarily.

Among the 230 failed partitions, eight report `ReceiveFailure` and 222
report error **10001001, user not logged in**. The latter comprise 71 dates
on worker 2 and 151 on worker 3. First observed request start:
2026-12-01 20:40:35.650455 UTC (daily 2024-04-12); last response:
20:41:32.402181 UTC (daily 2024-11-25). Worker 1 logged out at
20:40:31.971480 UTC, before those failures, but worker 0 had already logged
out at 20:17:19.639434 UTC without that immediate pattern. Temporal order
does not establish the server/session cause. These failures cannot be
reported as evidence that the historical market rows do not exist.

The resulting missingness is operational and nonrandom, with concentrated
gaps in parts of 2022 and 2024. Any final statistic describes the observed
conditional subset. Neither a valid numerical interval nor eight pairs
certifies full-market coverage or removes this selection uncertainty.

## Fixed independent spot-check selection

Before reading any real IC, the reviewer fixes **sz.000001** at month-end
anchors **2018-07-31** and **2022-07-29** for Decimal F10/label arithmetic,
and **2017-03-31** for the known local missing-date refusal. These are fixed
calendar/dependency cases, not selected for returns. If a necessary source
dependency is absent, the case is reported unknown rather than replaced by
a more convenient stock/month. A few source-original rows will be compared
with the bound local quote store; this is a spot check, not a new full-source
or brokerage/account validation. No new interval or parameter is introduced.

Before the analysis completed, calendar/partition metadata alone showed
both fixed 2018-07 dependency windows available; the 2022-07 F10 window
contains unavailable March–June dates and its label contains unavailable
2022-08-19; the 2017-03 F10 window contains unavailable 2017-01-26. These
cases remain fixed, including the blocked validation-period case.

Prepared final-only commands (not yet executed against real results):

```powershell
python review_code/m12/verify_partial_outputs.py --results runs/m12_continuation_parallel_v1
python review_code/m12/verify_final_price_spots.py --results runs/m12_continuation_parallel_v1 --source F:/QuantTrade/Quant-Research/data/raw_m12/continuation_recovery_v1
```

The spot script SHA256 is
`bec2d286d641777c2723257be5a5f3dee0d4413feb2021f2a194a3177f9b24e4`.
Both readers require completed outputs. The source-review phase was active
**2026-12-01 20:43:26–20:48:08 UTC (4 minutes 42 seconds)**. At release, the
producer was still verifying/ingesting partitions. No real IC was read or
calculated by this reviewer; the reviewer stops waiting and will be recalled
after COMPLETE. No production file or frozen result was modified.

## Ordered computation recovery: pre-result review

The first serial attempt was stopped for projected computation time before
it produced SUMMARY or MONTHLY_IC. Its partial output and aborted status
remain archived and are not an effective result, a zero return or a negative
result. The separately registered recovery output is
`runs/m12_continuation_parallel_v1`; original source bytes and mathematical
definitions are unchanged. No price/IC result was used to select this change.

The reviewer read the new scheduler and ran **three independent synthetic
checks with actual four-process spawn: 3 passed in 3.66 seconds**. They
verified sorted code order, all 108 rows per security, no imputed pairs from
inadequate data, propagation of worker errors, and refusal of duplicate
identities or more than four workers. Test file:
`review_code/m12/test_parallel_independent.py`, SHA256
`b196de897fd8847d2aa2eb54b1d232a9e4db97334ecfd7356404d131c72a9abd`.
The reviewer also read, but did not claim a separate rerun of, the author's
strict serial-versus-spawn DataFrame and CSV-byte equivalence regressions.

Source review confirms read-only SQLite connections, parent/child code-hash
binding, batches of at most eight code results, and ordered aggregation into
the original parent accumulator. Bootstrap computation remains in the same
parent stage with the same original 72/36-month axes and seed. A worker error
fails the run rather than omitting its security.

Reviewed runner SHA256:
`da770858eb03e2c8ef68818cb9da1e167e3b13c0677369eb3c3a689c04a22fd2`.
The partial-factor module remains
`759d61ea07f0a156ef2bddb51963be3b6aac5df3580785c168a1617766e12026`;
the original module remains
`40bc0a5514ac0b3ba00d39d0375b912433888d1b77d3b71e4f82add772c3117f`.
**PASS_ORDERED_COMPUTATION_RECOVERY_ENGINEERING** permits the registered
restart; actual final values still await independent verification.

The later acquisition guard that stops on explicit unauthenticated errors
was not used in the frozen 3,192-call source run. Its existence must not
rewrite the old acquisition version, 222 failures or missingness. It does
not authorize any additional source request.

The computation-recovery review was active **2026-12-01 20:53:36–20:57:16
UTC (3 minutes 40 seconds)**, including test waits; no real IC or source
request occurred. The reviewer releases the session before the resumed run.

## Completed real-output verification

Both prewritten independent readers completed successfully against the
frozen `runs/m12_continuation_parallel_v1` output. Their unmodified stdout
is saved as `INDEPENDENT_NUMERICAL_CHECK.json` and
`INDEPENDENT_PRICE_SPOTS.json`. The producer was not rerun. No new source,
comparison, interval, stock or month was added.

The independent reader verified **512,460 observations = 4,745 securities ×
108 months**, all **2,539 registered partition terminal states**, **98,447
legal pairs**, unknown identity/member isolation, clock and period-boundary
conditions, frozen artifact hashes, zero accounts and closed holdout/live
flags. Independent SciPy monthly Spearman values differ from the producer
by at most **5.551115123125783e-17**.

| Fixed period | Valid / original months | Mean monthly price RankIC | Registered 95% interval | Review conclusion |
|---|---:|---:|---|---|
| Development 2016–2021 | 31 / 72 | 0.01051286175326377 | [-0.04440479742206257, 0.053243691544898074] | Inconclusive; interval crosses zero |
| Observed validation 2022–2024 | 6 / 36 | 0.039070696338555665 | null / null | Fewer than 12 valid months; no interval or confirmation |

Only the registered original-calendar six-month circular blocks, 5,000
draws and seed 20261201 were used. The independent implementation used
scalar resampling arithmetic and its own percentile interpolation, without
calling the author's inference function. The development resampling has
**4,999 defined means and one undefined all-missing draw**; that draw was
counted and omitted, not replaced by zero. Validation performed **zero
draws** because its minimum-valid-month requirement failed. All 41/30
missing development/validation months remain in their respective calendar
axes.

The six valid validation months are **2022-01, 2023-03, 2023-04, 2023-12,
2024-01 and 2024-02**. Their positive descriptive mean cannot establish
general predictive value, significance or economic usefulness. In particular,
nonrandom acquisition failures and strict signal/label dependencies remove
large calendar regions. The development interval describes its conditional
observed sample and does not remedy selection or validate the full historical
market. RankIC is neither an account return nor after-cost profit. No
absolute-profit, cost, leverage, execution, account-capital or brokerage
claim follows from these price statistics.

### Fixed Decimal and original-row findings

The preselected security remained `sz.000001`; no failed case was replaced.

- **2018-07-31:** all 105 F10 increments and label dependencies were known.
  Independent 60-digit Decimal F10 is approximately
  `-0.51707781502504073849`; the producer reports
  `-0.5170778150250404`. The Decimal label is approximately
  `0.12486308871851040526`, versus `0.12486308871850978` from the producer.
  Both satisfy the predeclared 2e-12 numerical tolerance. This is one price
  label, not realized trading profit.
- **2022-07-29:** missing March–June increment dates leave F10 null; missing
  2022-08-19 leaves the forward label null. The result correctly stays
  `FEATURE_UNKNOWN` / `UNKNOWN_LABEL_ROWS`, rather than being admitted or
  given a zero value.
- **2017-03-31:** missing 2017-01-26 leaves F10 null. The independent label
  remains valid at `-0.05` (producer `-0.05000000000000007`); an unknown
  feature does not erase an independently observable outcome or create a
  pair.

Eleven fixed original source rows matched the bound SQLite values for open,
close, reference price, adjustment flag and status. The twelfth chosen
original date, 2022-06-30, was explicitly FAILED and was not substituted.
Their original hashes and every missing dependency date are preserved in
the spot-check JSON. These checks do not claim every original financial or
market record was independently reviewed.

### Versions and acquisition guard

The actual successful execution commit is
`27f1f2ff1df12904ad06db43ff25349f32193c84`; the run config SHA256 is
`57992d8532acf51ac2b72adba20f0c60dee9c6c4a354959c9aae2c59ee286879`.
Final source receipt remains `a1e80c8b...18f9867`. Full result-file hashes
are in the numerical-check JSON and the producer provenance; notably
OBSERVATIONS is
`6b897d9dd13250e881c556c3a17d6963b55525dff643f5512d62ffa69364ec9c`
and SUMMARY is
`e6ecfe4b680f851e070ded8839023d5ce69cfbfac0e90a790d572203b6a0b117`.

The reviewer read the later `10001001` guard: it records the source error,
sets a shared stop reason, declines retry and causes later dispatch/grant
to refuse new requests; it does not automatically authenticate. Its code
is bound in the successful offline analysis provenance, but it was **not
the collection version that produced the frozen source**. It changes none
of the 222 archived errors or 3,192 calls. The guard was source-reviewed
here, not exercised against the live provider and not used to assert a
proved logout/session root cause.

Independent numerical JSON SHA256:
`62c37ab6e5ece9ada4b9a1c7463ee12da764e4ba27cd873e5d3ae4c6aec8fd10`.
Independent spot JSON SHA256:
`47b49c155cac3944045d7261582e74ecb24fbfe6dc71dbdacb694a35d905e319`.
Final completed-output review was active **2026-12-01 21:19:00–21:21:28 UTC
(2 minutes 28 seconds)**, including script waits. Source requests and account
runs by this reviewer remain zero. Only the two preregistered intervals were
checked; no result-directed continuation or additional test grid followed.
