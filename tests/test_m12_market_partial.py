"""Local-gap semantics using synthetic prices and a frozen date-only calendar."""
from copy import deepcopy
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant_research import market_price_volume as old
from quant_research.market_price_volume_partial import (ANALYSIS_ID, ELIGIBILITY_VERSION,
    MarketPoolAccumulator, observations_for_code, pool_summary)


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def fixture():
    cfg = json.loads((ROOT / "configs/m12_continuation.json").read_text(encoding="utf-8"))
    dates = json.loads((ROOT / cfg["calendar"]).read_text(encoding="utf-8"))["trading_dates"]
    codes = ["sh.60000" + str(i) for i in range(8)]
    cfg = dict(cfg, instruments=codes)
    t = np.arange(len(dates))
    frames = {}
    for j, code in enumerate(codes):
        close = 10 * np.exp(.0001 * (j + 1) * t + .001 * np.sin(t / 29 + j))
        frames[code] = pd.DataFrame(dict(date=dates, code=code, open=close * .999, high=close * 1.01,
            low=close * .99, close=close, preclose=np.r_[close[0], close[:-1]], volume=1000000,
            amount=100000000., adjustflag=3., tradestatus=1., isST=0.))
    members = {month: set(codes) for month in old.MONTHS}
    metadata = {month: dict(status="KNOWN", n_members=len(codes)) for month in old.MONTHS}
    return frames, dates, members, metadata, cfg


def analyze(fixture, raw=None, code="sh.600000", config=None, members=None, dates=None):
    frames, calendar, membership, _, cfg = fixture
    return observations_for_code(frames[code] if raw is None else raw, code, calendar if dates is None else dates,
                                 membership if members is None else members, cfg if config is None else config)


def row(obs, month="2020-06"):
    return obs.loc[obs.month.eq(month)].iloc[0]


@pytest.fixture(scope="module")
def baseline(fixture):
    return analyze(fixture)


def test_registered_version_and_exact_105_dependencies(fixture, baseline):
    raw = fixture[0]["sh.600000"].set_index("date")
    r = row(baseline); dates = fixture[1]; i = dates.index(r.anchor_date)
    required = dates[i - 125:i - 20]
    assert r.f10_required_dates == required and len(required) == 105
    expected = math.fsum(math.log(raw.at[d, "close"] / raw.at[d, "preclose"]) for d in required)
    assert r.f10 == expected
    assert r.f10_missing_rows == 0 and r.f10_invalid_increment_rows == 0
    assert r.f10_dependency_start == required[0] and r.f10_dependency_end == required[-1]
    assert baseline.eligibility_version.eq(ELIGIBILITY_VERSION).all() and len(baseline) == 108
    assert r.release_date == dates[i + 1] and r.release_at == dates[i + 1] + "T21:00:00+08:00"
    assert r.label_open_date == dates[i + 2] and r.label_close_date == dates[i + 21]


def test_complete_synthetic_data_retains_old_formula_and_status(fixture, baseline):
    frames, dates, members, _, cfg = fixture
    previous = old.observations_for_code(frames["sh.600000"], "sh.600000", dates, members, cfg)
    for field in ("f10", "label_return", "trend200", "volatility60", "median_amount20"):
        np.testing.assert_allclose(baseline[field], previous[field], atol=3e-13, rtol=1e-10, equal_nan=True)
    for field in ("eligibility_status", "label_status", "pair_status", "historical_rows"):
        pd.testing.assert_series_equal(baseline[field], previous[field])


def test_january_2017_gap_has_only_registered_primary_dependency_effects(fixture, baseline):
    raw = fixture[0]["sh.600000"]
    changed = analyze(fixture, raw.loc[raw.date.ne("2017-01-26")])
    expected_unknown_pairs = {"2016-12", "2017-01", "2017-02", "2017-03", "2017-04", "2017-05", "2017-06", "2017-07"}
    new_bad = changed.loc[baseline.pair_status.eq("PAIRED") & changed.pair_status.ne("PAIRED"), "month"]
    assert set(new_bad) == expected_unknown_pairs
    changed_f10 = changed.loc[baseline.f10.notna() & changed.f10.isna(), "month"]
    assert set(changed_f10) == {"2017-03", "2017-04", "2017-05", "2017-06", "2017-07"}
    assert row(changed, "2017-01").f10 == row(baseline, "2017-01").f10
    assert row(changed, "2017-02").f10 == row(baseline, "2017-02").f10
    assert "MISSING_ANCHOR_QUOTE" in row(changed, "2017-01").unknown_reasons
    assert "UNKNOWN_AMOUNT_WINDOW" in row(changed, "2017-02").unknown_reasons
    assert row(changed, "2016-12").label_status == "UNKNOWN_LABEL_ROWS"
    for month in ("2017-08", "2017-09", "2017-10"):
        r = row(changed, month)
        assert r.pair_status == "PAIRED" and pd.isna(r.trend200)
        assert "UNKNOWN_TREND_WINDOW" in r.descriptive_unknown_reasons
        assert "UNKNOWN_TREND_WINDOW" not in r.eligibility_reasons
    for month in ("2017-03", "2017-04", "2017-05", "2017-06", "2017-07"):
        assert row(changed, month).f10_missing_rows == 1


