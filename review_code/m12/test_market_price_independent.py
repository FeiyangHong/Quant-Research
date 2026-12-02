"""Non-author M12 arithmetic and streaming oracles; invented inputs only.

No provider, raw market file, real IC, account or bootstrap-grid discovery is
used here. The pooled rank example is calculated by hand, not by calling the
production rank function for its expected value.
"""
from copy import deepcopy
from decimal import Decimal
import hashlib
import importlib.util
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant_research.market_price_volume import observations_for_code, MarketPoolAccumulator


ROOT = Path(__file__).resolve().parents[2]
MONTHS = [str(value) for value in pd.period_range("2016-01", "2024-12", freq="M")]


@pytest.fixture(scope="module")
def example():
    config = json.loads((ROOT / "configs/m12_market.json").read_text(encoding="utf-8"))
    # Deliberate invented closure makes trading-day offsets unlike weekdays.
    days = [day.strftime("%Y-%m-%d") for day in pd.bdate_range("2015-01-01", "2024-12-31")
            if day.strftime("%Y-%m-%d") != "2016-02-01"]
    code = "sh.600001"
    raw = pd.DataFrame({"date": days, "code": code, "open": 100.0, "high": 100.0,
                        "low": 100.0, "close": 100.0, "preclose": 100.0,
                        "volume": 400000.0, "amount": 40000000.0,
                        "adjustflag": 3, "tradestatus": 1, "isST": 0})
    membership = {month: {code} for month in MONTHS}
    return raw, code, days, membership, config


def row_for(frame, month="2016-01"):
    selected = frame.loc[frame.month.eq(month)]
    assert len(selected) == 1
    return selected.iloc[0]


def test_cash_ex_reference_is_used_instead_of_yesterdays_actual_price(example):
    raw, code, days, members, config = example
    raw = raw.copy(deep=True)
    anchor = days.index("2016-01-29")
    event = anchor + 21
    raw.loc[event, ["close", "high"]] = 101.0
    raw.loc[event, "preclose"] = 99.0
    raw.loc[event + 1, "preclose"] = 101.0
    observation = row_for(observations_for_code(raw, code, days, members, config))
    expected = Decimal(101) / Decimal(99) - Decimal(1)
    assert observation["label_return"] == pytest.approx(float(expected), abs=1e-13)
    assert observation["label_return"] != pytest.approx(.01, abs=1e-10)
    assert observation["release_date"] == "2016-02-02"
    assert observation["label_open_date"] == "2016-02-03"
    assert observation["label_close_date"] == "2016-03-01"
    assert observation["f10"] == pytest.approx(0, abs=1e-14)
    assert observation["price_basis"] == "EX_REFERENCE_CHAIN_PRICE_PROXY"


def test_common_binary_price_scale_does_not_manufacture_different_signal_ranks(example):
    raw, code, days, members, config = example
    raw = raw.copy(deep=True)
    prices = np.where(np.arange(len(raw)) % 2, 101.0, 100.0)
    for field in ("open", "high", "low", "close"):
        raw[field] = prices
    raw["preclose"] = np.r_[100.0, prices[:-1]]
    base = observations_for_code(raw, code, days, members, config)
    scaled = raw.copy(deep=True)
    scaled[["open", "high", "low", "close", "preclose"]] *= 2 ** 24
    changed = observations_for_code(scaled, code, days, members, config)
    for field in ("f10", "trend200", "volatility60", "label_return"):
        np.testing.assert_array_equal(base[field].to_numpy(), changed[field].to_numpy())


@pytest.mark.parametrize("gap_kind", ["missing_row", "zero_preclose"])
def test_gap_breaks_features_until_a_whole_same_segment_window_exists(example, gap_kind):
    raw, code, days, members, config = example
    raw = raw.copy(deep=True)
    gap = days.index("2016-01-29") - 50
    if gap_kind == "missing_row":
        raw = raw.drop(index=gap)
    else:
        raw.loc[gap, "preclose"] = 0
    observation = row_for(observations_for_code(raw, code, days, members, config))
    assert observation["chain_history"] == 50
    assert observation["historical_rows"] >= 252
    assert observation["eligibility_status"] == "UNKNOWN"
    for field in ("f10", "trend200", "volatility60"):
        assert pd.isna(observation[field])
    # The later label is internally continuous, but cannot rescue the signal.
    assert observation["label_status"] == "VALID"
    assert observation["pair_status"] != "PAIRED"


