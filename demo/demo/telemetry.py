"""OpenTelemetry signals for the demo's known routes, tools, and outcomes."""

import atexit
import json
import os
from uuid import uuid4
from collections.abc import Iterator
from contextlib import contextmanager
from collections import deque
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import cache
from time import perf_counter
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from opentelemetry import context, metrics, propagate, trace
from opentelemetry.logs import SeverityNumber
from opentelemetry.exporter.otlp.proto.grpc.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter as HttpLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter as HttpMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter as HttpSpanExporter
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.trace import Span, SpanKind, StatusCode

from llm_obs import configure
from llm_obs.privacy import redact_pii

ROUTES = frozenset({"/ask", "/rag", "/agent"})
TOOLS = frozenset({"lookup_policy", "lookup_pricing", "create_ticket", "refund_payment"})
MODEL_MODES = frozenset({"mock", "groq", "ollama", "openai"})
FINISH_REASONS = frozenset({"stop", "length", "content_filter", "tool_calls", "function_call"})
SCOPE = "evalguard"
BUCKETS_SECONDS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.15, 0.25, 0.4, 0.75, 1, 2, 3, 5, 10, 30)
LOG_FIELDS = frozenset({
    "route", "prompt_version", "model_mode", "verdict", "tool", "attempt", "attempts",
    "refund_mode", "payments", "amount_minor", "currency", "result_count", "http_status",
})
recent_requests = deque(maxlen=100)
route_label = ContextVar("route_label", default="unknown")


# Internal HTTP calls share a short-lived recording. Never use caller-supplied
# trace IDs as map keys, and keep customer text out of the history.
recording_id = ContextVar("recording_id", default="")
_recordings: dict[str, list[dict]] = {}


def capture(event: str, **data) -> None:
    events = _recordings.get(recording_id.get())
    if events is not None:
        span = trace.get_current_span().get_span_context()
        events.append({"event": event, "time": datetime.now(timezone.utc).isoformat(),
                       "span": trace.format_span_id(span.span_id), **data})


