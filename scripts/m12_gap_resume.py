"""One registered resumption of the interrupted fixed M12 gap queue. Import is offline."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from datetime import datetime
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import m12_gap_collect as gap

previous, base = gap.previous, gap.base
SESSION = "M12_GAP_REPAIR_RESUME_V1"
PARENT = "561de5d707ede57692177ea1c17896d3c3d21f0bcacf95085b19795e29a0052d"
DEADLINE = "2026-12-02T06:58:08.442336+00:00"
GAP_CONFIG = "dc553fa543de7681475c17994889a47a87491bf7146a0218cd47008b043050a5"
REGISTRATION = ROOT / "reports/m12_gap_repair/TRANSPORT_RECOVERY_REGISTRATION.json"
REGISTRATION_SHA = "ccfab5a0cd60c8566641ff94d3fd97b1aa9ecfa99d5114bd35b9fbc4dd9a0971"


def registered_config(data):
    config = json.loads(data)
    expected = {"parent_receipt_sha256": PARENT, "absolute_deadline": DEADLINE,
                "gap_config_sha256": GAP_CONFIG, "gap_query_plan_sha256": gap.PLAN_SHA,
                "cumulative_limits": gap.LIMITS, "max_combined_query_attempts": 2,
                "max_workers": 1, "resume_query_count": 257}
    if any(base.encoded(config.get(k)) != base.encoded(v) for k, v in expected.items()):
        raise ValueError("Invalid registered source recovery or budget")
    return config


def combined_attempts(entry):
    return sum(a.get("session_id") in {gap.SESSION, SESSION} for a in entry.get("attempts", []))


def resume_slots(gaps, records):
    jobs = []
    for query in gaps:
        base.validate_query(query)
        key = base.query_id(query)
        if key == gap.ISOLATED:
            raise ValueError("Isolated date cannot enter the recovery queue")
        entry = records[key]
        if entry["status"] != "SUCCESS" and combined_attempts(entry) < 2:
            jobs.append(query)
    return [jobs, [], [], []]


class ResumeCoordinator(previous.Coordinator):
    last_response_event = None

    def complete_worker(self, worker_id, request_id, response=None, error=None, metrics=None, unknown=False):
        super().complete_worker(worker_id, request_id, response, error, metrics, unknown)
        self.last_response_event = {"status": "ERROR" if error else "RETURNED",
                                    "socket_receive": metrics, "error": error}

    def save(self):
        start = self.state["original_gap_start_used"]
        self.state["combined_gap_used"] = {k: v - start[k] for k, v in self.state["used"].items()}
        if self.state.get("terminal_query_stop") and self.state.get("stop_reason") == "WALL_CLOCK_RESERVE_FOR_INFLIGHT":
            self.state["stop_reason"] = self.state["terminal_query_stop"]
        super().save()


def transport_failure(payload, event):
    if payload["status"] != "FAILED" or not payload["retryable"]:
        return False
    if str(payload.get("error_code", "")) in base.safety.TRANSIENT_CODES:
        return True
    metrics = (event or {}).get("socket_receive") or {}
    cause = (metrics.get("last_error") or {}).get("type")
    return ((event or {}).get("status") == "ERROR" and cause in
            {"timeout", "TimeoutError", "ReceiveFailure", "ConnectionResetError", "ConnectionAbortedError",
             "ConnectionError", "BrokenPipeError", "OSError"} and payload.get("error_type") in
            {"ReceiveFailure", "TimeoutError", "ConnectionError", "ConnectionResetError", "ConnectionAbortedError"})


def stop_after(payload, transport):
    code = str(payload.get("error_code", ""))
    if code.startswith("10001"):
        return "SOURCE_AUTHENTICATION_LOST" if code == "10001001" else "SOURCE_ACCESS_ERROR"
    if payload["status"] in {"SUCCESS", "BUDGET_STOP"} or transport:
        return None
    return "SOURCE_DATA_OR_PROTOCOL_ERROR"


def note_success(state, key, success):
    preceding = state.get("previous_success_query_id")
    if success and preceding and preceding != key and not state.get("short_transport_capability"):
        state["short_transport_capability"] = {"status": "SHORT_TRANSPORT_CAPABILITY", "query_ids": [preceding, key]}
    state["previous_success_query_id"] = key if success else None


def save_result(receipt, records, payload):
    key = base.query_id(payload["query"])
    entry = records[key]
    ordinal = combined_attempts(entry) + 1
    if ordinal > 2:
        raise ValueError("Third combined attempt forbidden")
    transport = transport_failure(payload, receipt.last_response_event)
    stop = stop_after(payload, transport)
    payload = dict(payload, session_id=SESSION, combined_gap_attempt=ordinal, verified_transport_failure=transport)
    retry = previous.save_result(receipt, records, payload)
    entry.pop("reason", None)
    for part in (entry, entry["attempts"][-1]):
        part.update(session_id=SESSION, combined_gap_attempt=ordinal)
    previous.atomic_json(receipt.output / "queries" / (key + ".json"), entry)
    note_success(receipt.state, key, payload["status"] == "SUCCESS")
    if stop:
        receipt.state.update(stop_reason=stop, stop_query_id=key)
    elif receipt.state.get("stop_reason") == "TEN_CONSECUTIVE_TRANSPORT_FAILURES":
        receipt.state["stop_query_id"] = key
    if receipt.state.get("stop_query_id"):
        receipt.state["terminal_query_stop"] = receipt.state["stop_reason"]
    receipt.save()
    return bool(retry and transport and ordinal < 2 and not receipt.state.get("stop_reason"))


def bound_parent(path):
    path = Path(path).resolve()
    if path.name != "SOURCE_RECEIPT.json" or path.parent.name != "gap_repair_v1":
        raise ValueError("Only the stopped gap repair is eligible")
    data = gap.read_bound(path, PARENT)
    checked = gap.verify_archive(path)
    if checked["receipt_sha256"] != PARENT:
        raise ValueError("Gap source changed during audit")
    return data, checked


def initialize(registration_path, prior_path, output):
    prior_path, output = Path(prior_path).resolve(), Path(output).resolve()
    if output != prior_path.parent.parent / "gap_repair_resume_v1":
        raise ValueError("Only the registered unique gap_repair_resume_v1 output is allowed")
    if output.exists():
        raise FileExistsError(output)
    registration = gap.read_bound(registration_path, REGISTRATION_SHA)
    registered_config(registration)
    previous.remaining_wall_seconds(DEADLINE, 5400)
    prior_bytes, checked = bound_parent(prior_path)
    prior = checked["state"]
    records = gap.inherit_records(checked["queries"], prior_path.parent)
    slots = resume_slots(checked["gap_plan"], records)
    if len(slots[0]) != 257 or [base.query_id(q) for q in slots[0][:2]] != gap.STABILITY[1:]:
        raise ValueError("Unexpected remainder of the fixed queue")
    previous.remaining_wall_seconds(DEADLINE, 5400)
    slot_bytes = base.encoded(slots)
    output.mkdir(exist_ok=False)
    (output / "queries").mkdir()
    for name, key in (("CONFIG.json", "config_sha256"), ("CONTINUATION_CONFIG.json", "continuation_config_sha256"),
                      ("QUERY_PLAN.json", "query_plan_sha256"), ("GAP_QUERY_PLAN.json", "gap_query_plan_sha256"),
                      ("GAP_CONFIG.json", "gap_config_sha256")):
        base.immutable(output / name, gap.read_bound(prior_path.parent / name, prior[key]))
    for name, data in (("SHARD_PLAN.json", slot_bytes), ("PRIOR_RECEIPT.json", prior_bytes),
                       ("TRANSPORT_RECOVERY_REGISTRATION.json", registration)):
        base.immutable(output / name, data)
    for key, record in records.items():
        previous.atomic_json(output / "queries" / (key + ".json"), record)
    state = {k: prior[k] for k in ("study_id", "stage", "config_sha256", "continuation_config_sha256",
             "calendar_sha256", "query_plan_sha256", "planned_query_count", "sdk_source_sha256", "gap_registration",
             "gap_config_sha256", "gap_query_plan_sha256", "prior_reconciliation", "wire_bytes", "wire_accounting",
             "byte_semantics", "charged_unarchived_response_bytes", "incomplete_response_bytes_unknown", "synthetic",
             "performance_evidence", "transport_failure_streak", "limits", "session_limits", "prior_global_used",
             "other_m12_document_equivalents", "absolute_deadline", "max_workers", "wall_seconds")}
    state.update(schema_version="m12-gap-repair-resume-1.0", collection_mode=SESSION, session_id=SESSION,
                 status="REGISTERED", scheduled_query_count=257, shard_plan_sha256=base.digest(slot_bytes),
                 original_gap_start_used=prior["session_start_used"].copy(), original_gap_started_at=prior["started_at"],
                 original_parent_receipt=prior["prior_receipt"], original_probe_status="FAILED",
                 prior_receipt={"path": str(prior_path), "sha256": PARENT, "archived_copy": "PRIOR_RECEIPT.json"},
                 resume_registration={"path": "TRANSPORT_RECOVERY_REGISTRATION.json", "sha256": base.digest(registration)},
                 session_start_used=prior["used"].copy(), used=prior["used"].copy(), started_at=base.now(),
                 ended_at=None, inflight=[], previous_success_query_id=None, short_transport_capability=None,
                 collector_source_sha256=base.digest(Path(__file__).read_bytes()))
    receipt = ResumeCoordinator(output, state)
    receipt.save()
    return {"wall_seconds": 5400}, receipt, slots, records, checked["plan"]


def terminal_attempts(folder, old, records, jobs):
    """Read validated payloads in dispatch order and check all inherited manifests."""
    if records.keys() != old.keys():
        raise ValueError("Parent manifest set changed")
    selected = {base.query_id(q) for q in jobs}
    if any(v != old[k] for k, v in records.items() if k not in selected):
        raise ValueError("Unselected partition changed")
    ended, result = False, []
    for q in jobs:
        key = base.query_id(q)
        item, parent = records[key], old[key]
        if item == parent:
            ended = True
            continue
        if ended or item["query"] != q or item["worker_id"] != 0:
            raise ValueError("Resume must process a prefix in its registered order")
        history = parent.get("attempts", [])
        all_attempts = item["attempts"]
        if all_attempts[:len(history)] != history or combined_attempts(item) > 2:
            raise ValueError("Historical attempt or combined attempt budget changed")
        added = all_attempts[len(history):]
        for number, a in enumerate(added, 1):
            path = f"attempts/{key}_{number}.json"
            if (a["raw_path"] != path or a.get("session_id") != SESSION or a["attempt"] != number
                    or a.get("combined_gap_attempt") != combined_attempts(parent) + number):
                raise ValueError("Invalid resumption attempt identity")
            payload = json.loads(gap.read_bound(folder / path, a["sha256"]))
            if (payload.get("query") != q or any(payload.get(k) != a[k] for k in
                    ("attempt", "session_id", "combined_gap_attempt", "status", "row_count", "retryable", "ended_at",
                     "source_send_msg_calls", "query_attempt_consumed"))):
                raise ValueError("Query attempt differs from archived result")
            if a["status"] == "SUCCESS":
                base.validate_response(q, payload["fields"], payload["rows"], payload.get("response_day"))
                positions = [payload["fields"].index(f) for f in base.PRICE_FIELDS]
                projection = {"source_raw_sha256": a["sha256"], "query": q, "fields": base.PRICE_FIELDS,
                              "rows": [[row[i] for i in positions] for row in payload["rows"]]}
                if (item.get("projected_path") != f"projected/{key}.json"
                        or base.encoded(projection) != gap.read_bound(folder / item["projected_path"], item["projected_sha256"])):
                    raise ValueError("Daily projection differs from the validated source")
            result.append((q, number, payload))
        if item["status"] == "INTERRUPTED":
            n = item.get("attempt")
            if n != len(added) + 1 or combined_attempts(parent) + n > 2:
                raise ValueError("Invalid interrupted dispatch")
            result.append((q, n, None))
            ended = True
        elif not added or any(item.get(k) != v for k, v in added[-1].items()):
            raise ValueError("Last attempt and terminal record disagree")
    return result


def audit_traffic(folder, state, prior, attempts):
    """Replay the single connection, budget, retry and evidence rules against actual grants."""
    ledger = folder / "REQUESTS.jsonl"
    events = [json.loads(line) for line in ledger.read_bytes().splitlines()] if ledger.exists() else []
    if len(events) % 2:
        raise ValueError("Unfinished SDK ledger")
    starts, ends = events[::2], events[1::2]
    saved = prior["used"]["saved_response_bytes"]
    for start, end in zip(starts, ends):
        if (start["event"] != "START" or end["event"] != "END" or start["id"] != end["id"]
                or start["worker_id"] != 0 or end["worker_id"] != 0
                or datetime.fromisoformat(start["started_at"]) >= datetime.fromisoformat(DEADLINE)
                or saved >= gap.LIMITS["saved_response_bytes"]):
            raise ValueError("Concurrent or out-of-budget source operation")
        saved += end["response_bytes"] or 0
    if saved != state["used"]["saved_response_bytes"]:
        raise ValueError("Decoded budget disagrees with request ledger")
    position = 0

    def consume(kind, observable, expected_query=None):
        nonlocal position
        if position == len(starts):
            return False
        event = starts[position]
        if event["query"]["kind"] != kind or event["observable"] != observable or (
                expected_query is not None and event["query"] != expected_query):
            raise ValueError("Unexpected login, reconnect, logout, query or page order")
        position += 1
        return True

    logged_in = consume("login", "connect") and consume("login", "send_msg")
    if attempts and not logged_in:
        raise ValueError("Date query requires initial anonymous login")
    proof = {"short_transport_capability": None, "previous_success_query_id": None}
    transport, stop = False, None
    prior_ended = None
    streak = prior["transport_failure_streak"]
    for index, (q, n, payload) in enumerate(attempts):
        if stop or (n == 2 and not transport):
            raise ValueError("Unauthorized retry or continued query after stop")
        if transport:
            if position < len(starts) and datetime.fromisoformat(starts[position]["started_at"]) < prior_ended:
                raise ValueError("Reconnect before the previous transport result ended")
            reconnected = consume("reconnect_login", "connect") and consume("reconnect_login", "send_msg")
            if not reconnected and payload is not None:
                raise ValueError("Date query requires a complete reconnect after a transport failure")
        query = dict(q, attempt=n)
        if payload is None:
            if index != len(attempts) - 1:
                raise ValueError("Interrupted dispatch must be terminal")
            while position < len(starts) and starts[position]["query"] == query:
                consume(q["kind"], "send_msg", query)
            break
        for _ in range(payload["source_send_msg_calls"]):
            if not consume(q["kind"], "send_msg", query):
                raise ValueError("Missing query/page grants")
        last_event = ends[position-1] if payload["source_send_msg_calls"] else None
        transport = transport_failure(payload, last_event)
        prior_ended = datetime.fromisoformat(payload["ended_at"])
        if payload.get("verified_transport_failure") is not transport:
            raise ValueError("Transport classification differs from source evidence")
        key = base.query_id(q)
        note_success(proof, key, payload["status"] == "SUCCESS")
        if payload["status"] == "SUCCESS":
            streak = 0
        elif payload["retryable"]:
            streak += 1
        stop = stop_after(payload, transport)
        if not stop and streak >= 10:
            stop = "TEN_CONSECUTIVE_TRANSPORT_FAILURES"
        if stop and (state.get("stop_reason"), state.get("stop_query_id")) != (stop, key):
            raise ValueError("Source stop differs from archived evidence")
    if position < len(starts):
        if stop:
            raise ValueError("Unexpected source call after terminal failure")
        consume("logout", "send_msg")
    if position != len(starts) or state["transport_failure_streak"] != streak or any(state[k] != v for k, v in proof.items()):
        raise ValueError("Invalid transport capability, failure streak or session closure")


def verify_archive(receipt_path):
    receipt_path = Path(receipt_path).resolve()
    folder = receipt_path.parent
    state = json.loads(receipt_path.read_bytes())
    if state.get("status") not in {"COMPLETE", "PARTIAL_SOURCE"} or not state.get("ended_at") or state.get("inflight") != []:
        raise ValueError("Frozen terminal source required")
    prior_path = Path(state["prior_receipt"]["path"]).resolve()
    if (folder != prior_path.parent.parent / "gap_repair_resume_v1"
            or state["prior_receipt"] != dict(path=str(prior_path), sha256=PARENT, archived_copy="PRIOR_RECEIPT.json")):
        raise ValueError("Invalid recovery location or ancestry")
    _, parent = bound_parent(prior_path)
    prior = parent["state"]
    registration = gap.read_bound(REGISTRATION, REGISTRATION_SHA)
    registered_config(registration)
    if (state.get("resume_registration") != {"path": REGISTRATION.name, "sha256": base.digest(registration)}
            or (folder / REGISTRATION.name).read_bytes() != registration):
        raise ValueError("Transport registration changed")
    for k in ("study_id", "stage", "config_sha256", "continuation_config_sha256", "calendar_sha256",
              "query_plan_sha256", "planned_query_count", "sdk_source_sha256", "gap_registration", "gap_config_sha256",
              "gap_query_plan_sha256", "prior_reconciliation", "wire_bytes", "wire_accounting", "byte_semantics",
              "charged_unarchived_response_bytes", "incomplete_response_bytes_unknown", "synthetic",
              "performance_evidence", "limits", "session_limits", "prior_global_used", "other_m12_document_equivalents",
              "absolute_deadline", "max_workers", "wall_seconds"):
        if state[k] != prior[k]:
            raise ValueError("Parent source field changed: " + k)
    gap.read_bound(folder / "GAP_CONFIG.json", GAP_CONFIG)
    gap.read_bound(folder / "GAP_QUERY_PLAN.json", gap.PLAN_SHA)
    if (state["collection_mode"] != SESSION or state["session_id"] != SESSION or state["original_probe_status"] != "FAILED"
            or state["original_parent_receipt"] != prior["prior_receipt"]
            or state["original_gap_start_used"] != prior["session_start_used"]
            or state["session_start_used"] != prior["used"] or state["original_gap_started_at"] != prior["started_at"]
            or state["used"]["source_attempts"] > gap.LIMITS["source_attempts"]
            or state["actually_archived_decoded_bytes"] != state["used"]["saved_response_bytes"] - 88):
        raise ValueError("Recovery reset its original accounting or deadline")
    for name, start in (("session_used", prior["used"]), ("combined_gap_used", prior["session_start_used"])):
        if state[name] != {k: v-start[k] for k, v in state["used"].items()}:
            raise ValueError("Recovery cumulative consumption mismatch")
    if state["known_global_used"] != {k: state["used"][k] + gap.OTHER_USED[k] for k in gap.OTHER_USED}:
        raise ValueError("Global accounting reset")
    checked = previous.verify_archive(receipt_path)
    old = gap.inherit_records(parent["queries"], prior_path.parent)
    slots = resume_slots(parent["gap_plan"], old)
    if (len(slots[0]) != state["scheduled_query_count"] or len(slots[0]) != 257 or
            json.loads((folder / "SHARD_PLAN.json").read_bytes()) != slots):
        raise ValueError("Recovery changed the remaining fixed queue")
    attempts = terminal_attempts(folder, old, checked["queries"], slots[0])
    audit_traffic(folder, state, prior, attempts)
    if Counter(checked["queries"][base.query_id(q)]["status"] for q in parent["plan"]) != state["query_status_counts"]:
        raise ValueError("Recovery coverage counts disagree")
    checked.update(plan=parent["plan"], gap_plan=parent["gap_plan"], extra_roots={prior_path.parent},
                   original_parent_receipt=prior["prior_receipt"])
    return checked


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("registration", "prior-receipt", "output"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--sdk-path")
    args = parser.parse_args(argv)
    config, receipt, slots, records, plan = initialize(args.registration, args.prior_receipt, args.output)
    state = previous.run(config, receipt, slots, records, plan, args.sdk_path, result_handler=save_result)
    print(json.dumps({k: state.get(k) for k in ("status", "stop_reason", "combined_gap_used",
                                               "short_transport_capability", "query_status_counts")}))
    return 0 if state["status"] in {"COMPLETE", "PARTIAL_SOURCE"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
