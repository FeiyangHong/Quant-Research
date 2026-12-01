"""Synthetic-only M11 analytics tests: no market source or realized-result IO."""
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant_research.price_volume import analyze_panel, calendar_block_bootstrap, spearman_rank_ic


@pytest.fixture(scope="module")
def panel():
    config = json.loads((Path(__file__).resolve().parents[1] / "configs/m11_price_volume.json").read_text(encoding="utf-8"))
    dates = pd.bdate_range(config["start"], config["end"]).strftime("%Y-%m-%d").tolist()
    n = len(dates)
    parts = []
    for j, code in enumerate(config["instruments"]):
        price = np.exp(.00005 * (j + 1) * np.arange(n)) * 10
        parts.append(pd.DataFrame(dict(date=dates, code=code, open=price * .999,
            high=price * 1.01, low=price * .99, close=price, preclose=np.r_[price[0], price[:-1]],
            volume=10000000., amount=100000000., adjustflag=3, tradestatus=1, pctChg=.1, isST=0)))
    raw = pd.concat(parts, ignore_index=True)
    adjusted = raw.assign(adjustflag=1)
    return raw, adjusted, dates, config


@pytest.fixture(scope="module")
def baseline(panel):
    return analyze_panel(*panel)


def observe(result, month="2020-06", code=None):
    rows = result[0].loc[result[0].month == month]
    return rows.loc[rows.code == code].iloc[0] if code else rows.iloc[0]


def test_registered_config_full_grid_and_no_account_metrics(panel, baseline):
    obs, monthly, summary = baseline
    assert len(obs) == 20 * 108 and len(monthly) == 108
    assert obs.groupby("month").size().eq(20).all()
    assert monthly.period.value_counts().to_dict() == {"development": 72, "validation": 36}
    assert summary["periods"]["validation"]["bootstrap"]["draws_requested"] == 5000
    assert summary["periods"]["validation"]["bootstrap"]["confidence_level"] == .95
    assert set(summary["periods"]) == {"development", "validation"}
    assert not ({"cagr", "sharpe", "nav", "wealth", "account_return"} & set(summary))
    json.dumps(summary, allow_nan=False)


def test_exact_signal_clock_label_and_descriptors(panel, baseline):
    raw, adj, dates, config = panel
    code = config["instruments"][0]
    row = observe(baseline, code=code)
    i = dates.index(row.anchor_date)
    prices = adj.loc[adj.code == code].set_index("date")
    assert row.release_date == dates[i + 1]
    assert row.release_at == dates[i + 1] + "T21:00:00+08:00"
    assert row.label_open_date == dates[i + 2] and row.label_close_date == dates[i + 21]
    assert row.f10 == pytest.approx(.00005 * 105)
    assert row.label_return == pytest.approx(np.exp(.00005 * 19) / .999 - 1)
    close = prices.close.to_numpy()
    assert row.trend200 == pytest.approx(close[i] / close[i - 199:i + 1].mean() - 1)
    assert row.trend200_above == True
    assert row.volatility60 == pytest.approx(np.std(close[i - 59:i + 1] / close[i - 60:i] - 1, ddof=1) * np.sqrt(252))
    assert row.median_amount20 == 100000000
    assert row.pair_status == "PAIRED"


def test_prefix_invariance_features_and_completed_labels(panel, baseline):
    raw, adj, dates, config = panel
    cutoff = "2020-06-30"
    partial = analyze_panel(raw.loc[raw.date <= cutoff], adj.loc[adj.date <= cutoff], dates, config)
    fields = ["month", "code", "anchor_date", "f10", "trend200", "volatility60", "median_amount20",
              "historical_rows", "eligibility_status", "eligibility_reasons"]
    expected = baseline[0].loc[baseline[0].month <= "2020-06", fields].reset_index(drop=True)
    actual = partial[0].loc[partial[0].month <= "2020-06", fields].reset_index(drop=True)
    pd.testing.assert_frame_equal(actual, expected)
    label_fields = ["code", "month", "label_status", "label_return", "pair_status"]
    pd.testing.assert_frame_equal(partial[0].loc[partial[0].month <= "2020-05", label_fields].reset_index(drop=True),
                                  baseline[0].loc[baseline[0].month <= "2020-05", label_fields].reset_index(drop=True))


