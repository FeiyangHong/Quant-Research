"""Synthetic SDK-worker and immutable-parent checks. No network or SDK import."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import m12_gap_collect as g


def query(key):
    kind, day = key.split("_")
    return {"kind": kind, "date": day}


def payload(q, n, code="0"):
    if q["kind"] == "daily":
        fields = g.base.PRICE_FIELDS
        row = [q["date"], "sh.600001", "10", "10", "10", "10", "10", "1", "10", "3", "1", "0", "0"]
    else:
        fields, row = ["code", "tradeStatus", "code_name"], ["sh.600001", "1", "FIXTURE"]
    failed = code != "0"
    return {"query": q, "attempt": n, "status": "FAILED" if failed else "SUCCESS",
            "retryable": code == "10002007", "ended_at": g.base.now(), "row_count": 0 if failed else 1,
            "source_send_msg_calls": 1, "query_attempt_consumed": True, "error_code": code,
            "fields": [] if failed else fields, "rows": [] if failed else [row], "response_day": q["date"]}


def fake_worker(pipe, slot, scenario, output, sdk_hash):
    receipt = g.previous.PipeReceipt(pipe, sdk_hash)
    receipt.context = {"kind": "login"}
    receipt.wrap(lambda: None, "connect", minimum_interval=0)()
    receipt.wrap(lambda: "login", "send_msg", minimum_interval=0)()
    pipe.send({"type": "READY", "sdk_source_sha256": sdk_hash, "sdk_identity": {"synthetic": True}})
    reconnect = False
    while True:
        job = pipe.recv()
        if job["type"] == "STOP":
            break
        q, n = job["query"], job["attempt"]
        key = g.base.query_id(q)
        if reconnect:
            receipt.context = {"kind": "reconnect_login"}
            receipt.wrap(lambda: None, "connect", minimum_interval=0)()
            receipt.wrap(lambda: "login", "send_msg", minimum_interval=0)()
        receipt.context = dict(q, attempt=n)
        receipt.wrap(lambda: "data", "send_msg", minimum_interval=0)()
        code = "0"
        if scenario == "auth" and key == g.MEMBERSHIP:
            code = "10001001"
        if scenario == "unstable" and key == g.STABILITY[1]:
            code = "10002007"
        if scenario == "membership_network" and key == g.MEMBERSHIP:
            code = "10002007"
        if scenario == "finish" and key == g.MEMBERSHIP:
            code = "10004013"
        if scenario == "finish" and key == "daily_2022-03-17" and n == 1:
            code = "10002007"
        result = payload(q, n, code)
        reconnect = result["retryable"]
        pipe.send({"type": "RESULT", "payload": result})
    receipt.context = {"kind": "logout"}
    try:
        receipt.wrap(lambda: "logout", "send_msg", minimum_interval=0)()
    except g.base.BudgetStop:
        pass
    pipe.send({"type": "DONE"})
    pipe.close()


@pytest.mark.parametrize("scenario,completed,reason,extra", [
    ("auth", 1, "SOURCE_AUTHENTICATION_LOST", 0),
    ("unstable", 3, "FIXED_STABILITY_CHECK_FAILED", 0),
    ("membership_network", 1, "INITIAL_MEMBERSHIP_SOURCE_FAILURE", 0),
    ("finish", 5, None, 4),  # retry, counted reconnect + login, terminal logout
])
def test_date_results_stops_and_single_session_accounting(tmp_path, scenario, completed, reason, extra):
    prior = {"used": dict(g.USED_BEFORE, connect=149, send_msg=3043), "reconciliation": {"sha256": "frozen"}}
    registered = [query(k) for k in [g.MEMBERSHIP, *g.STABILITY, "daily_2022-03-17"]]
    old = {g.base.query_id(q): {"query": q, "status": "FAILED", "attempts": []} for q in registered}
    old[g.MEMBERSHIP]["attempts"] = [{"attempt": n, "status": "FAILED", "sha256": str(n)} for n in (1, 2)]
    untouched = "daily_2015-01-05"
    old[untouched] = {"query": query(untouched), "status": "SUCCESS", "attempts": []}
    records = copy.deepcopy(old)
    now = datetime.now(timezone.utc)
    state = {"status": "REGISTERED", "transport_failure_streak": 0, "sdk_source_sha256": "fixture",
             "started_at": now.isoformat(), "absolute_deadline": (now + timedelta(seconds=5400)).isoformat(),
             "limits": g.LIMITS.copy(), "session_limits": g.SESSION_LIMITS.copy(), "used": prior["used"].copy(),
             "session_start_used": prior["used"].copy(), "prior_global_used": g.OTHER_USED.copy(),
             "charged_unarchived_response_bytes": 88, "incomplete_response_bytes_unknown": True,
             "wire_bytes": None, "wire_accounting": "UNKNOWN", "prior_reconciliation": prior["reconciliation"],
             "other_m12_document_equivalents": 6}
    (tmp_path / "queries").mkdir()
    receipt = g.previous.Coordinator(tmp_path, state)
    state = g.previous.run({"wall_seconds": 5400}, receipt, [registered, [], [], []], records,
                           registered + [query(untouched)], scenario, fake_worker, 30, result_handler=g.save_result)
    assert state.get("stop_reason") == reason
    assert records[g.MEMBERSHIP]["attempts"][:2] == old[g.MEMBERSHIP]["attempts"]
    actual, stops = g.verify_records(tmp_path, old, records, registered)
    g.verify_session(tmp_path, state, prior, actual, stops, registered)
    assert len(actual) == completed
    assert set(state["worker_sdk"]) == {"0"}
    assert state["used"]["source_attempts"] == 3192 + 2 + completed + extra
    assert state["known_global_used"]["source_attempts"] == state["used"]["source_attempts"] + 192
    assert state["actually_archived_decoded_bytes"] == state["used"]["saved_response_bytes"] - 88
    assert records[untouched] == old[untouched]
    if scenario == "finish":
        assert len(actual["daily_2022-03-17"]) == 2
        assert records[g.MEMBERSHIP]["status"] == "FAILED"
        assert set(item["session_id"] for item in records["daily_2022-03-17"]["attempts"]) == {g.SESSION}
        changed = copy.deepcopy(records)
        changed[g.MEMBERSHIP]["attempts"][0]["sha256"] = "replacement"
        with pytest.raises(ValueError, match="Historical attempt"):
            g.verify_records(tmp_path, old, changed, registered)
        changed = copy.deepcopy(records)
        changed[untouched]["reason"] = "replacement"
        with pytest.raises(ValueError, match="unselected"):
            g.verify_records(tmp_path, old, changed, registered)
        events = [json.loads(line) for line in receipt.ledger.read_bytes().splitlines()]
        original_ledger = receipt.ledger.read_bytes()
        for kind in ("login", "reconnect_login"):
            # Replace the middle fixed date's source context without changing bytes/counters.
            forged = copy.deepcopy(events)
            for event in forged:
                if event["query"].get("date") == g.STABILITY[1][6:]:
                    event["query"] = {"kind": kind}
            receipt.ledger.write_bytes(b"".join(g.base.encoded(e) + b"\n" for e in forged))
            with pytest.raises(ValueError, match="login|Reconnect"):
                g.verify_session(tmp_path, state, prior, actual, stops, registered)
        receipt.ledger.write_bytes(original_ledger)
        item = records["daily_2022-03-17"]["attempts"][-1]
        (tmp_path / item["raw_path"]).write_bytes(b"tampered")
        with pytest.raises(ValueError, match="hash mismatch"):
            g.verify_records(tmp_path, old, records, registered)


def test_plan_matches_exactly_the_fixed_deficits_not_the_holdout_or_the_isolated_date():
    config = json.loads(g.REGISTRATION.read_bytes())
    g.validate_registration(config)
    base_config = json.loads((ROOT / "configs/m12_market.json").read_bytes())
    days, _ = g.base.load_calendar(ROOT / base_config["calendar"], base_config["calendar_sha256"])
    plan = g.base.query_plan(base_config, days, "full")
    gaps = json.loads(g.read_bound(ROOT / g.PLAN_PATH, g.PLAN_SHA))
    old = {g.base.query_id(q): {"status": "SUCCESS"} for q in plan}
    old.update({g.base.query_id(q): {"status": "NOT_ATTEMPTED"} for q in gaps})
    old[g.ISOLATED] = {"status": "ISOLATED_EXHAUSTED", "attempts": [{}, {}, {}]}
    g.validate_plan(plan, gaps, old)
    for forbidden in (query("daily_2025-01-01"), query(g.ISOLATED), plan[0], gaps[0]):
        with pytest.raises(ValueError):
            g.validate_plan(plan, gaps[:-1] + [forbidden], old)
    old[g.base.query_id(gaps[-1])] = {"status": "SUCCESS"}
    with pytest.raises(ValueError):
        g.validate_plan(plan, gaps, old)
    config["cumulative_limits"]["source_attempts"] += 1
    with pytest.raises(ValueError, match="cumulative_limits"):
        g.validate_registration(config)


def test_immutable_inheritance_and_unique_destination(tmp_path):
    parent = tmp_path / "continuation_recovery_v1"
    parent.mkdir()
    q = query("daily_2020-01-01")
    records = {"daily_2020-01-01": {"query": q, "status": "FAILED", "raw_path": "a",
               "attempts": [{"raw_path": "a", "sha256": "old"}]}}
    inherited = g.inherit_records(records, parent)
    assert records["daily_2020-01-01"]["raw_path"] == "a"
    assert inherited["daily_2020-01-01"]["attempts"] == [{"raw_path": str(parent / "a"), "sha256": "old"}]
    receipt = parent / "SOURCE_RECEIPT.json"
    receipt.write_text("{}")
    with pytest.raises(ValueError, match="hash mismatch"):
        g.parent_archive(receipt)
    with pytest.raises(ValueError, match="sibling"):
        g.initialize(g.REGISTRATION, receipt, parent)
    output = tmp_path / "gap_repair_v1"
    output.mkdir()
    with pytest.raises(FileExistsError):
        g.initialize(g.REGISTRATION, receipt, output)


def test_partial_page_is_not_a_date_local_membership_failure():
    refused = payload(query(g.MEMBERSHIP), 1, "10004013")
    assert g.stop_after(refused) is None
    for changed in ({"rows": [["partial"]], "row_count": 1}, {"source_send_msg_calls": 2},
                    {"error_code": "10004006"}, {"retryable": True}):
        assert g.stop_after(dict(refused, **changed)) == "INITIAL_MEMBERSHIP_SOURCE_FAILURE"


@pytest.mark.parametrize("status,ended_at,inflight", [("RUNNING", "now", []), ("PARTIAL_SOURCE", None, []),
                                                       ("PARTIAL_SOURCE", "now", [{}])])
def test_unfrozen_archive_rejected_before_artifact_access(tmp_path, status, ended_at, inflight):
    receipt = tmp_path / "SOURCE_RECEIPT.json"
    receipt.write_text(json.dumps(dict(status=status, ended_at=ended_at, inflight=inflight)))
    with pytest.raises(ValueError, match="frozen terminal"):
        g.verify_archive(receipt)
