# M12 gap repair independent review before acquisition

Reviewed 2 December 2026 by a non-author AI reviewer. Evidence was read locally from the frozen M12 code, SDK 0.9.4 source, old receipts, decoded responses, coverage tables and proposed date plan. The reviewer made zero source requests and did not access market observations after 2024.

## Authentication incident

I matched all 222 reported 10001001 dates against their hashed old attempt files and hashed decoded SDK responses. Each attempt has zero usable rows. Worker 2 accounts for 71, worker 3 for 151. The recovery ledger places the first failed send at 20:40:35.650455 UTC on 1 December, after worker 1's anonymous logout completed at 20:40:31.971480. Worker 0 had logged out at 20:17:19.639434. Subsequent sends 2661-2664 on the other workers returned ordinary market payloads. The last affected date in dispatch order was 2024-11-25. The condition established by these observations is a server response saying the user was not logged in.

Each spawned SDK worker had its own client-side socket. The SDK logout body names the same anonymous user on all workers, while server-side session mapping, expiry and routing are unknown. One logout invalidating peers, a server-side session expiry or another change of server state remain hypotheses. A test using one process removes this collector's own overlapping logout exposure and cannot establish which cause occurred.

The old collector treated the code as an ordinary failed query. It could rapidly dispatch the next date without triggering the consecutive transport-error counter. The later global authentication guard was added after sealing the capture. Its new behavior must never be retroactively applied to the 222 old failures.

## Fixed scope and test order

I independently grouped the 2,539 original partitions by terminal status. 2,279 succeeded. The isolated daily partition 2017-01-26 already has three attempts. The remaining 259 partition IDs match the proposed plan one for one, with 258 daily partitions and the 2021-06-30 historical membership query. Six daily IDs are outside the union of the validation months' primary windows, on 2016-08-25, 2018-10-19, 2020-02-06, 2020-05-15, 2020-09-29 and 2021-02-19. The sole membership gap affects development June 2021. It tests a second, paged endpoint.

For 36 validation anchors the union of missing F10, amount20, label and anchor source dates contains 252 days (74 in 2022, two in 2023, 176 in 2024). The individual date sets overlap. For the 35 within-period labels the union falls to 251. The extra day, 2024-12-02, appears only in December 2024's F10 and descriptive trend/risk dependency columns. Its forward label stays censored. No availability count promises pair-level eligibility, endpoint tradability or a nonzero Spearman denominator.

Sorted validation gap dates yield 2022-03-16, 2024-06-27 and 2024-12-30 at the first, upper-middle and last positions. This preflight uses only existing missing dates, counts successful captures once and permits continuation on the same socket. Date selection uses calendar and coverage, without IC, direction, securities or returns. Three full-market successes establish that this session could serve those dates during the probe. Continuous duration and future capacity remain untested at that point.

Recommend requiring all three daily partitions to validate on one uninterrupted anonymous connection before bulk work, with immediate stop on authentication loss. A pre-specified date-specific business rejection for the development-only membership query can be recorded as a local gap without blocking validation dates. Ambiguous pagination, no decoded response, a broken socket or rejected date/schema must never be passed off as a healthy membership test. Running the three daily probes first makes the distinction clearest. If the chosen design stops on every probe failure, record the consequent limitation on validation coverage. Use just one source owner throughout, local socket close on early stop, and allow a counted logout at normal completion. Treat any reconnect as a new session; never certify the initial probes across separate logins.

Before live collection, synthetic checks should cover multiple pages with late authentication/connection loss, a first or third daily probe failure with zero bulk sends, normal probe success continuing on the same socket, membership-only rejection, no repeat of the pilot IDs and absolute attempt/clock bounds before each connect/send. Preserve raw responses and keep partial pages excluded. Verify fixed-plan equality, the 2017 exclusion, zero 2025+ fetches and immutability of inherited records.

## Budget and provenance

The original M12 BaoStock allowance is exhausted at 3,192 of 3,192. There are two unused M12 overall equivalents (3,198 of 3,200), 1,693,289,296 decoded bytes and 0.126765 hours left against the original reserved-time basis. The original global ceiling has 712 equivalents, 7,017,850,123 charged decoded bytes and 5.275542 hours left. These numbers retain the published upper bound including delivery reserve. The old M12 ceiling cannot fund a fresh login-and-repair run.

The proposed separately named 512 equivalents, 768 MiB and four aggregate agent hours would place combined ceilings at 3,896 of 4,096 equivalents, 2,377,390,837 of 8,589,934,592 charged bytes and 22.724458 of 24 hours (including past reserve). Remaining global room after full use would be 200 equivalents, 6,212,543,755 bytes and 1.275542 hours. Registration must distinguish the new cumulative limits from the old stop. A 5,400-second source wall leaves 2.5 aggregate agent hours for concurrent or additional agent work only if the full wall is charged to just one agent and no other overlap is omitted.

On comparable successful prior queries the full-market daily response generally needed one send. Neighboring 2021 month-end lists used three paged sends. With 258 daily partitions, one list, one connect, login and logout, a clean single uninterrupted pass is about 264 equivalents. Using per-year medians of historical successful decoded sizes gives about 225 MiB. These are estimates; retry, extra pages, timeouts and unarchived partial bytes remain possible. 512 equivalents or 768 MiB is a stop ceiling, not a target. Do not fill or reset exhausted counters. If a byte cap is checked only before send, one in-flight response may cross it; log actual size and stop immediately.

Keep the old WinError5, missing END 1965, 88 charged/unarchived bytes, unknown partial transfer bytes, 222 authentication failures and old non-success statuses. The new overlay may append immutable success or failure evidence per date. Keep the 2017-01-26 partition isolated without a fourth request. Record original and new receipts separately and leave 2024-12 forward labels censored. Freeze F10, period split, numerical thresholds, purging, NaN month positioning, bootstrap seed and uncertainty interpretation.

Reviewed initial plan file SHA-256 `b154f17f7eea50a819f08287b4a22dec09b1e02deecdd8a2db0d3c65e3bc4c04`. A subsequent order adjustment requires its own plan hash.

Observable review activity was 2026-12-02T05:16:49+00:00 through 2026-12-02T05:19:10.381133+00:00 (141.4 seconds through report generation).
