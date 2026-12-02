"""Offline synthetic fixtures only; never calls SDK or reads actual stock returns."""
from contextlib import contextmanager
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sqlite3

import pandas as pd
import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("m12_offline_runner_test", ROOT / "scripts/m12_run.py")
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)
CALENDAR = ROOT / "tests/fixtures/m5_verified_calendar_2015_2024.json"


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    return m.sha(path)


def config():
    cfg = json.loads((ROOT / "configs/m12_market.json").read_text(encoding="utf-8"))
    # Synthetic receipt fixture does not exercise transport policy revision.
    cfg["limits"]["sample_source_attempts"] = 56
    cfg.pop("transport", None)
    return cfg


def index_for(root, entries):
    refs = {}
    for key, entry in entries.items():
        path = "queries/" + key + ".json"
        refs[key] = dict(manifest_path=path, sha256=dump(root / path, entry))
    (root / "REQUESTS.jsonl").write_text('{"synthetic_test_fixture":true}\n', encoding="utf-8")
    index = dict(queries=refs, request_ledger=dict(path="REQUESTS.jsonl", sha256=m.sha(root / "REQUESTS.jsonl")))
    return dump(root / "ARTIFACT_INDEX.json", index)


@pytest.fixture(scope="module")
def top_archive(tmp_path_factory):
    """All 2539 manifest identities, with deliberately non-market stub payloads.

    Tests exercise the full registration gate; ingest tests below separately
    verify real schema-shaped synthetic rows. Stub payloads cannot be ingested.
    """
    root = tmp_path_factory.mktemp("m12_manifest_fixture")
    cfg = config(); cfg_path = root / "config.json"; config_hash = dump(cfg_path, cfg)
    days, cal_hash = m.collector.load_calendar(CALENDAR, cfg["calendar_sha256"])
    sample = root / "sample"; sample.mkdir()
    dump(sample / "CONFIG.json", cfg)
    sample_index = index_for(sample, {})
    prior = dict(stage="sample", config_sha256=config_hash, calendar_sha256=cal_hash,
                 artifact_index_path="ARTIFACT_INDEX.json", artifact_index_sha256=sample_index,
                 used=dict(source_attempts=0, saved_response_bytes=0))
    prior_hash = dump(sample / "SOURCE_RECEIPT.json", prior)
    full = root / "full"; full.mkdir()
    dump(full / "CONFIG.json", cfg)
    raw_hash = dump(full / "raw_stub.json", {"synthetic_stub_not_a_market_response": True})
    plan = m.collector.query_plan(cfg, days, "full")
    entries = {m.collector.query_id(q): dict(query=q, status="SUCCESS", raw_path="raw_stub.json", sha256=raw_hash,
                                          row_count=1, projected_path="raw_stub.json", projected_sha256=raw_hash) for q in plan}
    index_hash = index_for(full, entries)
    gate = dict(status="ALLOW_FULL_COLLECTION", config_sha256=config_hash, sample_receipt_sha256=prior_hash)
    receipt = dict(study_id=cfg["study_id"], stage="full", status="COMPLETE", ended_at="SYNTHETIC_TEST",
        limits=cfg["limits"], config_sha256=config_hash, calendar_sha256=cal_hash,
        artifact_index_path="ARTIFACT_INDEX.json", artifact_index_sha256=index_hash,
        query_plan_sha256=dump(full / "QUERY_PLAN.json", plan), planned_query_count=2539, successful_planned_queries=2539,
        gate_receipt_sha256=dump(full / "GATE_RECEIPT.json", gate), sample_receipt_sha256=prior_hash,
        used=dict(prior["used"]), session_start_used=dict(prior["used"]),
        prior_receipt=dict(path=str(sample / "SOURCE_RECEIPT.json"), sha256=prior_hash, archived_copy="PRIOR_RECEIPT.json"))
    dump(full / "PRIOR_RECEIPT.json", prior)
    dump(full / "SOURCE_RECEIPT.json", receipt)
    return full, cfg_path, receipt


@contextmanager
def replace_json(path, change):
    original = path.read_bytes()
    payload = json.loads(original); change(payload); dump(path, payload)
    try:
        yield
    finally:
        path.write_bytes(original)


def test_full_registration_gate_counts_every_partition(top_archive):
    source, cfg, _ = top_archive
    bundle = m.audit_bundle(source, cfg, CALENDAR)
    assert len(bundle["days"]) == 2431 and len(bundle["plan"]) == 2539
    assert sum(q["kind"] == "universe" for q in bundle["plan"]) == 108
    assert len(bundle["entries"]) == 2539


