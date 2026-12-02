"""Source revision admission tests; no real quotes or performance calculations."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("m12_gap_runner_tests", ROOT / "scripts/m12_continue_run.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    import m12_gap_collect as gc
    config = tmp_path / "research.json"
    config.write_text('{"frozen": true}', encoding="utf-8")
    registration = dict(research_config_sha256=m.sha(config), real_accounts_authorized=False,
        holdout_open=False, paper_live=False, prior_receipt_sha256="parenthash",
        data_revision_id="M12_GAP_REPAIR_V1")
    path = tmp_path / "GAP_CONFIG.json"
    path.write_text(json.dumps(registration), encoding="utf-8")
    (tmp_path / "SOURCE_RECEIPT.json").write_text('{}', encoding="utf-8")
    queries = [dict(kind="daily", date="2022-03-16"), dict(kind="daily", date="2017-01-26")]
    entries = {m.original_collector.query_id(q): dict(query=q, status=s) for q, s in
               zip(queries, ["SUCCESS", "ISOLATED_EXHAUSTED"])}
    state = dict(gap_registration=dict(path=path.name, sha256=m.sha(path), query_plan_sha256="queryhash"),
        prior_receipt=dict(path=str(tmp_path / "parent/SOURCE_RECEIPT.json"), sha256="parenthash"),
        artifact_index_sha256="indexhash", incomplete_response_bytes_unknown=True,
        ended_at="2026-12-02T06:00:00Z", status="PARTIAL_SOURCE", inflight=[])
    checked = dict(state=state, queries=entries, plan=queries)
    monkeypatch.setattr(gc, "verify_archive", lambda _: checked)
    monkeypatch.setattr(m, "audit_bundle", lambda *a: dict(registered_plan=list(queries), roots={tmp_path / "parent"}))
    return config, path, registration, checked, tmp_path


def test_gap_source_preserves_full_denominator_and_unknowns(fixture):
    config, reg, _, checked, source = fixture
    result = m.audit_gap_bundle(source, config, source / "calendar", reg)
    assert len(result["plan"]) == 1 and len(result["partition_coverage"]) == 2
    assert result["partition_coverage"][1]["status"] == "ISOLATED_EXHAUSTED"
    assert result["unknown_incomplete_response_bytes"] is True
    assert result["data_revision"]["parent_source_receipt_sha256"] == "parenthash"


@pytest.mark.parametrize("field,value", [("research_config_sha256", "changed"), ("holdout_open", True),
                                        ("real_accounts_authorized", True)])
def test_gap_source_cannot_change_research_or_open_other_gates(fixture, field, value):
    config, reg, registration, _, source = fixture
    registration[field] = value
    reg.write_text(json.dumps(registration), encoding="utf-8")
    with pytest.raises(ValueError, match="unchanged research"):
        m.audit_gap_bundle(source, config, source / "calendar", reg)


def test_gap_source_cannot_substitute_parent(fixture):
    config, reg, _, checked, source = fixture
    checked["state"]["prior_receipt"]["sha256"] = "otherparent"
    with pytest.raises(ValueError, match="substitute"):
        m.audit_gap_bundle(source, config, source / "calendar", reg)


@pytest.mark.parametrize("field,value", [("ended_at", None), ("status", "RUNNING"), ("inflight", [1])])
def test_unfrozen_gap_source_cannot_enter_analysis(fixture, field, value):
    config, reg, _, checked, source = fixture
    checked["state"][field] = value
    with pytest.raises(ValueError, match="frozen terminal"):
        m.audit_gap_bundle(source, config, source / "calendar", reg)


def test_gap_source_cannot_remove_hard_date(fixture, monkeypatch):
    config, reg, _, checked, source = fixture
    full = list(checked["plan"])
    monkeypatch.setattr(m, "audit_bundle", lambda *a: dict(registered_plan=full, roots={source}))
    checked["plan"] = full[:1]
    with pytest.raises(ValueError, match="shrink"):
        m.audit_gap_bundle(source, config, source / "calendar", reg)
