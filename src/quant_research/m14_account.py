"""M14 pretrade intention and admission diagnostics, separate from actual fills.

This module does not authorize an account by treating unknown evidence as an
empty action table. Intent sizing has no execution-day bar argument.
"""
from collections import Counter
from decimal import Decimal
import math
import pandas as pd

from .execution import _charges, _product_money, _tick


def risk_targets(seats, industry, anchor):
    """Only reduce the registered seats; no replacement or renormalization."""
    counts = Counter()
    out = []
    for seat in sorted(seats, key=lambda r: r["priority_rank"]):
        meta = industry.get(seat["code"], {})
        available = str(meta.get("available_at", ""))
        valid_until = str(meta.get("valid_until", ""))
        value = str(meta.get("industry", ""))
        try:
            clock = pd.Timestamp(available)
            known = (value not in ("", "nan") and clock.tzinfo is not None
                     and clock <= pd.Timestamp(anchor + "T21:00:00+08:00")
                     and valid_until and anchor <= valid_until)
        except (ValueError, TypeError):
            known = False
        state = "UNKNOWN_HISTORICAL_INDUSTRY"
        weight = None
        if known:
            counts[value] += 1
            weight = 1/30 if counts[value] <= 6 else 0.0
            state = "TARGET_ALLOWED" if weight else "SIX_INDUSTRY_SLOTS_ALREADY_USED"
        out.append(dict(seat, industry=value if known else None,
                        industry_status=state, risk_target_weight=weight))
    return out


def opening_intents(seats, quotes, industry, *, anchor, release, execution,
                    initial_cash=100000, transfer_rate=0.00002):
    """Known D quote estimates at D+1 release. No future liquidity or sale proceeds.

    Reference+10bp rounded to a tick is a research reservation quote, not a
    verified exchange upper limit or an observed opening execution price.
    A gap can only reduce eventual matching. No cash is debited by planning.
    """
    cash = Decimal(str(initial_cash))
    remaining = cash
    rows = []
    for seat in risk_targets(seats, industry, anchor):
        quote = quotes.get(seat["code"], {})
        close, adv = quote.get("close"), quote.get("adv20")
        qty = None
        reason = seat["industry_status"]
        row = dict(seat, decision_anchor=anchor, release_date=release,
                   decision_at=release + "T21:00:00+08:00", execution_date=execution,
                   source_price_date=anchor, source_available_at=release + "T21:00:00+08:00",
                   reference_close=close, adv20=adv, desired_quantity=None,
                   pretrade_reserved_quantity=None, pretrade_reserved_cny=None,
                   reservation_quote=None, estimated_commission=None, estimated_transfer=None,
                   actual_filled_quantity=0, actual_fee_paid=0,
                   reference_basis="D_CLOSE_ASSUMED_AVAILABLE_D_PLUS_1_2100",
                   reservation_basis="D_CLOSE_PLUS_10BP_TICK_ESTIMATE_NOT_EXCHANGE_LIMIT")
        if close is None or not math.isfinite(float(close)) or close <= 0:
            reason = "UNKNOWN_D_REFERENCE"
        elif adv is None or not math.isfinite(float(adv)) or adv <= 0:
            reason = "UNKNOWN_D_ADV20"
        elif seat["risk_target_weight"] is not None:
            weight = Decimal(0) if seat["risk_target_weight"] == 0 else Decimal(1)/30
            qty = int(cash * weight / Decimal(str(close)) / 100) * 100
            price = _tick(Decimal(str(close)) * Decimal("1.001"), .01, True)
            reserved_qty = qty
            while reserved_qty:
                notional = _product_money(reserved_qty, price)
                commission, _, transfer = _charges(notional, True, (0, transfer_rate), 1)
                reserve = Decimal(str(notional)) + Decimal(str(commission)) + Decimal(str(transfer))
                if reserve <= remaining and notional <= .01 * adv:
                    break
                reserved_qty -= 100
            if not reserved_qty:
                reserve = Decimal(0)
                commission = transfer = 0.0
            remaining -= reserve
            row.update(desired_quantity=qty, pretrade_reserved_quantity=reserved_qty,
                       pretrade_reserved_cny=float(reserve), reservation_quote=price,
                       estimated_commission=commission, estimated_transfer=transfer)
            reason = ("ONE_LOT_UNAFFORDABLE" if weight and qty == 0 else
                      "RISK_TARGET_ZERO" if not weight else
                      "PENDING_REQUIRED_EVIDENCE" if reserved_qty else "NO_CONFIRMED_CASH_OR_ADV")
        row["intent_status"] = reason
        row["unreserved_cash_after_intent"] = float(remaining)
        rows.append(row)
    return rows


def admission_blockers(intents, *, limits_observed, exception_coverage, holder_event_coverage):
    """Missing fields block only positive intents, never manufacture a zero position."""
    rows = []
    for intent in intents:
        if intent["risk_target_weight"] is None:
            rows.append(dict(arm=intent["arm"], code=intent["code"], date=intent["execution_date"],
                anchor=intent["decision_anchor"], order_id=intent["order_id"], gate="HISTORICAL_INDUSTRY",
                missing_fields="industry|available_at|effective_validity", affected_quantity=None,
                affected_balance="sector_risk_allowance|target_shares",
                resolution="Verified historical industry version; do not remove the fixed seat"))
            continue
        if (intent["desired_quantity"] or 0) <= 0:
            continue
        required = []
        if not limits_observed:
            required.append(("HISTORICAL_DAILY_LIMITS", "upper_limit|lower_limit|exchange_reference_price"))
        if not exception_coverage:
            required.append(("TRADING_EXCEPTION_COVERAGE", "relisting|special_session|limit_exemption"))
        if not holder_event_coverage:
            required.append(("HOLDER_EVENT_COVERAGE", "rights|conversion|merger|cancellation|cash_and_share_entitlement_absence"))
        for gate, fields in required:
            rows.append(dict(arm=intent["arm"], code=intent["code"], date=intent["execution_date"],
                anchor=intent["decision_anchor"], order_id=intent["order_id"], gate=gate, missing_fields=fields,
                affected_quantity=intent["desired_quantity"], affected_balance="purchase_cash|shares|future_entitlements",
                resolution="Verified bounded historical source response or archived official evidence"))
    return rows
