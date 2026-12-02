from hashlib import sha256
from pathlib import Path
import sqlite3
import sys

import pandas as pd
import pytest

from quant_research.lowvol_feasibility import (
    GAP_FIELDS, KNOWN, UNKNOWN, change_from_previous, priority, raw_baskets, static_lot, static_summary,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from m14_targets import COLUMNS, label_coverage, target_tables


def test_hash_order_invariance_and_no_replacement():
    codes = [f"sz.{n:06}" for n in range(80)]
    frame = pd.DataFrame(dict(code=codes, in_low_group=[i < 50 for i in range(80)], in_full_pool=True))
    frozen = raw_baskets(frame)
    independent = sorted(codes, key=lambda c: (sha256(b"M14-representative-v1|" + c.encode()).digest(), c))
    assert list(frozen["FULL"].code) == independent[:30]
    assert list(frozen["LOW"].code) == [c for c in independent if c in codes[:50]][:30]
    winner = frozen["FULL"].code[0]
    frame["reference_close"] = frame.code.map(lambda s: 99000 if s == winner else 1)
    frame["label_return"] = range(len(frame))
    frame["label_status"] = "UNKNOWN"
    frame["exit_date"] = "2016-02-01"
    mutated = raw_baskets(frame.sample(frac=1, random_state=1))
    assert all(frozen[arm].equals(mutated[arm]) for arm in frozen)
    assert static_lot(frame.loc[frame.code.eq(winner), "reference_close"].item(), "2018-01-31")["funded_lots"] == 0
    assert all("label" not in field and "exit" not in field and "future" not in field for field in COLUMNS)
    with pytest.raises(ValueError):
        priority("SZ.000001")


def test_fee_reservation_exact_and_missing():
    day = "2022-02-28"
    raw = static_lot(33.30, day)
    assert (raw["gross_quantity"], raw["funded_quantity"], raw["commission_cny"]) == (100, 0, 0)
    funded = static_lot(11.07, day)
    assert (funded["funded_quantity"], funded["commission_cny"], funded["transfer_cny"]) == (300, 5, 0.07)
    assert funded["reserved_debit_cny"] == 3326.07
    after = static_lot(11.07, "2022-04-29")
    assert after["transfer_cny"] == 0.03 and "CONDITIONAL" in after["transfer_evidence"]
    assert static_lot(0, day)["funded_quantity"] is None
    assert static_lot(None, day)["funded_quantity"] is None
    partial = static_summary([funded, static_lot(None, day)], KNOWN, 2, day)
    assert partial["observed_funded_seats"] == 1 and partial["cash_after_reservation_cny"] is None
    unknown = static_summary([], UNKNOWN, 0, day)
    assert unknown["affordable_seats"] is None and unknown["estimated_commission_cny"] is None
    known = static_summary([raw, funded], KNOWN, 2, day)
    assert known["cash_after_reservation_cny"] == 96673.93 and known["max_share_of_invested"] == 1


def test_adjacent_turnover_and_cash_leg():
    names = {"a", "b", "c"}
    row = change_from_previous(names, {"b", "c", "d", "e"})
    assert (row["entries"], row["exits"], row["name_replacement_rate"]) == (2, 1, 1/3)
    assert row["one_way_raw_target_turnover"] == 2/30
    assert change_from_previous(None, names)["entries"] is None
    assert change_from_previous(names, None)["entries"] is None


def test_known_partial_unknown_gap_and_retrospective_labels(tmp_path):
    dates = ["2022-01-28", "2022-02-07", "2022-02-08", "2022-02-28", "2022-03-01", "2022-03-31"]
    codes = [f"sh.{600000+i}" for i in range(10)]
    frames, dep_rows, count_rows = [], [], []
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE quotes(code, date, close, adjustflag)")
    for i, day in enumerate((dates[0], dates[3], dates[-1])):
        month = day[:7]
        frames.append(pd.DataFrame(dict(month=month, period="validation", anchor_date=day, code=codes,
                    membership_status="MEMBER", lowvol_status="ELIGIBLE", in_low_group=[j < 2 for j in range(10)],
                    in_full_pool=True, volatility60=[j/10 for j in range(10)], median_amount20=20_000_000)))
        # A gap can coexist with observed members. No invented all-cash month.
        dep_rows.append(dict(month=month, **{f: int(i == 1 and f == GAP_FIELDS[0]) for f in GAP_FIELDS}))
        count_rows.extend([dict(month=month, group="low", n_selected=2), dict(month=month, group="full", n_selected=10)])
        db.executemany("INSERT INTO quotes VALUES(?,?,?,3)", [(c, day, 999 if c == codes[0] else 10) for c in codes])
    grid = pd.concat(frames, ignore_index=True)
    raw, lots, monthly = target_tables(grid, pd.DataFrame(dep_rows).set_index("month"),
                         pd.DataFrame(count_rows).set_index(["month", "group"]), dates, db)
    db.close()
    low = monthly[monthly.arm.eq("LOW")].set_index("month")
    assert list(low.raw_selected_n) == [2, 2, 2]
    assert list(low.observed_funded_seats) == [1, 1, 1]
    assert pd.isna(low.at["2022-02", "affordable_seats"]) and low.at["2022-02", "anchor_status"] == UNKNOWN
    assert low.one_way_raw_target_turnover.isna().all()
    assert low.at["2022-01", "basket_mean_full_pool_vol_percentile"] == pytest.approx(0.15)
    assert low.at["2022-01", "funded_mean_full_pool_vol_percentile"] == pytest.approx(0.2)
    assert low.at["2022-01", "raw_slot_budget_cny"] == 100000/30
    assert low.at["2022-01", "earliest_trade_date"] == "2022-02-08"
    assert len(raw) == len(lots) == 36
    path = tmp_path / "obs.csv"
    grid.assign(label_status=grid.code.map(lambda c: "VALID" if c == codes[0] else "UNKNOWN")).to_csv(path, index=False)
    audit = label_coverage(path, raw, monthly)
    assert list(audit.loc[audit.arm.eq("LOW"), "n_missing_labels_observed_targets"]) == [1, 1, 1]
