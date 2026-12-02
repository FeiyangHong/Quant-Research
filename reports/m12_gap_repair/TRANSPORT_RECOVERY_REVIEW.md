# Independent review of the one bounded M12 transport recovery

**Offline decision. The reviewed recovery implements the dated 257-item remainder within the original named budget and deadline. The original three-probe check failed.** This review made zero source calls, did not open 2025+ observations, did not read a revised IC and did not change production code. The reviewer is a non-author AI agent.

## Sealed parent evidence and new scope

The first gap-repair receipt has SHA-256 `561de5d707ede57692177ea1c17896d3c3d21f0bcacf95085b19795e29a0052d`. Its terminal reason is FIXED_STABILITY_CHECK_FAILED. I compared the 259 registered IDs with their individual parent manifests. Universe 2021-06-30 and daily 2022-03-16 succeeded. Daily 2024-06-27 used one attempt in the newly authorized 512-equivalent round. Request 3199 recorded 131,400 socket payload bytes, a timeout and zero decoded response bytes. No complete observation or authentication error was returned. The third fixed daily date was not attempted. The partial socket count and zero decoded count refer to different measurement layers.

The recovery's first two jobs are 2024-06-27 and 2024-12-30. The resumed list exactly equals the 257 unresolved IDs in the original order. Both prior successes, isolated 2017-01-26 and every post-2024 observation are outside it. Each date has at most two combined attempts across the two gap-repair stages. The June failure has just one remaining. A third attempt is rejected. The inherited 2015-2024 parent archive and every successful or unsuccessful historical attempt remain in their original locations.

At restart the source counters are 3,199 total SDK events, including 150 connections and 3,049 sends, and 1,528,977,091 charged decoded bytes. The remaining named allowance is 505 SDK events and 804,265,453 decoded bytes. The original stop time remains 2026-12-02 06:58:08.442336 UTC. Aggregate agent time is a separate project ledger. I tested that exhausted count, byte and wall limits deny a fresh reconnect. A single already-granted response may still cross the decoded byte boundary and must retain its measured size.

## Why the procedures differ

The first procedure deliberately stopped on any failed initial daily probe. A partial socket response from a single date gave insufficient grounds to treat all remaining fixed dates as unavailable. This second procedure was registered after that operational failure, before any revised IC. It inherits its parent's consecutive transport-failure count of one. Verified transport failures may exhaust a date locally. Authentication, access, protocol or structural response errors stop new requests. The existing research ingestion still separately validates numerical prices, OHLC consistency, quantity/status fields and projections before permitting IC. One restart exhausts the recovery authorization.

The new diagnostic records two consecutive complete responses for distinct fixed dates on one connection. It is a historical observation of short-term transfer success. It cannot establish continuous service over the study, cure the earlier timeout or turn the original three-date check into a pass. Reconnects use independent counted operations. Classifying a success on each side of a loss and reconnect as a successful same-connection pair fails replay.

## Implementation verification

I reported one clock-boundary defect. The shared coordinator used to replace an already-recorded authentication or terminal transport reason during the final wall-clock reserve. That could lose the original cause and make a truthful archive fail its own replay. The corrected supervisor checks for an existing stop reason. An independent regression uses a real spawned dummy worker and advances the supervisor's synthetic clock into its final five seconds after a terminal authentication result. Its receipt preserves the authentication stop and grants zero new source operations.

The independent test file covers original local incident evidence, exact scope, budget/deadline preservation, combined attempt cap, connection-bound success evidence, refusal of post-authentication work and the wall-clock cause race. All ten independent cases passed, including the archive-bound test on this machine. Together with eleven author recovery checks the run returned 21 passes. The local archive-bound test skips on clean checkouts without the private archived receipt. The normal source runner selects the recovery verifier by collection mode, binds the original recovery ancestor, adds the first gap-repair directory to permitted source roots, and retains the original 2,539-partition denominator.

| Reviewed file | SHA-256 |
|---|---|
| reports/m12_gap_repair/TRANSPORT_RECOVERY_REGISTRATION.json | `ccfab5a0cd60c8566641ff94d3fd97b1aa9ecfa99d5114bd35b9fbc4dd9a0971` |
| scripts/m12_gap_resume.py | `a7f82ed334c738b2edc295653395a89d4706fa390855d06b61e686b051bb1ae9` |
| scripts/m12_continue_collect.py | `c68dafa5591a8601c5a21b6c8fb28afe61a9fab7d7641904436033b818b15881` |
| scripts/m12_continue_run.py | `2cae2489fbd1063bd3ac32736e6c24b9b177b9ad44f7333b01027b3b2bab31be` |
| review_code/m12/test_gap_resume_independent.py | `bb05d18a3f13b04b31fe651dd944c8ef4d911331aed89c1626c270417703a38c` |

Observable implementation review on 2 December 2026 ran from 2026-12-02T05:34:59+00:00 to 2026-12-02T05:38:30.054196+00:00 (211.1 seconds through report generation). The earlier read-only incident triage was recorded separately, 05:31:45-05:32:10 UTC, 25 seconds.
