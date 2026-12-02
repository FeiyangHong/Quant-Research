# M12 fixed-gap data revision independent final review

**All three independent checks passed. Validation now has 29 valid months out of 36. Its mean monthly rank IC is -0.020840, with the registered 95% interval from -0.066379 to 0.036417.** The observed conditional three-year sample leaves the direction uncertain. The development interval also contains zero. This evidence does not establish deployability or account performance.

## Coverage and arithmetic

The sole completed production run contains all 4,745 historical candidate identities on 108 months, or 512,460 distinct code-month rows. All 2,539 source partitions have explicit terminal status. The revised source provides all 108 membership dates and 2,316 of 2,431 daily partitions. The 115 unresolved daily dates include isolated 2017-01-26. The research and review used dates through December 2024. December 2021 is purged across periods and December 2024 remains censored at the holdout. The unavailable validation ICs are June through December 2024 inclusive.

I independently computed monthly Spearman correlations on qualified observations and the two registered six-month circular block intervals with 5,000 draws and seed 20261201. Missing calendar months retained their positions. Maximum monthly IC disagreement with the production values was 5.56e-17 or less. The fixed cross-section threshold was eight pairs; the fixed interval threshold was twelve valid months.

| Period | Valid months | Pairs | Mean monthly rank IC | Registered 95% interval | Defined draws |
|---|---:|---:|---:|---|---:|
| Development 2016-2021 | 31/72 | 75,378 | 0.010512862 | [-0.044404797, 0.053243692] | 4,999/5,000 |
| Observed validation 2022-2024 | 29/36 | 106,837 | -0.020839697 | [-0.066378923, 0.036416703] | 5,000/5,000 |

Earlier validation had 6/36 valid months and a mean of 0.039070696 with an undefined interval. Using both production monthly CSVs and independent scalar arithmetic, those same six months now average 0.038688136. The 23 newly valid months average -0.036368697. Weighting the two revised means by 6/29 and 23/29 reproduces -0.020839697. Three shared months gained both eligible securities and pairs, by 60 in March 2023, 48 in April 2023 and one in February 2024. The other three shared months retained their pair counts and ICs. The validation mean's change therefore includes the expanded calendar coverage and some changes within existing cross-sections. This is a descriptive arithmetic decomposition; it adds zero intervals or hypothesis tests.

## Cross-revision preservation

For all 512,460 matched keys, every one of the 184,508 previously finite F10 values and 296,398 previously finite forward price labels was exactly equal as a serialized binary64 number under the revised run. All 98,447 previous pairs remain. The revised run adds 83,768 pairs, all on existing identities, giving 182,215 total. Among matched keys, 82,207 F10 values and 43,452 labels became available. None appeared outside a mathematical dependency window with a recovered daily date. No prior successful partition changed in the two coverage tables.

Eligibility changed on 87,996 code-months. Formerly UNKNOWN cases became ELIGIBLE in 76,610 cases, INELIGIBLE in 10,714 cases and NOT_HISTORICAL_MEMBER in 672 cases. A recovered F10/anchor/amount window or membership snapshot intersects 87,788 changed cases. Cumulative observed-row counts increased on 152,225 code-months, 1,734 crossed 252 rows and 2,078 changed the history-evidence flag. Among changed eligibility cases, 1,354 also crossed the threshold or changed the history-evidence flag; 208 had only that historical evidence and no local-window intersection. A window intersection can support several possible explanations, so these categories overlap and do not identify a unique reason for every transition. The script found zero unexplained eligibility changes and zero previous-value or pair-loss counterexamples.

## Fixed source and arithmetic checks

For sz.000001 I evaluated the three previously chosen month-end cases using independent 60-digit Decimal arithmetic against the revised SQLite observations. All 12 selected boundary-date source rows matched their hashed raw payloads and the SQLite open, close, reference close, raw flag, trading status and ST fields.

| Month | F10 | Forward price label | Pair |
|---|---:|---:|---|
| July 2018 | -0.5170778150 | 0.1248630887 | Paired |
| July 2022 | -0.0966444028 | 0.0163666121 | Paired after source repair |
| March 2017 | Unknown | -0.0500000000 | Feature unknown, required 2017-01-26 remains missing |

I checked the complete run manifest against the directory and independently hashed all ten declared files, including quotes.sqlite. Their total size was 1,081,197,992 bytes. Run manifest SHA-256 is `c27dd2baed15004ca4438a796ed11afa8757c8890839dc1462cdca68b760e9d4`. SQLite SHA-256 is `25efc39f68c80f141919b246f52f4e0d3f61cab0e42992aa5f58f294d4f5a0a6`. The source receipt matches `70237974d86617c12cd679b139662af5a2f743dda24c8adceffa813adb386f13`; both research revisions bind the same frozen config `57992d8532acf51ac2b72adba20f0c60dee9c6c4a354959c9aae2c59ee286879`.

## Independent outputs

| File | SHA-256 |
|---|---|
| INDEPENDENT_NUMERICAL_CHECK.json | `cb4576a8ad3d1542e0411e74d409c818d8ee08cd08902a09f1008549d9d36380` |
| INDEPENDENT_PRICE_SPOTS.json | `2eabe2f65cf618f935d30d635903ba97e772c670c330f5e7d98572b761a6178f` |
| INDEPENDENT_REVISION_CHECK.json | `f70490fc95299fbeebd123224670c0b89aeb900e0739d48db61be60eb5735f1e` |

This is a non-author AI review of a previously observed research period. No provider calls, new stock-account runs or additional statistical intervals were made. The numerical checks cover the observable sample and the fixed raw-price cases, with no claim of a complete exchange census or an independent blind validation.
