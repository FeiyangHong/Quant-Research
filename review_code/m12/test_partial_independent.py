"""Non-author continuation oracles: invented prices, frozen dates, no SDK calls."""
from copy import deepcopy
from decimal import Decimal
import importlib
import json
import math
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

from quant_research import market_price_volume_partial as partial

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def fixture():
    config = json.loads((ROOT / "configs/m12_continuation.json").read_bytes())
    dates = json.loads((ROOT / config["calendar"]).read_bytes())["trading_dates"]
    panel = pd.DataFrame({"date": dates, "code": "sz.000001", "open": 100., "high": 100.,
        "low": 100., "close": 100., "preclose": 100., "volume": 400000.,
        "amount": 40000000., "adjustflag": 3, "tradestatus": 1, "isST": 0})
    members = {month: {"sz.000001"} for month in partial.MONTHS}
    return config, dates, panel, members


def analyze(fixture, panel=None, members=None, code="sz.000001"):
    config, dates, original, original_members = fixture
    return partial.observations_for_code(original if panel is None else panel, code, dates,
        original_members if members is None else members, config).set_index("month")


def anchor(fixture, month="2018-07"):
    return max(i for i, date in enumerate(fixture[1]) if date.startswith(month))


def test_single_2017_gap_has_exact_local_scope_and_descriptors_do_not_block(fixture):
    panel = fixture[2].loc[fixture[2].date.ne("2017-01-26")].copy()
    result = analyze(fixture, panel)
    for month in ["2017-01", "2017-02"]:
        assert result.loc[month, "f10"] == 0.
        assert result.loc[month, "eligibility_status"] == "UNKNOWN"
    for month in ["2017-03", "2017-04", "2017-05", "2017-06", "2017-07"]:
        assert pd.isna(result.loc[month, "f10"])
        assert result.loc[month, "f10_missing_rows"] == 1
    for month in ["2017-08", "2017-09", "2017-10"]:
        assert result.loc[month, "f10"] == 0.
        assert pd.isna(result.loc[month, "trend200"])
        assert result.loc[month, "pair_status"] == "PAIRED"
        assert "UNKNOWN_TREND_WINDOW" in result.loc[month, "descriptive_unknown_reasons"]
    assert result.loc["2016-12", "label_status"] == "UNKNOWN_LABEL_ROWS"
    assert result.loc["2017-11", "pair_status"] == "PAIRED"
    assert result.loc["2022-01", "pair_status"] == "PAIRED"
    assert len(result) == 108


def test_f10_exact105_increment_boundaries_and_irrelevant_recent_prices(fixture):
    panel = fixture[2].copy(); i = anchor(fixture)
    panel.loc[i-125, "close"] = 101.
    panel.loc[i-21, "close"] = 102.
    panel.loc[i-126, "preclose"] = np.nan  # denominator day's level cancels
    panel.loc[i-20, "close"] = np.nan  # more recent than momentum endpoint
    panel.loc[i-60, ["open", "high", "low"]] = np.nan
    row = analyze(fixture, panel).loc["2018-07"]
    expected = float((Decimal("1.01") * Decimal("1.02")).ln())
    assert row.f10 == pytest.approx(expected, abs=1e-15)
    assert row.f10_dependency_start == fixture[1][i-125]
    assert row.f10_dependency_end == fixture[1][i-21]
    assert row.pair_status == "PAIRED"


@pytest.mark.parametrize("offset,field,value", [(-125, "close", 0.), (-21, "preclose", np.nan)])
def test_actual_increment_dependency_unknown_is_not_silently_zero(fixture, offset, field, value):
    panel = fixture[2].copy(); panel.loc[anchor(fixture)+offset, field] = value
    row = analyze(fixture, panel).loc["2018-07"]
    assert pd.isna(row.f10)
    assert row.f10_invalid_increment_rows == 1
    assert row.eligibility_status == "UNKNOWN"
    assert "UNKNOWN_F10_DEPENDENCIES" in row.unknown_reasons


def test_label_uses_exact_price_ratios_not_irrelevant_reference_or_ohlc(fixture):
    panel = fixture[2].copy(); lo, hi = anchor(fixture)+2, anchor(fixture)+21
    panel.loc[lo, ["close", "high", "preclose"]] = [110., 110., np.nan]
    panel.loc[hi, ["close", "high"]] = [105., 105.]
    panel.loc[lo+1:hi-1, ["open", "high", "low"]] = np.nan
    panel.loc[lo+4, "tradestatus"] = 0  # interior suspension is retained
    panel.loc[lo+5, "isST"] = 1  # future ST does not rewrite anchor qualification
    row = analyze(fixture, panel).loc["2018-07"]
    assert row.label_return == pytest.approx(float(Decimal("1.1")*Decimal("1.05")-1), abs=1e-15)
    assert row.label_status == "VALID" and row.pair_status == "PAIRED"
    assert row.label_suspended_sessions == 1 and row.label_st_sessions == 1


