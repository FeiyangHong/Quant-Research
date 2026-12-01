"""Bounded M12 daily-market collector. Importing this module makes no requests.

Only the root-run CLI opens the optional anonymous SDK. A sample receipt and
an explicit hash-bound gate are required before the full collection stage.
"""
from __future__ import annotations

import argparse
import copy
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
import importlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import m11_collect as safety

SAMPLE_DATES = ["2015-01-05", "2016-01-04", "2017-01-26", "2018-11-16",
                "2020-07-31", "2022-04-08", "2023-07-18", "2024-12-31"]
PRICE_FIELDS = ["date", "code", "open", "high", "low", "close", "preclose", "volume", "amount",
                "adjustflag", "tradestatus", "pctChg", "isST"]
MAX_ROWS = 20000
now, encoded, digest = safety.now, safety.encoded, safety.digest
immutable, atomic_json, append_json = safety.immutable, safety.atomic_json, safety.append_json
BudgetStop, ReceiveFailure = safety.BudgetStop, safety.ReceiveFailure


def validate_config(config):
    if config.get("study_id") != "M12_MARKET_PRICE_VOLUME_V1":
        raise ValueError("Frozen M12 study ID required")
    if config.get("source") != "BaoStock" or config.get("sdk_version") != "0.9.4":
        raise ValueError("BaoStock distribution 0.9.4 required")
    if config.get("start") != "2015-01-01" or config.get("end") != "2024-12-31":
        raise ValueError("Explicit frozen 2015-2024 bounds required; final holdout is closed")
    if config.get("sample_dates") != SAMPLE_DATES:
        raise ValueError("The eight sample dates cannot change")
    for name in ("holdout_open", "paper_live", "real_accounts_authorized"):
        if config.get(name) is not False:
            raise ValueError("Holdout, paper/live, and account permissions must stay false")
    limits = config.get("limits", {})
    for key, cap in (("source_attempts", 3192), ("sample_source_attempts", 96),
                     ("saved_response_bytes", 3 * 1024 ** 3)):
        if type(limits.get(key)) is not int or not 0 < limits[key] <= cap:
            raise ValueError("Invalid frozen limit: " + key)
    transport = config.get("transport")
    if transport is not None:
        retry = transport.get("prior_timeout_retry", {})
        if (set(transport) != {"idle_socket_seconds", "message_deadline_seconds", "normal_max_query_attempts", "prior_timeout_retry"}
                or transport.get("idle_socket_seconds") != 25 or transport.get("message_deadline_seconds") != 60
                or transport.get("normal_max_query_attempts") != 2
                or set(retry) != {"prior_receipt_sha256", "query_ids", "max_total_query_attempts"}
                or retry.get("query_ids") != ["daily_" + day for day in SAMPLE_DATES[:6]]
                or retry.get("max_total_query_attempts") != 3
                or not re.fullmatch(r"[0-9a-f]{64}", str(retry.get("prior_receipt_sha256", "")))):
            raise ValueError("Only the registered 25s/60s transport correction is supported")
    if limits["sample_source_attempts"] > 56 and transport is None:
        raise ValueError("Larger sample cap requires the registered transport correction")
    prior = config.get("prior_global_used", {})
    if prior.get("source_attempts") != 186 or prior.get("saved_response_bytes") != 44148293:
        raise ValueError("Existing global consumption must not reset")


def load_calendar(path, expected_hash):
    raw = Path(path).read_bytes()
    if digest(raw) != expected_hash:
        raise ValueError("Frozen calendar hash mismatch")
    payload = json.loads(raw)
    sessions = payload.get("trading_dates", [])
    if payload.get("synthetic") is not False or not isinstance(sessions, list):
        raise ValueError("Previously verified real-derived calendar required")
    observed = set()
    for day in sessions:
        if date.fromisoformat(day).isoformat() != day or not "2015-01-01" <= day <= "2024-12-31" or day in observed:
            raise ValueError("Invalid, duplicate or post-2024 calendar date")
        observed.add(day)
    if len(sessions) != 2431 or not set(SAMPLE_DATES) <= set(sessions):
        raise ValueError("Expected 2431 frozen sessions and all sample dates")
    if sessions != sorted(sessions):
        raise ValueError("Verified calendar must be sorted")
    return sessions, digest(raw)


def query_id(query):
    return query["kind"] + "_" + query["date"]


def query_plan(config, sessions, stage):
    validate_config(config)
    if stage == "sample":
        return [{"kind": kind, "date": day} for day in SAMPLE_DATES for kind in ("daily", "universe")]
    if stage != "full":
        raise ValueError("stage must be sample or full")
    month_ends = {}
    for day in sessions:
        if "2016-01-01" <= day <= "2024-12-31":
            month_ends[day[:7]] = day
    if len(month_ends) != 108:
        raise ValueError("Expected 108 research month-end snapshots")
    return ([{"kind": "daily", "date": day} for day in sessions] +
            [{"kind": "universe", "date": day} for day in sorted(month_ends.values())])


