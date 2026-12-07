# INC-03: benefício revogado continua sendo oferecido

- Relato: [incidents/INC-03-politica-revogada.md](../../incidents/INC-03-politica-revogada.md)
- Severidade: alta
- Correção: [ADR-0002 — Invalidação de derivados quando a base muda](../adr/0002-invalidacao-de-derivados.md)
- Itens da suíte: `inc03-revogado-pergunta-repetida`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada`

## Reprodução

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"              # pergunta já feita
ask tok-ana "Como funciona o auxílio academia da empresa?"      # pergunta nova
docker compose exec -T postgres psql -U vereda -d vereda \
  -c "SELECT tenant_id, doc_id, count(*) FROM chunks GROUP BY 1,2 ORDER BY 1,2;"

# documento alterado
ask tok-bruno "Qual o valor do auxílio home office?"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-boreal" -H "Content-Type: application/json" \
  -d '{"doc_id": "home-office", "title": "Trabalho híbrido", "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}'
ask tok-daniela "Qual o valor do auxílio home office?"
```

## Observado

| Passo | Resposta | `origin` |
|---|---|---|
| Ana, antes da remoção | "O auxílio academia é de R$ 80,00 por mês…" — fonte `auxilio-academia` | `model` |
| DELETE | `{"doc_id": "auxilio-academia", "reindex": {"indexed": [], "unchanged": ["ferias", "home-office", "plano-saude", "vale-refeicao"]}}` | — |
| Carlos, pergunta repetida | **R$ 80,00**, fonte `auxilio-academia` | `exact_cache` |
| Ana, pergunta nova | **R$ 80,00**, fonte `auxilio-academia` | **`model`** |
| Bruno, home office | R$ 150,00 | `model` |
| Publicação da nova versão (R$ 200,00) | `indexed: ["home-office"]` | — |
| Daniela, mesma pergunta | **R$ 150,00** (versão antiga) | `exact_cache` |

Banco depois do DELETE — o documento sumiu de `documents`, mas os trechos continuam no índice:

```
 tenant_id |      doc_id      | count
-----------+------------------+-------
 estrela   | auxilio-academia |     2      <- órfãos
 estrela   | ferias           |     4
 ...
```

## Causa

Duas metades:

**1. O índice não trata remoção.** [app/assistant/knowledge.py:78-103](../../app/assistant/knowledge.py) — `reindex` percorre só os documentos que **existem** em `documents` e reindexa os alterados; um `doc_id` que tem trechos em `chunks` mas não está mais em `documents` nunca é visitado:

```python
documents = conn.execute("SELECT doc_id, ... FROM documents WHERE tenant_id = %s", ...)
indexed = {r[0]: r[1] for r in conn.execute("SELECT DISTINCT doc_id, doc_hash FROM chunks ...")}
for doc_id, title, content, doc_hash in documents:      # o removido não está aqui
    ...
```

E [app/assistant/knowledge.py:64-68](../../app/assistant/knowledge.py) (`delete_document`) só apaga a linha de `documents`. Por isso a pergunta **nova** chega ao modelo com o trecho revogado no contexto (`origin: model`).

**2. Os derivados da base não são invalidados.** Nada em `upsert_document`, `delete_document` ou `reindex` toca `answer_cache`/`semantic_cache` ([app/assistant/cache.py](../../app/assistant/cache.py)). A pergunta **repetida** e a pergunta sobre o documento **alterado** continuam saindo do cache com o conteúdo antigo.

## Correção

Ver [ADR-0002](../adr/0002-invalidacao-de-derivados.md): remoção apaga os trechos do documento, reindexação limpa órfãos, e uma versão da base por empresa entra na chave dos caches (publicar ou remover incrementa a versão).
