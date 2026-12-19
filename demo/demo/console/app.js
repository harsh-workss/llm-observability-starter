"use strict";

const byId = (id) => document.getElementById(id);
const refundModes = ["unguarded", "guarded"];
const refundButtons = ["run-both", "reset", "normal", "run-refund-fault",
  ...refundModes.map((mode) => `run-${mode}`)];
const v2Faults = ["v2_regression", "v2_cost_regression"];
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
  return { result, status: response.status, id: response.headers.get("X-Run-ID"), trace: response.headers.get("X-Trace-ID") };
}

function traceLink(trace) {
  if (!trace || /^0+$/.test(trace) || !/^[a-f0-9]{32}$/.test(trace)) return null;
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
  refundButtons.forEach((id) => { byId(id).disabled = busy || !["mock", "groq"].includes(appMode); });
}

function renderRefund(mode, run, row) {
  const { result, status } = run;
  if (result.mcp_calls === 1) {
    const card = byId(mode+"-result").closest("article");
    card.querySelector("h3").textContent = "Single payment";
    card.querySelector("h3 + p").textContent = "No timeout was injected. The first request returned a receipt.";
  }
  const evaluation = result.refund_evaluation;
  const verdict = byId(mode+"-verdict");
  verdict.textContent = evaluation.verdict;
  verdict.className = "pill " + (evaluation.verdict === "PASS" ? "good" : "bad");
  const holder = byId(mode+"-result");
  const totals = element("dl");
  for (const [name,value] of [
    ["Outer HTTP", status+" OK"], ["Paid", committedAmounts(evaluation)],
    ["Excess", money(evaluation.excess_minor, evaluation.currency)]
  ]) {
    const metric = element("div");
    metric.append(element("dt", name), element("dd", value));
    totals.append(metric);
  }
  totals.firstChild.title = "HTTP success only means the API completed. The ledger determines the verdict.";
  const calls = row.events.filter(e=>e.event==="tool_call");
  const keys = calls.map(e=>e.key);
  const detail = element("div", undefined, "receipt-list");
  detail.append(element("small","Command key / Receipt / Effect"));
  detail.append(element("p", calls.length+" attempts / "+new Set(keys).size+" keys / "+evaluation.payments.length+" payments"));
  for (const e of row.events.filter(e=>["ledger_commit","receipt_reused","timeout_after_commit"].includes(e.event))) {
    if (e.status===504) detail.append(element("code","504 after commit / receipt withheld","warning"));
    else detail.append(element("code", e.key.slice(0,8)+"  /  "+e.receipt.slice(0,10)+"  /  "+(e.event==="receipt_reused"?"Receipt reused":money(e.amount_minor))));
  }
  const replay = action("Inspect "+evaluation.verdict,()=>inspect(row));
  holder.replaceChildren(totals,detail,replay,
    disclosure("Model response",result.answer || "Empty response"),
    disclosure("Operation and receipts",JSON.stringify(evaluation,null,2)));
}

const compared = new Map();
function resetCard(mode) {
  compared.delete(mode);
  if (mode==="guarded") {
    const card = byId("guarded-result").closest("article");
    card.querySelector("h3").textContent = "Retry with the same key";
    card.querySelector("h3 + p").textContent = "The tool looks up the key and returns the original receipt.";
  }
  byId(mode+"-result").replaceChildren();
  byId(mode+"-verdict").textContent = "Ready";
  byId(mode+"-verdict").className = "pill";
}
function updateComparison() {
  compareRows(refundModes.map(m=>compared.get(m)).filter(Boolean));
}
byId("reset").onclick = ()=>{
  refundModes.forEach(resetCard);
  updateComparison();
  byId("refund-message").textContent = "Comparison cleared. Ledger records are preserved.";
  byId("close").click();
};
byId("normal").onclick = ()=>runRefunds(["guarded"],false);

async function runRefunds(modes, timeout=true) {
  setRefundButtons(true);
  byId("close").click();
  if (!timeout || compared.get("guarded")?.mcp_calls===1) refundModes.forEach(resetCard);
  modes.forEach(resetCard);
  updateComparison();
  const message = byId("refund-message");
  try {
    for (const mode of modes) {
      message.textContent = timeout ? "Running "+mode+" retry..." : "Running one payment without a timeout...";
      const run = await request("/agent", {
        question: "Please refund my $137.50 purchase. What is the refund policy?",
        refund_mode:mode, timeout_after_commit:timeout
      });
      const {result:history} = await request("/requests");
      const row = history.find(r=>r.id===run.id);
      if (!row) throw new Error("Recording unavailable. Check the ledger before retrying.");
      renderRefund(mode,run,row);
      compared.set(mode,row);
      updateComparison();
    }
    message.textContent = timeout ? "Completed runs in this comparison. Select a verdict to replay the recorded events." : "Baseline completed without timeout. One tool call was requested.";
  } catch (error) {
    message.textContent = error.message + " Check the API and ledger before starting another operation.";
  } finally {
    setRefundButtons(false);
    refreshLedger();
    refreshActivity();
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
      entry.payments.forEach((payment) => receipts.append(element("code",
        `${payment.receipt} · ${payment.command_key} · ${money(payment.amount_minor, payment.currency)}`)));
      operation.append(receipts);
      const verdict = element("td");
      verdict.append(element("span", entry.verdict, `pill ${entry.verdict === "PASS" ? "good" : "bad"}`));
      tr.append(operation, verdict, element("td", entry.payments.length),
        element("td", committedAmounts(entry)), element("td", money(entry.excess_minor, entry.currency)));
      return tr;
    });
    byId("ledger-rows").replaceChildren(...rows);
    message.textContent = entries.length ? "" : "No payments committed yet.";
  } catch (error) {
    message.textContent = `Ledger unavailable · ${error.message}`;
  }
}