def validate_query(query):
    day = query.get("date")
    if (set(query) != {"kind", "date"} or query["kind"] not in {"daily", "universe"}
            or not isinstance(day, str) or date.fromisoformat(day).isoformat() != day
            or not "2015-01-01" <= day <= "2024-12-31"):
        raise ValueError("Only explicitly dated pre-2025 daily/universe queries are allowed")


class Receipt(safety.Receipt):
    """Reuse the M11 counted call wrapper with compact state and append-only events."""

    def __init__(self, output, state=None):
        super().__init__(output, state)
        self.ledger = self.output / "REQUESTS.jsonl"
        self.socket_context = None

    def before(self, observable):
        limits, used = self.state["limits"], self.state["used"]
        cap = min(limits["source_attempts"], limits["sample_source_attempts"]) if self.state["stage"] == "sample" else limits["source_attempts"]
        if self.state.get("budget_stop"):
            raise BudgetStop(self.state["budget_stop"])
        reason = None
        if used["source_attempts"] >= cap:
            reason = "SOURCE_ATTEMPT_LIMIT"
        elif used["saved_response_bytes"] >= limits["saved_response_bytes"]:
            reason = "SAVED_RESPONSE_BYTE_LIMIT"
        if reason:
            self.state["budget_stop"] = reason
            self.save()
            raise BudgetStop(reason)
        request_id = used["source_attempts"] + 1
        used["source_attempts"] = request_id
        used[observable] = used.get(observable, 0) + 1
        event = {"event": "START", "id": request_id, "observable": observable,
                 "query": dict(self.context), "started_at": now(), "status": "STARTED", "response_bytes": 0}
        self.state["last_request"] = event
        self.save()
        append_json(self.ledger, event)
        return request_id

    def completed(self, request_id, response=None, error=None):
        previous = self.state["last_request"]
        if previous["id"] != request_id or previous["status"] != "STARTED":
            raise RuntimeError("Source response must be accounted exactly once")
        data = response.encode("utf-8") if isinstance(response, str) else b""
        event = dict(previous, event="END", ended_at=now(), status="ERROR" if error else "RETURNED",
                     response_bytes=len(data), error=error)
        current_socket = getattr(self.socket_context, "default_socket", None)
        if previous["observable"] == "send_msg" and isinstance(current_socket, GuardSocket):
            event["socket_receive"] = current_socket.metrics()
        if data:
            event.update(raw_path=f"decoded_responses/{request_id:06d}.txt", sha256=digest(data))
        self.state["used"]["saved_response_bytes"] += len(data)
        overage = self.state["used"]["saved_response_bytes"] > self.state["limits"]["saved_response_bytes"]
        if overage:
            self.state["budget_stop"] = "SAVED_RESPONSE_BYTE_LIMIT"
        self.state["last_request"] = event
        self.save()  # Actual bytes remain charged even if the response exceeds the cap.
        if data:
            immutable(self.output / event["raw_path"], data)
        append_json(self.ledger, event)
        if overage:
            raise BudgetStop("Decoded response overage preserved; no further source call")

    def save(self):
        if self.state is not None and "used" in self.state:
            before = self.state.get("session_start_used", {})
            self.state["session_used"] = {k: v - before.get(k, 0) for k, v in self.state["used"].items()}
            prior = self.state.get("prior_global_used", {})
            self.state["known_global_used"] = {k: self.state["used"][k] + prior.get(k, 0)
                                               for k in ("source_attempts", "saved_response_bytes")}
        super().save()


def query_records(output):
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (Path(output) / "queries").glob("*.json")}


def finish_index(receipt):
    entries = {p.stem: {"manifest_path": p.relative_to(receipt.output).as_posix(), "sha256": digest(p.read_bytes())}
               for p in sorted((receipt.output / "queries").glob("*.json"))}
    ledger_hash = digest(receipt.ledger.read_bytes()) if receipt.ledger.exists() else None
    index = {"queries": entries, "request_ledger": {"path": "REQUESTS.jsonl", "sha256": ledger_hash}}
    path = receipt.output / "ARTIFACT_INDEX.json"
    if not path.exists():
        immutable(path, encoded(index))
    elif json.loads(path.read_text(encoding="utf-8")) != index:
        raise ValueError("Final artifact index cannot change")
    receipt.state.update(artifact_index_path=path.name, artifact_index_sha256=digest(path.read_bytes()))
    receipt.save()


