"""Independent local-replace fault oracles; never provider calls or real IC."""
import importlib
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import pytest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"scripts"))
m=importlib.import_module("m12_continue_collect")


def test_transient_replace_lock_retries_local_write_only(tmp_path,monkeypatch):
    target=tmp_path/"SOURCE_RECEIPT.json"
    target.write_text('{"source_attempts":1965}',encoding="utf-8")
    original=m.os.replace; calls=[]; delays=[]
    def replacement(source,destination):
        calls.append((str(source),str(destination)))
        assert json.loads(target.read_bytes())["source_attempts"]==1965
        if len(calls)<3:raise PermissionError("invented temporary read lock")
        return original(source,destination)
    monkeypatch.setattr(m.os,"replace",replacement)
    monkeypatch.setattr(m.time,"sleep",delays.append)
    m.atomic_json(target,{"source_attempts":1966,"saved_response_bytes":823889729})
    assert json.loads(target.read_bytes())["source_attempts"]==1966
    assert len(calls)==3 and delays==[.05,.1]
    retries=[json.loads(line)for line in (tmp_path/"LOCAL_IO_RETRIES.jsonl").read_text().splitlines()]
    assert len(retries)==2 and all(x["operation"]=="os.replace"for x in retries)
    assert not(tmp_path/"REQUESTS.jsonl").exists()


def test_persistent_replace_lock_is_finite_and_preserves_prior_receipt(tmp_path,monkeypatch):
    target=tmp_path/"SOURCE_RECEIPT.json";prior=b'{"source_attempts":1965}'
    target.write_bytes(prior);calls=[];delays=[]
    def replacement(source,destination):
        calls.append(1);raise PermissionError("invented persistent read lock")
    monkeypatch.setattr(m.os,"replace",replacement)
    monkeypatch.setattr(m.time,"sleep",delays.append)
    with pytest.raises(PermissionError):m.atomic_json(target,{"source_attempts":1966})
    assert target.read_bytes()==prior
    assert len(calls)==7 and delays==[.05,.1,.2,.4,.8,1.6]
    assert not(tmp_path/"REQUESTS.jsonl").exists()


def test_recovery_candidate_set_cannot_include_terminal_failures_or_successes():
    config=json.loads((ROOT/"configs/m12_continuation.json").read_bytes())
    dates=[f"2020-01-{d:02d}"for d in range(1,9)]
    plan=[{"kind":"daily","date":day}for day in dates]
    states=["SUCCESS","FAILED","INTERRUPTED","ISOLATED_EXHAUSTED","NOT_ATTEMPTED",
            "RESPONSE_REJECTED","BUDGET_STOP","NOT_ATTEMPTED"]
    records={"daily_"+day:{"query":query,"status":state}for day,query,state in zip(dates,plan,states)}
    slots=m.shard_plan(plan,records,config)
    actual=[m.base.query_id(query)for slot in slots for query in slot]
    assert actual==["daily_2020-01-05","daily_2020-01-08"]
    assert slots[0]==slots[1]==[]
    assert slots[2]==[plan[4]] and slots[3]==[plan[7]]


def test_absolute_deadline_does_not_restart_with_new_process(tmp_path,monkeypatch):
    class Clock(datetime):
        current=datetime(2026,12,1,21,10,45,203642,tzinfo=timezone.utc)
        @classmethod
        def now(cls,tz=None):return cls.current
    monkeypatch.setattr(m,"datetime",Clock)
    deadline="2026-12-01T21:10:46.203642+00:00"
    assert m.remaining_wall_seconds(deadline,14400)==1.
    Clock.current=datetime(2026,12,1,21,10,46,203642,tzinfo=timezone.utc)
    with pytest.raises(ValueError,match="deadline has passed"):
        m.remaining_wall_seconds(deadline,14400)
    state={"absolute_deadline":deadline,
        "used":{"source_attempts":1965,"send_msg":1834,"connect":131,"saved_response_bytes":823889729},
        "limits":{"source_attempts":3192,"saved_response_bytes":3221225472}}
    receipt=m.Coordinator(tmp_path,state)
    with pytest.raises((ValueError,m.base.BudgetStop)):
        receipt.before_worker(0,"send_msg",{"kind":"login"})
    assert receipt.state["used"]["source_attempts"]==1965


def test_another_parent_cannot_restart_same_recovery_budget(tmp_path):
    prior=tmp_path/"source"/"continuation_v1"/"SOURCE_RECEIPT.json"
    expected=tmp_path/"source"/"continuation_recovery_v1"
    assert m.recovery_output(prior,expected)==expected.resolve()
    with pytest.raises(ValueError):
        m.recovery_output(prior,tmp_path/"second"/"continuation_recovery_v1")
