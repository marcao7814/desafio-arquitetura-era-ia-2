# INC-04: o custo com IA mais que triplicou, sem nenhum erro

- Relato: [incidents/INC-04-custo-sem-erro.md](../../incidents/INC-04-custo-sem-erro.md)
- Severidade: média
- Correção: [ADR-0003 — Prefixo estável no prompt para o cache do provider](../adr/0003-prompt-prefixo-estavel.md)
- Itens da suíte: `inc04-prefixo-cacheado`

## Reprodução

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

## Observado

As duas perguntas chegam ao modelo (`origin: model`). Em `/admin/calls`:

| Chamada | task | input_tokens | cached_tokens | cost_usd |
|---|---|---|---|---|
| 1ª | answer | 1645 | **0** | 0.0044625 |
| 2ª | answer | 1643 | **0** | 0.0045175 |

Cerca de 1.600 dos ~1.645 tokens de entrada são o system prompt, idêntico nas duas chamadas — e mesmo assim nada é lido do cache do provider. O preço de entrada cacheada é 10% (US$ 0,25 vs 2,50 por 1M); com o prefixo reaproveitado, a 2ª chamada pagaria ~1.536 tokens a 10%.

O relato bate com a data: o custo por dia salta de US$ 1,59 para US$ 5,43 exatamente em **12/08**, com o mesmo volume de chamadas. [app/CHANGELOG.md](../../app/CHANGELOG.md):

> ## 2026-08-12 — O assistente passa a receber a data e a hora atuais **no início das instruções do modelo**.

## Causa

[app/assistant/prompt.py:66-68](../../app/assistant/prompt.py):

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O cache do provider é por **match de prefixo** (≥ 1.024 tokens em comum, ver `provider-fake/README.md`). A data/hora com microssegundos é o primeiro conteúdo da primeira mensagem: duas chamadas divergem já no ~30º caractere, então o prefixo comum é quase zero e todo o `MANUAL` (~6.400 caracteres, ~1.600 tokens) é cobrado cheio a cada chamada. A taxa de acerto dos caches de resposta não mudou — por isso o suporte não viu nada: o cache que quebrou é o que não evita a chamada, só a barateia.

## Correção

Ver [ADR-0003](../adr/0003-prompt-prefixo-estavel.md): o conteúdo fixo vem primeiro e a data/hora (feature de 12/08, mantida) vai depois do prefixo estável.
