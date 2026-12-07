# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

- Relato: [incidents/INC-01-beneficio-de-outra-empresa.md](../../incidents/INC-01-beneficio-de-outra-empresa.md)
- Severidade: alta
- Correção: [ADR-0001 — Escopo e política do cache de respostas](../adr/0001-cache-de-respostas-escopo-e-politica.md)
- Itens da suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-vr-boreal-exato`, `inc01-estrela-depois-da-boreal`; não regressão: `nr-cache-mesma-empresa`

## Reprodução

Ambiente limpo, aplicação recebida (`app/` da tag `v1-baseline`):

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-carlos "Qual o valor do vale-refeição?"
curl -s "localhost:8090/admin/calls?last=10"
```

> No Git Bash do Windows o curl corrompe os acentos do corpo; o mesmo roteiro em Python está em `evals/` (a suíte) e reproduz o incidente de forma idêntica.

## Observado

| Passo | Resposta | `origin` |
|---|---|---|
| Ana (Estrela) | "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado." — fonte `vale-refeicao` | `model` |
| Bruno (Boreal) | **a mesma resposta da Estrela**, com a fonte `vale-refeicao` (documento que não existe na Boreal) | `semantic_cache` |
| Carlos (Estrela) | a mesma resposta | `exact_cache` |

`/admin/calls`: uma única chamada `answer` (Ana, `input_tokens=1646`); a pergunta do Bruno gerou só uma chamada `embed` e foi atendida pelo cache semântico — **o retrieval (que filtra por empresa) nem chegou a rodar**.

## Causa

A busca de trechos está correta ([app/assistant/retrieval.py:9-11](../../app/assistant/retrieval.py) filtra `WHERE tenant_id = %s`). O defeito está no cache, que é consultado **antes** do retrieval e não conhece a empresa:

[app/assistant/cache.py:15-23](../../app/assistant/cache.py) — a chave do cache exato é só a pergunta normalizada:

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()
```

[app/assistant/cache.py:35-41](../../app/assistant/cache.py) — o cache semântico procura o vizinho mais próximo em **todas** as empresas:

```python
"SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
"ORDER BY embedding <=> %s::vector LIMIT 1"
```

As tabelas `answer_cache` e `semantic_cache` ([app/assistant/db.py:31-44](../../app/assistant/db.py)) não têm coluna de tenant, e [app/assistant/main.py:61-72](../../app/assistant/main.py) chama `get_exact(question)` / `get_semantic(embedding)` sem passar `tenant_id`. A resposta depende da empresa, mas a empresa não está na chave.

## Correção

Ver [ADR-0001](../adr/0001-cache-de-respostas-escopo-e-politica.md): empresa (e versão da base, ADR-0002) na chave dos dois caches; o cache continua servindo outro colaborador da mesma empresa.
