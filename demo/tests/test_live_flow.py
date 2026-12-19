import socket
import threading
from time import monotonic, sleep

import httpx
import pytest
import uvicorn
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from demo import mcp_tools, observations, server, telemetry


@pytest.fixture
def live_app(monkeypatch, tmp_path):
    span_exporter = InMemorySpanExporter()
    trace_provider = TracerProvider()
    trace_provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    metric_reader = InMemoryMetricReader()
    meter_provider = MeterProvider(metric_readers=[metric_reader])
    log_exporter = InMemoryLogRecordExporter()
    logger_provider = LoggerProvider()
    logger_provider.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))
    signals = telemetry.Signals(
        meter_provider.get_meter("test"), trace_provider.get_tracer("test"),
        logger_provider.get_logger("test"),
    )
    for module in (telemetry, mcp_tools, observations, server):
        monkeypatch.setattr(module, "get_signals", lambda: signals)
    monkeypatch.setenv("EVALGUARD_LEDGER", str(tmp_path / "refunds.sqlite3"))

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        monkeypatch.setattr(server, "MCP_BASE_URL", origin)
        runner = uvicorn.Server(uvicorn.Config(server.app, log_level="error", access_log=False))
        thread = threading.Thread(target=runner.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 5
            while not runner.started and thread.is_alive() and monotonic() < deadline:
                sleep(0.01)
            assert runner.started
            with httpx.Client(base_url=origin, timeout=5, trust_env=False) as client:
                yield client, span_exporter, metric_reader, log_exporter
        finally:
            runner.should_exit = True
            thread.join(timeout=5)
            logger_provider.shutdown()
            meter_provider.shutdown()
            trace_provider.shutdown()


def test_refund_pair_crosses_http_and_correlates_private_evidence(live_app):
    client, traces, metrics, logs = live_app
    payload = {
        "question": "Can I get a refund for my recent purchase?",
        "email": "fictional@example.test",
        "phone": "+91-9876543210",
        "pan": "ABCDE1234F",
        "timeout_after_commit": True,
    }

    duplicate = client.post("/agent", json={**payload, "refund_mode": "unguarded"})
    guarded = client.post("/agent", json={**payload, "refund_mode": "guarded"})
    assert duplicate.status_code == guarded.status_code == 200
    assert duplicate.json()["refund_evaluation"]["verdict"] == "DUPLICATE"
    assert len(duplicate.json()["refund_evaluation"]["payments"]) == 2
    assert guarded.json()["refund_evaluation"]["verdict"] == "PASS"
    assert len(guarded.json()["refund_evaluation"]["payments"]) == 1
    assert guarded.json()["tool_result"]["receipt_reused"]

    trace_id = duplicate.headers["x-trace-id"]
    incident = [span for span in traces.get_finished_spans() if f"{span.context.trace_id:032x}" == trace_id]
    clients = {span.context.span_id for span in incident if span.name == "mcp.http.call"}
    servers = [span for span in incident if span.name == "POST /mcp/tools/refund_payment"]
    assert len(clients) == len(servers) == 2
    assert {span.parent.span_id for span in servers} == clients
    assert all(span.parent.is_remote for span in servers)
    assert any(span.attributes.get("http.response.status_code") == 504 for span in servers)

    exported_logs = [record.log_record for record in logs.get_finished_logs()]
    assert any("DUPLICATE" in log.body and f"{log.trace_id:032x}" == trace_id for log in exported_logs)
    serialized_metrics = metrics.get_metrics_data().to_json()
    assert "evalguard_refund_guard_suppressions" in serialized_metrics
    exported = "".join(span.to_json() for span in incident)
    exported += "".join(log.body for log in exported_logs) + serialized_metrics
    for key in ("question", "email", "phone", "pan"):
        assert payload[key] not in exported


def test_rag_detects_grounding_and_variant_regression(live_app):
    client, _, _, _ = live_app
    payload = {"question": "Can I get a refund for my recent purchase?"}
    healthy = client.post("/rag", json=payload).json()
    poor = client.post("/rag", json={**payload, "scenario": "poor_retrieval"}).json()
    regressed = client.post("/rag", json={**payload, "scenario": "v2_regression"}).json()

    assert healthy["quality"] == healthy["retrieval_quality"] == "pass"
    assert poor["quality"] == "ungrounded" and poor["retrieval_quality"] == "poor"
    assert regressed["quality"] == "ungrounded" and regressed["prompt_version"] == "v2"
    assert regressed["input_tokens"] > healthy["input_tokens"]


def test_ask_has_no_retrieval_or_tool(live_app):
    client, traces, _, _ = live_app
    response = client.post("/ask", json={"question": "What is a refund?"})
    assert response.json()["retrieved_documents"] == 0
    assert response.json()["quality"] == "not applicable"
    assert client.get("/refunds").json() == []
    assert not {"rag.retrieve", "mcp.http.call"} & {s.name for s in traces.get_finished_spans()}


@pytest.mark.parametrize("mode,timeout,expected", [
    ("guarded", False, ["ledger_commit"]),
    ("unguarded", True, ["ledger_commit", "timeout_after_commit", "retry", "ledger_commit"]),
    ("guarded", True, ["ledger_commit", "timeout_after_commit", "retry", "receipt_reused"]),
])
def test_recorded_effects_are_scoped_and_ordered(live_app, mode, timeout, expected):
    client, _, _, _ = live_app
    response = client.post("/agent", json={
        "question": "Please refund my $137.50 purchase.",
        "refund_mode": mode, "timeout_after_commit": timeout,
    })
    assert response.status_code == 200
    run = client.get("/requests").json()[0]
    assert run["id"] == response.headers["X-Run-ID"]
    assert run["trace"] == response.headers["X-Trace-ID"]
    assert "Please refund" not in str(run)
    assert run["evaluation"]["expected_minor"] == 13750
    events = run["events"]
    assert [e["event"] for e in events if e["event"] in {
        "ledger_commit", "receipt_reused", "timeout_after_commit", "retry"
    }] == expected
    keys = [e["key"] for e in events if e["event"] == "tool_call"]
    assert len(keys) == 1 + timeout
    assert len(set(keys)) == len(run["evaluation"]["payments"]) == expected.count("ledger_commit")
    assert [e["event"] for e in events[-2:]] == ["evaluate", "response"]
    if "receipt_reused" in expected:
        assert len({e["receipt"] for e in events if "receipt" in e}) == 1
    assert client.post("/requests/unknown/investigate").status_code == 404
