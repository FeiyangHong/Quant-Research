import importlib.util
from pathlib import Path

import pytest

_path = Path(__file__).resolve().parents[1] / "scripts/m12_sample_gate.py"
_spec = importlib.util.spec_from_file_location("m12_sample_gate", _path)
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)


def quote(code="sz.000001", **changes):
    row = dict(date="2020-07-31", code=code, open="10", high="11", low="9", close="10.5",
               preclose="10", volume="100", amount="1050", adjustflag="3", tradestatus="1", isST="0")
    return dict(row, **changes)


def check(row, members=None):
    return gate.semantic_checks({row["code"]: row}, members or {row["code"]: {}}, "2020-07-31",
                                r"^(?:sh\.60[0-9]{4}|sz\.(?:000|001|002|003|300|301)[0-9]{3})$")


def test_missing_amount_stays_unknown_not_zero_or_ineligible():
    result = check(quote(amount="", tradestatus="0"))
    assert result["counts"]["unknown_amount"] == 1
    assert result["counts"]["suspended_rows"] == 1
    assert result["errors"] == []


@pytest.mark.parametrize("changes,reason", [({"date": "2025-01-02"}, "WRONG_SOURCE_SCOPE"),
    ({"adjustflag": "1"}, "WRONG_SOURCE_SCOPE"), ({"low": "11"}, "PRICE_ORDER_CONFLICT"),
    ({"volume": "-1"}, "NEGATIVE_VALUE")])
def test_source_semantic_conflicts_are_explicit(changes, reason):
    assert check(quote(**changes))["errors"][0]["reason"] == reason


def test_unknown_302_identity_is_preserved_without_backfilled_remapping():
    result = check(quote(code="sz.302132"))
    assert result["unknown_daily_identities"] == ["sz.302132"]
    assert result["allowed_daily_rows"] == 0


def test_still_listed_member_missing_daily_is_visible():
    result = check(quote(), {"sz.000001": {}, "sz.000002": {}})
    assert result["only_universe"] == ["sz.000002"]


def test_source_hash_changes_reject_before_loading(tmp_path):
    path = tmp_path / "payload.json"
    path.write_text('{"rows":[]}', encoding="utf-8")
    expected = gate.sha(path)
    path.write_text('{"rows":[1]}', encoding="utf-8")
    with pytest.raises(ValueError, match="Source hash mismatch"):
        gate.read_bound(tmp_path, path.name, expected)
