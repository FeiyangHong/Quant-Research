"""Exercise the bounded transport recovery offline with synthetic source results."""
import copy
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import m12_gap_collect as gap
import m12_gap_resume as resume


def daily(day):
    return {"kind": "daily", "date": day}


def inherited(key, status="FAILED", count=1):
    return {"query": {"kind": key.split("_")[0], "date": key.split("_")[1]}, "status": status,
            "attempts": [{"attempt": n, "session_id": gap.SESSION, "query_attempt_consumed": True,
                          "status": status, "retryable": status == "FAILED"}
                         for n in range(1, count + 1)]}


@pytest.fixture
def incident_records():
    gaps = json.loads(gap.read_bound(ROOT / gap.PLAN_PATH, gap.PLAN_SHA))
    records = {gap.base.query_id(q): dict(query=q, status="NOT_ATTEMPTED", attempts=[]) for q in gaps}
    for q in gaps[:2]:
        key = gap.base.query_id(q)
        records[key] = inherited(key, "SUCCESS")
    records["daily_2024-06-27"] = inherited("daily_2024-06-27")
    return gaps, records


def test_fixed_257_date_remainder_preserves_the_source_incident(incident_records):
    gaps, records = incident_records
    old = copy.deepcopy(records)
    assert resume.resume_slots(gaps, records) == [gaps[2:], [], [], []]
    assert records == old
    assert [gap.base.query_id(q) for q in gaps[2:4]] == ["daily_2024-06-27", "daily_2024-12-30"]
    assert len(gaps[2:]) == 257


@pytest.mark.parametrize("outside", ["daily_2017-01-26", "daily_2025-01-02"])
def test_isolated_date_and_holdout_cannot_enter_dispatch(incident_records, outside):
    gaps, records = incident_records
    attempt = inherited(outside, count=0)
    unsafe = gaps[:-1] + [attempt["query"]]
    records[outside] = attempt
    with pytest.raises(ValueError):
        resume.resume_slots(unsafe, records)


@pytest.fixture
def supervisor(tmp_path):
    used = dict(source_attempts=3199, saved_response_bytes=1528977091, connect=150, send_msg=3049)
    state = dict(used=used.copy(), session_start_used=used, prior_global_used=gap.OTHER_USED.copy(),
                 original_gap_start_used=dict(gap.USED_BEFORE, connect=149, send_msg=3043),
                 limits=gap.LIMITS.copy(), charged_unarchived_response_bytes=88, transport_failure_streak=1,
                 original_probe_status="FAILED", previous_success_query_id=None, short_transport_capability=None)
    (tmp_path / "queries").mkdir()
    return resume.ResumeCoordinator(tmp_path, state), {}


def emit(supervisor, query, *, code="0", timeout=False, invalid=False, attempt=1, socket_error=True):
    receipt, records = supervisor
    key = gap.base.query_id(query)
    entry = records.setdefault(key, dict(query=query, attempts=[]))
    entry.update(status="STARTED", attempt=attempt, worker_id=0)
    message = receipt.before_worker(0, "send_msg", dict(query, attempt=attempt))
    metrics = {"last_error": {"type": "timeout", "message": "timed out"} if timeout and socket_error else None,
               "socket_payload_received_bytes": 131400 if timeout else 8, "wire_overhead_bytes": None}
    receipt.complete_worker(0, message, None if timeout else "response",
                            error="EMPTY_OR_INVALID_SDK_RESPONSE" if timeout else None, metrics=metrics)
    ok = code == "0" and not (timeout or invalid)
    fields = gap.base.PRICE_FIELDS if ok else []
    row = [query["date"], "sh.600001", "10", "10", "10", "10", "10", "1", "10", "3", "1", "0", "0"]
    payload = dict(query=query, attempt=attempt, fields=fields, rows=[row] if ok else [],
                   ended_at=gap.base.now(), status="SUCCESS" if ok else "RESPONSE_REJECTED" if invalid else "FAILED",
                   row_count=int(ok), source_send_msg_calls=1, query_attempt_consumed=True, response_day=query["date"],
                   retryable=timeout or code == "10002007")
    if timeout:
        payload.update(error_type="ReceiveFailure", error="SDK returned no decoded response; partial pagination is not success")
    elif invalid:
        payload.update(error_type="ValueError", error="wrong response day")
    else:
        payload["error_code"] = code
    return resume.save_result(receipt, records, payload)


