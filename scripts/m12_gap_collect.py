"""Collect only the registered M12 gaps in one bounded SDK process. Import is offline."""
from __future__ import annotations

import argparse
import copy
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import m12_continue_collect as previous

base = previous.base
SESSION = "M12_GAP_REPAIR_V1"
PARENT_SHA = "a1e80c8b872515ba3a757dd13287e2f881ee4fb310a582deada61b59518f9867"
PLAN_SHA = "b154f17f7eea50a819f08287b4a22dec09b1e02deecdd8a2db0d3c65e3bc4c04"
FULL_PLAN_SHA = "1e74f363a501ec879296db1f78843784f284c905544b2424e475c959b552a2ca"
PLAN_PATH = "reports/m12_gap_repair/QUERY_PLAN.json"
REGISTRATION = ROOT / "configs/m12_gap_repair.json"
STABILITY = ["daily_2022-03-16", "daily_2024-06-27", "daily_2024-12-30"]
MEMBERSHIP = "universe_2021-06-30"
ISOLATED = "daily_2017-01-26"
SESSION_LIMITS = {"source_attempts": 512, "saved_response_bytes": 768 * 1024**2, "aggregate_agent_hours": 4}
LIMITS = {"source_attempts": 3704, "saved_response_bytes": 2333242544}
USED_BEFORE = {"source_attempts": 3192, "saved_response_bytes": 1527936176}
OTHER_USED = {"source_attempts": 192, "saved_response_bytes": 44148293}


def read_bound(path, expected):
    data = Path(path).read_bytes()
    if base.digest(data) != expected:
        raise ValueError("Source/registration hash mismatch: " + str(path))
    return data


def validate_registration(config):
    expected = {"data_revision_id": SESSION, "prior_receipt_sha256": PARENT_SHA,
                "gap_query_plan_path": PLAN_PATH, "gap_query_plan_sha256": PLAN_SHA,
                "max_workers": 1, "wall_seconds": 5400, "max_new_query_attempts": 2,
                "session_limits": SESSION_LIMITS, "cumulative_limits": LIMITS,
                "stability_query_ids": STABILITY, "exclude_query_ids": [ISOLATED],
                "fixed_missing_query_count": 259, "holdout_open": False,
                "paper_live": False, "real_accounts_authorized": False}
    for key, value in expected.items():
        if base.encoded(config.get(key)) != base.encoded(value):
            raise ValueError("Gap repair registration mismatch: " + key)


def validate_plan(plan, gaps, records):
    for query in gaps:
        base.validate_query(query)
    ids = [base.query_id(q) for q in gaps]
    missing = {base.query_id(q) for q in plan if records[base.query_id(q)]["status"] != "SUCCESS"}
    if (len(plan) != 2539 or len(ids) != 259 or len(set(ids)) != len(ids)
            or ids[:4] != [MEMBERSHIP, *STABILITY] or set(ids) != missing - {ISOLATED}
            or records[ISOLATED]["status"] != "ISOLATED_EXHAUSTED" or len(records[ISOLATED]["attempts"]) != 3):
        raise ValueError("Fixed plan must select exactly the registered gaps and preserve the isolated date")


def inherit_records(queries, folder):
    records = copy.deepcopy(queries)
    for record in records.values():
        for part in [record, *record.get("attempts", [])]:
            for field in ("raw_path", "projected_path"):
                if part.get(field):
                    part[field] = str((folder / part[field]).resolve())
    return records


def parent_archive(path):
    path = Path(path).resolve()
    if path.name != "SOURCE_RECEIPT.json" or path.parent.name != "continuation_recovery_v1":
        raise ValueError("Only the frozen recovery archive is eligible")
    prior_bytes = read_bound(path, PARENT_SHA)
    prior = json.loads(prior_bytes)
    if (any(prior["used"][key] != value for key, value in USED_BEFORE.items())
            or prior["charged_unarchived_response_bytes"] != 88 or not prior["incomplete_response_bytes_unknown"]
            or prior.get("wire_bytes") is not None or prior["wire_accounting"] != "UNKNOWN"):
        raise ValueError("Frozen consumption and legacy unknowns required")
    checked = previous.verify_archive(path)
    if checked["receipt_sha256"] != PARENT_SHA:
        raise ValueError("Parent changed during archive verification")
    return prior_bytes, checked


