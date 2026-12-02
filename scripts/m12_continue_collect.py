"""Parent-accounted, four-process bounded continuation of the frozen M12 source.

Importing is offline. Only main() starts the optional anonymous BaoStock SDK.
The parent is the sole writer of cumulative counters and source/query receipts.
"""
from __future__ import annotations

import argparse
import copy
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import importlib
import json
import multiprocessing as mp
from multiprocessing.connection import wait
import os
from pathlib import Path
import socket
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import m12_collect as base

SCHEDULE = "MONTHLY_UNIVERSE_THEN_FOUR_CONTIGUOUS_DAILY_SHARDS"
RECOVERY_RECEIPT_SHA256 = "b91a3364abad08d045b491b8fb9e4d1e0781767212d7b2e56f0f75adb74c5c03"
RECOVERY_LEDGER_SHA256 = "b9d7e88356544ac5528b9f8bc3bfcfdf6a28aeaab5cdd6d7347f503cbd208f05"
RECOVERY_DEADLINE = "2026-12-01T21:10:46.203642Z"


def atomic_json(path, value):
    """Retry only a transient local replace lock; never repeat any source operation."""
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("wb") as stream:
        stream.write(base.encoded(value))
        stream.flush()
        os.fsync(stream.fileno())
    delays = (0.05, 0.1, 0.2, 0.4, 0.8, 1.6)
    for attempt in range(len(delays) + 1):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == len(delays):
                raise
            folder = path.parent.parent if path.parent.name == "queries" else path.parent
            base.append_json(folder / "LOCAL_IO_RETRIES.jsonl", {"at": base.now(), "path": str(path),
                             "retry": attempt + 1, "delay_seconds": delays[attempt], "operation": "os.replace"})
            time.sleep(delays[attempt])


def validate_continuation(config, frozen, frozen_hash, prior_hash):
    base.validate_config(frozen)
    if any(config.get(key) != value for key, value in frozen.items()):
        raise ValueError("Continuation cannot change frozen research/source fields")
    if (config.get("study_id") != frozen["study_id"] or config.get("base_config_sha256") != frozen_hash
            or config.get("prior_receipt_sha256") != prior_hash or config.get("max_workers") != 4
            or config.get("schedule") != SCHEDULE
            or config.get("exclude_query_ids") != ["daily_2017-01-26"]):
        raise ValueError("Explicit hash-bound four-worker continuation configuration required")
    if (type(config.get("wall_seconds")) not in {int, float} or not 0 < config["wall_seconds"] <= 14400
            or type(config.get("max_queries")) is not int or not 0 < config["max_queries"] <= 2539
            or config.get("limits") != frozen["limits"]):
        raise ValueError("Invalid frozen continuation budget or checkpoint")
    transport = frozen.get("transport", {})
    if (transport.get("idle_socket_seconds"), transport.get("message_deadline_seconds"),
            transport.get("normal_max_query_attempts")) != (25, 60, 2):
        raise ValueError("The reviewed 25-second idle/60-second message transport is required")


