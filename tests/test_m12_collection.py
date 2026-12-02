"""Synthetic transport tests only; no authentication or market data requests."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("m12_collect", ROOT / "scripts/m12_collect.py")
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)
CALENDAR = ROOT / "tests/fixtures/m5_verified_calendar_2015_2024.json"


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda _: None)
    config = json.loads((ROOT / "configs/m12_market.json").read_text(encoding="utf-8"))
    config.pop("transport", None)
    config["limits"]["sample_source_attempts"] = 56
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    _, receipt = m.initialize(path, CALENDAR, tmp_path / "sample", "sample")
    return config, path, receipt


class Result:
    def __init__(self, fields, rows, day=None):
        self.fields, self.rows, self.position = fields, rows, 0
        self.day = day
        self.error_code, self.error_msg = "0", "success"

    def next(self):
        return self.position < len(self.rows)

    def get_row_data(self):
        row = self.rows[self.position]
        self.position += 1
        return row


def daily_row(day, code="sz.302132"):
    values = {"date": day, "code": code, "open": "10.0000", "high": "11.0000", "low": "9.0000",
              "close": "10.0000", "preclose": "10.0000", "volume": "100", "amount": "1000",
              "adjustflag": "3", "tradestatus": "1", "pctChg": "0.000000", "isST": "0"}
    return [values[f] for f in m.PRICE_FIELDS]


def fake_sdk():
    events = []
    context = SimpleNamespace(default_socket=None)
    sock = SimpleNamespace(send_msg=lambda message: "decoded response")

    class Connection:
        def connect(self, key):
            events.append("connect")
            context.default_socket = SimpleNamespace(close=lambda: events.append("close"))

    sock.SocketUtil = Connection

    class SDK:
        def login(self):
            sock.SocketUtil().connect("0")
            sock.send_msg("login")
            return SimpleNamespace(error_code="0", error_msg="success")

        def logout(self):
            sock.send_msg("logout")
            return SimpleNamespace(error_code="0", error_msg="success")

        def query_daily_history_k_AStock(self, date):
            events.append(("daily", date))
            sock.send_msg("daily " + date)
            return Result(m.PRICE_FIELDS + ["peTTM"], [daily_row(date) + ["UNREQUESTED_SYNTHETIC_VALUE"]])

        def query_all_stock(self, day):
            events.append(("universe", day))
            sock.send_msg("universe " + day)
            return Result(["code", "tradeStatus", "code_name"], [["sz.302132", "1", "SYNTHETIC_FIXTURE"]], day)

    return SDK(), sock, context, events


def test_frozen_calendar_and_query_counts(prepared):
    config, _, _ = prepared
    dates, sha = m.load_calendar(CALENDAR, config["calendar_sha256"])
    assert sha == "d2975e5273586d38907a6cb0784a70d0b92261d57cca54cb9015539809538103"
    assert len(m.query_plan(config, dates, "sample")) == 16
    full = m.query_plan(config, dates, "full")
    assert len(full) == 2431 + 108
    assert sum(q["kind"] == "universe" for q in full) == 108
    assert max(q["date"] for q in full) == "2024-12-31"


def test_post2024_rejected_before_sdk(prepared):
    _, _, receipt = prepared
    sdk = SimpleNamespace(query_daily_history_k_AStock=lambda **kwargs: pytest.fail("network must not run"))
    with pytest.raises(ValueError):
        m.query_once(sdk, {"kind": "daily", "date": "2025-01-01"}, receipt, 1)
    assert receipt.state["used"]["source_attempts"] == 0


def test_batch_shape_date_duplicate_and_saturation_validation():
    query = {"kind": "daily", "date": "2020-07-31"}
    row = daily_row(query["date"])
    m.validate_response(query, m.PRICE_FIELDS, [row])
    with pytest.raises(ValueError, match="duplicate"):
        m.validate_response(query, m.PRICE_FIELDS, [row, row])
    with pytest.raises(ValueError, match="Wrong response day"):
        m.validate_response(query, m.PRICE_FIELDS, [daily_row("2020-07-30")])
    with pytest.raises(ValueError, match="ceiling"):
        m.validate_response(query, m.PRICE_FIELDS, [[]] * 20000)
    with pytest.raises(ValueError, match="echo"):
        m.validate_response({"kind": "universe", "date": "2020-07-31"},
                            ["code", "tradeStatus", "code_name"], [["sz.302132", "1", "fixture"]], "2020-07-30")


def test_complete_fake_sample_preserves_unknown_prefix_and_excludes_financial_projection(prepared):
    config, _, receipt = prepared
    sdk, sock, context, events = fake_sdk()
    state = m.collect(config, receipt, sdk, sock, context)
    assert state["status"] == "COMPLETE"
    assert state["used"]["source_attempts"] == 19  # connect + login + 16 queries + logout
    assert state["known_global_used"]["source_attempts"] == 186 + 19
    assert state["used"]["saved_response_bytes"] == 18 * len(b"decoded response")
    assert len([event for event in events if isinstance(event, tuple)]) == 16
    assert "requests" not in state and "queries" not in state
    assert receipt.path.stat().st_size < 15000
    records = m.query_records(receipt.output)
    daily = records["daily_2015-01-05"]
    projected = json.loads((receipt.output / daily["projected_path"]).read_text(encoding="utf-8"))
    assert projected["fields"] == m.PRICE_FIELDS
    assert projected["rows"][0][1] == "sz.302132"
    assert "peTTM" not in projected["fields"]
    assert "UNREQUESTED_SYNTHETIC_VALUE" not in json.dumps(projected)
    assert m.digest((receipt.output / daily["raw_path"]).read_bytes()) == daily["sha256"]
    assert m.digest((receipt.output / "ARTIFACT_INDEX.json").read_bytes()) == state["artifact_index_sha256"]


def test_budget_before_call_and_byte_overage_preserve_actual_use(prepared):
    _, _, receipt = prepared
    receipt.state["limits"]["saved_response_bytes"] = 2
    called = []

    def response():
        on_disk = json.loads(receipt.path.read_text(encoding="utf-8"))
        called.append(on_disk["used"]["source_attempts"])
        return "long body"

    with pytest.raises(m.BudgetStop):
        receipt.wrap(response, "send_msg", minimum_interval=0)()
    assert called == [1]
    assert receipt.state["used"]["saved_response_bytes"] == len(b"long body")
    assert (receipt.output / receipt.state["last_request"]["raw_path"]).read_bytes() == b"long body"
    with pytest.raises(RuntimeError, match="exactly once"):
        receipt.completed(1, "long body")
    with pytest.raises(m.BudgetStop):
        receipt.before("send_msg")
    assert receipt.state["used"]["source_attempts"] == 1


def test_sample_request_cap_blocks_before_source_callback(prepared):
    _, _, receipt = prepared
    receipt.state["used"]["source_attempts"] = 55
    calls = []
    wrapped = receipt.wrap(lambda: calls.append("called") or "body", "send_msg", minimum_interval=0)
    assert wrapped() == "body"
    with pytest.raises(m.BudgetStop, match="SOURCE_ATTEMPT_LIMIT"):
        wrapped()
    assert calls == ["called"]
    persisted = json.loads(receipt.path.read_text(encoding="utf-8"))
    assert persisted["used"]["source_attempts"] == 56
    assert persisted["known_global_used"]["source_attempts"] == 186 + 56


def test_full_requires_hash_bound_gate_and_inherits_used_successes(prepared, tmp_path):
    config, path, sample = prepared
    sdk, sock, context, _ = fake_sdk()
    m.collect(config, sample, sdk, sock, context)
    original = sample.path.read_bytes()
    with pytest.raises(ValueError, match="gate"):
        m.initialize(path, CALENDAR, tmp_path / "forbidden", "full", sample.path)
    gate = tmp_path / "gate.json"
    gate.write_text(json.dumps({"status": "ALLOW_FULL_COLLECTION", "config_sha256": sample.state["config_sha256"],
                                "sample_receipt_sha256": m.digest(original)}), encoding="utf-8")
    _, full = m.initialize(path, CALENDAR, tmp_path / "full", "full", sample.path, gate)
    assert full.state["used"] == sample.state["used"]
    assert full.state["session_used"]["source_attempts"] == 0
    assert full.state["planned_query_count"] == 2539
    inherited = m.query_records(full.output)
    assert len(inherited) == 16
    assert Path(inherited["daily_2015-01-05"]["raw_path"]).is_absolute()
    assert sample.path.read_bytes() == original
    assert m.safety.next_attempt(inherited["daily_2015-01-05"]) is None
    assert m.digest((full.output / "PRIOR_RECEIPT.json").read_bytes()) == m.digest(original)


def test_finished_resume_has_no_new_login_or_source_calls(prepared, tmp_path):
    config, path, sample = prepared
    sdk, sock, context, _ = fake_sdk()
    m.collect(config, sample, sdk, sock, context)
    _, resumed = m.initialize(path, CALENDAR, tmp_path / "resumed", "sample", sample.path)
    previous = dict(resumed.state["used"])
    sdk.login = lambda: pytest.fail("completed queries must not cause new source calls")
    state = m.collect(config, resumed, sdk, sock, context)
    assert state["status"] == "COMPLETE"
    assert state["used"] == previous


def test_inherited_raw_tamper_is_rejected(prepared, tmp_path):
    config, path, sample = prepared
    sdk, sock, context, _ = fake_sdk()
    m.collect(config, sample, sdk, sock, context)
    first = m.query_records(sample.output)["daily_2015-01-05"]
    (sample.output / first["raw_path"]).write_text("tampered", encoding="utf-8")
    with pytest.raises(ValueError, match="hash mismatch"):
        m.initialize(path, CALENDAR, tmp_path / "invalid", "sample", sample.path)
    assert not (tmp_path / "invalid").exists()


def test_guard_socket_rejects_eof_and_total_message_deadline(monkeypatch):
    raw = SimpleNamespace(settimeout=lambda seconds: None, send=lambda data: len(data), recv=lambda size: b"")
    guard = m.GuardSocket(raw)
    guard.send(b"request")
    with pytest.raises(m.ReceiveFailure, match="EOF"):
        guard.recv(8192)
    guard.deadline = 0
    monkeypatch.setattr(m.time, "monotonic", lambda: 100)
    with pytest.raises(TimeoutError, match="deadline"):
        guard.recv(8192)


def test_transport_retry_reconnects_then_preserves_exhausted_failure(prepared):
    config, _, receipt = prepared
    sdk, sock, context, events = fake_sdk()
    original = sock.send_msg
    failed_day = m.SAMPLE_DATES[0]

    def response(message):
        return None if message == "daily " + failed_day else original(message)

    sock.send_msg = response
    state = m.collect(config, receipt, sdk, sock, context)
    entry = m.query_records(receipt.output)["daily_" + failed_day]
    assert state["status"] == "INCOMPLETE"
    assert entry["status"] == "FAILED" and len(entry["attempts"]) == 2
    assert len([e for e in events if e == ("daily", failed_day)]) == 2
    assert events.count("close") == 2  # Before retry and before next query.
    assert state["used"]["connect"] == 3
    assert state["transport_failure_streak"] == 0


def test_ten_consecutive_failed_market_attempts_stop(prepared):
    config, _, receipt = prepared
    sdk, sock, context, events = fake_sdk()
    original = sock.send_msg
    sock.send_msg = lambda message: None if message.startswith(("daily ", "universe ")) else original(message)
    state = m.collect(config, receipt, sdk, sock, context)
    assert state["status"] == "STOPPED"
    assert state["transport_failure_streak"] == 10
    assert len([event for event in events if isinstance(event, tuple)]) == 10
    assert state["used"]["source_attempts"] <= 56


def legacy_timeout_sample(prepared):
    """A synthetic prior ledger with six failed pairs and a seventh unsent dispatch."""
    config, path, receipt = prepared
    sdk, sock, context, _ = fake_sdk()
    original = sock.send_msg
    sock.send_msg = receipt.wrap(lambda message: None if message.startswith("daily ") else original(message),
                                 "send_msg", minimum_interval=0)

    def save_query(query, attempts):
        entry = {"query": query, "attempts": []}
        for attempt in attempts:
            payload = m.query_once(sdk, query, receipt, attempt)
            raw = f"attempts/{m.query_id(query)}_{attempt}.json"
            item = {"attempt": attempt, "status": payload["status"], "retryable": payload["retryable"],
                    "raw_path": raw, "sha256": m.immutable(receipt.output / raw, m.encoded(payload)),
                    "row_count": payload["row_count"]}
            entry["attempts"].append(item)
            entry.update(item)
        m.atomic_json(receipt.output / "queries" / (m.query_id(query) + ".json"), entry)
        return entry

    for day in m.SAMPLE_DATES[:6]:
        save_query({"kind": "daily", "date": day}, [1, 2])
        save_query({"kind": "universe", "date": day}, [1])
    seventh = {"kind": "daily", "date": m.SAMPLE_DATES[6]}
    entry = save_query(seventh, [1])
    receipt.context = {"kind": "connect_fixture"}
    while receipt.state["used"]["source_attempts"] < 56:
        receipt.wrap(lambda: None, "connect", minimum_interval=0)()
    payload = m.query_once(sdk, seventh, receipt, 2)
    raw = "attempts/daily_2023-07-18_2.json"
    blocked = {"attempt": 2, "status": payload["status"], "retryable": False,
               "raw_path": raw, "sha256": m.immutable(receipt.output / raw, m.encoded(payload)), "row_count": 0}
    entry["attempts"].append(blocked)
    entry.update(blocked)
    m.atomic_json(receipt.output / "queries/daily_2023-07-18.json", entry)
    receipt.state.update(status="BUDGET_STOP", transport_failure_streak=1, ended_at=m.now())
    receipt.save()
    m.finish_index(receipt)
    amended = json.loads((ROOT / "configs/m12_market.json").read_text(encoding="utf-8"))
    amended["transport"]["prior_timeout_retry"]["prior_receipt_sha256"] = m.digest(receipt.path.read_bytes())
    revised = path.with_name("amended.json")
    revised.write_text(json.dumps(amended), encoding="utf-8")
    return amended, revised, receipt


def test_registered_revision_inherits_budget_and_only_allowed_extra_attempts(prepared, tmp_path):
    amended, revised, prior = legacy_timeout_sample(prepared)
    prior_bytes = prior.path.read_bytes()
    _, receipt = m.initialize(revised, CALENDAR, tmp_path / "revision", "sample", prior.path)
    assert receipt.state["used"]["source_attempts"] == 56
    assert receipt.state["transport_failure_streak"] == 1
    assert "budget_stop" not in receipt.state
    assert receipt.state["prior_budget_stop"] == "SOURCE_ATTEMPT_LIMIT"
    records = m.query_records(receipt.output)
    seventh = records["daily_2023-07-18"]
    assert seventh["attempts"][1]["source_send_msg_calls"] == 0
    assert seventh["attempts"][1]["query_attempt_consumed"] is False
    assert m.next_attempt(seventh, receipt) == 3
    sdk, sock, context, events = fake_sdk()
    state = m.collect(amended, receipt, sdk, sock, context)
    assert state["status"] == "COMPLETE"
    queried = [e for e in events if isinstance(e, tuple)]
    assert len(queried) == 10
    assert all(("universe", day) not in queried for day in m.SAMPLE_DATES[:6])
    assert all(queried.count(("daily", day)) == 1 for day in m.SAMPLE_DATES)
    assert state["used"]["source_attempts"] == 56 + 13
    assert prior.path.read_bytes() == prior_bytes
    assert m.digest((receipt.output / "PRIOR_CONFIG.json").read_bytes()) == prior.state["config_sha256"]


def test_revision_rejects_scope_changes_and_requires_bound_prior(prepared, tmp_path):
    amended, revised, prior = legacy_timeout_sample(prepared)
    with pytest.raises(ValueError, match="prior receipt"):
        m.initialize(revised, CALENDAR, tmp_path / "reset", "sample")
    amended["trend_window"] += 1
    revised.write_text(json.dumps(amended), encoding="utf-8")
    with pytest.raises(ValueError, match="amendment"):
        m.initialize(revised, CALENDAR, tmp_path / "changed", "sample", prior.path)


def test_same_cap_stop_is_not_cleared_and_sample_96_blocks_before_call(prepared, tmp_path):
    amended, revised, prior = legacy_timeout_sample(prepared)
    _, same = m.initialize(prepared[1], CALENDAR, tmp_path / "same", "sample", prior.path)
    assert same.state["budget_stop"] == "SOURCE_ATTEMPT_LIMIT"
    _, receipt = m.initialize(revised, CALENDAR, tmp_path / "larger", "sample", prior.path)
    receipt.state["used"]["source_attempts"] = 95
    called = []
    wrapped = receipt.wrap(lambda: called.append(True) or "body", "send_msg", minimum_interval=0)
    wrapped()
    with pytest.raises(m.BudgetStop):
        wrapped()
    assert called == [True]
    assert receipt.state["used"]["source_attempts"] == 96


def test_approved_extra_attempt_exhaustion_and_full_normal_limit(prepared, tmp_path):
    amended, revised, prior = legacy_timeout_sample(prepared)
    _, receipt = m.initialize(revised, CALENDAR, tmp_path / "revision", "sample", prior.path)
    records = m.query_records(receipt.output)
    first = records["daily_2015-01-05"]
    assert m.next_attempt(first, receipt) == 3
    first["attempts"].append({"attempt": 3, "query_attempt_consumed": True, "retryable": True})
    assert m.next_attempt(first, receipt) is None
    receipt.state["stage"] = "full"
    assert m.next_attempt(records["daily_2016-01-04"], receipt) is None
    seventh = records["daily_2023-07-18"]
    seventh["attempts"].append({"attempt": 3, "query_attempt_consumed": True, "retryable": True})
    assert m.next_attempt(seventh, receipt) is None


def test_partial_socket_receive_metrics_survive_swallowed_timeout(prepared, monkeypatch):
    _, _, receipt = prepared
    clock = [0.0]
    monkeypatch.setattr(m.time, "monotonic", lambda: clock[0])
    timeout_values = []
    pieces = iter([b"partial"])

    def receive(size):
        clock[0] += 20
        try:
            return next(pieces)
        except StopIteration:
            raise TimeoutError("idle timeout")

    guard = m.GuardSocket(SimpleNamespace(settimeout=timeout_values.append, send=lambda data: len(data), recv=receive))
    receipt.socket_context = SimpleNamespace(default_socket=guard)

    def sdk_swallow():
        guard.send(b"query")
        guard.recv(8192)
        try:
            guard.recv(8192)
        except TimeoutError:
            return None

    with pytest.raises(m.ReceiveFailure):
        receipt.wrap(sdk_swallow, "send_msg", minimum_interval=0)()
    metrics = receipt.state["last_request"]["socket_receive"]
    assert metrics["socket_payload_received_bytes"] == 7
    assert metrics["recv_calls"] == 2
    assert metrics["idle_socket_seconds"] == 25 and metrics["message_deadline_seconds"] == 60
    assert metrics["last_error"]["type"] == "TimeoutError"
    assert receipt.state["used"]["saved_response_bytes"] == 0
    assert timeout_values == [25, 25, 25]


@pytest.mark.parametrize("field,value", [("source_attempts", -1), ("source_attempts", 2),
                                         ("saved_response_bytes", 0), ("send_msg", 0)])
def test_resume_rejects_cumulative_counter_tampering(prepared, tmp_path, field, value):
    config, path, sample = prepared
    sdk, sock, context, _ = fake_sdk()
    m.collect(config, sample, sdk, sock, context)
    sample.state["used"][field] = value
    sample.save()
    with pytest.raises(ValueError, match="Accounting"):
        m.initialize(path, CALENDAR, tmp_path / "invalid_counters", "sample", sample.path)


def test_byte_stop_never_cleared_by_transport_amendment(prepared, tmp_path):
    amended, revised, prior = legacy_timeout_sample(prepared)
    prior.state["budget_stop"] = "SAVED_RESPONSE_BYTE_LIMIT"
    prior.save()
    amended["transport"]["prior_timeout_retry"]["prior_receipt_sha256"] = m.digest(prior.path.read_bytes())
    revised.write_text(json.dumps(amended), encoding="utf-8")
    _, resumed = m.initialize(revised, CALENDAR, tmp_path / "bytes_still_stopped", "sample", prior.path)
    assert resumed.state["budget_stop"] == "SAVED_RESPONSE_BYTE_LIMIT"
