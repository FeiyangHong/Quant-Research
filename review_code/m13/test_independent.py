"""Synthetic counterexamples for decision-day selection and the independent audit."""
from pathlib import Path
import math
import sqlite3
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_results import assemble_month, decision, flags_for_code, preselect, spot_window, window_counts


def baseline():
    return dict(code="sh.600080", membership_status="MEMBER", identity_status="KNOWN_IDENTITY",
                historical_rows="252", raw_anchor_is_st="0", raw_anchor_tradestatus="1",
                median_amount20="20000000", volatility60="0.25", f10="", trend200="",
                label_status="UNKNOWN_LABEL_ROWS", pair_status="FEATURE_UNKNOWN",
                eligibility_status="UNKNOWN")


def test_decision_separates_status_old_factor_and_label():
    row = baseline()
    assert decision(row, 0, 0) == (True, -.25)
    for unused in ("f10", "trend200", "label_status", "label_return", "pair_status", "eligibility_status"):
        assert decision(dict(row, **{unused: "changed"}), 0, 0) == (True, -.25)
    for bad in (dict(historical_rows="251"), dict(raw_anchor_is_st="1"), dict(median_amount20="19999999"),
                dict(membership_status="NOT_HISTORICAL_MEMBER"), dict(identity_status="UNKNOWN_IDENTITY"),
                dict(code="sh.688001"), dict(volatility60="")):
        assert decision(dict(row, **bad), 0, 0)[0] is False
    assert decision(dict(row, volatility60="0"), 1, 0) == (False, -0.)
    assert decision(row, 0, 1) == (False, -.25)


def test_group_has_missing_label_without_replacement_and_breaks_ties_by_code():
    pool = [(str(i), 0. if i <= 2 else -float(i), i*50., None if i == 0 else i/100.,
             "LABEL_ENDPOINT_SUSPENDED" if i == 0 else "VALID") for i in reversed(range(10))]
    picked, rank, low, full, diff = assemble_month(pool)
    assert picked == {"0", "1"}
    assert (rank["n_pairs"], low["observed"], full["observed"]) == (9, 1, 9)
    assert low["reasons"] == {"LABEL_ENDPOINT_SUSPENDED": 1}
    assert math.isclose(diff, -.04, abs_tol=1e-15)
    assert preselect(pool[:7]) == set()
    changed = [(r[0], r[1], r[2], 1., "VALID") for r in pool]
    assert assemble_month(changed)[0] == picked
    assert assemble_month(changed)[1]["rank_ic"] is None


def test_raw_d_minus_sixty_is_price_only_and_missing_status_not_zero():
    days = [f"2016-{1+i//28:02d}-{1+i%28:02d}" for i in range(62)]
    rows = [(day,"sh.600080",1.,1.,1.,1.,1.,3,1,0) for day in days]
    with sqlite3.connect(":memory:") as connection:
        connection.execute("CREATE TABLE quotes (date,code,open,high,low,close,preclose,adjustflag,tradestatus,isST)")
        connection.executemany("INSERT INTO quotes VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        connection.execute("UPDATE quotes SET tradestatus=0 WHERE date=?", (days[0],))
        ends = np.array([60,61])
        positions = {day:i for i,day in enumerate(days)}
        assert list(window_counts(flags_for_code(connection, "sh.600080", positions)[0], ends)) == [(0,0),(0,0)]
        connection.execute("UPDATE quotes SET tradestatus=0 WHERE date=?", (days[1],))
        connection.execute("UPDATE quotes SET tradestatus=NULL WHERE date=?", (days[-1],))
        assert list(window_counts(flags_for_code(connection, "sh.600080", positions)[0], ends)) == [(1,0),(0,1)]
        vol, zero, reference = spot_window(connection, days, 60, "sh.600080")
        assert vol == 0 and zero == days[2] and reference is None
        connection.execute("UPDATE quotes SET preclose=0.5 WHERE date=?", (days[2],))
        vol, _, reference = spot_window(connection, days, 60, "sh.600080")
        assert reference == days[2] and math.isclose(vol, math.sqrt(252/60))
        connection.execute("UPDATE quotes SET high=NULL WHERE date=?", (days[0],))
        assert spot_window(connection, days, 60, "sh.600080")[0] is None


def test_producer_matches_independent_selection_under_future_and_f10_mutation():
    from quant_research.low_volatility import qualify, form_groups

    table = pd.DataFrame([dict(baseline(), code=f"sh.{600000+i}", month="2019-03",
        history_evidence_status="OBSERVED_ROWS_NOT_LEGAL_LISTING_AGE",
        volatility60=0 if i < 5 else i/100, trade60_suspended=int(i == 0),
        trade60_unknown=int(i == 5), chain_history=61, historical_rows=252,
        median_amount20=20_000_000, raw_anchor_is_st=0, raw_anchor_tradestatus=1)
        for i in reversed(range(13))])
    decisions = [decision(r,r["trade60_suspended"],r["trade60_unknown"]) for r in table.to_dict("records")]
    chosen = preselect([(code,s) for code,(ok,s) in zip(table.code,decisions) if ok])
    assert chosen == {"sh.600001","sh.600002","sh.600003"}
    for df in (table, table.assign(f10=1000, trend200=-10, pair_status="PAIRED",
                                   eligibility_status="ELIGIBLE", label_status="VALID",
                                   label_return=np.arange(len(table)))):
        qualified = qualify(df)
        group = form_groups(df.join(qualified))
        assert list(qualified.signal) == [s for _,s in decisions]
        assert list(group.in_full_pool) == [ok for ok,_ in decisions]
        assert set(df.loc[group.in_low_group,"code"]) == chosen
