# Independent review: one bounded filesystem recovery

**Verdict: PASS_EXPLICIT_REGISTERED_RECOVERY_EXCEPTION.** Ordinary validation
of the original archive remains **FAIL**. The exception does not repair or
rewrite that archive and does not certify its missing response. Reviewer:
non-author AI agent `activation_review`, not human signoff. No provider call,
authentication, real signal/IC calculation or account run was performed.

Review checkout: `01a960152b3efa945bb840bc7c4ecc0c830b3325` plus the reviewed
worktree files below. The original archive is
`F:/QuantTrade/Quant-Research/data/raw_m12/continuation_v1`.

## Independently observed incident

Direct ledger parsing found **1,888 START and 1,887 END records**, contiguous
START IDs 78–1965, no duplicate IDs and no unmatched END. The sole unmatched
START is **1965**, worker 0, `send_msg`, anonymous `reconnect_login`.
`decoded_responses/001965.txt` does not exist. It cannot be called a verified
successful response or reconstructed from its expected format.

The cumulative budget retains **1,965 requests** (131 connect, 1,834 send).
Known archived END bytes plus the prior sample are **823,889,641 bytes**;
the receipt charged **823,889,729 bytes**. The **88-byte difference remains
charged but unarchived**, not refunded or labelled as verified raw data.
Three END records (1961/1962/1963) retain `ERROR_UNKNOWN` and null response
sizes. Four interrupted market tasks are a different count; neither count
is converted to normal failures, success or zero-byte observations.

Observed hashes:

| Evidence | SHA256 |
|---|---|
| Original receipt | `b91a3364abad08d045b491b8fb9e4d1e0781767212d7b2e56f0f75adb74c5c03` |
| Original request ledger | `b9d7e88356544ac5528b9f8bc3bfcfdf6a28aeaab5cdd6d7347f503cbd208f05` |
| Original artifact index | `e4ac38fdbf85efdacfb6ece703612047dc6ed151769d4d537ea5e2b1627d20cd` |
| Recovery registration | `ea3da3c534c9a226390dcddd44f7c84c126e049487050e130d3482c12aa74b47` |

The failed operation was the observed WinError 5 atomic receipt replacement.
A competing reader lock is plausible but its actual owner/cause was not
established. The finite retry fix does not turn that hypothesis into fact.

## Actual offline acceptance and negative checks

`verify_archive(original_receipt)` independently returned the expected
incomplete-ledger rejection. `verify_recoverable_archive(original_receipt,
TRANSPORT_RECOVERY_REGISTRATION.json)` passed its exact exception checks
and hashes for the retained decoded responses, query manifests, source
originals and projections. This is hash/integrity verification, not new
price research or an independent-vendor value validation.

Twelve separate in-memory negative changes to the actual incident metadata
were rejected: wrong 88-byte difference; wrong unmatched ID; a later
deadline; permission to retry failed tasks; permission to retry interrupted
tasks; new limits; wrong receipt hash; altered unknown-END identities;
a second missing END; a market query substituted for the unmatched login;
lowered request usage; and a changed ancestor byte baseline. No original
file was modified; its receipt hash remained unchanged.

The final independent synthetic tests cover temporary and persistent local
replace locks, preservation of the old receipt on exhausted retries,
selection of only NOT_ATTEMPTED tasks, the absolute deadline including
per-request refusal, and rejection of another parent directory with the
same output basename. **5 passed in 0.12 seconds, 0 skipped**:

```powershell
& 'F:\QuantTrade\Quant-Research\.venv\Scripts\python.exe' -m pytest -q review_code/m12/test_recovery_independent.py
```

The reviewer identified the alternate-parent-directory loophole before
launch; it is fixed. The only permitted recovery location is the unique
`continuation_recovery_v1` sibling of the failed archive, created with
overwrite/reuse forbidden. No pre-fix failing execution is fabricated.

## Authorized continuation boundary

Exactly **1,199 existing NOT_ATTEMPTED queries** remain, in original shard
sizes **202 / 289 / 330 / 378**. Original successes, failures, interruptions
and isolated exhausted dates are excluded from this schedule. All prior
consumption and unknown-response flags carry forward. The 88-byte debit
and actually archived known bytes remain separate, including during updates.

The absolute deadline stays **2026-12-01 21:10:46.203642 UTC**; a new process
does not receive another four hours. The source caps remain **3,192 calls
and 3 GiB of charged decoded responses**, without claiming a bound on
unobserved partial network traffic. Unknown historical response sizes remain
unknown. A new anomaly outside the precise registered exception must reject;
it is not covered by a general one-missing-record tolerance.

Final reviewed collector SHA256:
`db5561ffa9681847d89e7c8602675e32d20be108e6c98d61077fb3578fb8abb5`.
Independent test SHA256:
`72d1ad39509bbfc1436163779343757ec01e8261cb24ee4b442f680e1140fc01`.
The final path/deadline/accounting changes were source-reviewed and tested;
the completed real archive hash audit was not repeated merely for those
non-source-scope changes. Final recovery receipts and research outputs still
require their later actual verification.

Observed active review interval: **2026-12-01 19:26:49–19:36:43 UTC**,
**9 minutes 54 seconds**, including local hash-reading waits. This is agent
session time, not human work time. The reviewer releases the active session
after this finite report; no background source request is running here.
