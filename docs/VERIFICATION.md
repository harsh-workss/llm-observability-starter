# Verification

19 December 2026, Windows, CPython 3.13.16, OpenTelemetry Python 1.46.1, Docker Compose 5.8.1.

The final local suite passed all 62 tests. Pytest reported the existing Starlette TestClient deprecation warning. The local OTLP exporter could not connect to port 4317 because the Collector was offline during the run.

| Check | Observed result |
| --- | --- |
| Refund ledger before observability work | 56 tests passed, including durable reopen, concurrent same-key writes, conflict handling, missing and mismatched payments, and timeout after commit. |
| Groq integration | Mock HTTP tests check streaming content, TTFT, provider token usage, PII redaction in the outbound prompt, sanitized errors, and truncated streams. Credentialed Groq was unavailable because no key was configured. |
| Real local HTTP application | The in-memory exporter integration test verified an HTTP 200 `DUPLICATE` with two writes and a guarded HTTP 200 `PASS` with one write and receipt reuse. It confirmed both real MCP HTTP server spans had the corresponding client span as their remote parent, the tool emitted HTTP 504 after commit, and verdict logs shared the real trace ID. |
| PII | Integration tests asserted the synthetic question, email, phone, and PAN were absent from captured OpenTelemetry spans, logs, and metrics. Backend storage queries in Tempo and Loki are pending. |
| RAG | Actual local HTTP tests verified a healthy answer, independent rejection of irrelevant retrieval, and a controlled v2 quality and token regression. |
| Console | FastAPI served its root HTML at HTTP 200. JavaScript syntax passed `node --check demo/demo/console/app.js`. Full browser interaction is pending. |
| Compose | `docker compose config --quiet` passed. The official LGTM image downloaded as `grafana/otel-lgtm@sha256:9fe7517699e00adb1573b52f5c6217813b1360090629e1f115e2d9f5721a53a2`. The full build failed with `lookup ghcr.io: no such host` for the starter's `ghcr.io/astral-sh/uv:python3.11-bookworm-slim` base image. Runtime Grafana, exemplars, alerts, sampling savings, and official Grafana MCP remain pending. |

The direct HTTP application and the OpenTelemetry in-memory checks can run without the Docker stack. Shut down the preview process or leave it on port 8001 when starting the full Compose app on port 8000.

The preview also returned HTTP 200 for both modes. It reported `DUPLICATE` with two payments and trace ID `9ce92ad198590d2532c1eb2360ebc40b`, and `PASS` with one payment, receipt reuse, and trace ID `8603fc230456b7bc61b5aafdfbef930f`. These IDs came from live HTTP responses while Tempo was offline.
