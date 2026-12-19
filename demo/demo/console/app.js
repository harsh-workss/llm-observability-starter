"use strict";

const byId = (id) => document.getElementById(id);
const refundModes = ["unguarded", "guarded"];
const refundButtons = ["run-both", ...refundModes.map((mode) => `run-${mode}`)];
const baseQuestion = "Can I get a refund for my recent purchase?";
const grafana = new URL(`http://${location.hostname}:3000`);
const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
let appMode;

byId("grafana-nav").href = new URL("/d/evalguard", grafana);

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function request(path, data) {
  const options = { signal: AbortSignal.timeout(40000) };
  if (data) {
    Object.assign(options, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    });
  }
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) {
    const detail = typeof result.detail === "string" ? result.detail : "Request failed";
    throw new Error(`${response.status} · ${detail}`);
  }
  return { result, status: response.status, trace: response.headers.get("X-Trace-ID") };
}

function traceLink(trace) {
  if (!trace || !/^[a-f0-9]{32}$/.test(trace)) return null;
  const link = element("a", "Inspect Tempo trace ↗", "trace-link");
  const url = new URL("/explore", grafana);
  url.searchParams.set("schemaVersion", "1");
  url.searchParams.set("orgId", "1");
  url.searchParams.set("panes", JSON.stringify({
    trace: {
      datasource: "tempo",
      queries: [{ refId: "A", datasource: { type: "tempo", uid: "tempo" }, queryType: "traceql", query: trace }],
      range: { from: "now-1h", to: "now" },
    },
  }));
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener";
  return link;
}

function setRefundButtons(busy) {
  refundButtons.forEach((id) => { byId(id).disabled = busy || appMode !== "mock"; });
}

function renderRefund(mode, { result, status, trace }) {
  const evaluation = result.refund_evaluation;
  const verdict = byId(`${mode}-verdict`);
  verdict.textContent = evaluation.verdict;
  verdict.className = `pill ${evaluation.verdict === "PASS" ? "good" : "bad"}`;

  const totals = element("dl");
  for (const [name, value] of [
    ["HTTP status", status], ["Committed payments", evaluation.payments.length],
    ["Excess paid", usd.format(evaluation.excess_minor / 100)],
  ]) {
    const metric = element("div");
    metric.append(element("dt", name), element("dd", value));
    totals.append(metric);
  }
  const holder = byId(`${mode}-result`);
  holder.replaceChildren(totals, element("p", `${result.mcp_calls} tool attempts · ${
    result.tool_result.receipt_reused ? "Original receipt reused" : "New receipt issued"
  }`));
  const link = traceLink(trace);
  if (link) holder.append(link);
}

async function runRefunds(modes) {
  setRefundButtons(true);
  byId("refund-message").textContent = "Running replay…";
  try {
    for (const mode of modes) {
      const run = await request("/agent", { question: baseQuestion, refund_mode: mode, timeout_after_commit: true });
      renderRefund(mode, run);
    }
    byId("refund-message").textContent = "Replay complete. The committed receipts are in Ledger history.";
  } catch (error) {
    byId("refund-message").textContent = error.message;
  } finally {
    await refreshLedger();
    setRefundButtons(false);
  }
}

async function refreshLedger() {
  const message = byId("ledger-message");
  try {
    const { result: entries } = await request("/refunds?limit=30");
    const rows = entries.map((entry) => {
      const tr = element("tr");
      const operation = element("td");
      const receipts = element("details");
      const summary = element("summary", entry.operation_id.slice(0, 12));
      summary.title = entry.operation_id;
      receipts.append(summary);
      entry.payments.forEach((payment) => receipts.append(element("code", payment.receipt)));
      operation.append(receipts);
      const verdict = element("td");
      verdict.append(element("span", entry.verdict, `pill ${entry.verdict === "PASS" ? "good" : "bad"}`));
      const total = entry.payments.reduce((amount, payment) => amount + payment.amount_minor, 0);
      tr.append(operation, verdict, element("td", entry.payments.length),
        element("td", usd.format(total / 100)), element("td", usd.format(entry.excess_minor / 100)));
      return tr;
    });
    byId("ledger-rows").replaceChildren(...rows);
    message.textContent = entries.length ? "" : "No payments committed yet.";
  } catch (error) {
    message.textContent = `Ledger unavailable · ${error.message}`;
  }
}

