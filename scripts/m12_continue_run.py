"""Run the registered conditional price study after a bounded collection ends.

All registered partitions remain in the coverage ledger. Only validated success
payloads enter SQLite; missing partitions leave missing dates/member snapshots.
No network operations, parameter search, account returns or date-axis deletion.
"""
from __future__ import annotations

import argparse
import atexit
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import json
import multiprocessing
from pathlib import Path
import sqlite3
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))
import m12_collect as original_collector
import m12_continue_collect as collector
import m12_run as original_runner
from quant_research.market_price_volume_partial import observations_for_code, MarketPoolAccumulator, _config

sha, load_json, write_json = original_runner.sha, original_runner.load_json, original_runner.write_json
CODE_FILES = tuple(dict.fromkeys(original_runner.CODE_FILES + (
    "scripts/m12_continue_collect.py", "scripts/m12_continue_run.py", "scripts/m12_gap_collect.py",
    "scripts/m12_gap_resume.py",
    "src/quant_research/market_price_volume_partial.py",
    "reports/m12_continuation/TRANSPORT_RECOVERY_REGISTRATION.json")))
IMPORTED_HASHES = {name: sha(ROOT / name) for name in CODE_FILES}
_WORKER_STATE = None


def audit_bundle(source, config_path, calendar_path):
    source, config_path = Path(source).resolve(), Path(config_path).resolve()
    config = load_json(config_path); _config(config)
    verified = collector.verify_archive(source / "SOURCE_RECEIPT.json")
    receipt, entries = verified["state"], verified["queries"]
    if not receipt.get("ended_at") or receipt.get("status") in {"RUNNING", "REGISTERED"}:
        raise ValueError("Collection must be frozen before conditional price analysis")
    if load_json(source / "CONTINUATION_CONFIG.json", sha(config_path)) != config:
        raise ValueError("Analysis continuation configuration differs from the source registration")
    base = load_json(source / "CONFIG.json", config["base_config_sha256"])
    extra_roots, recovery = set(), None
    prior_reference = receipt["prior_receipt"]
    if receipt.get("reconciliation"):
        reference = receipt["reconciliation"]
        registered = ROOT / "reports/m12_continuation/TRANSPORT_RECOVERY_REGISTRATION.json"
        if reference["sha256"] != sha(registered):
            raise ValueError("Source recovery requires the registered exact incident evidence")
        recovery = load_json(source / reference["path"], reference["sha256"])
        failed_path = Path(prior_reference["path"]).resolve()
        failed = load_json(failed_path, recovery["failure_receipt_sha256"])
        if (prior_reference["sha256"] != recovery["failure_receipt_sha256"] or
                receipt.get("original_sample_receipt") != failed["prior_receipt"]):
            raise ValueError("Recovery cannot substitute its original sample ancestor")
        # The collector's explicit reconciliation audit checks the failed local
        # write without inventing a missing END or its unarchived response.
        # The unchanged ordinary ancestry verifier is still used for sample_v2/v1.
        extra_roots.add(failed_path.parent)
        prior_reference = receipt["original_sample_receipt"]
    prior_path = Path(prior_reference["path"]).resolve()
    prior = load_json(prior_path, config["prior_receipt_sha256"])
    collector.validate_continuation(config, base, config["base_config_sha256"], sha(prior_path))
    days, calendar_hash = original_collector.load_calendar(calendar_path, base["calendar_sha256"])
    roots, _ = original_runner._ancestry(prior_path.parent, prior, config["base_config_sha256"], calendar_hash)
    roots.update(extra_roots | {source})
    plan = original_collector.query_plan(base, days, "full")
    if load_json(source / "QUERY_PLAN.json", receipt["query_plan_sha256"]) != plan:
        raise ValueError("Registered full date universe cannot shrink to the observed subset")
    success_plan, coverage = partition_selection(plan, entries)
    return dict(source=source, roots=roots, config=config, base_config=base, config_path=config_path,
                calendar_path=Path(calendar_path).resolve(), days=days, receipt=receipt, entries=entries,
                plan=success_plan, registered_plan=plan, partition_coverage=coverage,
                source_receipt_sha256=sha(source / "SOURCE_RECEIPT.json"), config_sha256=sha(config_path),
                calendar_sha256=calendar_hash, artifact_index_sha256=receipt["artifact_index_sha256"],
                unknown_incomplete_response_bytes=verified["unknown_incomplete_bytes"],
                source_recovery=recovery)


