"""Synthetic coordinator/process tests. No SDK import or source network access."""
import copy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("m12_continue_collect", ROOT / "scripts/m12_continue_collect.py")
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)


def config():
    return json.loads((ROOT / "configs/m12_continuation.json").read_text(encoding="utf-8"))


@pytest.fixture
def receipt(tmp_path):
    folder = tmp_path / "source"
    folder.mkdir()
    (folder / "queries").mkdir()
    used = {"source_attempts": 77, "saved_response_bytes": 6435928, "connect": 16, "send_msg": 61}
    state = {"status": "REGISTERED", "stage": "full", "used": used, "session_start_used": copy.deepcopy(used),
             "limits": {"source_attempts": 3192, "saved_response_bytes": 3 * 1024 ** 3},
             "prior_global_used": {"source_attempts": 186, "saved_response_bytes": 44148293},
             "sdk_source_sha256": "synthetic", "transport_failure_streak": 0}
    result = m.Coordinator(folder, state)
    result.save()
    return result


def test_frozen_config_source_date_and_schedule_guards():
    frozen_bytes = (ROOT / "configs/m12_market.json").read_bytes()
    frozen = json.loads(frozen_bytes)
    current = config()
    m.validate_continuation(current, frozen, m.base.digest(frozen_bytes), current["prior_receipt_sha256"])
    for field, value in [("end", "2025-01-01"), ("max_workers", 5), ("schedule", "RETURNS"),
                         ("exclude_query_ids", []), ("wall_seconds", 999999), ("trend_window", 100)]:
        changed = copy.deepcopy(current)
        changed[field] = value
        with pytest.raises(ValueError):
            m.validate_continuation(changed, frozen, m.base.digest(frozen_bytes), current["prior_receipt_sha256"])


def test_fixed_calendar_shards_reuse_success_and_keep_retired_failure():
    current = config()
    frozen = json.loads((ROOT / "configs/m12_market.json").read_bytes())
    days, _ = m.base.load_calendar(ROOT / frozen["calendar"], frozen["calendar_sha256"])
    plan = m.base.query_plan(frozen, days, "full")
    records = {"daily_2017-01-26": {"status": "FAILED"}, "daily_2015-01-05": {"status": "SUCCESS"},
               "daily_2015-01-06": {"status": "NOT_ATTEMPTED"}}
    slots = m.shard_plan(plan, records, current)
    flattened = [m.base.query_id(q) for shard in slots for q in shard]
    assert len(flattened) == len(set(flattened)) == 2537
    assert "daily_2017-01-26" not in flattened and "daily_2015-01-05" not in flattened
    assert "daily_2015-01-06" in flattened
    for slot in slots:
        kinds = [q["kind"] for q in slot]
        assert kinds == sorted(kinds, key=lambda k: 0 if k == "universe" else 1)
        dates = [q["date"] for q in slot if q["kind"] == "daily"]
        assert dates == sorted(dates) and max(dates) <= "2024-12-31"
    current["max_queries"] = 5
    assert list(map(len, m.shard_plan(plan, records, current))) == [2, 1, 1, 1]


def test_atomic_before_grant_and_concurrent_out_of_order_completion(receipt):
    ids = []
    for worker in range(4):
        ids.append(receipt.before_worker(worker, "send_msg", {"kind": "login"}))
        persisted = json.loads(receipt.path.read_bytes())
        events = [json.loads(line) for line in receipt.ledger.read_bytes().splitlines()]
        assert persisted["used"]["source_attempts"] == events[-1]["id"] == 78 + worker
    for worker in (3, 0, 2, 1):
        receipt.complete_worker(worker, ids[worker], "fixture")
    assert receipt.state["used"]["source_attempts"] == 81
    assert receipt.state["used"]["saved_response_bytes"] == 6435928 + 4 * 7
    with pytest.raises(ValueError, match="Duplicate"):
        receipt.complete_worker(0, ids[0], "fixture")
    assert receipt.state["used"]["saved_response_bytes"] == 6435928 + 4 * 7


def test_cap_is_shared_not_four_independent_budgets(receipt):
    receipt.state["used"]["source_attempts"] = 3191
    receipt.before_worker(0, "connect", {"kind": "login"})
    for worker in (1, 2, 3):
        with pytest.raises(m.base.BudgetStop):
            receipt.before_worker(worker, "send_msg", {"kind": "login"})
    assert receipt.state["used"]["source_attempts"] == 3192