def initialize(config_path, prior_path, output):
    prior_path, output = Path(prior_path).resolve(), Path(output).resolve()
    if output != prior_path.parent.parent / "gap_repair_v1":
        raise ValueError("Only the registered gap_repair_v1 sibling output is permitted")
    if output.exists():
        raise FileExistsError(output)
    config_bytes = read_bound(config_path, base.digest(REGISTRATION.read_bytes()))
    config = json.loads(config_bytes)
    validate_registration(config)
    gap_bytes = read_bound(ROOT / PLAN_PATH, PLAN_SHA)
    gaps = json.loads(gap_bytes)
    prior_bytes, checked = parent_archive(prior_path)
    prior = checked["state"]
    frozen_bytes = read_bound(prior_path.parent / "CONFIG.json", prior["config_sha256"])
    research_bytes = read_bound(prior_path.parent / "CONTINUATION_CONFIG.json", config["research_config_sha256"])
    if read_bound(ROOT / config["research_config_path"], prior["continuation_config_sha256"]) != research_bytes:
        raise ValueError("Research config must match the frozen parent")
    plan_bytes = read_bound(prior_path.parent / "QUERY_PLAN.json", FULL_PLAN_SHA)
    plan = json.loads(plan_bytes)
    records = inherit_records(checked["queries"], prior_path.parent)
    validate_plan(plan, gaps, records)
    slots = [gaps, [], [], []]
    slot_bytes = base.encoded(slots)
    output.mkdir(exist_ok=False)
    (output / "queries").mkdir()
    for name, data in (("CONFIG.json", frozen_bytes), ("CONTINUATION_CONFIG.json", research_bytes),
                       ("QUERY_PLAN.json", plan_bytes), ("GAP_CONFIG.json", config_bytes),
                       ("GAP_QUERY_PLAN.json", gap_bytes), ("SHARD_PLAN.json", slot_bytes),
                       ("PRIOR_RECEIPT.json", prior_bytes)):
        base.immutable(output / name, data)
    for key, record in records.items():
        previous.atomic_json(output / "queries" / (key + ".json"), record)
    started = datetime.now(timezone.utc)
    state = {key: prior[key] for key in ("study_id", "stage", "config_sha256", "continuation_config_sha256",
             "calendar_sha256", "query_plan_sha256", "planned_query_count", "sdk_source_sha256",
             "wire_bytes", "wire_accounting", "byte_semantics", "charged_unarchived_response_bytes",
             "incomplete_response_bytes_unknown", "synthetic", "performance_evidence", "transport_failure_streak")}
    state.update(schema_version="m12-gap-repair-1.0", collection_mode=SESSION, session_id=SESSION,
                 status="REGISTERED", max_workers=1, scheduled_query_count=len(gaps),
                 shard_plan_sha256=base.digest(slot_bytes), gap_config_sha256=base.digest(config_bytes),
                 gap_query_plan_sha256=PLAN_SHA, prior_reconciliation=prior["reconciliation"],
                 gap_registration={"path": "GAP_CONFIG.json", "sha256": base.digest(config_bytes),
                                   "query_plan_path": "GAP_QUERY_PLAN.json", "query_plan_sha256": PLAN_SHA},
                 prior_receipt={"path": str(prior_path), "sha256": PARENT_SHA, "archived_copy": "PRIOR_RECEIPT.json"},
                 limits=LIMITS.copy(), session_start_used=prior["used"].copy(), used=prior["used"].copy(),
                 session_limits=SESSION_LIMITS.copy(), prior_global_used=OTHER_USED.copy(),
                 other_m12_document_equivalents=6, inflight=[], started_at=started.isoformat(), ended_at=None,
                 absolute_deadline=(started + timedelta(seconds=config["wall_seconds"])).isoformat(),
                 collector_source_sha256=base.digest(Path(__file__).read_bytes()),
                 continuation_collector_source_sha256=base.digest(Path(previous.__file__).read_bytes()),
                 base_collector_source_sha256=base.digest(Path(base.__file__).read_bytes()))
    receipt = previous.Coordinator(output, state)
    receipt.save()
    return config, receipt, slots, records, plan


