"""Read-only final M12 continuation output audit; no producer or provider imports.

Run only after RUN_STATUS is COMPLETE. Uses derived CSV/JSON and the frozen
calendar, never source quotes, a provider SDK or additional parameter choices.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import re

import numpy as np
from scipy.stats import spearmanr

ROOT = Path(__file__).resolve().parents[2]
MONTHS = [f"{year}-{month:02d}" for year in range(2016, 2025) for month in range(1, 13)]
CALENDAR_HASH = "d2975e5273586d38907a6cb0784a70d0b92261d57cca54cb9015539809538103"
VERSION = "F10_LOCAL_DEPENDENCIES_V1"
ANALYSIS = "M12_LOCAL_GAPS_V1"
TERMINAL = {"SUCCESS", "FAILED", "RESPONSE_REJECTED", "ISOLATED_EXHAUSTED", "NOT_ATTEMPTED",
            "NOT_ATTEMPTED_BUDGET", "INTERRUPTED", "BUDGET_STOP"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def numeric(value):
    if value is None or str(value).strip().lower() in {"", "nan", "none", "null"}:
        return None
    parsed = float(value)
    require(math.isfinite(parsed), "Nonfinite serialized numeric value")
    return parsed


def same_number(observed, expected, label):
    observed = numeric(observed)
    require((observed is None) == (expected is None), "Null mismatch: " + label)
    if expected is not None:
        require(math.isclose(observed, expected, abs_tol=2e-12, rel_tol=2e-12), "Numeric mismatch: " + label)


def independent_rank(x, y):
    require(len(x) == len(y), "Pair array length mismatch")
    require(all(math.isfinite(v) for v in list(x)+list(y)), "Invalid pair value")
    result = {"n_pairs": len(x), "signal_unique": len(set(x)), "label_unique": len(set(y)),
              "rank_ic": None, "ic_status": "INSUFFICIENT_PAIRS"}
    if len(x) >= 8:
        if len(set(x)) < 2 or len(set(y)) < 2:
            result["ic_status"] = "CONSTANT_SIGNAL_OR_LABEL"
        else:
            result.update(rank_ic=float(spearmanr(x, y).statistic), ic_status="VALID")
    return result


def percentile(sorted_values, probability):
    location = (len(sorted_values)-1)*probability
    low = math.floor(location); high = math.ceil(location)
    return sorted_values[low] + (location-low)*(sorted_values[high]-sorted_values[low])


def independent_interval(values):
    """Fixed original-calendar circular blocks; scalar oracle, no author calls."""
    require(len(values) in {72, 36}, "Original 72/36 monthly grid required")
    finite = [x for x in values if x is not None]
    require(all(math.isfinite(x) for x in finite), "Invalid interval input")
    n = len(values)
    result = dict(n_months=n, n_valid_months=len(finite), n_missing_months=n-len(finite),
        mean=math.fsum(finite)/len(finite) if finite else None, confidence_level=.95,
        ci_low=None, ci_high=None, block_months=6, draws_requested=5000, seed=20261201,
        n_valid_draws=0, n_undefined_draws=0, status="INSUFFICIENT_VALID_MONTHS",
        time_grid="ORIGINAL_CALENDAR_MONTHS_WITH_NAN")
    if len(finite) < 12:
        return result
    generator = np.random.Generator(np.random.PCG64(20261201))
    starts = generator.integers(0, n, size=(5000, math.ceil(n/6)))
    means = []
    for row in starts:
        sampled = [values[(int(begin)+offset) % n] for begin in row for offset in range(6)][:n]
        known = [value for value in sampled if value is not None]
        if known:
            means.append(math.fsum(known)/len(known))
    result.update(n_valid_draws=len(means), n_undefined_draws=5000-len(means))
    if means:
        means.sort()
        result.update(ci_low=percentile(means, .025), ci_high=percentile(means, .975), status="VALID")
    else:
        result["status"] = "NO_DEFINED_RESAMPLE_MEANS"
    return result


def read_json(path):
    return json.loads(Path(path).read_bytes())


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for part in iter(lambda: stream.read(1024*1024), b""):
            digest.update(part)
    return digest.hexdigest()


def verify(results, calendar=None):
    results = Path(results)
    calendar = Path(calendar) if calendar else ROOT / "tests/fixtures/m5_verified_calendar_2015_2024.json"
    require(file_hash(calendar) == CALENDAR_HASH, "Frozen calendar hash mismatch")
    days = read_json(calendar)["trading_dates"]
    require(len(days) == 2431 and days == sorted(set(days)), "Frozen daily denominator changed")
    anchors = {d[:7]: i for i,d in enumerate(days)}
    summary = read_json(results / "SUMMARY.json")
    run = read_json(results / "RUN_STATUS.json")
    provenance = read_json(results / "PROVENANCE.json")
    audit = read_json(results / "DATA_AUDIT.json")
    require(run["status"] == "COMPLETE", "Never review an unfinished analysis")
    require(summary["analysis_id"] == ANALYSIS and summary["eligibility_version"] == VERSION, "Wrong analysis/version")
    require(summary["purpose"] == "PRICE_SIGNAL_RESEARCH_NOT_ACCOUNT_PERFORMANCE", "Account claim in price study")
    require(summary["real_accounts"] == run["real_accounts"] == provenance["real_accounts"] == 0, "Accounts were opened")
    require(provenance["holdout_open"] is False and provenance["paper_live"] is False, "Closed boundary changed")
    require(summary["independent_exchange_pit_certification"] is False, "Unproved exchange certification")
    require(provenance["calendar_sha256"] == CALENDAR_HASH, "Result calendar changed")
    files = ["OBSERVATIONS.csv", "MONTHLY_IC.csv", "PARTITION_COVERAGE.csv", "SUMMARY.json",
             "RUN_STATUS.json", "PROVENANCE.json", "DATA_AUDIT.json"]
    declared = read_json(results / "ARTIFACT_HASHES.json")
    hashes = {name: file_hash(results/name) for name in files}
    require(all(declared.get(name) == value for name,value in hashes.items()), "Final artifact hash mismatch")
    expected = {"daily_"+day: ("daily", day) for day in days}
    expected.update({"universe_"+days[anchors[m]]: ("universe", days[anchors[m]]) for m in MONTHS})
    coverage = {}
    with (results / "PARTITION_COVERAGE.csv").open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            key = row["query_id"]
            require(key not in coverage and key in expected, "Duplicated/unregistered partition")
            require((row["kind"], row["date"]) == expected[key] and row["status"] in TERMINAL, "Nonterminal/wrong partition")
            if row["status"] != "SUCCESS":
                require(numeric(row["row_count"]) is None, "Missing partition falsely has known row count")
            coverage[key] = row["status"]
    require(set(coverage) == set(expected) and len(coverage) == 2539, "Full terminal denominator missing")
    require(coverage["daily_2017-01-26"] == "ISOLATED_EXHAUSTED", "Exhausted date was changed")
    counts = dict(Counter(coverage.values()))
    require(counts == audit["partition_status_counts"] == summary["partition_status_counts"], "Partition count mismatch")
    slots = {m: dict(x=[], y=[], counts=Counter()) for m in MONTHS}
    masks = {}; observations = 0
    with (results / "OBSERVATIONS.csv").open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            month, code = row["month"], row["code"]
            require(month in slots, "Observation outside 108-month grid")
            bit = 1 << MONTHS.index(month)
            require(not (masks.get(code, 0) & bit), "Duplicate code/month")
            masks[code] = masks.get(code, 0) | bit
            require(row["eligibility_version"] == VERSION, "Mixed eligibility versions")
            require(row["period"] == ("development" if month <= "2021-12" else "validation"), "Wrong period")
            i = anchors[month]
            require(row["anchor_date"] == days[i], "Wrong economic anchor")
            for name, offset in [("release_date",1), ("label_open_date",2), ("label_close_date",21)]:
                require(row[name] == (days[i+offset] if i+offset < len(days) else ""), "Wrong clock: "+name)
            paired = row["eligibility_status"] == "ELIGIBLE" and row["label_status"] == "VALID"
            require(paired == (row["pair_status"] == "PAIRED"), "Pair flag mismatch")
            if paired:
                require(row["membership_status"] == "MEMBER" and row["identity_status"] == "KNOWN_IDENTITY", "Unknown identity/member paired")
                require(re.fullmatch(r"(?:sh\.60\d{4}|sz\.(?:000|001|002|003|300|301)\d{3})", code), "Unlicensed board paired")
                x, y = numeric(row["f10"]), numeric(row["label_return"])
                require(x is not None and y is not None, "Missing pair value")
                slots[month]["x"].append(x); slots[month]["y"].append(y)
            if month == "2021-12": require(row["label_status"] == "PURGED_CROSS_PERIOD", "Development boundary unpurged")
            if month == "2024-12": require(row["label_status"] == "CENSORED_HOLDOUT", "Holdout boundary uncensored")
            if coverage["universe_"+days[i]] != "SUCCESS":
                require(row["membership_status"] == "UNKNOWN_MEMBERSHIP" and not paired, "Missing membership is being imputed")
            for field in ["eligibility_status", "membership_status", "identity_status", "label_status"]:
                slots[month]["counts"][(field,row[field])] += 1
            observations += 1
    require(set(masks) == set(summary["instruments"]), "Historical candidate set differs from output grid")
    require(all(mask == (1<<108)-1 for mask in masks.values()), "A security lost monthly grid rows")
    require(observations == len(masks)*108 == summary["observation_count"] == run["observation_count"], "Observation count mismatch")
    require(summary["month_count"] == run["month_count"] == 108, "Month count changed")
    with (results/"MONTHLY_IC.csv").open(newline="", encoding="utf-8") as stream:
        monthly = list(csv.DictReader(stream))
    require([r["month"] for r in monthly] == MONTHS, "Month grid was reordered, compressed or extended")
    correlations=[]; max_error=0.
    count_fields={"n_eligible":("eligibility_status","ELIGIBLE"), "n_unknown":("eligibility_status","UNKNOWN"),
        "n_ineligible":("eligibility_status","INELIGIBLE"), "n_not_historical_member":("eligibility_status","NOT_HISTORICAL_MEMBER"),
        "n_identity_unknown":("identity_status","UNKNOWN_IDENTITY"), "n_membership_unknown":("membership_status","UNKNOWN_MEMBERSHIP"),
        "n_observed_member_rows":("membership_status","MEMBER"), "n_labels_valid":("label_status","VALID")}
    for row in monthly:
        month=row["month"]; slot=slots[month]; expected_rank=independent_rank(slot["x"],slot["y"])
        for field in ["n_pairs","signal_unique","label_unique"]:
            require(int(row[field]) == expected_rank[field], "Pair/tie count mismatch: "+month+field)
        require(row["ic_status"] == expected_rank["ic_status"], "IC status mismatch")
        same_number(row["rank_ic"],expected_rank["rank_ic"],month+" rank IC")
        if expected_rank["rank_ic"] is not None: max_error=max(max_error,abs(float(row["rank_ic"])-expected_rank["rank_ic"]))
        for field, key in count_fields.items(): require(int(row[field]) == slot["counts"][key], "Monthly count mismatch: "+field)
        require(int(row["n_sample"]) == len(masks), "Monthly candidate count changed")
        members=numeric(row["n_historical_members"])
        if coverage["universe_"+days[anchors[month]]] == "SUCCESS":
            require(members == slot["counts"][("membership_status","MEMBER")], "Known membership denominator mismatch")
        else: require(members is None, "Unknown membership denominator relabelled known")
        correlations.append(expected_rank["rank_ic"])
    intervals={}
    for period, values in [("development",correlations[:72]),("validation",correlations[72:])]:
        expected_interval=independent_interval(values); actual=summary["periods"][period]["bootstrap"]
        for field,value in expected_interval.items():
            if field in {"mean","ci_low","ci_high","confidence_level"}: same_number(actual[field],value,period+" "+field)
            else: require(actual[field] == value, "Interval setting/count mismatch: "+period+" "+field)
        intervals[period]=expected_interval
    total_pairs=sum(len(s["x"]) for s in slots.values())
    require(run["total_eligible_pairs"] == total_pairs, "Total pair count mismatch")
    require(run["actual_price_research_runs"] == (1 if total_pairs else 0), "Research run count mismatch")
    return dict(status="PASS_INDEPENDENT_FINAL_OUTPUT_CHECK", analysis_id=ANALYSIS,
        observations=observations, instruments=len(masks), months=108, registered_partitions=2539,
        partition_status_counts=counts, total_pairs=total_pairs, max_spearman_absolute_error=max_error,
        independent_intervals=intervals, artifact_hashes=hashes, real_accounts=0, source_requests=0,
        scope="Derived-output arithmetic/integrity; not independent raw-source or exchange-census certification")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results",required=True); parser.add_argument("--calendar")
    args=parser.parse_args()
    print(json.dumps(verify(args.results,args.calendar),ensure_ascii=False,indent=2,allow_nan=False))


if __name__ == "__main__":
    main()