def test_inflight_byte_overage_preserves_every_actual_body(receipt):
    receipt.state["limits"]["saved_response_bytes"] = 6435928 + 2
    ids = [receipt.before_worker(worker, "send_msg", {"kind": "login"}) for worker in range(4)]
    for worker, request_id in enumerate(ids):
        receipt.complete_worker(worker, request_id, "four")
    assert receipt.state["used"]["saved_response_bytes"] == 6435928 + 16
    assert len(list((receipt.output / "decoded_responses").glob("*.txt"))) == 4
    with pytest.raises(m.base.BudgetStop):
        receipt.before_worker(0, "send_msg", {"kind": "logout"})


def test_interrupted_request_stays_consumed_and_unknown_is_not_zero(receipt):
    request_id = receipt.before_worker(0, "send_msg", {"kind": "login"})
    receipt.complete_worker(0, request_id, error="WORKER_INTERRUPTED", unknown=True)
    event = json.loads(receipt.ledger.read_bytes().splitlines()[-1])
    assert event["status"] == "ERROR_UNKNOWN" and event["response_bytes"] is None
    assert receipt.state["used"]["source_attempts"] == 78
    assert receipt.state["used"]["saved_response_bytes"] == 6435928
    assert receipt.state["incomplete_response_bytes_unknown"] is True


def test_pipe_counts_each_page_and_connect_in_local_query_deltas():
    answers = iter([{"ok": True, "id": 78}, {"ok": True}, {"ok": True, "id": 79}, {"ok": True}])
    sent = []
    pipe = SimpleNamespace(send=sent.append, poll=lambda timeout: True, recv=lambda: next(answers))
    remote = m.PipeReceipt(pipe, "sdk")
    remote.wrap(lambda: None, "connect", minimum_interval=0)()
    remote.wrap(lambda: "page", "send_msg", minimum_interval=0)()
    assert remote.state["used"] == {"source_attempts": 2, "saved_response_bytes": 0, "connect": 1, "send_msg": 1}
    assert [x["type"] for x in sent] == ["BEFORE", "END", "BEFORE", "END"]


def test_failed_query_only_gets_one_retry_and_global_failure_stop(receipt):
    records = {}
    for number in range(10):
        query = {"kind": "daily", "date": f"2020-01-{number + 1:02d}"}
        key = m.base.query_id(query)
        records[key] = {"query": query, "status": "STARTED", "attempt": 1, "attempts": []}
        payload = {"query": query, "attempt": 1, "status": "FAILED", "retryable": True, "row_count": 0,
                   "ended_at": m.base.now(), "source_send_msg_calls": 1, "query_attempt_consumed": True, "fields": [], "rows": []}
        assert m.save_result(receipt, records, payload) is True
    assert receipt.state["stop_reason"] == "TEN_CONSECUTIVE_TRANSPORT_FAILURES"
    records[key].update(status="STARTED", attempt=2)
    payload["attempt"] = 2
    assert m.save_result(receipt, records, payload) is False


def test_single_worker_cannot_have_two_source_requests(receipt):
    receipt.before_worker(0, "connect", {"kind": "login"})
    with pytest.raises(ValueError, match="two source calls"):
        receipt.before_worker(0, "send_msg", {"kind": "login"})
    assert receipt.state["used"]["source_attempts"] == 78


def fake_process_worker(pipe, worker_id, sdk_path, output, expected_sdk_hash):
    """A spawned process exercising real pipes/accounting, with no SDK or sockets."""
    remote = m.PipeReceipt(pipe, expected_sdk_hash)
    remote.context = {"kind": "login"}
    remote.wrap(lambda: None, "connect", minimum_interval=0)()
    remote.wrap(lambda: "synthetic login", "send_msg", minimum_interval=0)()
    pipe.send({"type": "READY", "sdk_source_sha256": expected_sdk_hash, "sdk_identity": {"synthetic": True}})
    while True:
        command = pipe.recv()
        if command["type"] == "STOP":
            break
        query, attempt = command["query"], command["attempt"]
        remote.context = dict(query, attempt=attempt)
        remote.wrap(lambda: "synthetic page", "send_msg", minimum_interval=0)()
        if query["kind"] == "universe":
            fields, rows = ["code", "tradeStatus", "code_name"], [["sh.600001", "1", "SYNTHETIC"]]
        else:
            fields = m.base.PRICE_FIELDS
            values = {"date": query["date"], "code": "sh.600001", "open": "10", "high": "11", "low": "9",
                      "close": "10", "preclose": "10", "volume": "100", "amount": "1000", "adjustflag": "3",
                      "tradestatus": "1", "pctChg": "0", "isST": "0"}
            rows = [[values[f] for f in fields]]
        pipe.send({"type": "RESULT", "payload": {"query": query, "attempt": attempt, "status": "SUCCESS",
                   "retryable": False, "row_count": 1, "ended_at": m.base.now(), "fields": fields, "rows": rows,
                   "response_day": query["date"], "source_send_msg_calls": 1, "query_attempt_consumed": True}})
    remote.context = {"kind": "logout"}
    remote.wrap(lambda: "synthetic logout", "send_msg", minimum_interval=0)()
    pipe.send({"type": "DONE"})
    pipe.close()


