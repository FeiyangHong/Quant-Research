"""Offline auth-loss regression tests; default source is the eventual production patch.

Set M12_AUTH_GUARD_SOURCE to the prepared candidate only while production is frozen.
No BaoStock import, authentication, or real source request occurs in these tests.
"""
import importlib.util
import json
import os
from pathlib import Path
import sys

import pytest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/m12_continue_collect.py").is_file())
sys.path.insert(0, str(ROOT / "scripts"))
SOURCE = Path(os.environ.get("M12_AUTH_GUARD_SOURCE", str(ROOT / "scripts/m12_continue_collect.py")))
SPEC = importlib.util.spec_from_file_location("m12_auth_guard_test", SOURCE)
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)


@pytest.fixture
def receipt(tmp_path):
    (tmp_path / "queries").mkdir()
    result = m.Coordinator(tmp_path, {"used": {"source_attempts": 0, "saved_response_bytes": 0},
        "session_start_used": {"source_attempts": 0, "saved_response_bytes": 0},
        "limits": {"source_attempts": 3192, "saved_response_bytes": 3 * 1024 ** 3},
        "transport_failure_streak": 0, "stage": "full"})
    result.save()
    return result


def failure(query, error_code="10001001", retryable=False):
    return {"query": query, "attempt": 1, "status": "FAILED", "retryable": retryable,
            "error_code": error_code, "error_msg": "SYNTHETIC_AUTH_ERROR", "row_count": 0,
            "ended_at": m.base.now(), "fields": [], "rows": [],
            "source_send_msg_calls": 1, "query_attempt_consumed": True}


@pytest.mark.parametrize("error_code", ["10001001", 10001001])
def test_auth_loss_stops_before_next_source_call_and_preserves_failure(receipt, error_code):
    query = {"kind": "daily", "date": "2020-07-31"}
    key = m.base.query_id(query)
    records = {key: {"query": query, "status": "STARTED", "attempt": 1, "attempts": []}}
    request_id = receipt.before_worker(0, "send_msg", dict(query, attempt=1))
    receipt.complete_worker(0, request_id, "SYNTHETIC_FAILED_RESPONSE")
    before = dict(receipt.state["used"])
    receipt.state["transport_failure_streak"] = 9
    # Even an incorrect retryable marker must not request new authentication.
    assert m.save_result(receipt, records, failure(query, error_code, retryable=True)) is False
    assert receipt.state["stop_reason"] == "SOURCE_AUTHENTICATION_LOST"
    assert records[key]["status"] == "FAILED"
    assert m.base.digest((receipt.output / records[key]["raw_path"]).read_bytes()) == records[key]["sha256"]
    assert receipt.state["authentication_loss"]["response_sha256"] == records[key]["sha256"]
    with pytest.raises(m.base.BudgetStop, match="SOURCE_AUTHENTICATION_LOST"):
        receipt.before_worker(1, "send_msg", {"kind": "reconnect_login"})
    assert receipt.state["used"] == before
    assert json.loads(receipt.path.read_bytes())["stop_reason"] == "SOURCE_AUTHENTICATION_LOST"


def test_existing_inflight_response_is_charged_and_unattempted_query_stays_unattempted(receipt):
    first = {"kind": "daily", "date": "2020-07-31"}
    second = {"kind": "universe", "date": "2020-07-31"}
    untouched = {"kind": "daily", "date": "2020-08-03"}
    records = {m.base.query_id(q): {"query": q, "status": "STARTED", "attempt": 1, "attempts": []}
               for q in (first, second)}
    records[m.base.query_id(untouched)] = {"query": untouched, "status": "NOT_ATTEMPTED", "attempts": []}
    first_id = receipt.before_worker(0, "send_msg", dict(first, attempt=1))
    second_id = receipt.before_worker(1, "send_msg", dict(second, attempt=1))
    receipt.complete_worker(0, first_id, "error")
    m.save_result(receipt, records, failure(first))
    receipt.complete_worker(1, second_id, "already_inflight_response")
    success = {"query": second, "attempt": 1, "status": "SUCCESS", "retryable": False,
               "error_code": "0", "row_count": 1, "ended_at": m.base.now(),
               "fields": ["code", "tradeStatus", "code_name"], "rows": [["sh.600001", "1", "SYNTHETIC"]],
               "response_day": second["date"], "source_send_msg_calls": 1, "query_attempt_consumed": True}
    m.save_result(receipt, records, success)
    assert receipt.state["used"]["source_attempts"] == 2
    assert receipt.state["used"]["saved_response_bytes"] == len(b"erroralready_inflight_response")
    assert receipt.state["stop_reason"] == "SOURCE_AUTHENTICATION_LOST"
    assert records[m.base.query_id(second)]["status"] == "SUCCESS"
    assert records[m.base.query_id(untouched)]["status"] == "NOT_ATTEMPTED"
    with pytest.raises(m.base.BudgetStop):
        receipt.before_worker(2, "send_msg", dict(untouched, attempt=1))


def test_other_nonretryable_source_failure_does_not_masquerade_as_auth_loss(receipt):
    query = {"kind": "daily", "date": "2020-07-31"}
    records = {m.base.query_id(query): {"query": query, "status": "STARTED", "attempt": 1, "attempts": []}}
    assert m.save_result(receipt, records, failure(query, "10002007")) is False
    assert "stop_reason" not in receipt.state
    assert "authentication_loss" not in receipt.state
