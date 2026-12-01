"""M11 fixed-cohort price-signal diagnostics; deliberately no account model.

Missing observations stay missing. Signals use anchor-time history; labels and
their censoring are separate and cannot change historical feature eligibility.
The 252 joint raw/adjusted observations include explicit suspensions and are
not an asserted listing age. Label endpoints must trade; internal suspensions
remain flagged price proxies. Future ST is flagged without deleting the label.
"""
from collections import Counter
import math

import numpy as np
import pandas as pd


PURPOSE = "PRICE_SIGNAL_RESEARCH_NOT_ACCOUNT_PERFORMANCE"
REQUIRED = ("date", "code", "open", "high", "low", "close", "preclose",
            "volume", "amount", "adjustflag", "tradestatus", "pctChg", "isST")


def spearman_rank_ic(x, y, minimum_pairs=8):
    """Average tied ranks followed by Pearson correlation; no zero imputation."""
    x, y = np.asarray(list(x), dtype=float), np.asarray(list(y), dtype=float)
    if x.ndim != 1 or y.ndim != 1 or x.shape != y.shape:
        raise ValueError("Spearman inputs must be matching one-dimensional arrays")
    if minimum_pairs < 2:
        raise ValueError("minimum_pairs must be at least two")
    valid = np.isfinite(x) & np.isfinite(y)
    x, y = x[valid], y[valid]
    result = dict(n_pairs=len(x), rank_ic=None, ic_status="INSUFFICIENT_PAIRS",
                  signal_unique=len(np.unique(x)), label_unique=len(np.unique(y)))
    if len(x) < minimum_pairs:
        return result
    if result["signal_unique"] < 2 or result["label_unique"] < 2:
        result["ic_status"] = "CONSTANT_SIGNAL_OR_LABEL"
        return result
    rx = pd.Series(x).rank(method="average").to_numpy()
    ry = pd.Series(y).rank(method="average").to_numpy()
    rx, ry = rx - rx.mean(), ry - ry.mean()
    result.update(rank_ic=float(np.clip(np.dot(rx, ry) / np.sqrt(np.dot(rx, rx) * np.dot(ry, ry)), -1, 1)),
                  ic_status="VALID")
    return result


def calendar_block_bootstrap(values, block_months=6, draws=5000, seed=20261201,
                             minimum_valid_months=12, confidence_level=.95):
    """Circular blocks of the original month grid, including NaN positions.

Undefined resample means are counted and omitted from percentile calculation,
never changed to zero. The reported mean always uses the original valid months.
"""
    values = np.asarray(values, dtype=float)
    if values.ndim != 1 or np.isinf(values).any():
        raise ValueError("Bootstrap needs a one-dimensional finite-or-NaN month grid")
    if confidence_level != .95:
        raise ValueError("Only the registered 95% percentile interval is supported")
    if any(type(v) is not int or v <= 0 for v in (block_months, draws, minimum_valid_months)):
        raise ValueError("Bootstrap counts must be positive integers")
    n, valid = len(values), int(np.isfinite(values).sum())
    result = dict(n_months=n, n_valid_months=valid, n_missing_months=n - valid,
                  mean=float(np.nanmean(values)) if valid else None,
                  confidence_level=.95, ci_low=None, ci_high=None,
                  block_months=block_months, draws_requested=draws, seed=seed,
                  n_valid_draws=0, n_undefined_draws=0,
                  status="INSUFFICIENT_VALID_MONTHS", time_grid="ORIGINAL_CALENDAR_MONTHS_WITH_NAN")
    if valid < minimum_valid_months:
        return result
    starts = np.random.default_rng(seed).integers(0, n, size=(draws, math.ceil(n / block_months)))
    indices = ((starts[..., None] + np.arange(block_months)) % n).reshape(draws, -1)[:, :n]
    sample = values[indices]
    denominator = np.isfinite(sample).sum(axis=1)
    defined = denominator > 0
    means = np.nansum(sample[defined], axis=1) / denominator[defined]
    result.update(n_valid_draws=int(defined.sum()), n_undefined_draws=int((~defined).sum()))
    if len(means):
        low, high = np.quantile(means, [.025, .975], method="linear")
        result.update(ci_low=float(low), ci_high=float(high), status="VALID")
    else:
        result["status"] = "NO_DEFINED_RESAMPLE_MEANS"
    return result


