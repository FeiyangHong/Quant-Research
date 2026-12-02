"""Small non-author scheduler checks; invented quotes, no real outcomes."""
import importlib
import json
from pathlib import Path
import sqlite3
import sys

import pytest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"scripts"))
m=importlib.import_module("m12_continue_run")


def fixture(tmp_path,bad=False):
    config=json.loads((ROOT/"configs/m12_continuation.json").read_bytes())
    dates=json.loads((ROOT/config["calendar"]).read_bytes())["trading_dates"]
    codes=["sz.000004","sz.000001","sz.000003","sz.000002"]
    config["identity_status_by_code"]={c:"KNOWN_IDENTITY"for c in codes}
    members={f"{year}-{month:02d}":set(codes)for year in range(2016,2025)for month in range(1,13)}
    database=tmp_path/"invented.sqlite"
    connection=sqlite3.connect(database)
    connection.execute("CREATE TABLE quotes(date TEXT,code TEXT,open REAL,high REAL,low REAL,close REAL,preclose REAL,volume REAL,amount REAL,adjustflag REAL,tradestatus REAL,isST REAL)")
    for index,code in enumerate(codes):
        for date in dates[:10+index]:
            connection.execute("INSERT INTO quotes VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(date,code,100,100,100,100,100,400000,40000000,1 if bad and code=="sz.000003" else 3,1,0))
    connection.commit();connection.close()
    return database,codes,dates,members,config


def test_actual_four_spawn_yields_original_order_all_grid_rows_and_no_imputed_pairs(tmp_path):
    database,codes,dates,members,config=fixture(tmp_path)
    results=list(m.iter_code_observations(database,codes,dates,members,config,[],workers=4))
    assert [coverage["code"]for _,coverage in results]==sorted(codes)
    for frame,coverage in results:
        assert len(frame)==108 and frame["month"].nunique()==108
        assert set(frame.code)=={coverage["code"]}
        assert coverage["raw_rows"]==10+codes.index(coverage["code"])
        assert frame.f10.isna().all() and coverage["paired_months"]==0
        assert not frame.pair_status.eq("PAIRED").any()


def test_worker_source_error_propagates_instead_of_silently_skipping_identity(tmp_path):
    database,codes,dates,members,config=fixture(tmp_path,bad=True)
    with pytest.raises(ValueError,match="raw adjustflag=3"):
        list(m.iter_code_observations(database,codes,dates,members,config,[],workers=4))


def test_duplicate_identity_and_more_than_four_workers_refused_without_spawn():
    with pytest.raises(ValueError,match="Duplicate"):
        list(m.iter_code_observations("unopened",["sz.000001"]*2,[],{}, {},[],workers=4))
    with pytest.raises(ValueError,match="one through four"):
        list(m.iter_code_observations("unopened",[],[],{}, {},[],workers=5))
