"""Synthetic-only tests of the independent M12 chain and streaming analytics."""
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant_research.market_price_volume import (BOOTSTRAP, MONTHS, PRICE_BASIS, RAW_FIELDS,
    MarketPoolAccumulator, observations_for_code, pool_summary)
from quant_research.price_volume import analyze_panel, spearman_rank_ic


@pytest.fixture(scope="module")
def fixture():
    codes = ["sh.60000" + str(i) for i in range(8)]
    cfg = dict(study_id="M12_MARKET_PRICE_VOLUME_V1", purpose="PRICE_SIGNAL_RESEARCH_NOT_ACCOUNT_PERFORMANCE",
        price_basis=PRICE_BASIS, start="2015-01-01", end="2024-12-31", development=["2016-01-01", "2021-12-31"],
        validation=["2022-01-01", "2024-12-31"], momentum_lags=[21, 126], trend_window=200, risk_window=60,
        minimum_history=252, liquidity_window=20, median_amount_min_cny=20000000, signal_release_delay=1,
        label_open_offset=2, label_close_offset=21, minimum_cross_section=8, bootstrap=dict(BOOTSTRAP),
        risk_ddof=1, purge_labels_crossing_period=True, instruments=codes,
        holdout_open=False, paper_live=False, real_accounts_authorized=False)
    # Artificial weekdays are explicitly synthetic; no actual exchange history is read.
    days = pd.bdate_range(cfg["start"], cfg["end"]).strftime("%Y-%m-%d").tolist()
    frames = {}
    t = np.arange(len(days))
    for j, code in enumerate(codes):
        price = 10 * np.exp(.00008 * (j + 1) * t + .002 * np.sin(t / 37 + j))
        frames[code] = pd.DataFrame(dict(date=days, code=code, open=price * .999, high=price * 1.01,
            low=price * .99, close=price, preclose=np.r_[price[0], price[:-1]], volume=1000000,
            amount=100000000, adjustflag=3, tradestatus=1, isST=0))
    members = {m: set(codes) for m in MONTHS}
    metadata = {m: dict(status="KNOWN", n_members=len(codes)) for m in MONTHS}
    return frames, days, members, metadata, cfg


@pytest.fixture(scope="module")
def baseline(fixture):
    frames, days, members, meta, cfg = fixture
    obs = pd.concat([observations_for_code(frame, code, days, members, cfg) for code, frame in frames.items()], ignore_index=True)
    monthly, summary = pool_summary(obs, meta, cfg)
    return obs, monthly, summary


def row_of(obs, code="sh.600000", month="2020-06"):
    return obs.loc[obs.code.eq(code) & obs.month.eq(month)].iloc[0]


def one(fixture, raw=None, code="sh.600000", members=None, cfg=None, days=None):
    frames, dates, membership, _, config = fixture
    return observations_for_code(frames[code] if raw is None else raw, code, dates if days is None else days,
                                 membership if members is None else members, config if cfg is None else cfg)


def test_full_grid_price_scope_and_registered_bootstrap(baseline):
    obs, monthly, summary = baseline
    assert len(obs) == 8 * 108 and len(monthly) == 108
    assert monthly.n_sample.eq(8).all() and monthly.n_historical_members.eq(8).all()
    assert monthly.period.value_counts().to_dict() == {"development": 72, "validation": 36}
    assert summary["price_basis"] == PRICE_BASIS
    assert summary["periods"]["validation"]["bootstrap"]["draws_requested"] == 5000
    assert not ({"cagr", "nav", "sharpe", "account_return"} & set(summary))
    json.dumps(summary, allow_nan=False)