def test_four_spawned_workers_share_accounting_and_global_universe_barrier(receipt):
    slots = [[{"kind": "universe", "date": f"2020-01-{slot + 1:02d}"},
              {"kind": "daily", "date": f"2020-02-{slot + 1:02d}"}] for slot in range(4)]
    plan = [query for jobs in slots for query in jobs]
    # Include an unscheduled date so the terminal archive must enumerate NOT_ATTEMPTED.
    plan.append({"kind": "daily", "date": "2020-03-01"})
    state = m.run({"wall_seconds": 30}, receipt, slots, {}, plan, None, worker_target=fake_process_worker)
    assert state["status"] == "PARTIAL_SOURCE"
    assert state["query_status_counts"] == {"SUCCESS": 8, "NOT_ATTEMPTED": 1}
    assert state["used"]["source_attempts"] == 77 + 4 * 5
    events = [json.loads(line) for line in receipt.ledger.read_bytes().splitlines()]
    universe_end_ids = [e["id"] for e in events if e["event"] == "END" and e["query"]["kind"] == "universe"]
    daily_start_ids = [e["id"] for e in events if e["event"] == "START" and e["query"]["kind"] == "daily"]
    assert max(universe_end_ids) < min(daily_start_ids)
    manifests = m.base.query_records(receipt.output)
    assert len(manifests) == 9 and manifests["daily_2020-03-01"]["status"] == "NOT_ATTEMPTED"
    assert not state.get("inflight")


def test_runtime_wall_limit_cannot_expand(receipt):
    with pytest.raises(ValueError, match="shorten"):
        m.run({"wall_seconds": 14400}, receipt, [], {}, [], None, wall_seconds=14401)


def test_archive_verifies_all_2539_manifests_and_preserves_unknown_bytes(receipt):
    frozen_bytes = (ROOT / "configs/m12_market.json").read_bytes()
    frozen = json.loads(frozen_bytes)
    days, _ = m.base.load_calendar(ROOT / frozen["calendar"], frozen["calendar_sha256"])
    plan = m.base.query_plan(frozen, days, "full")
    parent = receipt.output.parent / "ancestor.json"
    parent_bytes = m.base.encoded({"used": receipt.state["session_start_used"]})
    parent.write_bytes(parent_bytes)
    (receipt.output / "PRIOR_RECEIPT.json").write_bytes(parent_bytes)
    receipt.state["prior_receipt"] = {"path": str(parent), "archived_copy": "PRIOR_RECEIPT.json",
                                       "sha256": m.base.digest(parent_bytes)}
    for name, key, data in [("CONFIG.json", "config_sha256", frozen_bytes),
                             ("CONTINUATION_CONFIG.json", "continuation_config_sha256", m.base.encoded(config())),
                             ("QUERY_PLAN.json", "query_plan_sha256", m.base.encoded(plan)),
                             ("SHARD_PLAN.json", "shard_plan_sha256", m.base.encoded([[], [], [], []]))]:
        (receipt.output / name).write_bytes(data)
        receipt.state[key] = m.base.digest(data)
    request_id = receipt.before_worker(0, "send_msg", {"kind": "login"})
    receipt.complete_worker(0, request_id, error="WORKER_INTERRUPTED", unknown=True)
    m.run({"wall_seconds": 30}, receipt, [[], [], [], []], {}, plan, None)
    checked = m.verify_archive(receipt.path)
    assert len(checked["queries"]) == 2539
    assert checked["known_saved_bytes_verified"] is True
    assert checked["unknown_incomplete_bytes"] is True
    assert checked["state"]["used"]["source_attempts"] == 78
    coverage = json.loads((receipt.output / "COVERAGE.json").read_bytes())
    coverage.pop(next(iter(coverage)))
    data = m.base.encoded(coverage)
    (receipt.output / "COVERAGE.json").write_bytes(data)
    receipt.state["coverage_sha256"] = m.base.digest(data)
    receipt.save()
    with pytest.raises(ValueError, match="2539-query"):
        m.verify_archive(receipt.path)
