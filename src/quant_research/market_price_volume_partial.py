"""Explicit M12 continuation with local mathematical price dependencies.

This does not revise the frozen market_price_volume implementation. Membership,
raw observation history, anchor status, liquidity, clocks, period boundaries,
and inference retain their registered meanings. Only F10's actual 105 daily
log increments determine its price completeness. Trend/risk remain descriptive.
No missing price, reference, status, outcome, or calendar month is imputed.
"""
import math

import numpy as np
import pandas as pd

from . import market_price_volume as original


ELIGIBILITY_VERSION = "F10_LOCAL_DEPENDENCIES_V1"
ANALYSIS_ID = "M12_LOCAL_GAPS_V1"
RAW_FIELDS = original.RAW_FIELDS
MONTHS = original.MONTHS
PRICE_BASIS = original.PRICE_BASIS
_DESCRIPTIVE = {"UNKNOWN_TREND_WINDOW", "UNKNOWN_RISK_WINDOW", "UNKNOWN_NONFINITE_RISK"}
_REPLACED = _DESCRIPTIVE | {"UNKNOWN_MOMENTUM_WINDOW"}


def _config(config):
    original._config(config)
    if config.get("eligibility_version") != ELIGIBILITY_VERSION or config.get("analysis_id") != ANALYSIS_ID:
        raise ValueError("Explicit F10_LOCAL_DEPENDENCIES_V1 eligibility registration required")


def _log_ratio(a, b):
    """Finite positive operands only; preserve ties under binary unit rescaling."""
    with np.errstate(over="ignore", under="ignore", divide="ignore"):
        ratio = a / b
    return math.log(ratio) if math.isfinite(ratio) and ratio > 0 else math.log(a) - math.log(b)