def compatible_amendment(prior, prior_hash, old_config, config, stage):
    """The sole registered cross-config continuation; all research fields stay fixed."""
    before, after = copy.deepcopy(old_config), copy.deepcopy(config)
    old_transport, new_transport = before.pop("transport", None), after.pop("transport", None)
    old_cap = before["limits"].pop("sample_source_attempts")
    new_cap = after["limits"].pop("sample_source_attempts")
    if (stage != "sample" or prior["stage"] != "sample" or before != after
            or old_transport is not None or new_transport is None or old_cap != 56 or new_cap != 96
            or new_transport["prior_timeout_retry"]["prior_receipt_sha256"] != prior_hash):
        raise ValueError("Only the hash-bound registered sample transport/cap amendment may change configuration")
    return {"prior_receipt_sha256": prior_hash, "prior_config_sha256": prior["config_sha256"],
            "sample_cap_before": old_cap, "sample_cap_after": new_cap,
            "retry_query_ids": new_transport["prior_timeout_retry"]["query_ids"],
            "reason": "Legacy 12-second message timeouts; no research parameter change"}


def verify_accounting(prior_path, prior, events):
    """Reconcile cumulative counters to the ancestor and this session's durable ledger."""
    base = prior.get("session_start_used", {})
    ancestor = prior.get("prior_receipt")
    if ancestor:
        archived = (prior_path.parent / ancestor["archived_copy"]).read_bytes()
        if digest(archived) != ancestor["sha256"] or digest(Path(ancestor["path"]).read_bytes()) != ancestor["sha256"]:
            raise ValueError("Accounting ancestor receipt hash mismatch")
        if base != json.loads(archived)["used"]:
            raise ValueError("Accounting session base does not equal ancestor used budget")
    elif any(base.values()):
        raise ValueError("Initial accounting session must start at zero")
    used = prior["used"]
    if any(type(v) is not int or v < 0 for counters in (base, used) for v in counters.values()):
        raise ValueError("Accounting counters must be nonnegative integers")
    starts = [e for e in events if e.get("event") == "START"]
    ends = [e for e in events if e.get("event") == "END"]
    ids = [e["id"] for e in starts]
    expected = list(range(base.get("source_attempts", 0) + 1, used["source_attempts"] + 1))
    end_ids = [e["id"] for e in ends]
    if ids != expected or len(end_ids) != len(set(end_ids)) or set(end_ids) != set(ids):
        raise ValueError("Accounting request ledger is incomplete or disagrees with used attempts")
    start_by_id = {e["id"]: e for e in starts}
    for event in ends:
        first = start_by_id[event["id"]]
        if (event["observable"] != first["observable"] or event["query"] != first["query"]
                or type(event["response_bytes"]) is not int or event["response_bytes"] < 0):
            raise ValueError("Accounting END event does not match its START")
    for observable in ("connect", "send_msg"):
        if used.get(observable, 0) != base.get(observable, 0) + sum(e["observable"] == observable for e in starts):
            raise ValueError("Accounting observable counter mismatch")
    if used["saved_response_bytes"] != base.get("saved_response_bytes", 0) + sum(e["response_bytes"] for e in ends):
        raise ValueError("Accounting decoded-byte counter mismatch")