def test_future_gap_censors_label_without_changing_anchor_features(example):
    raw, code, days, members, config = example
    original = row_for(observations_for_code(raw, code, days, members, config))
    gap = days.index("2016-01-29") + 7
    revised = row_for(observations_for_code(raw.drop(index=gap), code, days, members, config))
    for field in ("f10", "trend200", "volatility60", "median_amount20", "eligibility_status"):
        assert revised[field] == original[field]
    assert revised["label_status"] == "UNKNOWN_LABEL_ROWS"
    assert pd.isna(revised["label_return"])


def test_adding_future_quotes_does_not_change_an_earlier_signal(example):
    raw, code, days, members, config = example
    prefix = raw.loc[raw.date.le("2016-01-29")].copy()
    before = row_for(observations_for_code(prefix, code, days, members, config))
    after = row_for(observations_for_code(raw, code, days, members, config))
    for field in ("f10", "trend200", "volatility60", "median_amount20", "historical_rows", "eligibility_status"):
        assert before[field] == after[field]


def test_pre_ipo_nonmember_does_not_gain_identity_from_future_prices(example):
    raw, code, days, members, config = example
    members = deepcopy(members)
    members["2016-01"] = set()
    future_only = raw.loc[raw.date.ge("2016-02-03")].copy()
    observed = observations_for_code(future_only, code, days, members, config)
    january = row_for(observed)
    assert len(observed) == 108
    assert january["membership_status"] == "NOT_HISTORICAL_MEMBER"
    assert january["eligibility_status"] == "NOT_HISTORICAL_MEMBER"
    assert january["first_observed_raw_date"] is None
    assert january["pair_status"] != "PAIRED"
    assert row_for(observed, "2016-02")["eligibility_status"] != "ELIGIBLE"


def test_exit_has_unknown_outcome_and_later_nonmembership_not_zero_cash(example):
    raw, code, days, members, config = example
    members = {month: ({code} if month <= "2023-06" else set()) for month in MONTHS}
    ending = raw.loc[raw.date.le("2023-07-10")].copy()
    observed = observations_for_code(ending, code, days, members, config)
    june, july = row_for(observed, "2023-06"), row_for(observed, "2023-07")
    assert june["membership_status"] == "MEMBER"
    assert june["label_status"] == "UNKNOWN_LABEL_ROWS"
    assert pd.isna(june["label_return"])
    assert july["membership_status"] == "NOT_HISTORICAL_MEMBER"
    assert pd.isna(july["label_return"])
    assert len(observed) == 108


def test_unknown_302_code_never_inherits_trading_permission(example):
    raw, _, days, _, config = example
    raw = raw.copy(deep=True)
    code = "sz.302132"
    raw["code"] = code
    observed = observations_for_code(raw, code, days, {month: {code} for month in MONTHS}, config)
    assert observed.identity_status.eq("UNKNOWN_IDENTITY").all()
    assert observed.eligibility_status.eq("UNKNOWN").all()
    assert not observed.pair_status.eq("PAIRED").any()


def _aggregate_rows(codes, x_values, y_values):
    records = []
    for code, x, y in zip(codes, x_values, y_values):
        for month in MONTHS:
            active = month == "2016-01"
            records.append({"code": code, "month": month,
                "period": "development" if month <= "2021-12" else "validation",
                "anchor_date": month + "-28", "membership_status": "MEMBER",
                "identity_status": "KNOWN_IDENTITY", "eligibility_status": "ELIGIBLE",
                "label_status": "VALID" if active else "UNKNOWN_LABEL_ROWS",
                "pair_status": "PAIRED" if active else "UNKNOWN_LABEL_ROWS",
                "label_return": y if active else None, "f10": x, "eligibility_reasons": [],
                "trend200": None, "volatility60": None, "median_amount20": None})
    return pd.DataFrame(records)


def test_accumulator_ranks_the_entire_month_not_average_positive_block_ics(example):
    config = deepcopy(example[-1])
    codes = [f"sh.{600001 + i}" for i in range(16)]
    config["instruments"] = codes
    metadata = {month: {"status": "KNOWN", "n_members": 16} for month in MONTHS}
    # Each eight-security block has IC=+1. Across all 16, d_i=+/-8,
    # so rho=1-6*(16*64)/(16*(16**2-1))=-43/85.
    rows = _aggregate_rows(codes, list(range(1, 17)), list(range(9, 17)) + list(range(1, 9)))
    accumulator = MarketPoolAccumulator(metadata, config)
    accumulator.add_frame(rows.loc[rows.code.isin(codes[:8])])
    accumulator.add_frame(rows.loc[rows.code.isin(codes[8:])])
    monthly, summary = accumulator.finalize()
    january = row_for(monthly)
    assert january["n_pairs"] == 16
    assert january["rank_ic"] == pytest.approx(-43 / 85, abs=1e-14)
    assert summary["observation_count"] == 16 * 108
    assert len(monthly) == 108
    assert summary["periods"]["development"]["bootstrap"]["ci_low"] is None


