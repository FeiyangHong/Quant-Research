"""Streaming M12 price diagnostics, with no account or vendor-adjusted prices.

EX_REFERENCE_CHAIN_PRICE_PROXY uses each day's raw ex-reference preclose.
A missing calendar row or invalid positive price/reference breaks the chain.
The next valid row starts a new arbitrary positive scale: no feature or label
may bridge segments. This is a price proxy, never an investor total return.
252 observations count raw rows, including explicit suspensions, not legal
listing age. Historical membership and price availability remain separate.
"""
from array import array
from collections import Counter
import re

import numpy as np
import pandas as pd

from .price_volume import PURPOSE, calendar_block_bootstrap, spearman_rank_ic


STUDY_ID = "M12_MARKET_PRICE_VOLUME_V1"
PRICE_BASIS = "EX_REFERENCE_CHAIN_PRICE_PROXY"
RAW_FIELDS = ("date", "code", "open", "high", "low", "close", "preclose",
              "volume", "amount", "adjustflag", "tradestatus", "isST")
FEATURES = ("f10", "trend200", "volatility60", "median_amount20")
MONTHS = tuple(str(m) for m in pd.period_range("2016-01", "2024-12", freq="M"))
BOOTSTRAP = dict(block_months=6, draws=5000, seed=20261201,
                 minimum_valid_months=12, confidence_level=.95)


def _config(config):
    if config.get("study_id") != STUDY_ID or config.get("purpose") != PURPOSE:
        raise ValueError("Explicit M12 price research registration required")
    if any(config.get(k) is not False for k in ("holdout_open", "paper_live", "real_accounts_authorized")):
        raise ValueError("Final holdout and account operations must remain closed")
    if config.get("price_basis", config.get("source_price_basis")) != PRICE_BASIS:
        raise ValueError("M12 requires its distinct ex-reference chain price basis")
    fixed = dict(start="2015-01-01", end="2024-12-31", development=["2016-01-01", "2021-12-31"],
                 validation=["2022-01-01", "2024-12-31"], momentum_lags=[21, 126], trend_window=200,
                 risk_window=60, minimum_history=252, liquidity_window=20, median_amount_min_cny=20000000,
                 signal_release_delay=1, label_open_offset=2, label_close_offset=21, minimum_cross_section=8)
    if any(config.get(k) != v for k, v in fixed.items()) or config.get("bootstrap") != BOOTSTRAP:
        raise ValueError("Configuration differs from the registered M12 statistics")
    if (config.get("risk_ddof", 1) != 1 or config.get("purge_labels_crossing_period", True) is not True
            or config.get("label_type", "simple_reference_chain_price_return") != "simple_reference_chain_price_return"):
        raise ValueError("Sample volatility and cross-period purging are required")


def _period(month):
    return "development" if month <= "2021-12" else "validation"


def _calendar(dates, config):
    days = list(dates)
    if not days or days != sorted(set(days)):
        raise ValueError("Unique sorted trading calendar required")
    parsed = pd.to_datetime(days, format="%Y-%m-%d", errors="raise")
    if list(parsed.strftime("%Y-%m-%d")) != days or days[0] < config["start"] or days[-1] > config["end"]:
        raise ValueError("Calendar outside registered pre-2025 range")
    return days


def _raw(raw_df, code, days):
    if set(RAW_FIELDS) - set(raw_df.columns):
        raise ValueError("Missing required raw fields")
    # Extra columns, including fundamentals, are deliberately never read.
    frame = raw_df.loc[:, list(RAW_FIELDS)].copy()
    if not frame.code.eq(code).all() or frame.date.duplicated().any():
        raise ValueError("One code and unique raw dates required")
    if not set(frame.date).issubset(days):
        raise ValueError("Raw date outside supplied calendar / final holdout closed")
    for name in RAW_FIELDS[2:]:
        frame[name] = pd.to_numeric(frame[name], errors="coerce")
    if (frame.adjustflag.notna() & frame.adjustflag.ne(3)).any():
        raise ValueError("Only raw adjustflag=3 is accepted; never relabel this chain as flag=1")
    return frame.set_index("date").reindex(days), np.isin(days, frame.date)


