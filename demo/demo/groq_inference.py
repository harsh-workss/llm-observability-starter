"""Read a Groq Cloud chat stream while measuring its first visible content."""

import json
import os
from dataclasses import dataclass
from time import perf_counter
from typing import Any

import httpx
from fastapi import HTTPException

from llm_obs.privacy import redact_pii

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"


@dataclass(frozen=True)
class GroqCompletion:
    answer: str
    model: str
    ttft_ms: float | None
    input_tokens: int | None
    output_tokens: int | None
    finish_reason: str | None


def groq_model() -> str:
    return os.getenv("GROQ_MODEL", DEFAULT_GROQ_MODEL)


async def infer_with_groq(prompt: str) -> GroqCompletion:
    key = os.getenv("GROQ_API_KEY")
    if not key:
        raise HTTPException(503, "GROQ_API_KEY is required when LLM_MODE=groq")

    model = groq_model()
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": redact_pii(prompt)}],
        "stream": True,
        "stream_options": {"include_usage": True},
        "temperature": 0,
        "max_completion_tokens": 512,
    }
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            started = perf_counter()
            async with client.stream(
                "POST", GROQ_URL, headers={"Authorization": f"Bearer {key}"}, json=payload
            ) as response:
                if response.status_code == 429:
                    raise HTTPException(429, "Groq rate limit reached")
                response.raise_for_status()
                return await _read_completion(response, model, started)
    except httpx.TimeoutException:
        raise HTTPException(504, "Groq inference timed out") from None
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        raise HTTPException(502, "Groq inference failed") from None


async def _read_completion(
    response: httpx.Response, model: str, started: float
) -> GroqCompletion:
    parts: list[str] = []
    usage: dict[str, Any] = {}
    first_content_ms = None
    finish_reason = None
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        data = line.removeprefix("data:").strip()
        if data == "[DONE]":
            return GroqCompletion(
                "".join(parts), model, first_content_ms, usage.get("prompt_tokens"),
                usage.get("completion_tokens"), finish_reason,
            )
        chunk = json.loads(data)
        usage = chunk.get("usage") or (chunk.get("x_groq") or {}).get("usage") or usage
        choices = chunk.get("choices") or []
        if choices:
            choice = choices[0]
            finish_reason = choice.get("finish_reason") or finish_reason
            content = (choice.get("delta") or {}).get("content")
            if content:
                if first_content_ms is None:
                    first_content_ms = (perf_counter() - started) * 1000
                parts.append(content)
    raise ValueError("Incomplete Groq stream")