def test_unknown_monthly_identity_denominator_is_null_not_a_known_empty_pool(example):
    raw, code, days, members, config = example
    members = deepcopy(members)
    members["2016-01"] = None
    observations = observations_for_code(raw, code, days, members, config)
    metadata = {month: {"status": "KNOWN", "n_members": 1} for month in MONTHS}
    metadata["2016-01"] = {"status": "UNKNOWN", "n_members": None}
    monthly, _ = MarketPoolAccumulator(metadata, config).add_frame(observations).finalize()
    january = row_for(monthly)
    assert pd.isna(january["n_historical_members"])
    assert january["n_membership_unknown"] == 1
    assert january["n_pairs"] == 0
    assert pd.isna(january["rank_ic"])


def test_development_purge_and_final_holdout_are_not_bridged(example):
    observations = observations_for_code(*example)
    december_2021, december_2024 = row_for(observations, "2021-12"), row_for(observations, "2024-12")
    assert december_2021["label_status"] == "PURGED_CROSS_PERIOD"
    assert december_2024["label_status"] == "CENSORED_HOLDOUT"
    assert pd.isna(december_2021["label_return"]) and pd.isna(december_2024["label_return"])
    raw, code, days, members, config = example
    extra = raw.iloc[[-1]].copy()
    extra["date"] = "2025-01-02"
    with pytest.raises(ValueError, match="holdout|pre-2025|registered"):
        observations_for_code(pd.concat([raw, extra]), code, days + ["2025-01-02"], members, config)


