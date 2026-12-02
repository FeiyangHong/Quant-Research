"""Compare the two completed, frozen M12 data revisions without recomputing an IC."""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
import csv
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / "runs/m12_continuation_parallel_v1"
NEW = ROOT / "runs/m12_gap_repair_v1"
MONTHS = tuple(f"{year}-{month:02}" for year in range(2016, 2025) for month in range(1, 13))
CALENDAR = ROOT / "tests/fixtures/m5_verified_calendar_2015_2024.json"
CALENDAR_SHA = "d2975e5273586d38907a6cb0784a70d0b92261d57cca54cb9015539809538103"
CONFIG_SHA = "57992d8532acf51ac2b72adba20f0c60dee9c6c4a354959c9aae2c59ee286879"
SOURCES = ("a1e80c8b872515ba3a757dd13287e2f881ee4fb310a582deada61b59518f9867",
           "70237974d86617c12cd679b139662af5a2f743dda24c8adceffa813adb386f13")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(2**20), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


def manifest(folder, source_hash):
    status = read_json(folder / "RUN_STATUS.json")
    require(status["status"] == "COMPLETE", f"Unfinished run {folder.name}")
    declarations = read_json(folder / "ARTIFACT_HASHES.json")
    files = ("RUN_STATUS.json", "PROVENANCE.json", "PARTITION_COVERAGE.csv", "OBSERVATIONS.csv", "SUMMARY.json")
    for name in files:
        require(digest(folder / name) == declarations[name], f"Artifact digest mismatch {folder.name}/{name}")
    provenance = read_json(folder / "PROVENANCE.json")
    require(provenance["source_receipt_sha256"] == source_hash and provenance["config_sha256"] == CONFIG_SHA
            and provenance["calendar_sha256"] == CALENDAR_SHA and not provenance["holdout_open"]
            and not provenance["paper_live"] and provenance["real_accounts"] == 0, "Provenance mismatch")
    summary = read_json(folder / "SUMMARY.json")
    require(set(summary["periods"]) == {"development", "validation"} and summary["month_count"] == 108,
            "Extra or missing research periods/months")
    return {name: declarations[name] for name in files}


def dependencies():
    require(digest(CALENDAR) == CALENDAR_SHA, "Frozen calendar required")
    days = read_json(CALENDAR)["trading_dates"]
    def partitions(folder):
        with (folder / "PARTITION_COVERAGE.csv").open(newline="", encoding="utf8") as source:
            rows = list(csv.DictReader(source))
        result = {r["query_id"]: r for r in rows}
        require(len(result) == len(rows) == 2539, "Full unique partition set required")
        return result
    old, new = partitions(OLD), partitions(NEW)
    anchors = {day[:7]: i for i, day in enumerate(days)}
    expected = {"daily_"+d for d in days} | {"universe_"+days[anchors[m]] for m in MONTHS}
    require(set(old) == set(new) == expected, "Unexpected registered partition")
    require(all(old[k] == new[k] for k in old if old[k]["status"] == "SUCCESS"), "Old success changed")
    added = [new[k] for k in new if old[k]["status"] != "SUCCESS" and new[k]["status"] == "SUCCESS"]
    dates = {r["date"] for r in added if r["kind"] == "daily"}
    snapshots = {r["date"] for r in added if r["kind"] == "universe"}
    evidence = {}
    for m in MONTHS:
        i = anchors[m]
        label_days = days[i+2:i+22] if m not in {"2021-12", "2024-12"} else []
        evidence[m] = dict(f10=bool(dates.intersection(days[i-125:i-20])),
                           amount=bool(dates.intersection(days[i-19:i+1])),
                           anchor=days[i] in dates, membership=days[i] in snapshots,
                           label=bool(dates.intersection(label_days)),
                           recovered_history_dates=sum(d <= days[i] for d in dates))
    return evidence, len(dates), len(snapshots)


def checked_rows(stream):
    last_code, n = None, 0
    for row in csv.DictReader(stream):
        code, month = row["code"], row["month"]
        if code != last_code:
            require(last_code is None or (n == len(MONTHS) and code > last_code), "Missing/misordered code grid")
            last_code, n = code, 0
        require(n < len(MONTHS) and month == MONTHS[n], "Duplicate or missing month")
        n += 1
        yield row
    require(n == len(MONTHS), "Incomplete final code grid")


def number(value):
    if value in ("", None):
        return None
    x = float(value)
    require(math.isfinite(x), "Nonfinite serialized price statistic")
    return x


def key(row):
    return row["code"], row["month"]


