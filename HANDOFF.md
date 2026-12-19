# EvalGuard handoff

The implementation lives in this repository on `main`. The organizer starter is `6ecaee221d406a9d5da40641a1883b9711fb0d67`. Keep the starter history and commit each major feature locally. Update this file in the same commit when the next step or verification changes.

## Current state

- The starter and official `PROBLEM_STATEMENT.md` are present. The architecture extends `/rag`, `/agent`, and the existing HTTP `/mcp/tools/*` routes.
- `feature/refund-ledger` adds the synthetic SQLite refund tool and evaluator. The local test suite passed 56 tests, including atomic writes, payment mismatch, and receipt reuse after an injected HTTP 504.
- Check [the judging checklist](docs/JUDGING_CHECKLIST.md) for requirements and [verification](docs/VERIFICATION.md) for observed results as they are recorded.
- The separate project remote is configured as `Sumeetbeginner/neuralog-evalguard`. The organizer fork and submission are pending confirmation. Keep publication separate from local commits.

## Resume

1. Run `git status --short --branch` and `git log -6 --oneline` to identify the last completed feature and any in-progress edits.
2. Run `uv sync --locked`, `uv run --no-sync pytest`, and `docker compose config --quiet`.
3. Start the local stack with `docker compose up --build -d`. Use mock mode for reproducible judging traffic.
4. Next, implement route telemetry and independent RAG evaluation, then Grafana provisioning and live verification. Verify the refund pair against a running app.

On this Windows workstation, Docker Desktop requires access to the Docker engine named pipe. If `uv` is missing from PATH, its installed executable was found under `AppData/Roaming/Python/Python313/Scripts`.
