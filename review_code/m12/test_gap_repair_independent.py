"""Non-author offline regression checks using public partition metadata and invented events."""
import copy
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import m12_gap_collect as collector
import m12_continue_run as research


def table(name):
    with (ROOT / "reports/m12_continuation" / name).open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def identifier(query):
    return query["kind"] + "_" + query["date"]


def test_schedule_is_exact_old_missing_set_in_calendar_dependency_order():
    partitions = table("PARTITION_COVERAGE.csv")
    missing = {r["query_id"] for r in partitions if r["status"] != "SUCCESS"}
    missing.remove("daily_2017-01-26")
    def required_dates(months):
        result = set()
        for row in months:
            for col in ("f10", "amount20", "label"):
                result.update(v for v in row[col + "_missing_source_dates"].split(";") if v)
            if row["anchor_source_missing"] == "True":
                result.add(row["anchor_date"])
        return sorted(result)
    validation = [r for r in table("MONTH_DEPENDENCY_COVERAGE.csv") if r["period"] == "validation"]
    active = required_dates(r for r in validation if r["label_window_scope"] == "WITHIN_REGISTERED_PERIOD")
    all_dates = required_dates(validation)
    assert len(active) == 251 and set(all_dates) - set(active) == {"2024-12-02"}
    dates = ["daily_" + day for day in all_dates]
    probes = [dates[0], dates[len(dates) // 2], dates[-1]]
    expected = ["universe_2021-06-30", *probes, *(d for d in dates if d not in probes)]
    expected.extend(sorted(missing - set(expected)))
    actual = json.loads((ROOT / "reports/m12_gap_repair/QUERY_PLAN.json").read_bytes())
    assert len(actual) == len(missing) == 259 and [identifier(q) for q in actual] == expected
    assert all(q["date"] <= "2024-12-31" for q in actual)


@pytest.mark.parametrize("rows,expected_stop", [([], False), ([["sh.600001"]], True)])
def test_membership_date_refusal_distinguishes_first_page_from_partial_list(rows, expected_stop):
    response = dict(query={"kind": "universe", "date": "2021-06-30"}, status="FAILED",
                    error_code="10004013", retryable=False, rows=rows, row_count=len(rows),
                    source_send_msg_calls=2 if rows else 1)
    assert bool(collector.stop_after(response)) == expected_stop


def test_probe_auth_failure_retained_and_denies_even_logout(tmp_path):
    (tmp_path / "queries").mkdir()
    state = {"used": {"source_attempts": 3201, "saved_response_bytes": 1528000000},
             "limits": {"source_attempts": 3704, "saved_response_bytes": 2333242544},
             "transport_failure_streak": 0}
    receipt = collector.previous.Coordinator(tmp_path, state)
    q = {"kind": "daily", "date": "2024-12-30"}
    old_attempt = {"attempt": 1, "sha256": "parent-digest", "status": "FAILED"}
    old = {identifier(q): {"query": q, "status": "FAILED", "attempts": [old_attempt]}}
    batch = copy.deepcopy(old)
    batch[identifier(q)].update(worker_id=0, status="STARTED", attempt=1)
    event = dict(query=q, attempt=1, error_code="10001001", status="FAILED", row_count=0,
                 rows=[], retryable=False, ended_at="2026-12-02T00:00:01+00:00",
                 source_send_msg_calls=1, query_attempt_consumed=True)
    assert not collector.save_result(receipt, batch, event)
    assert receipt.state["stop_reason"] == "SOURCE_AUTHENTICATION_LOST"
    assert batch[identifier(q)]["attempts"][0] == old_attempt
    assert len(batch[identifier(q)]["attempts"]) == 2
    with pytest.raises(collector.base.BudgetStop):
        receipt.before_worker(0, "send_msg", {"kind": "logout"})
    assert receipt.state["used"]["source_attempts"] == 3201
    batch[identifier(q)]["attempts"][0]["sha256"] = "replacement"
    with pytest.raises(ValueError):
        collector.verify_records(tmp_path, old, batch, [q])


@pytest.mark.parametrize("exhausted", ["source_attempts", "saved_response_bytes"])
def test_spent_allowance_cannot_be_reused_for_login_or_market_send(tmp_path, exhausted):
    used = {"source_attempts": 3192, "saved_response_bytes": 1527936176}
    limits = {"source_attempts": 3704, "saved_response_bytes": 2333242544}
    used[exhausted] = limits[exhausted]
    receipt = collector.previous.Coordinator(tmp_path, {"limits": limits, "used": used.copy()})
    for observable, query in (("connect", {"kind": "login"}),
                              ("send_msg", {"kind": "daily", "date": "2024-06-27", "attempt": 1})):
        with pytest.raises(collector.base.BudgetStop):
            receipt.before_worker(0, observable, query)
    assert receipt.state["used"] == used


def test_old_success_must_retain_content_even_if_date_was_not_recollected(tmp_path):
    q = {"kind": "daily", "date": "2015-01-05"}
    old = {identifier(q): {"query": q, "status": "SUCCESS", "sha256": "parent-success"}}
    changed = copy.deepcopy(old)
    changed[identifier(q)]["sha256"] = "changed"
    with pytest.raises(ValueError):
        collector.verify_records(tmp_path, old, changed, [])


def test_original_grid_with_eleven_eight_pair_months_has_no_interval():
    cfg = (ROOT / "configs/m12_continuation.json").read_bytes()
    assert hashlib.sha256(cfg).hexdigest() == "57992d8532acf51ac2b72adba20f0c60dee9c6c4a354959c9aae2c59ee286879"
    months = [f"{year}-{month:02d}" for year in range(2016, 2025) for month in range(1, 13)]
    selected = set(months[72:83])
    accumulator = research.MarketPoolAccumulator({}, json.loads(cfg))
    for stock in range(8):
        rows = []
        for month in months:
            keep = stock < 7 or month in selected
            rows.append(dict(month=month, code=f"sz.{stock+1:06d}",
                             period="development" if month < "2022" else "validation",
                             anchor_date=month+"-28", membership_status="MEMBER",
                             identity_status="KNOWN_IDENTITY", eligibility_reasons=[],
                             eligibility_status="ELIGIBLE" if keep else "UNKNOWN",
                             label_status="VALID", pair_status="PAIRED" if keep else "UNKNOWN",
                             label_return=stock/100, f10=float(stock), trend200=None, volatility60=None,
                             median_amount20=None, eligibility_version="F10_LOCAL_DEPENDENCIES_V1"))
        accumulator.add_frame(pd.DataFrame(rows))
    frame, summary = accumulator.finalize()
    assert list(frame.month) == months
    assert set(frame.loc[frame.rank_ic.notna(), "month"]) == selected
    assert frame.loc[frame.rank_ic.notna(), "rank_ic"].tolist() == pytest.approx([1.] * 11)
    assert summary["periods"]["validation"]["bootstrap"]["ci_low"] is None
    assert summary["periods"]["validation"]["bootstrap"]["ci_high"] is None


@pytest.mark.parametrize("variant", ["normal", "missing_login", "double_login", "probe_reconnect"])
def test_one_authenticated_connection_through_three_daily_probes(tmp_path, variant):
    gaps = [{"kind": "universe", "date": "2021-06-30"}]
    gaps += [{"kind": "daily", "date": x} for x in ("2022-03-16", "2024-06-27", "2024-12-30")]
    login = [("connect", {"kind": "login"}), ("send_msg", {"kind": "login"})]
    operations = {"normal": list(login), "missing_login": [], "double_login": login * 2,
                  "probe_reconnect": list(login)}[variant]
    for i, query in enumerate(gaps):
        if i == 2 and variant == "probe_reconnect":
            operations.extend([("connect", {"kind": "reconnect_login"}),
                               ("send_msg", {"kind": "reconnect_login"})])
        operations.append(("send_msg", dict(query, attempt=1)))
    operations.append(("send_msg", {"kind": "logout"}))
    start = datetime(2026, 12, 2, tzinfo=timezone.utc)
    baseline = {"source_attempts": 3192, "saved_response_bytes": 1527936176, "connect": 149, "send_msg": 3043}
    used = baseline.copy()
    lines = []
    for offset, (kind, query) in enumerate(operations):
        used["source_attempts"] += 1
        used[kind] += 1
        ts = (start + timedelta(seconds=offset + 1)).isoformat()
        common = dict(id=used["source_attempts"], worker_id=0, query=query, observable=kind, started_at=ts)
        lines.extend([dict(common, event="START", response_bytes=0),
                      dict(common, event="END", status="RETURNED", response_bytes=0, ended_at=ts)])
    (tmp_path / "REQUESTS.jsonl").write_text("".join(json.dumps(e) + "\n" for e in lines), encoding="utf-8")
    prior = {"used": baseline, "reconciliation": {"sha256": "legacy-fault"}}
    state = dict(prior_reconciliation=prior["reconciliation"], session_start_used=baseline,
                 used=used, session_used={k: used[k]-v for k, v in baseline.items()},
                 prior_global_used={"source_attempts": 192, "saved_response_bytes": 44148293},
                 known_global_used={"source_attempts": 192 + used["source_attempts"],
                                    "saved_response_bytes": 44148293 + used["saved_response_bytes"]},
                 limits={"source_attempts": 3704, "saved_response_bytes": 2333242544},
                 session_limits={"source_attempts": 512, "saved_response_bytes": 805306368, "aggregate_agent_hours": 4},
                 other_m12_document_equivalents=6, charged_unarchived_response_bytes=88,
                 incomplete_response_bytes_unknown=True, wire_bytes=None, wire_accounting="UNKNOWN",
                 actually_archived_decoded_bytes=used["saved_response_bytes"]-88,
                 started_at=start.isoformat(), absolute_deadline=(start + timedelta(seconds=5400)).isoformat(),
                 wall_seconds=5400, effective_wall_seconds=5400)
    args = (tmp_path, state, prior, {identifier(q): {1: 1} for q in gaps}, [], gaps)
    if variant == "normal":
        collector.verify_session(*args)
    else:
        with pytest.raises(ValueError):
            collector.verify_session(*args)