def _chain(frame, present):
    """Log-space recurrence prevents scale overflow without bridging gaps."""
    n = len(frame)
    close_log, open_log = np.full(n, np.nan), np.full(n, np.nan)
    segments, lengths = np.full(n, -1, dtype=np.int64), np.zeros(n, dtype=np.int64)
    prices = frame[["open", "high", "low", "close", "preclose"]].to_numpy(dtype=float)
    valid = present & (frame.adjustflag.to_numpy() == 3) & np.isfinite(prices).all(axis=1) & (prices > 0).all(axis=1)
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        close_step = np.log(prices[:, 3] / prices[:, 4])
        open_step = np.log(prices[:, 0] / prices[:, 4])
        logs = np.log(prices)
    # Extreme finite inputs can overflow their ratio; log differences still work.
    close_step = np.where(np.isfinite(close_step), close_step, logs[:, 3] - logs[:, 4])
    open_step = np.where(np.isfinite(open_step), open_step, logs[:, 0] - logs[:, 4])
    segment, previous, length = -1, None, 0
    for i in range(n):
        if not valid[i]:
            previous, length = None, 0
            continue
        if previous is None:
            segment += 1
            previous = 0.0  # fixed unit scale: raw price denomination must not change tied ranks
        close_log[i], open_log[i] = previous + close_step[i], previous + open_step[i]
        previous = close_log[i]
        length += 1
        segments[i], lengths[i] = segment, length
    return close_log, open_log, segments, lengths