def partition_selection(plan, entries):
    """Keep the complete requested date denominator separate from ingestible rows."""
    expected = {original_collector.query_id(q) for q in plan}
    if not expected <= set(entries):
        raise ValueError("Every registered partition requires an explicit terminal coverage record")
    terminal = {"SUCCESS", "FAILED", "RESPONSE_REJECTED", "ISOLATED_EXHAUSTED", "NOT_ATTEMPTED",
                "NOT_ATTEMPTED_BUDGET", "INTERRUPTED", "BUDGET_STOP"}
    coverage = []
    for q in plan:
        key = original_collector.query_id(q); entry = entries[key]
        if entry.get("query") != q or entry.get("status") not in terminal:
            raise ValueError("Unfrozen or mismatched partition: " + key)
        coverage.append(dict(query_id=key, kind=q["kind"], date=q["date"], status=entry["status"],
                             row_count=entry.get("row_count") if entry["status"] == "SUCCESS" else None,
                             source_hash=entry.get("sha256")))
    success_plan = [q for q in plan if entries[original_collector.query_id(q)]["status"] == "SUCCESS"]
    return success_plan, coverage


def audit_gap_bundle(source, config_path, calendar_path, registration_path):
    """Use a separately authorized source revision with unchanged research maths."""
    import m12_gap_collect as gap_collector
    source = Path(source).resolve()
    registration_path = Path(registration_path).resolve()
    registration = load_json(registration_path)
    if (registration["research_config_sha256"] != sha(config_path)
            or registration.get("real_accounts_authorized") is not False
            or registration.get("holdout_open") is not False
            or registration.get("paper_live") is not False):
        raise ValueError("Gap repair must bind unchanged research and closed account/holdout gates")
    candidate_receipt = load_json(source / "SOURCE_RECEIPT.json")
    if candidate_receipt.get("collection_mode") == "M12_GAP_REPAIR_RESUME_V1":
        import m12_gap_resume as resume_collector
        checked = resume_collector.verify_archive(source / "SOURCE_RECEIPT.json")
    else:
        checked = gap_collector.verify_archive(source / "SOURCE_RECEIPT.json")
    receipt, entries = checked["state"], checked["queries"]
    if (not receipt.get("ended_at") or receipt.get("status") not in {"COMPLETE", "PARTIAL_SOURCE"}
            or receipt.get("inflight") != []):
        raise ValueError("Gap analysis requires a frozen terminal source")
    reference = receipt["gap_registration"]
    if (reference["sha256"] != sha(registration_path)
            or load_json(source / reference["path"], sha(registration_path)) != registration):
        raise ValueError("Gap source registration differs from the authorized data revision")
    parent = receipt.get("original_parent_receipt", receipt["prior_receipt"])
    if parent["sha256"] != registration["prior_receipt_sha256"]:
        raise ValueError("Gap source cannot substitute its parent archive")
    bundle = audit_bundle(Path(parent["path"]).parent, config_path, calendar_path)
    if checked["plan"] != bundle["registered_plan"]:
        raise ValueError("Gap repair cannot shrink the original date denominator")
    plan, coverage = partition_selection(bundle["registered_plan"], entries)
    bundle.update(source=source, roots=bundle["roots"] | {source} | set(checked.get("extra_roots", [])), receipt=receipt,
                  entries=entries, plan=plan, partition_coverage=coverage,
                  source_receipt_sha256=sha(source / "SOURCE_RECEIPT.json"),
                  artifact_index_sha256=receipt["artifact_index_sha256"],
                  unknown_incomplete_response_bytes=receipt.get("incomplete_response_bytes_unknown", False),
                  data_revision=dict(id=registration["data_revision_id"],
                      registration_sha256=sha(registration_path),
                      gap_query_plan_sha256=reference["query_plan_sha256"],
                      parent_source_receipt_sha256=parent["sha256"],
                      transport_recovery=receipt.get("resume_registration"),
                      plan_sha256=sha(ROOT / "docs/M12_GAP_REPAIR_PLAN.md")))
    return bundle