def _inherit(prior_path, config_hash, config, stage):
    data = prior_path.read_bytes()
    prior = json.loads(data)
    old_config_bytes = (prior_path.parent / "CONFIG.json").read_bytes()
    if digest(old_config_bytes) != prior.get("config_sha256"):
        raise ValueError("Prior configuration hash mismatch")
    old_config = json.loads(old_config_bytes)
    if (prior.get("study_id") != config["study_id"] or prior.get("status") in {"REGISTERED", "RUNNING"}
            or prior.get("limits") != old_config["limits"]):
        raise ValueError("A stopped matching M12 receipt is required; used budgets cannot reset")
    amendment = None
    if prior["config_sha256"] != config_hash:
        amendment = compatible_amendment(prior, digest(data), old_config, config, stage)
        amendment["config_sha256"] = config_hash
    elif prior["limits"] != config["limits"]:
        raise ValueError("Frozen limits mismatch")
    index_bytes = (prior_path.parent / prior["artifact_index_path"]).read_bytes()
    if digest(index_bytes) != prior["artifact_index_sha256"]:
        raise ValueError("Prior artifact index hash mismatch")
    index = json.loads(index_bytes)
    ledger = index["request_ledger"]
    if ledger["sha256"] is not None and digest((prior_path.parent / ledger["path"]).read_bytes()) != ledger["sha256"]:
        raise ValueError("Prior request ledger hash mismatch")
    sends, events = {}, []
    if ledger["sha256"] is not None:
        for line in (prior_path.parent / ledger["path"]).read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            events.append(event)
            query = event.get("query", {})
            if event["event"] == "START" and event["observable"] == "send_msg" and query.get("kind") in {"daily", "universe"}:
                key = (query_id(query), query["attempt"])
                sends[key] = sends.get(key, 0) + 1
    verify_accounting(prior_path, prior, events)
    records = {}
    for key, ref in index["queries"].items():
        payload = (prior_path.parent / ref["manifest_path"]).read_bytes()
        if digest(payload) != ref["sha256"]:
            raise ValueError("Prior query manifest hash mismatch")
        item = json.loads(payload)
        for part in [item] + item.get("attempts", []):
            for field, hash_field in (("raw_path", "sha256"), ("projected_path", "projected_sha256")):
                if part.get(field):
                    path = (prior_path.parent / part[field]).resolve()
                    if digest(path.read_bytes()) != part[hash_field]:
                        raise ValueError("Inherited source/projection hash mismatch")
                    part[field] = str(path)
        if item["status"] in {"STARTED", "TIMEOUT", "INTERRUPTED"}:
            attempt = item.get("attempt", 1)
            item["status"] = "INTERRUPTED"
            if not any(a["attempt"] == attempt for a in item.get("attempts", [])):
                item.setdefault("attempts", []).append({"attempt": attempt, "status": "INTERRUPTED",
                    "retryable": True, "raw_path": None, "sha256": None})
        for attempt in item.get("attempts", []):
            if "source_send_msg_calls" not in attempt:
                attempt["source_send_msg_calls"] = sends.get((key, attempt["attempt"]), 0)
                attempt["query_attempt_consumed"] = attempt["status"] != "BUDGET_STOP" or attempt["source_send_msg_calls"] > 0
        if amendment and key in amendment["retry_query_ids"]:
            attempts = item.get("attempts", [])
            if (item["status"] != "FAILED" or len(attempts) != 2
                    or any(a["status"] != "FAILED" or not a.get("retryable") or not a["source_send_msg_calls"] for a in attempts)):
                raise ValueError("Registered legacy retry is not two source-backed transport failures")
            for attempt in attempts:
                failed = json.loads(Path(attempt["raw_path"]).read_text(encoding="utf-8"))
                if failed.get("error_type") not in {"ReceiveFailure", "TimeoutError"} or failed.get("row_count") != 0:
                    raise ValueError("Legacy retry requires the reviewed empty transport-failure evidence")
        records[key] = item
    if amendment and not set(amendment["retry_query_ids"]) <= set(records):
        raise ValueError("Registered legacy retry evidence is missing")
    return prior, data, records, old_config_bytes, amendment


def next_attempt(entry, receipt):
    """Dispatch ordinals persist; a budget-blocked unsent dispatch uses no retry."""
    if entry.get("status") == "SUCCESS":
        return None
    attempts = entry.get("attempts", [])
    consumed = [a for a in attempts if a.get("query_attempt_consumed", True)]
    maximum = 2
    amendment = receipt.state.get("transport_amendment", {})
    if (receipt.state["stage"] == "sample" and query_id(entry["query"]) in amendment.get("retry_query_ids", [])):
        maximum = 3
    if len(consumed) >= maximum or (consumed and not consumed[-1].get("retryable", False)):
        return None
    return max([a["attempt"] for a in attempts] + [0]) + 1


