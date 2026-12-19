"""Convert application outcomes to bounded telemetry dimensions."""

from time import perf_counter
from typing import Any

from opentelemetry import trace

from llm_obs.pricing import compute_cost
from llm_obs.privacy import redact_pii

from .quality import answer_verdict, retrieval_verdict
from .telemetry import FINISH_REASONS, MODEL_MODES, get_signals, route_label


def dimensions(version: str, mode: str) -> dict[str, str]:
    return {
        "route": route_label.get(),
        "prompt_version": version,
        "model_mode": mode if mode in MODEL_MODES else "unknown",
    }


def record_retrieval(
    question: str, documents: list[dict[str, str]], version: str, mode: str
) -> str:
    verdict = retrieval_verdict(question, documents)
    fields = dimensions(version, mode)
    signals = get_signals()
    trace.get_current_span().set_attributes({
        "retrieval.result_count": len(documents), "evalguard.retrieval.verdict": verdict,
    })
    signals.quality.add(1, {**fields, "check": "retrieval", "verdict": verdict})
    if verdict == "poor":
        signals.evidence("retrieval_evaluated", warning=True, **fields, verdict=verdict,
                         result_count=len(documents))
    return verdict


def record_answer(
    question: str, documents: list[dict[str, str]], answer: str, version: str, mode: str
) -> str:
    verdict = answer_verdict(question, documents, answer)
    fields = dimensions(version, mode)
    signals = get_signals()
    with signals.span("answer.evaluate", {"evalguard.answer.verdict": verdict, **fields}):
        signals.quality.add(1, {**fields, "check": "answer", "verdict": verdict})
        if verdict in {"empty", "ungrounded"}:
            signals.evidence("answer_evaluated", warning=True, **fields, verdict=verdict)
    return verdict


def record_inference(
    result: dict[str, Any], version: str, mode: str, started: float, fx_rate: float
) -> None:
    signals = get_signals()
    span = trace.get_current_span()
    fields = dimensions(version, mode)
    elapsed = perf_counter() - started
    result["inference_ms"] = round(elapsed * 1000, 2)
    signals.inference_duration.record(elapsed, {**fields, "outcome": "ok"})

    ttft = result.get("ttft_ms")
    if ttft is not None:
        signals.ttft.record(ttft / 1000, fields)
        span.set_attribute("evalguard.ttft_seconds", ttft / 1000)

    model = result.get("model_id", mode)
    span.set_attribute("gen_ai.response.model", redact_pii(model))
    reason = result.get("finish_reason")
    if reason in FINISH_REASONS:
        span.set_attribute("gen_ai.response.finish_reasons", [reason])

    input_tokens = result.get("input_tokens")
    output_tokens = result.get("output_tokens")
    usage_source = "simulated" if mode == "mock" else "provider"
    span.set_attribute("evalguard.token_source", usage_source)
    for direction, count in (("input", input_tokens), ("output", output_tokens)):
        if isinstance(count, int) and count >= 0:
            span.set_attribute(f"gen_ai.usage.{direction}_tokens", count)
            signals.tokens.add(count, {**fields, "direction": direction, "source": usage_source})

    if input_tokens is None or output_tokens is None:
        return
    price_model = "gpt-4o-mini" if mode == "mock" else model
    cost = compute_cost(price_model, input_tokens, output_tokens)
    if cost is None:
        return
    result.update(cost_usd=cost, cost_inr=cost * fx_rate)
    estimate_type = "modeled_mock" if mode == "mock" else "published_price"
    span.set_attribute("evalguard.estimated_cost_usd", cost)
    span.set_attribute("evalguard.cost_estimate_type", estimate_type)
    signals.cost_usd.add(cost, {**fields, "estimate_type": estimate_type})
    signals.cost_inr.add(cost * fx_rate, {**fields, "estimate_type": estimate_type})