@pytest.mark.parametrize("offset,affected", [(-126, False), (-125, True), (-21, True), (-20, False)])
def test_f10_exact_boundary_no_extra_anchor_price_dependency(fixture, baseline, offset, affected):
    raw = fixture[0]["sh.600000"]; dates = fixture[1]
    i = dates.index(row(baseline).anchor_date)
    result = row(analyze(fixture, raw.loc[raw.date.ne(dates[i + offset])]))
    if affected:
        assert pd.isna(result.f10) and "UNKNOWN_F10_DEPENDENCIES" in result.unknown_reasons
    else:
        assert result.f10 == row(baseline).f10 and result.pair_status == "PAIRED"


@pytest.mark.parametrize("field", ["open", "high", "low"])
def test_nonmathematical_price_fields_do_not_reject_f10(fixture, baseline, field):
    raw = fixture[0]["sh.600000"].copy(); dates = fixture[1]
    i = dates.index(row(baseline).anchor_date)
    raw.loc[raw.date.eq(dates[i - 50]), field] = np.nan
    result = row(analyze(fixture, raw))
    assert result.f10 == row(baseline).f10 and result.pair_status == "PAIRED"
    assert pd.isna(result.trend200)  # retained legacy descriptor, never a hidden primary gate


@pytest.mark.parametrize("field,value", [("close", 0), ("preclose", np.nan), ("adjustflag", np.nan)])
def test_actual_increment_fields_unknown_never_imputed(fixture, baseline, field, value):
    raw = fixture[0]["sh.600000"].copy(); dates = fixture[1]
    i = dates.index(row(baseline).anchor_date)
    raw.loc[raw.date.eq(dates[i - 50]), field] = value
    result = row(analyze(fixture, raw))
    assert result.f10_invalid_increment_rows == 1 and result.f10_missing_rows == 0
    assert pd.isna(result.f10) and result.eligibility_status == "UNKNOWN"


def test_label_uses_intraday_ratio_plus_19_actual_increments(fixture, baseline):
    raw = fixture[0]["sh.600000"].copy(); dates = fixture[1]
    i = dates.index(row(baseline).anchor_date); lo, hi = i + 2, i + 21
    raw.loc[raw.date.eq(dates[lo]), "preclose"] = np.nan
    raw.loc[raw.date.isin(dates[lo + 1:hi + 1]), ["open", "high", "low"]] = np.nan
    result = row(analyze(fixture, raw))
    assert result.label_status == "VALID" and result.label_return == row(baseline).label_return
    data = fixture[0]["sh.600000"].set_index("date")
    initial = math.log(data.at[dates[lo], "close"] / data.at[dates[lo], "open"])
    log_value = math.fsum([initial] + [math.log(data.at[d, "close"] / data.at[d, "preclose"]) for d in dates[lo + 1:hi + 1]])
    assert result.label_return == float(np.expm1(log_value))
    raw.loc[raw.date.eq(dates[lo + 1]), "preclose"] = np.nan
    result = row(analyze(fixture, raw))
    assert result.label_status == "UNKNOWN_LABEL_DEPENDENCIES" and pd.isna(result.label_return)


def test_labels_keep_status_checks_and_do_not_change_anchor_eligibility(fixture, baseline):
    raw = fixture[0]["sh.600000"].copy(); dates = fixture[1]; i = dates.index(row(baseline).anchor_date)
    raw.loc[raw.date.eq(dates[i + 5]), ["tradestatus", "isST"]] = [0, 1]
    result = row(analyze(fixture, raw))
    assert result.label_status == "VALID" and result.eligibility_status == "ELIGIBLE"
    assert result.label_suspended_sessions == 1 and result.label_st_sessions == 1
    raw.loc[raw.date.eq(dates[i + 21]), "tradestatus"] = 0
    assert row(analyze(fixture, raw)).label_status == "LABEL_ENDPOINT_SUSPENDED"
    raw.loc[raw.date.eq(dates[i + 5]), "isST"] = np.nan
    assert row(analyze(fixture, raw)).label_status == "UNKNOWN_LABEL_STATUS"