class Signals:
    def __init__(self, meter: metrics.Meter, tracer: trace.Tracer, logger=None) -> None:
        self.tracer = tracer
        self.logger = logger
        self.http_duration = meter.create_histogram("evalguard_http_duration", unit="s")
        self.inference_duration = meter.create_histogram("evalguard_inference_duration", unit="s")
        self.ttft = meter.create_histogram("evalguard_ttft", unit="s")
        self.tokens = meter.create_counter("evalguard_tokens")
        self.cost_usd = meter.create_counter("evalguard_estimated_cost_usd")
        self.cost_inr = meter.create_counter("evalguard_estimated_cost_inr")
        self.quality = meter.create_counter("evalguard_quality_evaluations")
        self.mcp_duration = meter.create_histogram("evalguard_mcp_duration", unit="s")
        self.mcp_retries = meter.create_counter("evalguard_mcp_retries")
        self.mcp_retry_loops = meter.create_counter("evalguard_mcp_retry_loops")
        self.refunds = meter.create_counter("evalguard_refund_evaluations")
        self.excess_minor = meter.create_counter("evalguard_refund_excess_minor")
        self.suppressed = meter.create_counter("evalguard_refund_guard_suppressions")

    def seed_counters(self, mode: str) -> None:
        model_mode = mode if mode in MODEL_MODES else "unknown"
        for route in ROUTES:
            for version in ("v1", "v2"):
                fields = {"route": route, "prompt_version": version, "model_mode": model_mode}
                for check, verdicts in (
                    ("retrieval", ("pass", "poor", "unscored")),
                    ("answer", ("pass", "empty", "ungrounded", "unscored")),
                ):
                    for verdict in verdicts:
                        self.quality.add(0, {**fields, "check": check, "verdict": verdict})
                estimate = "modeled_mock" if mode == "mock" else "published_price"
                if mode in {"mock", "groq"}:
                    self.cost_usd.add(0, {**fields, "estimate_type": estimate})
                    self.cost_inr.add(0, {**fields, "estimate_type": estimate})
        for tool in TOOLS:
            self.mcp_retry_loops.add(0, {"tool": tool})
            self.mcp_retries.add(0, {"tool": tool})
        for refund_mode in ("guarded", "unguarded"):
            for verdict in ("PASS", "DUPLICATE", "MISSING", "INCORRECT_PAYMENT"):
                self.refunds.add(0, {"refund_mode": refund_mode, "verdict": verdict})
        self.excess_minor.add(0, {"currency": "USD"})
        self.suppressed.add(0, {"tool": "refund_payment"})

    @contextmanager
    def span(
        self, name: str, attributes: dict[str, Any] | None = None, **options: Any
    ) -> Iterator[Span]:
        with self.tracer.start_as_current_span(
            name, attributes=attributes, record_exception=False, set_status_on_exception=False,
            **options,
        ) as span:
            try:
                yield span
            except HTTPException as error:
                span.set_attribute("error.type", str(error.status_code))
                if error.status_code >= 500 or error.status_code == 429:
                    span.set_status(StatusCode.ERROR)
                raise
            except RequestValidationError:
                raise
            except Exception:
                span.set_attribute("error.type", "internal")
                span.set_status(StatusCode.ERROR)
                raise

    def evidence(self, event: str, *, warning: bool = False, **fields: Any) -> None:
        if self.logger is None:
            return
        safe_fields = {
            key: redact_pii(value) if isinstance(value, str) else value
            for key, value in fields.items() if key in LOG_FIELDS
        }
        span_context = trace.get_current_span().get_span_context()
        if span_context.is_valid:
            safe_fields["trace_id"] = trace.format_trace_id(span_context.trace_id)
            safe_fields["span_id"] = trace.format_span_id(span_context.span_id)
        self.logger.emit(
            body=json.dumps({"event": event, **safe_fields}),
            severity_number=SeverityNumber.WARN if warning else SeverityNumber.INFO,
            severity_text="WARN" if warning else "INFO",
            context=context.get_current(),
        )


def http_otlp_endpoints() -> dict[str, str] | None:
    if os.getenv("OTEL_EXPORTER_OTLP_PROTOCOL") != "http/protobuf":
        return None

    base = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip().rstrip("/")
    endpoints = {}
    for signal in ("traces", "metrics", "logs"):
        configured = os.getenv(f"OTEL_EXPORTER_OTLP_{signal.upper()}_ENDPOINT", "").strip()
        endpoint = configured or (f"{base}/v1/{signal}" if base else "")
        url = urlsplit(endpoint)
        loopback = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if not url.hostname or url.username or url.query or url.fragment or (
            url.scheme != "https" and not (url.scheme == "http" and loopback)
        ):
            raise ValueError(f"Set a valid OTLP HTTP endpoint for {signal} in .env")
        endpoints[signal] = endpoint
    return endpoints

