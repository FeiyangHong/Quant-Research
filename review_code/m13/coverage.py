"""Describe published M13 coverage; no signals, new intervals or account runs."""
import argparse
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def describe(results):
    monthly = pd.read_csv(results / "MONTHLY_IC.csv")
    groups = pd.read_csv(results / "GROUP_COVERAGE.csv")
    good = set(monthly.loc[monthly.rank_ic.notna(), "month"])
    counts = [c for c in groups if c.startswith("n_")]
    rows = []
    for scope, table in (("ALL_SCHEDULED_MONTHS", groups),
                         ("VALID_IC_MONTHS", groups.loc[groups.month.isin(good)])):
        for (period, group), frame in table.groupby(["period", "group"]):
            row = dict(scope=scope, period=period, group=group, n_months=len(frame))
            row.update({field: int(frame[field].sum()) for field in counts})
            row["share_missing"] = row["n_missing"] / row["n_selected"] if row["n_selected"] else None
            rows.append(row)
    pd.DataFrame(rows).to_csv(results / "PERIOD_COVERAGE.csv", index=False)

    days = json.loads((ROOT / "tests/fixtures/m5_verified_calendar_2015_2024.json").read_text())["trading_dates"]
    ends = {d[:7]: i for i, d in enumerate(days)}
    partitions = pd.read_csv(ROOT / "reports/m12_gap_repair/PARTITION_COVERAGE.csv")
    missing = set(partitions.loc[partitions.kind.eq("daily") & partitions.status.ne("SUCCESS"), "date"])
    rows = []
    for r in monthly.itertuples(index=False):
        i = ends[r.month]
        boundary = i + 21 >= len(days) or (r.period == "development" and days[i + 21] > "2021-12-31")
        dependencies = {"price61": days[i-60:i+1], "trade60": days[i-59:i+1], "amount20": days[i-19:i+1],
                        "label20": [] if boundary else days[i+2:i+22]}
        row = dict(month=r.month, period=r.period, n_eligible=r.n_eligible, n_pairs=r.n_pairs,
                   ic_status=r.ic_status, label_censored=boundary)
        for name, window in dependencies.items():
            gaps = [day for day in window if day in missing]
            row[name + "_missing_source_days"] = len(gaps)
            row[name + "_missing_dates"] = "|".join(gaps)
        if boundary:
            row["evaluation_reason"] = "PERIOD_BOUNDARY_CENSORING"
        elif r.ic_status == "VALID":
            row["evaluation_reason"] = "VALID_WITH_SECURITY_SPECIFIC_LABEL_GAPS_SEPARATELY_REPORTED"
        elif row["price61_missing_source_days"] or row["trade60_missing_source_days"] or row["amount20_missing_source_days"]:
            row["evaluation_reason"] = "UNKNOWN_DECISION_INPUTS_FROM_MISSING_DAILY_PARTITIONS"
        elif row["label20_missing_source_days"]:
            row["evaluation_reason"] = "UNKNOWN_FORWARD_LABELS_FROM_MISSING_DAILY_PARTITIONS"
        else:
            row["evaluation_reason"] = "SEE_MONTHLY_AND_PRIVATE_SECURITY_STATUS"
        rows.append(row)
    pd.DataFrame(rows).to_csv(results / "MONTH_DEPENDENCIES.csv", index=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=ROOT / "reports/m13_lowvol")
    describe(parser.parse_args().results)