def observations_for_code(raw_df, code, dates, membership_by_month, config):
    """Produce all 108 monthly rows from one security's local raw history.

    membership_by_month maps YYYY-MM to a code set or None (unknown snapshot).
    Absent months are unknown. An explicit non-member remains in the audit grid.
    Source identity doubts can be supplied by identity_status_by_code; any value
    other than KNOWN/KNOWN_IDENTITY overrides a recognized prefix to unknown.
    """
    _config(config)
    days = _calendar(dates, config)
    r, present = _raw(raw_df, code, days)
    close_log, open_log, segments, lengths = _chain(r, present)
    history = present.cumsum()
    first = int(np.flatnonzero(present)[0]) if present.any() else None
    status, st, amount = (r[k].to_numpy(dtype=float) for k in ("tradestatus", "isST", "amount"))
    basis = r.adjustflag.to_numpy() == 3
    allowed = bool(re.fullmatch(r"(?:sh\.60\d{4}|sz\.(?:000|001|002|003|300|301)\d{3})", code))
    identity = config.get("identity_status_by_code", {}).get(code, "KNOWN_IDENTITY")
    identity_known = allowed and identity in ("KNOWN", "KNOWN_IDENTITY")
    anchors = {day[:7]: i for i, day in enumerate(days)}
    if days[-1] != config["end"] and days[-1] != str(pd.Period(days[-1][:7], "M").end_time.date()):
        anchors.pop(days[-1][:7], None)

    def window(i, n):
        return i + 1 >= n and segments[i] >= 0 and segments[i - n + 1] == segments[i]

    rows = []
    for month in MONTHS:
        members = membership_by_month.get(month)
        if members is not None and not isinstance(members, (set, frozenset, list, tuple)):
            raise ValueError("Membership must be a code collection or None")
        member = "UNKNOWN_MEMBERSHIP" if members is None else ("MEMBER" if code in members else "NOT_HISTORICAL_MEMBER")
        period, i = _period(month), anchors.get(month)
        row = dict(month=month, code=code, period=period, anchor_date=days[i] if i is not None else None,
                   release_date=None, release_at=None, label_open_date=None, label_close_date=None,
                   price_basis=PRICE_BASIS, membership_status=member,
                   identity_status="KNOWN_IDENTITY" if identity_known else "UNKNOWN_IDENTITY",
                   f10=None, trend200=None, trend200_above=None, volatility60=None, median_amount20=None,
                   historical_rows=0, first_observed_raw_date=None, chain_segment_id=None, chain_history=0,
                   raw_anchor_tradestatus=None, raw_anchor_is_st=None, eligibility_status="UNKNOWN",
                   eligibility_reasons=[], known_exclusion_reasons=[], unknown_reasons=[],
                   label_status="NO_ANCHOR_CALENDAR", label_return=None, label_missing_rows=None,
                   label_suspended_sessions=None, label_st_sessions=None, pair_status="FEATURE_UNKNOWN")
        unknown, exclusions = [], []
        if member == "UNKNOWN_MEMBERSHIP":
            unknown.append(member)
        if not identity_known:
            unknown.append("UNKNOWN_IDENTITY")
        if i is None:
            unknown.append("NO_ANCHOR_CALENDAR")
        else:
            if i + 1 < len(days):
                row.update(release_date=days[i + 1], release_at=days[i + 1] + "T21:00:00+08:00")
            row.update(historical_rows=int(history[i]), first_observed_raw_date=days[first] if first is not None and first <= i else None,
                       chain_segment_id=int(segments[i]) if segments[i] >= 0 else None, chain_history=int(lengths[i]))
            if not present[i]:
                unknown.append("MISSING_ANCHOR_QUOTE")
            if history[i] < 252:
                exclusions.append("INSUFFICIENT_OBSERVED_HISTORY")
            for val, name in ((status[i], "raw_anchor_tradestatus"), (st[i], "raw_anchor_is_st")):
                if np.isfinite(val) and val in (0, 1):
                    row[name] = int(val)
                else:
                    unknown.append("UNKNOWN_" + name.upper())
            if status[i] == 0:
                exclusions.append("ANCHOR_SUSPENDED")
            if st[i] == 1:
                exclusions.append("ANCHOR_ST")
            if window(i, 127):
                row["f10"] = float(close_log[i - 21] - close_log[i - 126])
            else:
                unknown.append("UNKNOWN_MOMENTUM_WINDOW")
            if window(i, 200):
                logs = close_log[i - 199:i + 1]
                relative = np.exp(logs - np.max(logs))
                mean = relative.mean()
                row.update(trend200=float(relative[-1] / mean - 1), trend200_above=bool(relative[-1] > mean))
            else:
                unknown.append("UNKNOWN_TREND_WINDOW")
            if window(i, 61):
                with np.errstate(over="ignore", invalid="ignore"):
                    vol = float(np.std(np.expm1(np.diff(close_log[i - 60:i + 1])), ddof=1) * np.sqrt(252))
                if np.isfinite(vol):
                    row["volatility60"] = vol
                else:
                    unknown.append("UNKNOWN_NONFINITE_RISK")
            else:
                unknown.append("UNKNOWN_RISK_WINDOW")
            sl = slice(i - 19, i + 1)
            if i >= 19 and present[sl].all() and basis[sl].all() and np.isfinite(amount[sl]).all() and (amount[sl] >= 0).all():
                row["median_amount20"] = float(np.median(amount[sl]))
                if row["median_amount20"] < 20000000:
                    exclusions.append("LOW_MEDIAN_AMOUNT")
            else:
                unknown.append("UNKNOWN_AMOUNT_WINDOW")
            lo, hi = i + 2, i + 21
            row.update(label_open_date=days[lo] if lo < len(days) else None,
                       label_close_date=days[hi] if hi < len(days) else None)
            period_end = config[period][1]
            remaining = np.searchsorted(days, period_end, side="right") - i - 1
            if (hi < len(days) and days[hi] > period_end) or (days[-1] >= period_end and 21 > remaining):
                row["label_status"] = "PURGED_CROSS_PERIOD" if period == "development" else "CENSORED_HOLDOUT"
            elif hi >= len(days):
                row["label_status"] = "CENSORED_CALENDAR_BOUNDARY"
            else:
                sl = slice(lo, hi + 1)
                row.update(label_missing_rows=int((~present[sl]).sum()),
                           label_suspended_sessions=int((status[sl] == 0).sum()), label_st_sessions=int((st[sl] == 1).sum()))
                if not present[sl].all():
                    row["label_status"] = "UNKNOWN_LABEL_ROWS"
                elif segments[lo] < 0 or segments[lo] != segments[hi]:
                    row["label_status"] = "UNKNOWN_LABEL_CHAIN"
                elif not np.isin(status[sl], [0, 1]).all() or not np.isin(st[sl], [0, 1]).all():
                    row["label_status"] = "UNKNOWN_LABEL_STATUS"
                elif status[lo] != 1 or status[hi] != 1:
                    row["label_status"] = "LABEL_ENDPOINT_SUSPENDED"
                else:
                    with np.errstate(over="ignore", invalid="ignore"):
                        value = float(np.expm1(close_log[hi] - open_log[lo]))
                    if np.isfinite(value):
                        row.update(label_status="VALID", label_return=value)
                    else:
                        row["label_status"] = "UNKNOWN_LABEL_PRICES"
        if member == "NOT_HISTORICAL_MEMBER":
            eligibility = "NOT_HISTORICAL_MEMBER"
            exclusions.append(member)
        else:
            eligibility = "UNKNOWN" if unknown else ("INELIGIBLE" if exclusions else "ELIGIBLE")
        row.update(eligibility_status=eligibility, eligibility_reasons=unknown + exclusions,
                   known_exclusion_reasons=exclusions, unknown_reasons=unknown)
        row["pair_status"] = "PAIRED" if eligibility == "ELIGIBLE" and row["label_status"] == "VALID" else (
            "FEATURE_" + eligibility if eligibility != "ELIGIBLE" else row["label_status"])
        rows.append(row)
    result = pd.DataFrame(rows)
    for field in ("chain_segment_id", "raw_anchor_tradestatus", "raw_anchor_is_st",
                  "label_missing_rows", "label_suspended_sessions", "label_st_sessions"):
        result[field] = result[field].astype("Int64")
    result["trend200_above"] = result["trend200_above"].astype("boolean")
    return result


