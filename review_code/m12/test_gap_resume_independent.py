"""Independent checks of the original transport stop and the finite recovery."""
import copy
import hashlib
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import m12_gap_resume as resume

PARENT = ROOT.parent / "Quant-Research/data/raw_m12/gap_repair_v1"
PARENT_SHA = "561de5d707ede57692177ea1c17896d3c3d21f0bcacf95085b19795e29a0052d"
OLD_SESSION = "M12_GAP_REPAIR_V1"
DEADLINE = "2026-12-02T06:58:08.442336+00:00"


def read(path):
    return json.loads(path.read_bytes())


def key(query):
    return query["kind"] + "_" + query["date"]


@pytest.mark.archived_source
def test_real_sealed_incident_and_dispatch_remainder():
    receipt = PARENT / "SOURCE_RECEIPT.json"
    if not receipt.is_file():
        pytest.skip("The sealed local incident archive is unavailable on this checkout")
    assert hashlib.sha256(receipt.read_bytes()).hexdigest() == PARENT_SHA
    state = read(receipt)
    assert state["stop_reason"] == "FIXED_STABILITY_CHECK_FAILED"
    assert state["stop_query_id"] == "daily_2024-06-27" and state["transport_failure_streak"] == 1
    assert state["absolute_deadline"] == DEADLINE
    assert state["used"] == dict(source_attempts=3199, connect=150, send_msg=3049, saved_response_bytes=1528977091)
    ledger = [json.loads(l) for l in (PARENT / "REQUESTS.jsonl").read_bytes().splitlines()]
    last = [e for e in ledger if e["event"] == "END"][-1]
    assert last["id"] == 3199 and last["query"]["date"] == "2024-06-27"
    assert last["response_bytes"] == 0 and last["socket_receive"]["socket_payload_received_bytes"] == 131400
    assert last["socket_receive"]["last_error"]["type"] == "timeout"
    original = read(ROOT / "reports/m12_gap_repair/QUERY_PLAN.json")
    records = {key(q): read(PARENT / "queries" / (key(q)+".json")) for q in original}
    succeeded = {k for k, r in records.items() if r["status"] == "SUCCESS"}
    assert succeeded == {"universe_2021-06-30", "daily_2022-03-16"}
    attempts = {k: sum(a.get("session_id") == OLD_SESSION and a["query_attempt_consumed"]
                       for a in r.get("attempts", [])) for k, r in records.items()}
    residual = [q for q in original if key(q) not in succeeded]
    assert [key(q) for q in residual[:2]] == ["daily_2024-06-27", "daily_2024-12-30"]
    assert {k for k, n in attempts.items() if n and k not in succeeded} == {"daily_2024-06-27"}
    assert sum(2-attempts[key(q)] for q in residual) == 513
    original_records = copy.deepcopy(records)
    assert resume.resume_slots(original, records) == [residual, [], [], []]
    assert len(residual) == 257 and records == original_records


@pytest.mark.parametrize("resource", ["deadline", "requests", "bytes"])
def test_inherited_boundaries_prevent_reconnect_from_spending_again(tmp_path, resource):
    registration = read(ROOT / "reports/m12_gap_repair/TRANSPORT_RECOVERY_REGISTRATION.json")
    assert registration["absolute_deadline"] == DEADLINE
    assert registration["prior_session_used"] == dict(source_attempts=7, connect=1, send_msg=6, saved_response_bytes=1040915)
    assert registration["original_three_probe_status"] == "FAILED_PRESERVED"
    used = dict(source_attempts=3199, connect=150, send_msg=3049, saved_response_bytes=1528977091)
    limits = dict(source_attempts=3704, saved_response_bytes=2333242544)
    assert limits["source_attempts"] - used["source_attempts"] == 505
    assert limits["saved_response_bytes"] - used["saved_response_bytes"] == 804265453
    state = dict(used=used.copy(), limits=limits, transport_failure_streak=1, original_gap_start_used=dict(source_attempts=3192, connect=149, send_msg=3043, saved_response_bytes=1527936176))
    if resource == "deadline":
        state["absolute_deadline"] = "2000-01-01T00:00:00+00:00"
    else:
        counter = "source_attempts" if resource == "requests" else "saved_response_bytes"
        state["used"][counter] = limits[counter]
    before = state["used"].copy()
    receipt = resume.ResumeCoordinator(tmp_path, state)
    with pytest.raises(resume.gap.base.BudgetStop):
        receipt.before_worker(0, "connect", {"kind": "reconnect_login"})
    assert state["used"] == before