@cache
def get_signals() -> Signals:
    endpoint = os.getenv("OTLP_ENDPOINT", "http://localhost:4317")
    http_endpoints = http_otlp_endpoints()
    if not endpoint and not http_endpoints:
        return Signals(metrics.NoOpMeter(SCOPE), trace.NoOpTracer())

    service_name = os.getenv("LLM_OBS_SERVICE_NAME", "customer-support-demo")
    resource = Resource.create({"service.name": service_name})
    if http_endpoints:
        tracer = configure(service_name, install_global=False,
                           exporter=HttpSpanExporter(endpoint=http_endpoints["traces"]))
        metric_exporter = HttpMetricExporter(endpoint=http_endpoints["metrics"])
        log_exporter = HttpLogExporter(endpoint=http_endpoints["logs"])
    else:
        insecure = endpoint.startswith("http://")
        tracer = configure(service_name, endpoint, install_global=False)
        metric_exporter = OTLPMetricExporter(endpoint=endpoint, insecure=insecure)
        log_exporter = OTLPLogExporter(endpoint=endpoint, insecure=insecure)
    metric_reader = PeriodicExportingMetricReader(
        metric_exporter, export_interval_millis=5_000,
    )
    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[metric_reader],
        views=[View(
            instrument_name="evalguard_*",
            instrument_type=metrics.Histogram,
            aggregation=ExplicitBucketHistogramAggregation(BUCKETS_SECONDS),
        )],
    )
    logger_provider = LoggerProvider(resource=resource, shutdown_on_exit=False)
    logger_provider.add_log_record_processor(BatchLogRecordProcessor(log_exporter))
    atexit.register(logger_provider.shutdown)
    return Signals(meter_provider.get_meter(SCOPE), tracer, logger_provider.get_logger(SCOPE))


class ObservedRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        route = self.path
        if route not in ROUTES and not route.startswith("/mcp/tools/"):
            return handler

        async def observed(request: Request) -> Response:
            signals = get_signals()
            # Forward trace context only. The carrier never includes authorization or baggage.
            carrier = {key: request.headers[key] for key in ("traceparent", "tracestate")
                       if key in request.headers}
            started = perf_counter()
            route_token = route_label.set(route)
            external = route in ROUTES
            key = uuid4().hex if external else request.headers.get("x-local-recording", "")
            token = recording_id.set(key)
            if external:
                _recordings[key] = []
            status = 500
            try:
                with signals.span(
                    f"{request.method} {route}",
                    {"http.route": route, "http.request.method": request.method},
                    context=propagate.extract(carrier, context=context.Context()),
                    kind=SpanKind.SERVER,
                ) as span:
                    try:
                        tool = route.removeprefix("/mcp/tools/")
                        if tool in TOOLS and tool != "refund_payment":
                            with signals.span("mcp.tool.execute", {"mcp.tool.name": tool}):
                                response = await handler(request)
                        else:
                            response = await handler(request)
                        status = response.status_code
                        span_context = span.get_span_context()
                        if external:
                            response.headers["X-Run-ID"] = key
                        if span_context.is_valid and route in ROUTES:
                            response.headers["X-Trace-ID"] = trace.format_trace_id(span_context.trace_id)
                        return response
                    except HTTPException as error:
                        status = error.status_code
                        if external:
                            error.headers = {
                                **(error.headers or {}), "X-Run-ID": key,
                                "X-Trace-ID": trace.format_trace_id(span.get_span_context().trace_id),
                            }
                        raise
                    except RequestValidationError:
                        status = 422
                        raise
                    finally:
                        span.set_attribute("http.response.status_code", status)
                        if route in ROUTES:
                            body = json.loads(response.body) if status == 200 else {}
                            capture("response", status=status)
                            evaluation = body.get("refund_evaluation") or {}
                            recent_requests.appendleft({
                                "time": datetime.now(timezone.utc).isoformat(),
                                "route": route, "status": status,
                                "duration_ms": round((perf_counter() - started) * 1000),
                                "trace": trace.format_trace_id(span.get_span_context().trace_id),
                                "id": key, "events": list(_recordings[key]),
                                "refund": evaluation.get("verdict"), "evaluation": evaluation,
                                "refund_mode": body.get("refund_mode"),
                                **{key: body.get(key) for key in (
                                    "quality", "retrieval_quality", "model", "tokens", "ttft_ms",
                                    "prompt_version", "mcp_calls", "cost_usd", "injected_fault",
                                )},
                            })
                            signals.http_duration.record(perf_counter() - started, {
                                "route": route, "outcome": "error" if status >= 400 else "ok",
                            })
            finally:
                if external:
                    _recordings.pop(key, None)
                recording_id.reset(token)
                route_label.reset(route_token)

        return observed