def shard_plan(plan, records, config):
    """Four immutable calendar partitions, independent of returns or worker speed."""
    daily = [q for q in plan if q["kind"] == "daily"]
    universes = [q for q in plan if q["kind"] == "universe"]
    slots = []
    for slot in range(4):
        jobs = universes[slot::4] + daily[len(daily) * slot // 4:len(daily) * (slot + 1) // 4]
        slots.append([q for q in jobs if (base.query_id(q) not in records or records[base.query_id(q)]["status"] == "NOT_ATTEMPTED")
                      and base.query_id(q) not in config["exclude_query_ids"]])
    # A fixed round-robin prefix determines a checkpoint before processes start.
    selected, position = [[] for _ in range(4)], 0
    while sum(map(len, selected)) < config["max_queries"]:
        added = False
        for slot in range(4):
            if position < len(slots[slot]) and sum(map(len, selected)) < config["max_queries"]:
                selected[slot].append(slots[slot][position])
                added = True
        if not added:
            break
        position += 1
    return selected


class Coordinator(base.Receipt):
    """Only this parent object changes cumulative accounting; children ask over pipes."""
    def __init__(self, output, state):
        super().__init__(output, state)
        self.pending = {}
        self.finished = set()

    def save(self):
        self.state["updated_at"] = base.now()
        if self.state is not None and "used" in self.state:
            baseline = self.state.get("session_start_used", {})
            self.state["session_used"] = {k: v - baseline.get(k, 0) for k, v in self.state["used"].items()}
            prior = self.state.get("prior_global_used", {})
            self.state["known_global_used"] = {k: self.state["used"][k] + prior.get(k, 0)
                                               for k in ("source_attempts", "saved_response_bytes")}
            if "charged_unarchived_response_bytes" in self.state:
                self.state["actually_archived_decoded_bytes"] = (self.state["used"]["saved_response_bytes"]
                                                                 - self.state["charged_unarchived_response_bytes"])
        atomic_json(self.path, self.state)

    def before_worker(self, worker_id, observable, query):
        if self.state.get("absolute_deadline"):
            try:
                remaining_wall_seconds(self.state["absolute_deadline"], 14400)
            except ValueError:
                self.state["stop_reason"] = "ORIGINAL_ABSOLUTE_DEADLINE"
                self.save()
                raise base.BudgetStop("Original absolute deadline reached")
        if observable not in {"connect", "send_msg"}:
            raise ValueError("Unknown SDK observable")
        if any(e["worker_id"] == worker_id for e in self.pending.values()):
            raise ValueError("A worker cannot have two source calls in flight")
        if self.state.get("stop_reason") or self.state.get("budget_stop"):
            raise base.BudgetStop(self.state.get("stop_reason") or self.state["budget_stop"])
        used, limits = self.state["used"], self.state["limits"]
        if used["source_attempts"] >= limits["source_attempts"]:
            self.state["budget_stop"] = "SOURCE_ATTEMPT_LIMIT"
        elif used["saved_response_bytes"] >= limits["saved_response_bytes"]:
            self.state["budget_stop"] = "SAVED_RESPONSE_BYTE_LIMIT"
        if self.state.get("budget_stop"):
            self.save()
            raise base.BudgetStop(self.state["budget_stop"])
        request_id = used["source_attempts"] + 1
        used["source_attempts"] = request_id
        used[observable] = used.get(observable, 0) + 1
        event = {"event": "START", "id": request_id, "worker_id": worker_id, "observable": observable,
                 "query": query, "started_at": base.now(), "status": "STARTED", "response_bytes": 0}
        self.pending[request_id] = event
        self.state["inflight"] = list(self.pending.values())
        self.save()
        base.append_json(self.ledger, event)  # fsync precedes the parent's grant/ACK.
        return request_id

    def complete_worker(self, worker_id, request_id, response=None, error=None, metrics=None, unknown=False):
        if request_id in self.finished or request_id not in self.pending:
            raise ValueError("Duplicate or unknown source completion")
        first = self.pending[request_id]
        if first["worker_id"] != worker_id:
            raise ValueError("Source completion belongs to another worker")
        body = response.encode("utf-8") if isinstance(response, str) else b""
        event = dict(first, event="END", ended_at=base.now(), status="ERROR" if error else "RETURNED",
                     response_bytes=len(body), error=error, socket_receive=metrics)
        if unknown:
            event["incomplete_response_bytes_unknown"] = True
            event.update(status="ERROR_UNKNOWN", response_bytes=None)
            self.state["incomplete_response_bytes_unknown"] = True
        if body:
            event.update(raw_path=f"decoded_responses/{request_id:06d}.txt", sha256=base.digest(body))
        self.state["used"]["saved_response_bytes"] += len(body)
        self.pending.pop(request_id)
        self.finished.add(request_id)
        self.state["inflight"] = list(self.pending.values())
        if self.state["used"]["saved_response_bytes"] >= self.state["limits"]["saved_response_bytes"]:
            self.state["budget_stop"] = "SAVED_RESPONSE_BYTE_LIMIT"
        self.save()  # Charge actual bytes even when already in-flight messages exceed the cap.
        if body:
            base.immutable(self.output / event["raw_path"], body)
        base.append_json(self.ledger, event)


class PipeReceipt:
    wrap = base.safety.Receipt.wrap

    def __init__(self, pipe, sdk_hash):
        self.pipe, self.context, self.last_call, self.socket_context = pipe, {}, None, None
        self.state = {"used": {"source_attempts": 0, "saved_response_bytes": 0}, "sdk_source_sha256": sdk_hash}

    def save(self):
        pass  # Only the parent owns persistent accounting.

    def exchange(self, message):
        self.pipe.send(message)
        if not self.pipe.poll(30):
            raise base.BudgetStop("Coordinator acknowledgement timeout; no further source calls")
        answer = self.pipe.recv()
        if not answer.get("ok"):
            raise base.BudgetStop(answer.get("error", "Coordinator stopped"))
        return answer

    def before(self, observable):
        answer = self.exchange({"type": "BEFORE", "observable": observable, "query": dict(self.context)})
        self.state["used"]["source_attempts"] += 1
        self.state["used"][observable] = self.state["used"].get(observable, 0) + 1
        return answer["id"]

    def completed(self, request_id, response=None, error=None):
        current = getattr(self.socket_context, "default_socket", None)
        metrics = current.metrics() if isinstance(current, base.GuardSocket) else None
        self.exchange({"type": "END", "id": request_id, "response": response, "error": error, "metrics": metrics})


def source_worker(pipe, worker_id, sdk_path, output, expected_sdk_hash):
    """One SDK global state per spawned process; every transport call is parent-authorized."""
    with (Path(output) / f"SDK_DIAGNOSTICS_{worker_id}.txt").open("x", encoding="utf-8", buffering=1) as log:
        with redirect_stdout(log), redirect_stderr(log):
            receipt, sdk, logged_in = None, None, False
            try:
                if sdk_path:
                    sys.path.insert(0, str(Path(sdk_path).resolve()))
                sdk = importlib.import_module("baostock")
                identity = base.safety.sdk_identity(sdk)
                package = Path(sdk.__file__).parent
                hashes = {p.relative_to(package).as_posix(): base.digest(p.read_bytes()) for p in sorted(package.rglob("*.py"))}
                sdk_hash = base.digest(base.encoded(hashes))
                if sdk_hash != expected_sdk_hash:
                    raise ValueError("SDK source differs from the verified sample")
                context = importlib.import_module("baostock.common.context")
                if getattr(context, "apiKey", "0") != "0":
                    raise ValueError("Only default anonymous source access is allowed")
                sock = importlib.import_module("baostock.util.socketutil")
                receipt = PipeReceipt(pipe, sdk_hash)
                receipt.socket_context = context
                send, connect = sock.send_msg, sock.SocketUtil.connect
                sock.send_msg = receipt.wrap(send, "send_msg")

                def guarded_connect(*args, **kwargs):
                    result = connect(*args, **kwargs)
                    if context.default_socket is not None:
                        context.default_socket = base.GuardSocket(context.default_socket, 25, 60)
                    return result

                sock.SocketUtil.connect = receipt.wrap(guarded_connect, "connect")
                socket.setdefaulttimeout(25)
                receipt.context = {"kind": "login", "authentication": "SDK_DEFAULT_ANONYMOUS"}
                login = sdk.login()
                if str(login.error_code) != "0":
                    raise base.ReceiveFailure("Anonymous login failed")
                logged_in = True
                pipe.send({"type": "READY", "sdk_identity": identity, "sdk_source_sha256": sdk_hash})
                needs_reconnect = False
                while True:
                    command = pipe.recv()
                    if command["type"] == "STOP":
                        break
                    if command["type"] != "JOB":
                        raise ValueError("Unknown coordinator command")
                    query, attempt = command["query"], command["attempt"]
                    base.validate_query(query)
                    if needs_reconnect:
                        base.safety.reconnect(sdk, receipt, context)
                    payload = base.query_once(sdk, query, receipt, attempt)
                    needs_reconnect = payload["retryable"]
                    pipe.send({"type": "RESULT", "payload": payload})
            except Exception as exc:
                try:
                    pipe.send({"type": "WORKER_ERROR", "error_type": type(exc).__name__, "error": str(exc)})
                except (BrokenPipeError, EOFError, OSError):
                    pass
            finally:
                if logged_in and receipt:
                    try:
                        receipt.context = {"kind": "logout"}
                        sdk.logout()
                    except Exception:
                        pass
                try:
                    pipe.send({"type": "DONE"})
                except (BrokenPipeError, EOFError, OSError):
                    pass
                pipe.close()


def initialize(config_path, continuation_path, calendar_path, prior_path, output):
    frozen_bytes, continuation_bytes = Path(config_path).read_bytes(), Path(continuation_path).read_bytes()
    frozen, config = json.loads(frozen_bytes), json.loads(continuation_bytes)
    prior_path = Path(prior_path).resolve()
    prior_bytes = prior_path.read_bytes()
    validate_continuation(config, frozen, base.digest(frozen_bytes), base.digest(prior_bytes))
    prior, _, records, old_config, _ = base._inherit(prior_path, base.digest(frozen_bytes), frozen, "full")
    if prior.get("incomplete_response_bytes_unknown") or prior.get("inflight"):
        raise ValueError("An unresolved prior response cannot silently reset byte accounting")
    for key in config["exclude_query_ids"]:
        if key not in records or len(records[key].get("attempts", [])) != 3:
            raise ValueError("The isolated legacy date must retain its three exhausted attempts")
        records[key].update(prior_status=records[key]["status"], status="ISOLATED_EXHAUSTED",
                            isolation_reason="REGISTERED_LOCAL_GAP_NO_FOURTH_QUERY")
    sessions, calendar_hash = base.load_calendar(calendar_path, frozen["calendar_sha256"])
    plan = base.query_plan(frozen, sessions, "full")
    slots = shard_plan(plan, records, config)
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    (output / "queries").mkdir()
    for name, data in (("CONFIG.json", frozen_bytes), ("CONTINUATION_CONFIG.json", continuation_bytes),
                       ("PRIOR_RECEIPT.json", prior_bytes), ("PRIOR_CONFIG.json", old_config),
                       ("QUERY_PLAN.json", base.encoded(plan)), ("SHARD_PLAN.json", base.encoded(slots))):
        base.immutable(output / name, data)
    for key, record in records.items():
        atomic_json(output / "queries" / (key + ".json"), record)
    state = {"schema_version": "m12-source-receipt-continuation-1.0", "study_id": frozen["study_id"],
             "stage": "full", "collection_mode": "BOUNDED_PARTIAL_SOURCE_CONTINUATION", "status": "REGISTERED",
             "started_at": base.now(), "ended_at": None, "config_sha256": base.digest(frozen_bytes),
             "continuation_config_sha256": base.digest(continuation_bytes), "calendar_sha256": calendar_hash,
             "query_plan_sha256": base.digest(base.encoded(plan)), "shard_plan_sha256": base.digest(base.encoded(slots)),
             "planned_query_count": len(plan), "scheduled_query_count": sum(map(len, slots)),
             "limits": frozen["limits"], "used": copy.deepcopy(prior["used"]),
             "session_start_used": copy.deepcopy(prior["used"]), "prior_global_used": frozen["prior_global_used"],
             "prior_receipt": {"path": str(prior_path), "sha256": base.digest(prior_bytes), "archived_copy": "PRIOR_RECEIPT.json"},
             "prior_config": {"path": str(prior_path.parent / "CONFIG.json"), "sha256": base.digest(old_config), "archived_copy": "PRIOR_CONFIG.json"},
             "sdk_source_sha256": prior["sdk_source_sha256"], "transport_failure_streak": prior.get("transport_failure_streak", 0),
             "collector_source_sha256": base.digest(Path(__file__).read_bytes()),
             "base_collector_source_sha256": base.digest(Path(base.__file__).read_bytes()),
             "max_workers": 4, "inflight": [], "wire_bytes": None, "wire_accounting": "UNKNOWN",
             "byte_semantics": "Actual decoded UTF-8 send_msg responses, including already-inflight overage",
             "performance_evidence": False, "synthetic": False,
             "prior_terminal_failures": [key for key, r in records.items() if r["status"] != "SUCCESS"]}
    receipt = Coordinator(output, state)
    receipt.save()
    return config, receipt, slots, records, plan


def verify_engineering_accounting(receipt_path, state, events, authorization):
    """A narrow exception certificate, not a fabricated completion or repaired ledger."""
    if (base.digest(Path(receipt_path).read_bytes()) != RECOVERY_RECEIPT_SHA256
            or authorization.get("failure_receipt_sha256") != RECOVERY_RECEIPT_SHA256
            or authorization.get("failure_ledger_sha256") != RECOVERY_LEDGER_SHA256
            or authorization.get("missing_end_request_id") != 1965
            or authorization.get("charged_unarchived_response_bytes") != 88
            or datetime.fromisoformat(authorization.get("absolute_deadline", "")).astimezone(timezone.utc) != datetime.fromisoformat(RECOVERY_DEADLINE.replace("Z", "+00:00"))
            or state.get("stop_reason") != "COORDINATOR_ERROR" or state.get("error_type") != "PermissionError"
            or "[WinError 5]" not in state.get("error", "")
            or state.get("used") != {"connect": 131, "saved_response_bytes": 823889729,
                                     "send_msg": 1834, "source_attempts": 1965}):
        raise ValueError("Engineering recovery is limited to the registered WinError5 archive")
    for registration_key, state_key in (("failure_artifact_index_sha256", "artifact_index_sha256"),
            ("config_sha256", "config_sha256"), ("continuation_config_sha256", "continuation_config_sha256"),
            ("original_shard_plan_sha256", "shard_plan_sha256"), ("query_plan_sha256", "query_plan_sha256"),
            ("original_started_at", "started_at"), ("expected_used", "used")):
        if authorization.get(registration_key) != state[state_key]:
            raise ValueError("Engineering registration does not bind the original archive")
    if (authorization.get("only_query_status") != "NOT_ATTEMPTED" or authorization.get("expected_unattempted_count") != 1199
            or authorization.get("recovery_attempt_limit") != 1
            or any(authorization.get(flag) is not False for flag in ("new_limits", "allow_retry_failed", "allow_retry_interrupted",
                                                                    "allow_rewrite_original", "financial_or_signal_results_observed"))):
        raise ValueError("Engineering registration expands the authorized recovery")
    original_start = datetime.fromisoformat(state["started_at"])
    original_deadline = datetime.fromisoformat(authorization["absolute_deadline"])
    if (original_deadline - original_start).total_seconds() != 14400:
        raise ValueError("Engineering recovery cannot extend the original four-hour deadline")
    starts = [e for e in events if e["event"] == "START"]
    ends = [e for e in events if e["event"] == "END"]
    unknown_ids = sorted(e["id"] for e in ends if e.get("incomplete_response_bytes_unknown"))
    if unknown_ids != [1961, 1962, 1963] or authorization.get("known_unknown_end_ids") != unknown_ids:
        raise ValueError("Registered unknown unfinished responses must remain explicit")
    start_map, end_ids = {e["id"]: e for e in starts}, [e["id"] for e in ends]
    if ([e["id"] for e in starts] != list(range(78, 1966)) or len(end_ids) != len(set(end_ids))
            or set(start_map) - set(end_ids) != {1965} or set(end_ids) - set(start_map)):
        raise ValueError("Engineering exception requires exactly the sole unclosed request1965")
    missing = start_map[1965]
    if (missing["worker_id"] != 0 or missing["observable"] != "send_msg"
            or missing["query"] != {"authentication": "SDK_DEFAULT_ANONYMOUS", "kind": "reconnect_login"}):
        raise ValueError("Unclosed request is not the registered anonymous reconnect response")
    baseline = state["session_start_used"]
    ancestor = state["prior_receipt"]
    ancestor_raw = (Path(receipt_path).parent / ancestor["archived_copy"]).read_bytes()
    if (base.digest(ancestor_raw) != ancestor["sha256"] or base.digest(Path(ancestor["path"]).read_bytes()) != ancestor["sha256"]
            or json.loads(ancestor_raw)["used"] != baseline):
        raise ValueError("Engineering recovery ancestor accounting mismatch")
    for event in ends:
        first = start_map[event["id"]]
        if (event["query"] != first["query"] or event["observable"] != first["observable"]
                or type(event["response_bytes"]) is not int or event["response_bytes"] < 0):
            raise ValueError("Engineering recovery completion mismatch")
    for observable in ("connect", "send_msg"):
        if state["used"][observable] != baseline[observable] + sum(e["observable"] == observable for e in starts):
            raise ValueError("Engineering recovery observable consumption mismatch")
    if baseline["saved_response_bytes"] + sum(e["response_bytes"] for e in ends) + 88 != state["used"]["saved_response_bytes"]:
        raise ValueError("Charged but unarchived response must be exactly88 bytes")


def verify_archive(receipt_path, *, reconciliation=None):
    """Offline integrity/accounting audit; unknown unfinished body sizes remain explicit."""
    receipt_path = Path(receipt_path).resolve()
    raw = receipt_path.read_bytes()
    state = json.loads(raw)
    folder = receipt_path.parent
    if state.get("status") in {"REGISTERED", "RUNNING"} or state.get("inflight"):
        raise ValueError("Only a terminal archive can be audited")
    already_verified = set()
    if state.get("reconciliation"):
        certificate = state["reconciliation"]
        certificate_bytes = (folder / certificate["path"]).read_bytes()
        if base.digest(certificate_bytes) != certificate["sha256"]:
            raise ValueError("Recovery reconciliation certificate hash mismatch")
        authorization = json.loads(certificate_bytes)
        prior_ref = state["prior_receipt"]
        checked = verify_recoverable_archive(prior_ref["path"], authorization)
        previous = checked["state"]
        if (prior_ref["sha256"] != checked["receipt_sha256"] or certificate["failure_receipt_sha256"] != checked["receipt_sha256"]
                or state.get("original_sample_receipt") != previous["prior_receipt"]
                or state.get("absolute_deadline") != authorization["absolute_deadline"]
                or state.get("original_started_at") != previous["started_at"]
                or state.get("charged_unarchived_response_bytes") != 88 or not state.get("incomplete_response_bytes_unknown")
                or any(state.get(key) != previous.get(key) for key in ("config_sha256", "continuation_config_sha256",
                       "calendar_sha256", "query_plan_sha256", "limits", "sdk_source_sha256"))):
            raise ValueError("Recovery ancestry, deadline or retained consumption mismatch")
        original_slots_bytes = (folder / "ORIGINAL_SHARD_PLAN.json").read_bytes()
        if base.digest(original_slots_bytes) != previous["shard_plan_sha256"]:
            raise ValueError("Recovery original shard plan hash mismatch")
        slots = recovery_slots(json.loads(original_slots_bytes), checked["queries"], authorization)
        if base.digest(base.encoded(slots)) != state["shard_plan_sha256"]:
            raise ValueError("Recovery dispatched outside original unattempted shard ownership")
        for record in checked["queries"].values():
            for part in [record] + record.get("attempts", []):
                for path_key, hash_key in (("raw_path", "sha256"), ("projected_path", "projected_sha256")):
                    if part.get(path_key):
                        path = (Path(prior_ref["path"]).parent / part[path_key]).resolve()
                        already_verified.add((str(path), part[hash_key]))
    for filename, key in (("CONFIG.json", "config_sha256"), ("CONTINUATION_CONFIG.json", "continuation_config_sha256"),
                          ("QUERY_PLAN.json", "query_plan_sha256"), ("SHARD_PLAN.json", "shard_plan_sha256"),
                          ("COVERAGE.json", "coverage_sha256")):
        if base.digest((folder / filename).read_bytes()) != state[key]:
            raise ValueError("Archive configuration/plan/coverage hash mismatch")
    index_bytes = (folder / state["artifact_index_path"]).read_bytes()
    if base.digest(index_bytes) != state["artifact_index_sha256"]:
        raise ValueError("Archive artifact index hash mismatch")
    index = json.loads(index_bytes)
    reference = index["request_ledger"]
    if reconciliation and reference["sha256"] != RECOVERY_LEDGER_SHA256:
        raise ValueError("Engineering recovery ledger hash mismatch")
    events = []
    if reference["sha256"] is not None:
        ledger = (folder / reference["path"]).read_bytes()
        if base.digest(ledger) != reference["sha256"]:
            raise ValueError("Archive ledger hash mismatch")
        for line in ledger.splitlines():
            event = json.loads(line)
            if event["event"] == "END" and event["response_bytes"] is None:
                if not (event["status"] == "ERROR_UNKNOWN" and event.get("incomplete_response_bytes_unknown")
                        and state.get("incomplete_response_bytes_unknown")):
                    raise ValueError("Unknown byte accounting was not explicitly preserved")
                event["response_bytes"] = 0  # For summing KNOWN saved bytes only.
            if event.get("raw_path"):
                body = (folder / event["raw_path"]).read_bytes()
                if base.digest(body) != event["sha256"] or len(body) != event["response_bytes"]:
                    raise ValueError("Archive decoded response hash/byte mismatch")
            events.append(event)
    if reconciliation:
        verify_engineering_accounting(receipt_path, state, events, reconciliation)
    else:
        base.verify_accounting(receipt_path, state, events)
    records = {}
    for key, ref in index["queries"].items():
        data = (folder / ref["manifest_path"]).read_bytes()
        if base.digest(data) != ref["sha256"]:
            raise ValueError("Archive query manifest hash mismatch")
        item = json.loads(data)
        base.validate_query(item["query"])
        if key != base.query_id(item["query"]):
            raise ValueError("Archive query identity mismatch")
        for part in [item] + item.get("attempts", []):
            for path_key, hash_key in (("raw_path", "sha256"), ("projected_path", "projected_sha256")):
                if part.get(path_key):
                    path = (folder / part[path_key]).resolve()
                    if (str(path), part[hash_key]) not in already_verified and base.digest(path.read_bytes()) != part[hash_key]:
                        raise ValueError("Archive source/projection hash mismatch")
        records[key] = item
    coverage = json.loads((folder / "COVERAGE.json").read_bytes())
    plan = json.loads((folder / "QUERY_PLAN.json").read_bytes())
    if len(plan) != 2539 or set(coverage) != {base.query_id(q) for q in plan}:
        raise ValueError("Archive coverage must enumerate the complete 2539-query plan")
    if any(key not in records or records[key]["status"] != status for key, status in coverage.items()):
        raise ValueError("Archive coverage and query manifests disagree")
    unarchived = 88 if reconciliation else state.get("charged_unarchived_response_bytes", 0)
    return {"state": state, "queries": records, "receipt_sha256": base.digest(raw),
            "known_saved_bytes_verified": True, "unknown_incomplete_bytes": state.get("incomplete_response_bytes_unknown", False),
            "reconciliation_needed": bool(reconciliation), "charged_saved_bytes": state["used"]["saved_response_bytes"],
            "charged_unarchived_response_bytes": unarchived,
            "actually_archived_decoded_bytes": state["used"]["saved_response_bytes"] - unarchived}


def verify_recoverable_archive(receipt_path, manifest):
    authorization = json.loads(Path(manifest).read_bytes()) if isinstance(manifest, (str, Path)) else manifest
    return verify_archive(receipt_path, reconciliation=authorization)


def recovery_slots(original_slots, records, authorization):
    remaining = {key for key, record in records.items() if record["status"] == "NOT_ATTEMPTED"}
    slots = [[query for query in slot if base.query_id(query) in remaining] for slot in original_slots]
    scheduled = [base.query_id(query) for slot in slots for query in slot]
    if (len(original_slots) != 4 or len(scheduled) != len(set(scheduled))
            or set(scheduled) != remaining or len(scheduled) != authorization["expected_unattempted_count"]):
        raise ValueError("Recovery must preserve original shard ownership and all1199 unattempted queries")
    return slots


def remaining_wall_seconds(absolute_deadline, requested):
    deadline = datetime.fromisoformat(absolute_deadline.replace("Z", "+00:00"))
    if deadline.tzinfo is None:
        raise ValueError("Recovery deadline must be timezone-aware")
    remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
    if remaining <= 0:
        raise ValueError("The original collection deadline has passed; no recovery source calls allowed")
    return min(requested, remaining)


def recovery_output(prior_path, output):
    expected = (Path(prior_path).resolve().parent.parent / "continuation_recovery_v1").resolve()
    resolved = Path(output).resolve()
    if resolved != expected:
        raise ValueError("Only the unique registered recovery directory beside the failed archive is permitted")
    return resolved


def initialize_recovery(config_path, continuation_path, calendar_path, prior_path, output, manifest_path):
    authorization_bytes = Path(manifest_path).read_bytes()
    authorization = json.loads(authorization_bytes)
    remaining_wall_seconds(authorization["absolute_deadline"], 14400)
    prior_path = Path(prior_path).resolve()
    output = recovery_output(prior_path, output)
    checked = verify_recoverable_archive(prior_path, authorization)
    prior, records = checked["state"], copy.deepcopy(checked["queries"])
    frozen_bytes, continuation_bytes = Path(config_path).read_bytes(), Path(continuation_path).read_bytes()
    frozen, config = json.loads(frozen_bytes), json.loads(continuation_bytes)
    validate_continuation(config, frozen, base.digest(frozen_bytes), prior["prior_receipt"]["sha256"])
    if (base.digest(frozen_bytes) != prior["config_sha256"]
            or base.digest(continuation_bytes) != prior["continuation_config_sha256"]):
        raise ValueError("Recovery cannot change the original configurations")
    sessions, calendar_hash = base.load_calendar(calendar_path, frozen["calendar_sha256"])
    plan_bytes = (prior_path.parent / "QUERY_PLAN.json").read_bytes()
    plan = json.loads(plan_bytes)
    if plan != base.query_plan(frozen, sessions, "full"):
        raise ValueError("Recovery query plan differs from the frozen calendar")
    original_slots_bytes = (prior_path.parent / "SHARD_PLAN.json").read_bytes()
    slots = recovery_slots(json.loads(original_slots_bytes), records, authorization)
    for record in records.values():
        for part in [record] + record.get("attempts", []):
            for field in ("raw_path", "projected_path"):
                if part.get(field):
                    part[field] = str((prior_path.parent / part[field]).resolve())
    output.mkdir(parents=True, exist_ok=False)
    (output / "queries").mkdir()
    prior_bytes = prior_path.read_bytes()
    for name, data in (("CONFIG.json", frozen_bytes), ("CONTINUATION_CONFIG.json", continuation_bytes),
            ("PRIOR_RECEIPT.json", prior_bytes), ("PRIOR_CONFIG.json", frozen_bytes),
            ("QUERY_PLAN.json", plan_bytes), ("ORIGINAL_SHARD_PLAN.json", original_slots_bytes),
            ("SHARD_PLAN.json", base.encoded(slots)), ("RECONCILIATION.json", authorization_bytes)):
        base.immutable(output / name, data)
    for key, record in records.items():
        atomic_json(output / "queries" / (key + ".json"), record)
    state = copy.deepcopy(prior)
    for key in ("artifact_index_path", "artifact_index_sha256", "coverage_sha256", "query_status_counts", "stop_reason",
                "error_type", "error", "budget_stop", "worker_errors", "worker_sdk", "supervisor_pid"):
        state.pop(key, None)
    state.update(status="REGISTERED", started_at=base.now(), ended_at=None, collection_mode="REGISTERED_ENGINEERING_RECOVERY",
        original_started_at=prior["started_at"], absolute_deadline=authorization["absolute_deadline"],
        session_start_used=copy.deepcopy(prior["used"]), used=copy.deepcopy(prior["used"]), inflight=[],
        original_sample_receipt=copy.deepcopy(prior["prior_receipt"]),
        prior_receipt={"path": str(prior_path), "sha256": base.digest(prior_bytes), "archived_copy": "PRIOR_RECEIPT.json"},
        prior_config={"path": str(prior_path.parent / "CONFIG.json"), "sha256": base.digest(frozen_bytes), "archived_copy": "PRIOR_CONFIG.json"},
        original_shard_plan_sha256=base.digest(original_slots_bytes), shard_plan_sha256=base.digest(base.encoded(slots)),
        scheduled_query_count=sum(map(len, slots)), collector_source_sha256=base.digest(Path(__file__).read_bytes()),
        reconciliation={"path": "RECONCILIATION.json", "sha256": base.digest(authorization_bytes),
                        "failure_receipt_sha256": base.digest(prior_bytes)},
        byte_semantics="Cumulative charged decoded bytes include88 unarchived legacy response bytes; archived bytes reported separately; unfinished responses remain unknown",
        charged_unarchived_response_bytes=88, actually_archived_decoded_bytes=prior["used"]["saved_response_bytes"] - 88,
        incomplete_response_bytes_unknown=True)
    receipt = Coordinator(output, state)
    receipt.save()
    return config, receipt, slots, records, plan


def save_result(receipt, records, payload):
    query, attempt = payload["query"], payload["attempt"]
    base.validate_query(query)
    key = base.query_id(query)
    entry = records[key]
    if entry["status"] != "STARTED" or entry["attempt"] != attempt:
        raise ValueError("Worker result does not match its assigned query attempt")
    raw_path = f"attempts/{key}_{attempt}.json"
    item = {name: payload[name] for name in ("attempt", "status", "retryable", "row_count", "ended_at",
                                            "source_send_msg_calls", "query_attempt_consumed")}
    item.update(raw_path=raw_path, sha256=base.immutable(receipt.output / raw_path, base.encoded(payload)))
    entry.setdefault("attempts", []).append(item)
    entry.update(item)
    if payload["status"] == "SUCCESS":
        base.validate_response(query, payload["fields"], payload["rows"], payload.get("response_day"))
        if query["kind"] == "daily":
            positions = [payload["fields"].index(f) for f in base.PRICE_FIELDS]
            projection = {"source_raw_sha256": item["sha256"], "query": query, "fields": base.PRICE_FIELDS,
                          "rows": [[row[i] for i in positions] for row in payload["rows"]]}
            projected = f"projected/{key}.json"
            entry.update(projected_path=projected, projected_sha256=base.immutable(receipt.output / projected, base.encoded(projection)))
        receipt.state["transport_failure_streak"] = 0
    elif payload["retryable"]:
        receipt.state["transport_failure_streak"] += 1
    if receipt.state["transport_failure_streak"] >= 10:
        receipt.state["stop_reason"] = "TEN_CONSECUTIVE_TRANSPORT_FAILURES"
    authentication_lost = str(payload.get("error_code", "")) == "10001001"
    if authentication_lost:
        receipt.state["stop_reason"] = "SOURCE_AUTHENTICATION_LOST"
        receipt.state.setdefault("authentication_loss", {"query": query, "attempt": attempt,
            "error_code": "10001001", "response_sha256": item["sha256"]})
    atomic_json(receipt.output / "queries" / (key + ".json"), entry)
    receipt.save()
    return not authentication_lost and payload["retryable"] and attempt < 2 and payload["query_attempt_consumed"]


def run(config, receipt, slots, records, plan, sdk_path, worker_target=source_worker, wall_seconds=None,
        result_handler=save_result):
    context = mp.get_context("spawn")
    workers, positions, assigned, waiting = {}, [0] * 4, {}, set()
    effective_wall = config["wall_seconds"] if wall_seconds is None else wall_seconds
    if not 0 < effective_wall <= config["wall_seconds"]:
        raise ValueError("Runtime wall time may only shorten the registered deadline")
    if receipt.state.get("absolute_deadline"):
        effective_wall = remaining_wall_seconds(receipt.state["absolute_deadline"], effective_wall)
    deadline = time.monotonic() + effective_wall
    receipt.state.update(status="RUNNING", supervisor_pid=os.getpid(), wall_seconds=config["wall_seconds"],
                         effective_wall_seconds=effective_wall)
    receipt.save()

    def dispatch(slot, pipe, retry=None):
        if receipt.state.get("stop_reason") or receipt.state.get("budget_stop"):
            pipe.send({"type": "STOP"})
            return
        if retry is None:
            if positions[slot] >= len(slots[slot]):
                pipe.send({"type": "STOP"})
                return
            if slots[slot][positions[slot]]["kind"] == "daily" and (
                    any(q["kind"] == "universe" for q, _ in assigned.values())
                    or any(any(q["kind"] == "universe" for q in slots[s][positions[s]:]) for s in range(4))):
                waiting.add(slot)
                return  # Global universe barrier, not only a per-slot ordering.
            query, attempt = slots[slot][positions[slot]], 1
            positions[slot] += 1
        else:
            query, attempt = retry
        key = base.query_id(query)
        entry = records.setdefault(key, {"query": query, "attempts": []})
        entry.update(status="STARTED", attempt=attempt, started_at=base.now(), worker_id=slot)
        assigned[slot] = (query, attempt)
        atomic_json(receipt.output / "queries" / (key + ".json"), entry)
        pipe.send({"type": "JOB", "query": query, "attempt": attempt})

    try:
        for slot in range(4):
            if not slots[slot]:
                continue
            parent, child = context.Pipe()
            process = context.Process(target=worker_target, args=(child, slot, str(sdk_path) if sdk_path else None,
                                                                 str(receipt.output), receipt.state["sdk_source_sha256"]))
            process.start()
            child.close()
            workers[slot] = (process, parent)
        while workers and time.monotonic() < deadline:
            if (time.monotonic() >= deadline - min(65, effective_wall / 2)
                    and not receipt.state.get("stop_reason")):
                receipt.state["stop_reason"] = "WALL_CLOCK_RESERVE_FOR_INFLIGHT"
                receipt.save()
            ready = wait([pipe for _, pipe in workers.values()], timeout=0.25)
            for slot, (process, pipe) in list(workers.items()):
                if pipe not in ready:
                    if not process.is_alive():
                        raise RuntimeError("Worker exited without a terminal receipt")
                    continue
                message = pipe.recv()
                kind = message["type"]
                if kind == "BEFORE":
                    try:
                        query = message["query"]
                        if query.get("kind") in {"daily", "universe"}:
                            current, attempt = assigned[slot]
                            if query != dict(current, attempt=attempt):
                                raise ValueError("Worker attempted an unassigned source query")
                        elif query.get("kind") not in {"login", "logout", "reconnect_login"}:
                            raise ValueError("Worker attempted an unregistered source operation")
                        request_id = receipt.before_worker(slot, message["observable"], query)
                        pipe.send({"ok": True, "id": request_id})
                    except base.BudgetStop as exc:
                        pipe.send({"ok": False, "error": str(exc)})
                elif kind == "END":
                    receipt.complete_worker(slot, message["id"], message.get("response"), message.get("error"), message.get("metrics"))
                    pipe.send({"ok": True})
                elif kind == "READY":
                    if message["sdk_source_sha256"] != receipt.state["sdk_source_sha256"]:
                        raise ValueError("Unverified worker SDK")
                    receipt.state.setdefault("worker_sdk", {})[str(slot)] = message["sdk_identity"]
                    receipt.save()
                    dispatch(slot, pipe)
                elif kind == "RESULT":
                    payload = message["payload"]
                    if (payload["query"], payload["attempt"]) != assigned[slot]:
                        raise ValueError("Worker returned another slot's query")
                    retry = result_handler(receipt, records, payload)
                    assigned.pop(slot)
                    dispatch(slot, pipe, (payload["query"], payload["attempt"] + 1) if retry else None)
                elif kind == "WORKER_ERROR":
                    receipt.state.setdefault("worker_errors", []).append(dict(message, worker_id=slot))
                    receipt.state["stop_reason"] = "WORKER_ERROR"
                    receipt.save()
                elif kind == "DONE":
                    process.join(timeout=5)
                    pipe.close()
                    workers.pop(slot)
                else:
                    raise ValueError("Unknown worker message")
            for slot in list(waiting):
                if slot in workers:
                    waiting.remove(slot)
                    dispatch(slot, workers[slot][1])
    except Exception as exc:
        receipt.state.update(stop_reason="COORDINATOR_ERROR", error_type=type(exc).__name__, error=str(exc))
    finally:
        for slot, (process, pipe) in workers.items():
            if process.is_alive():
                process.kill()
            process.join(timeout=5)
            pipe.close()
        for request_id, event in list(receipt.pending.items()):
            receipt.complete_worker(event["worker_id"], request_id, error="WORKER_INTERRUPTED", unknown=True)
        for slot, (query, attempt) in assigned.items():
            entry = records[base.query_id(query)]
            if entry["status"] == "STARTED":
                entry.update(status="INTERRUPTED", retryable=False, ended_at=base.now())
                atomic_json(receipt.output / "queries" / (base.query_id(query) + ".json"), entry)
        coverage = {base.query_id(q): records.get(base.query_id(q), {}).get("status", "NOT_ATTEMPTED") for q in plan}
        for query in plan:
            key = base.query_id(query)
            if key not in records:
                entry = {"query": query, "status": "NOT_ATTEMPTED", "attempts": [], "raw_path": None,
                         "sha256": None, "row_count": None,
                         "reason": receipt.state.get("budget_stop") or receipt.state.get("stop_reason") or "FIXED_CHECKPOINT"}
                records[key] = entry
                atomic_json(receipt.output / "queries" / (key + ".json"), entry)
        base.immutable(receipt.output / "COVERAGE.json", base.encoded(coverage))
        counts = {status: sum(v == status for v in coverage.values()) for status in set(coverage.values())}
        receipt.state.update(status="COMPLETE" if counts.get("SUCCESS", 0) == len(plan) else "PARTIAL_SOURCE",
                             query_status_counts=counts, ended_at=base.now(),
                             coverage_sha256=base.digest((receipt.output / "COVERAGE.json").read_bytes()))
        receipt.save()
        base.finish_index(receipt)
    return receipt.state


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "continuation-config", "calendar", "prior-receipt", "output"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--sdk-path")
    parser.add_argument("--wall-seconds", type=float, help="May shorten, never expand the registered wall limit")
    parser.add_argument("--engineering-recovery-manifest", help="Explicit hash-bound registration for the sole WinError5 recovery")
    args = parser.parse_args(argv)
    if args.engineering_recovery_manifest:
        config, receipt, slots, records, plan = initialize_recovery(args.config, args.continuation_config, args.calendar,
            args.prior_receipt, args.output, args.engineering_recovery_manifest)
    else:
        config, receipt, slots, records, plan = initialize(args.config, args.continuation_config, args.calendar,
                                                         args.prior_receipt, args.output)
    state = run(config, receipt, slots, records, plan, args.sdk_path, wall_seconds=args.wall_seconds)
    print(json.dumps({"status": state["status"], "used": state["used"], "query_status_counts": state["query_status_counts"],
                      "output": str(receipt.output)}, ensure_ascii=False))
    return 0 if state["status"] in {"COMPLETE", "PARTIAL_SOURCE"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