def test_resume_cannot_admit_a_third_new_attempt_without_touching_ledger(tmp_path):
    query = {"kind": "daily", "date": "2024-06-27"}
    parent = {"session_id": OLD_SESSION, "attempt": 1, "status": "FAILED", "query_attempt_consumed": True}
    first_retry = dict(parent, session_id="M12_GAP_REPAIR_RESUME_V1", combined_gap_attempt=2)
    rows = {key(query): {"query": query, "attempts": [parent, first_retry]}}
    original = copy.deepcopy(rows)
    supervisor = resume.ResumeCoordinator(tmp_path, {"used": {}})
    with pytest.raises(ValueError):
        resume.save_result(supervisor, rows, {"query": query})
    assert rows == original and not (tmp_path / "REQUESTS.jsonl").exists()


@pytest.mark.parametrize("fault", ["none", "cross_connection_claim", "data_after_auth", "clock_extension"])
def test_audit_requires_same_connection_and_stops_on_auth(tmp_path, fault):
    days = ["2024-06-27", "2024-12-30", "2022-03-17"]
    results, events = [], []
    def operation(kind, query, timeout=False):
        n = len(events) // 2 + 3200
        when = DEADLINE if fault == "clock_extension" and n == 3203 else "2026-12-02T05:40:00+00:00"
        info = dict(id=n, worker_id=0, observable=kind, query=query, started_at=when)
        events.extend([dict(info, event="START", response_bytes=0),
                       dict(info, event="END", response_bytes=0, status="ERROR" if timeout else "RETURNED",
                            socket_receive={"last_error": {"type": "timeout"}} if timeout else None)])
    operation("connect", {"kind": "login"})
    operation("send_msg", {"kind": "login"})
    for i, day in enumerate(days):
        q = {"kind": "daily", "date": day}
        failure = i == 1
        timeout = failure and fault != "data_after_auth"
        p = dict(status="FAILED" if failure else "SUCCESS", error_code="10001001" if failure and not timeout else "",
                 error_type="ReceiveFailure" if timeout else None, verified_transport_failure=timeout,
                 source_send_msg_calls=1, retryable=timeout, ended_at="2026-12-02T05:40:00+00:00")
        operation("send_msg", dict(q, attempt=1), timeout)
        results.append((q, 1, p))
        if timeout:
            operation("connect", {"kind": "reconnect_login"})
            operation("send_msg", {"kind": "reconnect_login"})
    (tmp_path / "REQUESTS.jsonl").write_text("".join(json.dumps(e)+"\n" for e in events))
    prior = {"used": {"saved_response_bytes": 1528977091}, "transport_failure_streak": 1}
    state = {"used": prior["used"].copy(), "transport_failure_streak": 0, "short_transport_capability": None,
             "previous_success_query_id": "daily_2022-03-17"}
    if fault == "cross_connection_claim":
        state["short_transport_capability"] = dict(status="SHORT_TRANSPORT_CAPABILITY",
                                                   query_ids=["daily_2024-06-27", "daily_2022-03-17"])
    if fault == "data_after_auth":
        state.update(stop_reason="SOURCE_AUTHENTICATION_LOST", stop_query_id="daily_2024-12-30")
    if fault == "none":
        resume.audit_traffic(tmp_path, state, prior, results)
    else:
        with pytest.raises(ValueError):
            resume.audit_traffic(tmp_path, state, prior, results)


def synthetic_worker(pipe, slot, sdk_path, output, sdk_hash):
    pipe.send(dict(type="READY", sdk_source_sha256=sdk_hash, sdk_identity={"synthetic": True}))
    command = pipe.recv()
    pipe.send(dict(type="RESULT", payload=dict(query=command["query"], attempt=command["attempt"])))
    assert pipe.recv()["type"] == "STOP"
    pipe.send(dict(type="DONE"))
    pipe.close()


def test_terminal_auth_reason_survives_source_wall_reserve(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import time

    elapsed = [0]
    monkeypatch.setattr(resume.previous, "time",
                        SimpleNamespace(monotonic=lambda: elapsed[0], sleep=time.sleep))
    state = dict(used={"source_attempts": 3199, "saved_response_bytes": 1528977091},
                 session_start_used={"source_attempts": 3199, "saved_response_bytes": 1528977091},
                 sdk_source_sha256="invented-sdk")
    supervisor = resume.previous.Coordinator(tmp_path, state)
    (tmp_path / "queries").mkdir()
    query = {"kind": "daily", "date": "2024-06-27"}
    def record_auth(ledger, records, payload):
        # Demand a final coordinator poll after the observed error, while inside its time reserve.
        records[key(query)]["status"] = "FAILED"
        ledger.state["stop_reason"] = "SOURCE_AUTHENTICATION_LOST"
        ledger.state["stop_query_id"] = key(query)
        elapsed[0] = 95
        return False
    actual = resume.previous.run({"wall_seconds": 100}, supervisor, [[query], [], [], []], {}, [query],
                                 None, worker_target=synthetic_worker, result_handler=record_auth)
    assert actual["stop_reason"] == "SOURCE_AUTHENTICATION_LOST"
    assert actual["stop_query_id"] == key(query)
    assert actual["used"] == {"source_attempts": 3199, "saved_response_bytes": 1528977091}