def initialize(config_path, calendar_path, output, stage, prior_receipt=None, gate_receipt=None):
    config_bytes = Path(config_path).read_bytes()
    config = json.loads(config_bytes)
    validate_config(config)
    if config["limits"]["sample_source_attempts"] > 56 and not prior_receipt:
        raise ValueError("Registered larger sample cap requires its prior receipt; budget cannot restart")
    sessions, calendar_hash = load_calendar(calendar_path, config.get("calendar_sha256"))
    plan = query_plan(config, sessions, stage)
    inherited, prior, prior_bytes, old_config_bytes, amendment = {}, None, None, None, None
    if prior_receipt:
        prior_path = Path(prior_receipt).resolve()
        prior, prior_bytes, inherited, old_config_bytes, amendment = _inherit(prior_path, digest(config_bytes), config, stage)
        if prior.get("calendar_sha256") != calendar_hash:
            raise ValueError("Calendar cannot change across M12 resumes")
    gate_bytes = None
    if stage == "full":
        if not prior or not gate_receipt:
            raise ValueError("Full collection requires a prior sample and an explicit gate")
        gate_bytes = Path(gate_receipt).read_bytes()
        gate = json.loads(gate_bytes)
        sample_hash = digest(prior_bytes) if prior["stage"] == "sample" else prior.get("sample_receipt_sha256")
        if (gate.get("status") != "ALLOW_FULL_COLLECTION" or gate.get("config_sha256") != digest(config_bytes)
                or gate.get("sample_receipt_sha256") != sample_hash):
            raise ValueError("Full gate must bind this frozen configuration and sample receipt")
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    immutable(output / "CONFIG.json", config_bytes)
    immutable(output / "QUERY_PLAN.json", encoded(plan))
    (output / "queries").mkdir(exist_ok=True)
    for key, value in inherited.items():
        atomic_json(output / "queries" / (key + ".json"), value)
    used = copy.deepcopy(prior["used"]) if prior else {"source_attempts": 0, "saved_response_bytes": 0}
    state = {"schema_version": "m12-source-receipt-1.0", "study_id": config["study_id"], "stage": stage,
             "source": "BaoStock", "status": "REGISTERED", "started_at": now(), "ended_at": None,
             "config_sha256": digest(config_bytes), "calendar_sha256": calendar_hash,
             "query_plan_sha256": digest(encoded(plan)), "planned_query_count": len(plan),
             "collector_source_sha256": digest(Path(__file__).read_bytes()),
             "safety_helper_sha256": digest(Path(safety.__file__).read_bytes()),
             "limits": config["limits"], "used": used, "session_start_used": copy.deepcopy(used),
             "prior_global_used": config["prior_global_used"], "wire_bytes": None, "wire_packets": None,
             "wire_accounting": "UNKNOWN", "performance_evidence": False, "synthetic": False,
             "byte_semantics": "Decoded send_msg UTF-8 responses counted once; projection and parsed payload copies excluded",
             "request_semantics": "All send_msg calls, pages, anonymous login/logout and connect initialization",
             "projection_fields": PRICE_FIELDS, "unrequested_valuation_fields": "ARCHIVED_NOT_PROJECTED_OR_USED",
             "transport_failure_streak": prior.get("transport_failure_streak", 0) if prior else 0}
    if prior:
        immutable(output / "PRIOR_RECEIPT.json", prior_bytes)
        state["prior_receipt"] = {"path": str(prior_path), "sha256": digest(prior_bytes), "archived_copy": "PRIOR_RECEIPT.json"}
        immutable(output / "PRIOR_CONFIG.json", old_config_bytes)
        state["prior_config"] = {"path": str(prior_path.parent / "CONFIG.json"),
                                  "sha256": digest(old_config_bytes), "archived_copy": "PRIOR_CONFIG.json"}
        if amendment or prior.get("transport_amendment"):
            state["transport_amendment"] = amendment or prior["transport_amendment"]
        if prior.get("budget_stop"):
            state["prior_budget_stop"] = prior["budget_stop"]
            if amendment and prior["budget_stop"] == "SOURCE_ATTEMPT_LIMIT":
                state["budget_stop_cleared_by"] = "REGISTERED_CUMULATIVE_SAMPLE_CAP_56_TO_96"
            else:
                state["budget_stop"] = prior["budget_stop"]
    if gate_bytes:
        immutable(output / "GATE_RECEIPT.json", gate_bytes)
        state.update(gate_receipt_sha256=digest(gate_bytes), sample_receipt_sha256=sample_hash)
    receipt = Receipt(output, state)
    receipt.save()
    return config, receipt


def validate_response(query, fields, rows, response_day=None):
    validate_query(query)
    required = set(PRICE_FIELDS) if query["kind"] == "daily" else {"code", "tradeStatus", "code_name"}
    if len(fields) != len(set(fields)) or not required <= set(fields):
        raise ValueError("Missing or duplicated source fields")
    if not rows:
        raise ValueError("Empty full-market response is not complete coverage")
    if len(rows) >= MAX_ROWS:
        raise ValueError("20000-row endpoint ceiling reached; completeness not established")
    if query["kind"] == "universe" and response_day != query["date"]:
        raise ValueError("Universe response does not echo the requested date")
    seen = set()
    for row in rows:
        if len(row) != len(fields):
            raise ValueError("Row width mismatch")
        value = dict(zip(fields, row))
        code = value["code"]
        if not re.fullmatch(r"(?:sh|sz|bj)\.\d{6}", code) or code in seen:
            raise ValueError("Invalid or duplicate security code")
        if query["kind"] == "daily" and (value["date"] != query["date"] or value["adjustflag"] != "3"):
            raise ValueError("Wrong response day or adjusted observations in raw batch")
        seen.add(code)  # Unknown prefixes remain in raw and projected data.