@pytest.mark.parametrize("kind,expected", [("missing", "UNKNOWN_LABEL_ROWS"),
    ("status", "UNKNOWN_LABEL_STATUS"), ("endpoint", "LABEL_ENDPOINT_SUSPENDED")])
def test_label_real_dependencies_remain_fail_closed(fixture, kind, expected):
    panel = fixture[2].copy(); lo = anchor(fixture)+2
    if kind == "missing": panel = panel.drop(index=lo+4)
    elif kind == "status": panel.loc[lo+4, "isST"] = np.nan
    else: panel.loc[lo, "tradestatus"] = 0
    row = analyze(fixture, panel).loc["2018-07"]
    assert row.label_status == expected and pd.isna(row.label_return)
    assert row.eligibility_status == "ELIGIBLE"


def test_unknown_membership_and_unlicensed_identity_do_not_gain_admission(fixture):
    members = deepcopy(fixture[3]); members["2018-07"] = None
    assert analyze(fixture, members=members).loc["2018-07", "pair_status"] == "FEATURE_UNKNOWN"
    panel = fixture[2].assign(code="sz.302132")
    unknown_members = {month: {"sz.302132"} for month in partial.MONTHS}
    row = analyze(fixture, panel, unknown_members, "sz.302132").loc["2018-07"]
    assert row.identity_status == "UNKNOWN_IDENTITY" and row.pair_status == "FEATURE_UNKNOWN"


def test_future_modifications_do_not_change_anchor_information_and_boundaries_hold(fixture):
    before = analyze(fixture); panel = fixture[2].copy(); i = anchor(fixture)
    panel.loc[i+1:, ["close", "preclose"]] = [999., 111.]
    after = analyze(fixture, panel)
    for name in ("f10", "eligibility_status", "median_amount20", "release_date"):
        assert after.loc["2018-07", name] == before.loc["2018-07", name]
    assert before.loc["2021-12", "label_status"] == "PURGED_CROSS_PERIOD"
    assert before.loc["2024-12", "label_status"] == "CENSORED_HOLDOUT"


def coordinator(tmp_path, attempts=81, byte_cap=100):
    sys.path.insert(0, str(ROOT / "scripts"))
    module = importlib.import_module("m12_continue_collect")
    state = {"used": {"source_attempts": 77, "connect": 16, "send_msg": 61, "saved_response_bytes": 10},
        "limits": {"source_attempts": attempts, "saved_response_bytes": byte_cap}}
    return module, module.Coordinator(tmp_path, state)


def test_four_worker_reservations_are_persisted_before_grant_and_shared_cap(tmp_path):
    module, c = coordinator(tmp_path)
    ids = [c.before_worker(worker, "send_msg", {"kind": "login"}) for worker in range(4)]
    assert ids == [78, 79, 80, 81]
    disk = json.loads((tmp_path / "SOURCE_RECEIPT.json").read_bytes())
    events = [json.loads(x) for x in (tmp_path / "REQUESTS.jsonl").read_text().splitlines()]
    assert disk["used"]["source_attempts"] == 81 and len(disk["inflight"]) == 4
    assert [x["id"] for x in events] == ids
    c.complete_worker(0, ids[0], response="a")
    with pytest.raises(module.base.BudgetStop): c.before_worker(0, "send_msg", {"kind": "login"})


def test_out_of_order_bytes_overage_persists_and_duplicate_wrong_owner_rejected(tmp_path):
    module, c = coordinator(tmp_path, byte_cap=15)
    a = c.before_worker(0, "send_msg", {"kind": "login"})
    b = c.before_worker(1, "send_msg", {"kind": "login"})
    with pytest.raises(ValueError): c.complete_worker(0, b, response="ignored")
    c.complete_worker(1, b, response="1234")
    c.complete_worker(0, a, response="abcdef")
    with pytest.raises(ValueError): c.complete_worker(0, a, response="abcdef")
    saved = json.loads((tmp_path / "SOURCE_RECEIPT.json").read_bytes())
    assert saved["used"]["saved_response_bytes"] == 20
    assert saved["budget_stop"] == "SAVED_RESPONSE_BYTE_LIMIT"
    with pytest.raises(module.base.BudgetStop): c.before_worker(0, "send_msg", {"kind": "login"})


def test_worker_death_retains_reserved_request_and_unknown_body_bytes(tmp_path):
    _, c = coordinator(tmp_path)
    request = c.before_worker(0, "send_msg", {"kind": "login"})
    c.complete_worker(0, request, error="WORKER_INTERRUPTED", unknown=True)
    saved = json.loads((tmp_path / "SOURCE_RECEIPT.json").read_bytes())
    last = json.loads((tmp_path / "REQUESTS.jsonl").read_text().splitlines()[-1])
    assert saved["used"]["source_attempts"] == 78
    assert saved["incomplete_response_bytes_unknown"] is True
    assert last["response_bytes"] is None and last["status"] == "ERROR_UNKNOWN"
