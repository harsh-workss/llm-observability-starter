"use strict";

// Replay only reads a completed recording. No tool calls or inference during playback.
const descriptions = {
  retrieve: ["Retrieve policies", e => e.sources.join(", ") || "No sources found"],
  prompt: ["Assemble prompt", e => e.version + " · " + e.characters + " characters"],
  inference: ["Generate answer", e => e.model + " · " + e.duration_ms + " ms"],
  answer_check: ["Check answer", e => "Reference check · " + e.verdict],
  tool_call: ["Call HTTP tool", e => e.tool + (e.key ? " · key " + e.key.slice(0,8) : "")],
  ledger_commit: ["Payment committed", e => "SQLite created receipt " + e.receipt.slice(0,10) + " with key " + e.key.slice(0,8) + "."],
  receipt_reused: ["Original receipt returned", e => "Key " + e.key.slice(0,8) + " matched the previous payment. No new payment was committed."],
  timeout_after_commit: ["Timeout after commit", () => "Injected deadline. The payment is already committed but the agent has no receipt."],
  timeout_before_commit: ["Timeout before commit", () => "The tool returned 504 before reaching SQLite."],
  payment_skipped: ["Payment skipped", () => "The tool acknowledged the command without committing a payment."],
  command_conflict: ["Conflicting key refused", () => "SQLite already has this key with different payment data."],
  tool_response: ["Tool response", e => "HTTP " + e.status + " from the tool, inside the request."],
  retry: ["Retry refund", e => (e.mode === "guarded" ? "Reuse key " : "Switch to a new key ") + e.key.slice(0,8)],
  evaluate: ["Verify ledger", e => e.verdict + " · " + e.payments + " payments read for this operation."],
  response: ["API response", e => "HTTP " + e.status + " from the outer request."],
};
let selected, position, playback, mcpReady = false;
const paid = evaluation => evaluation.committed_minor_by_currency?.[evaluation.currency] ?? 0;
const money = (minor, currency = "USD") => (currency === "USD" ? usd :
  new Intl.NumberFormat("en-US", { style: "currency", currency })).format(minor / 100);