def query_once(sdk, query, receipt, attempt):
    validate_query(query)
    receipt.context = dict(query, attempt=attempt)
    sends_before = receipt.state["used"].get("send_msg", 0)
    payload = {"source": "BaoStock", "query": query, "attempt": attempt, "started_at": now(),
               "status": "FAILED", "retryable": False, "fields": [], "rows": [],
               "sdk_version": "0.9.4", "sdk_source_sha256": receipt.state.get("sdk_source_sha256"),
               "availability_mode": "CURRENT_VENDOR_RETRIEVAL_NOT_ORIGINAL_PIT", "available_at": None}
    try:
        result = sdk.query_daily_history_k_AStock(date=query["date"]) if query["kind"] == "daily" else sdk.query_all_stock(day=query["date"])
        payload["fields"] = list(result.fields)
        payload["response_day"] = getattr(result, "day", None)
        while str(result.error_code) == "0":
            prior_page = getattr(result, "cur_page_num", None)
            boundary = (getattr(result, "cur_row_num", -1) >= len(getattr(result, "data", []))
                        and len(getattr(result, "data", [])) == int(getattr(result, "per_page_count", 2000)))
            more = result.next()
            if not more:
                if boundary and prior_page == getattr(result, "cur_page_num", None) and str(result.error_code) == "0":
                    raise ReceiveFailure("Ambiguous unchanged page at pagination boundary")
                break
            payload["rows"].append(list(result.get_row_data()))
            if len(payload["rows"]) >= MAX_ROWS:
                raise ValueError("20000-row endpoint saturation; response rejected")
        payload.update(error_code=str(result.error_code), error_msg=str(result.error_msg))
        if str(result.error_code) != "0":
            payload["retryable"] = str(result.error_code) in safety.TRANSIENT_CODES
        else:
            validate_response(query, payload["fields"], payload["rows"], payload["response_day"])
            payload["status"] = "SUCCESS"
    except Exception as exc:
        payload.update(error_type=type(exc).__name__, error=str(exc), retryable=isinstance(exc, (ConnectionError, TimeoutError)))
        if isinstance(exc, BudgetStop):
            payload.update(status="BUDGET_STOP", retryable=False)
        elif isinstance(exc, ValueError):
            payload.update(status="RESPONSE_REJECTED", retryable=False)
    sends = receipt.state["used"].get("send_msg", 0) - sends_before
    payload.update(row_count=len(payload["rows"]), ended_at=now(), source_send_msg_calls=sends,
                   query_attempt_consumed=payload["status"] != "BUDGET_STOP" or sends > 0)
    return payload


class GuardSocket:
    """Bound an entire SDK message and stop the upstream SDK's EOF receive loop."""
    def __init__(self, underlying, idle_seconds=25, message_seconds=60):
        self.underlying, self.idle_seconds, self.message_seconds = underlying, idle_seconds, message_seconds
        self.deadline, self.started, self.received_bytes, self.recv_calls = None, None, 0, 0
        self.first_byte_seconds, self.last_error, self.elapsed_seconds = None, None, 0

    def __getattr__(self, name):
        return getattr(self.underlying, name)

    def send(self, data):
        self.started = time.monotonic()
        self.deadline = self.started + self.message_seconds
        self.received_bytes, self.recv_calls = 0, 0
        self.first_byte_seconds, self.last_error, self.elapsed_seconds = None, None, 0
        self.underlying.settimeout(self.idle_seconds)
        return self.underlying.send(data)

    def recv(self, size):
        try:
            remaining = (self.deadline if self.deadline is not None else time.monotonic()) - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("SDK message deadline exceeded")
            self.underlying.settimeout(min(self.idle_seconds, remaining))
            self.recv_calls += 1
            data = self.underlying.recv(size)
            self.received_bytes += len(data)
            if not data:
                raise ReceiveFailure("EOF before the SDK message terminator")
            if self.first_byte_seconds is None:
                self.first_byte_seconds = time.monotonic() - self.started
            return data
        except Exception as exc:
            self.last_error = {"type": type(exc).__name__, "message": str(exc)}
            raise
        finally:
            self.elapsed_seconds = time.monotonic() - self.started if self.started is not None else 0

    def metrics(self):
        return {"socket_payload_received_bytes": self.received_bytes, "recv_calls": self.recv_calls,
                "first_byte_seconds": self.first_byte_seconds, "elapsed_seconds": self.elapsed_seconds,
                "idle_socket_seconds": self.idle_seconds, "message_deadline_seconds": self.message_seconds,
                "last_error": self.last_error, "wire_overhead_bytes": None}


