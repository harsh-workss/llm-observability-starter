
import asyncio
import hashlib
import os
import re
import time
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4, uuid5


import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from opentelemetry import propagate
from opentelemetry.trace import SpanKind, StatusCode
from llm_obs.privacy import redact_pii

from . import investigation
from .groq_inference import groq_model, infer_with_groq
from .mcp_tools import router as mcp_router
from .observations import dimensions, record_answer, record_inference, record_retrieval
from .quality import CASES, find_case
from .refunds import DEMO_CURRENCY, RefundFault, RefundLedger, RefundMode, evaluate_payments, evaluate_refund
from .telemetry import (ObservedRoute, TOOLS, capture, get_signals, recent_requests,
                        recording_id, route_label)


# ---------------------------------------------------------
# Configuration
# ---------------------------------------------------------

LLM_MODE = os.getenv("LLM_MODE", "mock").lower()
MCP_BASE_URL = os.getenv("MCP_BASE_URL", "http://127.0.0.1:8000")
FX_USD_INR = float(os.getenv("EVALGUARD_USD_INR", "85"))

ACTIVE_CHAOS_PROFILE: str | None = None


# ---------------------------------------------------------
# Customer Support Knowledge Base
# ---------------------------------------------------------

KNOWLEDGE_BASE = [
    {
        "id": "refund-policy",
        "title": "Refund Policy",
        "content": (
            "Customers can request a refund within 30 days of purchase. "
            "Refund requests must include the order ID. Approved refunds "
            "are returned to the original payment method within 5-7 business days."
        ),
    },
    {
        "id": "billing-sla",
        "title": "Billing Support SLA",
        "content": (
            "Billing queries receive an initial response within 24 business "
            "hours. Duplicate charges and failed payments are treated as "
            "high-priority billing incidents."
        ),
    },
    {
        "id": "pricing-tiers",
        "title": "Pricing Tiers",
        "content": (
            "Basic costs $19 per month and includes 1 user. Pro costs "
            "$49 per month and includes 5 users. Enterprise pricing is "
            "custom and includes dedicated support."
        ),
    },
    {
        "id": "ticket-escalation",
        "title": "Ticket Escalation",
        "content": (
            "Customers can request escalation when an issue remains "
            "unresolved after the initial support response. Critical "
            "account access and payment issues should be marked urgent."
        ),
    },
]


# ---------------------------------------------------------
# Request and response models
# ---------------------------------------------------------

class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    prompt_version: str = "v1"
    user_id: str = "demo-user"
    session_id: str = "demo-session"
    email: str = "alex@example.com"
    phone: str = "+91-9876543210"
    pan: str = "ABCDE1234F"
    scenario: Literal[
        "slow_rag", "poor_retrieval", "rate_limit", "mcp_retry_loop", "silent_bad",
        "ungrounded_answer", "v2_regression", "v2_cost_regression",
    ] | None = None


class AgentRequest(AskRequest):
    customer_email: str | None = None
    issue: str = "Customer needs help with a billing question"
    refund_mode: RefundMode | None = None
    operation_id: UUID | None = None
    timeout_after_commit: bool = False
    refund_fault: RefundFault | None = None


class ChaosRequest(BaseModel):
    profile: str | None = None


VALID_CHAOS_PROFILES = {
    None,
    "slow_rag",
    "poor_retrieval",
    "rate_limit",
    "mcp_retry_loop",
    "silent_bad",
    "ungrounded_answer",
    "v2_regression",
    "v2_cost_regression",
}

V2_FAULTS = frozenset({"v2_regression", "v2_cost_regression"})

