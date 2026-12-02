"""Independent M14 calculations. No authors' selection, pricing or accounting imports."""
import csv
import hashlib
import re
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path


CASH = Decimal("100000")
CENT = Decimal("0.01")
ARMS = {"LOW": "in_low_group", "FULL": "in_full_pool"}


def rows(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


@lru_cache(maxsize=None)
def priority(code):
    if not re.fullmatch(r"(sh|sz)\.[0-9]{6}", code):
        raise ValueError("Noncanonical code: %r" % code)
    return (hashlib.sha256(("M14-representative-v1|" + code).encode("utf-8")).digest(), code)


def pools(records):
    """Filter the two frozen D flags first. No forward fields are read."""
    out = defaultdict(set)
    for r in records:
        for arm, flag in ARMS.items():
            key = (r["month"], arm)
            group = out[key]
            if r[flag] == "True":
                code = r["code"]
                if code in group:
                    raise AssertionError("Duplicate eligible month and security")
                group.add(code)
            elif r[flag] != "False":
                raise ValueError("Malformed group flag")
    return out


def seats(group):
    return sorted(group, key=priority)[:30]


def cents(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def buy_charges(notional, day):
    if notional == 0:
        return Decimal(0), Decimal(0)
    transfer_rate = Decimal("0.00002" if day < "2022-04-29" else "0.00001")
    return cents(max(Decimal(5), notional * Decimal("0.0003"))), cents(notional * transfer_rate)


def static_ticket(close, day):
    """Maximize lots independently inside exact one-thirtieth allocation.

    Use integer cross-multiplication for sub-cent budgets. Exhaustively test
    all lots in the price-only bound, independently of the author algorithm.
    """
    price = Decimal(str(close))
    if not price.is_finite() or price <= 0:
        raise ValueError("Missing or invalid close")
    raw_lots = int(CASH / (30 * 100 * price))
    affordable = []
    for n in range(raw_lots + 1):
        gross = cents(100 * n * price)
        commission, transfer = buy_charges(gross, day)
        if 30 * (gross + commission + transfer) <= CASH:
            affordable.append((100 * n, gross, commission, transfer))
    return (100 * raw_lots,) + affordable[-1]


def schedule(calendar):
    """Consecutive calendar sessions, preserving terminal incomplete releases."""
    if sorted(set(calendar)) != calendar:
        raise ValueError("Unsorted calendar")
    last_indices = {day[:7]: i for i, day in enumerate(calendar)}
    return {m: tuple((calendar + [None, None])[i:i + 3])
            for m, i in last_indices.items() if "2016-01" <= m <= "2024-12"}
