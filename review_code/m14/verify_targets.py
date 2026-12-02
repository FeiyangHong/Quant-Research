"""Real private-input M14 verification; emits only aggregate evidence.

Run from the repository root with the editable project interpreter.
"""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal
from datetime import datetime, timezone
import json
from math import isclose
from pathlib import Path
import sqlite3
from statistics import mean, median

from oracle import ARMS, CASH, digest, priority, rows, schedule, seats, static_ticket


ROOT = Path(__file__).resolve().parents[2]
D = Decimal


def expect(row, **fields):
    for field, expected in fields.items():
        actual = row[field]
        if isinstance(expected, Decimal):
            ok = D(actual) == expected
        elif isinstance(expected, (float, int)):
            ok = actual != "" and isclose(float(actual), expected, rel_tol=2e-13, abs_tol=2e-14)
        elif expected is None:
            ok = actual == ""
        else:
            ok = actual == expected
        if not ok:
            raise AssertionError((row["month"], row["arm"], field, actual, expected))


def keyed(path, fields):
    out = {}
    for row in rows(path):
        key = tuple(row[f] for f in fields)
        assert key not in out
        out[key] = row
    return out


def load_evidence(obs):
    parents = defaultdict(dict)
    members = defaultdict(set)
    unknowns = Counter()
    for row in rows(obs):
        code, month = row["code"], row["month"]
        assert code not in members[month]
        members[month].add(code)
        for flag in ARMS.values():
            assert row[flag] in ("True", "False")
        if row["in_full_pool"] == "True":
            parents[month][code] = (float(row["volatility60"]), float(row["median_amount20"]),
                                    row["in_low_group"] == "True")
        else:
            assert row["in_low_group"] == "False"
        unknowns[month, "membership"] += row["membership_status"] == "UNKNOWN_MEMBERSHIP"
        unknowns[month, "eligibility"] += row["lowvol_status"] == "UNKNOWN"
    assert len(members) == 108 and all(len(codes) == 4745 for codes in members.values())
    return parents, unknowns


def summarize_exposure(row, prefix, members, evidence, ranks, prices):
    metrics = (("mean_volatility60", mean, [evidence[c][0] for c in members]),
               ("mean_full_pool_vol_percentile", mean, [ranks[c] for c in members]),
               ("mean_median_amount20_cny", mean, [evidence[c][1] for c in members]),
               ("median_reference_close", median, [prices[c] for c in members if c in prices]))
    for field, function, values in metrics:
        expect(row, **{prefix + "_" + field: function(values) if values else None})
    expect(row, **{prefix + "_known_close_count": sum(c in prices for c in members)})


