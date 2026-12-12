# 0003. Manter o prefixo do prompt estável e pôr o conteúdo variável depois dele

- Status: aceita
- Data: 2026-12-12
- Nível: software
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

O custo por dia de IA saltou de US$ 1,59 para US$ 5,43 em 12/08, com o mesmo volume de chamadas e sem nenhum erro. O `app/CHANGELOG.md` registra nessa data: "o assistente passa a receber a data e a hora atuais no início das instruções do modelo".

O cache de prompt do provider é por match de prefixo: a partir de 1.024 tokens em comum com uma chamada dos últimos 5 minutos, a entrada repetida custa 10% (US$ 0,25 em vez de US$ 2,50 por 1M tokens). Com a data e a hora com microssegundos na primeira linha do system prompt, duas chamadas divergiam já no começo, e o `MANUAL` (cerca de 6.400 caracteres, ~1.600 tokens) era cobrado cheio a cada chamada: em `/admin/calls`, `cached_tokens = 0` em chamadas seguidas. Os caches de resposta não mudaram, por isso o suporte não viu nada: quebrou o cache que não evita a chamada, só a barateia.

Restrição: o modelo continua recebendo a data e a hora atuais em toda chamada (feature de 12/08). O provider exige `TASK: answer` na primeira linha da mensagem do usuário e ignora as linhas entre `QUESTION:` e `CONTEXT:`.

## Opções consideradas

1. Remover a data e a hora. Viola a feature de 12/08.
2. Arredondar a data (por dia) e manter no início. Reduz o problema, mas perde a hora e ainda quebra o prefixo na virada do dia.
3. System prompt idêntico em toda chamada; data, hora e tudo que varia (empresa, pergunta, dados do colaborador, trechos) na mensagem do usuário, depois do prefixo.

## Decisão

Opção 3. `system_prompt()` devolve só o `MANUAL` fixo ([prompt.py](../../app/assistant/prompt.py)). A mensagem do usuário leva `DATA E HORA ATUAL: <ISO 8601>` junto dos metadados da pergunta (`EMPRESA:`), entre `QUESTION:` e `CONTEXT:`. A regra vale para quem mexer no prompt: nada que varia por chamada entra no system prompt.

## Consequências

- Melhor: a partir da segunda chamada em 5 minutos, 1.408 tokens de entrada são cobrados a 10%. Custo por chamada `answer` de ~US$ 0,0044 para ~US$ 0,0013 (3,4× menor, a mesma razão do relato do incidente), e menos latência (o provider cobra 0,4 ms por token que não veio do cache).
- Melhor: a feature de 12/08 continua: a data e a hora chegam ao modelo em toda chamada.
- A vigiar: o prefixo precisa continuar acima de 1.024 tokens. Uma alteração do `MANUAL` zera o cache de prompt por 5 minutos (aceitável).

## Evidência

Item da suíte (baseline `FAIL` com `cached_tokens = 0`, main `PASS`): `inc04-prefixo-cacheado`.

Roteiro do avaliador, passo 5, na main (`/admin/calls`, mais recente primeiro):

```
task=answer  input_tokens=1641  cached_tokens=1408  cost_usd=0.0013445
task=answer  input_tokens=1643  cached_tokens=0     cost_usd=0.0044575
```

Em development, o span `chat gpt-fake-large` traz em `gen_ai.input.messages` a linha `DATA E HORA ATUAL: 2026-12-12T10:09:56-03:00` na mensagem do usuário, e o atributo `gen_ai.usage.cache_read.input_tokens` mostra o reaproveitamento por chamada.
