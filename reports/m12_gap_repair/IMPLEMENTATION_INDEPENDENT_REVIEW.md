# Independent implementation review before M12 gap repair collection

**Decision. The corrected code passes the offline implementation checks for the registered bounded collection. Live session stability remains to be established by the three fixed daily probes.** Review performed by a non-author AI agent. Zero source operations, zero market data after 2024, zero production-code edits by this reviewer.

## Checks and corrections

* Reconstructed the exact 259-query order using the old public partition and month-dependency tables, independently of the collector scheduler. There are 251 missing daily sources in the 35 validation anchors with within-period labels. The 252nd day supplies December 2024 signal information while its forward label stays censored. The 2017-01-26 isolated partition is excluded.
* Identified two weaknesses in the initial implementation. The receipt validator initially permitted a reconnection between stability probes; the membership exception could also admit a late-page refusal after partial rows. The corrected validator requires one ordered initial connect/login, rejects a missing or second initial login and rejects a reconnect during the probe prefix. A membership date-range refusal 10004013 is local only on its first send with no partial rows and no retryable flag. An ambiguous read, transport loss or later-page failure in that initial list stops the batch.
* A single spawned SDK process owns the registered work. Independent synthetic ledger cases distinguish one uninterrupted initial connection from a second login or a reconnect between daily probes. A 10001001 on the third probe leaves the failure and its old attempt prefix archived and blocks further budget grants, including a logout call. The normal post-probe path can reopen the connection and reauthenticate after a genuine retryable bulk transport failure, with both operations charged. If that occurs, the delivery must disclose multiple connections under one sequential worker; the three-probe claim concerns the original uninterrupted connection.
* Exercised both attempt and byte caps using counters starting from historical consumption. Checked that changed old success evidence or a modified old failure prefix is rejected. Adding a new capture cannot change old archive bytes or reopen the isolated partition. Bytes charged but unarchived (88) and incomplete transfer byte counts remain inherited.
* Verified argument/config checks for closed real-account, paper/live and holdout access. Verified that a new archive with an empty end time, unrecognized terminal status or outstanding request fails the source verifier. The runner now also explicitly checks the current receipt is terminal before admitting it; the root additionally exercised three runner regression cases. The unchanged validation pipeline still rejects invalid raw identities/flags, inconsistent OHLC, hash and projection mismatches. The code uses the original 2,539-date denominator and research configuration digest.
* Ran the production runner's accumulator with eight invented stocks on a complete 108-month grid. There are only seven valid pairs in most months, and exactly eight in eleven validation months. Only those eleven months have a rank IC (+1 for monotone ranks); the validation interval remains undefined. No change of cross-section threshold, calendar axis or minimum valid-month count was needed.

## Verification records

The independent suite is review_code/m12/test_gap_repair_independent.py. Its twelve cases passed. Together with the author's gap collection and runner suites the reviewer observed 28 passes before the final redundant runner gate was added. Separately, 50 earlier arithmetic, missingness, recovery and authentication regressions passed with four warnings. Six further direct synthetic admission checks passed. The root reports 21 passes on the final runner and independent suites, including the three added runner cases. No live-source result or revised IC was available for these tests.

The original public registration normalized two JSON files' line endings. Before source acquisition, after Git renormalization with the new attributes, I independently read the binary Git index blobs and verified that the plan and registry exactly match the registered working-tree bytes. This restores clean-checkout reproducibility and does not change dated tasks or research values. The comparison establishes staged bytes, not a claim about later remote publication.

| Inspected file | SHA-256 |
|---|---|
| reports/m12_gap_repair/QUERY_PLAN.json | `b154f17f7eea50a819f08287b4a22dec09b1e02deecdd8a2db0d3c65e3bc4c04` |
| reports/m12_gap_repair/EXPERIMENT_REGISTRY.json | `3e3ca077edfaa3b2088e6069e3273d337dfc340a10f2c43f9a54fb2108fd15d9` |
| configs/m12_gap_repair.json | `dc553fa543de7681475c17994889a47a87491bf7146a0218cd47008b043050a5` |
| scripts/m12_gap_collect.py | `358c01bcec170a5b4575cee2702baa3851e8ef579127d3108e26105422beaecd` |
| scripts/m12_continue_collect.py | `2c310d400c2bfa6ee961e2c5b87d6ea24a0c21886f3f9e4310fe05e0b9c51a18` |
| scripts/m12_continue_run.py | `fa63b9ab67a0947a1b00a83eb5527ccac91181fe02d3083243674d814c51ff1f` |
| review_code/m12/test_gap_repair_independent.py | `54618c9d96a92828e2b9394da58e3fb79434aac7220bca8cc770b3f11b9567fc` |

Observable reviewer activity on 2 December 2026 was 2026-12-02T05:22:32+00:00 through 2026-12-02T05:27:25.344285+00:00 (293.3 seconds through report generation).