def test_remaining_one_attempt_and_immutable_history(supervisor):
    receipt, records = supervisor
    key = "daily_2024-06-27"
    prior = inherited(key)
    records[key] = copy.deepcopy(prior)
    assert not emit(supervisor, prior["query"], timeout=True)
    assert not receipt.state.get("stop_reason")
    assert receipt.state["transport_failure_streak"] == 2
    assert records[key]["attempts"][:-1] == prior["attempts"]
    assert records[key]["attempts"][-1]["session_id"] == resume.SESSION
    assert receipt.state["used"]["source_attempts"] == 3200
    assert receipt.state["used"]["saved_response_bytes"] == 1528977091


def test_transport_diagnostic_requires_two_distinct_consecutive_successes(supervisor):
    receipt, _ = supervisor
    emit(supervisor, daily("2024-06-27"))
    assert not receipt.state["short_transport_capability"]
    assert emit(supervisor, daily("2024-12-30"), timeout=True)
    emit(supervisor, daily("2024-12-30"), attempt=2)
    assert not receipt.state["short_transport_capability"]
    emit(supervisor, daily("2022-03-17"))
    evidence = receipt.state["short_transport_capability"]
    assert evidence["status"] == "SHORT_TRANSPORT_CAPABILITY"
    assert evidence["query_ids"] == ["daily_2024-12-30", "daily_2022-03-17"]
    assert receipt.state["original_probe_status"] == "FAILED"


def test_empty_decoder_result_without_socket_evidence_stops(supervisor):
    receipt, _ = supervisor
    assert not emit(supervisor, daily("2024-06-27"), timeout=True, socket_error=False)
    assert receipt.state["stop_reason"]


def test_replay_checks_reconnect_and_evidence_on_the_replacement_socket(supervisor, monkeypatch):
    monkeypatch.setattr(gap.base, "now", lambda: "2026-12-02T05:35:00+00:00")
    receipt, records = supervisor
    jobs = [daily(day) for day in ("2024-06-27", "2024-12-30", "2022-03-17")]
    for q in jobs:
        key = gap.base.query_id(q)
        records[key] = inherited(key, count=int(q == jobs[0]))
    old_records = copy.deepcopy(records)
    prior = dict(used=receipt.state["used"].copy(), transport_failure_streak=1)

    def call(kind, observable):
        message = receipt.before_worker(0, observable, {"kind": kind})
        receipt.complete_worker(0, message, None if observable == "connect" else "OK")

    call("login", "connect")
    call("login", "send_msg")
    assert not emit(supervisor, jobs[0], timeout=True)
    call("reconnect_login", "connect")
    call("reconnect_login", "send_msg")
    emit(supervisor, jobs[1])
    emit(supervisor, jobs[2])
    call("logout", "send_msg")
    attempts = resume.terminal_attempts(receipt.output, old_records, records, jobs)
    resume.audit_traffic(receipt.output, receipt.state, prior, attempts)
    assert receipt.state["short_transport_capability"]["query_ids"] == ["daily_2024-12-30", "daily_2022-03-17"]
    assert receipt.state["combined_gap_used"]["source_attempts"] == 15
    events = [json.loads(line) for line in receipt.ledger.read_bytes().splitlines()]
    for event in events:
        if event["query"]["kind"] == "reconnect_login":
            event["query"]["kind"] = "login"
    receipt.ledger.write_bytes(b"".join(gap.base.encoded(e) + b"\n" for e in events))
    with pytest.raises(ValueError, match="reconnect"):
        resume.audit_traffic(receipt.output, receipt.state, prior, attempts)


def test_tenth_consecutive_transport_failure_counts_the_parent_failure(supervisor):
    receipt, _ = supervisor
    for n in range(1, 10):
        emit(supervisor, daily(f"2022-03-{n:02d}"), code="10002007")
        assert receipt.state["transport_failure_streak"] == n+1
        if n < 9:
            assert not receipt.state.get("stop_reason")
    assert receipt.state["stop_reason"] == "TEN_CONSECUTIVE_TRANSPORT_FAILURES"


@pytest.mark.parametrize("kwargs", [dict(code="10001001"), dict(code="10001006"), dict(invalid=True)])
def test_authentication_access_and_malformed_data_stop_all_future_grants(supervisor, kwargs):
    receipt, _ = supervisor
    assert not emit(supervisor, daily("2024-06-27"), **kwargs)
    assert receipt.state["stop_reason"]
    used = receipt.state["used"].copy()
    with pytest.raises(gap.base.BudgetStop):
        receipt.before_worker(0, "connect", {"kind": "reconnect_login"})
    assert receipt.state["used"] == used