def stop_after(payload):
    code = str(payload.get("error_code", ""))
    if code == "10001001":
        return "SOURCE_AUTHENTICATION_LOST"
    if code.startswith("10001"):
        return "SOURCE_ACCESS_ERROR"
    if payload["status"] == "SUCCESS":
        return None
    key = base.query_id(payload["query"])
    if key in STABILITY:
        return "FIXED_STABILITY_CHECK_FAILED"
    if key == MEMBERSHIP:
        # BSERR_BEYOND_DATE_SUPPORT on the initial page is date-local.
        if not (payload["status"] == "FAILED" and code == "10004013" and not payload["retryable"]
                and not payload["rows"] and payload["row_count"] == 0 and payload["source_send_msg_calls"] == 1):
            return "INITIAL_MEMBERSHIP_SOURCE_FAILURE"
    return None


def save_result(receipt, records, payload):
    key = base.query_id(payload["query"])
    payload = dict(payload, session_id=SESSION)
    stop = stop_after(payload)
    retry = previous.save_result(receipt, records, payload)
    entry = records[key]
    entry.pop("reason", None)
    entry["attempts"][-1]["session_id"] = entry["session_id"] = SESSION
    previous.atomic_json(receipt.output / "queries" / (key + ".json"), entry)
    if stop:
        receipt.state.update(stop_reason=stop, stop_query_id=key)
        receipt.save()
    return retry and not stop


def verify_records(folder, old, records, gaps):
    """Bind every new attempt to a dated command and every inherited item to its parent."""
    if set(records) != set(old):
        raise ValueError("Parent manifest set changed")
    selected = {base.query_id(q) for q in gaps}
    actual, stops = {}, []
    for key, entry in records.items():
        ancestor = old[key]
        if entry == ancestor:
            continue
        if key not in selected or ancestor["status"] == "SUCCESS" or key == ISOLATED:
            raise ValueError("An unselected partition changed: " + key)
        if entry["query"] != ancestor["query"] or entry.get("worker_id") != 0:
            raise ValueError("Only the selected query and slot 0 are allowed")
        history = ancestor.get("attempts", [])
        attempts = entry.get("attempts", [])
        if attempts[:len(history)] != history:
            raise ValueError("Historical attempt prefix changed: " + key)
        added = attempts[len(history):]
        if len(added) > 2 or (not added and entry["status"] != "INTERRUPTED"):
            raise ValueError("Invalid new attempt count: " + key)
        actual[key] = {}
        for number, item in enumerate(added, 1):
            path = f"attempts/{key}_{number}.json"
            if (item.get("session_id") != SESSION or item["raw_path"] != path or item["attempt"] != number
                    or number == 2 and not (added[0]["retryable"] and added[0]["query_attempt_consumed"])):
                raise ValueError("Unregistered attempt identity or retry")
            payload = json.loads(read_bound(folder / path, item["sha256"]))
            if (payload["query"] != entry["query"] or payload.get("session_id") != SESSION
                    or any(payload[f] != item[f] for f in ("attempt", "status", "row_count", "retryable",
                            "source_send_msg_calls", "query_attempt_consumed", "ended_at"))):
                raise ValueError("Attempt payload and manifest disagree")
            actual[key][number] = item["source_send_msg_calls"]
            if stop_after(payload):
                stops.append((key, number, stop_after(payload)))
            if item["status"] == "SUCCESS":
                q = entry["query"]
                base.validate_response(q, payload["fields"], payload["rows"], payload.get("response_day"))
                if q["kind"] == "daily":
                    if entry.get("projected_path") != f"projected/{key}.json":
                        raise ValueError("Wrong location for new daily projection")
                    positions = [payload["fields"].index(f) for f in base.PRICE_FIELDS]
                    expected = {"source_raw_sha256": item["sha256"], "query": q, "fields": base.PRICE_FIELDS,
                                "rows": [[row[i] for i in positions] for row in payload["rows"]]}
                    if json.loads(read_bound(folder / entry["projected_path"], entry["projected_sha256"])) != expected:
                        raise ValueError("Projection differs from dated source rows")
        if entry["status"] == "INTERRUPTED":
            if entry.get("attempt") != len(added) + 1 or entry["attempt"] > 2:
                raise ValueError("Interrupted dispatch exceeds its allocation")
            actual[key][entry["attempt"]] = None
        elif not all(entry.get(k) == v for k, v in added[-1].items()):
            raise ValueError("Manifest must retain latest result")
    order = [base.query_id(q) for q in gaps]
    if set(actual) != set(order[:len(actual)]):
        raise ValueError("Changed partitions must be a prefix of the frozen schedule")
    if stops and (len(stops) != 1 or stops[0][:2] != (order[len(actual)-1], max(actual[order[len(actual)-1]]))):
        raise ValueError("A source operation followed an authentication or stability stop")
    return actual, stops