@pytest.mark.parametrize("changes", [{"stage": "sample"}, {"status": "INCOMPLETE"}, {"successful_planned_queries": 16}])
def test_sample_and_partial_cannot_compute_research(top_archive, changes):
    source, cfg, _ = top_archive
    with replace_json(source / "SOURCE_RECEIPT.json", lambda x: x.update(changes)):
        with pytest.raises(ValueError, match="full|partition"):
            m.audit_bundle(source, cfg, CALENDAR)


def test_index_and_config_tamper_fail_before_prices(top_archive):
    source, cfg, _ = top_archive
    with replace_json(source / "ARTIFACT_INDEX.json", lambda x: x["queries"].pop(next(iter(x["queries"])))):
        with pytest.raises(ValueError, match="hash"):
            m.audit_bundle(source, cfg, CALENDAR)
    with replace_json(source / "CONFIG.json", lambda x: x.update(minimum_history=200)):
        with pytest.raises(ValueError, match="hash"):
            m.audit_bundle(source, cfg, CALENDAR)


def test_missing_or_failed_partition_not_hidden_by_complete_receipt(top_archive):
    source, cfg, original_receipt = top_archive
    key = "daily_2020-07-31"
    index_path = source / "ARTIFACT_INDEX.json"; receipt_path = source / "SOURCE_RECEIPT.json"
    manifest = source / "queries" / (key + ".json")
    originals = {p: p.read_bytes() for p in (index_path, receipt_path, manifest)}
    try:
        entry = json.loads(originals[manifest]); entry["status"] = "FAILED"
        index = json.loads(originals[index_path]); index["queries"][key]["sha256"] = dump(manifest, entry)
        receipt = deepcopy(original_receipt); receipt["artifact_index_sha256"] = dump(index_path, index)
        dump(receipt_path, receipt)
        with pytest.raises(ValueError, match="failed required"):
            m.audit_bundle(source, cfg, CALENDAR)
        index["queries"].pop(key); receipt["artifact_index_sha256"] = dump(index_path, index); dump(receipt_path, receipt)
        with pytest.raises(ValueError, match="Missing full partition"):
            m.audit_bundle(source, cfg, CALENDAR)
    finally:
        for path, data in originals.items():
            path.write_bytes(data)


def daily_values(day, code):
    return [day, code, "10", "11", "9", "10", "10", "10000000", "100000000", "3", "1", "0", "0"]


def add_partition(root, query, rows, fields=None):
    key = m.collector.query_id(query)
    fields = fields or (m.collector.PRICE_FIELDS if query["kind"] == "daily" else ["code", "tradeStatus", "code_name"])
    payload = dict(query=query, fields=fields, rows=rows, row_count=len(rows), status="SUCCESS", error_code="0",
                   source="BaoStock", sdk_version="0.9.4", response_day=query["date"])
    raw_path = "raw/" + key + ".json"; raw_hash = dump(root / raw_path, payload)
    entry = dict(query=query, status="SUCCESS", raw_path=raw_path, sha256=raw_hash, row_count=len(rows))
    if query["kind"] == "daily":
        indices = [fields.index(name) for name in m.collector.PRICE_FIELDS]
        projection = dict(source_raw_sha256=raw_hash, query=query, fields=m.collector.PRICE_FIELDS,
                          rows=[[row[i] for i in indices] for row in rows])
        path = "projected/" + key + ".json"
        entry.update(projected_path=path, projected_sha256=dump(root / path, projection))
    return entry


@pytest.fixture
def tiny_bundle(tmp_path):
    cfg = config(); cfg_path = tmp_path / "config.json"; dump(cfg_path, cfg)
    days, cal_hash = m.collector.load_calendar(CALENDAR, cfg["calendar_sha256"])
    plan = [dict(kind="daily", date=d) for d in ("2020-06-30", "2020-07-01")] + [dict(kind="universe", date="2020-06-30")]
    codes = ["sh.600000", "sz.302132", "sh.688001", "bj.430001", "sh.900901", "sz.200001"]
    entries = {}
    for query in plan:
        rows = ([daily_values(query["date"], code) + ["FORBIDDEN_PE_VALUE"] for code in codes] if query["kind"] == "daily" else
                [[code, "1", "SYNTHETIC_NAME_NOT_USED"] for code in codes + ["sz.000001", "sh.510300", "sh.000001"]])
        fields = m.collector.PRICE_FIELDS + ["peTTM"] if query["kind"] == "daily" else None
        entries[m.collector.query_id(query)] = add_partition(tmp_path, query, rows, fields)
    dump(tmp_path / "SOURCE_RECEIPT.json", {"synthetic_test_stub": True})
    return dict(source=tmp_path, roots={tmp_path}, config=cfg, config_path=cfg_path, calendar_path=CALENDAR,
                days=days, plan=plan, entries=entries, receipt={}, source_receipt_sha256=m.sha(tmp_path / "SOURCE_RECEIPT.json"),
                config_sha256=m.sha(cfg_path), calendar_sha256=cal_hash, artifact_index_sha256="synthetic-test-only")


