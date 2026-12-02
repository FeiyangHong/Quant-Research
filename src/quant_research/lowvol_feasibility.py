"""Frozen M14 representative names and one-off, D-close affordability calculations."""
from decimal import Decimal
from functools import lru_cache
from hashlib import sha256
from math import isfinite
import re

import pandas as pd

from .execution import _charges, _product_money


STARTING_CASH = 100000
SLOTS = 30
LOT = 100
SLOT_CNY = Decimal(STARTING_CASH) / SLOTS
ARMS = {"LOW": "in_low_group", "FULL": "in_full_pool"}
GAP_FIELDS = ("price61_missing_source_days", "trade60_missing_source_days", "amount20_missing_source_days")
KNOWN = "KNOWN_FROZEN_M13_GROUPS"
UNKNOWN = "UNKNOWN_TARGET_UNIVERSE"


@lru_cache(maxsize=8192)
def priority(code):
    if not isinstance(code, str) or not re.fullmatch(r"(?:sh\.60[0-9]{4}|sz\.(?:000|001|002|003|300|301)[0-9]{3})", code):
        raise ValueError("Expected a canonical M13 main-board or ChiNext code")
    return sha256(("M14-representative-v1|" + code).encode("utf-8")).hexdigest()


def raw_baskets(anchor):
    """All selection inputs are explicit. Cost, future observations and exit terms cannot affect names."""
    flags = anchor[["code", *ARMS.values()]].copy()
    if flags.code.duplicated().any() or any(flags[col].dtype != bool for col in ARMS.values()):
        raise ValueError("Duplicate code or non-Boolean membership")
    if (flags.in_low_group & ~flags.in_full_pool).any():
        raise ValueError("Low group must be a subset of the full group")
    eligible = flags.loc[flags.in_full_pool].copy()
    eligible["priority_hash"] = eligible.code.map(priority)
    ranked = eligible.sort_values(["priority_hash", "code"])
    return {arm: ranked.loc[ranked[field], ["code", "priority_hash"]].head(SLOTS).reset_index(drop=True)
            for arm, field in ARMS.items()}


def anchor_status(dependencies, membership):
    if any(dependencies[field] > 0 for field in GAP_FIELDS) or membership.eq("UNKNOWN_MEMBERSHIP").any():
        return UNKNOWN
    return KNOWN


def transfer_terms(day):
    """Static quote-date illustration. Post-reform rate remains conditional on the missing original."""
    if not "2016-01-01" <= day <= "2024-12-31":
        raise ValueError("D-close illustration outside registered calendar")
    if day < "2022-04-29":
        return 0.00002, "PRE_REFORM_REVIEWED_PRIMARY"
    return 0.00001, "CONDITIONAL_FEE_ESTIMATE_NOT_FORMAL_ACCOUNT"


def static_lot(close, day):
    rate, status = transfer_terms(day)
    result = dict(reference_close=close, transfer_rate=rate, transfer_evidence=status,
                  gross_lots=None, gross_quantity=None, funded_lots=None, funded_quantity=None,
                  funded_notional_cny=None, commission_cny=None, transfer_cny=None, reserved_debit_cny=None)
    if pd.isna(close) or not isfinite(close) or close <= 0:
        return dict(result, lot_status="UNKNOWN_REFERENCE_CLOSE")
    lot_cost = Decimal(str(close)) * LOT
    gross_lots = int(SLOT_CNY // lot_cost)
    lots = gross_lots
    while lots:
        notional = _product_money(lots * LOT, close)
        commission, _, transfer = _charges(notional, True, (0, rate), 1)
        debit = sum(Decimal(str(x)) for x in (notional, commission, transfer))
        if debit <= SLOT_CNY:
            break
        lots -= 1
    if not lots:
        notional = commission = transfer = debit = 0
    return dict(result, lot_status="FUNDED" if lots else "ONE_LOT_UNAFFORDABLE",
                gross_lots=gross_lots, gross_quantity=gross_lots*LOT, funded_lots=lots, funded_quantity=lots*LOT,
                funded_notional_cny=notional, commission_cny=commission, transfer_cny=transfer,
                reserved_debit_cny=float(debit))


def change_from_previous(previous, current):
    """Set previous=None on initial/unknown months. Always use immediately adjacent calendar anchors."""
    if previous is None or current is None:
        return dict(previous_overlap=None, entries=None, exits=None, name_replacement_rate=None,
                    one_way_raw_target_turnover=None)
    overlap = len(previous & current)
    entries, exits = len(current) - overlap, len(previous) - overlap
    return dict(previous_overlap=overlap, entries=entries, exits=exits,
                name_replacement_rate=exits / len(previous) if previous else None,
                one_way_raw_target_turnover=(entries + exits + abs(entries - exits)) / (2 * SLOTS))


def exposures(mother, names, notionals):
    """Equal-name D exposures. Volatility percentiles use all eligible stocks, even for LOW."""
    result = {}
    selected = mother.loc[mother.index.isin(names)]
    funded = selected.loc[selected.index.isin([code for code, value in notionals.items() if value and value > 0])]
    for group, frame in (("mother", mother), ("basket", selected), ("funded", funded)):
        result[group + "_mean_volatility60"] = frame.volatility60.mean()
        result[group + "_mean_full_pool_vol_percentile"] = frame.vol_percentile.mean()
        result[group + "_mean_median_amount20_cny"] = frame.median_amount20.mean()
        result[group + "_median_reference_close"] = frame.reference_close.median()
        result[group + "_known_close_count"] = int(frame.reference_close.notna().sum())
    result["known_funded_notional_weighted_vol_per_initial_cash"] = sum(
        notionals[code] * funded.loc[code, "volatility60"] / STARTING_CASH for code in funded.index
    ) if len(funded) else None
    return result


def static_summary(lots, state, selected_count, day):
    priced = [r for r in lots if r["funded_quantity"] is not None]
    funded = [r for r in priced if r["funded_quantity"] > 0]
    complete = (state == KNOWN and len(priced) == selected_count)
    total = round(sum(r["funded_notional_cny"] for r in funded), 2)
    commission = round(sum(r["commission_cny"] for r in funded), 2)
    transfer = round(sum(r["transfer_cny"] for r in funded), 2)
    invested = [r["funded_notional_cny"] for r in funded]
    terms = transfer_terms(day)[1]
    return dict(static_status=("UNKNOWN_TARGET_UNIVERSE" if state != KNOWN else
                               "UNKNOWN_REFERENCE_CLOSE" if not complete else "PRICED_D_CLOSE_ILLUSTRATION"),
                observed_priced_seats=len(priced), observed_funded_seats=len(funded),
                gross_one_lot_seats=sum(r["gross_lots"] > 0 for r in priced) if complete else None,
                affordable_seats=len(funded) if complete else None, transfer_evidence=terms,
                stock_notional_cny=total if complete else None, estimated_commission_cny=commission if complete else None,
                estimated_transfer_cny=transfer if complete else None,
                cash_after_reservation_cny=round(STARTING_CASH-total-commission-transfer, 2) if complete else None,
                max_stock_weight_initial_cash=max(invested, default=0)/STARTING_CASH if complete else None,
                max_share_of_invested=max(invested)/total if total and complete else None,
                stock_notional_hhi=sum((v/total)**2 for v in invested) if total and complete else None)