def _configuration(config):
    if config.get("purpose") != PURPOSE or config.get("holdout_open") is not False:
        raise ValueError("M11 price-only scope and closed final holdout required")
    if config.get("real_accounts_authorized") is not False or config.get("paper_live") is not False:
        raise ValueError("Account and paper/live analysis are outside M11")
    if (config.get("label_type", "simple_adjusted_price_return") != "simple_adjusted_price_return"
            or config.get("risk_ddof", 1) != 1 or config.get("purge_labels_crossing_period", True) is not True):
        raise ValueError("Registered simple labels, sample risk and period purging are required")
    codes = config["instruments"]
    if not codes or len(codes) != len(set(codes)):
        raise ValueError("Fixed instrument list must be nonempty and unique")
    start, end = config["start"], config["end"]
    if start > end or end > "2024-12-31":
        raise ValueError("Final holdout dates cannot enter M11")
    dev, val = config["development"], config["validation"]
    if not start <= dev[0] <= dev[1] < val[0] <= val[1] <= end:
        raise ValueError("Development and validation must be ordered and disjoint")
    short, long = config["momentum_lags"]
    fields = [short, long, config["trend_window"], config["risk_window"], config["minimum_history"],
              config["liquidity_window"], config["signal_release_delay"], config["label_open_offset"],
              config["label_close_offset"], config["minimum_cross_section"]]
    if any(type(v) is not int or v <= 0 for v in fields) or short >= long:
        raise ValueError("Positive integer windows and ordered momentum lags required")
    if not config["signal_release_delay"] < config["label_open_offset"] <= config["label_close_offset"]:
        raise ValueError("Labels must follow conservative signal release")
    if config["risk_window"] < 2 or config["minimum_cross_section"] < 2:
        raise ValueError("Risk and cross-section require at least two observations")
    if not np.isfinite(config["median_amount_min_cny"]) or config["median_amount_min_cny"] < 0:
        raise ValueError("Invalid liquidity threshold")
    return codes, pd.period_range(dev[0][:7], val[1][:7], freq="M")


def _panel(panel, flag, dates, codes, config):
    missing = set(REQUIRED) - set(panel.columns)
    if missing:
        raise ValueError("Panel missing columns: " + ", ".join(sorted(missing)))
    frame = panel.loc[:, list(REQUIRED)].copy()
    parsed = pd.to_datetime(frame["date"], format="%Y-%m-%d", errors="raise")
    if not (parsed.dt.strftime("%Y-%m-%d") == frame["date"]).all():
        raise ValueError("Dates must use exact ISO strings")
    if ((frame["date"] < config["start"]) | (frame["date"] > config["end"])).any():
        raise ValueError("Panel outside frozen range / final holdout is closed")
    if not set(frame["code"]).issubset(codes) or not set(frame["date"]).issubset(dates):
        raise ValueError("Panel contains an unregistered code or non-calendar date")
    if frame.duplicated(["date", "code"]).any():
        raise ValueError("Duplicate date/code rows require explicit revision resolution upstream")
    for name in REQUIRED[2:]:
        frame[name] = pd.to_numeric(frame[name], errors="coerce")
    # Missing flags are unknown data; contradictory nonmissing flags block.
    if (frame["adjustflag"].notna() & frame["adjustflag"].ne(flag)).any():
        raise ValueError("Wrong raw/adjusted price basis")
    return frame


def _period(day, config):
    for name in ("development", "validation"):
        if config[name][0] <= day <= config[name][1]:
            return name
    return None


def _distribution(values):
    values = pd.to_numeric(pd.Series(values), errors="coerce").to_numpy(dtype=float)
    values = values[np.isfinite(values)]
    if not len(values):
        return dict(count=0, mean=None, minimum=None, q25=None, median=None, q75=None, maximum=None)
    a, b, c = np.quantile(values, [.25, .5, .75])
    return dict(count=len(values), mean=float(values.mean()), minimum=float(values.min()),
                q25=float(a), median=float(b), q75=float(c), maximum=float(values.max()))


