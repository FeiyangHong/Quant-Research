"""Offline checks of collection safety and accounting; never import the real SDK."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "m11_collect.py"
SPEC = importlib.util.spec_from_file_location("m11_collect", SCRIPT)
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)


@pytest.fixture
def configured(tmp_path):
    config = json.loads((SCRIPT.parents[1] / "configs" / "m11_price_volume.json").read_text(encoding="utf-8"))
    config["limits"]["source_attempts"] = 128
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    return config, config_path


def prepare(configured, tmp_path):
    config, path = configured
    _, receipt = m.initialize(path, tmp_path / "collection")
    receipt.state["sdk_source_sha256"] = "fake-sdk-not-market-evidence"
    receipt.save()
    return config, receipt


def test_post_2024_rejected_before_output_or_source(configured, tmp_path):
    config, path = configured
    config["end"] = "2025-01-01"
    path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="2024"):
        m.initialize(path, tmp_path / "forbidden")
    assert not (tmp_path / "forbidden").exists()


def test_existing_output_cannot_reset_budget(configured, tmp_path):
    config, receipt = prepare(configured, tmp_path)
    receipt.before("send_msg")
    before = receipt.path.read_bytes()
    with pytest.raises(FileExistsError):
        m.initialize(configured[1], receipt.output)
    assert receipt.path.read_bytes() == before


def test_byte_overage_is_saved_and_counted_once(configured, tmp_path):
    _, receipt = prepare(configured, tmp_path)
    receipt.state["limits"]["saved_response_bytes"] = 2
    request_id = receipt.before("send_msg")
    with pytest.raises(m.BudgetStop):
        receipt.completed(request_id, "abcd")
    state = json.loads(receipt.path.read_text(encoding="utf-8"))
    assert state["used"]["saved_response_bytes"] == 4
    assert state["budget_stop"] == "SAVED_RESPONSE_BYTE_LIMIT"
    assert (receipt.output / state["requests"][0]["raw_path"]).read_bytes() == b"abcd"
    with pytest.raises(RuntimeError, match="exactly once"):
        receipt.completed(request_id, "abcd")
    assert receipt.state["used"]["saved_response_bytes"] == 4
    with pytest.raises(m.BudgetStop):
        receipt.before("send_msg")
    assert receipt.state["used"]["source_attempts"] == 1
    assert receipt.state["budget_stop"] == "SAVED_RESPONSE_BYTE_LIMIT"


def test_request_reservation_is_durable_before_call(configured, tmp_path):
    _, receipt = prepare(configured, tmp_path)
    receipt.state["limits"]["source_attempts"] = 1
    seen = []

    def network_stub(message):
        state = json.loads(receipt.path.read_text(encoding="utf-8"))
        seen.append(state["used"]["source_attempts"])
        assert state["requests"][0]["status"] == "STARTED"
        return "body"

    wrapped = receipt.wrap(network_stub, "send_msg", minimum_interval=0)
    assert wrapped("request") == "body"
    with pytest.raises(m.BudgetStop):
        wrapped("forbidden request")
    assert seen == [1]
    assert receipt.state["used"] == {"source_attempts": 1, "saved_response_bytes": 4, "send_msg": 1}


class FakeResult:
    def __init__(self, fields, rows, page_failure=None):
        self.fields, self.rows, self.position = fields, rows, 0
        self.error_code, self.error_msg = "0", "success"
        self.page_failure = page_failure

    def next(self):
        if self.position < len(self.rows):
            return True
        if self.page_failure:
            self.page_failure()
        return False

    def get_row_data(self):
        row = self.rows[self.position]
        self.position += 1
        return row


def history_row(code, flag):
    return ["2015-01-05", code, "10", "11", "9", "10", "10", "100", "1000", flag, "1", "1", "0", "0"]


def test_empty_pagination_preserves_partial_failure(configured, tmp_path):
    config, receipt = prepare(configured, tmp_path)
    wrapped = receipt.wrap(lambda: None, "send_msg", minimum_interval=0)
    query = m.build_queries(config)[0]
    sdk = SimpleNamespace(query_history_k_data_plus=lambda *args, **kwargs: FakeResult(
        m.HISTORY_FIELDS.split(","), [history_row(query["code"], "3")], wrapped))
    payload = m.query_once(sdk, query, receipt, 1)
    assert payload["status"] == "FAILED"
    assert payload["retryable"] is True
    assert payload["row_count"] == 1
    assert payload["error_type"] == "ReceiveFailure"
    assert receipt.state["requests"][0]["status"] == "ERROR"


def test_paginated_provider_error_not_success(configured, tmp_path):
    config, receipt = prepare(configured, tmp_path)
    query = m.build_queries(config)[0]
    result = FakeResult(m.HISTORY_FIELDS.split(","), [history_row(query["code"], "3")])

    def page_error():
        result.error_code, result.error_msg = "10002007", "receive failure"

    result.page_failure = page_error
    sdk = SimpleNamespace(query_history_k_data_plus=lambda *args, **kwargs: result)
    payload = m.query_once(sdk, query, receipt, 1)
    assert payload["status"] == "FAILED" and payload["retryable"]
    assert payload["row_count"] == 1


def test_full_fake_sdk_collects_fixed_queries_and_counts_only_source_bytes(configured, tmp_path, monkeypatch):
    config, receipt = prepare(configured, tmp_path)
    monkeypatch.setattr(m.time, "sleep", lambda _: None)
    sock = SimpleNamespace(send_msg=lambda message: "decoded")

    class Connection:
        def connect(self, key):
            return None

    sock.SocketUtil = Connection

    class SDK:
        def login(self):
            sock.SocketUtil().connect("0")
            sock.send_msg("anonymous login")
            return SimpleNamespace(error_code="0", error_msg="success")

        def logout(self):
            sock.send_msg("logout")
            return SimpleNamespace(error_code="0", error_msg="success")

        def query_history_k_data_plus(self, code, fields, **kwargs):
            assert kwargs["end_date"] <= "2024-12-31"
            sock.send_msg("bounded history")
            return FakeResult(fields.split(","), [history_row(code, kwargs["adjustflag"])])

        def query_adjust_factor(self, code, **kwargs):
            assert kwargs["end_date"] <= "2024-12-31"
            sock.send_msg("bounded factors")
            return FakeResult(["code", "dividOperateDate", "foreAdjustFactor", "backAdjustFactor", "adjustFactor"],
                              [[code, "2015-06-01", "1", "1", "1"]])

    state = m.collect(config, receipt, SDK(), sock)
    assert state["status"] == "COMPLETE"
    assert len(state["queries"]) == 62
    assert state["used"] == {"source_attempts": 65, "saved_response_bytes": 64 * len(b"decoded"), "connect": 1, "send_msg": 64}
    query_calls = [r for r in state["requests"] if r["query"].get("code")]
    assert [r["query"]["kind"] for r in query_calls[:2]] == ["prefix", "prefix"]
    assert len(list((receipt.output / "raw").glob("*.json"))) == 62
    assert len((receipt.output / "ATTEMPTS.jsonl").read_text(encoding="utf-8").splitlines()) == 62
    prefix = [q for q in state["queries"] if q["query"]["kind"] == "prefix"]
    assert [q["query"]["code"] for q in prefix] == config["instruments"][:2]
    assert all(q["query"]["end"] == "2021-12-31" for q in prefix)
    for query in state["queries"]:
        assert m.digest((receipt.output / query["raw_path"]).read_bytes()) == query["sha256"]


def test_only_one_transient_retry_and_no_id_replacement(configured, tmp_path, monkeypatch):
    config, receipt = prepare(configured, tmp_path)
    receipt.state["queries"] = receipt.state["queries"][:1]
    monkeypatch.setattr(m.time, "sleep", lambda _: None)
    sock = SimpleNamespace(send_msg=lambda message: "network failure")
    calls = []

    def history(code, *args, **kwargs):
        calls.append(code)
        sock.send_msg("bounded query")
        return SimpleNamespace(fields=[], error_code="10002007", error_msg="receive failure")

    sdk = SimpleNamespace(login=lambda: SimpleNamespace(error_code="0", error_msg="success"),
                          logout=lambda: SimpleNamespace(error_code="0", error_msg="success"),
                          query_history_k_data_plus=history)
    state = m.collect(config, receipt, sdk, sock)
    assert state["status"] == "INCOMPLETE"
    assert calls == [config["instruments"][0]] * 2
    assert len(state["queries"][0]["attempts"]) == 2
    assert state["queries"][0]["status"] == "FAILED"


def test_watchdog_kills_worker_and_preserves_registered_consumption(configured, tmp_path, monkeypatch):
    _, receipt = prepare(configured, tmp_path)
    receipt.before("send_msg")
    receipt.state["queries"][0]["status"] = "STARTED"
    receipt.save()

    class HungProcess:
        pid = 12345
        returncode = None

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = -9

        def wait(self, timeout):
            assert self.returncode == -9
            return self.returncode

    process = HungProcess()
    monkeypatch.setattr(m.subprocess, "Popen", lambda *args, **kwargs: process)
    ticks = iter([0, 2])
    monkeypatch.setattr(m.time, "monotonic", lambda: next(ticks))
    state = m.supervise(receipt.output, None, wall_seconds=1)
    assert process.returncode == -9
    assert state["status"] == "TIMEOUT"
    assert state["used"]["source_attempts"] == 1
    assert state["requests"][0]["status"] == "STARTED"
    assert state["queries"][0]["status"] == "TIMEOUT"
    assert state["incomplete_response_bytes"] == "UNKNOWN_FOR_STARTED_REQUESTS"


def test_distribution_version_is_distinct_from_wire_protocol(tmp_path):
    package = tmp_path / "baostock"
    package.mkdir()
    entry = package / "__init__.py"
    entry.write_text("__version__ = '00.9.40'\n")
    meta = Path("baostock-0.9.4.dist-info/METADATA")
    (tmp_path / meta).parent.mkdir()
    (tmp_path / meta).write_text("Name: baostock\nVersion: 0.9.4\n")
    distribution = SimpleNamespace(version="0.9.4", files=[meta], locate_file=lambda path: tmp_path / path)
    sdk = SimpleNamespace(__file__=str(entry), __version__="00.9.40")
    identity = m.sdk_identity(sdk, distribution)
    assert identity["sdk_distribution_version"] == "0.9.4"
    assert identity["sdk_protocol_version"] == "00.9.40"
    assert identity["sdk_distribution_metadata_sha256"] == m.digest((tmp_path / meta).read_bytes())
    sdk.__file__ = str(tmp_path / "other" / "__init__.py")
    with pytest.raises(ValueError, match="path"):
        m.sdk_identity(sdk, distribution)


def test_zero_consumption_failure_link_is_immutable_and_inconsistent_budget_rejected(configured, tmp_path):
    _, receipt = prepare(configured, tmp_path)
    receipt.state.update(status="FAILED", error="version check before source")
    receipt.save()
    original = receipt.path.read_bytes()
    _, second = m.initialize(configured[1], tmp_path / "continuation", receipt.path)
    assert receipt.path.read_bytes() == original
    assert second.state["prior_receipt"]["sha256"] == m.digest(original)
    assert (second.output / "PRIOR_RECEIPT.json").read_bytes() == original
    receipt.state["used"]["source_attempts"] = 1
    receipt.save()
    with pytest.raises(ValueError, match="never reset"):
        m.initialize(configured[1], tmp_path / "forbidden_reset", receipt.path)
    assert not (tmp_path / "forbidden_reset").exists()


def test_resume_carries_charges_and_skips_successes_and_exhausted_failures(configured, tmp_path):
    config, receipt = prepare(configured, tmp_path)
    request = receipt.before("send_msg")
    receipt.completed(request, "saved source body")
    success = receipt.state["queries"][0]
    payload = b'{"status":"SUCCESS"}'
    sha = m.immutable(receipt.output / "raw" / "successful.json", payload)
    success.update(status="SUCCESS", raw_path="raw/successful.json", sha256=sha)
    failed = receipt.state["queries"][1]
    failed.update(status="FAILED", attempts=[{"attempt": 1, "retryable": True}, {"attempt": 2, "retryable": True}])
    interrupted = receipt.state["queries"][2]
    interrupted.update(status="STARTED", attempt=1)
    receipt.state.update(status="WORKER_FAILED", ended_at=m.now())
    receipt.save()
    original = receipt.path.read_bytes()
    _, continued = m.initialize(configured[1], tmp_path / "resume", receipt.path)
    assert continued.state["used"] == receipt.state["used"]
    assert continued.state["session_start_used"] == receipt.state["used"]
    assert continued.state["requests"][0]["raw_path"] == str((receipt.output / "decoded_responses/0001.txt").resolve())
    assert continued.state["queries"][0]["raw_path"] == str((receipt.output / "raw/successful.json").resolve())
    assert m.next_attempt(continued.state["queries"][0]) is None
    assert m.next_attempt(continued.state["queries"][1]) is None
    assert m.next_attempt(continued.state["queries"][2]) == 2
    assert continued.before("send_msg") == 2
    assert receipt.path.read_bytes() == original
    assert continued.state["used"]["saved_response_bytes"] == len(b"saved source body")


def test_retry_reconnects_and_charges_connection_and_login(configured, tmp_path, monkeypatch):
    config, receipt = prepare(configured, tmp_path)
    receipt.state["queries"] = receipt.state["queries"][:1]
    monkeypatch.setattr(m.time, "sleep", lambda _: None)
    events = []
    context = SimpleNamespace(default_socket=None)
    sock = SimpleNamespace(send_msg=lambda msg: "response")

    class Connection:
        def connect(self, key):
            events.append("connect")
            context.default_socket = SimpleNamespace(close=lambda: events.append("close"))

    sock.SocketUtil = Connection

    class SDK:
        calls = 0

        def login(self):
            sock.SocketUtil().connect("0")
            sock.send_msg("login")
            events.append("login")
            return SimpleNamespace(error_code="0", error_msg="success")

        def logout(self):
            sock.send_msg("logout")
            return SimpleNamespace(error_code="0", error_msg="success")

        def query_history_k_data_plus(self, code, fields, **kwargs):
            self.calls += 1
            sock.send_msg("query")
            events.append("query")
            if self.calls == 1:
                return SimpleNamespace(fields=[], error_code="10002007", error_msg="receive failure")
            return FakeResult(fields.split(","), [history_row(code, kwargs["adjustflag"])])

    state = m.collect(config, receipt, SDK(), sock, context)
    assert events == ["connect", "login", "query", "close", "connect", "login", "query"]
    assert state["status"] == "COMPLETE"
    assert state["used"]["connect"] == 2
    assert state["used"]["send_msg"] == 5
    assert state["used"]["source_attempts"] == 7
    assert state["connection_recoveries"][0]["closed_old_socket"]