def fake_embedding(text: str, dimensions: int = 128) -> list[float]:
    """Generate a deterministic local embedding for offline retrieval."""

    vector = [0.0] * dimensions

    for word in re.findall(r"\w+", text.lower()):
        digest = hashlib.sha256(word.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % dimensions

        # Use the final digest bit to determine the direction.
        value = 1.0 if digest[4] % 2 == 0 else -1.0
        vector[index] += value

    # Normalize the vector.
    magnitude = sum(value * value for value in vector) ** 0.5

    if magnitude:
        vector = [value / magnitude for value in vector]

    return vector

def cosine_similarity(
    vector_a: list[float],
    vector_b: list[float],
) -> float:
    """Calculate cosine similarity between two vectors."""

    return sum(
        a * b for a, b in zip(vector_a, vector_b)
    )

# ---------------------------------------------------------
# Pipeline stage 1: Retrieve
# ---------------------------------------------------------

async def retrieve(question: str, scenario: str | None = None) -> list[dict[str, str]]:
    """Retrieve relevant customer-support documents."""

    if scenario == "slow_rag":
        await asyncio.sleep(2.1)

    if scenario == "poor_retrieval":
        return [
            {
                "id": "irrelevant-document",
                "title": "Unrelated Information",
                "content": "The weather forecast is sunny today.",
            }
        ]

    question_vector = fake_embedding(question)
    scored_documents = []

    for document in KNOWLEDGE_BASE:
        document_text = f"{document['title']} {document['content']}"
        document_vector = fake_embedding(document_text)

        score = cosine_similarity(question_vector, document_vector)
        scored_documents.append((score, document))

    scored_documents.sort(key=lambda item: item[0], reverse=True)

    return [
        document
        for score, document in scored_documents[:2]
        if score > 0
    ]

# ---------------------------------------------------------
# Pipeline stage 2: Construct prompt
# ---------------------------------------------------------

def construct_prompt(
    question: str,
    documents: list[dict[str, str]],
    prompt_version: str = "v1",
) -> str:
    """Build the prompt using retrieved knowledge-base content."""

    context = "\n".join(
        f"{document['title']}: {document['content']}"
        for document in documents
    )

    if prompt_version == "v2":
        return (
            "You are a customer support assistant. "
            "Answer the customer using the context below. "
            "Be detailed and repeat relevant information where possible. "
            "Provide a lengthy explanation.\n\n"
            f"Context:\n{context}\n\n"
            f"Customer question: {question}"
        )

    return (
        "You are a helpful customer support assistant. "
        "Use only the supplied context. Include all relevant deadlines, amounts and conditions exactly as written. "
        "If the context does not contain the answer, say so.\n\n"
        f"Context:\n{context}\n\n"
        f"Customer question: {question}"
    )


# ---------------------------------------------------------
# Pipeline stage 3: Infer
# ---------------------------------------------------------

async def infer(
    prompt: str,
    prompt_version: str = "v1",
) -> dict[str, Any]:
    """Generate an answer using mock, Groq, Ollama, or OpenAI mode."""

    if LLM_MODE == "groq":
        completion = await infer_with_groq(prompt)
        return {
            "answer": completion.answer,
            "tokens": (
                completion.input_tokens + completion.output_tokens
                if completion.input_tokens is not None and completion.output_tokens is not None
                else None
            ),
            "input_tokens": completion.input_tokens,
            "output_tokens": completion.output_tokens,
            "ttft_ms": completion.ttft_ms,
            "model": "groq",
            "model_id": completion.model,
            "finish_reason": completion.finish_reason,
        }

    ttft_ms = None
    finish_reason = None
    if LLM_MODE == "mock":
        context, _, question = prompt.lower().rpartition("\n\ncustomer question: ")
        if not question:
            question = prompt.lower()

        # Simulate poor retrieval: irrelevant context must not produce
        # a confident customer-support answer.
        if "general knowledge" in context and "refund" in question:
            answer = "A refund is the return of money paid for a purchase."
        elif "weather forecast" in context:
            answer = (
                "I could not find relevant information in the customer "
                "support knowledge base to answer that question."
            )
        elif "refund" in question and "refund policy" in context:
            answer = (
                "Refund requests can be submitted within 30 days of "
                "purchase. Approved refunds are returned within "
                "5-7 business days."
            )
        elif ("billing" in question or "payment" in question) and "billing support" in context:
            answer = (
                "Billing queries receive an initial response within "
                "24 business hours. Duplicate charges are high priority."
            )
        elif "pric" in question and "pricing tiers" in context:
            answer = (
                "Our Basic plan costs $19/month, Pro costs $49/month, "
                "and Enterprise pricing is custom."
            )
        elif "escalat" in question and "ticket escalation" in context:
            answer = (
                "You can request ticket escalation if your issue "
                "remains unresolved. Critical payment and account "
                "access issues should be marked urgent."
            )
        else:
            answer = (
                "I could not find enough information in the customer "
                "support knowledge base to answer that question."
            )

        if prompt_version == "v2":
            answer = f"{answer} This summarizes the relevant customer support policy. {answer}"
        started = time.perf_counter()
        parts = []
        async for chunk in mock_stream(answer, prompt_version):
            if not parts:
                ttft_ms = (time.perf_counter() - started) * 1000
            parts.append(chunk)
        answer = "".join(parts)
        input_tokens, output_tokens = len(prompt.split()), len(answer.split())
        finish_reason = "stop"
        model = "mock-support"

    elif LLM_MODE == "ollama":
        model = os.getenv("OLLAMA_MODEL", "llama3.2")
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                os.getenv("OLLAMA_URL", "http://localhost:11434/api/generate"),
                json={
                    "model": model,
                    "prompt": prompt,
                    "stream": False,
                },
            )
            response.raise_for_status()
            result = response.json()

        answer = result.get("response", "")
        input_tokens, output_tokens = result.get("prompt_eval_count"), result.get("eval_count")
        finish_reason = result.get("done_reason")

    elif LLM_MODE == "openai":
        api_key = os.getenv("OPENAI_API_KEY")
        model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

        if not api_key:
            raise HTTPException(
                status_code=503,
                detail="OPENAI_API_KEY is required when LLM_MODE=openai",
            )

        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": redact_pii(prompt)}],
                },
            )
            response.raise_for_status()
            result = response.json()

        answer = result["choices"][0]["message"]["content"]
        usage = result.get("usage") or {}
        input_tokens, output_tokens = usage.get("prompt_tokens"), usage.get("completion_tokens")
        finish_reason = result["choices"][0].get("finish_reason")

    else:
        raise HTTPException(
            status_code=500,
            detail="Unsupported LLM_MODE",
        )

    return {
        "answer": answer,
        "tokens": (input_tokens + output_tokens
                   if input_tokens is not None and output_tokens is not None else None),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "ttft_ms": ttft_ms,
        "model": LLM_MODE,
        "model_id": model,
        "finish_reason": finish_reason,
    }


