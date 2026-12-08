from urllib.parse import urlparse

import httpx
from opentelemetry.trace import SpanKind

from . import config, telemetry

_client = httpx.Client(
    base_url=config.PROVIDER_BASE_URL,
    headers={"Authorization": f"Bearer {config.PROVIDER_API_KEY}"},
    timeout=20.0,
)

_PROVIDER = urlparse(config.PROVIDER_BASE_URL)


def _genai_span(operation: str, model: str):
    """Span de chamada ao provider segundo as OpenTelemetry GenAI semantic conventions."""
    return telemetry.tracer.start_as_current_span(f"{operation} {model}", kind=SpanKind.CLIENT)


def _common_attributes(span, operation: str, model: str) -> None:
    span.set_attribute("gen_ai.operation.name", operation)
    span.set_attribute("gen_ai.provider.name", "openai")
    span.set_attribute("gen_ai.request.model", model)
    span.set_attribute("server.address", _PROVIDER.hostname or "")
    if _PROVIDER.port:
        span.set_attribute("server.port", _PROVIDER.port)


def _messages_for_trace(messages: list[dict]) -> list[dict]:
    return [{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages]


def chat(messages: list[dict]) -> tuple[str, dict]:
    """Devolve o texto gerado e o objeto usage do provider."""
    with _genai_span("chat", config.CHAT_MODEL) as span:
        _common_attributes(span, "chat", config.CHAT_MODEL)
        telemetry.capture(span, "gen_ai.input.messages", _messages_for_trace(messages))
        response = _client.post("/chat/completions", json={"model": config.CHAT_MODEL, "messages": messages})
        response.raise_for_status()
        body = response.json()
        usage = body.get("usage", {})
        text = body["choices"][0]["message"]["content"]

        span.set_attribute("gen_ai.response.model", body.get("model", config.CHAT_MODEL))
        if body.get("id"):
            span.set_attribute("gen_ai.response.id", body["id"])
        finish = body["choices"][0].get("finish_reason")
        if finish:
            span.set_attribute("gen_ai.response.finish_reasons", [finish])
        span.set_attribute("gen_ai.usage.input_tokens", usage.get("prompt_tokens", 0))
        span.set_attribute("gen_ai.usage.output_tokens", usage.get("completion_tokens", 0))
        span.set_attribute("gen_ai.usage.cache_read.input_tokens",
                           (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0))
        telemetry.capture(span, "gen_ai.output.messages",
                          [{"role": "assistant", "parts": [{"type": "text", "content": text}]}])
        return text, usage


def embed(texts: list[str]) -> list[list[float]]:
    with _genai_span("embeddings", config.EMBEDDING_MODEL) as span:
        _common_attributes(span, "embeddings", config.EMBEDDING_MODEL)
        response = _client.post("/embeddings", json={"model": config.EMBEDDING_MODEL, "input": texts})
        response.raise_for_status()
        body = response.json()
        span.set_attribute("gen_ai.usage.input_tokens", (body.get("usage") or {}).get("prompt_tokens", 0))
        data = sorted(body["data"], key=lambda item: item["index"])
        return [item["embedding"] for item in data]
