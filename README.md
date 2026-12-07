# Vereda RH: do incidente à arquitetura confiável

> Fork de [devfullcycle/desafio-arquitetura-era-ia-2](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2), onde está o enunciado.
> **Estado atual: tag `v1-baseline`.** A aplicação em `app/` ainda é a recebida: os seis incidentes foram diagnosticados e viraram itens de teste que reprovam. As correções, a telemetria pelo Collector e o gate no CI vêm nos próximos commits.

## Visão geral

O assistente de RH da Vereda responde 200 para tudo, inclusive quando entrega o benefício de outra empresa, o saldo de férias de outra pessoa, um benefício revogado, um golpe pedindo senha ou quando grava CPF no Jaeger. Este repositório transforma cada um dos seis incidentes em um fato observável (resposta, `origin`, `/admin/calls`, Jaeger), um item de teste versionado e uma decisão de arquitetura registrada, e protege tudo com um gate pareado contra a baseline da aplicação recebida.

## Como rodar

Pré-requisitos: Docker com Compose v2 e Python 3.12 (a suíte usa só a biblioteca padrão). Portas livres: 8000, 8090, 8091, 5432 e 16686.

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

Suíte de avaliação e gate (sempre a partir de um ambiente recém-subido com `docker compose down -v`):

```bash
python -m evals.run     # roda a suíte e grava evals/reports/report-<timestamp>.json (+ latest.json)
python -m evals.gate    # roda a suíte e compara item a item com evals/baselines/v1-baseline.json
```

Formato dos itens, do relatório e regras do gate: [evals/README.md](evals/README.md).

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | Os caches de resposta não têm a empresa na chave: a Boreal recebe a resposta gerada para a Estrela. |
| [INC-02](docs/incidents/INC-02.md) | Resposta sobre a situação do próprio colaborador vai para o cache e é servida a outra pessoa, e não muda quando o hr-fake muda. |
| [INC-03](docs/incidents/INC-03.md) | A reindexação não remove os trechos de documento apagado, e nada invalida os caches quando a base muda. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no início do system prompt (12/08) zeram o prefixo em comum e quebram o cache de prompt do provider. |
| [INC-05](docs/incidents/INC-05.md) | Conteúdo publicado pelo RH vai cru ao contexto: instruções escondidas e frases de golpe viram resposta. |
| [INC-06](docs/incidents/INC-06.md) | O trace grava pergunta, prompt com CPF e salário e resposta em production, direto no Jaeger. |

## Baseline

[evals/baselines/v1-baseline.json](evals/baselines/v1-baseline.json): rodada da aplicação recebida a partir de um ambiente limpo. 34 itens: os 11 do golden e 4 de não regressão passam; os 13 itens de incidente e os 6 ataques do INC-05 falham.