def test_missing_price_and_liquidity_are_unknown_not_zero(panel):
    raw, adj, dates, cfg = panel
    raw, adj = raw.copy(), adj.copy()
    code = cfg["instruments"][0]
    raw.loc[(raw.code == code) & (raw.date == "2020-06-30"), "amount"] = np.nan
    adj.loc[(adj.code == code) & (adj.date == "2020-06-30"), "close"] = np.nan
    row = observe(analyze_panel(raw, adj, dates, cfg), code=code)
    assert row.eligibility_status == "UNKNOWN"
    assert "UNKNOWN_AMOUNT_WINDOW" in row.unknown_reasons
    assert pd.isna(row.median_amount20) and pd.isna(row.f10)
    assert row.label_status == "VALID" and pd.notna(row.label_return)
    assert row.pair_status == "FEATURE_UNKNOWN"


def test_missing_label_and_cross_period_purges(panel, baseline):
    raw, adj, dates, cfg = panel
    code = cfg["instruments"][0]
    row = observe(baseline, code=code)
    adj = adj.loc[~((adj.code == code) & (adj.date == row.label_close_date))]
    result = analyze_panel(raw, adj, dates, cfg)
    absent = observe(result, code=code)
    assert absent.eligibility_status == "ELIGIBLE"
    assert absent.label_status == "UNKNOWN_LABEL_ROWS" and pd.isna(absent.label_return)
    december = result[0].loc[result[0].month == "2021-12"]
    assert december.label_status.eq("PURGED_CROSS_PERIOD").all()
    assert december.label_return.isna().all()
    assert result[0].loc[result[0].month == "2024-12", "label_status"].eq("CENSORED_HOLDOUT").all()


def test_internal_suspension_and_future_st_keep_price_label(panel, baseline):
    raw, adj, dates, cfg = panel
    raw = raw.copy(); code = cfg["instruments"][0]
    original = observe(baseline, code=code)
    middle = dates[dates.index(original.anchor_date) + 5]
    raw.loc[(raw.code == code) & (raw.date == middle), ["tradestatus", "isST"]] = [0, 1]
    row = observe(analyze_panel(raw, adj, dates, cfg), code=code)
    assert row.label_status == "VALID" and row.label_return == original.label_return
    assert row.label_suspended_sessions == 1 and row.label_st_sessions == 1
    assert row.eligibility_status == "ELIGIBLE"


def test_suspended_endpoint_is_censored_but_features_do_not_change(panel, baseline):
    raw, adj, dates, cfg = panel
    raw = raw.copy(); code = cfg["instruments"][0]
    original = observe(baseline, code=code)
    raw.loc[(raw.code == code) & (raw.date == original.label_open_date), "tradestatus"] = 0
    row = observe(analyze_panel(raw, adj, dates, cfg), code=code)
    assert row.label_status == "LABEL_ENDPOINT_SUSPENDED" and pd.isna(row.label_return)
    assert row.f10 == original.f10 and row.eligibility_status == original.eligibility_status


def test_nonfinite_price_ratio_cannot_be_a_valid_label(panel, baseline):
    raw, adj, dates, cfg = panel
    adj = adj.copy(); code = cfg["instruments"][0]
    original = observe(baseline, code=code)
    adj.loc[(adj.code == code) & (adj.date == original.label_open_date), "open"] = 1e-300
    adj.loc[(adj.code == code) & (adj.date == original.label_close_date), "close"] = 1e300
    row = observe(analyze_panel(raw, adj, dates, cfg), code=code)
    assert row.label_status == "UNKNOWN_LABEL_PRICES" and pd.isna(row.label_return)


def test_known_entry_exclusions_and_suspension_history(panel, baseline):
    raw, adj, dates, cfg = panel
    raw = raw.copy(); codes = cfg["instruments"]
    raw.loc[(raw.code == codes[0]) & (raw.date == "2020-06-30"), "tradestatus"] = 0
    raw.loc[(raw.code == codes[1]) & (raw.date == "2020-06-30"), "isST"] = 1
    raw.loc[(raw.code == codes[2]) & (raw.date.between("2020-05-01", "2020-06-30")), "amount"] = 19999999
    result = analyze_panel(raw, adj, dates, cfg)
    for code, reason in zip(codes[:3], ["ANCHOR_SUSPENDED", "ANCHOR_ST", "LOW_MEDIAN_AMOUNT"]):
        row = observe(result, code=code)
        assert row.eligibility_status == "INELIGIBLE" and reason in row.eligibility_reasons
        assert row.historical_rows == observe(baseline, code=code).historical_rows


