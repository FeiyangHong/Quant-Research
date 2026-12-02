"""Invented final archives test the independent reader, never real results."""
import csv
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT=Path(__file__).with_name("verify_partial_outputs.py")
spec=importlib.util.spec_from_file_location("independent_partial_output_oracle",SCRIPT)
oracle=importlib.util.module_from_spec(spec); spec.loader.exec_module(oracle)


def write_csv(path, rows):
    with path.open("w",newline="",encoding="utf-8") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)


def write_json(path,value):
    path.write_text(json.dumps(value,allow_nan=False),encoding="utf-8")


def rehash(folder):
    names=["OBSERVATIONS.csv","MONTHLY_IC.csv","PARTITION_COVERAGE.csv","SUMMARY.json",
           "RUN_STATUS.json","PROVENANCE.json","DATA_AUDIT.json"]
    write_json(folder/"ARTIFACT_HASHES.json",{name:oracle.file_hash(folder/name)for name in names})


@pytest.fixture
def fake_archive(tmp_path):
    days=oracle.read_json(oracle.ROOT/"tests/fixtures/m5_verified_calendar_2015_2024.json")["trading_dates"]
    anchors={d[:7]:i for i,d in enumerate(days)}
    codes=[f"sz.{i:06d}"for i in range(1,9)]+["sz.302132"]
    coverage=[dict(query_id="daily_"+d,kind="daily",date=d,status="ISOLATED_EXHAUSTED"if d=="2017-01-26"else"SUCCESS",
                   row_count=None if d=="2017-01-26"else 9)for d in days]
    coverage += [dict(query_id="universe_"+days[anchors[m]],kind="universe",date=days[anchors[m]],
                     status="FAILED"if m=="2019-06"else"SUCCESS",row_count=None if m=="2019-06"else 9)for m in oracle.MONTHS]
    counts={"SUCCESS":2537,"ISOLATED_EXHAUSTED":1,"FAILED":1}
    observations=[];monthly=[];ics=[]
    for index,month in enumerate(oracle.MONTHS):
        i=anchors[month];member_known=month!="2019-06";boundary=month in {"2021-12","2024-12"};constant=month=="2018-03"
        label_status="PURGED_CROSS_PERIOD"if month=="2021-12"else"CENSORED_HOLDOUT"if month=="2024-12"else"VALID"
        n_pairs=8 if member_known and not boundary else 0
        ic=None if n_pairs<8 or constant else (1. if index%2==0 else -1.)
        status="INSUFFICIENT_PAIRS"if n_pairs<8 else"CONSTANT_SIGNAL_OR_LABEL"if constant else"VALID"
        ics.append(ic)
        for j,code in enumerate(codes):
            eligible=member_known and j<8;paired=eligible and not boundary
            observations.append(dict(month=month,code=code,period="development"if month<="2021-12"else"validation",
                anchor_date=days[i],release_date=days[i+1]if i+1<len(days)else"",
                label_open_date=days[i+2]if i+2<len(days)else"",label_close_date=days[i+21]if i+21<len(days)else"",
                eligibility_version=oracle.VERSION,eligibility_status="ELIGIBLE"if eligible else"UNKNOWN",
                label_status=label_status,pair_status="PAIRED"if paired else label_status if eligible else"FEATURE_UNKNOWN",
                membership_status="MEMBER"if member_known else"UNKNOWN_MEMBERSHIP",
                identity_status="KNOWN_IDENTITY"if j<8 else"UNKNOWN_IDENTITY",
                f10=1 if constant else j+1,label_return=(j+1)*(1 if index%2==0 else-1)if not boundary else None))
        monthly.append(dict(month=month,n_pairs=n_pairs,rank_ic=ic,ic_status=status,
            signal_unique=0 if not n_pairs else 1 if constant else 8,label_unique=8 if n_pairs else 0,
            n_sample=9,n_eligible=8 if member_known else 0,n_unknown=1 if member_known else 9,n_ineligible=0,
            n_not_historical_member=0,n_identity_unknown=1,n_membership_unknown=0 if member_known else 9,
            n_observed_member_rows=9 if member_known else 0,n_labels_valid=0 if boundary else 9,
            n_historical_members=9 if member_known else None))
    total=sum(row["n_pairs"]for row in monthly)
    summary=dict(analysis_id=oracle.ANALYSIS,eligibility_version=oracle.VERSION,purpose="PRICE_SIGNAL_RESEARCH_NOT_ACCOUNT_PERFORMANCE",
        real_accounts=0,independent_exchange_pit_certification=False,partition_status_counts=counts,
        instruments=codes,observation_count=972,month_count=108,synthetic_fixture_only=True,
        periods={"development":{"bootstrap":oracle.independent_interval(ics[:72])},
                 "validation":{"bootstrap":oracle.independent_interval(ics[72:])}})
    write_csv(tmp_path/"OBSERVATIONS.csv",observations);write_csv(tmp_path/"MONTHLY_IC.csv",monthly)
    write_csv(tmp_path/"PARTITION_COVERAGE.csv",coverage)
    write_json(tmp_path/"SUMMARY.json",summary)
    write_json(tmp_path/"RUN_STATUS.json",dict(status="COMPLETE",real_accounts=0,observation_count=972,month_count=108,
        total_eligible_pairs=total,actual_price_research_runs=1))
    write_json(tmp_path/"PROVENANCE.json",dict(real_accounts=0,holdout_open=False,paper_live=False,calendar_sha256=oracle.CALENDAR_HASH))
    write_json(tmp_path/"DATA_AUDIT.json",dict(partition_status_counts=counts));rehash(tmp_path)
    return tmp_path


