"""Root-run, offline M12 analysis of a finalized full collector archive.

Source bytes stay local. Importing this file never opens a network connection.
Only one daily partition and one security history are materialized at a time.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
import m12_collect as collector
from quant_research.market_price_volume import (RAW_FIELDS, MONTHS, MarketPoolAccumulator,
    observations_for_code, _config)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


CODE_FILES = ("scripts/m12_run.py", "scripts/m12_collect.py", "scripts/m11_collect.py",
              "src/quant_research/market_price_volume.py", "src/quant_research/price_volume.py")
IMPORTED_CODE_HASHES = {name: sha(ROOT / name) for name in CODE_FILES}


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def load_json(path, expected=None):
    if expected is not None and sha(path) != expected:
        raise ValueError("Artifact hash mismatch: " + str(path))
    return json.loads(Path(path).read_text(encoding="utf-8"))


def resolve_path(root, value, roots):
    path = (root / value).resolve()
    if not any(path == allowed or allowed in path.parents for allowed in roots):
        raise ValueError("Artifact escapes its bound source archive")
    return path


def _ancestry(source, receipt, config_hash, calendar_hash):
    """Authorize inherited absolute paths only through verified receipt roots."""
    roots, receipt_hashes, visited = {source}, {}, set()
    owner, current = source, receipt
    expected_config_hash = config_hash
    while True:
        if owner in visited:
            raise ValueError("Cyclic source receipt ancestry")
        visited.add(owner)
        if current.get("config_sha256") != expected_config_hash or current.get("calendar_sha256") != calendar_hash:
            raise ValueError("Ancestor config/calendar binding mismatch")
        current_config = load_json(owner / "CONFIG.json", expected_config_hash)
        collector.validate_config(current_config); _config(current_config)
        index_path = resolve_path(owner, current["artifact_index_path"], {owner})
        index = load_json(index_path, current["artifact_index_sha256"])
        ledger = index["request_ledger"]
        if not ledger.get("sha256"):
            raise ValueError("Finalized request ledger hash required")
        ledger_path = resolve_path(owner, ledger["path"], {owner})
        if sha(ledger_path) != ledger["sha256"]:
            raise ValueError("Request ledger hash mismatch")
        own_path = owner / "SOURCE_RECEIPT.json"
        with ledger_path.open(encoding="utf-8") as stream:
            events = [json.loads(line) for line in stream if line.strip()]
        collector.verify_accounting(own_path, current, events)
        receipt_hashes[sha(own_path)] = current.get("stage")
        prior = current.get("prior_receipt")
        if not prior:
            break
        archived = load_json(resolve_path(owner, prior["archived_copy"], {owner}), prior["sha256"])
        prior_path = Path(prior["path"]).resolve()
        if load_json(prior_path, prior["sha256"]) != archived:
            raise ValueError("Archived/original prior receipt mismatch")
        old_config = load_json(prior_path.parent / "CONFIG.json", archived["config_sha256"])
        prior_config = current.get("prior_config")
        if prior_config:
            if (prior_config["sha256"] != archived["config_sha256"]
                    or Path(prior_config["path"]).resolve() != prior_path.parent / "CONFIG.json"
                    or load_json(resolve_path(owner, prior_config["archived_copy"], {owner}), prior_config["sha256"]) != old_config):
                raise ValueError("Prior configuration archived/original binding mismatch")
        if archived["config_sha256"] != current["config_sha256"]:
            if not prior_config:
                raise ValueError("Configuration amendment needs its archived prior config")
            expected_amendment = collector.compatible_amendment(archived, prior["sha256"], old_config, current_config, current["stage"])
            expected_amendment["config_sha256"] = current["config_sha256"]
            if current.get("transport_amendment") != expected_amendment:
                raise ValueError("Transport amendment receipt differs from the exact registered exception")
        expected_config_hash = archived["config_sha256"]
        owner, current = prior_path.parent, archived
        roots.add(owner)
    return roots, receipt_hashes


def audit_bundle(source, config_path, calendar_path):
    """Verify full-stage registration and partition manifests before statistics.

    Individual raw/projection contents are streamed and checked by ingest().
    A COMPLETE label alone never substitutes for all 2,539 required identities.
    """
    source, config_path = Path(source).resolve(), Path(config_path).resolve()
    config = load_json(config_path)
    collector.validate_config(config); _config(config)
    config_hash = sha(config_path)
    if load_json(source / "CONFIG.json", config_hash) != config:
        raise ValueError("Source configuration differs from analysis configuration")
    days, calendar_hash = collector.load_calendar(calendar_path, config["calendar_sha256"])
    receipt = load_json(source / "SOURCE_RECEIPT.json")
    if (receipt.get("study_id") != config["study_id"] or receipt.get("stage") != "full"
            or receipt.get("status") != "COMPLETE" or not receipt.get("ended_at")
            or receipt.get("limits") != config["limits"]):
        raise ValueError("A finalized COMPLETE full-stage receipt is required; samples cannot run research")
    roots, ancestor_hashes = _ancestry(source, receipt, config_hash, calendar_hash)
    plan = collector.query_plan(config, days, "full")
    actual_plan = load_json(source / "QUERY_PLAN.json", receipt["query_plan_sha256"])
    if actual_plan != plan or receipt.get("planned_query_count") != len(plan) or receipt.get("successful_planned_queries") != len(plan):
        raise ValueError("Full 2431 daily / 108 month-end partition plan required")
    gate = load_json(source / "GATE_RECEIPT.json", receipt["gate_receipt_sha256"])
    if (gate.get("status") != "ALLOW_FULL_COLLECTION" or gate.get("config_sha256") != config_hash
            or gate.get("sample_receipt_sha256") != receipt.get("sample_receipt_sha256")
            or ancestor_hashes.get(gate.get("sample_receipt_sha256")) != "sample"):
        raise ValueError("Full gate does not bind an archived sample ancestor")
    index = load_json(source / receipt["artifact_index_path"], receipt["artifact_index_sha256"])
    expected = {collector.query_id(q): q for q in plan}
    optional = {collector.query_id(q): q for q in collector.query_plan(config, days, "sample")}
    if not set(expected) <= set(index["queries"]) or set(index["queries"]) - set(expected) - set(optional):
        raise ValueError("Missing full partition or unexpected source query identity")
    entries = {}
    for key, reference in index["queries"].items():
        entry = load_json(resolve_path(source, reference["manifest_path"], {source}), reference["sha256"])
        if entry.get("query") != (expected.get(key) or optional[key]):
            raise ValueError("Query manifest identity mismatch")
        if key in expected and entry.get("status") != "SUCCESS":
            raise ValueError("Missing/failed required partition: " + key)
        entries[key] = entry
    return dict(source=source, roots=roots, config=config, config_path=config_path, calendar_path=Path(calendar_path).resolve(),
                days=days, receipt=receipt, entries=entries, plan=plan,
                source_receipt_sha256=sha(source / "SOURCE_RECEIPT.json"), config_sha256=config_hash,
                calendar_sha256=calendar_hash, artifact_index_sha256=receipt["artifact_index_sha256"])


def candidate_kind(code, from_daily):
    if re.fullmatch(r"(?:sh\.60\d{4}|sz\.(?:000|001|002|003|300|301)\d{3})", code):
        return "KNOWN_IDENTITY"
    if code.startswith(("sh.68", "bj.", "sh.9", "sz.2")):
        return "EXCLUDED_BOARD_OR_B_SHARE"
    return "UNKNOWN_IDENTITY" if from_daily else "NOT_A_DAILY_CANDIDATE"


def _number(value):
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (ValueError, TypeError) as exc:
        raise ValueError("Malformed numeric quote field") from exc
    if not math.isfinite(result):
        raise ValueError("Nonfinite source quote; missing fields must be explicit")
    return result


def price_row(row, fields):
    values = dict(zip(fields, row))
    numbers = {k: _number(values[k]) for k in RAW_FIELDS[2:]}
    for name in ("volume", "amount"):
        if numbers[name] is not None and numbers[name] < 0:
            raise ValueError("Negative source volume/amount")
    for name in ("tradestatus", "isST"):
        if numbers[name] not in (None, 0, 1):
            raise ValueError("Unknown nonmissing status code")
    prices = [numbers[k] for k in ("open", "high", "low", "close")]
    if all(p is not None and p > 0 for p in prices):
        op, hi, lo, cl = prices
        if hi < max(op, lo, cl) or lo > min(op, hi, cl):
            raise ValueError("Raw OHLC conflict")
    if numbers["adjustflag"] != 3:
        raise ValueError("Raw flag=3 required")
    return (values["date"], values["code"]) + tuple(numbers[k] for k in RAW_FIELDS[2:])


def _payload(bundle, entry):
    source, roots = bundle["source"], bundle["roots"]
    # Failed attempts are evidence too; verify without interpreting their values.
    for attempt in entry.get("attempts", []):
        if attempt.get("raw_path"):
            if sha(resolve_path(source, attempt["raw_path"], roots)) != attempt["sha256"]:
                raise ValueError("Attempt raw hash mismatch")
    raw_path = resolve_path(source, entry["raw_path"], roots)
    raw = load_json(raw_path, entry["sha256"])
    query = entry["query"]
    if (raw.get("query") != query or raw.get("status") != "SUCCESS" or str(raw.get("error_code")) != "0"
            or raw.get("source") != "BaoStock" or raw.get("sdk_version") != "0.9.4"):
        raise ValueError("Raw response identity/status mismatch")
    collector.validate_response(query, raw["fields"], raw["rows"], raw.get("response_day"))
    if raw.get("row_count") != len(raw["rows"]) or entry.get("row_count") != len(raw["rows"]):
        raise ValueError("Declared raw row count mismatch")
    if query["kind"] == "daily":
        projection = load_json(resolve_path(source, entry["projected_path"], roots), entry["projected_sha256"])
        if (projection.get("query") != query or projection.get("source_raw_sha256") != entry["sha256"]
                or projection.get("fields") != collector.PRICE_FIELDS or len(projection.get("rows", [])) != len(raw["rows"])):
            raise ValueError("Projection identity/field whitelist mismatch")
        indices = [raw["fields"].index(name) for name in collector.PRICE_FIELDS]
        if any(projected != [source_row[i] for i in indices] for source_row, projected in zip(raw["rows"], projection["rows"])):
            raise ValueError("Projection differs from original source values")
        return projection
    return raw


def ingest(bundle, database):
    """Stream verified partitions into a code/date indexed local SQLite file."""
    database = Path(database)
    if database.exists():
        raise FileExistsError("Never overwrite an existing quote database")
    connection = sqlite3.connect(str(database))
    connection.execute("PRAGMA cache_size=-32768")
    connection.execute("PRAGMA mmap_size=0")
    connection.execute("PRAGMA temp_store=FILE")
    connection.execute("PRAGMA synchronous=NORMAL")
    numeric = ",".join('"' + name + '" REAL' for name in RAW_FIELDS[2:])
    connection.execute("CREATE TABLE quotes(date TEXT NOT NULL, code TEXT NOT NULL," + numeric + ",PRIMARY KEY(code,date)) WITHOUT ROWID")
    columns = ",".join('"' + field + '"' for field in RAW_FIELDS)
    insert = "INSERT INTO quotes(" + columns + ") VALUES(" + ",".join("?" for _ in RAW_FIELDS) + ")"
    candidates, daily_union, excluded, snapshots, partition_counts = {}, set(), set(), {}, []
    try:
        for count, query in enumerate(bundle["plan"]):
            key = collector.query_id(query); payload = _payload(bundle, bundle["entries"][key])
            fields = payload["fields"]
            if query["kind"] == "daily":
                accepted = []
                for raw in payload["rows"]:
                    row = price_row(raw, fields)  # source checks cover excluded rows too
                    code = row[1]; kind = candidate_kind(code, True)
                    if kind == "EXCLUDED_BOARD_OR_B_SHARE":
                        excluded.add(code)
                        continue
                    candidates[code] = kind; daily_union.add(code); accepted.append(row)
                connection.executemany(insert, accepted)
                partition_counts.append(dict(date=query["date"], source_rows=len(payload["rows"]), candidate_rows=len(accepted)))
            else:
                codes = {raw[fields.index("code")] for raw in payload["rows"]}
                snapshots[query["date"][:7]] = codes
                for code in codes:
                    if candidate_kind(code, False) == "KNOWN_IDENTITY":
                        candidates[code] = "KNOWN_IDENTITY"
            if count % 64 == 0:
                connection.commit()
        # Optional sample snapshots do not determine research membership, but their bytes remain bound.
        used = {collector.query_id(q) for q in bundle["plan"]}
        for key, entry in bundle["entries"].items():
            if key not in used:
                if entry.get("status") == "SUCCESS":
                    _payload(bundle, entry)
                else:
                    for part in [entry] + entry.get("attempts", []):
                        if part.get("raw_path") and sha(resolve_path(bundle["source"], part["raw_path"], bundle["roots"])) != part["sha256"]:
                            raise ValueError("Optional sample attempt hash mismatch")
        connection.commit()
        union = set(candidates)
        membership = {month: snapshots[month] & union if month in snapshots else None for month in MONTHS}
        metadata = {month: dict(status="KNOWN" if members is not None else "UNKNOWN", n_members=len(members) if members is not None else None)
                    for month, members in membership.items()}
        audit = dict(status="COMPLETE_VENDOR_PARTITIONS_VALIDATED", independent_exchange_pit_certification=False,
            daily_partitions=len(partition_counts), monthly_snapshots=len(snapshots), candidate_union_count=len(union),
            daily_candidate_union_count=len(daily_union), membership_only_codes=sorted(union - daily_union),
            explicitly_excluded_daily_codes=sorted(excluded),
            unknown_identity_codes=sorted(code for code, state in candidates.items() if state == "UNKNOWN_IDENTITY"),
            row_count=int(connection.execute("SELECT count(*) FROM quotes").fetchone()[0]), daily_coverage=partition_counts,
            membership=[dict(month=month, **metadata[month]) for month in MONTHS],
            statement="Complete requested vendor partitions; no claim of an omission-free historical exchange roster or original PIT vintage")
        return candidates, membership, metadata, audit
    finally:
        connection.close()


def run(config_path, source, output, calendar_path=None):
    if {name: sha(ROOT / name) for name in CODE_FILES} != IMPORTED_CODE_HASHES:
        raise RuntimeError("Analysis source changed after import; restart before binding execution")
    config_path = Path(config_path).resolve()
    config = load_json(config_path)
    calendar_path = Path(calendar_path).resolve() if calendar_path else ROOT / config["calendar"]
    bundle = audit_bundle(source, config_path, calendar_path)
    output = Path(output).resolve(); output.mkdir(parents=True, exist_ok=False)
    write_json(output / "RUN_STATUS.json", dict(status="VERIFYING_PARTITIONS", started_at=datetime.now(timezone.utc).isoformat()))
    database = output / "quotes.sqlite"
    try:
        candidates, membership, metadata, audit = ingest(bundle, database)
        if not candidates:
            raise ValueError("No historical candidate identities; no price research can run")
        write_json(output / "DATA_AUDIT.json", audit)
        analysis_config = dict(config, instruments=sorted(candidates), identity_status_by_code=candidates)
        accumulator = MarketPoolAccumulator(metadata, analysis_config)
        connection = sqlite3.connect(str(database))
        connection.execute("PRAGMA cache_size=-16384"); connection.execute("PRAGMA mmap_size=0")
        coverage, first = [], True
        try:
            for code in sorted(candidates):
                frame = pd.read_sql_query("SELECT * FROM quotes WHERE code=? ORDER BY date", connection, params=(code,))
                observations = observations_for_code(frame, code, bundle["days"], membership, analysis_config)
                accumulator.add_frame(observations)
                for name in ("eligibility_reasons", "known_exclusion_reasons", "unknown_reasons"):
                    observations[name] = observations[name].map(lambda values: json.dumps(values, ensure_ascii=False))
                observations.to_csv(output / "OBSERVATIONS.csv", mode="w" if first else "a", index=False, header=first, float_format="%.17g")
                first = False
                coverage.append(dict(code=code, identity_status=candidates[code], raw_rows=len(frame),
                    first_observed=frame.date.min() if len(frame) else None, last_observed=frame.date.max() if len(frame) else None,
                    missing_calendar_rows=len(bundle["days"]) - len(frame), explicit_suspended_rows=int(frame.tradestatus.eq(0).sum()),
                    st_rows=int(frame.isST.eq(1).sum()), membership_months=sum(code in (m or set()) for m in membership.values()),
                    nonpositive_reference_rows=int(frame.preclose.le(0).sum()),
                    **{"missing_" + name: int(frame[name].isna().sum()) for name in RAW_FIELDS[2:]}))
        finally:
            connection.close()
        monthly, summary = accumulator.finalize()
        summary.update(data_origin="REAL_DERIVED", research_status="EXPLORATORY_AFTER_OBSERVED_M11",
            study_status="CONDITIONAL_OBSERVED_PRICE_SAMPLE", source_partition_status=audit["status"],
            identity_status="UNRESOLVED_IDENTITIES" if audit["unknown_identity_codes"] else "NO_UNRESOLVED_PREFIX_IDENTITIES",
            independent_exchange_pit_certification=False, real_accounts=0)
        monthly.to_csv(output / "MONTHLY_IC.csv", index=False, float_format="%.17g")
        pd.DataFrame(coverage).to_csv(output / "COVERAGE.csv", index=False)
        write_json(output / "SUMMARY.json", summary)
        current_hashes = {name: sha(ROOT / name) for name in CODE_FILES}
        if current_hashes != IMPORTED_CODE_HASHES or sha(bundle["source"] / "SOURCE_RECEIPT.json") != bundle["source_receipt_sha256"]:
            raise RuntimeError("Bound source or execution code changed during analysis")
        provenance = dict(study_id=config["study_id"], price_basis=config["price_basis"], data_origin="REAL_DERIVED",
            code_hashes=current_hashes, code_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            config_sha256=bundle["config_sha256"], calendar_sha256=bundle["calendar_sha256"],
            source_receipt_sha256=bundle["source_receipt_sha256"], source_artifact_index_sha256=bundle["artifact_index_sha256"],
            source_path=str(bundle["source"]), config_path=str(config_path), calendar_path=str(calendar_path),
            plan_sha256=sha(ROOT / "docs/M12_PLAN.md"), collector_code_at_collection=bundle["receipt"].get("collector_source_sha256"),
            sdk_source_sha256=bundle["receipt"].get("sdk_source_sha256"), real_accounts=0, holdout_open=False, paper_live=False,
            source_transport_amendment=bundle["receipt"].get("transport_amendment"),
            raw_redistribution="Local source archive and quote database are not permission to redistribute provider records",
            completed_at=datetime.now(timezone.utc).isoformat())
        write_json(output / "PROVENANCE.json", provenance)
        write_json(output / "RUN_STATUS.json", dict(status="COMPLETE", observation_count=summary["observation_count"], completed_at=provenance["completed_at"]))
        write_json(output / "ARTIFACT_HASHES.json", {p.name: sha(p) for p in sorted(output.iterdir()) if p.is_file()})
        return summary
    except Exception as exc:
        write_json(output / "RUN_STATUS.json", dict(status="FAILED", error_type=type(exc).__name__, error=str(exc)))
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True); parser.add_argument("--source", required=True)
    parser.add_argument("--output", required=True); parser.add_argument("--calendar")
    args = parser.parse_args(argv)
    summary = run(args.config, args.source, args.output, args.calendar)
    print(json.dumps({"status": summary["study_status"], "observations": summary["observation_count"],
                      "months": summary["month_count"], "real_accounts": 0}))


if __name__ == "__main__":
    main()
