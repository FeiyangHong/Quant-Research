"""Offline checks for the single registered filesystem incident; no SDK/network."""
import copy
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("m12_recovery_test", ROOT / "scripts/m12_continue_collect.py")
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)


def registration():
    return json.loads((ROOT / "reports/m12_continuation/TRANSPORT_RECOVERY_REGISTRATION.json").read_bytes())


def test_atomic_replace_retries_permission_error_without_rewriting_or_counting_source(tmp_path, monkeypatch):
    target = tmp_path / "SOURCE_RECEIPT.json"
    actual = m.os.replace
    calls, sleeps = [], []

    def locked_then_open(source, destination):
        calls.append(Path(source).read_bytes())
        if len(calls) < 3:
            raise PermissionError("synthetic short lock")
        actual(source, destination)

    monkeypatch.setattr(m.os, "replace", locked_then_open)
    monkeypatch.setattr(m.time, "sleep", sleeps.append)
    m.atomic_json(target, {"used": {"source_attempts": 1965}})
    assert len(calls) == 3 and calls[0] == calls[1] == calls[2] == target.read_bytes()
    assert sleeps == [0.05, 0.1]
    assert len((tmp_path / "LOCAL_IO_RETRIES.jsonl").read_bytes().splitlines()) == 2
    assert json.loads(target.read_bytes())["used"]["source_attempts"] == 1965


def test_atomic_replace_exhaustion_is_finite_and_other_errors_are_not_retried(tmp_path, monkeypatch):
    attempts = []

    def locked(*args):
        attempts.append(True)
        raise PermissionError("synthetic persistent lock")

    monkeypatch.setattr(m.os, "replace", locked)
    monkeypatch.setattr(m.time, "sleep", lambda _: None)
    with pytest.raises(PermissionError):
        m.atomic_json(tmp_path / "state.json", {})
    assert len(attempts) == 7
    monkeypatch.setattr(m.os, "replace", lambda *args: (_ for _ in ()).throw(FileNotFoundError("other error")))
    with pytest.raises(FileNotFoundError):
        m.atomic_json(tmp_path / "other.json", {})


def test_recovery_shards_only_original_unattempted_keep_ownership_and_order():
    slots = [[{"kind": "daily", "date": f"2020-01-{4 * slot + i + 1:02d}"} for i in range(4)] for slot in range(4)]
    statuses = ["NOT_ATTEMPTED", "SUCCESS", "INTERRUPTED", "ISOLATED_EXHAUSTED"]
    records = {m.base.query_id(query): {"status": statuses[i]} for slot in slots for i, query in enumerate(slot)}
    result = m.recovery_slots(slots, records, {"expected_unattempted_count": 4})
    assert result == [[slot[0]] for slot in slots]
    records[m.base.query_id(slots[0][1])]["status"] = "FAILED"
    assert m.recovery_slots(slots, records, {"expected_unattempted_count": 4}) == result
    with pytest.raises(ValueError):
        m.recovery_slots(slots, records, {"expected_unattempted_count": 5})