def test_streaming_ingest_retains_unknown_and_membership_only_but_not_funds(tiny_bundle):
    db = tiny_bundle["source"] / "quotes.sqlite"
    candidates, membership, metadata, audit = m.ingest(tiny_bundle, db)
    assert candidates == {"sh.600000": "KNOWN_IDENTITY", "sz.302132": "UNKNOWN_IDENTITY", "sz.000001": "KNOWN_IDENTITY"}
    assert membership["2020-06"] == set(candidates)
    assert membership["2020-07"] is None and metadata["2020-07"]["n_members"] is None
    assert audit["membership_only_codes"] == ["sz.000001"]
    assert audit["unknown_identity_codes"] == ["sz.302132"]
    with sqlite3.connect(db) as conn:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(quotes)")]
        assert columns == list(m.RAW_FIELDS) and "peTTM" not in columns and "pctChg" not in columns
        assert conn.execute("SELECT count(*) FROM quotes").fetchone()[0] == 4
    with pytest.raises(FileExistsError):
        m.ingest(tiny_bundle, db)


def test_projection_cannot_rewrite_original_price(tiny_bundle):
    entry = tiny_bundle["entries"]["daily_2020-06-30"]
    path = tiny_bundle["source"] / entry["projected_path"]
    payload = json.loads(path.read_text()); payload["rows"][0][2] = "10.01"
    entry["projected_sha256"] = dump(path, payload)  # even a rebound projected hash cannot change the raw link
    with pytest.raises(ValueError, match="differs from original"):
        m.ingest(tiny_bundle, tiny_bundle["source"] / "bad.sqlite")


