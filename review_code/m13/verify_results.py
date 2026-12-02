"""Independent read-only audit of a completed M13 run. No producer imports."""
import argparse
import csv
import json
import math
import re
import sqlite3
import statistics
import sys
from collections import Counter
from itertools import groupby
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "review_code/m12"))
from verify_partial_outputs import (
    CALENDAR_HASH, MONTHS, file_hash, independent_interval, independent_rank, numeric,
    read_json, require, same_number,
)

BOARD = re.compile(r"(?:sh\.60\d{4}|sz\.(?:000|001|002|003|300|301)\d{3})")
SOURCE_DIR = ROOT / "runs/m12_gap_repair_v1"
CALENDAR = ROOT / "tests/fixtures/m5_verified_calendar_2015_2024.json"


def base_state(row):
    if row["membership_status"] == "NOT_HISTORICAL_MEMBER":
        return "NOT_HISTORICAL_MEMBER"
    history = int(row["historical_rows"])
    history_unknown = row.get("history_evidence_status") == "UNKNOWN_HISTORY_SOURCE_COVERAGE"
    status = numeric(row["raw_anchor_tradestatus"])
    st = numeric(row["raw_anchor_is_st"])
    amount = numeric(row["median_amount20"])
    if status == 0 or st == 1 or (amount is not None and amount < 20_000_000) or (history < 252 and not history_unknown):
        return "INELIGIBLE"
    if (row["membership_status"] != "MEMBER" or row["identity_status"] != "KNOWN_IDENTITY"
            or BOARD.fullmatch(row["code"]) is None or status != 1 or st != 0 or history < 252 or amount is None):
        return "UNKNOWN"
    return "ELIGIBLE"


def decision(row, suspended, unknown):
    vol = numeric(row["volatility60"])
    eligible = base_state(row) == "ELIGIBLE" and vol is not None and suspended == unknown == 0
    return eligible, -vol if vol is not None else None


def preselect(candidates):
    if len(candidates) < 8:
        return set()
    ordered = sorted(candidates, key=lambda x: (-x[1], x[0]))
    return {x[0] for x in ordered[:math.ceil(len(ordered)/5)]}


def flags_for_code(connection, code, positions):
    # Each slot is one date on the frozen market calendar. A missing security
    # row is unknown even when neighbouring rows trade.
    statuses = np.full(len(positions), -1, dtype=np.int8)
    st_flags = np.full(len(positions), -1, dtype=np.int8)
    for day, status, st in connection.execute(
            "SELECT date,tradestatus,isST FROM quotes WHERE code=? AND date<=? ORDER BY date", (code, "2024-12-31")):
        if status in (0, 1):
            statuses[positions[day]] = int(status)
        if st in (0, 1):
            st_flags[positions[day]] = int(st)
    return statuses, st_flags


def window_counts(statuses, ends):
    counts = []
    for value in (0, -1):
        prefix = np.concatenate(([0], (statuses == value).cumsum()))
        counts.append(prefix[ends+1] - prefix[ends-59])
    return zip(*counts)


def event(values, wanted):
    return 1 if wanted in values else None if -1 in values else 0


def future_events(status, st, end, month, days):
    if end+21 >= len(days) or (month <= "2021-12" and days[end+21] >= "2022-01-01"):
        return (None, None, None)
    a, b = end+2, end+21
    return event(status[[a,b]], 0), event(status[a+1:b], 0), event(st[a:b+1], 1)


def spot_window(connection, days, i, code):
    fields = "date,open,high,low,close,preclose,adjustflag,tradestatus"
    data = connection.execute(
        f"SELECT {fields} FROM quotes WHERE code=? AND date BETWEEN ? AND ? ORDER BY date",
        (code, days[i-60], days[i])).fetchall()
    require(all(r[0] in days[i-60:i+1] for r in data), "Unexpected raw quote date")
    legal = (len(data) == 61 and all(r[6] == 3 and all(
        v is not None and math.isfinite(v) and v > 0 for v in r[1:6]) for r in data))
    volatility = statistics.stdev(r[4]/r[5]-1 for r in data[1:])*math.sqrt(252) if legal else None
    dated = {r[0]:r for r in data}
    zero, reference = None, None
    for j in range(i-59, i+1):
        r, previous = dated.get(days[j]), dated.get(days[j-1])
        if r is None or r[7] != 1 or r[6] != 3 or not all(v is not None and math.isfinite(v) and v > 0 for v in r[4:6]):
            continue
        if zero is None and r[4] == r[5]:
            zero = r[0]
        if (reference is None and previous is not None and previous[6] == 3 and previous[4] is not None
                and math.isfinite(previous[4]) and previous[4] > 0 and r[5] != previous[4]):
            reference = r[0]
    return volatility, zero, reference


