"""Fixed read-only incident queries through the official Grafana MCP server."""

import asyncio
import json
import os
import shutil
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException


def configured() -> bool:
    return bool(os.getenv("GRAFANA_URL") and shutil.which("mcp-grafana"))


async def investigate(trace_id: str, timestamp: str) -> dict:
    if not configured():
        raise HTTPException(503, "Grafana MCP is not configured on this server")
    env = {k: v for k, v in os.environ.items() if k in {
        "PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE",
        "GRAFANA_URL", "GRAFANA_USERNAME", "GRAFANA_PASSWORD", "GRAFANA_SERVICE_ACCOUNT_TOKEN",
    }}
    process = await asyncio.create_subprocess_exec(
        "mcp-grafana", "--transport=stdio", "--disable-write",
        "--enabled-tools=tempo,loki,prometheus",
        env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, limit=4 * 1024 * 1024,
    )

    async def rpc(method, params, index=None):
        packet = {"jsonrpc": "2.0", "method": method, "params": params}
        if index is not None:
            packet["id"] = index
        process.stdin.write(json.dumps(packet).encode() + b"\n")
        await process.stdin.drain()
        if index is None:
            return
        while line := await process.stdout.readline():
            response = json.loads(line)
            if response.get("id") == index:
                return response.get("result", {"isError": True})
        raise RuntimeError("MCP exited")

    start = datetime.fromisoformat(timestamp) - timedelta(minutes=2)
    end = min(start + timedelta(minutes=4), datetime.now(timezone.utc))
    queries = {
        "get_tempo_trace": {"datasourceUid": "tempo", "trace_id": trace_id},
        "query_loki_logs": {
            "datasourceUid": "loki",
            "logql": '{service_name="customer-support-demo"} |= "' + trace_id + '"',
            "startRfc3339": start.isoformat(), "endRfc3339": end.isoformat(), "limit": 30,
        },
        "query_prometheus": {
            "datasourceUid": "prometheus", "queryType": "instant", "startTime": end.isoformat(),
            "expr": "sum by (verdict) (increase(evalguard_refund_evaluations_total[5m]))",
        },
    }
    try:
        async with asyncio.timeout(30):
            await rpc("initialize", {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "evalguard", "version": "1.0"},
            }, 1)
            await rpc("notifications/initialized", {})
            output = {}
            for index, (name, args) in enumerate(queries.items(), 2):
                result = await rpc("tools/call", {"name": name, "arguments": args}, index)
                output[name] = "Query failed" if result.get("isError") else "\n".join(
                    part.get("text", "") for part in result.get("content", [])
                )[:32000] or "No results"
            return output
    except (OSError, TimeoutError, RuntimeError, ValueError):
        raise HTTPException(502, "Grafana MCP unavailable. Check Grafana and retry.") from None
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()