function committedAmounts(evaluation) {
  const amounts = Object.entries(evaluation.committed_minor_by_currency || {});
  return amounts.length ? amounts.map(([currency, minor]) => money(minor, currency)).join(" + ") : "No payments";
}
function action(label, callback) {
  const button = element("button",label);
  button.type = "button";
  button.onclick = callback;
  return button;
}
function disclosure(title, text) {
  const block = element("details");
  block.append(element("summary",title),element("pre",text));
  return block;
}
function pause() {
  clearInterval(playback);
  playback = null;
  byId("play").textContent = "Play";
}
function showStage(index) {
  const events = selected.events;
  position = index;
  const step = events[index];
  const [title, describe] = descriptions[step.event];
  byId("stage").textContent = title;
  byId("explain").textContent = describe(step);
  byId("raw").textContent = JSON.stringify(step,null,2);
  const effects = byId("effects");
  effects.replaceChildren();
  if (selected.refund) {
    const commits = events.slice(0,index+1).filter(e=>e.event==="ledger_commit");
    effects.append(element("strong", "New payments so far · " + commits.length));
    for (const entry of commits) effects.append(element("code", entry.receipt.slice(0,12) + "   " + money(entry.amount_minor, entry.currency)));
  }
  [...byId("steps").children].forEach((node,i)=>{
    node.classList.toggle("current",i===index);
    node.classList.toggle("future",i>index);
  });
  const current = byId("steps").children[index];
  byId("steps").scrollTop = current.offsetTop - 80;
  byId("step").disabled = index === events.length-1;
  if (byId("step").disabled) pause();
}
function inspect(row) {
  pause();
  selected = row;
  byId("inspector").hidden = false;
  byId("run-title").textContent = "Recorded replay · " + row.route + " / " + row.id.slice(0,8);
  byId("diagnosis").textContent = row.refund === "DUPLICATE"
    ? "HTTP " + row.status + " · Duplicate refund. Inspect the committed receipts and the keys used on each attempt."
    : "HTTP " + row.status + " · " + (row.refund || issue(row) || row.quality) + " · " + row.duration_ms + " ms";
  byId("trace-link").replaceChildren(traceLink(row.trace) || "");
  byId("mcp").disabled = !mcpReady;
  byId("mcp").textContent = mcpReady ? "Query Grafana MCP" : "MCP not configured";
  byId("queries").replaceChildren();
  byId("steps").replaceChildren(...row.events.map((e,i)=>{
    const button = action((i+1) + ".  " + descriptions[e.event][0],()=>{pause();showStage(i);});
    button.append(element("small",e.time.slice(11,23) + " UTC"));
    if (e.status>=400 || e.verdict === "DUPLICATE") button.className="error";
    return button;
  }));
  location.hash = "activity";
  showStage(Math.max(0,row.events.findIndex(e=>e.event==="timeout_after_commit")));
  window.scrollTo(0,0);
}
byId("back").onclick = ()=>{pause();showStage(0);};
byId("step").onclick = ()=>{pause();showStage(position+1);};
byId("play").onclick = ()=>{
  if (playback) return pause();
  if (position===selected.events.length-1) showStage(0);
  byId("play").textContent = "Pause";
  playback = setInterval(()=>showStage(position+1),1200);
};
byId("close").onclick = ()=>{pause();byId("inspector").hidden = true;selected=null;};
byId("mcp").onclick = async ()=>{
  const row = selected;
  const queries = byId("queries");
  queries.textContent = "Querying Tempo, Loki and Prometheus…";
  byId("mcp").disabled = true;
  try {
    const {result} = await request("/requests/"+row.id+"/investigate",{});
    if (selected !== row) return;
    queries.replaceChildren(element("p","Tempo and Loki use this trace. Prometheus covers all refunds in a five-minute window. Allow 20 seconds for export."));
    for (const [name,value] of Object.entries(result)) queries.append(disclosure(name,value));
  } catch (error) {
    if (selected===row) queries.textContent = error.message;
  } finally {
    if (selected===row) byId("mcp").disabled = false;
  }
};
function compareRows(rows) {
  const area = byId("comparison");
  area.hidden = !rows.length;
  area.replaceChildren();
  if (!rows.length) return;
  const count = rows.length;
  const passes = rows.filter(r=>r.refund==="PASS").length;
  const success = rows.filter(r=>r.status<300).length;
  const summary = element("div",undefined,"summary");
  const ratio = n => n+"/"+count+" ("+Math.round(n/count*100)+"%)";
  for (const [title,value] of [
    ["HTTP success",ratio(success)],["Verified refunds",ratio(passes)],
    ["Duplicate runs",rows.filter(r=>r.refund==="DUPLICATE").length],
    ["Tool attempts",rows.reduce((n,r)=>n+r.mcp_calls,0)],
    ["Excess USD",money(rows.reduce((n,r)=>n+r.evaluation.excess_minor,0))]
  ]) {
    const cell = element("div");
    cell.append(element("small",title),element("strong",value));
    summary.append(cell);
  }
  const graph = element("div",undefined,"bars");
  const amounts = [["Expected",rows[0].evaluation.expected_minor], ...rows.map(r=>[r.mcp_calls===1?"Normal":r.refund_mode,paid(r.evaluation)])];
  const max = Math.max(...amounts.map(a=>a[1]));
  for (const [name,amount] of amounts) {
    const bar = element("div");
    const fill = element("i");
    fill.style.width = amount/max*100+"%";
    const track = element("div");
    track.append(fill);
    if (amount>amounts[0][1]) fill.className="excess";
    bar.append(element("span",name),track,element("strong",money(amount)));
    graph.append(bar);
  }
  area.append(summary,graph);
}
const architecture = [
  ["01 / FastAPI", "Choose one route", "Ask uses general knowledge. RAG retrieves company policies. The agent can also call a tool. Refunds require an explicit refund control."],
  ["02 / Groq Cloud or mock", "Generate a response", "The model drafts support text. Reference cases check required facts and retrieved source IDs separately. Mock usage is simulated."],
  ["03 / HTTPX", "Call the refund tool", "An injected HTTP 504 occurs after the first commit. The caller has to decide whether to reuse the command key."],
  ["04 / SQLite", "Commit once per key", "A unique key prevents duplicate writes for the same command. Changing keys can create two receipts for one order."],
  ["05 / Python evaluator", "Read the ledger independently", "The evaluator groups committed rows by operation, then checks count, currency and exact cents against the original intent."],
  ["06 / OpenTelemetry", "Investigate the evidence", "The local replay captures request events. Grafana MCP separately queries Tempo traces, Loki logs and Prometheus metrics when configured."],
];
for (const [tech,title,body] of architecture) {
  const block=element("details",undefined,"card");
  const heading=element("summary");
  heading.append(element("small",tech),element("h2",title));
  block.append(heading,element("p",body));
  byId("components").append(block);
}

window.addEventListener("hashchange", navigate);
navigate();
initialize();
refreshActivity();
setInterval(() => { if (!document.hidden) refreshActivity(); }, 5000);
