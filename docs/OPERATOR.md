# EvalGuard on a second laptop

Use Docker Compose v2 with Linux containers. Allow 4 GB of free memory and internet access for the initial build. The app uses one Uvicorn worker for cross-request recording. Keep all ports on loopback.

1. Extract the source archive. Copy `.env.example` to `.env` if you do not already have one.
2. Set `LLM_MODE=groq` and paste your own key into `GROQ_API_KEY`. Keep the model as `openai/gpt-oss-20b`. Choose a private `GRAFANA_ADMIN_PASSWORD` before first launch. Use synthetic questions only. Groq processes redacted prompts in the cloud.
3. From the extracted directory run `docker compose up -d --build`. Wait for [Grafana health](http://localhost:3000/api/health) and [API health](http://localhost:8000/health). Allow another 15 seconds for baseline metric samples. Sign in to [Grafana](http://localhost:3000/d/evalguard) using the admin credentials in your local file.
4. Open [EvalGuard](http://localhost:8000). The header identifies the configured provider. Run an inference to check actual availability. Provider failures stay visible. The app never silently switches to mock.
5. Stop with `docker compose down`. The named refund volume survives. Request history resets on API restart. Treat the bundled monitoring container as ephemeral.

## Two-minute walkthrough

| Time | Action | Evidence |
| --- | --- | --- |
| 0:00–0:20 | Choose **Compare retries**. | Each operation requests one synthetic $137.50 payment. Both HTTP responses can succeed. |
| 0:20–0:50 | Choose **Inspect DUPLICATE**. | At the injected 504 one payment already exists. Advance through retry and compare the command keys and second receipt. The same operation now has $275 committed. |
| 0:50–1:15 | Return to **Refund verification** and inspect PASS. | A stable key returns the original receipt. Two attempts, one payment. Clear comparison only resets the view. |
| 1:15–1:40 | Open **Investigation**, select a recording, and click **Query Grafana MCP**. | The local recording is immediate. Allow 20–30 seconds for export. Inspect the actual Tempo and Loki results and five-minute Prometheus totals. The aggregate includes earlier runs. |
| 1:40–2:00 | Open **Inference**. Compare a reference question under v1 and v2. Select poor retrieval. | Show the retrieved source IDs, expected facts, answer and time to first token. ASK bypasses retrieval. Arbitrary text never authorizes a payment. |

## Operational checks

- **Refund verification** measures the selected completed operations. The four header statistics use up to 100 local requests. Grafana's first five stats use counters since startup. Time-series windows are independent. These scopes can differ.
- The official `mcp-grafana` executable runs over stdio inside the API container with write tools disabled. The browser can only request fixed queries for existing recordings. The local HTTP refund tool uses a separate protocol. MCP configuration alone does not prove data ingestion.
- A normal refund is one tool attempt. The replay only reads captured events. A replay cannot write additional payments. Ledger verification checks amount, currency, missing rows and duplicates. Advanced cases beyond the three refund controls are covered in tests.
- To exercise alerts, compare retries, run two poor retrieval requests, run one MCP loop, and run three matched v1/v2 comparisons with v2 regression. The selected faults deliberately modify application behavior. Rates use rolling windows, so wait at least five quiet minutes to check recovery. Open Grafana Alerting and the evidence panel. Routine traces are sampled and can be missing.
- If Grafana is unavailable, inspect the local recording and durable ledger. Check `docker compose logs --tail 100 otel-lgtm` for provisioning or collector errors. If Groq is unavailable, explicitly set `LLM_MODE=mock` and run `docker compose up -d --force-recreate demo-app`. Only inference and its usage are simulated. HTTP calls, SQLite commits and checks still execute.
- Without Docker, install uv, run `uv sync --locked`, then `uv run --env-file .env uvicorn demo.server:app --host 127.0.0.1 --port 8000`. Grafana links require the separate stack. Set `OTLP_ENDPOINT=` for app-only mode without an exporter.
- For regression tests run `uv run pytest -q` with no live provider environment variables exported. Tests use mock inference and temporary ledgers.

This is a local evaluation environment. It does not provide multi-tenant authorization or external payment processing. Keep secrets in the ignored local file. Do not expose the stack to a public network.
