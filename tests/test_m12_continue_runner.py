"""Synthetic partition manifests exercise local gaps without generating real IC."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("m12_continue_runner_tests", ROOT / "scripts/m12_continue_run.py")
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)


def example():
    plan = [dict(kind="daily", date=d) for d in ["2017-01-25", "2017-01-26", "2017-02-03"]]
    plan.append(dict(kind="universe", date="2017-01-26"))
    entries = {m.original_collector.query_id(q): dict(query=dict(q), status="SUCCESS", row_count=4) for q in plan}
    return plan, entries


def test_single_gap_keeps_original_date_denominator_and_other_successes():
    plan, entries = example()
    entries["daily_2017-01-26"].update(status="ISOLATED_EXHAUSTED", row_count=0)
    success, coverage = m.partition_selection(plan, entries)
    assert len(coverage) == 4 and len(success) == 3
    assert coverage[1]["status"] == "ISOLATED_EXHAUSTED" and coverage[1]["row_count"] is None
    assert success[-1] == dict(kind="universe", date="2017-01-26")


def test_unattempted_is_not_relabelled_failed_or_successful():
    plan, entries = example()
    entries["daily_2017-02-03"]["status"] = "NOT_ATTEMPTED"
    success, coverage = m.partition_selection(plan, entries)
    assert len(success) == 3 and coverage[2]["status"] == "NOT_ATTEMPTED"
    assert coverage[2]["row_count"] is None


def test_missing_date_record_cannot_disappear_from_coverage():
    plan, entries = example(); del entries["daily_2017-01-26"]
    with pytest.raises(ValueError, match="Every registered partition"):
        m.partition_selection(plan, entries)


@pytest.mark.parametrize("change", [dict(status="STARTED"), dict(query=dict(kind="daily", date="2025-01-02"))])
def test_unfrozen_or_wrong_scope_cannot_be_isolated_as_an_acceptable_gap(change):
    plan, entries = example(); entries["daily_2017-01-26"].update(change)
    with pytest.raises(ValueError, match="Unfrozen or mismatched"):
        m.partition_selection(plan, entries)