def test_no_action_prices_match_frozen_m11(fixture, baseline):
    frames, days, _, _, config = fixture
    raw = pd.concat(frames.values(), ignore_index=True).assign(pctChg=.1)
    cfg = dict(config, study_id="M11_SYNTHETIC_EQUIVALENCE", label_type="simple_adjusted_price_return")
    old, monthly, _ = analyze_panel(raw, raw.assign(adjustflag=1), days, cfg)
    new = baseline[0].sort_values(["month", "code"]).reset_index(drop=True)
    for name in ("f10", "trend200", "volatility60", "median_amount20", "label_return"):
        np.testing.assert_allclose(new[name].to_numpy(dtype=float), old[name].to_numpy(dtype=float), atol=2e-12, rtol=1e-8, equal_nan=True)
    for name in ("month", "code", "anchor_date", "release_date", "release_at", "label_open_date", "label_close_date",
                 "eligibility_status", "label_status", "pair_status", "historical_rows"):
        pd.testing.assert_series_equal(new[name], old[name])
    np.testing.assert_allclose(baseline[1].rank_ic, monthly.rank_ic, equal_nan=True)


def test_chunk_order_does_not_change_global_monthly_ic(fixture, baseline):
    _, _, _, metadata, cfg = fixture
    acc = MarketPoolAccumulator(metadata, cfg)
    for code in reversed(cfg["instruments"]):
        acc.add_frame(baseline[0].loc[baseline[0].code.eq(code)])
    monthly, summary = acc.finalize()
    pd.testing.assert_frame_equal(monthly, baseline[1])
    for period in ("development", "validation"):
        assert summary["periods"][period]["bootstrap"] == baseline[2]["periods"][period]["bootstrap"]
    # Four-security chunks are individually below minimum8; pooled rows are not.
    july = baseline[0].loc[baseline[0].month.eq("2020-07")]
    assert spearman_rank_ic(july.iloc[:4].f10, july.iloc[:4].label_return)["rank_ic"] is None
    assert monthly.loc[monthly.month.eq("2020-07"), "rank_ic"].notna().all()
    assert set(acc.__dict__) == {"config", "metadata", "codes", "months", "periods", "per_instrument"}


def test_membership_join_exit_unknown_and_identity_preserved(fixture):
    members = deepcopy(fixture[2]); code = "sh.600000"
    members["2020-05"].remove(code); members["2020-07"].remove(code); members["2020-08"] = None
    obs = one(fixture, members=members)
    assert row_of(obs, month="2020-05").eligibility_status == "NOT_HISTORICAL_MEMBER"
    assert row_of(obs, month="2020-06").eligibility_status == "ELIGIBLE"
    assert row_of(obs, month="2020-07").pair_status == "FEATURE_NOT_HISTORICAL_MEMBER"
    assert row_of(obs, month="2020-08").eligibility_status == "UNKNOWN"
    assert "UNKNOWN_MEMBERSHIP" in row_of(obs, month="2020-08").unknown_reasons
    cfg = dict(fixture[4], identity_status_by_code={code: "UNKNOWN_IDENTITY"})
    assert row_of(one(fixture, cfg=cfg)).eligibility_status == "UNKNOWN"
    raw = fixture[0][code].assign(code="sz.302132")
    unknown = observations_for_code(raw, "sz.302132", fixture[1], {m: {"sz.302132"} for m in MONTHS}, fixture[4])
    assert unknown.identity_status.eq("UNKNOWN_IDENTITY").all()
    assert unknown.pair_status.ne("PAIRED").all()


@pytest.mark.parametrize("break_kind", ["missing", "zero", "unknown", "flag"])
def test_chain_break_never_bridged_then_recovers(fixture, break_kind):
    raw = fixture[0]["sh.600000"].copy()
    broken = "2020-06-01"
    if break_kind == "missing":
        raw = raw.loc[raw.date.ne(broken)]
    else:
        field = "adjustflag" if break_kind == "flag" else "preclose"
        raw.loc[raw.date.eq(broken), field] = 0 if break_kind == "zero" else np.nan
    obs = one(fixture, raw=raw)
    june, later = row_of(obs), row_of(obs, month="2021-06")
    assert june.eligibility_status == "UNKNOWN" and pd.isna(june.f10)
    assert june.historical_rows > 252 and june.chain_history < 127
    assert later.eligibility_status == "ELIGIBLE" and later.chain_segment_id == 1
    assert later.chain_history >= 200