def verify(root, output, obs, quotes):
    provenance = json.loads((output/"STATIC_PROVENANCE.json").read_bytes())
    m13 = root/"reports/m13_lowvol"
    config = root/"configs/m14_lowvol_feasibility.json"
    config_hash = digest(config)
    assert config_hash == provenance["config_sha256"] == "c9fcc596a52bdd6c3edd394b743f63e4b88946ede67dbb1259817fd4ae4e414c"
    calendar_path = root/"tests/fixtures/m5_verified_calendar_2015_2024.json"
    coverage = m13/"GROUP_COVERAGE.csv"
    part = root/"reports/m12_gap_repair/PARTITION_COVERAGE.csv"
    assert digest(part) == "7d71d3a38f88837517a3cbdb3da9c260cfe821bcfab7c2a5d749720780589919"
    assert digest(obs) == "b64abc34bb39d53c8241c8300c52919aa630dd7604269c3696fe441afd1e9b36"
    files = dict(observations=obs, quotes=quotes, calendar=calendar_path, coverage=coverage,
                 dependencies=m13/"MONTH_DEPENDENCIES.csv")
    hashes = {k: digest(v) for k, v in files.items()}
    assert hashes == provenance["input_sha256"]
    registered = json.loads(config.read_bytes())["input_hashes"]
    assert hashes["quotes"] == registered["m12_sqlite"] and hashes["calendar"] == registered["calendar"]
    artifacts = {name: digest(output/name) for name in provenance["artifact_sha256"]}
    assert artifacts == provenance["artifact_sha256"]
    coverage_rows = keyed(coverage, ["month", "group"])
    days = json.loads(calendar_path.read_bytes())["trading_dates"]
    clock = schedule(days)
    anchors = keyed(output/"MONTHLY_TARGETS.csv", ["month", "arm"])
    assert set(anchors) == {(m,a) for m in clock for a in ARMS} and len(anchors) == 216
    raw = keyed(output/"RAW_TARGETS.csv", ["month", "arm", "code"])
    lots = keyed(output/"PRIVATE_STATIC_LOTS.csv", ["month", "arm", "code"])
    assert set(raw) == set(lots)
    mothers, unknowns = load_evidence(obs)
    partitions = {r["date"]: r["status"] for r in rows(part) if r["kind"] == "daily"}
    assert set(days) <= set(partitions)
    used, future_missing = set(), Counter()
    prior = dict.fromkeys(ARMS)
    report = dict(known_arm_months=0, unknown_arm_months=0, adjacent_arm_pairs=0,
                  first_two=[], per_arm={a:[] for a in ARMS})
    with closing(sqlite3.connect(quotes.resolve().as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
        for month, (day, release, trade) in clock.items():
            i = days.index(day)
            gaps = {k+"_missing_source_days": sum(partitions[d] != "SUCCESS" for d in days[i-n+1:i+1])
                    for k,n in (("price61",61),("trade60",60),("amount20",20))}
            known = not any(gaps.values()) and not unknowns[month, "membership"]
            evidence = mothers[month]
            full = set(evidence)
            low = {c for c in full if evidence[c][2]}
            assert len(low) == ((len(full) + 4) // 5 if len(full) >= 8 else 0)
            groups = {"FULL": full, "LOW": low}
            selections = {a: seats(g) for a,g in groups.items()}
            overlap = len(set(selections["FULL"]) & set(selections["LOW"]))
            vols = sorted(v[0] for v in evidence.values())
            ranks = {c:(bisect_left(vols,v[0]) + 1 + bisect_right(vols,v[0])) / (2*len(vols))
                     for c,v in evidence.items()}
            prices = {}
            for c in full:
                rec = db.execute("SELECT close, adjustflag FROM quotes WHERE date=? AND code=?", (day,c)).fetchone()
                assert rec is not None and rec[1] == 3 and rec[0] > 0
                prices[c] = rec[0]
            for a, selected in selections.items():
                r = anchors[month,a]
                g = groups[a]
                expected_status = "KNOWN_FROZEN_M13_GROUPS" if known else "UNKNOWN_TARGET_UNIVERSE"
                names = set(selected)
                assert len(g) == int(coverage_rows[month,a.lower()]["n_selected"])
                expect(r, anchor_date=day, release_date=release, earliest_trade_date=trade,
                       anchor_status=expected_status, full_pool_n=len(full), low_group_n=len(low),
                       mother_n_observed=len(g), observed_cross_arm_overlap=overlap, raw_selected_n=len(names),
                       unknown_eligibility_n=unknowns[month,"eligibility"], n_unknown_membership=unknowns[month,"membership"],
                       mother_equal_cny_observed=100000/len(g) if g else None, raw_slot_budget_cny=100000/30,
                       unfilled_slots=30-len(g) if known and len(g)<30 else (0 if known else None), **gaps)
                old = prior[a]
                comparable = old is not None and known
                expect(r, previous_overlap=len(old&names) if comparable else None,
                       entries=len(names-old) if comparable else None, exits=len(old-names) if comparable else None,
                       name_replacement_rate=len(old-names)/len(old) if comparable and old else None,
                       one_way_raw_target_turnover=max(len(names-old),len(old-names))/30 if comparable else None)
                report["adjacent_arm_pairs"] += comparable
                prior[a] = names if known else None
                totals = Counter()
                weights = {}
                for rank, c in enumerate(selected, 1):
                    key = (month,a,c)
                    used.add(key)
                    field = raw[key]
                    expect(field, anchor_date=day, release_date=release, earliest_trade_date=trade,
                           priority_rank=rank, priority_hash=priority(c)[0].hex(), raw_target_weight=1/30,
                           raw_target_cny=100000/30, volatility60=evidence[c][0],
                           full_pool_vol_percentile=ranks[c], median_amount20_cny=evidence[c][1])
                    rawqty, qty, amount, commission, transfer = static_ticket(prices[c], day)
                    debit = amount + commission + transfer
                    expect(lots[key], priority_rank=rank, reference_close=prices[c], gross_lots=rawqty//100,
                           gross_quantity=rawqty, funded_lots=qty//100, funded_quantity=qty, funded_notional_cny=amount,
                           commission_cny=commission, transfer_cny=transfer, reserved_debit_cny=debit,
                           adv20_one_pct_lower_bound_cny=evidence[c][1]/200, lot_status="FUNDED" if qty else "ONE_LOT_UNAFFORDABLE")
                    totals.update(dict(amount=amount, debit=debit, commission=commission, transfer=transfer,
                                       eligible=int(rawqty>0), affordable=int(qty>0)))
                    if qty:
                        weights[c] = float(amount)
                report["known_arm_months" if known else "unknown_arm_months"] += 1
                cash = CASH-totals["debit"]
                assert cash >= 0
                amount = totals["amount"]
                exposures = list(weights.values())
                expect(r, observed_priced_seats=len(names), observed_funded_seats=len(weights),
                       gross_one_lot_seats=totals["eligible"] if known else None,
                       affordable_seats=totals["affordable"] if known else None, stock_notional_cny=amount if known else None,
                       estimated_commission_cny=totals["commission"] if known else None,
                       estimated_transfer_cny=totals["transfer"] if known else None,
                       cash_after_reservation_cny=cash if known else None,
                       max_stock_weight_initial_cash=max(exposures, default=0)/100000 if known else None,
                       max_share_of_invested=max(exposures)/float(amount) if amount and known else None,
                       stock_notional_hhi=sum(x*x for x in exposures)/float(amount)**2 if amount and known else None,
                       known_funded_notional_weighted_vol_per_initial_cash=
                           sum(x*evidence[c][0] for c,x in weights.items())/100000 if weights else None)
                if known:
                    report["per_arm"][a].append(len(weights))
                for prefix, group in (("mother",g),("basket",names),("funded",weights)):
                    summarize_exposure(r, prefix, group, evidence, ranks, prices)
                if month in ("2022-01","2022-02"):
                    report["first_two"].append(dict(month=month, arm=a, anchor=day, released=release,
                        earliest_trade=trade, selected=len(names), static_affordable=len(weights),
                        overlap=overlap, gross_cny=str(amount), commission_cny=str(totals["commission"]),
                        conditional_transfer_cny=str(totals["transfer"]), static_cash_cny=str(cash)))
    assert used == set(raw)
    # Future diagnostic pass starts only after every target has already been verified.
    labels = keyed(output/"MONTHLY_LABEL_COVERAGE.csv", ["month","arm"])
    assert set(labels) == set(anchors)
    by_month_arm = defaultdict(Counter)
    for r in rows(obs):
        for a in ARMS:
            if (r["month"],a,r["code"]) in used:
                by_month_arm[r["month"],a][r["label_status"].lower()] += 1
    for key, r in labels.items():
        counts = by_month_arm[key]
        for field in r:
            if field.startswith("n_label_"):
                expect(r, **{field: counts[field[8:]]})
        nonvalid = sum(counts.values()) - counts["valid"]
        expect(r, n_missing_labels_observed_targets=nonvalid, raw_selected_n=sum(counts.values()))
        future_missing[key[1]] += nonvalid
    report["affordable_seats_on_known_months"] = {
        a:dict(min=min(ns), median=median(ns), max=max(ns), n=len(ns)) for a,ns in report.pop("per_arm").items()}
    report.update(raw_slots=len(used), selected_slots_with_missing_forward_label=dict(future_missing),
                  identity_months=108*4745, source_sha256=hashes, target_files_sha256=artifacts,
                  aggregate_rows=len(anchors), cash_method="independent Decimal exhaustive feasible-lot scan per seat",
                  reviewer_is_human=False, complete_accounts_verified=None)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targets", type=Path, default=ROOT/"runs/m14_feasibility_v1/targets")
    parser.add_argument("--observations", type=Path, default=ROOT/"runs/m13_lowvol_v1/OBSERVATIONS.csv")
    parser.add_argument("--quotes", type=Path, default=ROOT/"runs/m12_gap_repair_v1/quotes.sqlite")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    results = verify(ROOT, args.targets, args.observations, args.quotes)
    results["reviewed_at"] = datetime.now(timezone.utc).isoformat()
    args.report.write_bytes((json.dumps(results, indent=2, allow_nan=False)+"\n").encode())