def compare(old_rows, new_rows, deps):
    old, new = iter(old_rows), iter(new_rows)
    left, right = next(old, None), next(new, None)
    monthly = {m: Counter() for m in MONTHS}
    violations, examples = Counter(), defaultdict(list)
    transitions = Counter()
    new_codes, lost_codes = set(), set()

    def record(rule, row, old_value=None, new_value=None):
        violations[rule] += 1
        if len(examples[rule]) < 5:
            examples[rule].append(dict(code=row["code"], month=row["month"], old=old_value, new=new_value))

    while left is not None or right is not None:
        if left is not None and (right is None or key(left) < key(right)):
            lost_codes.add(left["code"])
            monthly[left["month"]]["old_only_rows"] += 1
            record("previous_identity_or_row_missing", left)
            left = next(old, None)
            continue
        if right is not None and (left is None or key(right) < key(left)):
            new_codes.add(right["code"])
            counts = monthly[right["month"]]
            counts["new_identity_rows"] += 1
            counts["new_identity_pairs"] += int(right["pair_status"] == "PAIRED")
            right = next(new, None)
            continue
        month = left["month"]
        d, counts = deps[month], monthly[month]
        counts["matched_rows"] += 1
        for col, window in (("f10", "f10"), ("label_return", "label")):
            a, b = number(left[col]), number(right[col])
            if a is not None:
                counts["old_finite_"+col] += 1
                if a == b:
                    counts["unchanged_finite_"+col] += 1
                else:
                    record("old_finite_"+col+"_lost_or_changed", left, a, b)
            elif b is not None:
                counts["newly_observed_"+col] += 1
                if not d[window]:
                    record(col+"_gained_outside_dependency", left, a, b)
        was_pair, now_pair = left["pair_status"] == "PAIRED", right["pair_status"] == "PAIRED"
        counts["old_pairs"] += was_pair
        counts["retained_old_pairs"] += was_pair and now_pair
        counts["new_pairs_existing_identities"] += now_pair and not was_pair
        if was_pair and not now_pair:
            record("old_pair_lost", left, left["pair_status"], right["pair_status"])
        before, after = int(left["historical_rows"]), int(right["historical_rows"])
        change = after - before
        if not 0 <= change <= d["recovered_history_dates"]:
            record("cumulative_history_outside_source_bound", left, before, after)
        crossed = before < 252 <= after
        history_status_changed = left["history_evidence_status"] != right["history_evidence_status"]
        counts["cumulative_history_increased"] += change > 0
        counts["crossed_252_observed_rows"] += crossed
        counts["history_evidence_status_changed"] += history_status_changed
        if left["membership_status"] != right["membership_status"] and not d["membership"]:
            record("membership_changed_with_no_recovered_snapshot", left, left["membership_status"], right["membership_status"])
        if left["eligibility_status"] != right["eligibility_status"]:
            transitions[f'{left["eligibility_status"]} -> {right["eligibility_status"]}'] += 1
            counts["eligibility_changed"] += 1
            local = d["anchor"] or d["f10"] or d["amount"] or d["membership"]
            history = crossed or history_status_changed
            if local:
                counts["eligibility_changed_with_local_source"] += 1
            if history:
                counts["eligibility_changed_with_history_evidence"] += 1
            if history and not local:
                counts["eligibility_changed_with_only_history_evidence"] += 1
            if not (local or history):
                record("eligibility_change_without_source_or_history_evidence", left,
                       left["eligibility_status"], right["eligibility_status"])
        left, right = next(old, None), next(new, None)
    totals = Counter()
    for counts in monthly.values():
        totals.update(counts)
    return dict(status="PASS" if not violations else "FAIL", counts=dict(totals),
                added_identities=sorted(new_codes), missing_old_identities=sorted(lost_codes),
                eligibility_transitions=dict(transitions), violation_counts=dict(violations),
                first_five_examples_per_violation=dict(examples),
                monthly=[dict(month=month, **monthly[month]) for month in MONTHS])


def verify():
    # Confirm both completion markers exist before reading observations from either revision.
    for folder in (OLD, NEW):
        require(read_json(folder / "RUN_STATUS.json")["status"] == "COMPLETE" and
                (folder / "ARTIFACT_HASHES.json").is_file(), "Both completed runs and manifests are required")
    inputs = {f.name: manifest(f, h) for f, h in zip((OLD, NEW), SOURCES)}
    evidence, days, memberships = dependencies()
    with ExitStack() as stack:
        tables = [checked_rows(stack.enter_context((f/"OBSERVATIONS.csv").open(newline="", encoding="utf8")))
                  for f in (OLD, NEW)]
        result = compare(*tables, evidence)
    result.update(old_run=OLD.name, revised_run=NEW.name, input_hashes=inputs, recovered_daily_dates=days,
                  recovered_membership_dates=memberships, extra_intervals=0, market_source_calls=0,
                  scope="Exact float preservation for previously finite values; dependency intersections indicate possible causes, not single-cause attribution. History counts use all observed dates through anchor.")
    return result


def self_check():
    row = dict(code="sh.600001", month="2022-01", f10="0.5", label_return="0.1", pair_status="PAIRED",
               historical_rows="253", history_evidence_status="OBSERVED", eligibility_status="ELIGIBLE", membership_status="MEMBER")
    evidence = {"2022-01": dict(f10=False, amount=False, anchor=False, membership=False, label=False, recovered_history_dates=0)}
    reference = compare([row], [row.copy()], evidence)
    changed = compare([row], [dict(row, f10="0.51", label_return="", pair_status="FEATURE_UNKNOWN")], evidence)
    require(reference["status"] == "PASS" and changed["violation_counts"] ==
            {"old_finite_f10_lost_or_changed": 1, "old_finite_label_return_lost_or_changed": 1, "old_pair_lost": 1},
            "Synthetic drift detection failed")
    return dict(status="PASS_SYNTHETIC_DRIFT_AND_PAIR_LOSS_DETECTION", source_requests=0, real_result_reads=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-check", action="store_true", help="Run an invented counterexample only")
    args = parser.parse_args()
    result = self_check() if args.self_check else verify()
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    raise SystemExit(1 if result["status"] == "FAIL" else 0)
