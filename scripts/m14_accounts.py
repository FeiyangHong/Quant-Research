"""Actual M14 source-gated account attempts and exact blocked-prefix evidence.

No unsupported full-window performance is manufactured. A future source
activation requires reviewed execution wiring, not setting a bypass flag.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from quant_research.execution import run_backtest
from quant_research.m14_account import opening_intents, admission_blockers, risk_targets

CONFIG_SHA = "c9fcc596a52bdd6c3edd394b743f63e4b88946ede67dbb1259817fd4ae4e414c"


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4*1024*1024), b""):
            h.update(block)
    return h.hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def verify(path, value):
    if sha(path) != value:
        raise ValueError("Frozen hash mismatch: " + str(path))


def write(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)+"\n", encoding="utf-8")


def quote_inputs(db, seats, day, days):
    end = days.index(day)
    history = days[end-19:end+1]
    result = {}
    for seat in seats:
        rows = db.execute("SELECT date,close,amount,adjustflag FROM quotes WHERE code=? AND date BETWEEN ? AND ? ORDER BY date",
                          (seat["code"], history[0], history[-1])).fetchall()
        complete = ([r[0] for r in rows] == history and all(r[3] == 3 and r[2] is not None and r[2] >= 0 for r in rows))
        result[seat["code"]] = dict(close=rows[-1][1] if rows and rows[-1][0] == day else None,
            adv20=sum(r[2] for r in rows)/20 if complete else None)
    return result


def run(output, private_root):
    if output.exists():
        raise FileExistsError(output)
    start = datetime.now(timezone.utc).isoformat()
    cfg_path = ROOT / "configs/m14_lowvol_feasibility.json"
    verify(cfg_path,CONFIG_SHA)
    config = read(cfg_path)
    static = ROOT / "runs/m14_feasibility_v1/targets"
    binding = read(static / "STATIC_PROVENANCE.json")
    verify(static / "RAW_TARGETS.csv",binding["artifact_sha256"]["RAW_TARGETS.csv"])
    raw = pd.read_csv(static / "RAW_TARGETS.csv")
    source = ROOT / "reports/m14_sources"
    artifacts = read(source / "ARTIFACTS.json")
    if artifacts["raw_target_sha256"] != binding["artifact_sha256"]["RAW_TARGETS.csv"]:
        raise ValueError("Source selection manifest mismatch")
    for name, value in artifacts["public"].items():
        verify(source/name,value)
    for name,value in artifacts["private"].items():
        verify(private_root/name,value)
    industry = pd.read_csv(private_root/"INDUSTRY.csv",dtype=str).fillna("")
    if industry.duplicated(["month","arm","code"]).any():
        raise ValueError("Conflicting industry mapping")
    events, rules = read(source/"EVENT_COVERAGE.json"),read(source/"RULE_GATE.json")
    # Source discovery is insufficient for ordinary-share account admission.
    # Never silently call the legacy replay path when these facts are missing.
    limits_ok = rules["daily_limit_rules"]["daily_price_limit_up_down_observed"] is True
    exceptions_ok = rules["daily_limit_rules"].get("per_security_exception_coverage_verified") is True
    events_ok = events.get("all_holder_event_categories_complete") is True
    dates_path=ROOT/config["calendar"]
    verify(dates_path,config["input_hashes"]["calendar"])
    days=read(dates_path)["trading_dates"]
    db_path=ROOT/config["source_m12"]/"quotes.sqlite"
    verify(db_path,config["input_hashes"]["m12_sqlite"])
    db=sqlite3.connect(db_path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    intents, blockers, checkpoints, quote_rows, prefixes, timelines, attempts, exits = [], [], [], [], [], [], [], []
    try:
        for arm in config["arms"]:
            for month in config["first_two_rebalances"]:
                selected=raw.loc[raw.month.eq(month)&raw.arm.eq(arm)].sort_values("priority_rank")
                if len(selected)!=30 or not selected.anchor_status.eq("KNOWN_FROZEN_M13_GROUPS").all():
                    raise ValueError("Original fixed checkpoint target unknown")
                day,release,execution=(str(selected.iloc[0][k]) for k in ("anchor_date","release_date","earliest_trade_date"))
                expected=days[days.index(day):days.index(day)+3]
                if [day,release,execution]!=expected:
                    raise ValueError("Checkpoint timing mismatch")
                mapping=industry.loc[industry.month.eq(month)&industry.arm.eq(arm)].set_index("code").to_dict("index")
                seats=[dict(arm=arm,code=r.code,priority_rank=int(r.priority_rank),
                            order_id=f"M14_{arm}_{month}_{r.code}") for r in selected.itertuples()]
                quotes=quote_inputs(db,seats,day,days)
                quote_rows.extend(dict(arm=arm,month=month,code=code,anchor=day,**q) for code,q in quotes.items())
                if month=="2022-01":
                    planned=opening_intents(seats,quotes,mapping,anchor=day,release=release,execution=execution)
                    missing=admission_blockers(planned,limits_observed=limits_ok,
                        exception_coverage=exceptions_ok,holder_event_coverage=events_ok)
                    if not missing:
                        raise RuntimeError("Admission facts changed: freeze reviewed main-account execution binding before full run; no replay bypass")
                    blocked_ids={r["order_id"] for r in missing}
                    for r in planned:
                        r["admission_status"]="BLOCKED_REQUIRED_EVIDENCE" if r["order_id"] in blocked_ids else r["intent_status"]
                    intents.extend(planned)
                    blockers.extend(missing)
                    prefix_days=[d for d in days if day<=d<execution]
                    dataset=dict(calendar=prefix_days,
                        instruments=pd.DataFrame(columns=["instrument_id","available_at"]),
                        bars=pd.DataFrame(columns=["date","instrument_id","available_at"]),
                        actions=pd.DataFrame(),tax_rules=pd.DataFrame(),
                        manifest=dict(synthetic=False,data_origin="REAL",purpose="M14_KNOWN_INITIAL_CASH_PREFIX"))
                    result=run_backtest(dataset,[],config["capital"],start_date=day)
                    if not result["fills"].empty or not result["nav"].nav.eq(100000).all():
                        raise ValueError("Initial cash prefix mismatch")
                    prefixes.extend(dict(arm=arm,status="VERIFIED_INITIAL_CASH_PREFIX_NOT_COMPLETED_ACCOUNT",**r)
                                    for r in result["nav"].to_dict("records"))
                    for d in (d for d in days if day<=d<=config["account_end"]):
                        timelines.append(dict(arm=arm,date=d,status="CASH_PREFIX_VERIFIED" if d<execution else "NOT_SIMULATED_ADMISSION_BLOCK",
                            nav=100000 if d<execution else None,cash=100000 if d<execution else None,
                            holdings_value=0 if d<execution else None,fees=0 if d<execution else None))
                    attempts.append(dict(arm=arm,status="BLOCKED_BEFORE_FIRST_FILL",initial_cash=100000,
                        account_start=day,last_verified_date=release,first_blocked_date=execution,
                        intended_positive_orders=sum((r["desired_quantity"] or 0)>0 for r in planned),
                        reserved_intention_total=sum(r["pretrade_reserved_cny"] or 0 for r in planned),
                        filled_orders=0,actual_transaction_fees=0,period_return=None,max_drawdown=None,
                        low_minus_control_net=None,descriptive_beta_070_difference=None))
                    checkpoints.extend(dict(arm=arm,month=month,anchor=day,release=release,execution=execution,
                        code=r["code"],priority_rank=r["priority_rank"],risk_target_weight=r["risk_target_weight"],
                        known_account_nav=100000,actual_prior_quantity=0,intended_quantity=r["desired_quantity"],
                        target_status=r["admission_status"]) for r in planned)
                else:
                    # Do not reset the blocked account to cash for the second checkpoint.
                    for r in risk_targets(seats,mapping,day):
                        checkpoints.append(dict(arm=arm,month=month,anchor=day,release=release,execution=execution,
                            code=r["code"],priority_rank=r["priority_rank"],risk_target_weight=r["risk_target_weight"],
                            known_account_nav=None,actual_prior_quantity=None,intended_quantity=None,
                            target_status="NOT_DERIVABLE_PRIOR_ACCOUNT_BLOCK"))
                        blockers.append(dict(arm=arm,code=r["code"],date=execution,anchor=day,order_id=r["order_id"],
                            gate="PRIOR_ACCOUNT_STATE",missing_fields="prior_positions|cash|receivables|NAV",
                            affected_quantity=None,affected_balance="rebalance_delta|sellable_FIFO|buy_cash",
                            resolution="Close the original February8 account path; do not inject fresh capital"))
                    current_codes={r["code"] for r in seats}
                    for before in (r for r in intents if r["arm"]==arm and
                                   r["code"] not in current_codes and (r["desired_quantity"] or 0)>0):
                        exit_id=f"M14_{arm}_{month}_{before['code']}_POTENTIAL_EXIT"
                        exits.append(dict(arm=arm,code=before["code"],anchor=day,release=release,execution=execution,
                            order_id=exit_id,target_weight=0,prior_intended_quantity=before["desired_quantity"],
                            actual_prior_quantity=None,actual_sellable_quantity=None,sell_quantity=None,
                            status="CONTINGENT_EXIT_IF_ORIGINAL_INTENT_FILLED; ACTUAL_PRIOR_STATE_UNKNOWN"))
                        blockers.append(dict(arm=arm,code=before["code"],date=execution,anchor=day,order_id=exit_id,
                            gate="PRIOR_ACCOUNT_STATE_POTENTIAL_EXIT",missing_fields="prior_positions|sellable_FIFO|locked_shares|rights",
                            affected_quantity=None,affected_balance="contingent_sale_cash|remaining_shares|dividend_tax",
                            resolution="Reconcile original first-fill and intervening rights; target zero is not proof of sale"))
    finally:
        db.close()
    output.mkdir(parents=True,exist_ok=False)
    public_fields=("arm","code","order_id","priority_rank","decision_anchor","decision_at","execution_date",
        "industry","risk_target_weight","desired_quantity","pretrade_reserved_quantity","pretrade_reserved_cny",
        "estimated_commission","estimated_transfer","actual_filled_quantity","actual_fee_paid","admission_status",
        "reference_basis","reservation_basis")
    public_intents=[{k:r[k] for k in public_fields} for r in intents]
    frames={"OPENING_INTENTS.csv":intents,"OPENING_INTENTS_PUBLIC.csv":public_intents,
            "BLOCKERS.csv":blockers,"CHECKPOINT_TARGETS.csv":checkpoints,"POTENTIAL_EXITS.csv":exits,
            "CASH_PREFIX.csv":prefixes,"ACCOUNT_STATUS.csv":timelines,"PRIVATE_QUOTE_INPUTS.csv":quote_rows}
    for name,rows in frames.items():
        pd.DataFrame(rows).to_csv(output/name,index=False,lineterminator="\n")
    summary=dict(study_id=config["study_id"],actual_admission_attempts=2,main_engine_cash_prefix_calls=2,
        completed_stock_accounts=0,stock_fills=0,first_two_rebalances_reconciled=False,
        attempts=attempts,continuation="STOP_AT_SPECIFIC_UNRESOLVED_SOURCE_DEPENDENCIES",
        full_window_comparison=None,source_boundaries=events["unverified_categories"],
        preliminary_industry_first_two="LATEST_AVAILABLE_CSRC2012_SNAPSHOT_NOT_TRUE_CONTEMPORARY_OPERATIONS",
        period="2022-01-28/2023-12-29",holdout_open=False,paper_live=False)
    write(output/"SUMMARY.json",summary)
    code=["scripts/m14_accounts.py","src/quant_research/m14_account.py","src/quant_research/execution.py"]
    provenance=dict(started_at=start,completed_at=datetime.now(timezone.utc).isoformat(),
        git_commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
        config_sha256=CONFIG_SHA,static_provenance_sha256=sha(static/"STATIC_PROVENANCE.json"),
        source_artifacts_sha256=sha(source/"ARTIFACTS.json"),source_artifacts=artifacts,
        code_sha256={p:sha(ROOT/p) for p in code},
        artifact_sha256={p:sha(output/p) for p in [*frames,"SUMMARY.json"]},
        private_files=["PRIVATE_QUOTE_INPUTS.csv","OPENING_INTENTS.csv"],ordinary_compute_workers=1,
        revision="M14_ACCOUNT_DEPENDENCY_AUDIT_V2",
        supersedes="accounts v1: omitted five prior-only possible exits; original outputs retained unchanged")
    write(output/"PROVENANCE.json",provenance)
    print(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=ROOT/"runs/m14_feasibility_v1/accounts")
    parser.add_argument("--private-source-root",type=Path,default=Path("F:/QuantTrade/Quant-Research/data/raw_m14"))
    args=parser.parse_args()
    run(args.output,args.private_source_root)
