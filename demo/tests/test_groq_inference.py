import json

import httpx
import pytest
from fastapi import HTTPException

from demo import groq_inference


def mock_groq(monkeypatch, handler):
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-key")
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        groq_inference.httpx,
        "AsyncClient",
        lambda **options: real_client(transport=httpx.MockTransport(handler), **options),
    )


async def test_groq_stream_measures_first_content_and_reads_reported_usage(monkeypatch):
    chunks = [
        {"choices": [{"delta": {"role": "assistant"}}]},
        {"choices": [{"delta": {"content": "Refunds "}}]},
        {"choices": [{"delta": {"content": "take 5-7 days."}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 41, "completion_tokens": 12}},
    ]

    def reply(request):
        assert request.url == groq_inference.GROQ_URL
        assert request.headers["authorization"] == "Bearer synthetic-key"
        payload = json.loads(request.content)
        assert payload["stream"] is True
        assert payload["messages"][0]["content"] == "Refund [EMAIL] [PHONE] [PAN]"
        content = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
        return httpx.Response(200, text=content + "data: [DONE]\n\n")

    mock_groq(monkeypatch, reply)

    result = await groq_inference.infer_with_groq("Refund demo@example.test +91-9876543210 ABCDE1234F")

    assert result.answer == "Refunds take 5-7 days."
    assert result.ttft_ms is not None and result.ttft_ms > 0
    assert (result.input_tokens, result.output_tokens) == (41, 12)
    assert result.finish_reason == "stop"


@pytest.mark.parametrize(("remote_status", "local_status"), [(429, 429), (401, 502)])
async def test_groq_errors_exclude_provider_body(monkeypatch, remote_status, local_status):
    mock_groq(monkeypatch, lambda _: httpx.Response(remote_status, text="private provider error"))

    with pytest.raises(HTTPException) as failure:
        await groq_inference.infer_with_groq("Refund policy")

    assert failure.value.status_code == local_status
    assert "private provider error" not in failure.value.detail


async def test_unterminated_groq_stream_is_an_error(monkeypatch):
    mock_groq(monkeypatch, lambda _: httpx.Response(200, text="data: {}\n\n"))

    with pytest.raises(HTTPException) as failure:
        await groq_inference.infer_with_groq("Refund policy")

    assert failure.value.status_code == 502