def mark_history_source_uncertainty(observations, missing_source_dates):
    """Insufficient observed rows must not imply a proven short listing history.

    This never admits another pair: it changes INELIGIBLE to UNKNOWN when
    absent source partitions could explain the shortage of observed rows.
    """
    result = observations.copy()
    first_gap = min(missing_source_dates) if missing_source_dates else None
    result["history_evidence_status"] = "OBSERVED_ROWS_NOT_LEGAL_LISTING_AGE"
    if first_gap is None:
        return result
    for index, row in result.iterrows():
        if (row["membership_status"] != "MEMBER" or not row["anchor_date"] or
                row["anchor_date"] < first_gap or row["historical_rows"] >= 252):
            continue
        reason = "UNKNOWN_HISTORY_SOURCE_COVERAGE"
        result.at[index, "history_evidence_status"] = reason
        for field in ("known_exclusion_reasons", "eligibility_reasons"):
            result.at[index, field] = [x for x in row[field] if x != "INSUFFICIENT_OBSERVED_HISTORY"]
        result.at[index, "unknown_reasons"] = list(dict.fromkeys(row["unknown_reasons"] + [reason]))
        result.at[index, "eligibility_reasons"] = list(dict.fromkeys(result.at[index, "eligibility_reasons"] + [reason]))
        result.at[index, "eligibility_status"] = "UNKNOWN"
        result.at[index, "pair_status"] = "FEATURE_UNKNOWN"
    return result


def _initialize_code_worker(database, dates, membership, config, missing_source_dates, expected_hashes):
    """Each spawned process owns one read-only connection and fixed inputs."""
    global _WORKER_STATE
    if IMPORTED_HASHES != expected_hashes:
        raise RuntimeError("Worker source differs from the parent's bound execution code")
    connection = sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True)
    connection.execute("PRAGMA query_only=ON")
    connection.execute("PRAGMA cache_size=-4096")
    connection.execute("PRAGMA mmap_size=0")
    atexit.register(connection.close)
    _WORKER_STATE = connection, dates, membership, config, missing_source_dates


def _compute_code(code):
    if _WORKER_STATE is None:
        raise RuntimeError("Spawned code worker is not initialized")
    connection, dates, membership, config, missing_source_dates = _WORKER_STATE
    frame = pd.read_sql_query("SELECT * FROM quotes WHERE code=? ORDER BY date", connection, params=(code,))
    observations = observations_for_code(frame, code, dates, membership, config)
    observations = mark_history_source_uncertainty(observations, missing_source_dates)
    coverage = dict(code=code, identity_status=config["identity_status_by_code"][code], raw_rows=len(frame),
        first_observed=frame.date.min() if len(frame) else None,
        last_observed=frame.date.max() if len(frame) else None,
        missing_calendar_rows=len(dates) - len(frame),
        membership_months=sum(code in (members or set()) for members in membership.values()),
        eligible_months=int(observations.eligibility_status.eq("ELIGIBLE").sum()),
        paired_months=int(observations.pair_status.eq("PAIRED").sum()))
    return observations, coverage


def iter_code_observations(database, codes, dates, membership, config, missing_source_dates, workers=4):
    """Spawn independent code calculations, yielding the original sorted order.

    Small map batches bound buffered DataFrames even when CSV output is slow.
    A worker failure propagates; no failed identity is omitted or substituted.
    """
    if type(workers) is not int or not 1 <= workers <= 4:
        raise ValueError("Use one through four ordinary spawned workers")
    ordered = sorted(codes)
    if len(ordered) != len(set(ordered)):
        raise ValueError("Duplicate calculation identity")
    with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
            initializer=_initialize_code_worker,
            initargs=(str(database), dates, membership, config, missing_source_dates, IMPORTED_HASHES)) as pool:
        for first in range(0, len(ordered), 2 * workers):
            yield from pool.map(_compute_code, ordered[first:first + 2 * workers], chunksize=1)