def test_membership_identity_history_liquidity_and_anchor_conditions_remain(fixture, baseline):
    raw = fixture[0]["sh.600000"].copy(); dates = fixture[1]; i = dates.index(row(baseline).anchor_date)
    members = deepcopy(fixture[2]); members["2020-06"] = None
    assert row(analyze(fixture, members=members)).eligibility_status == "UNKNOWN"
    members["2020-06"] = set()
    assert row(analyze(fixture, members=members)).eligibility_status == "NOT_HISTORICAL_MEMBER"
    cfg = dict(fixture[4], identity_status_by_code={"sh.600000": "UNKNOWN_IDENTITY"})
    assert row(analyze(fixture, config=cfg)).identity_status == "UNKNOWN_IDENTITY"
    raw.loc[raw.date.isin(dates[i - 19:i + 1]), "amount"] = 19999999.
    assert row(analyze(fixture, raw)).eligibility_status == "INELIGIBLE"
    raw.loc[raw.date.eq(dates[i]), "amount"] = np.nan
    assert row(analyze(fixture, raw)).eligibility_status == "UNKNOWN"
    raw = fixture[0]["sh.600000"].copy()
    raw.loc[raw.date.eq(dates[i]), "tradestatus"] = 0
    assert "ANCHOR_SUSPENDED" in row(analyze(fixture, raw)).known_exclusion_reasons
    raw = fixture[0]["sh.600000"].loc[lambda x: x.date.ge(dates[i - 200])]
    assert "INSUFFICIENT_OBSERVED_HISTORY" in row(analyze(fixture, raw)).known_exclusion_reasons


def test_future_prefix_and_2024_closed_boundary(fixture, baseline):
    raw = fixture[0]["sh.600000"]
    truncated = analyze(fixture, raw.loc[raw.date.le("2020-06-30")])
    fields = ["month", "f10", "f10_required_dates", "f10_missing_rows", "historical_rows", "eligibility_status", "unknown_reasons"]
    pd.testing.assert_frame_equal(truncated.loc[truncated.month.le("2020-06"), fields].reset_index(drop=True),
                                  baseline.loc[baseline.month.le("2020-06"), fields].reset_index(drop=True))
    assert row(baseline, "2021-12").label_status == "PURGED_CROSS_PERIOD"
    assert row(baseline, "2024-12").label_status == "CENSORED_HOLDOUT"
    with pytest.raises(ValueError, match="pre-2025"):
        analyze(fixture, dates=fixture[1] + ["2025-01-02"])


def test_streaming_pool_retains_nan_month_grid_and_version(fixture):
    frames, dates, members, metadata, config = fixture
    accumulator = MarketPoolAccumulator(metadata, config)
    pieces = []
    for code, raw in frames.items():
        obs = observations_for_code(raw.loc[raw.date.ne("2017-01-26")], code, dates, members, config)
        accumulator.add_frame(obs); pieces.append(obs)
    monthly, summary = accumulator.finalize()
    assert len(monthly) == 108 and summary["analysis_id"] == ANALYSIS_ID
    assert monthly.eligibility_version.eq(ELIGIBILITY_VERSION).all()
    assert monthly.loc[monthly.month.eq("2017-08"), "n_pairs"].iloc[0] == 8
    for month in ("2016-12", "2017-01", "2017-02", "2017-03", "2017-04", "2017-05", "2017-06", "2017-07"):
        assert pd.isna(monthly.loc[monthly.month.eq(month), "rank_ic"].iloc[0])
    assert summary["periods"]["development"]["bootstrap"]["n_months"] == 72
    assert summary["periods"]["validation"]["bootstrap"]["n_months"] == 36
    together, other = pool_summary(pd.concat(pieces, ignore_index=True), metadata, config)
    pd.testing.assert_frame_equal(together, monthly)
    assert other["periods"]["development"]["bootstrap"] == summary["periods"]["development"]["bootstrap"]
    json.dumps(summary, allow_nan=False)
    old_rows = old.observations_for_code(frames["sh.600000"], "sh.600000", dates, members, config)
    with pytest.raises(ValueError, match="Cannot mix"):
        MarketPoolAccumulator(metadata, config).add_frame(old_rows)


def test_requires_explicit_continuation_registration(fixture):
    cfg = dict(fixture[4]); cfg.pop("analysis_id")
    with pytest.raises(ValueError, match="eligibility registration"):
        analyze(fixture, config=cfg)
    cfg = dict(fixture[4], eligibility_version="OLD_ALL_FEATURES")
    with pytest.raises(ValueError, match="eligibility registration"):
        analyze(fixture, config=cfg)
