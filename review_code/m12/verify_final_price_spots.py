"""Three fixed final-only Decimal cases; no outcome search or producer calls."""
import argparse
import csv
from decimal import Decimal, localcontext
import hashlib
import json
import math
from pathlib import Path
import sqlite3

ROOT=Path(__file__).resolve().parents[2]
CASE_MONTHS=("2018-07","2022-07","2017-03")
CODE="sz.000001"


def read(path):return json.loads(Path(path).read_bytes())
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def require(value,reason):
    if not value:raise ValueError(reason)
def number(value):return None if value in (None,"") else Decimal(str(value))


def verify(results,source):
    results,source=Path(results).resolve(),Path(source).resolve()
    require(read(results/"RUN_STATUS.json")["status"]=="COMPLETE","No intermediate price computation")
    calendar=ROOT/"tests/fixtures/m5_verified_calendar_2015_2024.json"
    require(digest(calendar)=="d2975e5273586d38907a6cb0784a70d0b92261d57cca54cb9015539809538103","Wrong calendar")
    days=read(calendar)["trading_dates"];anchors={d[:7]:i for i,d in enumerate(days)}
    connection=sqlite3.connect((results/"quotes.sqlite").as_uri()+"?mode=ro",uri=True)
    connection.row_factory=sqlite3.Row
    rows={r["date"]:dict(r)for r in connection.execute("SELECT * FROM quotes WHERE code=? ORDER BY date",(CODE,))}
    connection.close()
    observed={}
    with (results/"OBSERVATIONS.csv").open(newline="",encoding="utf-8")as stream:
        for row in csv.DictReader(stream):
            if row["code"]==CODE and row["month"]in CASE_MONTHS:observed[row["month"]]=row
            if len(observed)==3:break
    require(set(observed)==set(CASE_MONTHS),"Fixed cases missing; do not replace them")
    result=[];source_dates=set()
    with localcontext()as context:
        context.prec=60
        for month in CASE_MONTHS:
            i=anchors[month];lo=i+2;hi=i+21;dep=days[i-125:i-20]
            missing=[day for day in dep if day not in rows]
            invalid=[day for day in dep if day in rows and (rows[day]["adjustflag"]!=3 or
                     any(number(rows[day][f]) is None or number(rows[day][f])<=0 for f in ("close","preclose")))]
            expected=None if missing or invalid else sum((number(rows[d]["close"])/number(rows[d]["preclose"])).ln()for d in dep)
            actual=number(observed[month]["f10"])
            require((actual is None)==(expected is None),"F10 missingness differs: "+month)
            if expected is not None:require(abs(float(actual-expected))<=2e-12,"Decimal F10 disagreement")
            label_days=days[lo:hi+1];label_missing=[d for d in label_days if d not in rows]
            expected_label=None
            if not label_missing:
                needed=[(days[lo],"open"),(days[lo],"close")]+[(d,f)for d in days[lo+1:hi+1]for f in("close","preclose")]
                valid=all(number(rows[d][f])is not None and number(rows[d][f])>0 for d,f in needed)
                valid=valid and all(rows[d]["adjustflag"]==3 and rows[d]["tradestatus"]in(0,1)and rows[d]["isST"]in(0,1)for d in label_days)
                valid=valid and rows[days[lo]]["tradestatus"]==rows[days[hi]]["tradestatus"]==1
                if valid:
                    product=number(rows[days[lo]]["close"])/number(rows[days[lo]]["open"])
                    for day in days[lo+1:hi+1]:product*=number(rows[day]["close"])/number(rows[day]["preclose"])
                    expected_label=product-1
            actual_label=number(observed[month]["label_return"])
            require((actual_label is None)==(expected_label is None),"Label missingness differs: "+month)
            if expected_label is not None:require(abs(float(actual_label-expected_label))<=2e-12,"Decimal label disagreement")
            source_dates.update([dep[0],dep[-1],days[lo],days[hi]])
            result.append(dict(code=CODE,month=month,anchor=days[i],f10_dependency_start=dep[0],f10_dependency_end=dep[-1],
                f10_missing_dates=missing,f10_invalid_dates=invalid,expected_f10_decimal=str(expected)if expected is not None else None,
                actual_f10=float(actual)if actual is not None else None,label_start=days[lo],label_end=days[hi],
                label_missing_dates=label_missing,expected_label_decimal=str(expected_label)if expected_label is not None else None,
                actual_label=float(actual_label)if actual_label is not None else None,pair_status=observed[month]["pair_status"],
                label_status=observed[month]["label_status"]))
    receipt=read(source/"SOURCE_RECEIPT.json");indexpath=source/receipt["artifact_index_path"]
    require(digest(indexpath)==receipt["artifact_index_sha256"],"Source index hash mismatch")
    index=read(indexpath);original_checks=[]
    for day in sorted(source_dates):
        ref=index["queries"]["daily_"+day];path=source/ref["manifest_path"]
        require(digest(path)==ref["sha256"],"Source manifest hash mismatch")
        entry=read(path)
        if entry["status"]!="SUCCESS":
            original_checks.append(dict(date=day,status=entry["status"],checked=False));continue
        rawpath=source/entry["raw_path"];require(digest(rawpath)==entry["sha256"],"Original hash mismatch")
        payload=read(rawpath);matches=[dict(zip(payload["fields"],r))for r in payload["rows"]if r[payload["fields"].index("code")]==CODE]
        require(len(matches)==1 and day in rows,"Fixed original row absent/duplicated")
        for field in("open","close","preclose","adjustflag","tradestatus","isST"):
            require(number(matches[0][field])==number(rows[day][field]),"Original/SQLite mismatch: "+day+field)
        original_checks.append(dict(date=day,status="MATCH",checked=True,raw_sha256=entry["sha256"]))
    return dict(status="PASS_FIXED_DECIMAL_SPOTS",source_receipt_sha256=digest(source/"SOURCE_RECEIPT.json"),
        cases=result,original_row_checks=original_checks,source_requests=0,additional_intervals=0,
        scope="Two fixed calendar arithmetic cases plus one fixed gap case; raw-row spot checks, not all original rows")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--results",required=True);p.add_argument("--source",required=True)
    a=p.parse_args();print(json.dumps(verify(a.results,a.source),ensure_ascii=False,indent=2,allow_nan=False))