def analyze_panel(raw_panel, adjusted_panel, trading_dates, config):
    """Return observations, 108-month diagnostics and JSON-safe summaries.

    The configured monthly grid and cohort are retained even without quotes.
    No annualized account return, wealth, costs or capital comparison is made.
    """
    codes, months = _configuration(config)
    dates = list(trading_dates)
    if not dates or dates != sorted(set(dates)):
        raise ValueError("Trading calendar must be nonempty, sorted and unique")
    parsed = pd.to_datetime(dates, format="%Y-%m-%d", errors="raise")
    if list(parsed.strftime("%Y-%m-%d")) != dates or dates[0] < config["start"] or dates[-1] > config["end"]:
        raise ValueError("Calendar outside frozen range / final holdout is closed")
    raw = _panel(raw_panel, 3, set(dates), set(codes), config)
    adjusted = _panel(adjusted_panel, 1, set(dates), set(codes), config)
    positions = {d: i for i, d in enumerate(dates)}
    anchors = {d[:7]: d for d in dates}
    # A truncated calendar ending mid-month does not establish a month end.
    # The normal registered calendar is complete through config['end'].
    if dates[-1] != config["end"] and dates[-1] != str(pd.Period(dates[-1][:7], "M").end_time.date()):
        anchors.pop(dates[-1][:7], None)
    short, long = config["momentum_lags"]
    trend_n, risk_n, liquidity_n = (config[k] for k in ("trend_window", "risk_window", "liquidity_window"))
    observations = []
    for code in codes:
        original_raw = raw.loc[raw.code == code].set_index("date")
        original_adjusted = adjusted.loc[adjusted.code == code].set_index("date")
        rp = np.array([d in original_raw.index for d in dates])
        ap = np.array([d in original_adjusted.index for d in dates])
        r, a = original_raw.reindex(dates), original_adjusted.reindex(dates)
        prices = a.close.to_numpy(dtype=float)
        open_prices = a.open.to_numpy(dtype=float)
        amounts = r.amount.to_numpy(dtype=float)
        status, st = r.tradestatus.to_numpy(dtype=float), r.isST.to_numpy(dtype=float)
        basis = (r.adjustflag.to_numpy() == 3) & (a.adjustflag.to_numpy() == 1)
        both = rp & ap
        history = both.cumsum()

        def window(i, n, values, positive=True):
            if i + 1 < n:
                return None
            sl = slice(i - n + 1, i + 1)
            valid = np.isfinite(values[sl]) & ((values[sl] > 0) if positive else (values[sl] >= 0))
            return values[sl] if both[sl].all() and basis[sl].all() and valid.all() else None

        for month in months:
            month = str(month)
            day = anchors.get(month)
            period = _period(day or month + "-01", config)
            record = dict(month=month, code=code, anchor_date=day, period=period,
                release_date=None, release_at=None, label_open_date=None, label_close_date=None,
                f10=None, trend200=None, trend200_above=None, volatility60=None, median_amount20=None,
                historical_rows=0, raw_historical_rows=0, adjusted_historical_rows=0,
                first_observed_raw_date=None, raw_anchor_tradestatus=None, raw_anchor_is_st=None,
                eligibility_status="UNKNOWN", eligibility_reasons=[], known_exclusion_reasons=[], unknown_reasons=[],
                label_status="NO_ANCHOR_CALENDAR", label_return=None, label_missing_rows=None,
                label_suspended_sessions=None, label_st_sessions=None, pair_status="NOT_PAIRED")
            if day is None:
                record["unknown_reasons"] = ["NO_ANCHOR_CALENDAR"]
                record["eligibility_reasons"] = ["NO_ANCHOR_CALENDAR"]
                observations.append(record)
                continue
            i = positions[day]
            release_i = i + config["signal_release_delay"]
            if release_i < len(dates):
                record.update(release_date=dates[release_i], release_at=dates[release_i] + "T21:00:00+08:00")
            seen_raw = np.flatnonzero(rp[:i + 1])
            record.update(historical_rows=int(history[i]), raw_historical_rows=int(rp[:i + 1].sum()),
                          adjusted_historical_rows=int(ap[:i + 1].sum()),
                          first_observed_raw_date=dates[seen_raw[0]] if len(seen_raw) else None)
            source_failures = config.get("source_query_failures", {}).get(code, [])
            unknown = ["SOURCE_" + kind.upper() + "_QUERY_FAILED" for kind in source_failures if kind in {"raw", "adjusted"}]
            source_unknown = bool(unknown)
            exclusions = []
            if not both[i]:
                unknown.append("MISSING_ANCHOR_QUOTE")
            if history[i] < config["minimum_history"] and not source_unknown:
                exclusions.append("INSUFFICIENT_OBSERVED_HISTORY")
            for value, key, allowed in ((status[i], "raw_anchor_tradestatus", (0, 1)), (st[i], "raw_anchor_is_st", (0, 1))):
                if np.isfinite(value) and value in allowed:
                    record[key] = int(value)
                else:
                    unknown.append("UNKNOWN_" + key.upper())
            if status[i] == 0:
                exclusions.append("ANCHOR_SUSPENDED")
            if st[i] == 1:
                exclusions.append("ANCHOR_ST")
            momentum = window(i, long + 1, prices)
            trend = window(i, trend_n, prices)
            risk = window(i, risk_n + 1, prices)
            amount = window(i, liquidity_n, amounts, positive=False)
            for values, reason in ((momentum, "UNKNOWN_MOMENTUM_WINDOW"), (trend, "UNKNOWN_TREND_WINDOW"),
                                   (risk, "UNKNOWN_RISK_WINDOW"), (amount, "UNKNOWN_AMOUNT_WINDOW")):
                if values is None:
                    unknown.append(reason)
            if momentum is not None:
                with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
                    momentum_value = float(np.log(prices[i - short] / prices[i - long]))
                if np.isfinite(momentum_value):
                    record["f10"] = momentum_value
                else:
                    unknown.append("UNKNOWN_NONFINITE_MOMENTUM")
            if trend is not None:
                scale = float(np.max(trend))
                mean = float(np.mean(trend / scale) * scale)
                record.update(trend200=float(prices[i] / mean - 1), trend200_above=bool(prices[i] > mean))
            if risk is not None:
                with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
                    returns = risk[1:] / risk[:-1] - 1
                    volatility = float(np.std(returns, ddof=1) * np.sqrt(252))
                if np.isfinite(volatility):
                    record["volatility60"] = volatility
                else:
                    unknown.append("UNKNOWN_NONFINITE_RISK")
            if amount is not None:
                record["median_amount20"] = float(np.median(amount))
                if record["median_amount20"] < config["median_amount_min_cny"]:
                    exclusions.append("LOW_MEDIAN_AMOUNT")
            record.update(eligibility_status="UNKNOWN" if unknown else ("INELIGIBLE" if exclusions else "ELIGIBLE"),
                          eligibility_reasons=unknown + exclusions, known_exclusion_reasons=exclusions, unknown_reasons=unknown)
            lo, hi = i + config["label_open_offset"], i + config["label_close_offset"]
            record["label_open_date"] = dates[lo] if lo < len(dates) else None
            record["label_close_date"] = dates[hi] if hi < len(dates) else None
            period_end = config[period][1]
            remaining_period = np.searchsorted(dates, period_end, side="right") - i - 1
            if (hi < len(dates) and dates[hi] > period_end) or (dates[-1] >= period_end and config["label_close_offset"] > remaining_period):
                record["label_status"] = "PURGED_CROSS_PERIOD" if period == "development" else "CENSORED_HOLDOUT"
            elif hi >= len(dates):
                record["label_status"] = "CENSORED_CALENDAR_BOUNDARY"
            else:
                sl = slice(lo, hi + 1)
                record.update(label_missing_rows=int((~both[sl]).sum()),
                              label_suspended_sessions=int((status[sl] == 0).sum()),
                              label_st_sessions=int((st[sl] == 1).sum()))
                if not both[sl].all():
                    record["label_status"] = "UNKNOWN_LABEL_ROWS"
                elif not basis[sl].all() or not np.isfinite(prices[sl]).all() or (prices[sl] <= 0).any() or not np.isfinite(open_prices[lo]) or open_prices[lo] <= 0:
                    record["label_status"] = "UNKNOWN_LABEL_PRICES"
                elif not np.isin(status[sl], [0, 1]).all() or not np.isin(st[sl], [0, 1]).all():
                    record["label_status"] = "UNKNOWN_LABEL_STATUS"
                elif status[lo] != 1 or status[hi] != 1:
                    record["label_status"] = "LABEL_ENDPOINT_SUSPENDED"
                else:
                    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
                        label = float(prices[hi] / open_prices[lo] - 1)
                    if np.isfinite(label):
                        record.update(label_status="VALID", label_return=label)
                    else:
                        record["label_status"] = "UNKNOWN_LABEL_PRICES"
            if source_unknown:
                record["label_status"] = "UNKNOWN_SOURCE_QUERY"
                record["label_return"] = None
            record["pair_status"] = ("PAIRED" if record["eligibility_status"] == "ELIGIBLE" and record["label_status"] == "VALID"
                                     else ("FEATURE_" + record["eligibility_status"] if record["eligibility_status"] != "ELIGIBLE" else record["label_status"]))
            observations.append(record)
    observations = pd.DataFrame(observations).sort_values(["month", "code"], kind="stable").reset_index(drop=True)
    monthly = []
    for month, group in observations.groupby("month", sort=True):
        paired = group.loc[group.pair_status == "PAIRED"]
        ic = spearman_rank_ic(paired.f10, paired.label_return, config["minimum_cross_section"])
        monthly.append(dict(month=month, anchor_date=group.iloc[0].anchor_date, period=group.iloc[0].period,
                            n_sample=len(group), n_eligible=int((group.eligibility_status == "ELIGIBLE").sum()),
                            n_unknown=int((group.eligibility_status == "UNKNOWN").sum()),
                            n_ineligible=int((group.eligibility_status == "INELIGIBLE").sum()),
                            n_labels_valid=int((group.label_status == "VALID").sum()), **ic))
    monthly = pd.DataFrame(monthly)
    period_summaries = {}
    for period in ("development", "validation"):
        month_group = monthly.loc[monthly.period == period]
        obs_group = observations.loc[observations.period == period]
        inference = calendar_block_bootstrap(month_group.rank_ic.to_numpy(dtype=float), **config["bootstrap"])
        if inference["ci_low"] is None:
            conclusion = "INSUFFICIENT_VALID_MONTHS"
        elif inference["ci_low"] > 0:
            conclusion = "LIMITED_POSITIVE_PRICE_RANKING_EVIDENCE"
        elif inference["ci_high"] < 0:
            conclusion = "DIRECTION_NOT_SUPPORTED"
        else:
            conclusion = "INCONCLUSIVE"
        valid_ic = month_group.rank_ic.dropna()
        period_summaries[period] = dict(bootstrap=inference, conclusion=conclusion,
            positive_ic_fraction=float((valid_ic > 0).mean()) if len(valid_ic) else None,
            zero_ic_months=int((valid_ic == 0).sum()), negative_ic_months=int((valid_ic < 0).sum()),
            eligibility_counts={k: int(v) for k, v in obs_group.eligibility_status.value_counts().items()},
            label_counts={k: int(v) for k, v in obs_group.label_status.value_counts().items()},
            feature_distributions={name: _distribution(obs_group[name]) for name in ("f10", "trend200", "volatility60", "median_amount20")},
            paired_count_distribution=_distribution(month_group.n_pairs),
            reason_counts=dict(Counter(reason for reasons in obs_group.eligibility_reasons for reason in reasons)))
    by_code = []
    for code, group in observations.groupby("code", sort=True):
        by_code.append(dict(code=code, months=len(group), eligible=int((group.eligibility_status == "ELIGIBLE").sum()),
                            paired=int((group.pair_status == "PAIRED").sum()),
                            eligibility_counts={k: int(v) for k, v in group.eligibility_status.value_counts().items()},
                            label_counts={k: int(v) for k, v in group.label_status.value_counts().items()}))
    summary = dict(study_id=config["study_id"], purpose=PURPOSE, primary_period="validation",
                   observation_count=len(observations), month_count=len(monthly), instruments=list(codes),
                   periods=period_summaries, per_instrument=by_code,
                   definitions=dict(label="adjusted_close[D+21]/adjusted_open[D+2]-1", f10="ln(P[D-21]/P[D-126])",
                                    volatility="60 simple daily returns; sample std ddof=1 times sqrt(252)",
                                    trend="close/mean(last 200 closes)-1; above uses strict greater-than",
                                    history="dates with both raw and adjusted records; explicit suspension counts; first observed is not asserted listing date",
                                    interval="95% percentile circular 6-month block bootstrap on original month grid",
                                    development_labels="end by 2021-12-31; no cross-period outcomes"),
                   limitations=["Fixed vendor retrospective historical cohort, not an independent point-in-time whole-market sample.",
                                "Vendor-adjusted price labels are price proxies, not investor total returns or executable trades.",
                                "Missing and censored outcomes remain unknown; no zero/cash return imputation.",
                                "No account, costs, CAGR, Sharpe, capital comparison or cost-after alpha.",
                                "2022-2024 is already-observed validation; 2025 onward remains closed."])
    return observations, monthly, summary
