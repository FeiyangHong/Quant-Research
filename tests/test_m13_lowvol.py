import numpy as np
import pandas as pd
import pytest

from quant_research.low_volatility import (calendar_states, evaluate_month, form_groups,
                                          qualify, summarize_periods)


def sample(n=10):
    return pd.DataFrame({
        "month": "2018-05", "code": [f"sh.{600000 + i}" for i in range(n)],
        "membership_status": "MEMBER", "identity_status": "KNOWN_IDENTITY",
        "historical_rows": 252, "history_evidence_status": "OBSERVED_ROWS_NOT_LEGAL_LISTING_AGE",
        "raw_anchor_tradestatus": 1, "raw_anchor_is_st": 0, "chain_history": 61,
        "median_amount20": 20_000_000, "volatility60": [0.01 + i * 0.01 for i in range(n)],
        "trade60_suspended": 0, "trade60_unknown": 0,
        "f10": np.nan, "trend200": np.nan, "eligibility_status": "UNKNOWN", "pair_status": "FEATURE_UNKNOWN",
        "period": "development", "label_status": "VALID", "label_return": np.arange(n) / 100,
        "endpoint_suspended": 0, "internal_suspended": 0, "future_st": 0,
        "next_membership_status": "MEMBER",
    })


def grouped(df):
    return df.join(qualify(df)).join(form_groups(df.join(qualify(df))))


def test_future_and_old_factor_cannot_change_signals_or_groups():
    df = sample(11)
    df.loc[:4, "volatility60"] = 0  # real tied zero volatility, resolved by code
    df.loc[0, ["label_return", "label_status"]] = [np.nan, "UNKNOWN_LABEL_ROWS"]
    a = grouped(df.sample(frac=1, random_state=12))
    assert set(a.index[a.in_low_group]) == {0, 1, 2}
    assert a.in_full_pool.all()
    assert a.lowvol_status.eq("ELIGIBLE").all()
    changed = a[df.columns].assign(f10=-5, eligibility_status="ELIGIBLE", pair_status="PAIRED",
                                    label_status="VALID", label_return=100)
    b = grouped(changed)
    pd.testing.assert_frame_equal(a[["signal", "base_status", "lowvol_status", "in_low_group", "in_full_pool"]],
                                  b[["signal", "base_status", "lowvol_status", "in_low_group", "in_full_pool"]])
    month, groups = evaluate_month(a)
    low, full = groups
    assert (low["n_selected"], low["n_valid"], low["n_missing"]) == (3, 2, 1)
    assert full["n_valid"] == month["n_pairs"] == 10
    assert low["mean_label"] == pytest.approx(0.015)
    assert month["low_minus_full"] == pytest.approx(0.015 - 0.055)


def test_missing_and_known_exclusions_tracked_independently():
    df = sample()
    df.loc[0, ["historical_rows", "history_evidence_status"]] = [251, "UNKNOWN_HISTORY_SOURCE_COVERAGE"]
    df.loc[1, "historical_rows"] = 251
    df.loc[2, ["trade60_suspended", "trade60_unknown"]] = [1, 1]
    df.loc[3, ["chain_history", "volatility60"]] = [60, np.nan]
    df.loc[4, "membership_status"] = "NOT_HISTORICAL_MEMBER"
    df.loc[5, "trade60_unknown"] = 1
    df.loc[6, "median_amount20"] = 19_999_999
    a = grouped(df)
    assert a.lowvol_status.tolist()[:7] == [
        "UNKNOWN", "INELIGIBLE", "INELIGIBLE", "UNKNOWN", "NOT_HISTORICAL_MEMBER", "UNKNOWN", "INELIGIBLE"]
    assert "SUSPENDED" in a.loc[2, "lowvol_exclusions"] and "UNKNOWN" in a.loc[2, "lowvol_unknowns"]
    assert a.loc[2, "base_status"] == "ELIGIBLE"
    month, groups = evaluate_month(a)
    assert not a.in_low_group.any() and a.in_full_pool.sum() == 3
    assert month["rank_ic"] is None and month["low_minus_full"] is None
    assert groups[0]["mean_label"] is None and groups[0]["share_missing"] is None


def test_window_endpoints_missing_states_and_explicit_suspension():
    trade, st = np.ones(110, dtype=int), np.zeros(110, dtype=int)
    trade[0] = 0  # 61st price day, outside the 60 daily changes for anchor 60
    trade[63], trade[65], st[67] = 0, -1, 1
    hist, future = calendar_states(trade, st, np.array([60, 64, 90]), np.array([True, True, False]))
    assert list(hist["trade60_suspended"]) == [0, 1, 1]
    assert list(hist["trade60_unknown"]) == [0, 0, 1]
    assert list(future["internal_suspended"])[:2] == [1, 0]
    assert list(future["future_st"])[:2] == [1, 1]
    assert list(future["endpoint_suspended"])[:2] == [0, 0]
    assert pd.isna(future["future_st"][2])  # explicitly censored period
    trade[62] = 0
    _, future = calendar_states(trade, st, np.array([60]), np.array([True]))
    assert future["endpoint_suspended"][0] == 1
    trade[62], trade[81] = 1, -1
    _, future = calendar_states(trade, st, np.array([60]), np.array([True]))
    assert pd.isna(future["endpoint_suspended"][0])


def test_constant_and_small_cross_sections_do_not_contribute_to_long_summary():
    a = grouped(sample().assign(volatility60=0.2))
    month, _ = evaluate_month(a)
    assert month["ic_status"] == "CONSTANT_SIGNAL_OR_LABEL" and month["low_minus_full"] is not None
    rows = pd.DataFrame([month, dict(month, month="2018-06", rank_ic=0.2, ic_status="VALID",
                                    low_mean=0.5, full_mean=0.2, low_minus_full=0.3)])
    result = summarize_periods(rows)["development"]
    assert result["n_long_months"] == 1 and result["low_minus_full_mean"] == 0.3
    assert result["bootstrap"]["status"] == "INSUFFICIENT_VALID_MONTHS"