def _sample_gate():
    spec = importlib.util.spec_from_file_location("independent_m12_gate", ROOT / "scripts/m12_sample_gate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sample_artifacts(tmp_path, mutation=None):
    """Self-consistently rehash invented artifacts, so semantic checks matter."""
    def put(name, value):
        data = json.dumps(value).encode("utf-8")
        (tmp_path / name).write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    fields = ["date", "code", "open", "high", "low", "close", "preclose", "volume", "amount",
              "adjustflag", "tradestatus", "pctChg", "isST"]
    query = {"kind": "universe" if mutation == "universe_echo" else "daily", "date": "2020-07-31"}
    if query["kind"] == "daily":
        values = ["2020-07-31", "sz.000001", "100", "101", "99", "100", "100", "400000", "40000000", "3", "1", "0", "0"]
        payload = {"query": deepcopy(query), "status": "SUCCESS", "fields": fields + ["peTTM"],
                   "rows": [values + ["9999"]], "response_day": None}
        if mutation == "duplicate":
            payload["rows"].append(payload["rows"][0].copy())
    else:
        payload = {"query": deepcopy(query), "status": "SUCCESS", "fields": ["code", "tradeStatus", "code_name"],
                   "rows": [["sz.000001", "1", "INVENTED_NAME"]], "response_day": "2024-12-31"}
    if mutation == "raw_scope":
        payload["query"]["date"] = "2024-12-31"
    raw_hash = put("raw.json", payload)
    manifest = {"query": query, "status": "SUCCESS", "raw_path": "raw.json", "sha256": raw_hash}
    if query["kind"] == "daily":
        projected = {"query": deepcopy(query), "source_raw_sha256": raw_hash,
                     "fields": fields, "rows": [row[:len(fields)] for row in payload["rows"]]}
        if mutation == "projection":
            projected["rows"][0][fields.index("close")] = "102"
            projected["rows"][0][fields.index("high")] = "103"
        manifest.update(projected_path="projection.json", projected_sha256=put("projection.json", projected))
    manifest_hash = put("manifest.json", manifest)
    key = query["kind"] + "_" + query["date"]
    index = {"queries": {key: {"manifest_path": "manifest.json", "sha256": manifest_hash}},
             "request_ledger": {"path": "REQUESTS.jsonl", "sha256": None}}
    index_hash = put("index.json", index)
    put("receipt.json", {"status": "STOPPED", "artifact_index_path": "index.json", "artifact_index_sha256": index_hash})
    return tmp_path / "receipt.json"


def test_gate_accepts_matching_raw_price_projection_without_using_extra_valuation_field(tmp_path):
    _, records = _sample_gate().records(_sample_artifacts(tmp_path))
    record = records["daily_2020-07-31"]
    assert "peTTM" in record["payload"]["fields"]
    assert "peTTM" not in record["projection"]["fields"]
    assert record["projection"]["rows"][0][5] == "100"


@pytest.mark.parametrize("mutation,reason", [
    ("projection", "Projected values differ"),
    ("duplicate", "duplicate security code"),
    ("raw_scope", "payload/query scope mismatch"),
    ("universe_echo", "echo the requested date"),
])
def test_gate_rejects_semantically_wrong_artifacts_even_with_matching_new_hashes(tmp_path, mutation, reason):
    receipt = _sample_artifacts(tmp_path, mutation)
    with pytest.raises(ValueError, match=reason):
        _sample_gate().records(receipt)


@pytest.mark.parametrize("hours", [-.1, float("nan"), float("inf"), 11.0])
def test_gate_invalid_activity_hours_cannot_bypass_cumulative_cap(tmp_path, hours):
    with pytest.raises(ValueError, match="Active session consumption"):
        _sample_gate().audit(ROOT / "configs/m12_market.json", tmp_path / "unread_calendar.json",
                             tmp_path / "unread_receipt.json", hours)


def _collector():
    _sample_gate()  # establishes the script import path, without loading an SDK
    return importlib.import_module("m12_collect")


def _invented_accounting():
    query = {"kind": "daily", "date": "2020-07-31", "attempt": 1}
    events = [
        {"event": "START", "id": 1, "observable": "connect", "query": {}},
        {"event": "END", "id": 1, "observable": "connect", "query": {}, "response_bytes": 0},
        {"event": "START", "id": 2, "observable": "send_msg", "query": query},
        {"event": "END", "id": 2, "observable": "send_msg", "query": query, "response_bytes": 7},
    ]
    receipt = {"session_start_used": {"source_attempts": 0, "connect": 0, "send_msg": 0,
                                      "saved_response_bytes": 0},
               "used": {"source_attempts": 2, "connect": 1, "send_msg": 1, "saved_response_bytes": 7}}
    return receipt, events


def test_resume_accounting_accepts_exact_observed_consumption(tmp_path):
    prior, events = _invented_accounting()
    _collector().verify_accounting(tmp_path / "receipt.json", prior, events)


@pytest.mark.parametrize("field,value", [("source_attempts", 1), ("connect", 0),
                                         ("send_msg", 0), ("saved_response_bytes", 6)])
def test_resume_rejects_lowered_cumulative_usage_despite_intact_ledger(tmp_path, field, value):
    prior, events = _invented_accounting()
    prior["used"][field] = value
    with pytest.raises(ValueError, match="Accounting"):
        _collector().verify_accounting(tmp_path / "receipt.json", prior, events)


def test_resume_rejects_duplicate_completion_and_unfinished_consumption(tmp_path):
    prior, events = _invented_accounting()
    for changed in (events + [events[-1]], events[:-1]):
        with pytest.raises(ValueError, match="Accounting"):
            _collector().verify_accounting(tmp_path / "receipt.json", prior, changed)


def test_retry_policy_preserves_success_and_counts_actual_dispatch_not_unsent_ordinal():
    from types import SimpleNamespace
    module = _collector()
    authorized = {"kind": "daily", "date": "2015-01-05"}
    state = SimpleNamespace(state={"stage": "sample", "transport_amendment": {
        "retry_query_ids": ["daily_2015-01-05"]}})
    failed = lambda ordinal: {"attempt": ordinal, "retryable": True, "query_attempt_consumed": True}
    entry = {"query": authorized, "status": "FAILED", "attempts": [failed(1), failed(2)]}
    assert module.next_attempt(entry, state) == 3
    entry["attempts"].append(failed(3))
    assert module.next_attempt(entry, state) is None
    entry["status"] = "SUCCESS"
    entry["attempts"] = []
    assert module.next_attempt(entry, state) is None
    normal = {"query": {"kind": "daily", "date": "2023-07-18"}, "status": "BUDGET_STOP",
              "attempts": [failed(1), {"attempt": 2, "retryable": True, "query_attempt_consumed": False}]}
    assert module.next_attempt(normal, state) == 3  # actual second query, retained dispatch ordinal
    normal["attempts"].append(failed(3))
    assert module.next_attempt(normal, state) is None