function renderAnswer({ result, trace }) {
  const card = element("article");
  card.append(element("h3", `${result.prompt_version} · ${result.model_id || result.model}`));
  card.append(element("p", result.answer || "The model returned an empty answer."));
  const ttft = result.ttft_ms == null ? "unavailable" : `${Math.round(result.ttft_ms)} ms`;
  card.append(element("p", `Answer ${result.quality} · Retrieval ${result.retrieval_quality} · ${result.tokens ?? "Unknown"} tokens · TTFT ${ttft}`));
  if (result.sources?.length) card.append(element("p", `Sources ${result.sources.join(", ")}`));
  if (result.tool_name) card.append(element("p", `Tool ${result.tool_name} · ${result.mcp_calls} attempts`));
  const link = traceLink(trace);
  if (link) card.append(link);
  return card;
}

async function supportQuery(compare) {
  const resultArea = byId("support-result");
  const form = byId("support-form");
  if (!form.reportValidity()) return;
  const question = byId("question").value.trim();
  if (!question) {
    resultArea.replaceChildren(element("p", "Enter a question to run the workflow."));
    return;
  }
  const route = byId("route").value;
  const scenario = byId("fault").value;
  const versions = compare ? ["v1", "v2"] : [byId("version").value];
  byId("send-question").disabled = true;
  byId("compare-prompts").disabled = true;
  resultArea.replaceChildren(element("p", "Running inference…"));
  try {
    const runs = await Promise.all(versions.map((prompt_version) => request(route, {
      question, prompt_version,
      scenario: scenario === "v2_regression" && prompt_version === "v1" && compare ? null : scenario || null,
    })));
    resultArea.replaceChildren(...runs.map(renderAnswer));
  } catch (error) {
    resultArea.replaceChildren(element("p", error.message));
  } finally {
    byId("send-question").disabled = false;
    byId("compare-prompts").disabled = false;
  }
}

async function initialize() {
  setRefundButtons(true);
  try {
    const [{ result: health }, { result: fixtures }] = await Promise.all([request("/health"), request("/fixtures")]);
    appMode = health.llm_mode;
    byId("health-label").textContent = `API ready · ${appMode}`;
    byId("health-dot").classList.add("ready");
    byId("fault").disabled = appMode !== "mock";
    if (appMode !== "mock") byId("refund-message").textContent = "Start in mock mode to run refund replays.";
    for (const fixture of fixtures) {
      const option = element("option", fixture.question);
      option.value = fixture.question;
      byId("fixture").append(option);
    }
  } catch (error) {
    byId("health-label").textContent = "API unavailable";
    byId("refund-message").textContent = error.message;
  } finally {
    setRefundButtons(false);
  }
  await refreshLedger();
}

byId("run-both").addEventListener("click", () => runRefunds(refundModes));
refundModes.forEach((mode) => byId(`run-${mode}`).addEventListener("click", () => runRefunds([mode])));
byId("refresh-ledger").addEventListener("click", refreshLedger);
byId("fixture").addEventListener("change", ({ target }) => {
  if (target.value) byId("question").value = target.value;
});
byId("support-form").addEventListener("submit", (event) => {
  event.preventDefault();
  supportQuery(false);
});
byId("compare-prompts").addEventListener("click", () => supportQuery(true));
document.querySelectorAll(".sidebar nav a").forEach((link) => link.addEventListener("click", () => {
  document.querySelector(".sidebar nav [aria-current]")?.removeAttribute("aria-current");
  link.setAttribute("aria-current", "location");
}));

initialize();