def run(config_path, source, output, calendar_path=None, workers=4, gap_registration=None):
    if {p: sha(ROOT / p) for p in CODE_FILES} != IMPORTED_HASHES:
        raise RuntimeError("Source changed after import; restart before binding execution")
    config = load_json(config_path)
    calendar_path = Path(calendar_path) if calendar_path else ROOT / config["calendar"]
    bundle = (audit_gap_bundle(source, config_path, calendar_path, gap_registration)
              if gap_registration else audit_bundle(source, config_path, calendar_path))
    output = Path(output).resolve(); output.mkdir(parents=True, exist_ok=False)
    write_json(output / "RUN_STATUS.json", dict(status="VERIFYING_PARTITIONS", started_at=datetime.now(timezone.utc).isoformat()))
    database = output / "quotes.sqlite"
    try:
        candidates, membership, metadata, audit = original_runner.ingest(bundle, database)
        # The reused streaming loader sees only validated successes, never the full
        # coverage declaration. Override its complete-input label explicitly.
        counts = Counter(x["status"] for x in bundle["partition_coverage"])
        audit.update(status="COMPLETE_REGISTERED_PARTITIONS" if counts["SUCCESS"] == 2539 else "PARTIAL_SOURCE",
                     registered_partitions=2539, partition_status_counts=dict(counts),
                     partition_coverage=bundle["partition_coverage"],
                     unknown_incomplete_response_bytes=bundle["unknown_incomplete_response_bytes"],
                     source_recovery=bundle["source_recovery"],
                     statement="Conditional observations from validated partitions; failed and unattempted dates stay unknown. No independent historical exchange/PIT completeness claim.")
        write_json(output / "DATA_AUDIT.json", audit)
        pd.DataFrame(bundle["partition_coverage"]).to_csv(output / "PARTITION_COVERAGE.csv", index=False)
        analysis_config = dict(config, instruments=sorted(candidates), identity_status_by_code=candidates)
        accumulator = MarketPoolAccumulator(metadata, analysis_config)
        missing_source_dates = [x["date"] for x in bundle["partition_coverage"]
                                if x["kind"] == "daily" and x["status"] != "SUCCESS"]
        coverage, first = [], True
        results = iter_code_observations(database, candidates, bundle["days"], membership,
                                         analysis_config, missing_source_dates, workers)
        try:
            for ordinal, (observations, code_coverage) in enumerate(results):
                accumulator.add_frame(observations)
                if first and "f10_required_dates" in observations:
                    fields = ["month", "f10_dependency_start", "f10_dependency_end", "f10_required_dates"]
                    write_json(output / "DEPENDENCY_CALENDAR.json", observations[fields].to_dict(orient="records"))
                # Identical 105-date lists belong in one shared dependency table,
                # not repeated hundreds of thousands of times in the observation CSV.
                if "f10_required_dates" in observations:
                    observations = observations.drop(columns=["f10_required_dates"])
                for field in ("eligibility_reasons", "known_exclusion_reasons", "unknown_reasons", "descriptive_unknown_reasons"):
                    if field in observations:
                        observations[field] = observations[field].map(lambda value: json.dumps(value, ensure_ascii=False))
                observations.to_csv(output / "OBSERVATIONS.csv", mode="w" if first else "a", index=False,
                                    header=first, float_format="%.17g")
                first = False
                coverage.append(code_coverage)
                if ordinal % 200 == 0:
                    print(json.dumps(dict(stage="ANALYSING_FIXED_DATA", codes_complete=ordinal+1, codes_total=len(candidates))), flush=True)
        finally:
            results.close()
        monthly, summary = accumulator.finalize()
        total_pairs = int(monthly.n_pairs.sum())
        summary.update(analysis_id=config["analysis_id"], eligibility_version=config["eligibility_version"],
            data_origin="REAL_DERIVED", research_status="EXPLORATORY_AFTER_OBSERVED_M11",
            study_status="CONDITIONAL_OBSERVED_PRICE_SAMPLE" if total_pairs else "NO_ELIGIBLE_PRICE_PAIRS",
            source_partition_status=audit["status"], partition_status_counts=dict(counts),
            identity_status="UNRESOLVED_IDENTITIES" if audit["unknown_identity_codes"] else "NO_UNRESOLVED_PREFIX_IDENTITIES",
            independent_exchange_pit_certification=False, real_accounts=0,
            source_missingness="Not random: fixed calendar shards can have uneven coverage when collection stops. Conditions and all NaN months are retained.")
        if bundle.get("data_revision"):
            summary["data_revision"] = bundle["data_revision"]
            summary["source_missingness"] = "Fixed dependency-priority gap repair after observed results; conditional sample, not random missingness or independent blind validation."
        monthly.to_csv(output / "MONTHLY_IC.csv", index=False, float_format="%.17g")
        pd.DataFrame(coverage).to_csv(output / "COVERAGE.csv", index=False)
        write_json(output / "SUMMARY.json", summary)
        current = {p: sha(ROOT / p) for p in CODE_FILES}
        if current != IMPORTED_HASHES or sha(bundle["source"] / "SOURCE_RECEIPT.json") != bundle["source_receipt_sha256"]:
            raise RuntimeError("Bound code/source changed during analysis")
        write_json(output / "PROVENANCE.json", dict(study_id=config["study_id"], analysis_id=config["analysis_id"],
            eligibility_version=config["eligibility_version"], code_hashes=current,
            code_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            config_sha256=bundle["config_sha256"], base_config_sha256=config["base_config_sha256"],
            calendar_sha256=bundle["calendar_sha256"], source_receipt_sha256=bundle["source_receipt_sha256"],
            source_artifact_index_sha256=bundle["artifact_index_sha256"], source_path=str(bundle["source"]),
            data_revision=bundle.get("data_revision"),
            source_recovery_registration_sha256=sha(ROOT / "reports/m12_continuation/TRANSPORT_RECOVERY_REGISTRATION.json") if bundle["source_recovery"] else None,
            plan_sha256=sha(ROOT / "docs/M12_CONTINUATION_PLAN.md"), real_accounts=0, holdout_open=False,
            execution_parallelism=dict(workers=workers, start_method="spawn", aggregation_order="sorted(candidates)",
                                       maximum_submitted_codes=2 * workers),
            paper_live=False, data_origin="REAL_DERIVED", completed_at=datetime.now(timezone.utc).isoformat()))
        write_json(output / "RUN_STATUS.json", dict(status="COMPLETE", observation_count=summary["observation_count"],
            month_count=108, pipeline_runs=1, actual_price_research_runs=1 if total_pairs else 0, total_eligible_pairs=total_pairs,
            real_accounts=0, completed_at=datetime.now(timezone.utc).isoformat()))
        write_json(output / "ARTIFACT_HASHES.json", {p.name: sha(p) for p in sorted(output.iterdir()) if p.is_file()})
        return summary
    except Exception as exc:
        write_json(output / "RUN_STATUS.json", dict(status="FAILED", error_type=type(exc).__name__, error=str(exc)))
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", required=True); p.add_argument("--source", required=True)
    p.add_argument("--output", required=True); p.add_argument("--calendar")
    p.add_argument("--workers", type=int, choices=range(1, 5), default=4)
    p.add_argument("--gap-registration", help="Explicit fixed-gap authorization; does not change the research config")
    a = p.parse_args()
    summary = run(a.config, a.source, a.output, a.calendar, a.workers, a.gap_registration)
    print(json.dumps({"status": summary["study_status"], "observations": summary["observation_count"],
                      "source_status": summary["source_partition_status"], "real_accounts": 0}))


if __name__ == "__main__":
    main()