def test_independent_rank_and_interval_hand_answers():
    assert oracle.independent_rank(list(range(8)),list(range(7,-1,-1)))["rank_ic"]==pytest.approx(-1)
    assert oracle.independent_rank([1]*8,list(range(8)))["ic_status"]=="CONSTANT_SIGNAL_OR_LABEL"
    assert oracle.independent_rank(list(range(7)),list(range(7)))["rank_ic"]is None
    result=oracle.independent_interval([.25]*12+[None]*60)
    assert result["n_months"]==72 and result["n_missing_months"]==60
    assert result["mean"]==result["ci_low"]==result["ci_high"]==.25
    assert result["n_valid_draws"]+result["n_undefined_draws"]==5000
    insufficient=oracle.independent_interval([1.]*11+[None]*25)
    assert insufficient["ci_low"]is None and insufficient["n_months"]==36
    with pytest.raises(ValueError,match="Original 72/36"):
        oracle.independent_interval([.25]*12)  # dropping missing months is forbidden
    assert oracle.percentile([0.,10.],.025)==.25


def test_complete_synthetic_derived_archive_with_unknowns_passes(fake_archive):
    result=oracle.verify(fake_archive)
    assert result["observations"]==972 and result["registered_partitions"]==2539
    assert result["independent_intervals"]["development"]["n_months"]==72
    assert result["independent_intervals"]["validation"]["n_months"]==36


@pytest.mark.parametrize("mutation,reason",[("monthly","Numeric mismatch"),("partition","denominator missing"),
    ("grid","lost monthly grid"),("unknown","Unknown identity/member"),("interval","Interval setting/count mismatch"),
    ("holdout","Closed boundary")])
def test_hash_consistent_semantic_tampering_is_rejected(fake_archive,mutation,reason):
    folder=fake_archive
    if mutation in {"monthly","partition","grid","unknown"}:
        filename={"monthly":"MONTHLY_IC.csv","partition":"PARTITION_COVERAGE.csv",
                  "grid":"OBSERVATIONS.csv","unknown":"OBSERVATIONS.csv"}[mutation]
        with (folder/filename).open(newline="",encoding="utf-8") as stream:rows=list(csv.DictReader(stream))
        if mutation=="monthly":rows[0]["rank_ic"]="0.123"
        elif mutation=="partition":rows.pop()
        elif mutation=="grid":rows.pop()
        else:
            row=next(r for r in rows if r["pair_status"]=="PAIRED");row["identity_status"]="UNKNOWN_IDENTITY"
        write_csv(folder/filename,rows)
    else:
        filename="SUMMARY.json"if mutation=="interval"else"PROVENANCE.json";value=oracle.read_json(folder/filename)
        if mutation=="interval":value["periods"]["development"]["bootstrap"]["n_months"]=70
        else:value["holdout_open"]=True
        write_json(folder/filename,value)
    rehash(folder)
    with pytest.raises(ValueError,match=reason):oracle.verify(folder)
