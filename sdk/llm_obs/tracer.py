
"""OTel TracerProvider setup for LLM observability."""

from __future__ import annotations

import atexit

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter


def _shutdown_provider(provider: TracerProvider) -> None:
    """Flush pending spans and shut down the provider on process exit."""
    try:
        provider.force_flush()
    finally:
        provider.shutdown()


def configure(
    service_name: str = "llm-app",
    otlp_endpoint: str = "http://localhost:4317",
    *,
    install_global: bool = True,
    exporter: SpanExporter | None = None,
) -> trace.Tracer:
    """Set up a TracerProvider with a batching OTLP exporter and return a Tracer.

    Call once at application startup before creating any callback handlers.
    Export is async/batched — the instrumented app's request path is never blocked.
    """
    resource = Resource.create({SERVICE_NAME: service_name})
    provider = TracerProvider(resource=resource)

    if exporter is None:
        exporter = OTLPSpanExporter(endpoint=otlp_endpoint, insecure=otlp_endpoint.startswith("http://"))
    provider.add_span_processor(BatchSpanProcessor(exporter))

    if install_global:
        trace.set_tracer_provider(provider)
    atexit.register(_shutdown_provider, provider)

    return provider.get_tracer(
        "llm_obs",
        schema_url="https://opentelemetry.io/schemas/1.24.0",
    )