def spot_label(connection, days, end, code):
    last = "2021-12-31" if days[end] <= "2021-12-31" else "2024-12-31"
    if end+21 >= len(days) or days[end+21] > last:
        return ("PURGED_CROSS_PERIOD" if last == "2021-12-31" else "CENSORED_HOLDOUT"), None
    lo, hi = end+2, end+21
    rows = connection.execute(
        "SELECT date,open,close,preclose,adjustflag,tradestatus,isST FROM quotes "
        "WHERE code=? AND date BETWEEN ? AND ? ORDER BY date", (code,days[lo],days[hi])).fetchall()
    if [r[0] for r in rows] != days[lo:hi+1]:
        return "UNKNOWN_LABEL_ROWS", None
    terms = [(rows[0][2],rows[0][1])] + [(r[2],r[3]) for r in rows[1:]]
    if any(r[4] != 3 for r in rows) or any(
            p is None or not math.isfinite(p) or p <= 0 for pair in terms for p in pair):
        return "UNKNOWN_LABEL_DEPENDENCIES", None
    if any(r[5] not in (0,1) or r[6] not in (0,1) for r in rows):
        return "UNKNOWN_LABEL_STATUS", None
    if rows[0][5] == 0 or rows[-1][5] == 0:
        return "LABEL_ENDPOINT_SUSPENDED", None
    return "VALID", math.prod(p/q for p,q in terms)-1


def inspect_spots(spots, connection, days, end, row, eligible, suspended):
    unknown_label = row["label_status"] != "VALID"
    code, month = row["code"], row["month"]
    wanted = [
        name for name, matches in (
            ("known_suspension", suspended > 0),
            ("continuous_eligible", eligible),
            ("eligible_missing_label", eligible and unknown_label),
            ("traded_zero_change", True),
            ("reference_differs_previous_close", True),
        ) if matches and name not in spots
    ]
    if not wanted:
        return
    independent, zero, reference = spot_window(connection, days, end, code)
    cached = numeric(row["volatility60"])
    require((independent is None) == (cached is None), "Spot price-chain completeness mismatch")
    if cached is not None:
        require(math.isclose(independent, cached, abs_tol=1e-12, rel_tol=1e-12),
                "Spot volatility differs from raw close/preclose")
    for name in wanted:
        if name == "traded_zero_change" and zero is None:
            continue
        if name == "reference_differs_previous_close" and reference is None:
            continue
        label_state, label = spot_label(connection, days, end, code)
        require(label_state == row["label_status"], "Spot label status vs raw data")
        same_number(row["label_return"],label,"Spot label vs raw data")
        spots[name] = dict(code=code, month=month, eligible=bool(eligible), label_status=row["label_status"],
                           suspended_sessions=int(suspended), raw_volatility_defined=independent is not None,
                           absolute_error=None if cached is None else abs(cached-independent),
                           label_absolute_error=None if label is None else abs(label-float(row["label_return"])),
                           diagnostic_date=zero if name == "traded_zero_change" else
                           reference if name == "reference_differs_previous_close" else None)


def group_measures(pool):
    labels = [r[3] for r in pool if r[3] is not None]
    reasons = Counter(r[4] for r in pool if r[3] is None)
    return dict(selected=len(pool), observed=len(labels), missing=len(pool)-len(labels),
                missing_fraction=(len(pool)-len(labels))/len(pool) if pool else None,
                mean=statistics.fmean(labels) if labels else None,
                liquidity=statistics.median(r[2] for r in pool) if pool else None,
                reasons=dict(reasons))


def assemble_month(candidates):
    selected = preselect(candidates)
    members = [r for r in candidates if r[0] in selected]
    paired = [r for r in candidates if r[3] is not None]
    rank = independent_rank([r[1] for r in paired], [r[3] for r in paired])
    low, full = group_measures(members), group_measures(candidates)
    difference = None if low["mean"] is None or full["mean"] is None else low["mean"]-full["mean"]
    return selected, rank, low, full, difference


