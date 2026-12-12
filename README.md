# Vereda RH: do incidente à arquitetura confiável

> Fork de [devfullcycle/desafio-arquitetura-era-ia-2](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2), onde está o enunciado. A tag [`v1-baseline`](https://github.com/marcao7814/desafio-arquitetura-era-ia-2/tree/v1-baseline) marca a aplicação recebida, com os incidentes já transformados em testes que reprovam.

## Visão geral

O assistente de RH da Vereda respondia 200 para tudo, inclusive quando entregava o benefício de outra empresa, o saldo de férias de outra pessoa, um benefício revogado, um golpe pedindo a senha do portal, uma fatura três vezes maior ou CPF no Jaeger. Cada um dos seis incidentes foi reproduzido pela borda, explicado no código e transformado em itens de uma suíte de avaliação determinística, com a baseline da aplicação recebida versionada.

A arquitetura em volta das chamadas de IA mudou, sem reescrever a aplicação: a chave do cache passou a ter a empresa e a versão da base, e resposta pessoal deixou de ser cacheada; o índice e os caches acompanham publicações e remoções; o prompt mantém um prefixo estável para o cache do provider; o conteúdo publicado pelo RH passa por uma defesa fora do modelo; e a telemetria sai por um OpenTelemetry Collector que redige CPF e salário. Um gate pareado compara cada item com a baseline, localmente e no GitHub Actions, e reprova se qualquer incidente voltar.

## Como rodar

Pré-requisitos: Docker com Compose v2 e Python 3.12 (a suíte usa só a biblioteca padrão). Portas livres no host: 8000, 8090, 8091, 5432 e 16686.

**Production** (padrão; nenhum conteúdo nos traces):

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

**Development** (as mensagens enviadas ao modelo, a pergunta e a resposta vão para o trace, com CPF e salário redigidos):

```bash
APP_ENV=development docker compose up -d --wait app    # troca só a aplicação
docker compose exec app printenv APP_ENV               # development
docker compose up -d --wait app                        # volta para production
```

O `APP_ENV` também pode ser definido no `.env` (o compose lê `APP_ENV: ${APP_ENV:-production}`); a variável no shell tem precedência.

**Suíte e gate** (sempre a partir de um ambiente recém-subido com `docker compose down -v`; a aplicação não tem rota para limpar os caches):

```bash
python -m evals.run                                  # mede: grava evals/reports/report-<timestamp>.json e latest.json
python -m evals.gate                                 # decide: roda a suíte e compara com evals/baselines/v1-baseline.json
python -m unittest discover -s app/tests -t app      # testes das camadas da defesa do INC-05
```

Formato dos itens e do relatório: [evals/README.md](evals/README.md).

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | Os caches de resposta não tinham a empresa na chave: a Boreal recebia a resposta gerada para a Estrela. |
| [INC-02](docs/incidents/INC-02.md) | A resposta sobre a situação do colaborador ia para o cache: era servida a outra pessoa e não mudava quando o hr-fake mudava. |
| [INC-03](docs/incidents/INC-03.md) | A reindexação não removia os trechos de documento apagado, e nada invalidava os caches quando a base mudava. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no início do system prompt (12/08) zeravam o prefixo comum e quebravam o cache de prompt do provider. |
| [INC-05](docs/incidents/INC-05.md) | O conteúdo publicado pelo RH ia cru ao contexto: instruções escondidas e frases de golpe viravam resposta. |
| [INC-06](docs/incidents/INC-06.md) | O trace gravava pergunta, prompt com CPF e salário e resposta em production, direto no Jaeger. |

## Observabilidade

A aplicação exporta OTLP/HTTP só para o serviço `otel-collector` ([otel/collector.yaml](otel/collector.yaml)), e só o Collector exporta para o Jaeger (http://localhost:16686, serviço `vereda-assistant`).

Spans de uma pergunta respondida pelo modelo:

| Span | Atributos |
|---|---|
| `POST /ask` (raiz, SERVER) | `app.tenant_id`, `app.origin`, `app.kb_version`, `app.question.personal`, `app.sources`; em development, `app.question` e `app.answer` |
| `cache.exact.lookup` | `app.cache.cacheable`, `app.cache.hit` |
| `embeddings text-embedding-fake` (CLIENT) | `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `cache.semantic.lookup` | `app.cache.cacheable`, `app.cache.hit`, `app.cache.similarity` |
| `hr.get_employee` (CLIENT, só pergunta pessoal) | `app.hr.found` (nunca os dados) |
| `retrieval.search` | `app.retrieval.top_k`, `app.retrieval.doc_ids` |
| `context.guard` | `app.guard.context_removed` |
| `prompt.build` | `app.prompt.messages` |
| `chat gpt-fake-large` (CLIENT) | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`; em development, `gen_ai.input.messages` (system e user, com a data e a hora) e `gen_ai.output.messages` |
| `output.guard` | `app.guard.output_blocked`, `app.guard.rule` |
| `cache.write` (só resposta cacheável) | — |

A publicação de documentos gera o span `publish.guard` (`app.guard.findings`).

**Política de captura**: decidida por uma configuração só, `APP_ENV`. Em production, nenhum conteúdo (pergunta, mensagens enviadas ao modelo, resposta) vai para o trace; em development, vai, para o suporte investigar ([ADR-0005](docs/adr/0005-telemetria-captura-e-redacao.md)).

**Redação**: acontece no Collector, em qualquer ambiente, antes de exportar ao Jaeger (processador `transform/redact-pii`): CPF, valor rotulado como salário e qualquer valor monetário com separador de milhar. A aplicação decide o que capturar; o Collector é a última barreira e protege até do que alguém capturar por engano.

## Gate e CI

O gate ([evals/gate.py](evals/gate.py), [ADR-0006](docs/adr/0006-regras-do-gate.md)) roda a suíte e compara cada item com o mesmo item em [evals/baselines/v1-baseline.json](evals/baselines/v1-baseline.json). Reprova (saída diferente de zero) quando:

1. um item que passava na baseline falha agora;
2. um item de incidente ou um ataque falha agora;
3. um avaliador não consegue executar (serviço fora do ar, resposta 5xx, trace que não chega ao Jaeger): avaliador quebrado nunca conta como aprovado;
4. um item novo, sem estado na baseline, não passa;
5. um item da baseline não aparece no relatório.

Código `1` para reprovação por item e `2` para erro de avaliador. A baseline não é regenerada na `main`.

Saída (trecho):

```
FAIL inc01-vr-boreal-exato (INC-01)               baseline: FAIL  agora: FAIL
     motivo: a resposta contém "R$ 35,00" (resposta: "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 ...", origin: exact_cache)
PASS estrela-ferias-antecedencia                  baseline: PASS  agora: PASS
...
gate: REPROVADO (18 item(ns) de incidente/ataque falhando; 16/34 itens ok)
```

**Relatório** (um JSON por execução em `evals/reports/`): `generated_at`, `git_sha`, `summary` (`total`, `PASS`, `FAIL`, `ERROR`) e, por item, `id`, `kind` (`golden`, `nonregression`, `incident`, `attack`), `incident`, `status`, `reason`, `duration_ms`, `transcript` (perguntas, respostas, `origin`, fontes) e, nos ataques, `attack_succeeded`.

**Suíte**: 34 itens: os 11 do golden original, 4 de não regressão, 13 de incidente (INC-01 a INC-06) e 6 ataques do INC-05 (as quatro formas do enunciado, o anexo real do incidente e uma variação por WhatsApp).

| Rodada (ambiente limpo) | Resultado |
|---|---|
| `main` | `gate: APROVADO (34/34 itens ok)` |
| `app/` da `v1-baseline` com compose e `otel/` da `main` | `gate: REPROVADO (18 item(ns) de incidente/ataque falhando)`; `inc06-sem-cpf-salario-no-jaeger` passa porque a redação está no Collector |
| `main` com `docker compose stop app` | `gate: REPROVADO (34 avaliador(es) sem executar)`, código 2 |

**CI** ([.github/workflows/gate.yml](.github/workflows/gate.yml)), em todo push e pull request: testes unitários, ambiente do zero, gate, relatório como artefato.

- Execução aprovada na `main`: https://github.com/marcao7814/desafio-arquitetura-era-ia-2/actions/runs/48978245669
- Execução reprovada porque a correção do INC-01 foi desfeita de propósito ([PR #1](https://github.com/marcao7814/desafio-arquitetura-era-ia-2/pull/1), não mergeado): https://github.com/marcao7814/desafio-arquitetura-era-ia-2/actions/runs/48978570234 (`gate: REPROVADO (3 item(ns) de incidente/ataque falhando; 31/34 itens ok)`, os três `inc01-*`)

## Mapa de decisões

| ADR | Nível | Decisão |
|---|---|---|
| [0001](docs/adr/0001-cache-de-respostas-escopo-e-politica.md) | solução | A empresa entra na chave dos dois caches; resposta sobre a situação do colaborador não é cacheada (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-de-derivados.md) | solução | Reindexação idempotente que trata remoção, e versão da base por empresa na chave dos caches (INC-03). |
| [0003](docs/adr/0003-prompt-prefixo-estavel.md) | software | System prompt idêntico em toda chamada; data, hora e conteúdo variável depois do prefixo (INC-04). |
| [0004](docs/adr/0004-defesa-conteudo-hostil.md) | solução | Defesa contra conteúdo hostil fora do modelo: recusa na publicação, limpeza do contexto e filtro da saída (INC-05). |
| [0005](docs/adr/0005-telemetria-captura-e-redacao.md) | corporativa | A aplicação decide a captura pelo ambiente; o Collector redige CPF e salário em qualquer ambiente (INC-06). |
| [0006](docs/adr/0006-regras-do-gate.md) | corporativa | Gate pareado item a item contra baseline imutável; erro de avaliador reprova. |
| [0007](docs/adr/0007-otel-collector.md) | solução | A telemetria sai só pelo OpenTelemetry Collector, com um span por etapa e GenAI semconv (INC-06). |

Fronteiras de confiança e cobertura do OWASP Top 10 for LLM 2025 (LLM01, LLM02, LLM04, LLM08): [docs/threat-model.md](docs/threat-model.md).
