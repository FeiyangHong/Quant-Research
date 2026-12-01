"""Finite M11 BaoStock acquisition; importing this module never opens a socket.

The parent process enforces a wall timeout because SDK 0.9.4 can loop forever
when a socket returns EOF. Source receipts count SDK send_msg calls (including
pagination) and connection initialization, not unobservable wire packets.
"""
from __future__ import annotations

import argparse
import copy
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timezone
import hashlib
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time


SDK_VERSION = "0.9.4"
END_CAP = "2024-12-31"
HISTORY_FIELDS = "date,code,open,high,low,close,preclose,volume,amount,adjustflag,turn,tradestatus,pctChg,isST"
FACTOR_FIELDS = {"code", "dividOperateDate", "foreAdjustFactor", "backAdjustFactor", "adjustFactor"}
TRANSIENT_CODES = {"10002001", "10002005", "10002006", "10002007", "10002008"}
MAX_WALL_SECONDS = 1200


def now():
    return datetime.now(timezone.utc).isoformat()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def immutable(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return digest(data)


def atomic_json(path, value):
    temp = path.with_name(path.name + ".tmp")
    with temp.open("wb") as stream:
        stream.write(encoded(value))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def append_json(path, value):
    with path.open("ab") as stream:
        stream.write(encoded(value) + b"\n")
        stream.flush()
        os.fsync(stream.fileno())


def validate_config(config):
    if config.get("study_id") != "M11_PRICE_VOLUME_SIGNAL_V1" or config.get("sdk_version") != SDK_VERSION:
        raise ValueError("Only the frozen M11 study and BaoStock 0.9.4 are supported")
    if config.get("source") != "BaoStock" or config.get("data_origin") != "REAL":
        raise ValueError("Explicit real BaoStock source required")
    for key in ("start", "end", "cohort_date"):
        value = config.get(key)
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value or value > END_CAP:
            raise ValueError("Explicit ISO dates no later than 2024-12-31 required")
    if (config["start"], config["end"], config["cohort_date"]) != ("2015-01-01", END_CAP, "2016-01-04"):
        raise ValueError("M11 dates differ from the frozen study")
    codes = config.get("instruments", [])
    if len(codes) != 20 or len(set(codes)) != 20 or any(
        not isinstance(code, str) or not re.fullmatch(r"(?:sh\.(?:600|601|603|605)|sz\.(?:000|001|002|003|300|301))\d{3}", code)
        for code in codes
    ):
        raise ValueError("Exactly 20 distinct Main Board/ChiNext codes required")
    for flag in ("holdout_open", "paper_live", "real_accounts_authorized"):
        if config.get(flag) is not False:
            raise ValueError("Holdout, paper/live and account operations must remain closed")
    limits = config.get("limits", {})
    for key, maximum in (("source_attempts", 128), ("saved_response_bytes", 64 * 1024 * 1024)):
        if type(limits.get(key)) is not int or not 0 < limits[key] <= maximum:
            raise ValueError("Invalid frozen limit: " + key)


def build_queries(config):
    validate_config(config)
    queries = []
    for code in config["instruments"]:
        for kind, flag in (("raw", "3"), ("adjusted", "1"), ("factors", None)):
            query = {"kind": kind, "code": code, "start": config["start"], "end": config["end"]}
            if flag:
                query.update(adjustflag=flag, fields=HISTORY_FIELDS, frequency="d")
            queries.append(query)
    for code in config["instruments"][:2]:
        queries.append({"kind": "prefix", "code": code, "start": config["start"], "end": "2021-12-31",
                        "adjustflag": "1", "fields": HISTORY_FIELDS, "frequency": "d"})
    return queries


class BudgetStop(RuntimeError):
    pass


class ReceiveFailure(ConnectionError):
    pass


class Receipt:
    """Single worker writer; the parent writes only after the worker has exited."""

    def __init__(self, output, state=None):
        self.output = Path(output)
        self.path = self.output / "SOURCE_RECEIPT.json"
        self.state = state if state is not None else json.loads(self.path.read_text(encoding="utf-8"))
        self.context = {"kind": "INITIALIZATION"}
        self.last_call = None

    def save(self):
        self.state["updated_at"] = now()
        atomic_json(self.path, self.state)

    def before(self, observable):
        limits, used = self.state["limits"], self.state["used"]
        if self.state.get("budget_stop"):
            raise BudgetStop("Source call blocked after " + self.state["budget_stop"])
        if used["source_attempts"] >= limits["source_attempts"]:
            self.state["budget_stop"] = "SOURCE_ATTEMPT_LIMIT"
            self.save()
            raise BudgetStop("Source attempt limit reached before call")
        if used["saved_response_bytes"] >= limits["saved_response_bytes"]:
            self.state["budget_stop"] = "SAVED_RESPONSE_BYTE_LIMIT"
            self.save()
            raise BudgetStop("Saved response byte limit reached before call")
        request_id = used["source_attempts"] + 1
        used["source_attempts"] = request_id
        used[observable] = used.get(observable, 0) + 1
        self.state["requests"].append({"id": request_id, "observable": observable, "query": dict(self.context),
                                       "started_at": now(), "status": "STARTED", "response_bytes": 0})
        self.save()  # Persist the reservation before any connection/send.
        return request_id

    def completed(self, request_id, response=None, error=None):
        item = self.state["requests"][request_id - 1]
        if item["status"] != "STARTED":
            raise RuntimeError("A source attempt must be accounted exactly once")
        data = response.encode("utf-8") if isinstance(response, str) else b""
        item.update(ended_at=now(), status="ERROR" if error else "RETURNED", response_bytes=len(data), error=error)
        self.state["used"]["saved_response_bytes"] += len(data)
        if data:
            item.update(raw_path=f"decoded_responses/{request_id:04d}.txt", sha256=digest(data))
        overage = self.state["used"]["saved_response_bytes"] > self.state["limits"]["saved_response_bytes"]
        if overage:
            self.state["budget_stop"] = "SAVED_RESPONSE_BYTE_LIMIT"
        self.save()  # Preserve actual consumption even when the response exceeds the cap.
        if data:
            immutable(self.output / item["raw_path"], data)
        if overage:
            raise BudgetStop("Actual decoded response bytes exceeded the cap; response preserved")

    def wrap(self, original, observable, minimum_interval=0.25):
        def call(*args, **kwargs):
            if self.last_call is not None:
                time.sleep(max(0, minimum_interval - (time.monotonic() - self.last_call)))
            request_id = self.before(observable)
            self.last_call = time.monotonic()
            try:
                response = original(*args, **kwargs)
            except Exception as exc:
                self.completed(request_id, error=type(exc).__name__ + ": " + str(exc))
                raise
            empty = observable == "send_msg" and (response is None or not isinstance(response, str) or not response.strip())
            self.completed(request_id, response, "EMPTY_OR_INVALID_SDK_RESPONSE" if empty else None)
            if empty:
                # SDK ResultData.next silently returns False on an empty failed page.
                raise ReceiveFailure("SDK returned no decoded response; partial pagination is not success")
            return response
        return call


def initialize(config_path, output, prior_receipt=None):
    data = Path(config_path).read_bytes()
    config = json.loads(data)
    queries = build_queries(config)  # Validate before filesystem mutation or SDK import.
    prior_bytes, prior_link, prior = None, None, None
    if prior_receipt:
        prior_path = Path(prior_receipt).resolve()
        prior_bytes = prior_path.read_bytes()
        prior = json.loads(prior_bytes)
        if (prior.get("study_id") != config["study_id"] or prior.get("config_sha256") != digest(data)
                or prior.get("status") not in {"FAILED", "STOPPED", "INCOMPLETE", "WORKER_FAILED", "TIMEOUT", "INTERRUPTED", "BUDGET_STOP"}
                or prior.get("limits") != config["limits"]
                or [q["query"] for q in prior.get("queries", [])] != queries):
            raise ValueError("Continuation requires a stopped matching frozen study; never reset a used budget")
        requests, used = prior.get("requests", []), prior.get("used", {})
        if (used.get("source_attempts") != len(requests)
                or [r.get("id") for r in requests] != list(range(1, len(requests) + 1))
                or used.get("saved_response_bytes") != sum(r.get("response_bytes", 0) for r in requests)):
            raise ValueError("Inconsistent cumulative receipt; never reset or discount used budget")
        for container in requests + [a for q in prior["queries"] for a in q.get("attempts", [])] + prior["queries"]:
            if container.get("raw_path"):
                referenced = prior_path.parent / container["raw_path"]
                if digest(referenced.read_bytes()) != container.get("sha256"):
                    raise ValueError("Inherited source snapshot hash mismatch")
        prior_link = {"path": str(prior_path), "sha256": digest(prior_bytes), "status": prior["status"],
                      "used": prior["used"], "reason": prior.get("error"), "archived_copy": "PRIOR_RECEIPT.json"}
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    immutable(output / "CONFIG.json", data)
    if prior_bytes:
        immutable(output / "PRIOR_RECEIPT.json", prior_bytes)
    state = {"schema_version": "m11-source-receipt-1.0", "study_id": config["study_id"],
             "source": "BaoStock", "sdk_version": SDK_VERSION, "config_sha256": digest(data),
             "collector_source_sha256": digest(Path(__file__).read_bytes()),
             "status": "REGISTERED", "started_at": now(), "ended_at": None,
             "limits": dict(config["limits"]), "used": {"source_attempts": 0, "saved_response_bytes": 0},
             "requests": [], "queries": [{"query": q, "status": "NOT_ATTEMPTED"} for q in queries],
             "byte_semantics": "UTF-8 decoded send_msg responses counted once; parsed JSON is a duplicate representation",
             "request_semantics": "Observable send_msg calls plus connection initialization; includes pages/login/logout/failures",
             "wire_bytes": None, "wire_packet_count": None, "wire_accounting": "UNKNOWN",
             "pagination_estimate": {"sdk_default_rows_per_page": 2000,
                 "calendar_sessions_2015_2024": 2431, "full_history_calls": 40 * 2,
                 "factor_calls_assuming_under_2000_rows": 20, "prefix_calls": 2,
                 "login_logout_connect_calls": 3, "estimated_source_attempts": 105,
                 "basis": "SDK0.9.4 common/contants.py BAOSTOCK_PER_PAGE_COUNT=2000; resultset.py next() requests additional pages. No SDK page size modification.",
                 "limitations": "Estimate only: failed/retried calls also count; fewer rows can require fewer pages."},
             "performance_evidence": False, "synthetic": False, "research_admission": "SOURCE_ONLY_NOT_DATASET_GATE"}
    if prior_link:
        state["prior_receipt"] = prior_link
        state["used"] = copy.deepcopy(prior["used"])
        state["requests"] = copy.deepcopy(prior["requests"])
        state["queries"] = copy.deepcopy(prior["queries"])
        for container in state["requests"] + [a for q in state["queries"] for a in q.get("attempts", [])] + state["queries"]:
            if container.get("raw_path"):
                container["raw_path"] = str((prior_path.parent / container["raw_path"]).resolve())
        for request in state["requests"]:
            if request["status"] == "STARTED":
                request.update(status="INTERRUPTED_NO_RESPONSE", ended_at=prior.get("ended_at"),
                               incomplete_response_bytes="UNKNOWN")
        for query in state["queries"]:
            if query["status"] in {"STARTED", "TIMEOUT", "INTERRUPTED"}:
                attempt = query.get("attempt", 1)
                query.update(status="INTERRUPTED", interruption_receipt_sha256=prior_link["sha256"])
                if not any(a["attempt"] == attempt for a in query.get("attempts", [])):
                    query.setdefault("attempts", []).append({"query": query["query"], "attempt": attempt,
                        "status": "INTERRUPTED", "retryable": True, "row_count": None,
                        "raw_path": None, "sha256": None, "ended_at": prior.get("ended_at")})
    state["session_start_used"] = copy.deepcopy(state["used"])
    receipt = Receipt(output, state)
    receipt.save()
    return config, receipt


def validate_rows(query, fields, rows):
    required = FACTOR_FIELDS if query["kind"] == "factors" else set(HISTORY_FIELDS.split(","))
    if len(fields) != len(set(fields)) or not required.issubset(fields):
        raise ValueError("Missing or duplicate response fields")
    seen = set()
    for row in rows:
        if len(row) != len(fields):
            raise ValueError("Response row width mismatch")
        record = dict(zip(fields, row))
        day = record["dividOperateDate" if query["kind"] == "factors" else "date"]
        if date.fromisoformat(day).isoformat() != day or not query["start"] <= day <= query["end"] or day > END_CAP:
            raise ValueError("Response date outside frozen query; no admission")
        if record["code"] != query["code"] or day in seen:
            raise ValueError("Mismatched code or duplicate economic date")
        if query["kind"] != "factors" and record["adjustflag"] != query["adjustflag"]:
            raise ValueError("Wrong adjustment convention")
        seen.add(day)


def query_once(sdk, query, receipt, attempt):
    receipt.context = dict(query, attempt=attempt)
    payload = {"source": "BaoStock", "sdk_version": SDK_VERSION, "query": query, "attempt": attempt,
               "started_at": now(), "status": "FAILED", "fields": [], "rows": [], "retryable": False,
               "config_sha256": receipt.state["config_sha256"], "sdk_source_sha256": receipt.state["sdk_source_sha256"],
               "availability_mode": "CURRENT_VENDOR_RETRIEVAL_NOT_ORIGINAL_PIT", "available_at": None,
               "snapshot_format": "Decoded SDK fields/rows; exact decoded messages archived separately"}
    result = None
    try:
        if query["kind"] == "factors":
            result = sdk.query_adjust_factor(query["code"], start_date=query["start"], end_date=query["end"])
        else:
            result = sdk.query_history_k_data_plus(query["code"], query["fields"], start_date=query["start"],
                                                   end_date=query["end"], frequency="d", adjustflag=query["adjustflag"])
        payload["fields"] = list(result.fields)
        while str(result.error_code) == "0":
            if not result.next():
                break
            payload["rows"].append(list(result.get_row_data()))
        payload.update(error_code=str(result.error_code), error_msg=str(result.error_msg))
        if str(result.error_code) != "0":
            payload["retryable"] = str(result.error_code) in TRANSIENT_CODES
        else:
            validate_rows(query, payload["fields"], payload["rows"])
            payload["status"] = "SUCCESS"
    except Exception as exc:
        payload.update(error_type=type(exc).__name__, error=str(exc),
                       retryable=isinstance(exc, (ReceiveFailure, TimeoutError, ConnectionError)))
        if isinstance(exc, BudgetStop):
            payload.update(status="BUDGET_STOP", retryable=False)
        elif isinstance(exc, ValueError):
            payload.update(status="RESPONSE_REJECTED", retryable=False)
    payload.update(ended_at=now(), row_count=len(payload["rows"]))
    return payload


def reconnect(sdk, receipt, socket_context):
    """Never reuse a timed-out stream: late pages would corrupt request alignment."""
    closed = False
    if socket_context is not None:
        previous = getattr(socket_context, "default_socket", None)
        if previous is not None:
            previous.close()
            closed = True
        setattr(socket_context, "default_socket", None)
    recovery = {"started_at": now(), "closed_old_socket": closed,
                "reason": "EXPLICIT_TRANSPORT_FAILURE", "source_attempts_before": receipt.state["used"]["source_attempts"]}
    receipt.state.setdefault("connection_recoveries", []).append(recovery)
    receipt.context = {"kind": "reconnect_login", "authentication": "SDK_DEFAULT_ANONYMOUS"}
    receipt.save()
    login = sdk.login()  # Both SocketUtil.connect and send_msg are hooked and charged.
    recovery.update(ended_at=now(), error_code=str(login.error_code), error_msg=str(login.error_msg),
                    source_attempts_after=receipt.state["used"]["source_attempts"])
    receipt.save()
    if str(login.error_code) != "0":
        raise ReceiveFailure("Anonymous reconnect login failed: " + str(login.error_code))


def next_attempt(entry):
    if entry["status"] == "NOT_ATTEMPTED":
        return 1
    attempts = entry.get("attempts", [])
    if entry["status"] in {"FAILED", "INTERRUPTED", "TIMEOUT"} and attempts:
        last = max(attempts, key=lambda item: item["attempt"])
        if last["attempt"] < 2 and last.get("retryable"):
            return last["attempt"] + 1
    return None


def collect(config, receipt, sdk, socket_module, socket_context=None):
    """Dependency-injected entry point also used by offline tests."""
    validate_config(config)
    original_send = socket_module.send_msg
    socket_module.send_msg = receipt.wrap(original_send, "send_msg")
    connection_type = getattr(socket_module, "SocketUtil", None)
    original_connect = getattr(connection_type, "connect", None)
    if original_connect:
        connection_type.connect = receipt.wrap(original_connect, "connect")
    receipt.state["status"] = "RUNNING"
    receipt.save()
    login_attempted = False
    try:
        receipt.context = {"kind": "login", "authentication": "SDK_DEFAULT_ANONYMOUS"}
        login_attempted = True
        login = sdk.login()
        receipt.state["login"] = {"error_code": str(login.error_code), "error_msg": str(login.error_msg)}
        receipt.save()
        if str(login.error_code) != "0":
            raise RuntimeError("Anonymous SDK login failed: " + str(login.error_code))
        needs_reconnect = False
        # Prefix validation has priority without changing the frozen query set.
        ordered = sorted(enumerate(receipt.state["queries"]),
                         key=lambda pair: (pair[1]["query"]["kind"] != "prefix", pair[0]))
        for _, entry in ordered:
            first_attempt = next_attempt(entry)
            if first_attempt is None:
                continue  # Retain successes and exhausted/nontransient failures without new calls.
            query = entry["query"]
            safe = query["code"].replace(".", "_") + "_" + query["kind"]
            for attempt in range(first_attempt, 3):
                entry.update(status="STARTED", attempt=attempt, started_at=now())
                receipt.save()  # Query arguments are durable before the SDK call.
                if needs_reconnect:
                    reconnect(sdk, receipt, socket_context)
                    needs_reconnect = False
                payload = query_once(sdk, query, receipt, attempt)
                needs_reconnect = payload["retryable"]
                attempt_path = f"attempts/{safe}_{attempt}.json"
                sha = immutable(receipt.output / attempt_path, encoded(payload))
                attempt_item = {"query": query, "attempt": attempt, "status": payload["status"],
                                "raw_path": attempt_path, "sha256": sha, "row_count": payload["row_count"],
                                "retryable": payload["retryable"], "ended_at": payload["ended_at"]}
                append_json(receipt.output / "ATTEMPTS.jsonl", attempt_item)
                entry.setdefault("attempts", []).append(attempt_item)
                receipt.save()
                if not payload["retryable"] or attempt == 2 or receipt.state.get("budget_stop"):
                    break
                time.sleep(1)  # Only one retry, grounded in an explicit transport error.
            raw_path = f"raw/{safe}.json"
            sha = immutable(receipt.output / raw_path, encoded(payload))
            entry.update(status=payload["status"], raw_path=raw_path, sha256=sha,
                         row_count=payload["row_count"], ended_at=now())
            receipt.save()
            if receipt.state.get("budget_stop"):
                break
        receipt.state["status"] = "COMPLETE" if all(q["status"] == "SUCCESS" for q in receipt.state["queries"]) else "INCOMPLETE"
    except Exception as exc:
        receipt.state.update(status="STOPPED", error_type=type(exc).__name__, error=str(exc))
    finally:
        try:
            if login_attempted:
                receipt.context = {"kind": "logout"}
                logout = sdk.logout()
                receipt.state["logout"] = {"error_code": str(logout.error_code), "error_msg": str(logout.error_msg)}
        except Exception as exc:
            receipt.state["logout"] = {"status": "FAILED_OR_BLOCKED", "error_type": type(exc).__name__, "error": str(exc)}
        finally:
            socket_module.send_msg = original_send
            if original_connect:
                connection_type.connect = original_connect
            if receipt.state.get("budget_stop"):
                receipt.state["status"] = "BUDGET_STOP"
            receipt.state["session_used"] = {key: value - receipt.state.get("session_start_used", {}).get(key, 0)
                                             for key, value in receipt.state["used"].items()}
            receipt.state["ended_at"] = now()
            receipt.save()
    return receipt.state


def sdk_identity(sdk, distribution=None):
    """Distribution 0.9.4 uses wire protocol string 00.9.40 in __version__."""
    distribution = distribution or importlib.metadata.distribution("baostock")
    if distribution.version != SDK_VERSION:
        raise ValueError("Installed BaoStock distribution must be 0.9.4")
    installed_init = Path(distribution.locate_file("baostock/__init__.py")).resolve()
    if Path(sdk.__file__).resolve() != installed_init:
        raise ValueError("Loaded SDK does not match the verified distribution path")
    metadata_files = [p for p in distribution.files or [] if str(p).replace("\\", "/").endswith(".dist-info/METADATA")]
    if len(metadata_files) != 1:
        raise ValueError("Unambiguous SDK distribution METADATA required")
    metadata_bytes = Path(distribution.locate_file(metadata_files[0])).read_bytes()
    protocol = str(getattr(sdk, "__version__", "UNKNOWN"))
    if protocol != "00.9.40":
        raise ValueError("Unexpected BaoStock 0.9.4 wire protocol version")
    return {"sdk_distribution_version": distribution.version, "sdk_protocol_version": protocol,
            "sdk_distribution_metadata_sha256": digest(metadata_bytes),
            "sdk_loaded_path": str(installed_init),
            "sdk_version_basis": "Distribution METADATA Version; __version__ is BAOSTOCK_CLIENT_VERSION wire protocol"}


def worker(output, sdk_path):
    receipt = Receipt(output)
    try:
        config_bytes = (receipt.output / "CONFIG.json").read_bytes()
        if digest(config_bytes) != receipt.state["config_sha256"]:
            raise ValueError("Registered configuration hash mismatch")
        config = json.loads(config_bytes)
        validate_config(config)
        if sdk_path:
            sys.path.insert(0, str(Path(sdk_path).resolve()))
        sdk = importlib.import_module("baostock")
        receipt.state.update(sdk_identity(sdk))
        package = Path(sdk.__file__).parent
        source_hashes = {p.relative_to(package).as_posix(): digest(p.read_bytes()) for p in sorted(package.rglob("*.py"))}
        receipt.state.update(sdk_source_sha256=digest(encoded(source_hashes)), sdk_source_files=source_hashes,
                             worker_pid=os.getpid(), python_version=sys.version)
        receipt.save()
        context = importlib.import_module("baostock.common.context")
        if getattr(context, "apiKey", "0") != "0":
            raise ValueError("Only default anonymous access is authorized")
        sock = importlib.import_module("baostock.util.socketutil")
        socket.setdefaulttimeout(12)
        with (receipt.output / "SDK_DIAGNOSTICS.txt").open("x", encoding="utf-8") as diagnostics:
            with redirect_stdout(diagnostics), redirect_stderr(diagnostics):
                collect(config, receipt, sdk, sock, context)
    except Exception as exc:
        receipt.state.update(status="FAILED", ended_at=now(), error_type=type(exc).__name__, error=str(exc))
        receipt.save()
    return 0 if receipt.state["status"] == "COMPLETE" else 2


def supervise(output, sdk_path, wall_seconds=MAX_WALL_SECONDS):
    """Hard-stop and wait for the worker before updating its persistent receipt."""
    if not 0 < wall_seconds <= MAX_WALL_SECONDS:
        raise ValueError("Worker wall timeout must be in (0,1200]")
    command = [sys.executable, str(Path(__file__).resolve()), "--_worker", "--output", str(output)]
    if sdk_path:
        command += ["--sdk-path", str(sdk_path)]
    options = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    receipt = Receipt(output)
    receipt.state.update(supervisor_pid=os.getpid(), worker_wall_seconds=wall_seconds)
    receipt.save()
    # No parent writes while the worker is alive: that would race its reservations.
    try:
        process = subprocess.Popen(command, **options)
    except OSError as exc:
        receipt.state.update(status="PROCESS_START_FAILED", ended_at=now(), error=str(exc))
        receipt.save()
        return receipt.state
    deadline = time.monotonic() + wall_seconds
    interrupted = False
    try:
        while process.poll() is None and time.monotonic() < deadline:
            time.sleep(min(0.25, max(0, deadline - time.monotonic())))
    except KeyboardInterrupt:
        interrupted = True
    if process.poll() is None:
        process.kill()
        process.wait(timeout=10)
        receipt = Receipt(output)
        for entry in receipt.state["queries"]:
            if entry["status"] == "STARTED":
                entry.update(status="INTERRUPTED" if interrupted else "TIMEOUT", ended_at=now())
        receipt.state.update(status="INTERRUPTED" if interrupted else "TIMEOUT", ended_at=now(),
                             process_returncode=process.returncode,
                             incomplete_response_bytes="UNKNOWN_FOR_STARTED_REQUESTS")
        receipt.save()
    else:
        receipt = Receipt(output)
        receipt.state["process_returncode"] = process.returncode
        if receipt.state["status"] in {"REGISTERED", "RUNNING"}:
            receipt.state.update(status="WORKER_FAILED", ended_at=now(),
                                 incomplete_response_bytes="UNKNOWN_FOR_STARTED_REQUESTS")
        receipt.save()
    return receipt.state


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config")
    parser.add_argument("--sdk-path")
    parser.add_argument("--prior-receipt", help="Resume a stopped matching study with cumulative budget and immutable prior-file references")
    parser.add_argument("--output", required=True)
    parser.add_argument("--wall-seconds", type=float, default=MAX_WALL_SECONDS)
    parser.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args._worker:
        return worker(args.output, args.sdk_path)
    if not args.config or not 0 < args.wall_seconds <= MAX_WALL_SECONDS:
        parser.error("--config and wall-seconds in (0,1200] are required")
    _, receipt = initialize(args.config, args.output, args.prior_receipt)
    state = supervise(receipt.output, args.sdk_path, args.wall_seconds)
    print(json.dumps({"status": state["status"], "output": str(receipt.output), "used": state["used"],
                      "successful_queries": sum(q["status"] == "SUCCESS" for q in state["queries"]),
                      "planned_queries": len(state["queries"])}, ensure_ascii=False))
    return 0 if state["status"] == "COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
