# Neuralogs hackathon submission

| Field | Entry |
| --- | --- |
| Team | Neuralogs |
| Project | EvalGuard |
| Track | Track 4, Observability for AI: Monitoring an LLM-Powered Application |
| Repository | https://github.com/harsh-workss/llm-observability-starter |
| Team lead | Sumeet Gupta |
| Official requirements | [Problem statement](../PROBLEM_STATEMENT.md) |
| Technology | FastAPI, Groq Cloud, SQLite, OpenTelemetry, Grafana, Prometheus, Loki, Tempo, Grafana MCP, Docker Compose |
| Grafana evidence | Import the [recorded dashboard](../dashboards/cloud/recorded.json) for a fixed view, or the [live template](../dashboards/cloud/live.json) for a stack receiving telemetry. |
| Screenshot | [Actual Grafana dashboard render](assets/evalguard-grafana.png) (PNG, under 10 MB). |
| Form items to confirm | Team lead contact email, public Grafana URL, and final consent. |

## Problem and solution

A customer-support agent can report success after a refund retry even if the customer was paid twice. A timeout can happen after the payment has committed, so the caller cannot infer whether it is safe to issue a new command. In EvalGuard, the unguarded path retries with a new key. The guarded path reuses its original idempotency key and retrieves the first receipt. An independent evaluator reconciles the intended operation against committed SQLite rows and attaches the verdict to its trace.

The support workflows also record retrieval and response quality, prompt version, token use, estimated cost, and time to first token. OpenTelemetry carries the request across the HTTP tool boundary. Prometheus covers aggregates, Tempo covers execution, and Loki carries structured events. Grafana MCP queries the configured backends during investigation.

## Recorded evidence

| Observed result | Unguarded | Guarded |
| --- | ---: | ---: |
| Outer HTTP status | 200 | 200 |
| Tool attempts | 2 | 2 |
| Committed payments | 2 | 1 |
| Total paid | $275.00 | $137.50 |
| Excess paid | $137.50 | $0.00 |
| Independent verdict | DUPLICATE | PASS |

The [recorded import](../dashboards/cloud/recorded.json) contains two actual local OpenTelemetry traces, ten structured events, and the refund counts from the same run using Groq. Native Grafana stat cards, a stacked refund chart, a verdict table, and two expandable trace waterfalls use recorded data frames. The import uses Grafana's built-in data source for those frames and needs no exporter or Cloud credentials. The refund amounts are synthetic.

## Judge walkthrough

1. Start the stack with `docker compose up -d --build` and open EvalGuard on port 8000. Use the [operator guide](OPERATOR.md) to configure Groq or offline inference.
2. Click **Compare retries**. Both requests finish with HTTP 200. Open **Inspect DUPLICATE** and step through the commit, timeout, retry, and second receipt.
3. Open the guarded recording and confirm that the retry reused the same key and receipt. Compare the two business verdicts.
4. Open Grafana on port 3000. Follow the trace and structured logs for the chosen request. Once the signals arrive, try **Query Grafana MCP** in the Investigation view.
5. For a fixed judging link, import the recorded JSON in Grafana Cloud, publish a snapshot, and check the generated URL in a signed-out browser. For live Cloud charts, configure telemetry export first.

Local Groq inference and the captured refund evidence were verified. Check Compose startup, stored signal correlation, exemplar navigation, alert firing and recovery, and sampler savings on the judging machine. The recorded import and a signed-out snapshot were checked in a local Grafana browser session. A public Cloud snapshot URL still needs publishing.

## Prepare Grafana Cloud

In the ignored `.env`, set the Grafana-generated OTLP URL and authorization header. Use `OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf` with either the base `OTEL_EXPORTER_OTLP_ENDPOINT` or all three signal endpoints. Set `GRAFANA_URL` to the HTTPS stack URL and `GRAFANA_DASHBOARD_TOKEN` to a short-lived Editor service-account token for private import. Keep these credentials separate from Groq. [Grafana Cloud OTLP setup](https://grafana.com/docs/grafana-cloud/send-data/otlp/send-data-otlp/)

```powershell
uv sync --locked
uv run --env-file .env python -m uvicorn demo.server:app --host 127.0.0.1 --port 8000
```

In another terminal, import the two private dashboards once the stack and credentials are ready.

```powershell
uv run --env-file .env python -m demo.grafana_cloud --upload
uv run --env-file .env python -m demo.grafana_cloud --judge --upload
```

For manual import, replace `--upload` with `--output evalguard-judges.json --judge` for the judging view. Select your stack’s Prometheus data source when Grafana asks. Use the judging view’s external sharing control after the metrics populate. Verify the link in a signed-out browser, then take the screenshot. The full private dashboard contains operational logs and trace links. [Grafana dashboard sharing](https://grafana.com/docs/grafana-cloud/learn-and-build/visualizations/dashboards/share-dashboards-panels/shared-dashboards/)