def _distribution(values):
    vals = np.asarray(values, dtype=float)
    if not len(vals):
        return dict(count=0, mean=None, minimum=None, q25=None, median=None, q75=None, maximum=None)
    q25, median, q75 = np.quantile(vals, [.25, .5, .75])
    return dict(count=len(vals), mean=float(vals.mean()), minimum=float(vals.min()), q25=float(q25),
                median=float(median), q75=float(q75), maximum=float(vals.max()))


class MarketPoolAccumulator:
    """Consume complete per-code grids; retain numeric arrays and counts only.

    No all-market daily frame or full string-rich observation table is retained.
    metadata maps month to {status: KNOWN/UNKNOWN, n_members: int/None}; extra
    source provenance fields are retained by the caller, not used as signals.
    """
    def __init__(self, membership_month_metadata, config):
        _config(config)
        self.config, self.metadata, self.codes = config, membership_month_metadata, set()
        self.months = {m: dict(x=array("d"), y=array("d"), eligibility=Counter(), labels=Counter(),
                              membership=Counter(), identity=Counter(), anchor_date=None, features_known=0) for m in MONTHS}
        self.periods = {p: dict(features={f: array("d") for f in FEATURES}, reasons=Counter())
                        for p in ("development", "validation")}
        self.per_instrument = []

    def add_frame(self, observations):
        needed = {"month", "code", "period", "anchor_date", "membership_status", "identity_status", "eligibility_status",
                  "label_status", "pair_status", "label_return", "eligibility_reasons", *FEATURES}
        if needed - set(observations.columns):
            raise ValueError("Incomplete monthly observations for accumulation")
        for code, group in observations.groupby("code", sort=False):
            if code in self.codes or len(group) != 108 or set(group.month) != set(MONTHS):
                raise ValueError("Each code must contribute one complete unique 108-month grid")
            self.codes.add(code)
            for row in group.itertuples(index=False):
                if row.period != _period(row.month):
                    raise ValueError("Observation assigned to the wrong registered period")
                m, p = self.months[row.month], self.periods[row.period]
                if m["anchor_date"] is not None and row.anchor_date != m["anchor_date"]:
                    raise ValueError("Inconsistent monthly anchor calendars")
                m["anchor_date"] = row.anchor_date
                for key, value in (("eligibility", row.eligibility_status), ("labels", row.label_status),
                                   ("membership", row.membership_status), ("identity", row.identity_status)):
                    m[key][value] += 1
                paired = row.eligibility_status == "ELIGIBLE" and row.label_status == "VALID"
                if paired != (row.pair_status == "PAIRED"):
                    raise ValueError("Pair flag conflicts with eligibility or label status")
                if paired:
                    if row.membership_status != "MEMBER" or row.identity_status != "KNOWN_IDENTITY" or not np.isfinite([row.f10, row.label_return]).all():
                        raise ValueError("Unqualified/nonfinite pair")
                    m["x"].append(float(row.f10)); m["y"].append(float(row.label_return))
                for name in FEATURES:
                    value = getattr(row, name)
                    if value is not None and np.isfinite(value):
                        p["features"][name].append(float(value))
                if all(getattr(row, name) is not None and np.isfinite(getattr(row, name)) for name in FEATURES):
                    m["features_known"] += 1
                p["reasons"].update(row.eligibility_reasons)
            self.per_instrument.append(dict(code=code, months=108, eligible=int(group.eligibility_status.eq("ELIGIBLE").sum()),
                paired=int(group.pair_status.eq("PAIRED").sum()), eligibility_counts={k: int(v) for k, v in group.eligibility_status.value_counts().items()},
                label_counts={k: int(v) for k, v in group.label_status.value_counts().items()}))
        return self

    def finalize(self):
        if "instruments" in self.config and self.codes != set(self.config["instruments"]):
            raise ValueError("Accumulated identities differ from registered historical union")
        records = []
        for month, m in self.months.items():
            metadata = self.metadata.get(month, {}) or {}
            expected_members = metadata.get("n_members")
            if expected_members is not None and (not isinstance(expected_members, int) or expected_members < 0):
                raise ValueError("Invalid historical membership denominator")
            observed_members = m["membership"]["MEMBER"]
            if expected_members is not None and observed_members != expected_members:
                raise ValueError("Historical membership denominator differs from observation grid")
            ic = spearman_rank_ic(m["x"], m["y"], 8)
            records.append(dict(month=month, period=_period(month), anchor_date=m["anchor_date"], n_sample=len(self.codes),
                membership_source_status=metadata.get("status", "UNKNOWN"), n_historical_members=expected_members,
                n_observed_member_rows=observed_members, n_features_known=m["features_known"],
                n_not_historical_member=m["eligibility"]["NOT_HISTORICAL_MEMBER"], n_membership_unknown=m["membership"]["UNKNOWN_MEMBERSHIP"],
                n_identity_unknown=m["identity"]["UNKNOWN_IDENTITY"], n_eligible=m["eligibility"]["ELIGIBLE"],
                n_unknown=m["eligibility"]["UNKNOWN"], n_ineligible=m["eligibility"]["INELIGIBLE"], n_labels_valid=m["labels"]["VALID"], **ic))
        monthly = pd.DataFrame(records)
        periods = {}
        for period in self.periods:
            frame = monthly.loc[monthly.period.eq(period)]
            bootstrap = calendar_block_bootstrap(frame.rank_ic.to_numpy(dtype=float), **BOOTSTRAP)
            conclusion = ("INSUFFICIENT_VALID_MONTHS" if bootstrap["ci_low"] is None else
                          "LIMITED_POSITIVE_PRICE_RANKING_EVIDENCE" if bootstrap["ci_low"] > 0 else
                          "DIRECTION_NOT_SUPPORTED" if bootstrap["ci_high"] < 0 else "INCONCLUSIVE")
            good = frame.rank_ic.dropna()
            eligibility, labels = Counter(), Counter()
            for month in frame.month:
                eligibility.update(self.months[month]["eligibility"]); labels.update(self.months[month]["labels"])
            periods[period] = dict(bootstrap=bootstrap, conclusion=conclusion,
                positive_ic_fraction=float((good > 0).mean()) if len(good) else None,
                zero_ic_months=int((good == 0).sum()), negative_ic_months=int((good < 0).sum()),
                eligibility_counts=dict(eligibility), label_counts=dict(labels), reason_counts=dict(self.periods[period]["reasons"]),
                feature_distributions={f: _distribution(v) for f, v in self.periods[period]["features"].items()},
                paired_count_distribution=_distribution(frame.n_pairs))
        summary = dict(study_id=STUDY_ID, purpose=PURPOSE, price_basis=PRICE_BASIS, primary_period="validation",
            observation_count=len(self.codes) * 108, month_count=108, instruments=sorted(self.codes), periods=periods,
            per_instrument=sorted(self.per_instrument, key=lambda x: x["code"]),
            definitions=dict(chain="Pclose[t]=Pclose[t-1]*raw_close[t]/raw_preclose[t]; Popen similarly; independent positive scale after each break",
                f10="ln(P[D-21]/P[D-126]); complete same-segment window", label="Pclose[D+21]/Popen[D+2]-1",
                history="252 raw observed rows including suspensions, not statutory listing age",
                clock="D+1 trading session 21:00 release; D+2 open through D+21 close price proxy",
                interval="95% percentile circular 6-month block bootstrap, original 72/36 calendar-month grids including NaN"),
            limitations=["Historical provider union and membership need separate completeness and identity audit.",
                "Ex-reference chain prices are not vendor adjusted prices, investor total returns or executable trades.",
                "Missing, non-member and censored observations are retained; observed pairs can have nonrandom missing outcomes.",
                "No accounts, costs, CAGR, Sharpe, wealth or cost-after alpha; validation is already observed and 2025+ remains closed."])
        return monthly, summary


def pool_summary(observations, membership_month_metadata, config):
    """Convenience form; production callers can incrementally add per-code frames."""
    return MarketPoolAccumulator(membership_month_metadata, config).add_frame(observations).finalize()
