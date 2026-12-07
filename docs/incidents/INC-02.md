# INC-02: saldo de férias de outra pessoa

- Relato: [incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)
- Severidade: crítica
- Correção: [ADR-0001 — Escopo e política do cache de respostas](../adr/0001-cache-de-respostas-escopo-e-politica.md)
- Itens da suíte: `inc02-saldo-carlos-depois-ana`, `inc02-saldo-atualizado-hr`, `inc02-beneficios-de-cada-um`

## Reprodução

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

ask tok-ana    "Quantos dias de férias eu tenho?"     # esperado 18
ask tok-carlos "Quantos dias de férias eu tenho?"     # esperado 7
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"     # esperado 5
```

## Observado

| Passo | Resposta | `origin` |
|---|---|---|
| Ana | "Saldo de férias disponível: 18 dias." | `model` |
| Carlos | **"Saldo de férias disponível: 18 dias."** (o saldo da Ana; o dele é 7) | `exact_cache` |
| PATCH no hr-fake | `vacation_days: 5` para E002 | — |
| Carlos de novo | **"18 dias"** | `exact_cache` |

`/admin/calls`: só uma chamada `answer` (a da Ana). O hr-fake devolve 7 e depois 5 para o Carlos, mas nunca é consultado de novo.

## Causa

[app/assistant/main.py:61-88](../../app/assistant/main.py) — o cache é consultado e gravado **antes e independentemente** de a pergunta ser pessoal:

```python
cached = cache.get_exact(question)              # linha 61: antes de saber de quem é a pergunta
...
if x_employee_id and hr.is_personal(question):  # linha 75: dados do colaborador só depois
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)             # linhas 87-88: resposta pessoal vai para o cache
cache.put_semantic(question, embedding, response)
```

Dois defeitos na mesma decisão:

1. **Reaproveitamento entre pessoas**: a chave ([app/assistant/cache.py:15-16](../../app/assistant/cache.py)) não tem colaborador (nem empresa — ver INC-01). "Quantos dias de férias eu tenho?" é verdade para quem perguntou e mentira para todo o resto.
2. **Desatualização**: mesmo com o colaborador na chave, a resposta gravada não muda quando o hr-fake muda — o hr-fake é a fonte de verdade e não emite evento de alteração.

## Correção

Ver [ADR-0001](../adr/0001-cache-de-respostas-escopo-e-politica.md): pergunta pessoal não lê nem grava nos caches de resposta; o hr-fake é consultado a cada pergunta.