def truth(value):
    require(value in ("True", "False", "1", "0"), "Invalid boolean")
    return value in ("True","1")


def grid(source, results, days):
    positions = {d:i for i,d in enumerate(days)}
    anchors = {d[:7]:i for i,d in enumerate(days)}
    ends = np.array([anchors[m] for m in MONTHS])
    clocks = {}
    for month, anchor in zip(MONTHS, ends):
        release, opening, closing = [days[anchor+n] if anchor+n < len(days) else "" for n in (1,2,21)]
        clocks[month] = (release, release+"T21:00:00+08:00" if release else "", opening, closing)
    pools = {month:[] for month in MONTHS}
    reported = {month:set() for month in MONTHS}
    spots = {}
    obs_count = 0
    codes = set()
    old_f10_missing_new_eligible = 0
    threshold_states = Counter()
    uri = (source/"quotes.sqlite").resolve().as_uri()+"?mode=ro&immutable=1"
    connection = sqlite3.connect(uri, uri=True)
    try:
        with (source/"OBSERVATIONS.csv").open(encoding="utf-8-sig", newline="") as before, (
                results/"OBSERVATIONS.csv").open(encoding="utf-8-sig", newline="") as after:
            produced = csv.DictReader(after)
            previous_code = ""
            for code, block in groupby(csv.DictReader(before), key=lambda r:r["code"]):
                require(code > previous_code, "Source code order/uniqueness")
                previous_code = code
                rows = list(block)
                require([r["month"] for r in rows] == MONTHS, "M12 code missing monthly slots")
                codes.add(code)
                status, st = flags_for_code(connection, code, positions)
                for j, (row, (suspended, unknown)) in enumerate(zip(rows, window_counts(status, ends))):
                    obs_count += 1
                    actual = next(produced, None)
                    month, end = MONTHS[j], int(ends[j])
                    require(actual is not None and (actual["code"],actual["month"]) == (code,month),
                            "M13 code/month grid mismatch")
                    loc = f"{code}/{month} "
                    base = base_state(row)
                    eligible, signal = decision(row, int(suspended), int(unknown))
                    require(row["anchor_date"] == days[end], loc+"source anchor")
                    require(tuple(row[field] for field in ("release_date","release_at","label_open_date",
                            "label_close_date")) == clocks[month], loc+"calendar-based release/evaluation dates")
                    for field in ("anchor_date", "period", "release_date", "release_at", "label_open_date",
                                  "label_close_date", "membership_status", "identity_status", "label_status"):
                        require(actual[field] == row[field], loc+field)
                    require(actual["base_status"] == base, loc+"base status")
                    low_status = base
                    if base != "NOT_HISTORICAL_MEMBER":
                        if suspended or base == "INELIGIBLE":
                            low_status = "INELIGIBLE"
                        elif unknown or signal is None or base == "UNKNOWN":
                            low_status = "UNKNOWN"
                    require(actual["lowvol_status"] == low_status, loc+"low-volatility status")
                    require(truth(actual["in_full_pool"]) == eligible, loc+"D-day full pool")
                    if truth(actual["in_low_group"]):
                        reported[month].add(code)
                    require(numeric(actual["trade60_suspended"]) == suspended and
                            numeric(actual["trade60_unknown"]) == unknown, loc+"trade window counts")
                    same_number(actual["signal"], signal, loc+"signal")
                    label = numeric(row["label_return"])
                    require((label is not None) == (row["label_status"] == "VALID"), loc+"M12 label")
                    same_number(actual["label_return"], label, loc+"inherited label")
                    next_member = rows[j+1]["membership_status"] if j+1 < len(rows) else "UNKNOWN_MEMBERSHIP"
                    require(actual["next_membership_status"] == next_member, loc+"next membership")
                    if int(row["historical_rows"]) < 252:
                        threshold_states[row["history_evidence_status"]] += 1
                    if eligible:
                        ev = future_events(status, st, end, month, days)
                        for field, val in zip(("endpoint_suspended","internal_suspended","future_st"), ev):
                            same_number(actual[field], val, loc+field)
                        pools[month].append((code,signal,float(row["median_amount20"]),label,
                                             row["label_status"],next_member,*ev))
                        if numeric(row["f10"]) is None:
                            old_f10_missing_new_eligible += 1
                    inspect_spots(spots, connection, days, end, row, eligible, suspended)
            require(next(produced,None) is None, "Extra private observations")
    finally:
        connection.close()
    require((len(codes),obs_count) == (4745,512460), "Frozen candidate denominator")
    require(len(spots) == 5, "Missing prespecified diagnostic")
    return pools, reported, dict(n_instruments=len(codes), n_observations=obs_count,
        independent_spots=spots, eligible_with_missing_old_f10=old_f10_missing_new_eligible,
        insufficient_observed_history_by_source_evidence=dict(threshold_states))