async function runRefundFault(event) {
  event.preventDefault();
  const output = byId("refund-fault-result");
  const fault = byId("refund-fault").value;
  setRefundButtons(true);
  output.replaceChildren(element("p", "Submitting one synthetic refund…"));
  try {
    const run = await request("/agent", {
      question: baseQuestion, refund_mode: "guarded", refund_fault: fault,
    });
    const { refund_evaluation: evaluation, tool_result: tool, mcp_calls: attempts } = run.result;
    const { result: history } = await request("/requests");
    const recording = history.find(row => row.id === run.id);
    const verdict = element("span", evaluation.verdict, "pill " + (evaluation.verdict === "PASS" ? "good" : "bad"));
    output.replaceChildren(verdict, element("p", `HTTP ${run.status} · ${attempts} attempts · ${evaluation.payments.length} payments`),
      element("p", `Expected ${money(evaluation.expected_minor, evaluation.currency)} · Committed ${committedAmounts(evaluation)}`));
    if (tool.conflict_rejected !== undefined) {
      output.append(element("p", tool.conflict_rejected ? "The tool refused the conflicting command." : "The tool accepted conflicting data."));
    }
    if (recording) output.append(action("Replay recorded events", () => inspect(recording)));
  } catch (error) {
    output.replaceChildren(element("p", error.message));
  } finally {
    setRefundButtons(false);
    refreshLedger();
    refreshActivity();
  }
}

function renderAnswer({ result, trace }) {
  const card = element("article");
  card.append(element("h3", `${result.prompt_version} · ${result.model_id || result.model}`));
  const verdict = result.quality;
  const label = verdict === "pass" ? "Required facts found" : verdict === "unscored" ? "No reference" : verdict;
  card.prepend(element("span", label, "pill " + (verdict === "pass" ? "good" : ["unscored","not applicable"].includes(verdict) ? "" : "bad")));
  if (result.injected_fault) card.append(element("p", "Injected fault / " + result.injected_fault));
  card.append(element("p", result.answer || "The model returned an empty answer."));
  const ttft = result.ttft_ms == null ? "unavailable" : `${Math.round(result.ttft_ms)} ms`;
  const latency = result.inference_ms == null ? "unavailable" : `${Math.round(result.inference_ms)} ms`;
  card.append(element("p", `Answer ${result.quality} · Retrieval ${result.retrieval_quality}`));
  card.append(element("p", `Input ${result.input_tokens ?? "—"} tokens · Output ${result.output_tokens ?? "—"} tokens · TTFT ${ttft} · Inference ${latency}`));
  if (result.expected_source) card.append(element("p", "Expected " + result.expected_source + " / " + result.expected_facts.join(" + ")));
  if (result.cost_usd != null) card.append(element("p", "Estimated $" + result.cost_usd.toFixed(6) + " / INR " + result.cost_inr.toFixed(5)));
  if (result.sources?.length) card.append(element("p", `Sources ${result.sources.join(", ")}`));
  for (const doc of result.documents || []) card.append(disclosure(doc.title,doc.content));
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
    const runs = await Promise.allSettled(versions.map((prompt_version) => request(route, {
      question, prompt_version,
      scenario: v2Faults.includes(scenario) && prompt_version === "v1" && compare ? null : scenario || null,
    })));
    resultArea.replaceChildren(...runs.map(run => run.status === "fulfilled" ? renderAnswer(run.value) : element("p", run.reason.message)));
  } catch (error) {
    resultArea.replaceChildren(element("p", error.message));
  } finally {
    refreshActivity();
    byId("send-question").disabled = false;
    byId("compare-prompts").disabled = false;
  }
}

