"""Construct the M14 raw targets, static funding illustrations and retrospective label counts."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from quant_research.lowvol_feasibility import (
    ARMS, GAP_FIELDS, KNOWN, SLOTS, STARTING_CASH, anchor_status, change_from_previous,
    exposures, raw_baskets, static_lot, static_summary,
)
from quant_research.market_price_volume import MONTHS


CONFIG_SHA = "c9fcc596a52bdd6c3edd394b743f63e4b88946ede67dbb1259817fd4ae4e414c"
INPUT_HASHES = {
    "observations": "b64abc34bb39d53c8241c8300c52919aa630dd7604269c3696fe441afd1e9b36",
    "quotes": "25efc39f68c80f141919b246f52f4e0d3f61cab0e42992aa5f58f294d4f5a0a6",
    "calendar": "d2975e5273586d38907a6cb0784a70d0b92261d57cca54cb9015539809538103",
    "coverage": "d5aa4090c7716c99bc9f82d56b8aa22f2d5260ed2060090f954180260b29a32d",
    "dependencies": "1231189c062894478dfa9acf60a8ea5637ccac8a1125d5308299f73735b82eea",
}
COLUMNS = ["month", "period", "anchor_date", "code", "membership_status", "lowvol_status",
           "in_full_pool", "in_low_group", "volatility60", "median_amount20"]


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(path, expected):
    if sha(path) != expected:
        raise ValueError(f"Frozen SHA-256 mismatch: {path}")


def read_closes(db, codes, day):
    """Bound all reads to the current anchor; quotes has a (code,date) primary key."""
    result = {}
    for i in range(0, len(codes), 500):
        chunk = codes[i:i+500]
        binds = ",".join("?" for _ in chunk)
        sql = f"SELECT code, close, adjustflag FROM quotes WHERE code IN ({binds}) AND date=?"
        for code, close, flag in db.execute(sql, (*chunk, day)):
            if flag != 3:
                raise ValueError("Expected unadjusted D-day price")
            if close is not None and np.isfinite(close) and close > 0:
                result[code] = close
    return result


def target_tables(grid, deps, coverage, dates, db):
    ends = {d[:7]: i for i, d in enumerate(dates)}
    previous = dict.fromkeys(ARMS)
    raw_rows, lot_rows, months = [], [], []
    for month, anchor in grid.groupby("month", sort=True):
        index = ends[month]
        day = dates[index]
        period = "development" if month < "2022" else "validation"
        if not (anchor.anchor_date.eq(day).all() and anchor.period.eq(period).all()):
            raise ValueError("Historical period or month-end mismatch")
        common = dict(month=month, period=period, anchor_date=day,
                      release_date=dates[index+1] if index+1 < len(dates) else None,
                      earliest_trade_date=dates[index+2] if index+2 < len(dates) else None)
        # Membership and hash priority are finalized before accessing the price database.
        baskets = raw_baskets(anchor)
        deps_row = deps.loc[month]
        state = anchor_status(deps_row, anchor.membership_status)
        full = anchor.loc[anchor.in_full_pool].copy().set_index("code")
        low = full.in_low_group
        if not low.sum() == ((len(full)+4)//5 if len(full) >= 8 else 0):
            raise ValueError("Frozen group count contradicts M13 quintile definition")
        full["vol_percentile"] = full.volatility60.rank(method="average", pct=True)
        prices = read_closes(db, full.index.tolist(), day)
        full["reference_close"] = full.index.map(prices)
        overlap = len(set(baskets["LOW"].code) & set(baskets["FULL"].code))
        unknown_eligibility = int(anchor.lowvol_status.eq("UNKNOWN").sum())
        for arm, basket in baskets.items():
            names = set(basket.code)
            mother = full if arm == "FULL" else full.loc[low]
            if len(mother) != int(coverage.loc[(month, arm.lower()), "n_selected"]):
                raise ValueError("M13 published coverage count mismatch")
            keys = dict(common, arm=arm, anchor_status=state)
            lots = []
            notionals = {}
            for rank, item in enumerate(basket.itertuples(index=False), 1):
                row = mother.loc[item.code]
                key = dict(keys, priority_rank=rank, code=item.code)
                raw_rows.append(dict(key, priority_hash=item.priority_hash, raw_target_weight=1/SLOTS,
                                     raw_target_cny=STARTING_CASH/SLOTS, volatility60=row.volatility60,
                                     full_pool_vol_percentile=row.vol_percentile,
                                     median_amount20_cny=row.median_amount20))
                lot = static_lot(prices.get(item.code), day)
                # At least ten of 20 nonnegative observations are >= their median.
                # Thus 1% of their mean is >= 0.5% of their median, without look-ahead.
                adv_floor = row.median_amount20 * 0.5 * 0.01
                if adv_floor < STARTING_CASH/SLOTS:
                    raise ValueError("Frozen minimum ADV bound does not cover a full raw slot")
                lots.append(lot)
                notionals[item.code] = lot["funded_notional_cny"]
                lot_rows.append(dict(key, adv20_one_pct_lower_bound_cny=adv_floor, **lot))
            comparable = names if state == KNOWN else None
            months.append(dict(keys, full_pool_n=len(full), low_group_n=int(low.sum()),
                               mother_n_observed=len(mother), raw_selected_n=len(basket),
                               observed_cross_arm_overlap=overlap, unknown_eligibility_n=unknown_eligibility,
                               n_unknown_membership=int(anchor.membership_status.eq("UNKNOWN_MEMBERSHIP").sum()),
                               mother_equal_cny_observed=STARTING_CASH/len(mother) if len(mother) else None,
                               raw_slot_budget_cny=STARTING_CASH/SLOTS, unfilled_slots=SLOTS-len(names) if state == KNOWN else None,
                               industry_coverage_stage1_n=0, industry_status="NOT_JOINED_STATIC_ONLY",
                               **{f: int(deps_row[f]) for f in GAP_FIELDS}, **exposures(mother, names, notionals),
                               **change_from_previous(previous[arm], comparable),
                               **static_summary(lots, state, len(basket), day)))
            previous[arm] = comparable
    return pd.DataFrame(raw_rows), pd.DataFrame(lot_rows), pd.DataFrame(months)


def label_coverage(observations, raw, monthly):
    """Independent retrospective audit on *already frozen* targets. No forward prices or returns loaded."""
    states = pd.read_csv(observations, usecols=["month", "code", "label_status"])
    keyed = raw[["month", "arm", "code"]].merge(states, on=["month", "code"], how="left", validate="many_to_one")
    if keyed.label_status.isna().any():
        raise ValueError("Missing M13 label status row")
    keys = ["month", "arm"]
    counts = keyed.groupby(keys + ["label_status"]).size().unstack(fill_value=0)
    counts = counts.rename(columns=lambda s: "n_label_" + s.lower())
    result = monthly[keys + ["anchor_status", "raw_selected_n"]].set_index(keys).join(counts).fillna(0)
    result[counts.columns] = result[counts.columns].astype(int)
    result["n_missing_labels_observed_targets"] = result.raw_selected_n - result.get("n_label_valid", 0)
    return result.reset_index()


def write_json(path, data):
    path.write_bytes((json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"))


def run(config, observations, quotes, output):
    start = datetime.now(timezone.utc)
    if output.exists():
        raise FileExistsError(output)
    verify(config, CONFIG_SHA)
    public = ROOT / "reports/m13_lowvol"
    paths = dict(observations=observations, quotes=quotes,
                 calendar=ROOT / "tests/fixtures/m5_verified_calendar_2015_2024.json",
                 coverage=public / "GROUP_COVERAGE.csv", dependencies=public / "MONTH_DEPENDENCIES.csv")
    for name, path in paths.items():
        verify(path, INPUT_HASHES[name])
    code_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    print("Verified M14 registration, M13 observations/coverage, M12 SQLite and calendar.", file=sys.stderr, flush=True)
    if any(Path(str(quotes)+suffix).exists() for suffix in ("-wal", "-journal")):
        raise ValueError("Require checkpointed, standalone frozen database")
    dates = json.loads(paths["calendar"].read_text())["trading_dates"]
    if not (dates == sorted(set(dates)) and dates[-1] <= "2024-12-31"):
        raise ValueError("Invalid calendar")
    grid = pd.read_csv(observations, usecols=COLUMNS, float_precision="round_trip")
    if (len(grid) != 4745*108 or grid.code.nunique() != 4745 or sorted(grid.month.unique()) != list(MONTHS)
            or grid.duplicated(["code", "month"]).any()):
        raise ValueError("Expected exactly 4745 x 108 identity-month observations")
    deps = pd.read_csv(paths["dependencies"], usecols=["month", *GAP_FIELDS]).set_index("month")
    coverage = pd.read_csv(paths["coverage"], usecols=["month", "group", "n_selected"]).set_index(["month", "group"])
    with closing(sqlite3.connect(quotes.resolve().as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
        raw, lots, monthly = target_tables(grid, deps, coverage, dates, db)
    output.mkdir(parents=True, exist_ok=False)
    try:
        tables = {"RAW_TARGETS.csv": raw, "PRIVATE_STATIC_LOTS.csv": lots, "MONTHLY_TARGETS.csv": monthly}
        for name, frame in tables.items():
            frame.to_csv(output / name, index=False, lineterminator="\n")
        print(f"Wrote {len(raw)} raw slots and {len(monthly)} monthly arm rows.", file=sys.stderr, flush=True)
        labels = label_coverage(observations, raw, monthly)
        labels.to_csv(output / "MONTHLY_LABEL_COVERAGE.csv", index=False, lineterminator="\n")
        artifact_hashes = {name: sha(output / name) for name in [*tables, "MONTHLY_LABEL_COVERAGE.csv"]}
        code_files = ("scripts/m14_targets.py", "src/quant_research/lowvol_feasibility.py",
                      "src/quant_research/execution.py", "src/quant_research/market_price_volume.py")
        write_json(output / "STATIC_PROVENANCE.json", dict(
            git_commit=code_commit, config_sha256=CONFIG_SHA, input_sha256=INPUT_HASHES, artifact_sha256=artifact_hashes,
            code_sha256={name: sha(ROOT / name) for name in code_files}, python=sys.version.split()[0],
            pandas=pd.__version__, numpy=np.__version__, started_at=start.isoformat(),
            completed_at=datetime.now(timezone.utc).isoformat(), selected_using=["code", *ARMS.values()],
            published=["MONTHLY_TARGETS.csv", "MONTHLY_LABEL_COVERAGE.csv", "STATIC_PROVENANCE.json"],
            private=["RAW_TARGETS.csv", "PRIVATE_STATIC_LOTS.csv"], ordinary_compute_workers=1))
    except Exception as exc:
        write_json(output / "FAILED.json", dict(exception=type(exc).__name__, message=str(exc)))
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--observations", type=Path, default=ROOT / "runs/m13_lowvol_v1/OBSERVATIONS.csv")
    parser.add_argument("--quotes", type=Path, default=ROOT / "runs/m12_gap_repair_v1/quotes.sqlite")
    parser.add_argument("--output", type=Path, default=ROOT / "runs/m14_feasibility_v1/targets")
    args = parser.parse_args()
    run(args.config, args.observations, args.quotes, args.output)