def read_table(path):
    with path.open(newline="",encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def verify_group(actual, rows, expected):
    n = len(rows)
    for field, key in (("n_selected","selected"), ("n_valid","observed"), ("n_missing","missing"),
                       ("share_missing","missing_fraction"), ("mean_label","mean"), ("amount_median","liquidity")):
        same_number(actual[field], expected[key], "group "+field)
    status_total = Counter(r[4] for r in rows)
    require(all("n_status_"+key in actual for key in status_total), "Missing label status breakdown")
    for field in actual:
        if field.startswith("n_status_"):
            name = field[len("n_status_"):]
            count = status_total[name]
            same_number(actual[field], count, field)
            same_number(actual["share_status_"+name], count/n if n else None, field+" share")
    for field, count in (("endpoint_suspended",sum(r[6] == 1 for r in rows)),
                         ("endpoint_suspended_unknown",sum(r[6] is None for r in rows)),
                         ("internal_suspended",sum(r[7] == 1 for r in rows)),
                         ("internal_suspended_unknown",sum(r[7] is None for r in rows)),
                         ("future_st",sum(r[8] == 1 for r in rows)),
                         ("future_st_unknown",sum(r[8] is None for r in rows)),
                         ("next_not_member",sum(r[5] == "NOT_HISTORICAL_MEMBER" for r in rows)),
                         ("next_unknown",sum(r[5] == "UNKNOWN_MEMBERSHIP" for r in rows))):
        same_number(actual["n_"+field], count, field)
        same_number(actual["share_"+field], count/n if n else None, field+" share")
    for field, matches in (("endpoint_suspended",lambda r:r[6] == 1),
                           ("internal_suspended",lambda r:r[7] == 1),
                           ("future_st",lambda r:r[8] == 1),
                           ("next_not_member",lambda r:r[5] == "NOT_HISTORICAL_MEMBER"),
                           ("next_unknown",lambda r:r[5] == "UNKNOWN_MEMBERSHIP")):
        count = sum(r[3] is None and matches(r) for r in rows)
        same_number(actual["n_missing_with_"+field],count,"missing with "+field)
        same_number(actual["share_missing_with_"+field],count/n if n else None,"missing with "+field+" share")


def verify(results, source=SOURCE_DIR, calendar=CALENDAR):
    results, source, calendar = Path(results), Path(source), Path(calendar)
    require(not (results/"FAILED.json").exists(), "Result has a failed-run marker")
    files = ["OBSERVATIONS.csv","MONTHLY_IC.csv","GROUP_COVERAGE.csv","YEARLY_COVERAGE.csv","SUMMARY.json"]
    hashes = read_json(results/"LOCAL_ARTIFACT_HASHES.json")
    expected_hashes = {name:file_hash(results/name) for name in files+["PROVENANCE.json"]}
    require(expected_hashes == hashes, "M13 final artifact hash mismatch")
    provenance = read_json(results/"PROVENANCE.json")
    require(provenance["results_sha256"] == {name:hashes[name] for name in files}, "Run binding mismatch")
    config = ROOT/"configs/m13_lowvol.json"
    require(provenance["config_sha256"] == file_hash(config), "Frozen registration hash mismatch")
    frozen = read_json(config)
    for name in ("OBSERVATIONS.csv","quotes.sqlite","PROVENANCE.json","PARTITION_COVERAGE.csv"):
        require(provenance["inputs"][name] == frozen["input_hashes"][name], "M12 input binding "+name)
    require(file_hash(calendar) == CALENDAR_HASH, "Calendar hash")
    days = read_json(calendar)["trading_dates"]
    require(len(days) == 2431 and days[-1] <= "2024-12-31", "Frozen calendar bounds")
    pools, reported, checks = grid(source, results, days)
    monthly = read_table(results/"MONTHLY_IC.csv")
    require([r["month"] for r in monthly] == MONTHS, "108-month order")
    groups = read_table(results/"GROUP_COVERAGE.csv")
    by_group = {(r["month"],r["group"]):r for r in groups}
    require(len(by_group) == len(groups) == 216, "Group grid")
    correlations, diffs, absolute_means, years = [], [], [], Counter()
    errors = []
    for row in monthly:
        month = row["month"]
        selected, rank, low, full, diff = assemble_month(pools[month])
        require(reported[month] == selected, month+" D-day group assignment")
        require(int(row["n_eligible"]) == full["selected"] and int(row["n_pairs"]) == rank["n_pairs"], month+" counts")
        require(row["ic_status"] == rank["ic_status"], month+" IC status")
        same_number(row["rank_ic"],rank["rank_ic"],month+" Spearman")
        if rank["rank_ic"] is not None:
            errors.append(abs(float(row["rank_ic"])-rank["rank_ic"]))
        for key,val in (("low_mean",low["mean"]),("full_mean",full["mean"]),("low_minus_full",diff)):
            same_number(row[key],val,month+" "+key)
        for name, rows, measures in (("low",[r for r in pools[month] if r[0] in selected],low),
                                     ("full",pools[month],full)):
            verify_group(by_group[(month,name)],rows,measures)
        correlations.append(rank["rank_ic"])
        diffs.append(diff if rank["rank_ic"] is not None else None)
        absolute_means.append((low["mean"],full["mean"]) if diffs[-1] is not None else None)
        years[month[:4],"n_valid_months"] += int(rank["rank_ic"] is not None)
        years[month[:4],"n_pairs"] += rank["n_pairs"]
        years[month[:4],"n_eligible"] += full["selected"]
    yearly = read_table(results/"YEARLY_COVERAGE.csv")
    require([r["year"] for r in yearly] == [str(y) for y in range(2016,2025)], "Annual grid")
    for row in yearly:
        require(int(row["n_months"]) == 12, "Annual scheduled months")
        for key in ("n_valid_months","n_pairs","n_eligible"):
            require(int(row[key]) == years[row["year"],key], row["year"]+" "+key)
    summary = read_json(results/"SUMMARY.json")
    require(summary["n_months"] == 108 and summary["n_candidates"] == 4745 and summary["n_security_months"] == 512460,
            "Summary coverage changed")
    require(summary["new_market_requests"] == summary["real_accounts"] == summary["new_cash_spend"] == 0
            and summary["holdout_open"] is False and summary["n_unavailable_source_dates"] == 115,
            "Closed boundaries or frozen source coverage changed")
    periods = summary["periods"]
    intervals = {}
    for period, sl in (("development",slice(0,72)), ("validation",slice(72,None))):
        expected, declared = independent_interval(correlations[sl]), periods[period]["bootstrap"]
        for key,value in expected.items():
            if isinstance(value, (int,float)) or value is None:
                same_number(declared[key],value,period+" "+key)
            else:
                require(value == declared[key], period+" "+key)
        spread = [v for v in diffs[sl] if v is not None]
        require(len(spread) == periods[period]["n_long_months"], period+" group coverage")
        mean = statistics.fmean(spread) if spread else None
        same_number(periods[period]["low_minus_full_mean"],mean,period+" equal-month group difference")
        group_means = [v for v in absolute_means[sl] if v is not None]
        means = {name:statistics.fmean(pair[i] for pair in group_means) if group_means else None
                 for i,name in enumerate(("low_mean","full_mean"))}
        for name,value in means.items():
            same_number(periods[period][name],value,period+" "+name)
        intervals[period] = dict(bootstrap=expected, n_long_months=len(spread), low_minus_full_mean=mean, **means)
    return dict(status="PASS", **checks, n_months=len(monthly), n_groups=len(groups), n_years=len(yearly),
        total_pairs=sum(int(m["n_pairs"]) for m in monthly), artifact_hashes=hashes,
        max_spearman_absolute_error=max(errors,default=None), independent_periods=intervals,
        scope="Full grid and aggregates from frozen M12 inputs, selected raw numerical spots; source requests 0")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", required=True, type=Path)
    parser.add_argument("--source", default=SOURCE_DIR, type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.results,args.source),ensure_ascii=False,allow_nan=False,indent=2))