def test_original_absolute_deadline_never_restarts(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 1, 21, 0, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(m, "datetime", Clock)
    assert m.remaining_wall_seconds(m.RECOVERY_DEADLINE, 14400) == pytest.approx(646.203642)
    assert m.remaining_wall_seconds(m.RECOVERY_DEADLINE, 300) == 300
    with pytest.raises(ValueError, match="passed"):
        m.remaining_wall_seconds("2026-12-01T21:00:00Z", 14400)


def test_only_one_recovery_output_parent_is_authorized(tmp_path):
    prior = tmp_path / "raw_m12/continuation_v1/SOURCE_RECEIPT.json"
    allowed = tmp_path / "raw_m12/continuation_recovery_v1"
    assert m.recovery_output(prior, allowed) == allowed.resolve()
    with pytest.raises(ValueError, match="unique registered"):
        m.recovery_output(prior, tmp_path / "another_parent/continuation_recovery_v1")


def test_archived_byte_snapshot_refreshes_with_charged_88_retained(tmp_path):
    state = {"used": {"source_attempts": 1965, "saved_response_bytes": 823889729},
             "session_start_used": {"source_attempts": 1965, "saved_response_bytes": 823889729},
             "charged_unarchived_response_bytes": 88}
    receipt = m.Coordinator(tmp_path, state)
    receipt.save()
    assert receipt.state["actually_archived_decoded_bytes"] == 823889641
    receipt.state["used"]["saved_response_bytes"] += 123
    receipt.save()
    assert json.loads(receipt.path.read_bytes())["actually_archived_decoded_bytes"] == 823889764


@pytest.fixture
def accounting_case(tmp_path, monkeypatch):
    auth = registration()
    path = tmp_path / "SOURCE_RECEIPT.json"
    path.write_bytes(b"synthetic incident identity")
    # Only the fixed incident identity is substituted. All independent ledger arithmetic stays real.
    actual_digest = m.base.digest
    monkeypatch.setattr(m.base, "digest", lambda raw: m.RECOVERY_RECEIPT_SHA256 if raw == b"synthetic incident identity" else actual_digest(raw))
    baseline = {"source_attempts": 77, "saved_response_bytes": 6435928, "connect": 16, "send_msg": 61}
    ancestor = tmp_path / "ancestor.json"
    ancestor.write_bytes(m.base.encoded({"used": baseline}))
    state = {"stop_reason": "COORDINATOR_ERROR", "error_type": "PermissionError", "error": "[WinError 5] fixture",
             "used": auth["expected_used"], "session_start_used": baseline, "started_at": auth["original_started_at"],
             "artifact_index_sha256": auth["failure_artifact_index_sha256"], "config_sha256": auth["config_sha256"],
             "continuation_config_sha256": auth["continuation_config_sha256"], "shard_plan_sha256": auth["original_shard_plan_sha256"],
             "query_plan_sha256": auth["query_plan_sha256"],
             "prior_receipt": {"path": str(ancestor), "archived_copy": ancestor.name, "sha256": actual_digest(ancestor.read_bytes())}}
    events = []
    for request_id in range(78, 1966):
        start = {"event": "START", "id": request_id, "worker_id": 0,
                 "observable": "connect" if request_id < 193 else "send_msg",
                 "query": {"authentication": "SDK_DEFAULT_ANONYMOUS", "kind": "reconnect_login"}}
        events.append(start)
        if request_id != 1965:
            end = dict(start, event="END", response_bytes=817453713 if request_id == 78 else 0)
            if request_id in {1961, 1962, 1963}:
                end["incomplete_response_bytes_unknown"] = True
            events.append(end)
    return path, state, events, auth


def test_exact_reconciliation_accounting_passes_without_fabricating_completion(accounting_case):
    path, state, events, auth = accounting_case
    original = copy.deepcopy(events)
    m.verify_engineering_accounting(path, state, events, auth)
    assert events == original
    assert not any(e["event"] == "END" and e["id"] == 1965 for e in events)


@pytest.mark.parametrize("mutation", ["extra_missing", "duplicate_end", "missing_start", "wrong_context", "byte_delta", "counter", "receipt", "ledger", "index"])
def test_reconciliation_rejects_any_other_failure(accounting_case, mutation):
    path, state, events, auth = accounting_case
    if mutation == "extra_missing":
        events[:] = [e for e in events if not (e["event"] == "END" and e["id"] == 1964)]
    elif mutation == "duplicate_end":
        events.append(copy.deepcopy(next(e for e in events if e["event"] == "END")))
    elif mutation == "missing_start":
        events[:] = [e for e in events if not (e["event"] == "START" and e["id"] == 1964)]
    elif mutation == "wrong_context":
        next(e for e in events if e["id"] == 1965)["query"] = {"kind": "daily", "date": "2020-01-01"}
    elif mutation == "byte_delta":
        next(e for e in events if e["event"] == "END")["response_bytes"] += 1
    elif mutation == "counter":
        state["used"]["source_attempts"] -= 1
    elif mutation == "receipt":
        auth["failure_receipt_sha256"] = "0" * 64
    elif mutation == "ledger":
        auth["failure_ledger_sha256"] = "0" * 64
    elif mutation == "index":
        auth["failure_artifact_index_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        m.verify_engineering_accounting(path, state, events, auth)
