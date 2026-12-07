"""Traces da aplicação, exportados por OTLP/HTTP para o OpenTelemetry Collector (ADR-0007).

Política de captura de conteúdo (ADR-0005), decidida numa configuração só, o APP_ENV:
- production: nenhum conteúdo (pergunta, mensagens enviadas ao modelo, resposta) vai para o trace;
- development: as mensagens enviadas ao modelo, a pergunta e a resposta vão, para o suporte investigar.
Em qualquer ambiente, CPF e salário são redigidos pelo Collector antes de chegar ao Jaeger.
"""

import json

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config

CAPTURE_CONTENT = config.APP_ENV == "development"


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV,
                                "app.capture_content": CAPTURE_CONTENT})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


def capture(span: trace.Span, key: str, value) -> None:
    """Grava conteúdo no span só quando o ambiente permite. Todo conteúdo passa por aqui."""
    if not CAPTURE_CONTENT:
        return
    if not isinstance(value, (str, bool, int, float)):
        value = json.dumps(value, ensure_ascii=False)
    span.set_attribute(key, value)


tracer = trace.get_tracer("assistant")