async def mock_stream(answer: str, version: str):
    first, separator, rest = answer.partition(" ")
    await asyncio.sleep(0.12 if version == "v1" else 0.36)
    yield first
    await asyncio.sleep(0.02)
    yield separator + rest


async def answer_question(
    request: AskRequest, version: str, scenario: str | None
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    signals = get_signals()
    fields = dimensions(version, LLM_MODE)
    general = route_label.get() == "/ask"
    documents = []
    retrieval = "not applicable"
    if not general:
        with signals.span("rag.retrieve", fields) as span:
            started = time.perf_counter()
            documents = await retrieve(request.question, scenario)
            span.set_attribute("retrieval.duration_seconds", time.perf_counter() - started)
            retrieval = record_retrieval(request.question, documents, version, LLM_MODE)
            capture("retrieve", sources=[doc["id"] for doc in documents], verdict=retrieval)

    with signals.span("prompt.build", fields) as span:
        if general:
            prompt = ("Answer briefly from general knowledge. Do not invent company policy "
                      "or claim to have taken action.\n\nCustomer question: " + request.question)
        else:
            prompt = construct_prompt(request.question, documents, version)
        if scenario in V2_FAULTS and version == "v2":
            prompt = ("Use only the supplied support policy. " * 190) + prompt
        capture("prompt", version=version, characters=len(prompt))
        span.set_attribute("prompt.length_chars", len(prompt))

    model = {
        "mock": "mock-support", "groq": groq_model(),
        "ollama": os.getenv("OLLAMA_MODEL", "llama3.2"),
        "openai": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
    }.get(LLM_MODE, "unknown")
    with signals.span("chat " + fields["model_mode"], {
        **fields, "gen_ai.operation.name": "chat", "gen_ai.provider.name": fields["model_mode"],
        "gen_ai.request.model": redact_pii(model),
    }, kind=SpanKind.CLIENT):
        started = time.perf_counter()
        try:
            result = await infer(prompt, version)
        except Exception:
            signals.inference_duration.record(
                time.perf_counter() - started, {**fields, "outcome": "error"}
            )
            raise
        if scenario == "silent_bad":
            result["answer"] = ""
        elif scenario == "ungrounded_answer":
            result["answer"] = "All purchases are refundable indefinitely with instant settlement."
        elif scenario == "v2_regression" and version == "v2":
            result["answer"] = "Your request has been processed. Please contact support."
        record_inference(result, version, LLM_MODE, started, FX_USD_INR)
        capture("inference", model=model, tokens=result.get("tokens"),
                duration_ms=result["inference_ms"])
        if retrieval == "poor" and scenario not in {"silent_bad", "ungrounded_answer", "v2_regression"}:
            result["answer"] = "I could not find relevant information in the support policies. Please clarify the request or ask support."

    quality = "not applicable"
    case = None
    if not general or not result["answer"].strip():
        quality = record_answer(request.question, documents, result["answer"], version, LLM_MODE)
        case = find_case(request.question) if not general else None
        capture("answer_check", verdict=quality)
    return {
        **result, "documents": documents, "quality": quality, "retrieval_quality": retrieval,
        "expected_source": case.source if case else None,
        "expected_facts": case.facts if case else (),
        "sources": [doc["id"] for doc in documents], "injected_fault": scenario,
    }, documents


# ---------------------------------------------------------
# Pipeline stage 4: Execute MCP tool
# ---------------------------------------------------------

async def execute_mcp_tool(
    tool_name: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Call the local MCP-style HTTP tool router."""

    if tool_name not in TOOLS:
        raise HTTPException(status_code=400, detail="Unknown MCP tool")

    url = f"{MCP_BASE_URL}/mcp/tools/{tool_name}"
    signals = get_signals()
    with signals.span("mcp.http.call", {
        "mcp.tool.name": tool_name, "http.request.method": "POST",
    }, kind=SpanKind.CLIENT) as span:
        started = time.perf_counter()
        outcome = "error"
        try:
            carrier: dict[str, str] = {}
            propagate.inject(carrier)
            headers = {key: value for key, value in carrier.items()
                       if key in {"traceparent", "tracestate"}}
            headers["x-local-recording"] = recording_id.get()
            capture("tool_call", tool=tool_name, key=payload.get("command_key"))
            async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                response = await client.post(url, json=payload, headers=headers)
            capture("tool_response", status=response.status_code)
            span.set_attribute("http.response.status_code", response.status_code)
            if response.is_error:
                span.set_status(StatusCode.ERROR)
                raise HTTPException(response.status_code, "MCP tool request failed")
            result = response.json()
            outcome = "ok"
            return result
        except httpx.TimeoutException:
            raise HTTPException(504, "MCP tool request timed out") from None
        except (httpx.HTTPError, ValueError):
            raise HTTPException(502, "MCP tool request failed") from None
        finally:
            signals.mcp_duration.record(
                time.perf_counter() - started, {"tool": tool_name, "outcome": outcome}
            )


async def execute_refund(
    request: AgentRequest, ledger: RefundLedger
) -> tuple[dict[str, Any], int, dict[str, Any]]:
    operation_id = request.operation_id or uuid4()
    payload = {
        "operation_id": str(operation_id),
        "command_key": str(uuid5(operation_id, "refund_payment")),
        "timeout_after_commit": request.timeout_after_commit,
        "fault": request.refund_fault if request.refund_fault != "conflicting_key" else None,
    }
    attempts = 1
    signals = get_signals()
    tags = {"tool": "refund_payment"}
    try:
        with signals.span("refund.attempt", {"mcp.attempt": attempts}):
            receipt = await execute_mcp_tool("refund_payment", payload)
    except HTTPException as error:
        if error.status_code != 504:
            raise
        attempts += 1
        signals.mcp_retries.add(1, tags)
        if request.refund_mode == "unguarded":
            payload["command_key"] = str(uuid4())
        payload["timeout_after_commit"] = False
        payload["fault"] = None
        with signals.span("refund.attempt", {"mcp.attempt": attempts}):
            capture("retry", mode=request.refund_mode, key=payload["command_key"])
            signals.evidence("refund_retry", warning=True, **tags, attempt=attempts,
                             refund_mode=request.refund_mode)
            receipt = await execute_mcp_tool("refund_payment", payload)

    if request.refund_fault == "conflicting_key":
        attempts += 1
        rejected = False
        with signals.span("refund.conflict_check", {"mcp.attempt": attempts}):
            try:
                await execute_mcp_tool("refund_payment", {**payload, "fault": "wrong_amount"})
            except HTTPException as error:
                if error.status_code != 409:
                    raise
                rejected = True
        receipt = {**receipt, "conflict_rejected": rejected}

    with signals.span("refund.evaluate") as span:
        evaluation = evaluate_refund(ledger, str(operation_id))
        span.set_attributes({
            "evalguard.refund.verdict": evaluation.verdict,
            "refund.payment_count": len(evaluation.payments),
            "refund.excess_minor": evaluation.excess_minor,
        })
        capture("evaluate", verdict=evaluation.verdict, payments=len(evaluation.payments))
        fields = {"refund_mode": request.refund_mode, "verdict": evaluation.verdict}
        signals.refunds.add(1, fields)
        if evaluation.excess_minor:
            signals.excess_minor.add(evaluation.excess_minor, {"currency": DEMO_CURRENCY})
        if receipt["receipt_reused"] and attempts > 1 and any(
            payment.receipt == receipt["receipt"] and payment.command_key == payload["command_key"]
            for payment in evaluation.payments
        ):
            signals.suppressed.add(1, tags)
        signals.evidence("refund_evaluated", warning=evaluation.verdict != "PASS",
                         **fields, route="/agent", payments=len(evaluation.payments),
                         amount_minor=evaluation.excess_minor, currency=DEMO_CURRENCY, attempts=attempts)
    return receipt, attempts, {"operation_id": str(operation_id), **asdict(evaluation)}


# ---------------------------------------------------------
# FastAPI application
# ---------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    get_signals().seed_counters(LLM_MODE)
    app.state.refund_ledger = RefundLedger(
        Path(os.getenv("EVALGUARD_LEDGER", "data/refunds.sqlite3"))
    )
    yield


app = FastAPI(
    title="EvalGuard",
    description="Support inference, refund reconciliation and request diagnostics",
    version="1.0.0",
    lifespan=lifespan,
)

app.router.route_class = ObservedRoute
app.include_router(mcp_router)
CONSOLE_FILES = Path(__file__).with_name("console")
app.mount("/console", StaticFiles(directory=CONSOLE_FILES), name="console")


@app.get("/", include_in_schema=False)
async def console():
    return FileResponse(CONSOLE_FILES / "index.html")


@app.get("/fixtures")
def fixtures():
    return [{"question": case.question, "intent": case.intent, "expected_source": case.source}
            for case in CASES]


@app.get("/refunds")
def refund_history(request: Request, limit: int = Query(30, ge=1, le=100)):
    ledger = request.app.state.refund_ledger
    return [{"operation_id": operation_id, **asdict(evaluate_payments(payments))}
            for operation_id, payments in ledger.recent_operations(limit).items()]


# ---------------------------------------------------------
# Health endpoint
# ---------------------------------------------------------

@app.get("/requests")
async def requests_history():
    return list(recent_requests)


@app.post("/requests/{run_id}/investigate")
async def investigate_run(run_id: str):
    run = next((row for row in recent_requests if row["id"] == run_id), None)
    if not run or run["trace"] == "0" * 32:
        raise HTTPException(404, "No active recording for this trace")
    return await investigation.investigate(run["trace"], run["time"])


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "mcp_configured": investigation.configured(),
        "llm_mode": LLM_MODE,
        "model_id": groq_model() if LLM_MODE == "groq" else LLM_MODE,
        "chaos_profile": ACTIVE_CHAOS_PROFILE,
    }


# ---------------------------------------------------------
# Ask endpoint
# ---------------------------------------------------------

def request_settings(request: AskRequest) -> tuple[str, str | None]:
    scenario = request.scenario or ACTIVE_CHAOS_PROFILE
    if scenario and LLM_MODE not in {"mock", "groq"}:
        raise HTTPException(409, "Fault injection requires mock or Groq mode")
    if scenario == "rate_limit":
        raise HTTPException(429, "Simulated rate limit")
    if request.prompt_version == "v2" or scenario in V2_FAULTS:
        return "v2", scenario
    return "v1", scenario


@app.post("/ask")
async def ask(request: AskRequest):
    """Basic customer-support question endpoint."""
    version, scenario = request_settings(request)
    result, documents = await answer_question(request, version, scenario)
    return {**result, "retrieved_documents": len(documents), "prompt_version": version}


# ---------------------------------------------------------
# RAG endpoint
# ---------------------------------------------------------

@app.post("/rag")
async def rag(request: AskRequest):
    version, scenario = request_settings(request)
    result, _ = await answer_question(request, version, scenario)
    return {
        **result,
        "prompt_version": version,
    }
# ---------------------------------------------------------
# Agent endpoint
# ---------------------------------------------------------

@app.post("/agent")
async def agent(
    request: AgentRequest,
    http_request: Request,
):
    version, scenario = request_settings(request)
    if request.refund_fault and (not request.refund_mode or request.timeout_after_commit):
        raise HTTPException(422, "Choose one refund fault and a refund mode")
    if request.refund_mode and LLM_MODE not in {"mock", "groq"}:
        raise HTTPException(status_code=409, detail="Refunds require mock or Groq mode")
    result, _ = await answer_question(request, version, scenario)

    if request.refund_mode:
        tool_result, attempts, evaluation = await execute_refund(
            request, http_request.app.state.refund_ledger
        )
        return {
            **result,
            "tool_name": "refund_payment",
            "tool_result": tool_result,
            "mcp_calls": attempts,
            "prompt_version": version,
            "refund_evaluation": evaluation,
            "refund_mode": request.refund_mode,
            "injected_fault": request.refund_fault or (
                "timeout_after_commit" if request.timeout_after_commit else scenario
            ),
        }

    question_lower = request.question.lower()

    if "price" in question_lower or "pricing" in question_lower:
        tool_name = "lookup_pricing"
        tool_payload = {"tier": "pro"}
    elif "ticket" in question_lower or "escalat" in question_lower:
        tool_name = "create_ticket"
        tool_payload = {
            "customer_email": request.customer_email or request.email,
            "issue": request.issue,
            "priority": "normal",
        }
    else:
        tool_name = "lookup_policy"
        tool_payload = {"topic": request.question}

    retry_count = 3 if scenario == "mcp_retry_loop" else 1
    signals = get_signals()
    with signals.span("mcp.execute", {"mcp.tool.name": tool_name, "mcp.attempt_count": retry_count}):
        if retry_count >= 3:
            signals.mcp_retry_loops.add(1, {"tool": tool_name})
            signals.evidence("mcp_retry_loop", warning=True, route="/agent", tool=tool_name,
                             attempts=retry_count)
        for attempt in range(1, retry_count + 1):
            if attempt > 1:
                signals.mcp_retries.add(1, {"tool": tool_name})
            with signals.span("mcp.attempt", {"mcp.attempt": attempt}):
                tool_result = await execute_mcp_tool(tool_name, tool_payload)

    return {
        **result,
        "tool_name": tool_name,
        "tool_result": tool_result,
        "mcp_calls": retry_count,
        "prompt_version": version,
    }


# ---------------------------------------------------------
# Chaos profile administration
# ---------------------------------------------------------

@app.post("/admin/chaos")
async def set_chaos(request: ChaosRequest):
    global ACTIVE_CHAOS_PROFILE

    if request.profile not in VALID_CHAOS_PROFILES:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "Unknown chaos profile",
                "available_profiles": sorted(
                    profile for profile in VALID_CHAOS_PROFILES if profile
                ),
            },
        )

    ACTIVE_CHAOS_PROFILE = request.profile

    return {
        "active_profile": ACTIVE_CHAOS_PROFILE,
        "message": (
            "Chaos profile disabled"
            if ACTIVE_CHAOS_PROFILE is None
            else f"Chaos profile '{ACTIVE_CHAOS_PROFILE}' enabled"
        ),
    }
