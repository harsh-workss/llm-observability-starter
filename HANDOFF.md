# EvalGuard transfer

Use [the current setup and presentation guide](docs/OPERATOR.md) on the target laptop. The prior notes below describe an earlier snapshot and a different workstation.

- Use [the submission checklist](docs/SUBMISSION.md) for the organizer form and Grafana Cloud setup. The host app can export OTLP/HTTP to Grafana Cloud when the stack’s connection variables are present in the ignored `.env`. The metrics-only judging dashboard can be exported as an importable JSON file or imported privately with a Grafana Editor token.

- This revision adds live Groq refund controls, isolated normal and retry runs, actual HTTP and SQLite event recordings, read-only replay, scoped comparison, a separate ASK path, reference evidence, native Grafana summary panels and official Grafana MCP queries.
- Verified 66 Python tests with external OTLP disabled, Compose configuration parsing, script syntax and a fixture-backed Chrome check of final comparison, replay and responsive navigation. Earlier live Groq checks covered a support question and refund flows before the final replay changes.
- Still verify the image build, provisioning, collector compatibility, exemplars, redaction in stored telemetry, alert firing and recovery, sampling savings and real MCP results together on the target machine. No production readiness or end-to-end stack validation is claimed.
- Run a single API worker. The last 100 event recordings live in memory. Historical SQLite receipts survive application restarts. The frontend uses explicit controls for synthetic refund actions.

## Historical notes

Last updated 19 December 2026. This repository implements Neuralogs' Track 4 customer-support observability project on top of the organizer starter at `6ecaee221d406a9d5da40641a1883b9711fb0d67`.

## Start here

1. Read [verification](docs/VERIFICATION.md), [judging checklist](docs/JUDGING_CHECKLIST.md), and [the official requirements](PROBLEM_STATEMENT.md).
2. Run `git status --short --branch`, `git log -6 --oneline`, and `git remote -v`. The PR branch is `feature/evalguard-release`. Its feature commit `ad9f4de` carries the tested snapshot from `3eb8b26` with project authorship recorded as Sumeet Gupta. The original workbench and refund branches remain available.
3. Run `uv sync --locked`, `uv run --no-sync pytest -q`, and `docker compose config --quiet`. This workstation has `uv.exe` in `C:\Users\sumee\AppData\Roaming\Python\Python313\Scripts`. The sandbox blocks some native Python wheels and the Docker named pipe. Running tests and Docker in the approved host shell worked.
4. For an app-only preview, start the following PowerShell command and open `http://127.0.0.1:8001/`. A preview was running on this port at handoff. Restart it before testing the latest checkout, including the eight bundled fixtures.

   ```powershell
   $env:MCP_BASE_URL = 'http://127.0.0.1:8001'
   uv run --no-sync uvicorn demo.server:app --host 127.0.0.1 --port 8001 --no-access-log
   ```

## Implemented

| Area | Where to work |
| --- | --- |
| Local console | `demo/demo/console/` provides side-by-side replay, a support lab, prompt comparison, ledger history, and Grafana links. FastAPI serves it at `/` with backend routes `/fixtures` and `/refunds`. |
| Application and scenarios | `demo/demo/server.py` keeps `/ask`, `/rag`, `/agent`, and legacy `/admin/chaos`. `scenario` on individual requests isolates demo faults and mock mode requires no API key. |
| Refund correctness | `demo/demo/refunds.py` uses SQLite uniqueness, durable receipts, minor units, and independent evaluation. `/agent` calls `/mcp/tools/refund_payment` over HTTP. The injected deadline is a real HTTP 504 after the ledger write. |
| RAG and dataset | `demo/demo/quality.py` compares independent expectations with retrieved sources and answer facts. `demo/demo/fixtures/support.json` bundles eight locally authored examples, mapped where applicable to Bitext intents. `EVALGUARD_BITEXT_CSV` imports a small sample from a local Bitext CSV. |
| Groq | `demo/demo/groq_inference.py` streams Groq responses and reads provider-reported usage. `LLM_MODE=groq` selects live inference. `GROQ_API_KEY` belongs in the shell or ignored `.env`. No key was configured during this session. |
| Telemetry | `demo/demo/telemetry.py` and `observations.py` emit bounded metrics, GenAI and HTTP spans, and redacted OTLP evidence. The live integration tests use an actual local server and in-memory OpenTelemetry exporters. |
| Grafana | `docker/otel-lgtm/otelcol-config.yaml` contains the tail sampler. `dashboards/provisioning/` contains the datasources, dashboard provider and four Unified Alerting rules. `dashboards/json/evalguard.json` is the native dashboard. |

## Next steps

1. Start only the downloaded LGTM image with `docker compose up -d otel-lgtm`. Keep the host app on port 8001 and its default OTLP address `http://localhost:4317` to test signals without the app image build. The image downloaded successfully, but the combined command failed while resolving `ghcr.io` for the starter Dockerfile base image. If that DNS error persists, switch to an available official Python image and install pinned `uv` in the build, then verify Compose end to end. Python, PyPI, and Docker Hub access should be checked separately.
2. Inspect actual Collector and Grafana startup logs and confirm dashboard and alert provisioning. Run both refunds, a poor retrieval, an empty answer, the loop, and matched v1/v2 requests. Allow a few OTLP exports before the first fault and at least 12 seconds for tail-sampling decisions. Verify Loki-to-Tempo links, Prometheus exemplars, alert firing/recovery, and before/after sampler span and byte counts. Use `docs/JUDGING_CHECKLIST.md` to record each result.
3. Configure and exercise official `mcp-grafana` against the local stack. It is separate from the app's `/mcp/tools/*` endpoints. Complete the deterministic traffic script, learning notes, and judging runbook. Verify browser interactions against the running stack. If the team supplies an authorized Groq key, verify a live sanitized fixture and record usage and timing.
4. The GitHub destination is `Sumeetbeginner/neuralog-evalguard`. The original authors remain on the starter history. Search for the `feature/evalguard-release` pull request and check CI before merging. The team starter fork and submission pointer are pending.

The user requested local commits after each major feature, separate feature branches and PRs, and updated handoff notes. At the handoff, the Groq, telemetry, and console files shared route and config edits, so the current working implementation is captured in one feature snapshot with a separate handoff commit. Temporary tools, SQLite files, and secrets are ignored.
