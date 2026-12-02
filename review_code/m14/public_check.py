"""Check the published M14 aggregates and evidence boundary using only the standard library."""
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
from statistics import median

from oracle import digest, priority, rows

ROOT = Path(__file__).resolve().parents[2]
ARMS = ("LOW", "FULL")


def read(path):
    return json.loads(path.read_bytes())


def check_public(root):
    targets, accounts = root/"reports/m14_targets", root/"reports/m14_accounts"
    spath, apath = targets/"STATIC_PROVENANCE.json", accounts/"PROVENANCE.json"
    static, account = read(spath), read(apath)
    assert account["static_provenance_sha256"] == digest(spath)
    assert account["config_sha256"] == static["config_sha256"] == digest(root/"configs/m14_lowvol_feasibility.json")
    review = read(root/"reports/m14_review/INDEPENDENT_ACCOUNTS.json")
    assert digest(apath) == review["account_run_sha256"] and account["revision"] == "M14_ACCOUNT_DEPENDENCY_AUDIT_V2"
    static_public = {"MONTHLY_TARGETS.csv","MONTHLY_LABEL_COVERAGE.csv"}
    account_public = {"ACCOUNT_STATUS.csv","BLOCKERS.csv","CASH_PREFIX.csv","CHECKPOINT_TARGETS.csv",
                      "POTENTIAL_EXITS.csv","OPENING_INTENTS_PUBLIC.csv","SUMMARY.json"}
    for directory, provenance, names in ((targets, static, static_public),(accounts, account, account_public)):
        for name in names:
            assert digest(directory/name) == provenance["artifact_sha256"][name], name
        for private_name in set(provenance["artifact_sha256"])-names:
            assert not (directory/private_name).exists(), private_name

    months = {("%04d-%02d" % (year,month),a) for year in range(2016,2025)
              for month in range(1,13) for a in ARMS}
    table = list(rows(targets/"MONTHLY_TARGETS.csv"))
    labels = list(rows(targets/"MONTHLY_LABEL_COVERAGE.csv"))
    for data in (table,labels):
        assert len(data) == len(months) == 216 and {(r["month"],r["arm"]) for r in data} == months
    unknown = [r for r in table if r["anchor_status"] == "UNKNOWN_TARGET_UNIVERSE"]
    assert len(unknown) == 56
    for r in unknown:
        assert all(r[k] == "" for k in ("affordable_seats","stock_notional_cny","estimated_commission_cny",
                                         "estimated_transfer_cny","cash_after_reservation_cny","one_way_raw_target_turnover"))
    for r in table:
        if r["anchor_status"] == "KNOWN_FROZEN_M13_GROUPS":
            assert sum(Decimal(r[k]) for k in ("stock_notional_cny","estimated_commission_cny",
                                               "estimated_transfer_cny","cash_after_reservation_cny")) == 100000
    seats = defaultdict(list)
    dates_and_ranks = {"month","arm","anchor_date","release_date","earliest_trade_date","code","priority_rank","anchor_status"}
    for r in rows(targets/"TARGET_SEATS_PUBLIC.csv"):
        assert set(r) == dates_and_ranks
        seats[r["month"],r["arm"]].append(r)
    for r in table:
        ranked = sorted(seats[r["month"],r["arm"]], key=lambda s:priority(s["code"]))
        assert len(ranked) == int(r["raw_selected_n"]) == len({s["code"] for s in ranked})
        for rank, seat in enumerate(ranked,1):
            assert int(seat["priority_rank"]) == rank
            assert all(seat[k] == r[k] for k in ("anchor_date","release_date","earliest_trade_date","anchor_status"))
    descriptive = read(targets/"DESCRIPTIVE_SUMMARY.json")
    for record in descriptive["summaries"]:
        if record["scope"] == "all":
            ns = [float(r["affordable_seats"]) for r in table if r["arm"] == record["arm"] and r["affordable_seats"]]
            stat = record["affordable_seats"]
            assert (len(ns), min(ns), median(ns), max(ns)) == (stat["n"], stat["min"], stat["median"], stat["max"])
    summary = read(accounts/"SUMMARY.json")
    assert summary["actual_admission_attempts"] == 2 and summary["completed_stock_accounts"] == summary["stock_fills"] == 0
    assert summary["full_window_comparison"] is None
    calendar = read(root/"tests/fixtures/m5_verified_calendar_2015_2024.json")["trading_dates"]
    dates = [d for d in calendar if "2022-01-28" <= d <= "2023-12-29"]
    statuses = list(rows(accounts/"ACCOUNT_STATUS.csv"))
    assert len(statuses) == 2*len(dates) and {(r["arm"],r["date"]) for r in statuses} == {(a,d) for a in ARMS for d in dates}
    for r in statuses:
        if r["date"] >= "2022-02-08":
            assert r["status"] == "NOT_SIMULATED_ADMISSION_BLOCK" and all(r[k] == "" for k in ("nav","cash","holdings_value","fees"))
        else:
            assert r["status"] == "CASH_PREFIX_VERIFIED" and Decimal(r["cash"]) == Decimal(r["nav"]) == 100000
    exits = list(rows(accounts/"POTENTIAL_EXITS.csv"))
    assert len(exits) == 5 and all(r["arm"] == "LOW" and r["execution"] == "2022-03-02" for r in exits)
    assert all(Decimal(r["target_weight"]) == 0 and all(r[k] == "" for k in ("actual_prior_quantity","sell_quantity","actual_sellable_quantity")) for r in exits)
    intentions = list(rows(accounts/"OPENING_INTENTS_PUBLIC.csv"))
    assert Counter(r["arm"] for r in intentions) == {"LOW":30,"FULL":30}
    assert not {"reference_close","adv20","reservation_quote"} & set(intentions[0])
    assert all(Decimal(r["actual_filled_quantity"]) == Decimal(r["actual_fee_paid"]) == 0 for r in intentions)
    return dict(status="PUBLIC_CHECK_PASSED", arm_months=len(table), unknown_arm_months=len(unknown),
                account_sessions_per_arm=len(dates), first_month_intentions=len(intentions),
                contingent_exits=len(exits), private_source_recomputed=False)


if __name__ == "__main__":
    print(json.dumps(check_public(ROOT), indent=2))
