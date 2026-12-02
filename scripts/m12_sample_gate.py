"""Offline source-capability gate; never fetches data or computes strategy returns."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from m12_collect import SAMPLE_DATES, PRICE_FIELDS, load_calendar, query_id, validate_response


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_bound(root, path, expected):
    target = (root / path).resolve()
    if sha(target) != expected:
        raise ValueError("Source hash mismatch: " + str(target))
    return json.loads(target.read_bytes())


def records(receipt_path):
    receipt_path = Path(receipt_path).resolve()
    root = receipt_path.parent
    receipt = json.loads(receipt_path.read_bytes())
    if receipt["status"] in {"REGISTERED", "RUNNING"}:
        raise ValueError("Source collection must have stopped before its audit")
    index = read_bound(root, receipt["artifact_index_path"], receipt["artifact_index_sha256"])
    ledger = index["request_ledger"]
    if ledger["sha256"] and sha(root / ledger["path"]) != ledger["sha256"]:
        raise ValueError("Request ledger hash mismatch")
    result = {}
    for key, ref in index["queries"].items():
        item = read_bound(root, ref["manifest_path"], ref["sha256"])
        if key != query_id(item["query"]):
            raise ValueError("Query index identity mismatch")
        if item.get("raw_path"):
            item["payload"] = read_bound(root, item["raw_path"], item["sha256"])
            if item["payload"]["query"] != item["query"]:
                raise ValueError("Raw payload/query scope mismatch")
            if item["status"] == "SUCCESS":
                payload = item["payload"]
                if payload["status"] != "SUCCESS":
                    raise ValueError("Successful metadata points to a failed source payload")
                validate_response(item["query"], payload["fields"], payload["rows"], payload.get("response_day"))
        if item.get("projected_path"):
            item["projection"] = read_bound(root, item["projected_path"], item["projected_sha256"])
            if item["projection"]["source_raw_sha256"] != item["sha256"]:
                raise ValueError("Projection is not bound to its raw response")
            if item["projection"]["fields"] != PRICE_FIELDS:
                raise ValueError("Research projection must use the exact price whitelist")
            if item["projection"]["query"] != item["query"]:
                raise ValueError("Projection/query scope mismatch")
            positions = [item["payload"]["fields"].index(f) for f in PRICE_FIELDS]
            if item["projection"]["rows"] != [[row[i] for i in positions] for row in item["payload"]["rows"]]:
                raise ValueError("Projected values differ from the bound raw source")
        if item["status"] == "SUCCESS" and ("payload" not in item or
                (item["query"]["kind"] == "daily" and "projection" not in item)):
            raise ValueError("Successful source requires its complete raw/projection artifacts")
        result[key] = item
    return receipt, result


def row_map(payload):
    return {row[payload["fields"].index("code")]: dict(zip(payload["fields"], row)) for row in payload["rows"]}


def semantic_checks(daily, universe, day, pattern):
    """Missing status/volume stays unknown; no eligibility inference here."""
    errors, counters = [], Counter()
    for code, row in daily.items():
        if row["date"] != day or row["adjustflag"] != "3":
            errors.append({"code": code, "field": "date_or_adjustflag", "reason": "WRONG_SOURCE_SCOPE"})
        if row["tradestatus"] not in {"0", "1"} or row["isST"] not in {"0", "1"}:
            counters["unknown_status_rows"] += 1
        counters["suspended_rows"] += row["tradestatus"] == "0"
        counters["st_rows"] += row["isST"] == "1"
        numbers = {}
        for field in ("open", "high", "low", "close", "preclose", "volume", "amount"):
            try:
                value = Decimal(row[field])
                if not value.is_finite():
                    raise InvalidOperation
                numbers[field] = value
            except (InvalidOperation, KeyError):
                counters["unknown_" + field] += 1
        if all(k in numbers for k in ("open", "high", "low", "close")):
            if (numbers["low"] > min(numbers["open"], numbers["close"]) or
                    numbers["high"] < max(numbers["open"], numbers["close"])):
                errors.append({"code": code, "field": "ohlc", "reason": "PRICE_ORDER_CONFLICT"})
        if any(numbers.get(k, 0) < 0 for k in ("volume", "amount")):
            errors.append({"code": code, "field": "volume_or_amount", "reason": "NEGATIVE_VALUE"})
    a = {c for c in daily if re.fullmatch(pattern, c)}
    b = {c for c in universe if re.fullmatch(pattern, c)}
    return dict(date=day, daily_rows=len(daily), universe_rows=len(universe),
                allowed_daily_rows=len(a), allowed_universe_rows=len(b),
                only_daily=sorted(a-b), only_universe=sorted(b-a),
                unknown_daily_identities=sorted(c for c in daily if not re.fullmatch(pattern, c)
                    and not (c.startswith(("sh.68", "sh.900", "sz.200", "bj.")))),
                counts=dict(counters), errors=errors)


def historical_crosscheck(m11_receipt_path, current):
    """Compare price columns only against archived earlier retrieval, never IC."""
    if not m11_receipt_path:
        return {"status": "NOT_PROVIDED", "matched_rows": 0, "differences": []}
    path = Path(m11_receipt_path).resolve()
    prior = json.loads(path.read_bytes())
    matches, differences = 0, []
    for entry in prior["queries"]:
        query = entry.get("query", {})
        if entry.get("status") != "SUCCESS" or query.get("kind") != "raw":
            continue
        data = read_bound(path.parent, entry["raw_path"], entry["sha256"])
        for values in data["rows"]:
            row = dict(zip(data["fields"], values))
            key = (row["date"], row["code"])
            if key not in current:
                continue
            matches += 1
            for field in PRICE_FIELDS:
                if field not in row:
                    continue
                old, new = row[field], current[key][field]
                if old == new:
                    continue
                try:
                    if Decimal(old) == Decimal(new):
                        continue
                except InvalidOperation:
                    pass
                differences.append(dict(date=key[0], code=key[1], field=field,
                                        archived=old, current=new, reason="SOURCE_RETRIEVAL_DIFFERENCE"))
    return dict(status="PASS" if matches and not differences else "REVIEW_REQUIRED",
                prior_receipt_sha256=sha(path), matched_rows=matches, differences=differences)


def audit(config_path, calendar_path, receipt_path, active_hours_used, m11_receipt_path=None):
    config = json.loads(Path(config_path).read_bytes())
    if not math.isfinite(active_hours_used) or not 0 <= active_hours_used <= config["limits"]["aggregate_agent_hours"]:
        raise ValueError("Active session consumption must be finite and within the cumulative cap")
    sessions, _ = load_calendar(calendar_path, config["calendar_sha256"])
    receipt, items = records(receipt_path)
    if receipt["config_sha256"] != sha(config_path):
        raise ValueError("Receipt/config hash mismatch")
    blockers, samples, observed, elapsed, daily_bytes = [], [], {}, [], []
    for day in SAMPLE_DATES:
        d, u = items.get("daily_" + day, {}), items.get("universe_" + day, {})
        for kind, item in (("daily", d), ("universe", u)):
            if item.get("status") != "SUCCESS":
                blockers.append(dict(date=day, kind=kind, status=item.get("status", "NOT_ATTEMPTED"),
                                     fields=PRICE_FIELDS if kind == "daily" else ["code", "tradeStatus", "code_name"],
                                     affected_path="HISTORICAL_UNIVERSE_AND_F10_PRICE_RESEARCH",
                                     error=item.get("payload", {}).get("error")))
        if d.get("status") == "SUCCESS":
            for code, row in row_map(d["projection"]).items():
                observed[(day, code)] = row
            payload = d["payload"]
            seconds = (datetime.fromisoformat(payload["ended_at"]) - datetime.fromisoformat(payload["started_at"])).total_seconds()
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError("Source elapsed time must be positive before estimating full collection")
            elapsed.append(seconds)
            daily_bytes.append(len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")))
        if d.get("status") == u.get("status") == "SUCCESS":
            checked = semantic_checks(row_map(d["projection"]), row_map(u["payload"]), day, config["allowed_code_pattern"])
            samples.append(checked)
            if checked["errors"] or checked["only_daily"] or checked["only_universe"]:
                blockers.append(dict(date=day, kind="SEMANTIC_OR_IDENTITY_CONFLICT", details=checked))
    cross = historical_crosscheck(m11_receipt_path, observed)
    if observed and cross["status"] != "PASS":
        blockers.append(dict(kind="PRIOR_PRICE_CROSSCHECK", details=cross))
    # Conservative screening, not a guarantee: max observed date cost + 25% margin.
    # Parsed payload bytes exceed the original decoded tabular response in this endpoint.
    estimates = {"source_calls": 2431 + 108 * 4 + receipt["used"]["source_attempts"] + 20,
                 "additional_bytes": int(max(daily_bytes) * 2431 * 1.25 + 108 * 400000) if daily_bytes else None,
                 "additional_hours": max(elapsed) * 2431 * 1.25 / 3600 + 108 * 12 / 3600 if elapsed else None,
                 "basis": "Maximum successful fixed-date daily sample with 25% margin; four pages per monthly universe; no fabricated estimate if none succeeds"}
    limits = config["limits"]
    if estimates["source_calls"] > limits["source_attempts"]:
        blockers.append(dict(kind="ESTIMATED_REQUEST_LIMIT"))
    if estimates["additional_bytes"] is not None and estimates["additional_bytes"] + receipt["used"]["saved_response_bytes"] > limits["saved_response_bytes"]:
        blockers.append(dict(kind="ESTIMATED_BYTE_LIMIT"))
    if estimates["additional_hours"] is not None and estimates["additional_hours"] + active_hours_used > limits["aggregate_agent_hours"]:
        blockers.append(dict(kind="ESTIMATED_ACTIVE_TIME_LIMIT", used_hours=active_hours_used))
    return dict(study_id=config["study_id"], status="BLOCKED_SOURCE_SAMPLE" if blockers else "ALLOW_FULL_COLLECTION",
                config_sha256=sha(config_path), sample_receipt_sha256=sha(receipt_path),
                author_type="AGENT_ENGINEERING_GATE_NOT_HUMAN_SIGNOFF", source_used=receipt["used"],
                sample_dates=SAMPLE_DATES, samples=samples, crosscheck=cross, blockers=blockers,
                estimates=estimates, active_hours_used=active_hours_used, real_account_runs=0,
                identity_scope="VENDOR_HISTORICAL_FRAME_NOT_INDEPENDENT_EXCHANGE_CENSUS",
                measured_decoded_bytes_not_wire=True, market_outcome_selection=False)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", required=True)
    p.add_argument("--calendar", required=True)
    p.add_argument("--receipt", required=True)
    p.add_argument("--active-hours-used", required=True, type=float)
    p.add_argument("--m11-receipt")
    p.add_argument("--output", required=True)
    a = p.parse_args()
    result = audit(a.config, a.calendar, a.receipt, a.active_hours_used, a.m11_receipt)
    with Path(a.output).open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")
    print(json.dumps({"status": result["status"], "blockers": len(result["blockers"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
