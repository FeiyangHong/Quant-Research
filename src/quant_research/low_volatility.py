"""M13: frozen negative volatility60, anchor-only qualification, later label evaluation."""
import numpy as np
import pandas as pd

from .market_price_volume import BOOTSTRAP
from .price_volume import calendar_block_bootstrap, spearman_rank_ic


LABEL_STATES = ("VALID", "UNKNOWN_LABEL_ROWS", "UNKNOWN_LABEL_DEPENDENCIES", "UNKNOWN_LABEL_STATUS",
                "UNKNOWN_LABEL_PRICES", "LABEL_ENDPOINT_SUSPENDED", "PURGED_CROSS_PERIOD",
                "CENSORED_HOLDOUT", "CENSORED_CALENDAR_BOUNDARY", "NO_ANCHOR_CALENDAR")


def _counts(mask, first, last):
    prefix = np.r_[0, np.cumsum(mask, dtype=np.int32)]
    return prefix[last + 1] - prefix[first]


def _any_event(found, unknown):
    """An observed event is decisive even when other dates are unknown."""
    return np.where(found > 0, 1.0, np.where(unknown > 0, np.nan, 0.0))


def calendar_states(trade, st, anchors, label_in_period):
    """Status arrays use -1 for unknown. Never index a censored future window."""
    first = anchors - 59
    if (first < 0).any():
        raise ValueError("60 trading calendar dates required")
    history = dict(trade60_suspended=_counts(trade == 0, first, anchors),
                   trade60_unknown=_counts(trade == -1, first, anchors))
    valid = np.asarray(label_in_period, dtype=bool)
    lo, hi = anchors[valid] + 2, anchors[valid] + 21
    future = {k: np.full(len(anchors), np.nan)
              for k in ("endpoint_suspended", "internal_suspended", "future_st")}
    future["endpoint_suspended"][valid] = _any_event(
        (trade[lo] == 0) | (trade[hi] == 0), (trade[lo] == -1) | (trade[hi] == -1))
    future["internal_suspended"][valid] = _any_event(
        _counts(trade == 0, lo + 1, hi - 1), _counts(trade == -1, lo + 1, hi - 1))
    future["future_st"][valid] = _any_event(_counts(st == 1, lo, hi), _counts(st == -1, lo, hi))
    return history, future


def _reasons(rules, index):
    reasons = pd.Series("", index=index)
    for mask, reason in rules:
        reasons.loc[mask] += reason + "|"
    return reasons.str.rstrip("|")


def _status(member, excluded, unknown):
    return np.select([member.eq("NOT_HISTORICAL_MEMBER"), excluded.ne(""), unknown.ne("")],
                     ["NOT_HISTORICAL_MEMBER", "INELIGIBLE", "UNKNOWN"], default="ELIGIBLE")


def qualify(anchor):
    """Pure anchor-day function. Keep independent known and unknown evidence."""
    member = anchor.membership_status
    trade, st = anchor.raw_anchor_tradestatus, anchor.raw_anchor_is_st
    short = anchor.historical_rows.lt(252)
    missing_history = anchor.history_evidence_status.eq("UNKNOWN_HISTORY_SOURCE_COVERAGE")
    amount = anchor.median_amount20
    known = [(member.eq("NOT_HISTORICAL_MEMBER"), "NOT_HISTORICAL_MEMBER"),
             (trade.eq(0), "ANCHOR_SUSPENDED"), (st.eq(1), "ANCHOR_ST"),
             (short & ~missing_history, "INSUFFICIENT_OBSERVED_HISTORY"),
             (np.isfinite(amount) & amount.lt(20_000_000), "LOW_MEDIAN_AMOUNT")]
    unknown = [(~member.isin(("MEMBER", "NOT_HISTORICAL_MEMBER")), "UNKNOWN_MEMBERSHIP"),
               (anchor.identity_status.ne("KNOWN_IDENTITY"), "UNKNOWN_IDENTITY"),
               (~trade.isin((0, 1)), "UNKNOWN_ANCHOR_TRADESTATUS"),
               (~st.isin((0, 1)), "UNKNOWN_ANCHOR_ST"),
               (short & missing_history, "UNKNOWN_HISTORY_SOURCE_COVERAGE"),
               (~np.isfinite(amount), "UNKNOWN_AMOUNT_WINDOW")]
    result = pd.DataFrame(index=anchor.index)
    result["base_exclusions"] = _reasons(known, anchor.index)
    result["base_unknowns"] = _reasons(unknown, anchor.index)
    result["base_status"] = _status(member, result.base_exclusions, result.base_unknowns)
    vol = anchor.volatility60
    if (vol.notna() & (~np.isfinite(vol) | vol.lt(0) | anchor.chain_history.lt(61))).any():
        raise ValueError("Cached finite volatility60 requires 61 consecutive valid price rows")
    result["signal"] = -vol
    known.append((anchor.trade60_suspended.gt(0), "SUSPENDED_IN_TRADE60"))
    unknown.extend([(anchor.trade60_unknown.gt(0), "UNKNOWN_TRADE60"),
                    (vol.isna(), "UNKNOWN_VOLATILITY60")])
    result["lowvol_exclusions"] = _reasons(known, anchor.index)
    result["lowvol_unknowns"] = _reasons(unknown, anchor.index)
    result["lowvol_status"] = _status(member, result.lowvol_exclusions, result.lowvol_unknowns)
    return result


