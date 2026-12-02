"""Shareable synthetic examples for the independent M14 reference calculations."""
from decimal import Decimal

from .oracle import buy_charges, pools, seats, static_ticket


def test_cash_boundary_and_date_specific_estimate():
    assert static_ticket("33.33", "2022-01-28") == (100, 0, 0, 0, 0)
    assert static_ticket("33.28", "2022-01-28") == (
        100, 100, Decimal("3328"), Decimal("5"), Decimal("0.07"))
    assert buy_charges(Decimal("25000"), "2022-04-28") == (Decimal("7.50"), Decimal("0.50"))
    assert buy_charges(Decimal("25000"), "2022-04-29") == (Decimal("7.50"), Decimal("0.25"))


def test_selection_only_reads_frozen_flags_and_keys():
    class DecisionOnly(dict):
        def __getitem__(self, name):
            assert name in {"code", "month", "in_low_group", "in_full_pool"}
            return super().__getitem__(name)

    records = [DecisionOnly(month="2022-01", code="sh.%06d" % n,
                            in_low_group=str(n % 2 == 1), in_full_pool="True",
                            label_return=10**9 - n, future_st=True)
               for n in range(100)]
    original = pools(records)
    for record in records:
        record.update(label_return=None, future_st=False, close=10000)
    changed = pools(reversed(records))
    assert original == changed
    assert len(seats(original["2022-01", "LOW"])) == len(seats(original["2022-01", "FULL"])) == 30
    own = seats(original["2022-01", "LOW"])
    records[0]["month"] = "2022-02"
    for record in records[1:]:
        record["month"] = "2022-02"
    assert own == seats(pools(records)["2022-02", "LOW"])


def test_author_selector_against_independent_priority_with_future_fields_mutated():
    import pandas as pd
    from quant_research.lowvol_feasibility import raw_baskets

    records = [dict(month="2022-01", code="sz.%06d" % n, in_low_group=str(n % 2 == 0),
                    in_full_pool="True") for n in range(100)]
    groups = pools(records)
    frame = pd.DataFrame(records)
    for flag in ("in_low_group", "in_full_pool"):
        frame[flag] = frame[flag].eq("True")
    for perturb in (False, True):
        model_input = frame.iloc[::-1].copy() if perturb else frame.copy()
        model_input["label_status"] = "VALID" if perturb else "UNKNOWN"
        model_input["label_return"] = range(100) if perturb else None
        model_input["future_st"] = perturb
        model_input["next_membership_status"] = "NOT_MEMBER" if perturb else "MEMBER"
        model_input["future_price"] = model_input.index if perturb else 0
        model_input["reference_close"] = 99999 if perturb else 1
        result = raw_baskets(model_input)
        for arm, selection in result.items():
            assert selection.code.tolist() == seats(groups["2022-01", arm])