def observations_for_code(raw_df, code, dates, membership_by_month, config):
    """Same per-code/108-month API, with an explicit new eligibility version.

    F10 needs close/preclose/flag on D-125..D-21 inclusive, exactly105 rows.
    The label needs close/open on lo=D+2 and close/preclose on lo+1..hi=D+21.
    Its20 calendar rows still require known raw flags, trading status and ST;
    endpoints must trade. Internal suspension/future ST remain flagged proxies.
    The legacy chain columns and trend/risk columns are diagnostic only.
    """
    _config(config)
    result = original.observations_for_code(raw_df, code, dates, membership_by_month, config)
    days = original._calendar(dates, config)
    frame, present = original._raw(raw_df, code, days)
    positions = {day: i for i, day in enumerate(days)}
    close, preclose, opening, status, st = (frame[name].to_numpy(dtype=float)
        for name in ("close", "preclose", "open", "tradestatus", "isST"))
    basis = frame.adjustflag.to_numpy() == 3
    valid_increment = (present & basis & np.isfinite(close) & (close > 0)
                       & np.isfinite(preclose) & (preclose > 0))
    increments = np.full(len(days), np.nan)
    for i in np.flatnonzero(valid_increment):
        increments[i] = _log_ratio(close[i], preclose[i])
    result["eligibility_version"] = ELIGIBILITY_VERSION
    result["f10"] = np.nan
    result["label_return"] = np.nan
    result["f10_dependency_start"] = None
    result["f10_dependency_end"] = None
    result["f10_required_dates"] = pd.Series([None] * len(result), dtype=object)
    result["f10_missing_rows"] = pd.array([None] * len(result), dtype="Int64")
    result["f10_invalid_increment_rows"] = pd.array([None] * len(result), dtype="Int64")
    result["descriptive_unknown_reasons"] = pd.Series([[] for _ in range(len(result))], dtype=object)
    boundary_labels = {"NO_ANCHOR_CALENDAR", "PURGED_CROSS_PERIOD", "CENSORED_HOLDOUT", "CENSORED_CALENDAR_BOUNDARY"}
    for index, row in result.iterrows():
        unknown = [reason for reason in row.unknown_reasons if reason not in _REPLACED]
        descriptions = [reason for reason in row.unknown_reasons if reason in _DESCRIPTIVE]
        result.at[index, "descriptive_unknown_reasons"] = descriptions
        exclusions = list(row.known_exclusion_reasons)
        i = positions.get(row.anchor_date)
        if i is not None:
            start, stop = i - 125, i - 21
            if start >= 0:
                sl = slice(start, stop + 1)
                result.at[index, "f10_dependency_start"] = days[start]
                result.at[index, "f10_dependency_end"] = days[stop]
                result.at[index, "f10_required_dates"] = days[start:stop + 1]
                result.at[index, "f10_missing_rows"] = int((~present[sl]).sum())
                result.at[index, "f10_invalid_increment_rows"] = int((present[sl] & ~valid_increment[sl]).sum())
                if valid_increment[sl].all():
                    result.at[index, "f10"] = math.fsum(increments[sl])
                else:
                    unknown.append("UNKNOWN_F10_DEPENDENCIES")
            else:
                unknown.append("INSUFFICIENT_F10_CALENDAR")
            if row.label_status not in boundary_labels:
                lo, hi = i + 2, i + 21
                sl = slice(lo, hi + 1)
                subsequent = slice(lo + 1, hi + 1)
                valid_open_close = (np.isfinite(opening[lo]) and opening[lo] > 0
                                    and np.isfinite(close[lo]) and close[lo] > 0)
                if not present[sl].all():
                    label_status = "UNKNOWN_LABEL_ROWS"
                elif not basis[sl].all() or not valid_open_close or not valid_increment[subsequent].all():
                    label_status = "UNKNOWN_LABEL_DEPENDENCIES"
                elif not np.isin(status[sl], [0, 1]).all() or not np.isin(st[sl], [0, 1]).all():
                    label_status = "UNKNOWN_LABEL_STATUS"
                elif status[lo] != 1 or status[hi] != 1:
                    label_status = "LABEL_ENDPOINT_SUSPENDED"
                else:
                    log_return = math.fsum([_log_ratio(close[lo], opening[lo]), *increments[subsequent]])
                    with np.errstate(over="ignore", invalid="ignore"):
                        label = float(np.expm1(log_return))
                    label_status = "VALID" if math.isfinite(label) else "UNKNOWN_LABEL_PRICES"
                    if label_status == "VALID":
                        result.at[index, "label_return"] = label
                result.at[index, "label_status"] = label_status
        eligibility = ("NOT_HISTORICAL_MEMBER" if row.membership_status == "NOT_HISTORICAL_MEMBER" else
                       "UNKNOWN" if unknown else "INELIGIBLE" if exclusions else "ELIGIBLE")
        result.at[index, "unknown_reasons"] = unknown
        result.at[index, "eligibility_reasons"] = unknown + exclusions
        result.at[index, "eligibility_status"] = eligibility
        label_status = result.at[index, "label_status"]
        result.at[index, "pair_status"] = ("PAIRED" if eligibility == "ELIGIBLE" and label_status == "VALID" else
            "FEATURE_" + eligibility if eligibility != "ELIGIBLE" else label_status)
    return result


class MarketPoolAccumulator(original.MarketPoolAccumulator):
    """The frozen all-month inference implementation with versioned inputs."""
    def __init__(self, membership_month_metadata, config):
        _config(config)
        super().__init__(membership_month_metadata, config)

    def add_frame(self, observations):
        if "eligibility_version" not in observations or not observations.eligibility_version.eq(ELIGIBILITY_VERSION).all():
            raise ValueError("Cannot mix frozen M12 and local-dependency observations")
        return super().add_frame(observations)

    def finalize(self):
        monthly, summary = super().finalize()
        monthly["eligibility_version"] = ELIGIBILITY_VERSION
        summary.update(eligibility_version=ELIGIBILITY_VERSION, analysis_id=ANALYSIS_ID,
            prior_implementation="quant_research.market_price_volume (unchanged)")
        summary["definitions"].update(
            f10="fsum(log(raw_close/raw_preclose)[D-125..D-21]); exactly105 observed increments",
            label="expm1(log(close[lo]/open[lo])+fsum(log(close/preclose)[lo+1..hi])); lo=D+2, hi=D+21",
            eligibility="F10, membership/identity, anchor status,252 raw rows and amount20; unknown trend/risk do not reject F10",
            diagnostics="trend200, volatility60 and legacy chain columns are descriptive; n_features_known counts all four known descriptors, not primary qualification")
        summary["limitations"].append("Explicit continuation changes the prior all-feature eligibility policy; old M12 observations/results are not rewritten or pooled with this version.")
        return monthly, summary


def pool_summary(observations, membership_month_metadata, config):
    return MarketPoolAccumulator(membership_month_metadata, config).add_frame(observations).finalize()