async function initialize() {
  setRefundButtons(true);
  try {
    const [{ result: health }, { result: fixtures }] = await Promise.all([request("/health"), request("/fixtures")]);
    appMode = health.llm_mode;
    mcpReady = health.mcp_configured;
    byId("health-label").textContent = `${appMode === "groq" ? "Groq Cloud" : appMode === "mock" ? "Offline inference" : appMode} · ${health.model_id}`;
    byId("health-dot").classList.add("ready");
    byId("fault").disabled = !["mock", "groq"].includes(appMode);
    if (health.chaos_profile) byId("health-label").textContent += " / " + health.chaos_profile;
    for (const fixture of fixtures) {
      const option = element("option", fixture.question);
      option.value = fixture.question;
      byId("fixture").append(option);
      if (fixture.question === baseQuestion) option.selected = true;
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
byId("refund-fault-form").addEventListener("submit", runRefundFault);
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
const pages = [...document.querySelectorAll("nav a")];
function navigate() {
  pause();
  const page = pages.find(a => a.hash === location.hash) || pages[0];
  for (const item of pages) {
    const active = page === item;
    byId(item.hash.slice(1)).hidden = !active;
    if (active) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  byId("title").textContent = page.textContent;
  if (page.hash === "#ledger") refreshLedger();
  window.scrollTo(0, 0);
}
function issue(row) {
  if (row.status >= 400) return "HTTP error";
  if (row.refund && row.refund !== "PASS") return row.refund;
  if (row.mcp_calls >= 3) return "Retry loop";
  if (row.retrieval_quality === "poor") return "Poor retrieval";
  if (["empty", "ungrounded"].includes(row.quality)) return row.quality;
  return null;
}
function metric(title, value, points) {
  const box = element("div");
  box.append(element("small", title), element("strong", value));
  if (points.length > 1) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 100 34");
    const line = document.createElementNS(svg.namespaceURI, "polyline");
    const max = Math.max(...points, 1);
    line.setAttribute("points", points.map((v,i) => (99 - i*98/(points.length-1)) + "," + (32-v*30/max)).join(" "));
    line.setAttribute("stroke", "#009180");
    line.setAttribute("stroke-width", "2");
    line.setAttribute("fill", "none");
    svg.append(line);
    box.append(svg);
  }
  return box;
}
async function refreshActivity() {
  try {
    const {result: rows} = await request("/requests");
    const duration = rows.map(r => r.duration_ms);
    const p95 = [...duration].sort((a,b)=>a-b)[Math.ceil(rows.length*.95)-1];
    const tokens = rows.map(r=>r.tokens).filter(n=>n!=null);
    byId("stats").replaceChildren(
      metric("Recent requests", rows.length, []),
      metric("Issues", rows.filter(issue).length, rows.map(r=>Number(!!issue(r)))),
      metric("P95 latency", rows.length ? p95+" ms" : "—", duration),
      metric("Tokens", tokens.length ? tokens.reduce((a,b)=>a+b,0).toLocaleString() : "—", tokens)
    );
    const visible = byId("filter").value ? rows.filter(issue) : rows;
    const events = visible.map(row=>{
      const tr = element("tr");
      const verdict = element("td");
      verdict.append(element("span", issue(row) || row.quality || "—", "pill " + (issue(row) ? "bad" : row.quality === "pass" ? "good" : "")));
      const trace = element("td");
      trace.append(action(row.id.slice(0,8),()=>inspect(row)));
      tr.append(element("td", new Date(row.time).toLocaleTimeString()), element("td", row.route+" "+(row.prompt_version || "")),
        element("td",row.status), verdict, element("td",row.injected_fault || (row.refund && row.mcp_calls>1 ? "Post-commit timeout" : null) || "—"),
        element("td",row.duration_ms+" ms"),element("td",row.tokens ?? "—"),trace);
      return tr;
    });
    if (!events.length) {
      const tr = element("tr"), td = element("td","No matching requests yet.");
      td.colSpan = 8;
      tr.append(td);
      events.push(tr);
    }
    byId("events").replaceChildren(...events);
  } catch {
    byId("stats").replaceChildren(element("p","Request history unavailable"));
  }
}
function alignControls() {
  const fault = byId("fault").value;
  byId("route").disabled = fault === "mcp_retry_loop";
  if (["poor_retrieval", "slow_rag", ...v2Faults].includes(fault)) byId("route").value = "/rag";
  if (byId("route").disabled) byId("route").value = "/agent";
  byId("version").disabled = v2Faults.includes(fault);
  if (byId("version").disabled) byId("version").value = "v2";
}
byId("fault").onchange = alignControls;
byId("route").onchange = ()=>{
  if (byId("route").value === "/ask") {
    byId("fault").value = "";
    byId("fixture").value = "";
    if (byId("question").value === baseQuestion) byId("question").value = "What is a refund?";
  } else if (byId("question").value === "What is a refund?") {
    byId("question").value = baseQuestion;
    byId("fixture").value = baseQuestion;
  }
  alignControls();
};
byId("question").oninput = () => { byId("fixture").value = ""; };
byId("filter").onchange = refreshActivity;
