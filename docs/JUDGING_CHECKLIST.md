# Track 4 acceptance checklist

The [official problem statement](../PROBLEM_STATEMENT.md) is the acceptance baseline. `NOT RUN` means no runtime evidence has been recorded.

| Requirement | Verification | Status |
| --- | --- | --- |
| Modify the official starter and preserve attribution | Compare the working tree against `6ecaee2`, inspect `LICENSE` and `ACKNOWLEDGMENTS.md`, and run the starter's tests | PASS for provenance |
| Trace retrieval, prompt, GenAI inference, and real HTTP MCP across `/rag` and `/agent` | `uv run pytest demo/tests/test_live_flow.py` verifies W3C client/server parentage. Inspect the same waterfall in Tempo. | PASS local HTTP, NOT RUN in Tempo |
| Redact synthetic email, phone, and PAN before export | In-memory OTel export assertions in `test_live_flow.py`. Search Loki, Tempo, and Prometheus for the same fixtures. | PASS pre-export assertions, NOT RUN backend queries |
| Export bounded RED, TTFT, p95/p99, token counts, USD/INR and v1/v2 comparisons | Query Prometheus metrics, audit labels, and open a real exemplar in Tempo | Implemented, NOT RUN end to end |
| Keep error, slow, high-cost and low-quality traces while sampling routine traces | Compare ingress/egress spans and bytes and look up traced scenarios | NOT RUN |
| Detect silent HTTP 200, poor retrieval, MCP retry loop, and v2 cost/quality regressions | Trigger each scenario, observe Grafana Unified Alerting and follow links to evidence | NOT RUN |
| Detect committed duplicate refund and verify guarded replay | Real HTTP integration and repeatable console controls. Assert HTTP 200 with two ledger entries, then one entry and receipt reuse for guarded replay. | PASS local HTTP |
| Native dashboards, SLOs, and official Grafana MCP triage | Open dashboard and run live Prometheus, Loki, and Tempo MCP queries | NOT RUN |
| Submission pointer and judge access | Confirm the team fork, approved visibility, and tested commit | NOT RUN |
