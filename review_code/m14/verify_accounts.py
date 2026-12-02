"""Reconcile M14's known prefix, contingent orders and historical sources offline."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal as D, ROUND_CEILING
import json
from math import isclose
from pathlib import Path
import re
import sqlite3
import subprocess
import xml.etree.ElementTree as ET

from oracle import ARMS, CASH, buy_charges, digest, rows, schedule

ROOT = Path(__file__).resolve().parents[2]
MONTHS = ("2022-01", "2022-02")


def read(path):
    return json.loads(path.read_bytes())


def keys(path, fields):
    result = {}
    for row in rows(path):
        key = tuple(row[f] for f in fields.split())
        assert key not in result, (path.name, key)
        result[key] = row
    return result


def words_by_column(pdf):
    """Read code and major classification in their original PDF column positions."""
    xml = ET.fromstring(subprocess.check_output(["pdftotext", "-bbox", "-enc", "UTF-8", str(pdf), "-"]))
    result, group = {}, None
    for num, page in enumerate(xml.findall(".//{*}page"), 1):
        points = []
        for word in page.findall("{*}word"):
            token = word.text or ""
            x = float(word.get("xMin"))
            if ((150 < x < 220 and re.fullmatch("[0-9]{2}", token))
                    or (350 < x < 425 and re.fullmatch("[0-9]{6}", token))):
                points.append((round(float(word.get("yMin"))), x, token))
        for _, _, token in sorted(points):
            if len(token) == 2:
                group = token
            else:
                assert token not in result and group is not None
                result[token] = (group, num)
    assert len(result) == 4492
    return result


def sources(public, private):
    receipt = read(public/"SOURCE_RECEIPT.json")
    attempts = receipt["attempts"]
    lookup = {}
    for r in attempts:
        path = private/"objects"/(r["sha256"]+".bin")
        assert path.stat().st_size == r["byte_count"] and digest(path) == r["sha256"]
        assert r["label"] not in lookup
        lookup[r["label"]] = (r, path)
    assert len(attempts) == receipt["new_equivalents"]
    assert sum(r["byte_count"] for r in attempts) == receipt["new_saved_bytes"]
    assert lookup["rqdata_init"][0]["failure_code"] == "EDUCATION_NETWORK_REQUIRED"
    rule = read(public/"RULE_GATE.json")
    for original in rule["archive_originals"]:
        assert digest(private.parent.parent/original["archive_relative"]) == original["sha256"]
    fee = rule["dated_fee_schedule"][0]
    assert fee["start"] <= "2022-02-08" < "2022-03-02" <= fee["end"]
    assert (fee["buy_stamp"], fee["sell_stamp"], fee["both_transfer"]) == (0,.001,.00002)
    assert fee["status"] == "PRIMARY_EVIDENCE_ACCEPTED_FOR_HUSHEN_A"
    assert rule["daily_limit_rules"]["daily_price_limit_up_down_observed"] is False
    assert rule["stock_commission"]["rate"] == .0003 and rule["stock_commission"]["minimum_cny"] == 5
    events = read(public/"EVENT_COVERAGE.json")
    assert events["sdk_market_calls"] == events["auth_retries"] == 0
    narrow = read(lookup["selected_dividend_exdates_first2"][1])
    broad = read(lookup["selected_dividend_exdates_window"][1])
    changes = read(lookup["share_changes_selected_first_two"][1])
    assert narrow["code"] == 9201 and narrow["result"] is None and narrow["success"] is False
    assert broad["result"]["pages"] == 1 and len(broad["result"]["data"]) == 208
    assert len(changes["result"]["data"]) == 8
    first = min(broad["result"]["data"], key=lambda r: r["EX_DIVIDEND_DATE"])
    assert first["SECURITY_CODE"] == "002546" and first["EX_DIVIDEND_DATE"][:10] == "2022-03-31"
    distribution = read(public/"FIRST_DISTRIBUTION_CHECK.json")
    assert distribution["registered_account_quantity"] is distribution["registered_account_gross_receivable"] is None
    assert distribution["sha256"] == digest(lookup["first_dividend_cninfo_original"][1])
    doc = subprocess.check_output(["pdftotext", "-layout", "-enc", "UTF-8",
                                   str(lookup["first_dividend_cninfo_original"][1]), "-"]).decode("utf8")
    compact = "".join(doc.split())
    for phrase in ("每10股派1.200000元","2022年3月30日","除权除息日为：2022年3月31日",
                   "现金红利将于2022年3月31日", "先进先出","本年度不送红股","暂不扣缴个人所得税"):
        assert phrase in compact
    return (words_by_column(lookup["csrc_2021q3_table"][1]), lookup["csrc_2021q3_table"][0]["sha256"],
            len(attempts), len({r["sha256"] for r in attempts}))


def pretrade(price, adv, remaining, allowed):
    intended = int(CASH/(30*price*100))*100 if allowed else 0
    estimate = (price*D("1.001")).quantize(D(".01"), rounding=ROUND_CEILING)
    permitted = []
    for q in range(0, intended+1, 100):
        gross = estimate*q
        commission, transfer = buy_charges(gross, "2022-02-08")
        debit = gross + commission + transfer
        if debit <= remaining and gross <= adv/100:
            permitted.append((q, gross, commission, transfer, debit))
    return intended, estimate, permitted[-1]


def verify(output, private):
    public, static = ROOT/"reports/m14_sources", ROOT/"runs/m14_feasibility_v1/targets"
    binding = read(output/"PROVENANCE.json")
    config_path = ROOT/"configs/m14_lowvol_feasibility.json"
    config = read(config_path)
    assert digest(config_path) == binding["config_sha256"] == "c9fcc596a52bdd6c3edd394b743f63e4b88946ede67dbb1259817fd4ae4e414c"
    for filename, hash_value in binding["artifact_sha256"].items():
        assert digest(output/filename) == hash_value
    for filename, hash_value in binding["code_sha256"].items():
        assert digest(ROOT/filename) == hash_value
    assert digest(public/"ARTIFACTS.json") == binding["source_artifacts_sha256"]
    src = read(public/"ARTIFACTS.json")
    for folder, category in ((private,"private"),(public,"public")):
        for name, raw_hash in src[category].items():
            assert digest(folder/name) == raw_hash
    assert digest(static/"RAW_TARGETS.csv") == src["raw_target_sha256"]
    assert digest(static/"STATIC_PROVENANCE.json") == binding["static_provenance_sha256"]
    original_groups, pdf_hash, receipt_count, distinct_objects = sources(public, private)
    summary = read(output/"SUMMARY.json")
    assert summary["completed_stock_accounts"] == summary["stock_fills"] == 0
    assert summary["full_window_comparison"] is None and not summary["first_two_rebalances_reconciled"]
    assert summary["main_engine_cash_prefix_calls"] == summary["actual_admission_attempts"] == 2
    assert not summary["holdout_open"] and not summary["paper_live"]
    raw_seats = keys(static/"RAW_TARGETS.csv","arm month code")
    checkpoints = keys(output/"CHECKPOINT_TARGETS.csv","arm month code")
    assert set(checkpoints) == {k for k in raw_seats if k[1] in MONTHS} and len(checkpoints) == 120
    assert len({code for _, _, code in checkpoints}) == 59
    intents = keys(output/"OPENING_INTENTS.csv","arm code")
    redacted = keys(output/"OPENING_INTENTS_PUBLIC.csv","arm code")
    assert set(intents) == set(redacted) == {(a,c) for a,m,c in checkpoints if m==MONTHS[0]}
    for k,row in redacted.items():
        assert all(row[f] == intents[k][f] for f in row)
        assert not {"reference_close","reservation_quote","adv20"} & set(row)
    assert {"OPENING_INTENTS.csv","PRIVATE_QUOTE_INPUTS.csv"} <= set(binding["private_files"])
    industry = keys(private/"INDUSTRY.csv","arm month code")
    quote_input = keys(output/"PRIVATE_QUOTE_INPUTS.csv","arm month code")
    assert set(quote_input) == set(checkpoints)
    prefix = keys(output/"CASH_PREFIX.csv","arm date")
    timeline = keys(output/"ACCOUNT_STATUS.csv","arm date")
    blockers = keys(output/"BLOCKERS.csv","arm code date gate")
    exits = keys(output/"POTENTIAL_EXITS.csv","arm code")
    calendar_path = ROOT/config["calendar"]
    assert digest(calendar_path) == config["input_hashes"]["calendar"]
    days = read(calendar_path)["trading_dates"]
    clock = schedule(days)
    assert [clock[m] for m in MONTHS] == [("2022-01-28","2022-02-07","2022-02-08"),
                                          ("2022-02-28","2022-03-01","2022-03-02")]
    initial = days[days.index("2022-01-28"):days.index("2022-02-08")]
    window = days[days.index("2022-01-28"):days.index("2023-12-29")+1]
    assert set(prefix) == {(a,d) for a in ARMS for d in initial}
    assert set(timeline) == {(a,d) for a in ARMS for d in window}
    for (a, day), r in timeline.items():
        if day in initial:
            p = prefix[a,day]
            assert all(D(p[k]) == CASH for k in ("cash","cash_available","cash_total","cash_withdrawable","nav"))
            assert all(D(p[k]) == 0 for k in ("holdings_value","cash_reserved","receivables","dividend_tax_payable","dividend_tax_paid"))
            assert D(r["nav"]) == D(r["cash"])+D(r["holdings_value"]) == CASH and D(r["fees"]) == 0
        else:
            assert r["status"] == "NOT_SIMULATED_ADMISSION_BLOCK"
            assert all(r[k] == "" for k in ("cash","holdings_value","nav","fees"))
    db_path = ROOT/config["source_m12"]/"quotes.sqlite"
    assert digest(db_path) == config["input_hashes"]["m12_sqlite"]
    confirmed, expected_gates, expected_exits = {}, set(), set()
    with closing(sqlite3.connect(db_path.resolve().as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
        for arm in ARMS:
            available = CASH
            totals = Counter()
            first_month = {}
            for month in MONTHS:
                day, release, trade = clock[month]
                subset = {k[2]:row for k,row in checkpoints.items() if k[:2] == (arm,month)}
                assert len(subset) == 30
                ordered = sorted(subset, key=lambda c: int(raw_seats[arm,month,c]["priority_rank"]))
                group_count = Counter()
                for ix, code in enumerate(ordered,1):
                    key = (arm, month, code)
                    cpt, mapping = subset[code], industry[key]
                    group, page = original_groups[code[3:]]
                    assert (mapping["industry"],int(mapping["pdf_page"])) == (group,page)
                    assert mapping["snapshot_quarter"] == "2021Q3" and mapping["source_hash"] == pdf_hash
                    assert mapping["available_at"] == "2021-11-11T21:00:00+08:00" and day <= mapping["valid_until"]
                    group_count[group] += 1
                    assert (cpt["anchor"],cpt["release"],cpt["execution"]) == (day,release,trade)
                    assert int(cpt["priority_rank"]) == ix and group_count[group] <= 6
                    assert isclose(float(cpt["risk_target_weight"]),1/30)
                    history = days[days.index(day)-19:days.index(day)+1]
                    bars = [db.execute("SELECT close,amount,adjustflag FROM quotes WHERE code=? AND date=?",
                                       (code,d)).fetchone() for d in history]
                    assert len(bars) == 20 and all(b and b[2] == 3 for b in bars)
                    close = D(str(bars[-1][0]))
                    adv = sum(D(str(b[1])) for b in bars)/20
                    assert D(quote_input[key]["close"]) == close and isclose(float(quote_input[key]["adv20"]),float(adv),rel_tol=1e-13)
                    if month == "2022-02":
                        assert all(cpt[k] == "" for k in ("actual_prior_quantity","intended_quantity","known_account_nav"))
                        expected_gates.add((arm,code,trade,"PRIOR_ACCOUNT_STATE"))
                        continue
                    row = intents[arm,code]
                    assert row["source_price_date"] == day and row["source_available_at"] == row["decision_at"] == release+"T21:00:00+08:00"
                    assert D(row["reference_close"]) == close and isclose(float(row["adv20"]),float(adv),rel_tol=1e-13)
                    assert row["industry"] == group and row["reservation_basis"].endswith("NOT_EXCHANGE_LIMIT")
                    wanted, estimate, (n, amount, commission, transfer, debit) = pretrade(close,adv,available,True)
                    available -= debit
                    for k, value in dict(desired_quantity=wanted, pretrade_reserved_quantity=n,
                            estimated_commission=commission, estimated_transfer=transfer, pretrade_reserved_cny=debit,
                            reservation_quote=estimate, unreserved_cash_after_intent=available,
                            actual_filled_quantity=0, actual_fee_paid=0).items():
                        assert D(row[k]) == value, (code,k)
                    assert D(cpt["actual_prior_quantity"]) == 0 and D(cpt["intended_quantity"]) == wanted
                    assert D(cpt["known_account_nav"]) == CASH
                    if wanted:
                        for gate in ("HISTORICAL_DAILY_LIMITS","TRADING_EXCEPTION_COVERAGE","HOLDER_EVENT_COVERAGE"):
                            expected_gates.add((arm,code,trade,gate))
                            assert D(blockers[arm,code,trade,gate]["affected_quantity"]) == wanted
                    first_month[code] = wanted
                    totals.update(dict(shares=n,positive=int(n>0),gross=amount,commission=commission,transfer=transfer,reserved=debit))
                if month == "2022-02":
                    for code, qty in first_month.items():
                        if code in subset or not qty:
                            continue
                        expected_exits.add((arm,code))
                        r = exits[arm,code]
                        assert (r["anchor"],r["release"],r["execution"]) == (day,release,trade)
                        assert D(r["target_weight"]) == 0 and D(r["prior_intended_quantity"]) == qty
                        assert all(r[f] == "" for f in ("actual_prior_quantity","actual_sellable_quantity","sell_quantity"))
                        expected_gates.add((arm,code,trade,"PRIOR_ACCOUNT_STATE_POTENTIAL_EXIT"))
            record = next(e for e in summary["attempts"] if e["arm"] == arm)
            assert record["status"] == "BLOCKED_BEFORE_FIRST_FILL" and record["actual_transaction_fees"] == record["filled_orders"] == 0
            assert D(str(record["reserved_intention_total"])) == totals["reserved"]
            assert record["intended_positive_orders"] == totals["positive"]
            assert all(record[k] is None for k in ("period_return","max_drawdown","low_minus_control_net","descriptive_beta_070_difference"))
            confirmed[arm] = {k:str(v) if isinstance(v,D) else v for k,v in totals.items()}
            confirmed[arm]["unreserved_planning_cash"] = str(available)
            assert totals["reserved"]+available == CASH
    assert set(blockers) == expected_gates and set(exits) == expected_exits
    return dict(verified_at_utc=datetime.now(timezone.utc).isoformat(), account_run_sha256=digest(output/"PROVENANCE.json"),
                code_commit=binding["git_commit"], source_manifest_sha256=binding["source_artifacts_sha256"],
                primary_industry_pdf_reconstructed_rows=len(original_groups), original_seats_checked=len(checkpoints),
                distinct_checkpoint_securities=59, pretrade_calculation=confirmed, opening_rows=len(intents),
                per_date_session_count=len(window), known_cash_days_per_arm=2, unknown_days_per_arm=len(window)-2,
                blocker_rows_by_gate=dict(Counter(k[-1] for k in blockers)), contingent_prior_only_exits=len(exits),
                completed_position_transitions=0, completed_accounts=0, net_performance=None, actual_holdings_fifo_audit=None,
                conditional_dividend_terms_checked=True, verified_source_receipts=receipt_count,
                distinct_saved_source_object_digests=distinct_objects,
                reviewer_is_human=False, external_requests_by_reviewer=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accounts", type=Path, default=ROOT/"runs/m14_feasibility_v1/accounts_v2")
    parser.add_argument("--source-root", type=Path, default=Path("F:/QuantTrade/Quant-Research/data/raw_m14"))
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    args.report.write_bytes((json.dumps(verify(args.accounts, args.source_root), indent=2, allow_nan=False)+"\n").encode())