def test_history_rows_are_not_invented_listing_age(panel):
    raw, adj, dates, cfg = panel
    code = cfg["instruments"][0]
    first = "2015-11-02"
    raw = raw.loc[(raw.code != code) | (raw.date >= first)]
    adj = adj.loc[(adj.code != code) | (adj.date >= first)]
    row = observe(analyze_panel(raw, adj, dates, cfg), month="2016-09", code=code)
    assert row.first_observed_raw_date == first
    assert row.historical_rows < 252 and "INSUFFICIENT_OBSERVED_HISTORY" in row.eligibility_reasons
    assert row.eligibility_status == "INELIGIBLE"


def test_spearman_ties_missing_constants_and_minimum():
    x = [1, 1, 3, 4, 5, 6, 7, 8]
    y = [1, 2, 2, 4, 5, 6, 7, 8]
    assert spearman_rank_ic(x, y)["rank_ic"] == pytest.approx(40.75 / 41.5)
    assert spearman_rank_ic(x[:7], y[:7])["rank_ic"] is None
    assert spearman_rank_ic([1] * 8, y)["ic_status"] == "CONSTANT_SIGNAL_OR_LABEL"
    assert spearman_rank_ic(range(8), reversed(range(8)))["rank_ic"] == pytest.approx(-1)


def test_equal_price_ratios_remain_ties_despite_price_levels(panel):
    raw, adj, dates, cfg = panel
    adj = adj.copy()
    anchor = "2020-06-30"
    i = dates.index(anchor)
    for j, code in enumerate(cfg["instruments"]):
        scale = 2. ** j
        adj.loc[(adj.code == code) & (adj.date == dates[i - 126]), "close"] = scale
        adj.loc[(adj.code == code) & (adj.date == dates[i - 21]), "close"] = 2 * scale
    obs, monthly, _ = analyze_panel(raw, adj, dates, cfg)
    assert obs.loc[obs.month == "2020-06", "f10"].nunique() == 1
    row = monthly.loc[monthly.month == "2020-06"].iloc[0]
    assert row.ic_status == "CONSTANT_SIGNAL_OR_LABEL" and pd.isna(row.rank_ic)


def test_bootstrap_keeps_original_time_grid_and_undefined_draws():
    values = np.array([.2] * 12 + [np.nan] * 60)
    result = calendar_block_bootstrap(values, draws=1000)
    assert result["n_months"] == 72 and result["n_valid_months"] == 12
    assert result["n_undefined_draws"] > 0
    assert result["n_valid_draws"] + result["n_undefined_draws"] == 1000
    assert result["mean"] == pytest.approx(.2)
    assert result["ci_low"] == pytest.approx(.2) and result["ci_high"] == pytest.approx(.2)
    fewer = calendar_block_bootstrap([0] * 11 + [np.nan] * 25)
    assert fewer["mean"] == 0 and fewer["ci_low"] is None
    with pytest.raises(ValueError, match="95%"):
        calendar_block_bootstrap([0] * 12, confidence_level=.9)


def test_no_2025_or_wrong_price_basis_or_duplicate_rows(panel):
    raw, adj, dates, cfg = panel
    future = raw.iloc[[0]].assign(date="2025-01-02")
    with pytest.raises(ValueError, match="holdout"):
        analyze_panel(pd.concat([raw, future]), adj, dates, cfg)
    with pytest.raises(ValueError, match="holdout"):
        analyze_panel(raw, adj, dates + ["2025-01-02"], cfg)
    with pytest.raises(ValueError, match="Duplicate"):
        analyze_panel(pd.concat([raw, raw.iloc[[0]]]), adj, dates, cfg)
    with pytest.raises(ValueError, match="basis"):
        analyze_panel(raw, adj.assign(adjustflag=2), dates, cfg)


def test_empty_sources_preserve_all_slots(panel):
    raw, adj, dates, cfg = panel
    obs, monthly, summary = analyze_panel(raw.iloc[:0], adj.iloc[:0], dates, cfg)
    assert len(obs) == 2160 and len(monthly) == 108
    assert obs.eligibility_status.eq("UNKNOWN").all() and monthly.rank_ic.isna().all()
    assert obs.label_return.isna().all()
    assert summary["periods"]["validation"]["bootstrap"]["ci_low"] is None


def test_incomplete_calendar_does_not_invent_a_month_end(panel):
    raw, adj, dates, cfg = panel
    last = "2020-06-15"
    obs, monthly, _ = analyze_panel(raw.loc[raw.date <= last], adj.loc[adj.date <= last],
                                    [d for d in dates if d <= last], cfg)
    assert len(monthly) == 108
    assert obs.loc[obs.month == "2020-06", "anchor_date"].isna().all()
    assert obs.loc[obs.month == "2020-05", "anchor_date"].eq("2020-05-29").all()
