# 0002. Versionar a base de cada empresa e invalidar os derivados quando ela muda

- Status: aceita
- Data: 2026-12-12
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

O índice de um RAG e as respostas guardadas nos caches são estado derivado dos documentos. Depois que o RH da Estrela removeu o `auxilio-academia`:

- a pergunta nova chegava ao modelo com o trecho revogado no contexto (`origin: model`, R$ 80,00): o `reindex` percorria só os documentos existentes, e os 2 trechos do documento removido ficavam órfãos na tabela `chunks`;
- a pergunta repetida vinha do cache (`origin: exact_cache`, R$ 80,00): nada invalidava as respostas guardadas;
- o mesmo valia para documento alterado: a nova versão do `home-office` (R$ 200,00) era indexada, mas o cache continuava servindo R$ 150,00.

## Opções consideradas

1. TTL nos caches. Encurta a janela, não elimina: o benefício revogado continua sendo oferecido até expirar.
2. Apagar todos os caches de todas as empresas a cada publicação. Correto, mas esfria o cache de quem não mudou nada.
3. Rastrear de quais documentos cada resposta saiu e invalidar só essas. Preciso, porém a resposta "não encontrei" não tem fonte e ficaria velha quando um documento novo passasse a responder a pergunta.
4. Reindexação que trata remoção + uma versão da base por empresa na chave dos caches, incrementada na mesma transação que muda o índice.

## Decisão

Opção 4.

- `reindex(tenant)` ([knowledge.py](../../app/assistant/knowledge.py)) faz o índice refletir exatamente os documentos da empresa e é idempotente: substitui os trechos de documento novo ou alterado, apaga os trechos de documento que deixou de existir e pula os que não mudaram.
- Se algo mudou, na mesma transação, `kb_state.version` da empresa é incrementada ([cache.py](../../app/assistant/cache.py), `bump_kb_version`), e as entradas de cache das versões anteriores daquela empresa são apagadas.
- O `/ask` lê a versão antes do retrieval e guarda a resposta sob essa versão. Uma resposta calculada durante uma publicação fica sob a versão antiga e não é servida depois dela.

## Consequências

- Melhor: remoção e alteração valem na próxima pergunta, nova ou repetida. Nenhum trecho velho fica no índice.
- Melhor: a invalidação é escopada pela empresa; a outra continua com o cache quente.
- Pior: qualquer publicação esfria o cache inteiro da empresa. Aceitável: publicações são raras perto do volume de perguntas, e a pergunta seguinte reaquece o cache.
- A vigiar: publicar um documento idêntico não incrementa a versão (o `content_hash` não muda), o que evita invalidar à toa.

## Evidência

Itens da suíte (baseline `FAIL`, main `PASS`): `inc03-revogado-pergunta-repetida`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada`.

Roteiro do avaliador, passo 4, na main:

```
DELETE /admin/documents/auxilio-academia
ask tok-carlos "Qual o valor do auxílio academia?"            -> "Não encontrei ..."  origin: model, sem fontes
ask tok-ana "Como funciona o auxílio academia da empresa?"    -> "Não encontrei ..."  origin: model, sem fontes
POST home-office (R$ 200,00); ask tok-daniela "Qual o valor do auxílio home office?" -> R$ 200,00, origin: model
```

Banco: `SELECT doc_id, count(*) FROM chunks WHERE tenant_id = 'estrela' GROUP BY doc_id` não lista mais `auxilio-academia`; `SELECT * FROM kb_state` mostra a versão de cada empresa avançando a cada publicação ou remoção. No Jaeger, o span raiz traz `app.kb_version`.