def test_projection_whitelist_and_raw_hash_required(tiny_bundle):
    entry = tiny_bundle["entries"]["daily_2020-06-30"]
    path = tiny_bundle["source"] / entry["projected_path"]
    payload = json.loads(path.read_text()); payload["fields"].append("peTTM")
    entry["projected_sha256"] = dump(path, payload)
    with pytest.raises(ValueError, match="whitelist"):
        m._payload(tiny_bundle, entry)
    entry["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="hash"):
        m._payload(tiny_bundle, entry)


def test_ohlc_units_status_and_duplicate_dates_fail_closed(tiny_bundle):
    fields = m.collector.PRICE_FIELDS
    row = daily_values("2020-06-30", "sh.600000")
    bad = row.copy(); bad[3] = "9.5"
    with pytest.raises(ValueError, match="OHLC"):
        m.price_row(bad, fields)
    bad = row.copy(); bad[8] = "-1"
    with pytest.raises(ValueError, match="Negative"):
        m.price_row(bad, fields)
    bad = row.copy(); bad[12] = "2"
    with pytest.raises(ValueError, match="status"):
        m.price_row(bad, fields)
    bad = row.copy(); bad[6] = ""
    assert m.price_row(bad, fields)[6] is None  # explicit unknown reference reaches the segment breaker
    with pytest.raises(ValueError, match="duplicate"):
        m.collector.validate_response(dict(kind="daily", date="2020-06-30"), fields, [row, row])


def test_paths_cannot_escape_bound_roots(tiny_bundle):
    with pytest.raises(ValueError, match="escapes"):
        m.resolve_path(tiny_bundle["source"], "../not-bound.json", tiny_bundle["roots"])


def test_offline_run_writes_each_code_incrementally(tiny_bundle, monkeypatch):
    # Only this synthetic integration fixture replaces the registration gate.
    # Separate tests above enforce the real CLI's complete 2539-partition gate.
    monkeypatch.setattr(m, "audit_bundle", lambda *args: tiny_bundle)
    monkeypatch.setattr(m, "IMPORTED_CODE_HASHES", {name: m.sha(ROOT / name) for name in m.CODE_FILES})
    output = tiny_bundle["source"] / "run"
    summary = m.run(tiny_bundle["config_path"], tiny_bundle["source"], output, CALENDAR)
    obs = pd.read_csv(output / "OBSERVATIONS.csv")
    assert len(obs) == 3 * 108 and obs.groupby("code").size().eq(108).all()
    assert obs.pair_status.ne("PAIRED").all()  # two toy days cannot produce signal/return evidence
    assert summary["real_accounts"] == 0 and summary["identity_status"] == "UNRESOLVED_IDENTITIES"
    assert len(pd.read_csv(output / "MONTHLY_IC.csv")) == 108
    assert json.loads((output / "RUN_STATUS.json").read_text())["status"] == "COMPLETE"
    hashes = json.loads((output / "ARTIFACT_HASHES.json").read_text())
    assert hashes["quotes.sqlite"] == m.sha(output / "quotes.sqlite")
    assert json.loads((output / "PROVENANCE.json").read_text())["code_hashes"]["src/quant_research/price_volume.py"]
    with pytest.raises(FileExistsError):
        m.run(tiny_bundle["config_path"], tiny_bundle["source"], output, CALENDAR)


def test_only_documented_transport_amendment_can_cross_config_hashes(tmp_path):
    old = config(); old_root = tmp_path / "v1"; old_root.mkdir()
    old_hash = dump(old_root / "CONFIG.json", old)
    index_hash = index_for(old_root, {})
    prior = dict(stage="sample", config_sha256=old_hash, calendar_sha256=old["calendar_sha256"],
                 artifact_index_path="ARTIFACT_INDEX.json", artifact_index_sha256=index_hash,
                 used=dict(source_attempts=0, saved_response_bytes=0))
    prior_hash = dump(old_root / "SOURCE_RECEIPT.json", prior)
    new = deepcopy(old); new["limits"]["sample_source_attempts"] = 96
    new["transport"] = dict(idle_socket_seconds=25, message_deadline_seconds=60, normal_max_query_attempts=2,
        prior_timeout_retry=dict(prior_receipt_sha256=prior_hash,
            query_ids=["daily_" + day for day in m.collector.SAMPLE_DATES[:6]], max_total_query_attempts=3))
    new_root = tmp_path / "v2"; new_root.mkdir()
    new_hash = dump(new_root / "CONFIG.json", new)
    amendment = m.collector.compatible_amendment(prior, prior_hash, old, new, "sample")
    amendment["config_sha256"] = new_hash
    current = dict(stage="sample", config_sha256=new_hash, calendar_sha256=old["calendar_sha256"],
        used=dict(prior["used"]), session_start_used=dict(prior["used"]),
        artifact_index_path="ARTIFACT_INDEX.json", artifact_index_sha256=index_for(new_root, {}),
        prior_receipt=dict(path=str(old_root / "SOURCE_RECEIPT.json"), sha256=prior_hash, archived_copy="PRIOR_RECEIPT.json"),
        prior_config=dict(path=str(old_root / "CONFIG.json"), sha256=old_hash, archived_copy="PRIOR_CONFIG.json"),
        transport_amendment=amendment)
    dump(new_root / "PRIOR_RECEIPT.json", prior); dump(new_root / "PRIOR_CONFIG.json", old)
    dump(new_root / "SOURCE_RECEIPT.json", current)
    roots, hashes = m._ancestry(new_root, current, new_hash, old["calendar_sha256"])
    assert roots == {old_root, new_root} and hashes[prior_hash] == "sample"
    with replace_json(new_root / "PRIOR_CONFIG.json", lambda x: x.update(momentum_lags=[20, 126])):
        with pytest.raises(ValueError, match="hash"):
            m._ancestry(new_root, current, new_hash, old["calendar_sha256"])
    changed = deepcopy(new); changed["minimum_history"] = 200
    with pytest.raises(ValueError, match="amendment"):
        m.collector.compatible_amendment(prior, prior_hash, old, changed, "sample")
    with pytest.raises(ValueError, match="amendment"):
        m.collector.compatible_amendment(prior, prior_hash, old, new, "full")


def test_budget_receipt_cannot_disagree_with_bound_ledger(top_archive):
    source, cfg, _ = top_archive
    with replace_json(source / "SOURCE_RECEIPT.json", lambda x: x["used"].update(source_attempts=1)):
        with pytest.raises(ValueError, match="Accounting"):
            m.audit_bundle(source, cfg, CALENDAR)

