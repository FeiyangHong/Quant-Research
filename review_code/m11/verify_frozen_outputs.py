"""Read-only independent M11 output verification; no SDK, raw data or bootstrap.

Run with the locked environment, e.g.:
  python review_code/m11/verify_frozen_outputs.py --results reports/m11_price_volume
The JSON is written to stdout only. Spearman uses SciPy, not the production
implementation, and CSV floating values are parsed with round-trip precision.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import scipy
from scipy.stats import spearmanr


ROOT = Path(__file__).resolve().parents[2]
TOLERANCE = 1e-12


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def verify(results, config_path):
    results, config_path = Path(results), Path(config_path)
    config = read_json(config_path)
    summary = read_json(results / "SUMMARY.json")
    audit = read_json(results / "DATA_AUDIT.json")
    provenance = read_json(results / "PROVENANCE.json")
    frozen_hashes = read_json(results / "ARTIFACT_HASHES.json")
    for name, expected_hash in frozen_hashes.items():
        assert Path(name).name == name, "Artifact manifest must use local file names"
        assert sha(results / name) == expected_hash, ("Artifact bytes changed", name)
    assert sha(config_path) == provenance["config_sha256"], "Configuration hash changed"
    for name, expected_hash in provenance["code_hashes"].items():
        assert sha(ROOT / name) == expected_hash, ("Production code hash changed", name)
    calendar_path = ROOT / "tests/fixtures/m5_verified_calendar_2015_2024.json"
    assert sha(calendar_path) == provenance["calendar_sha256"]
    calendar = read_json(calendar_path)["trading_dates"]
    calendar = [day for day in calendar if config["start"] <= day <= config["end"]]
    positions = {day: i for i, day in enumerate(calendar)}
    month_end = {day[:7]: day for day in calendar}
    source_hash = hashlib.sha256(json.dumps(audit["source_manifest"], sort_keys=True).encode()).hexdigest()
    assert source_hash == provenance["data_version_sha256"]
    assert audit["source_receipt_sha256"] == provenance["source_receipt_sha256"]

    obs = pd.read_csv(results / "OBSERVATIONS.csv", float_precision="round_trip")
    monthly = pd.read_csv(results / "MONTHLY_IC.csv", float_precision="round_trip")
    expected_months = [str(month) for month in pd.period_range("2016-01", "2024-12", freq="M")]
    assert len(config["instruments"]) == 20
    assert len(obs) == 2160 and len(monthly) == 108
    assert not obs.duplicated(["code", "month"]).any()
    assert monthly["month"].tolist() == expected_months
    assert set(obs["code"]) == set(config["instruments"])
    assert summary["instruments"] == config["instruments"]
    expected_pairs = obs["eligibility_status"].eq("ELIGIBLE") & obs["label_status"].eq("VALID")
    assert expected_pairs.equals(obs["pair_status"].eq("PAIRED"))
    assert np.isfinite(obs.loc[expected_pairs, ["f10", "label_return"]].to_numpy()).all()

    independent_months, maximum_ic_difference = [], 0.0
    for month in expected_months:
        group = obs.loc[obs["month"] == month]
        saved = monthly.loc[monthly["month"] == month].iloc[0]
        assert len(group) == 20 and set(group["code"]) == set(config["instruments"])
        assert group["anchor_date"].eq(month_end[month]).all()
        assert int(saved["n_sample"]) == 20
        for value, column in (("ELIGIBLE", "n_eligible"), ("UNKNOWN", "n_unknown"), ("INELIGIBLE", "n_ineligible")):
            assert int(saved[column]) == int(group["eligibility_status"].eq(value).sum())
        pairs = group.loc[group["pair_status"] == "PAIRED"]
        assert int(saved["n_pairs"]) == len(pairs)
        valid = (len(pairs) >= config["minimum_cross_section"]
                 and pairs["f10"].nunique() >= 2 and pairs["label_return"].nunique() >= 2)
        value = float(spearmanr(pairs["f10"], pairs["label_return"]).statistic) if valid else None
        if value is None:
            assert pd.isna(saved["rank_ic"]), (month, "Unexpected monthly IC")
        else:
            difference = abs(value - float(saved["rank_ic"]))
            assert difference <= TOLERANCE, (month, difference)
            maximum_ic_difference = max(maximum_ic_difference, difference)
        independent_months.append({"month": month, "period": saved["period"], "n_pairs": len(pairs), "rank_ic": value})

    clock_rows = 0
    for row in obs.itertuples(index=False):
        anchor = positions[row.anchor_date]
        for offset, field in ((1, "release_date"), (2, "label_open_date"), (21, "label_close_date")):
            expected = calendar[anchor + offset] if anchor + offset < len(calendar) else None
            actual = getattr(row, field)
            assert (pd.isna(actual) if expected is None else actual == expected), (row.code, row.month, field)
        if not pd.isna(row.label_return):
            assert row.label_status == "VALID"
            assert row.label_close_date <= config[row.period][1] <= "2024-12-31"
        clock_rows += 1

    missing_codes = sorted({gap["code"] for gap in audit["data_gaps"] if gap["field"] in {"raw", "adjusted"}})
    source_unknown = obs.loc[obs["code"].isin(missing_codes)]
    assert len(source_unknown) == 108 * len(missing_codes)
    assert source_unknown["eligibility_status"].eq("UNKNOWN").all()
    assert source_unknown["label_status"].eq("UNKNOWN_SOURCE_QUERY").all()
    assert source_unknown["label_return"].isna().all()
    assert not source_unknown["pair_status"].eq("PAIRED").any()
    assert source_unknown["known_exclusion_reasons"].map(
        lambda text: "INSUFFICIENT_OBSERVED_HISTORY" not in json.loads(text)).all()

    boundaries = {}
    for month, expected in (("2021-12", "PURGED_CROSS_PERIOD"), ("2024-12", "CENSORED_HOLDOUT")):
        rows = obs.loc[obs["month"] == month]
        assert rows["label_return"].isna().all()
        assert not rows["pair_status"].eq("PAIRED").any()
        assert rows.loc[~rows["code"].isin(missing_codes), "label_status"].eq(expected).all()
        boundaries[month] = {str(key): int(value) for key, value in rows["label_status"].value_counts().items()}

    exit_coverage = next(row for row in audit["coverage"] if row["code"] == "sh.600393")
    exit_rows = obs.loc[obs["code"] == "sh.600393"]
    after_last = exit_rows.loc[exit_rows["anchor_date"] > exit_coverage["last_quote"]]
    assert len(exit_rows) == 108 and len(after_last) > 0
    assert after_last["eligibility_status"].eq("UNKNOWN").all()
    assert after_last["label_return"].isna().all()
    assert not after_last["pair_status"].eq("PAIRED").any()

    periods = {}
    for period, count in (("development", 72), ("validation", 36)):
        rows = [row for row in independent_months if row["period"] == period]
        values = [row["rank_ic"] for row in rows if row["rank_ic"] is not None]
        assert len(rows) == count
        saved = summary["periods"][period]
        mean = sum(values) / len(values) if values else None
        assert saved["bootstrap"]["n_months"] == count
        assert saved["bootstrap"]["n_valid_months"] == len(values)
        if mean is not None:
            assert abs(mean - saved["bootstrap"]["mean"]) <= TOLERANCE
            assert abs(sum(value > 0 for value in values) / len(values) - saved["positive_ic_fraction"]) <= TOLERANCE
        periods[period] = {"calendar_months": count, "valid_months": len(values),
            "independent_mean_rank_ic": mean, "reported_mean_rank_ic": saved["bootstrap"]["mean"],
            "minimum_pairs_valid_month": min(row["n_pairs"] for row in rows if row["rank_ic"] is not None),
            "maximum_pairs_valid_month": max(row["n_pairs"] for row in rows if row["rank_ic"] is not None),
            "existing_ci_read_not_recomputed": [saved["bootstrap"]["ci_low"], saved["bootstrap"]["ci_high"]],
            "reported_conclusion": saved["conclusion"]}

    assert provenance["real_accounts"] == 0 and provenance["holdout_open"] is False
    assert summary["purpose"] == "PRICE_SIGNAL_RESEARCH_NOT_ACCOUNT_PERFORMANCE"
    assert summary["study_status"] == "PARTIAL_SOURCE_CONDITIONAL_OBSERVED_SAMPLE"
    assert summary["whole_cohort_confirmation"] is False
    return {"status": "PASS_FROZEN_OUTPUT_CONSISTENCY_ONLY", "reviewer": "non-author AI; not human acceptance",
        "code_commit_from_provenance": provenance["code_commit"], "production_code_hashes": provenance["code_hashes"],
        "config_sha256": provenance["config_sha256"], "data_version_sha256": provenance["data_version_sha256"],
        "artifact_hashes_verified": frozen_hashes, "observation_rows": len(obs), "months": len(monthly),
        "fixed_instruments": 20, "clock_rows_checked": clock_rows,
        "monthly_spearman": {"implementation": "scipy.stats.spearmanr", "scipy_version": scipy.__version__,
            "csv_float_precision": "round_trip", "absolute_tolerance": TOLERANCE,
            "months_checked": len(independent_months), "maximum_absolute_difference": maximum_ic_difference},
        "periods": periods, "source_unknown_codes": missing_codes, "source_unknown_rows": len(source_unknown),
        "boundary_statuses": boundaries,
        "exit_censoring": {"code": "sh.600393", "retained_months": len(exit_rows),
            "last_quote_as_reported": exit_coverage["last_quote"], "anchors_after_last_quote": len(after_last),
            "post_last_quote_labels_all_null": True, "official_delisting_date_or_recovery_independently_verified": False},
        "reported_source_status_counts": dict(Counter(row["status"] for row in audit["source_manifest"])),
        "reported_source_usage": audit["source_used"], "source_audit_not_raw_refetch": True,
        "new_provider_calls": 0, "new_sdk_authentication": 0, "raw_source_files_read": 0,
        "bootstrap_recomputed": False, "additional_significance_tests": 0, "strategy_accounts_run": 0,
        "limitations": ["Checks published derived records against each other and frozen code/configuration; no independent raw vendor refetch.",
            "Missing-source and exit outcomes are unknown, not zero; IC is conditional on observable pairs.",
            "This is price-signal evidence, not transaction-cost-adjusted return or full-cohort confirmation."]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/m11_price_volume.json")
    args = parser.parse_args()
    print(json.dumps(verify(args.results, args.config), ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