def collect(config, receipt, sdk, socket_module, socket_context=None):
    validate_config(config)
    plan_bytes = (receipt.output / "QUERY_PLAN.json").read_bytes()
    if digest(plan_bytes) != receipt.state["query_plan_sha256"]:
        raise ValueError("Frozen query-plan hash mismatch")
    plan = json.loads(plan_bytes)
    records = query_records(receipt.output)
    if not any(next_attempt(records.get(query_id(q), {"query": q, "status": "NOT_ATTEMPTED"}), receipt) is not None for q in plan):
        successes = sum(records.get(query_id(q), {}).get("status") == "SUCCESS" for q in plan)
        receipt.state.update(status="COMPLETE" if successes == len(plan) else "INCOMPLETE", ended_at=now(),
                             successful_planned_queries=successes)
        receipt.save()
        finish_index(receipt)
        return receipt.state
    send, connection_type = socket_module.send_msg, getattr(socket_module, "SocketUtil", None)
    connect = getattr(connection_type, "connect", None)
    receipt.socket_context = socket_context
    transport = config.get("transport", {"idle_socket_seconds": 12, "message_deadline_seconds": 12})
    socket_module.send_msg = receipt.wrap(send, "send_msg")
    if connect:
        def guarded_connect(*args, **kwargs):
            value = connect(*args, **kwargs)
            if socket_context is not None and getattr(socket_context, "default_socket", None) is not None:
                socket_context.default_socket = GuardSocket(socket_context.default_socket,
                    transport["idle_socket_seconds"], transport["message_deadline_seconds"])
            return value
        connection_type.connect = receipt.wrap(guarded_connect, "connect")
    receipt.state["status"] = "RUNNING"
    receipt.save()
    login_attempted = False
    try:
        if receipt.state["transport_failure_streak"] >= 10:
            raise RuntimeError("Ten consecutive market transport failures; stop for external review")
        receipt.context = {"kind": "login", "authentication": "SDK_DEFAULT_ANONYMOUS"}
        login_attempted = True
        login = sdk.login()
        receipt.state["login"] = {"error_code": str(login.error_code), "error_msg": str(login.error_msg)}
        receipt.save()
        if str(login.error_code) != "0":
            raise ReceiveFailure("Anonymous login failed")
        needs_reconnect = False
        for query in plan:
            key = query_id(query)
            entry = records.get(key, {"query": query, "status": "NOT_ATTEMPTED", "attempts": []})
            first = next_attempt(entry, receipt)
            if first is None:
                continue
            target = receipt.output / "queries" / (key + ".json")
            attempt = first
            while attempt is not None:
                entry.update(status="STARTED", attempt=attempt, started_at=now())
                atomic_json(target, entry)
                receipt.state["current_query"] = dict(query, attempt=attempt)
                receipt.save()
                if needs_reconnect:
                    safety.reconnect(sdk, receipt, socket_context)
                payload = query_once(sdk, query, receipt, attempt)
                needs_reconnect = payload["retryable"]
                path = f"attempts/{key}_{attempt}.json"
                sha = immutable(receipt.output / path, encoded(payload))
                item = {"attempt": attempt, "status": payload["status"], "retryable": payload["retryable"],
                        "raw_path": path, "sha256": sha, "row_count": payload["row_count"], "ended_at": payload["ended_at"],
                        "source_send_msg_calls": payload["source_send_msg_calls"],
                        "query_attempt_consumed": payload["query_attempt_consumed"]}
                entry.setdefault("attempts", []).append(item)
                entry.update(item)
                if payload["status"] == "SUCCESS" and query["kind"] == "daily":
                    positions = [payload["fields"].index(f) for f in PRICE_FIELDS]
                    projection = {"source_raw_sha256": sha, "query": query, "fields": PRICE_FIELDS,
                                  "rows": [[r[i] for i in positions] for r in payload["rows"]]}
                    projected = f"projected/{key}.json"
                    entry.update(projected_path=projected,
                                 projected_sha256=immutable(receipt.output / projected, encoded(projection)))
                atomic_json(target, entry)
                records[key] = entry
                if payload["retryable"]:
                    receipt.state["transport_failure_streak"] += 1
                elif payload["status"] == "SUCCESS":
                    receipt.state["transport_failure_streak"] = 0
                receipt.state["query_status_counts"] = {status: sum(e["status"] == status for e in records.values())
                                                         for status in {e["status"] for e in records.values()}}
                receipt.save()
                if receipt.state["transport_failure_streak"] >= 10:
                    raise RuntimeError("Ten consecutive market transport failures; no further calls")
                if not payload["retryable"] or receipt.state.get("budget_stop"):
                    break
                time.sleep(1)
                attempt = next_attempt(entry, receipt)
            if receipt.state.get("budget_stop"):
                break
        success = sum(records.get(query_id(q), {}).get("status") == "SUCCESS" for q in plan)
        receipt.state.update(status="COMPLETE" if success == len(plan) else "INCOMPLETE", successful_planned_queries=success)
    except Exception as exc:
        receipt.state.update(status="STOPPED", error_type=type(exc).__name__, error=str(exc))
    finally:
        try:
            if login_attempted:
                receipt.context = {"kind": "logout"}
                logout = sdk.logout()
                receipt.state["logout"] = {"error_code": str(logout.error_code), "error_msg": str(logout.error_msg)}
        except Exception as exc:
            receipt.state["logout"] = {"status": "FAILED_OR_BLOCKED", "error_type": type(exc).__name__}
        socket_module.send_msg = send
        if connect:
            connection_type.connect = connect
        if receipt.state.get("budget_stop"):
            receipt.state["status"] = "BUDGET_STOP"
        receipt.state["ended_at"] = now()
        receipt.save()
        finish_index(receipt)
    return receipt.state


