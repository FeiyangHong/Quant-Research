"""Public aggregate integrity/arithmetic only; cannot certify private source rows."""
import argparse
import json
import statistics
from pathlib import Path

from verify_results import MONTHS, file_hash, independent_interval, numeric, read_json, read_table, require, same_number


def check(results):
    hashes = read_json(results / "LOCAL_ARTIFACT_HASHES.json")
    for name in ("MONTHLY_IC.csv", "GROUP_COVERAGE.csv", "YEARLY_COVERAGE.csv", "SUMMARY.json", "PROVENANCE.json"):
        require(file_hash(results / name) == hashes[name], "Published artifact bytes: " + name)
    monthly = read_table(results / "MONTHLY_IC.csv")
    require([r["month"] for r in monthly] == MONTHS, "Original 108-month axis")
    summary = read_json(results / "SUMMARY.json")
    groups = {(r["month"], r["group"]): r for r in read_table(results / "GROUP_COVERAGE.csv")}
    require(len(groups) == 216, "Both frozen groups each month")
    for row in monthly:
        for group, mean in (("low", "low_mean"), ("full", "full_mean")):
            g = groups[row["month"], group]
            require(int(g["n_selected"]) == int(g["n_valid"]) + int(g["n_missing"]), "Missing labels retained")
            same_number(row[mean], numeric(g["mean_label"]), "Group mean binding")
    intervals = {}
    for period, rows in (("development", monthly[:72]), ("validation", monthly[72:])):
        interval = independent_interval([numeric(r["rank_ic"]) for r in rows])
        actual = summary["periods"][period]
        for key, value in interval.items():
            if isinstance(value, (int, float)) or value is None:
                same_number(actual["bootstrap"][key], value, period + " " + key)
            else:
                require(actual["bootstrap"][key] == value, period + " " + key)
        valid = [r for r in rows if numeric(r["rank_ic"]) is not None
                 and numeric(r["low_mean"]) is not None and numeric(r["full_mean"]) is not None]
        require(len(valid) == actual["n_long_months"], "Descriptive common months")
        for field in ("low_mean", "full_mean", "low_minus_full"):
            target = field if field.endswith("mean") else field + "_mean"
            expected = statistics.fmean(float(r[field]) for r in valid) if valid else None
            same_number(actual[target], expected, "Descriptive " + field)
        intervals[period] = interval
    return dict(status="PASS_PUBLIC_AGGREGATE_ARITHMETIC", independent_intervals=intervals,
                private_source_validation=False, new_market_requests=0, real_accounts=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    print(json.dumps(check(parser.parse_args().results), indent=2, allow_nan=False))