def verify_session(folder, state, prior, actual, stops, gaps):
    if (state["limits"] != LIMITS or state["session_limits"] != SESSION_LIMITS
            or state["session_start_used"] != prior["used"] or state["prior_global_used"] != OTHER_USED
            or state["used"]["source_attempts"] > LIMITS["source_attempts"]
            or state["prior_reconciliation"] != prior["reconciliation"]
            or state.get("other_m12_document_equivalents") != 6
            or state.get("charged_unarchived_response_bytes") != 88
            or not state.get("incomplete_response_bytes_unknown") or state.get("wire_bytes") is not None
            or state.get("wire_accounting") != "UNKNOWN"
            or state["actually_archived_decoded_bytes"] != state["used"]["saved_response_bytes"] - 88):
        raise ValueError("Gap budget inheritance or retained unknown accounting mismatch")
    derived = {k: v - prior["used"][k] for k, v in state["used"].items()}
    if (state["session_used"] != derived
            or state["known_global_used"] != {k: state["used"][k] + OTHER_USED[k] for k in OTHER_USED}):
        raise ValueError("Session/global consumption mismatch")
    if stops and (state.get("stop_query_id"), state.get("stop_reason")) != (stops[0][0], stops[0][2]):
        raise ValueError("Terminal stop reason disagrees with source payload")
    order = {base.query_id(q): i for i, q in enumerate(gaps)}
    counts = Counter()
    saved = prior["used"]["saved_response_bytes"]
    last, outstanding, logout_seen = (-1, 0), None, False
    login_calls, reconnect_connect, last_reconnected = [], False, None
    ledger = folder / "REQUESTS.jsonl"
    deadline = datetime.fromisoformat(state["absolute_deadline"])
    if (deadline - datetime.fromisoformat(state["started_at"]) != timedelta(seconds=5400)
            or state["wall_seconds"] != 5400 or not 0 < state["effective_wall_seconds"] <= 5400):
        raise ValueError("Invalid source deadline")
    for line in ledger.read_bytes().splitlines() if ledger.exists() else []:
        event = json.loads(line)
        if event["worker_id"] != 0:
            raise ValueError("Only one SDK worker is authorized")
        if event["event"] == "END":
            if outstanding != event["id"]:
                raise ValueError("Source calls must complete serially")
            outstanding = None
            saved += event["response_bytes"] or 0
            continue
        if (event["event"] != "START" or outstanding is not None or logout_seen
                or datetime.fromisoformat(event["started_at"]) > deadline or saved >= LIMITS["saved_response_bytes"]):
            raise ValueError("Source call exceeded session, serialization or byte boundary")
        outstanding = event["id"]
        query = event["query"]
        observable = event["observable"]
        if query["kind"] == "login":
            login_calls.append(observable)
            if login_calls != ["connect", "send_msg"][:len(login_calls)]:
                raise ValueError("Only one initial connect/login is authorized")
            continue
        if login_calls != ["connect", "send_msg"]:
            raise ValueError("Query before initial connect/login")
        if query["kind"] == "logout":
            if observable != "send_msg":
                raise ValueError("Invalid logout operation")
            logout_seen = True
            continue
        if query["kind"] == "reconnect_login":
            # A retryable bulk result precedes exactly one reconnect+login pair.
            if last[0] < 4 or last == last_reconnected:
                raise ValueError("Reconnect before stability acceptance or repeated reconnect")
            previous_key = base.query_id(gaps[last[0]])
            last_payload = json.loads((folder / f"attempts/{previous_key}_{last[1]}.json").read_bytes())
            if (not last_payload["retryable"] or last_payload["status"] != "FAILED"
                    or datetime.fromisoformat(last_payload["ended_at"]) > datetime.fromisoformat(event["started_at"])
                    or observable != ("send_msg" if reconnect_connect else "connect")):
                raise ValueError("Reconnect requires a preceding completed retryable transport failure")
            if reconnect_connect:
                last_reconnected = last
            reconnect_connect = not reconnect_connect
            continue
        if reconnect_connect:
            raise ValueError("Query before reconnect login")
        key, attempt = base.query_id(query), query["attempt"]
        if (key not in actual or attempt not in actual[key] or event["observable"] != "send_msg"
                or query != dict(gaps[order[key]], attempt=attempt) or (order[key], attempt) < last):
            raise ValueError("Source ledger contains an unregistered query or out-of-order attempt")
        last = order[key], attempt
        counts[key, attempt] += 1
    if outstanding is not None or saved != state["used"]["saved_response_bytes"]:
        raise ValueError("Incomplete session accounting")
    if any(n is not None and n != counts[key, a] for key, items in actual.items() for a, n in items.items()):
        raise ValueError("Query attempts disagree with SDK message counts")