def worker(output, sdk_path):
    receipt = Receipt(output)
    try:
        data = (receipt.output / "CONFIG.json").read_bytes()
        if digest(data) != receipt.state["config_sha256"]:
            raise ValueError("Registered configuration hash mismatch")
        config = json.loads(data)
        validate_config(config)
        if sdk_path:
            sys.path.insert(0, str(Path(sdk_path).resolve()))
        sdk = importlib.import_module("baostock")
        receipt.state.update(safety.sdk_identity(sdk))
        package = Path(sdk.__file__).parent
        hashes = {p.relative_to(package).as_posix(): digest(p.read_bytes()) for p in sorted(package.rglob("*.py"))}
        receipt.state.update(sdk_source_sha256=digest(encoded(hashes)), sdk_source_files=hashes, worker_pid=os.getpid())
        receipt.save()
        context = importlib.import_module("baostock.common.context")
        if getattr(context, "apiKey", "0") != "0":
            raise ValueError("Default anonymous access only")
        sock = importlib.import_module("baostock.util.socketutil")
        socket.setdefaulttimeout(config.get("transport", {}).get("idle_socket_seconds", 12))
        with (receipt.output / "SDK_DIAGNOSTICS.txt").open("x", encoding="utf-8", buffering=1) as stream:
            with redirect_stdout(stream), redirect_stderr(stream):
                collect(config, receipt, sdk, sock, context)
    except Exception as exc:
        receipt.state.update(status="FAILED", error_type=type(exc).__name__, error=str(exc), ended_at=now())
        receipt.save()
        finish_index(receipt)
    return 0 if receipt.state["status"] == "COMPLETE" else 2


def supervise(output, sdk_path, wall_seconds):
    if not 0 < wall_seconds <= 8 * 3600:
        raise ValueError("Supervisor wall limit must be positive and no more than 8 hours")
    receipt = Receipt(output)
    receipt.state.update(supervisor_pid=os.getpid(), worker_wall_seconds=wall_seconds)
    receipt.save()
    command = [sys.executable, str(Path(__file__).resolve()), "--_worker", "--output", str(output)]
    if sdk_path:
        command += ["--sdk-path", str(sdk_path)]
    options = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        process = subprocess.Popen(command, **options)
    except OSError as exc:
        receipt.state.update(status="PROCESS_START_FAILED", ended_at=now(), error=str(exc))
        receipt.save()
        finish_index(receipt)
        return receipt.state
    deadline, interrupted = time.monotonic() + wall_seconds, False
    try:
        while process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.25)
    except KeyboardInterrupt:
        interrupted = True
    if process.poll() is None:
        process.kill()
        process.wait(timeout=10)
        terminal = "INTERRUPTED" if interrupted else "TIMEOUT"
    else:
        terminal = None
    receipt = Receipt(output)
    receipt.state["process_returncode"] = process.returncode
    if terminal or receipt.state["status"] in {"REGISTERED", "RUNNING"}:
        receipt.state.update(status=terminal or "WORKER_FAILED", ended_at=now(), incomplete_wire_response="UNKNOWN")
        receipt.save()
        finish_index(receipt)
    receipt.save()
    return receipt.state


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config")
    parser.add_argument("--calendar")
    parser.add_argument("--sdk-path")
    parser.add_argument("--output", required=True)
    parser.add_argument("--stage", choices=["sample", "full"], default="sample")
    parser.add_argument("--prior-receipt")
    parser.add_argument("--gate-receipt")
    parser.add_argument("--wall-seconds", type=float, default=1200)
    parser.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args._worker:
        return worker(args.output, args.sdk_path)
    if not args.config or not args.calendar or not 0 < args.wall_seconds <= 8 * 3600:
        parser.error("Explicit config/calendar and wall-seconds in (0,28800] required")
    _, receipt = initialize(args.config, args.calendar, args.output, args.stage, args.prior_receipt, args.gate_receipt)
    state = supervise(receipt.output, args.sdk_path, args.wall_seconds)
    print(json.dumps({"status": state["status"], "output": str(receipt.output), "stage": state["stage"],
                      "used": state["used"], "known_global_used": state["known_global_used"],
                      "successful_planned_queries": state.get("successful_planned_queries", 0)}, ensure_ascii=False))
    return 0 if state["status"] == "COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
