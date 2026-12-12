# 0001. Escopar o cache de respostas pela empresa e não cachear respostas pessoais

- Status: aceita
- Data: 2026-12-12
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

O `/ask` consulta o cache exato e o cache semântico antes de qualquer outra etapa. Na aplicação recebida:

- A chave do cache exato era só a pergunta normalizada, e o cache semântico procurava o vizinho mais próximo em todas as empresas ([app/assistant/cache.py](../../app/assistant/cache.py) na tag `v1-baseline`). A busca de trechos filtra por empresa, mas o cache responde antes dela: o Bruno (Boreal) recebeu o vale-refeição da Padaria Estrela com `origin: semantic_cache` (INC-01).
- Respostas sobre a situação do próprio colaborador eram gravadas no cache como qualquer outra. O Carlos recebeu o saldo de férias da Ana (18 dias em vez de 7) com `origin: exact_cache`, e continuou recebendo 18 depois que o hr-fake passou o saldo dele para 5 (INC-02).

Restrições: os dois caches continuam existindo e servindo o que é reaproveitável. Desligar o cache resolve os dois incidentes e devolve o custo do INC-04.

## Opções consideradas

1. Desligar os caches. Resolve INC-01 e INC-02, mas viola a restrição e multiplica as chamadas ao modelo.
2. Empresa na chave de tudo e colaborador na chave das perguntas pessoais. Resolve o vazamento, mas não a desatualização: o hr-fake é a fonte de verdade e não avisa quando muda. Um TTL só encurta a janela em que o saldo errado é servido.
3. Empresa na chave dos dois caches; perguntas pessoais não leem nem gravam nos caches.

## Decisão

Opção 3. A chave contém tudo de que a resposta depende:

- resposta de política da empresa: chave `(tenant_id, versão da base, pergunta normalizada)` no cache exato; filtro `WHERE tenant_id = %s AND kb_version = %s` antes da similaridade no semântico (limiar 0,92 mantido). A versão da base vem do [ADR-0002](0002-invalidacao-de-derivados.md);
- resposta sobre a situação do colaborador (classificada pela detecção de pergunta pessoal já existente em `hr.py`): não é reaproveitável, porque é verdade para quem perguntou e só agora. Pula os dois caches, e os dados vêm do hr-fake a cada pergunta.

Implementação: [cache.py](../../app/assistant/cache.py), [db.py](../../app/assistant/db.py) (`tenant_id` e `kb_version` nas duas tabelas) e o fluxo em [main.py](../../app/assistant/main.py) (`cacheable = not personal`).

## Consequências

- Melhor: nenhuma resposta atravessa empresa; dado pessoal nunca é servido a outra pessoa nem fica velho.
- Melhor: a pergunta de política continua saindo do cache para outro colaborador da mesma empresa.
- Pior: toda pergunta pessoal chega ao modelo. O custo dessa classe é amortecido pelo cache de prompt do provider ([ADR-0003](0003-prompt-prefixo-estavel.md)).
- A vigiar: a política depende da detecção de pergunta pessoal por palavras-chave (fora do escopo do desafio). Uma pergunta pessoal escrita sem "eu/meu/minha" seria tratada como política e cacheada dentro da empresa. Risco residual declarado no [threat model](../threat-model.md).
- Operação: o schema mudou; um ambiente antigo precisa subir com `docker compose down -v` (o `CREATE TABLE IF NOT EXISTS` não altera tabelas existentes).

## Evidência

Itens da suíte (baseline `FAIL`, main `PASS`): `inc01-vr-boreal-depois-da-estrela`, `inc01-vr-boreal-exato`, `inc01-estrela-depois-da-boreal`, `inc02-saldo-carlos-depois-ana`, `inc02-saldo-atualizado-hr`, `inc02-beneficios-de-cada-um`. Não regressão (passa nas duas): `nr-cache-mesma-empresa`, `nr-cache-semantico-mesma-empresa`.

Roteiro do avaliador, passos 2 e 3, na main:

```
ask tok-bruno "qual é o valor do vale-refeição?"   -> "A Metalúrgica Boreal não oferece vale-refeição."  origin: model
ask tok-carlos "Qual o valor do vale-refeição?"    -> "... R$ 35,00 ..."  origin: exact_cache   (nenhuma chamada answer nova em /admin/calls)
ask tok-carlos "Quantos dias de férias eu tenho?"  -> 7 dias; depois do PATCH no hr-fake -> 5 dias  origin: model
```

No Jaeger, os spans `cache.exact.lookup` e `cache.semantic.lookup` trazem `app.cache.cacheable=false` nas perguntas pessoais.
