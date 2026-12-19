"""Prepare or import the EvalGuard dashboards using real Grafana data sources."""

import argparse
import json
import os
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

import httpx

SOURCE_TYPES = ("prometheus", "loki", "tempo")
JUDGE_UID = "evalguard-judges"


def find_sources(sources: list[dict], required: tuple[str, ...]) -> dict[str, str]:
    selected = {}
    for kind in required:
        key = f"EVALGUARD_{kind.upper()}_UID"
        uid = os.getenv(key)
        matches = [source for source in sources if source.get("type") == kind and source.get("uid")]
        if uid:
            matches = [source for source in matches if source["uid"] == uid]
        elif len(matches) > 1:
            matches = [source for source in matches if source.get("isDefault")]
        if len(matches) != 1:
            raise ValueError(f"Set {key} to the UID of the {kind} data source in this stack")
        selected[kind] = matches[0]["uid"]
    return selected


def rebind_sources(node, sources: dict[str, str]) -> None:
    if isinstance(node, dict):
        datasource = node.get("datasource")
        if isinstance(datasource, dict) and datasource.get("type") in sources:
            datasource["uid"] = sources[datasource["type"]]
        for value in node.values():
            rebind_sources(value, sources)
    elif isinstance(node, list):
        for item in node:
            rebind_sources(item, sources)


def make_portable(dashboard: dict, kinds: tuple[str, ...]) -> None:
    names = {kind: f"DS_{kind.upper()}" for kind in kinds}
    rebind_sources(dashboard, {kind: "${" + name + "}" for kind, name in names.items()})
    dashboard["__inputs"] = [
        {"name": name, "label": kind.title(), "type": "datasource", "pluginId": kind,
         "pluginName": kind.title(), "description": f"Select the Grafana Cloud {kind} data source"}
        for kind, name in names.items()
    ]


def judging_dashboard(template: dict) -> dict:
    """Keep fixed, aggregate queries compatible with externally shared dashboards."""
    panels = {panel["id"]: deepcopy(panel) for panel in template["panels"]}
    requests = "evalguard_http_duration_seconds_count"
    outcomes = "evalguard_refund_evaluations_total"
    summaries = (
        (200, "HTTP success", (
            f'(sum(increase({requests}{{route="/agent",outcome="ok"}}[7d])) or vector(0)) / '
            f'(sum(increase({requests}{{route="/agent"}}[7d])) > 0)'
        )),
        (201, "Verified refunds", (
            f'sum(increase({outcomes}{{verdict="PASS"}}[7d])) / '
            f'(sum(increase({outcomes}[7d])) > 0)'
        )),
        (203, "Excess paid", 'sum(increase(evalguard_refund_excess_minor_total{currency="USD"}[7d])) / 100'),
        (204, "Duplicates prevented", 'sum(increase(evalguard_refund_guard_suppressions_total[7d]))'),
    )
    intro = {
        "id": 190, "type": "text", "title": "Refund integrity investigation",
        "gridPos": {"x": 0, "y": 0, "w": 24, "h": 4},
        "options": {"mode": "markdown", "content": (
            "**A committed refund timed out before the agent received its receipt.** "
            "Compare request success with the SQLite outcome check. "
            "A stable retry key returns the original receipt.\n\n"
            "**Live telemetry** ? The four summary cards cover seven days. "
            "Charts follow the dashboard time range."
        )},
    }
    layout = [intro]
    for position, (panel_id, title, query) in enumerate(summaries):
        panel = panels[panel_id]
        panel["title"] = title
        panel["description"] = "Observed synthetic activity over the past seven days."
        panel["gridPos"] = {"x": 6 * position, "y": 4, "w": 6, "h": 5}
        panel["targets"][0].update(expr=query, instant=True, range=False)
        panel["options"].update(colorMode="value", graphMode="none", textMode="value",
                                justifyMode="center", text={"valueSize": 60})
        if panel_id in {200, 201}:
            panel["fieldConfig"]["defaults"].update(unit="percentunit", decimals=0)
        layout.append(panel)

    chart_groups = (
        ("Refund outcomes", (1, 2), ("Ledger verdicts by policy", "Duplicates and prevented repeats")),
        ("Cost and quality", (3, 10), ("Excess refund spend", "Answer checks by prompt version")),
        ("Request performance", (5, 8), ("End-to-end response latency", "Estimated inference cost")),
    )
    cursor = 9
    for index, (title, ids, titles) in enumerate(chart_groups):
        layout.append({
            "id": 210 + index, "type": "row", "title": title, "collapsed": False,
            "gridPos": {"x": 0, "y": cursor, "w": 24, "h": 1}, "panels": [],
        })
        for column, (panel_id, panel_title) in enumerate(zip(ids, titles)):
            panel = panels[panel_id]
            panel["title"] = panel_title
            panel["gridPos"] = {"x": column * 12, "y": cursor + 1, "w": 12, "h": 8}
            for target in panel["targets"]:
                target.pop("exemplar", None)
            layout.append(panel)
        cursor += 9
    return {
        "uid": JUDGE_UID, "title": "EvalGuard | Refund Integrity", "schemaVersion": template["schemaVersion"],
        "tags": ["evalguard", "hackathon"], "timezone": "browser", "time": {"from": "now-1h", "to": "now"},
        "refresh": "30s", "panels": layout,
    }


def cloud_client(token: str | None) -> httpx.Client:
    base = os.getenv("GRAFANA_URL", "").strip().rstrip("/")
    target = urlsplit(base)
    if not token or target.scheme != "https" or not target.hostname or target.username or target.query or target.fragment:
        raise ValueError("Set the HTTPS GRAFANA_URL and GRAFANA_DASHBOARD_TOKEN in .env")
    return httpx.Client(base_url=base, headers={"Authorization": f"Bearer {token}"}, timeout=20)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("dashboards/json/evalguard.json"))
    parser.add_argument("--judge", action="store_true", help="Use the metrics-only judging dashboard")
    parser.add_argument("--upload", action="store_true", help="Import the dashboard privately into Grafana Cloud")
    parser.add_argument("--output", type=Path, help="Write a dashboard JSON file")
    args = parser.parse_args()
    if not args.output and not args.upload:
        parser.error("Specify --output or --upload")
    template = json.loads(args.source.read_text(encoding="utf-8"))
    dashboard = judging_dashboard(template) if args.judge else template
    kinds = ("prometheus",) if args.judge else SOURCE_TYPES
    if args.upload:
        try:
            with cloud_client(os.getenv("GRAFANA_DASHBOARD_TOKEN")) as client:
                response = client.get("/api/datasources")
                response.raise_for_status()
                sources = find_sources(response.json(), kinds)
                rebind_sources(dashboard, sources)
                response = client.post("/api/dashboards/db", json={
                    "dashboard": dashboard, "overwrite": True, "message": "Provision EvalGuard dashboard",
                })
                response.raise_for_status()
                uid = response.json()["uid"]
                verified = client.get(f"/api/dashboards/uid/{uid}")
                verified.raise_for_status()
                print(f"Grafana dashboard: {str(client.base_url).rstrip('/')}/d/{uid}")
        except (httpx.HTTPError, ValueError) as error:
            parser.error(str(error))
    if args.output:
        if not args.upload:
            make_portable(dashboard, kinds)
        args.output.write_text(json.dumps(dashboard, indent=2) + "\n", encoding="utf-8")
        print(f"Dashboard JSON: {args.output}")


if __name__ == "__main__":
    main()