def verify_archive(receipt_path):
    """Audit both immutable ancestors and the frozen gap session, entirely offline."""
    receipt_path = Path(receipt_path).resolve()
    folder = receipt_path.parent
    state = json.loads(receipt_path.read_bytes())
    if (state.get("status") not in {"COMPLETE", "PARTIAL_SOURCE"} or not state.get("ended_at")
            or state.get("inflight") != []):
        raise ValueError("Only a frozen terminal gap archive can be audited")
    config_bytes = read_bound(folder / "GAP_CONFIG.json", state["gap_config_sha256"])
    if config_bytes != REGISTRATION.read_bytes():
        raise ValueError("Gap config differs from the registered file")
    validate_registration(json.loads(config_bytes))
    gap_bytes = read_bound(folder / "GAP_QUERY_PLAN.json", PLAN_SHA)
    gaps = json.loads(gap_bytes)
    registration = {"path": "GAP_CONFIG.json", "sha256": base.digest(config_bytes),
                    "query_plan_path": "GAP_QUERY_PLAN.json", "query_plan_sha256": PLAN_SHA}
    if (state["session_id"] != SESSION or state["gap_registration"] != registration
            or state["gap_query_plan_sha256"] != PLAN_SHA or state["max_workers"] != 1
            or state["scheduled_query_count"] != len(gaps) or state["planned_query_count"] != 2539
            or state["prior_receipt"]["sha256"] != PARENT_SHA or state["prior_receipt"]["archived_copy"] != "PRIOR_RECEIPT.json"
            or state["query_plan_sha256"] != FULL_PLAN_SHA or state.get("reconciliation")
            or json.loads((folder / "SHARD_PLAN.json").read_bytes()) != [gaps, [], [], []]):
        raise ValueError("Gap source registration or schedule mismatch")
    prior_path = Path(state["prior_receipt"]["path"]).resolve()
    if folder != prior_path.parent.parent / "gap_repair_v1":
        raise ValueError("Gap source must be the registered sibling")
    _, parent = parent_archive(prior_path)
    prior = parent["state"]
    if any(state.get(k) != prior[k] for k in ("study_id", "config_sha256", "continuation_config_sha256",
            "calendar_sha256", "sdk_source_sha256", "query_plan_sha256", "performance_evidence", "synthetic")):
        raise ValueError("Source configuration or identity changed")
    checked = previous.verify_archive(receipt_path)
    plan = json.loads((folder / "QUERY_PLAN.json").read_bytes())
    inherited = inherit_records(parent["queries"], prior_path.parent)
    validate_plan(plan, gaps, inherited)
    actual, stops = verify_records(folder, inherited, checked["queries"], gaps)
    verify_session(folder, state, prior, actual, stops, gaps)
    coverage = Counter(checked["queries"][base.query_id(q)]["status"] for q in plan)
    if state["query_status_counts"] != dict(coverage):
        raise ValueError("Incorrect terminal coverage counts")
    checked.update(plan=plan, gap_plan=gaps, parent_audit=parent)
    return checked


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "prior-receipt", "output"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--sdk-path")
    args = parser.parse_args(argv)
    config, receipt, slots, records, plan = initialize(args.config, args.prior_receipt, args.output)
    state = previous.run(config, receipt, slots, records, plan, args.sdk_path, result_handler=save_result)
    print(json.dumps({k: state.get(k) for k in ("status", "stop_reason", "session_used", "query_status_counts")}))
    return 0 if state["status"] in {"COMPLETE", "PARTIAL_SOURCE"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