def test_ex_reference_chain_handles_split_without_inventing_return(fixture, baseline):
    raw = fixture[0]["sh.600000"].copy(); split = "2020-06-10"
    raw.loc[raw.date.ge(split), ["open", "high", "low", "close", "preclose"]] /= 2
    # Split-day preclose is the exchange's already ex-adjusted reference.
    obs = one(fixture, raw=raw)
    expected = baseline[0].loc[baseline[0].code.eq("sh.600000")].reset_index(drop=True)
    for name in ("f10", "trend200", "volatility60", "label_return"):
        np.testing.assert_allclose(obs[name].to_numpy(dtype=float), expected[name].to_numpy(dtype=float), atol=2e-12, equal_nan=True)
    assert obs.chain_segment_id.dropna().eq(0).all()


def test_future_prefix_cannot_change_past_features(fixture, baseline):
    raw = fixture[0]["sh.600000"]
    obs = one(fixture, raw=raw.loc[raw.date.le("2020-06-30")])
    expected = baseline[0].loc[baseline[0].code.eq("sh.600000") & baseline[0].month.le("2020-06")].reset_index(drop=True)
    columns = ["month", "anchor_date", "f10", "trend200", "volatility60", "median_amount20", "historical_rows",
               "eligibility_status", "eligibility_reasons", "chain_segment_id", "chain_history"]
    pd.testing.assert_frame_equal(obs.loc[obs.month.le("2020-06"), columns].reset_index(drop=True), expected[columns])
    labels = ["month", "label_return", "label_status", "pair_status"]
    pd.testing.assert_frame_equal(obs.loc[obs.month.le("2020-05"), labels].reset_index(drop=True),
                                  expected.loc[expected.month.le("2020-05"), labels].reset_index(drop=True))


def test_labels_chain_breaks_suspensions_future_st_and_purge(fixture, baseline):
    original = row_of(baseline[0]); days = fixture[1]
    i = days.index(original.anchor_date)
    raw = fixture[0]["sh.600000"].copy()
    raw.loc[raw.date.eq(days[i + 5]), ["tradestatus", "isST"]] = [0, 1]
    obs = one(fixture, raw=raw); result = row_of(obs)
    assert result.eligibility_status == "ELIGIBLE" and result.label_status == "VALID"
    assert result.label_return == original.label_return
    assert result.label_suspended_sessions == 1 and result.label_st_sessions == 1
    raw.loc[raw.date.eq(days[i + 2]), "tradestatus"] = 0
    assert row_of(one(fixture, raw=raw)).label_status == "LABEL_ENDPOINT_SUSPENDED"
    raw.loc[raw.date.eq(days[i + 5]), "preclose"] = np.nan
    assert row_of(one(fixture, raw=raw)).label_status == "UNKNOWN_LABEL_CHAIN"
    assert row_of(obs, month="2021-12").label_status == "PURGED_CROSS_PERIOD"
    assert row_of(obs, month="2024-12").label_status == "CENSORED_HOLDOUT"
    assert pd.isna(row_of(obs, month="2024-12").label_return)


def test_unknown_amount_not_cash_and_irrelevant_fields_unused(fixture):
    raw = fixture[0]["sh.600000"].copy()
    raw["peTTM"] = "FORBIDDEN_NOT_PARSED"
    raw.loc[raw.date.eq("2020-06-30"), "amount"] = np.nan
    result = row_of(one(fixture, raw=raw))
    assert result.eligibility_status == "UNKNOWN" and pd.isna(result.median_amount20)
    assert result.label_status == "VALID" and pd.notna(result.label_return)
    assert result.pair_status == "FEATURE_UNKNOWN"


