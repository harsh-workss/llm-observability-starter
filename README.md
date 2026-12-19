# EvalGuard

A refund tool can commit a payment, time out, and commit a second payment on retry. EvalGuard compares the intended refund to SQLite receipts independently of the HTTP response and model text.

## Neuralogs hackathon submission

- [Official Track 4 problem statement](PROBLEM_STATEMENT.md)
- [Submission details, results, and judge walkthrough](docs/SUBMISSION.md)
- [Working demo video (1 min 59 sec)](docs/assets/evalguard-demo.mp4)
- [Recorded Grafana dashboard for offline review](dashboards/cloud/recorded.json)
- [Live Grafana Cloud dashboard template](dashboards/cloud/live.json)

In a captured Groq Cloud run, both refund requests returned HTTP 200. The unguarded retry issued two payments totaling $275.00. The guarded retry reused its receipt and paid only the intended $137.50. The recorded Grafana dashboard includes the two traces and the correlated events.

## Start here

Copy `.env.example` to `.env`. For Groq Cloud set `LLM_MODE=groq` and `GROQ_API_KEY` in that local file. Mock mode supports offline inference after the initial build.

```sh
docker compose up -d --build
```

Open [Refund verification](http://localhost:8000/) and choose **Compare retries**. Select **Inspect DUPLICATE** to replay the recorded commit, timeout and retry. Open [Grafana](http://localhost:3000/d/evalguard) for service metrics, logs and alerts.

Read the [second laptop setup and two-minute walkthrough](docs/OPERATOR.md) for prerequisites, scopes, testing and fallback commands. See [handoff](HANDOFF.md) for verification limits.

## Original starter reference

The following upstream documentation describes the starter. Use the operator guide above for EvalGuard.

A lightweight, self-hosted observability starter kit for LLM applications. Monitor traces, model usage, latency, errors, and AI workflows locally using OpenTelemetry and Grafana.

The project helps developers understand what happens inside their AI applications, troubleshoot issues, and explore LLM observability without depending on external monitoring platforms.

## The Problem

Teams building AI applications often lack visibility into their systems:

- **Limited visibility:** It is difficult to understand what happens inside LLM calls, chains, and tool executions.
- **Debugging challenges:** Slow responses, failed requests, and unexpected model behavior are difficult to investigate.
- **Usage and cost tracking:** Developers need visibility into token usage and estimated model costs.
- **Lack of centralized monitoring:** Teams need a shared place to inspect traces, metrics, and logs.
- **Vendor dependency:** Teams may prefer to keep their observability data within their own infrastructure.

## Architecture

The starter kit uses OpenTelemetry and the lightweight `grafana/otel-lgtm` stack.

```mermaid
flowchart LR
    A["FastAPI Support AI<br/>/ask · /rag · /agent · MCP"] --> B["OpenTelemetry + llm_obs SDK"]
    B --> C["OTLP<br/>4317 / 4318"]
    C --> D["Grafana OTel LGTM"]
    D --> E["Grafana<br/>Dashboards and Exploration"]
    F["Developers"] --> E
```

The `grafana/otel-lgtm` container provides a local observability stack with Grafana, Tempo, Loki, Prometheus, and an OpenTelemetry Collector.

## Quick Start

### Prerequisites

- Docker Desktop
- Python 3.11+
- Git

### 1. Clone the repository

```bash
git clone https://github.com/grafanamumbai/llm-observability-starter.git
cd llm-observability-starter
```

### 2. Configure environment variables (optional)

`LLM_MODE=mock` is enabled by default so no OpenAI API key is required. Optionally copy `.env.example`:

```bash
cp .env.example .env
```

For live inference, set `LLM_MODE=groq` and `GROQ_API_KEY` in the ignored `.env` file or your shell. `GROQ_MODEL` defaults to `openai/gpt-oss-20b`. Groq streams the answer internally so the API can report the time to the first visible chunk and provider token usage when available. Use mock mode for the reproducible synthetic refund scenario. [Groq text generation](https://console.groq.com/docs/text-chat)

### 3. Start the stack

```bash
docker compose up --build -d
```

*(If local Docker hits a TLS proxy during build, run `DOCKER_BUILDKIT=0 docker compose build`.)*

This starts the lightweight `grafana/otel-lgtm` stack and the offline `demo-app` (`http://localhost:8000`).

### 4. Generate traffic & explore Grafana

```bash
uv run python demo/demo/traffic.py --requests 100 --interval 0.2
```

Open Grafana at **http://localhost:3000** (`admin` / `admin`) or Swagger API docs at **http://localhost:8000/docs**. For a detailed walkthrough, see [docs/demo-guide.md](docs/demo-guide.md).

## Instrumentation

The SDK provides a callback handler for instrumenting LangChain applications.

Example:

```python
from llm_obs import configure, LlmObsCallbackHandler

tracer = configure(
    service_name="my-app",
    otlp_endpoint="http://localhost:4317",
)

handler = LlmObsCallbackHandler(
    tracer=tracer,
    route="/chat",
)

answer = chain.invoke(
    {"question": "What is LLM observability?"},
    config={"callbacks": [handler]},
)
```

The handler captures telemetry from supported LLM, chain, and tool execution events.

See [docs/instrumentation.md](docs/instrumentation.md) for setup instructions and examples.

## Grafana MCP Setup

This project supports integration with the Grafana MCP server (`mcp-grafana`) so AI assistants and MCP-compatible clients can interact with Grafana.

Teams are expected to configure `mcp-grafana` to connect to their local Grafana instance:

```text
http://localhost:3000
```

Make sure the Grafana stack is running before configuring the MCP server. Follow the official [Grafana MCP documentation](https://github.com/grafana/mcp-grafana) for installation, authentication, and client configuration.

## Configuration

Environment variables and local configuration are documented in `.env.example`.

The OpenTelemetry endpoints exposed by the local stack are:

| Component        | Endpoint                |
| ---------------- | ----------------------- |
| Grafana          | `http://localhost:3000` |
| OTLP gRPC        | `localhost:4317`        |
| OTLP HTTP        | `http://localhost:4318` |
| Demo application | `http://localhost:8000` |

## Project Structure

```text
llm-observability-starter/
│
├── sdk/
│   ├── llm_obs/
│   │   ├── handler.py
│   │   ├── pricing.py
│   │   ├── tracer.py
│   │   └── attributes.py
│   └── tests/
│
├── demo/
│   └── demo/
│       ├── server.py
│       ├── mcp_tools.py
│       └── traffic.py
│
├── dashboards/
│   └── provisioning/
│
├── docs/
│   ├── demo-guide.md
│   └── instrumentation.md
│
├── docker-compose.yml
├── .env.example
├── PROBLEM_STATEMENT.md
└── README.md
```

## Running Tests

Install the project dependencies:

```bash
uv sync
```

Run the test suite:

```bash
uv run pytest
```

## Problem Statement

For the project's goals, expected functionality, and contribution context, see [PROBLEM_STATEMENT.md](PROBLEM_STATEMENT.md).

## Ground Rules for Participants

- **Work locally or in your own private copy/fork.** Do **not** push finished dashboards, instrumentation solutions, or pull requests back to this starter repository.
- Review [PROBLEM_STATEMENT.md](PROBLEM_STATEMENT.md) for mandatory Track 4 deliverables and judging criteria.

## License

See the repository for license information.