def form_groups(anchor):
    """Preassign group flags using only decision-day fields, including unlabelled names."""
    pool = anchor.lowvol_status.eq("ELIGIBLE")
    ranked = anchor.loc[pool, ["month", "code", "signal"]].sort_values(
        ["month", "signal", "code"], ascending=[True, False, True])
    by_month = ranked.groupby("month", sort=False)
    count = by_month.code.transform("size")
    selected = count.ge(8) & by_month.cumcount().lt((count + 4) // 5)
    return pd.DataFrame({"in_full_pool": pool, "in_low_group": anchor.index.isin(ranked.index[selected])},
                        index=anchor.index)


def _optional_mean(values):
    return float(values.mean()) if len(values) else None


def group_coverage(frame, name):
    valid = frame.label_status.eq("VALID")
    n = len(frame)
    next_status = frame.next_membership_status
    row = dict(group=name, n_selected=n, mean_label=_optional_mean(frame.loc[valid, "label_return"]))
    counts = dict(valid=int(valid.sum()), missing=int((~valid).sum()),
                  next_not_member=int(next_status.eq("NOT_HISTORICAL_MEMBER").sum()),
                  next_unknown=int((~next_status.isin(("MEMBER", "NOT_HISTORICAL_MEMBER"))).sum()))
    for field in ("endpoint_suspended", "internal_suspended", "future_st"):
        counts[field] = int(frame[field].eq(1).sum())
        counts[field + "_unknown"] = int(frame[field].isna().sum())
        counts["missing_with_" + field] = int((~valid & frame[field].eq(1)).sum())
    counts["missing_with_next_not_member"] = int((~valid & next_status.eq("NOT_HISTORICAL_MEMBER")).sum())
    counts["missing_with_next_unknown"] = int((~valid & next_status.eq("UNKNOWN_MEMBERSHIP")).sum())
    states = frame.label_status.value_counts().to_dict()
    if set(states).difference(LABEL_STATES):
        raise ValueError("Unclassified frozen label status")
    for state in LABEL_STATES:
        counts["status_" + state] = int(states.get(state, 0))
    for field, count in counts.items():
        row["n_" + field] = count
        row["share_" + field] = count / n if n else None
    amount = frame.median_amount20
    for field, q in (("amount_q25", 0.25), ("amount_median", 0.5), ("amount_q75", 0.75)):
        row[field] = float(amount.quantile(q)) if n else None
    return row


def evaluate_month(frame):
    """Evaluate fixed memberships. Group arithmetic has its own observed denominators."""
    month, period = frame.month.iloc[0], frame.period.iloc[0]
    if not np.array_equal(frame.label_status.eq("VALID"), np.isfinite(frame.label_return)):
        raise ValueError("Frozen label status/value disagree")
    full = frame.loc[frame.in_full_pool]
    pairs = full.loc[full.label_status.eq("VALID")]
    ic = spearman_rank_ic(pairs.signal, pairs.label_return, minimum_pairs=8)
    groups = [dict(month=month, period=period, **group_coverage(group, name))
              for name, group in (("low", frame.loc[frame.in_low_group]), ("full", full))]
    low_mean, full_mean = (row["mean_label"] for row in groups)
    difference = None if low_mean is None or full_mean is None else low_mean - full_mean
    monthly = dict(month=month, period=period, n_candidates=len(frame), n_eligible=len(full),
                   low_mean=low_mean, full_mean=full_mean, low_minus_full=difference, **ic)
    for status in ("ELIGIBLE", "INELIGIBLE", "UNKNOWN", "NOT_HISTORICAL_MEMBER"):
        monthly["n_base_" + status.lower()] = int(frame.base_status.eq(status).sum())
        monthly["n_lowvol_" + status.lower()] = int(frame.lowvol_status.eq(status).sum())
    base = frame.base_status.eq("ELIGIBLE")
    monthly["n_base_with_suspended_trade60"] = int((base & frame.trade60_suspended.gt(0)).sum())
    monthly["n_base_with_unknown_trade60"] = int((base & frame.trade60_unknown.gt(0)).sum())
    monthly["n_base_with_missing_volatility60"] = int((base & frame.volatility60.isna()).sum())
    return monthly, groups


def summarize_periods(monthly):
    periods = {}
    for period, frame in monthly.groupby("period", sort=False):
        frame = frame.sort_values("month")
        ic = frame.rank_ic.to_numpy(dtype=float)
        paired = frame.loc[np.isfinite(ic) & frame.low_mean.notna() & frame.full_mean.notna()]
        periods[period] = dict(bootstrap=calendar_block_bootstrap(ic, **BOOTSTRAP),
                               n_pairs=int(frame.n_pairs.sum()), n_long_months=len(paired),
                               low_mean=_optional_mean(paired.low_mean),
                               full_mean=_optional_mean(paired.full_mean),
                               low_minus_full_mean=_optional_mean(paired.low_minus_full))
    return periods
