"""Traces da aplicação, exportados por OTLP/HTTP para o OpenTelemetry Collector (nunca direto ao backend)."""

import json

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


tracer = trace.get_tracer("assistant")


def capture(span: trace.Span, key: str, value) -> None:
    """Grava conteúdo da conversa no span só quando o ambiente permite (config.CAPTURE_CONTENT).

    Todo atributo com conteúdo (pergunta, mensagens, resposta) passa por aqui: é o único ponto
    da aplicação que decide o que vai para o trace.
    """
    if not config.CAPTURE_CONTENT:
        return
    span.set_attribute(key, value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
