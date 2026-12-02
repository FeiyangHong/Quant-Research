"""Publish derived M14 tables only; source and individual quote fields stay private."""
import hashlib
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def save(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_bytes() != content:
        raise ValueError("Refusing to replace an existing different artifact: " + str(path))
    path.write_bytes(content)


def main():
    source = ROOT / "runs/m14_feasibility_v1"
    target = ROOT / "reports/m14_targets"
    account = ROOT / "reports/m14_accounts"
    for name in ("MONTHLY_TARGETS.csv", "MONTHLY_LABEL_COVERAGE.csv", "STATIC_PROVENANCE.json"):
        save(target / name, (source / "targets" / name).read_bytes())
    for name in ("OPENING_INTENTS_PUBLIC.csv", "BLOCKERS.csv", "CHECKPOINT_TARGETS.csv",
                 "POTENTIAL_EXITS.csv", "CASH_PREFIX.csv", "ACCOUNT_STATUS.csv", "SUMMARY.json", "PROVENANCE.json"):
        save(account / name, (source / "accounts_v2" / name).read_bytes())
    seats = pd.read_csv(source / "targets/RAW_TARGETS.csv")
    fields = ["month", "arm", "anchor_date", "release_date", "earliest_trade_date", "code", "priority_rank", "anchor_status"]
    save(target / "TARGET_SEATS_PUBLIC.csv", seats[fields].to_csv(index=False, lineterminator="\n").encode())
    rows = pd.read_csv(target / "MONTHLY_TARGETS.csv")
    summaries = []
    for scope, frame in (("all", rows), ("development", rows[rows.period.eq("development")]),
                         ("observed_validation", rows[rows.period.eq("validation")]),
                         ("fixed_2022_2023", rows[rows.month.between("2022-01", "2023-12")])):
        # Period labels are explicitly checked below, rather than silently accepting an empty group.
        if frame.empty:
            raise ValueError("Unexpected empty period: " + scope)
        for arm in ("LOW", "FULL"):
            frame_arm = frame[frame.arm.eq(arm)]
            known = frame_arm[frame_arm.anchor_status.eq("KNOWN_FROZEN_M13_GROUPS")]
            record = dict(scope=scope, arm=arm, planned_months=len(frame_arm), known_target_months=len(known),
                          unknown_target_months=len(frame_arm)-len(known))
            for field in ("affordable_seats", "cash_after_reservation_cny", "estimated_commission_cny",
                          "mother_mean_full_pool_vol_percentile", "basket_mean_full_pool_vol_percentile",
                          "funded_mean_full_pool_vol_percentile", "one_way_raw_target_turnover",
                          "observed_cross_arm_overlap", "max_stock_weight_initial_cash", "stock_notional_hhi"):
                vals = known[field].dropna()
                record[field] = dict(n=len(vals), mean=float(vals.mean()) if len(vals) else None,
                                     median=float(vals.median()) if len(vals) else None,
                                     min=float(vals.min()) if len(vals) else None, max=float(vals.max()) if len(vals) else None)
            summaries.append(record)
    save(target / "DESCRIPTIVE_SUMMARY.json", (json.dumps(dict(
        purpose="STATIC_D_CLOSE_CASH_AFFORDABILITY_NOT_CONTINUOUS_PERFORMANCE",
        industry_constraint_applied=False, actual_fills=0, summaries=summaries,
        source_sha256=hashlib.sha256((target / "MONTHLY_TARGETS.csv").read_bytes()).hexdigest()
    ), indent=2, allow_nan=False)+"\n").encode())
    print("M14 derived public tables packaged; no raw quote fields copied")


if __name__ == "__main__":
    main()
