"""Parent-accounted, four-process bounded continuation of the frozen M12 source.

Importing is offline. Only main() starts the optional anonymous BaoStock SDK.
The parent is the sole writer of cumulative counters and source/query receipts.
"""
from __future__ import annotations

import argparse
import copy
from contextlib import redirect_stderr, redirect_stdout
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

    def before_worker(self, worker_id, observable, query):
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
        base.atomic_json(output / "queries" / (key + ".json"), record)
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


def verify_archive(receipt_path):
    """Offline integrity/accounting audit; unknown unfinished body sizes remain explicit."""
    receipt_path = Path(receipt_path).resolve()
    raw = receipt_path.read_bytes()
    state = json.loads(raw)
    folder = receipt_path.parent
    if state.get("status") in {"REGISTERED", "RUNNING"} or state.get("inflight"):
        raise ValueError("Only a terminal archive can be audited")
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
                    if base.digest(path.read_bytes()) != part[hash_key]:
                        raise ValueError("Archive source/projection hash mismatch")
        records[key] = item
    coverage = json.loads((folder / "COVERAGE.json").read_bytes())
    plan = json.loads((folder / "QUERY_PLAN.json").read_bytes())
    if len(plan) != 2539 or set(coverage) != {base.query_id(q) for q in plan}:
        raise ValueError("Archive coverage must enumerate the complete 2539-query plan")
    if any(key not in records or records[key]["status"] != status for key, status in coverage.items()):
        raise ValueError("Archive coverage and query manifests disagree")
    return {"state": state, "queries": records, "receipt_sha256": base.digest(raw),
            "known_saved_bytes_verified": True, "unknown_incomplete_bytes": state.get("incomplete_response_bytes_unknown", False)}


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
    base.atomic_json(receipt.output / "queries" / (key + ".json"), entry)
    receipt.save()
    return payload["retryable"] and attempt < 2 and payload["query_attempt_consumed"]


def run(config, receipt, slots, records, plan, sdk_path, worker_target=source_worker, wall_seconds=None):
    context = mp.get_context("spawn")
    workers, positions, assigned, waiting = {}, [0] * 4, {}, set()
    effective_wall = config["wall_seconds"] if wall_seconds is None else wall_seconds
    if not 0 < effective_wall <= config["wall_seconds"]:
        raise ValueError("Runtime wall time may only shorten the registered deadline")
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
        base.atomic_json(receipt.output / "queries" / (key + ".json"), entry)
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
            if time.monotonic() >= deadline - min(65, effective_wall / 2):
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
                    retry = save_result(receipt, records, payload)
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
                base.atomic_json(receipt.output / "queries" / (base.query_id(query) + ".json"), entry)
        coverage = {base.query_id(q): records.get(base.query_id(q), {}).get("status", "NOT_ATTEMPTED") for q in plan}
        for query in plan:
            key = base.query_id(query)
            if key not in records:
                entry = {"query": query, "status": "NOT_ATTEMPTED", "attempts": [], "raw_path": None,
                         "sha256": None, "row_count": None,
                         "reason": receipt.state.get("budget_stop") or receipt.state.get("stop_reason") or "FIXED_CHECKPOINT"}
                records[key] = entry
                base.atomic_json(receipt.output / "queries" / (key + ".json"), entry)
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
    args = parser.parse_args(argv)
    config, receipt, slots, records, plan = initialize(args.config, args.continuation_config, args.calendar,
                                                     args.prior_receipt, args.output)
    state = run(config, receipt, slots, records, plan, args.sdk_path, wall_seconds=args.wall_seconds)
    print(json.dumps({"status": state["status"], "used": state["used"], "query_status_counts": state["query_status_counts"],
                      "output": str(receipt.output)}, ensure_ascii=False))
    return 0 if state["status"] in {"COMPLETE", "PARTIAL_SOURCE"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