def test_observed_history_counts_suspensions_but_is_not_listing_age(fixture):
    raw = fixture[0]["sh.600000"].copy()
    raw.loc[raw.date.lt("2016-01-01"), "tradestatus"] = 0
    result = row_of(one(fixture, raw=raw), month="2016-01")
    assert result.historical_rows > 252 and result.eligibility_status == "ELIGIBLE"
    truncated = raw.loc[raw.date.ge("2016-01-01")]
    result = row_of(one(fixture, raw=truncated), month="2016-01")
    assert result.historical_rows < 252 and "INSUFFICIENT_OBSERVED_HISTORY" in result.known_exclusion_reasons


def test_month_grid_with_unknown_membership_is_not_compressed(fixture, baseline):
    frames, days, members, metadata, cfg = fixture
    members = deepcopy(members); metadata = deepcopy(metadata)
    members["2022-06"] = None
    metadata["2022-06"] = dict(status="UNKNOWN", n_members=None)
    acc = MarketPoolAccumulator(metadata, cfg)
    for code, raw in frames.items():
        acc.add_frame(observations_for_code(raw, code, days, members, cfg))
    monthly, summary = acc.finalize()
    bad = monthly.loc[monthly.month.eq("2022-06")].iloc[0]
    assert pd.isna(bad.rank_ic) and bad.n_unknown == 8 and bad.n_membership_unknown == 8
    assert pd.isna(bad.n_historical_members) and bad.n_observed_member_rows == 0
    boot = summary["periods"]["validation"]["bootstrap"]
    assert boot["n_months"] == 36
    assert boot["n_valid_months"] == baseline[2]["periods"]["validation"]["bootstrap"]["n_valid_months"] - 1


def test_duplicate_bad_basis_holdout_and_pool_denominator_fail_closed(fixture, baseline):
    raw = fixture[0]["sh.600000"]
    with pytest.raises(ValueError, match="unique"):
        one(fixture, raw=pd.concat([raw, raw.iloc[:1]]))
    with pytest.raises(ValueError, match="adjustflag"):
        one(fixture, raw=raw.assign(adjustflag=1))
    with pytest.raises(ValueError, match="pre-2025"):
        one(fixture, days=fixture[1] + ["2025-01-02"])
    future = raw.iloc[-1:].assign(date="2025-01-02")
    with pytest.raises(ValueError, match="calendar"):
        one(fixture, raw=pd.concat([raw, future]))
    acc = MarketPoolAccumulator(fixture[3], fixture[4])
    acc.add_frame(baseline[0])
    with pytest.raises(ValueError, match="complete unique"):
        acc.add_frame(baseline[0])
    meta = deepcopy(fixture[3]); meta["2020-06"]["n_members"] = 9
    with pytest.raises(ValueError, match="denominator"):
        pool_summary(baseline[0], meta, fixture[4])


def test_empty_source_keeps_every_month_unknown(fixture):
    raw = pd.DataFrame(columns=RAW_FIELDS)
    obs = one(fixture, raw=raw)
    assert len(obs) == 108 and obs.eligibility_status.eq("UNKNOWN").all()
    assert obs.f10.isna().all() and obs.label_return.isna().all()


def test_actual_registered_config_is_compatible(fixture):
    cfg = json.loads((Path(__file__).resolve().parents[1] / "configs/m12_market.json").read_text(encoding="utf-8"))
    obs = one(fixture, cfg=cfg)
    assert len(obs) == 108 and row_of(obs).eligibility_status == "ELIGIBLE"
    cfg["label_type"] = "simple_adjusted_price_return"
    with pytest.raises(ValueError, match="purging"):
        one(fixture, cfg=cfg)


def test_binary_price_rescaling_preserves_exact_feature_ties(fixture):
    raw = fixture[0]["sh.600000"].copy()
    original = one(fixture, raw=raw)
    raw.loc[:, ["open", "high", "low", "close", "preclose"]] *= 2 ** 24
    scaled = one(fixture, raw=raw)
    for field in ("f10", "trend200", "volatility60", "label_return"):
        pd.testing.assert_series_equal(scaled[field], original[field], check_exact=True)

