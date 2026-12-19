# Neuralogs judging submission

| Form field | Prepared response |
| --- | --- |
| Team name | Neuralogs |
| Team lead | Sumeet Gupta |
| Team lead email | Confirm the submission address before entering it. |
| Track | Observability for AI: Monitoring an LLM App |
| Project repository | https://github.com/Sumeetbeginner/neuralog-evalguard |
| Grafana link | Use the published `EvalGuard \| Refund Integrity` dashboard and verify it in a signed-out browser. |
| Screenshot | Capture one PNG under 10 MB from the live metrics dashboard after generating evidence. |
| Technology | Grafana, Prometheus, Loki, Tempo, OpenTelemetry, Docker, AI/LLM Tools. In **Other** enter FastAPI, Groq Cloud, SQLite, and Grafana MCP where verified. |

## Solution description

EvalGuard verifies whether an AI support agent actually completed a refund. In a synthetic $137.50 scenario, an HTTP tool commits the payment and then times out. An unguarded retry writes a second payment, even though the final API response is HTTP 200. A guarded retry reuses its idempotency key and returns the original receipt. EvalGuard independently checks committed SQLite rows and correlates the outcome with OpenTelemetry traces, metrics, logs, and live investigation through Grafana MCP when connected.

## Findings to enter after verification

- In the unguarded case, the API returned HTTP 200 and two payments were committed for one operation. The excess payment was $137.50.
- In the guarded case, the API returned HTTP 200 and SQLite held one payment. The retry returned the original receipt.
- Report the dashboard’s actual duplicate count, excess USD and guard suppression count for its displayed time window. Keep the broader dashboard aggregates distinct from a single replay.
- Only add observations for panels that have received real telemetry. Use the Grafana Cloud share link rather than `localhost` in the form.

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

The owner should confirm the form consent and submit only after the repository, external dashboard and screenshot have been checked.
