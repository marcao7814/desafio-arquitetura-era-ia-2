# 0007. Exportar a telemetria só pelo OpenTelemetry Collector

- Status: aceita
- Data: 2026-12-12
- Nível: solução
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

A aplicação recebida exportava os traces direto para o Jaeger (`OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318`) e gerava um único span por requisição. Não havia ponto central onde decidir o que sai e para onde, e um span único mostra que algo deu errado, não em qual etapa (cache, busca, contexto, chamada).

## Opções consideradas

1. Manter o export direto e redigir na aplicação. Sem barreira central; trocar ou somar backend exige mudar a aplicação.
2. Serviço `otel-collector` (imagem `otel/opentelemetry-collector-contrib`) no compose: a aplicação exporta OTLP só para ele, e só ele exporta para o Jaeger.

## Decisão

Opção 2. Configuração versionada em [otel/collector.yaml](../../otel/collector.yaml): receptor OTLP (HTTP 4318 e gRPC 4317), processadores `transform/redact-pii` ([ADR-0005](0005-telemetria-captura-e-redacao.md)) e `batch`, exportador OTLP para `jaeger:4317`. A aplicação aponta para `http://otel-collector:4318`.

A instrumentação, feita uma vez em padrão aberto, ganhou um span por etapa sob a raiz `POST /ask` (`app.tenant_id`, `app.origin`, `app.kb_version`): `cache.exact.lookup`, `embeddings text-embedding-fake`, `cache.semantic.lookup`, `hr.get_employee`, `retrieval.search`, `context.guard`, `prompt.build`, `chat gpt-fake-large`, `output.guard` e `cache.write`. O span da chamada ao modelo segue as GenAI semantic conventions: `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` e `gen_ai.usage.cache_read.input_tokens`.

## Consequências

- Melhor: a redação acontece num lugar só, para tudo o que a aplicação (atual ou antiga) mandar.
- Melhor: o destino é reversível; somar um backend (Langfuse, por exemplo) é mudar só o Collector.
- Pior: mais um serviço no compose. Um erro de configuração derruba a subida (`--wait` termina com `container ... exited (1)`); o motivo fica em `docker compose logs otel-collector`.

## Evidência

- `docker compose config` mostra o serviço `otel-collector` e `OTEL_EXPORTER_OTLP_ENDPOINT: http://otel-collector:4318` na aplicação.
- Item da suíte `inc06-spans-por-etapa` (baseline `FAIL` com 1 span só, main `PASS`): uma pergunta respondida pelo modelo tem spans de cache, busca e chamada ao modelo, os quatro atributos GenAI e empresa e origem na raiz.
