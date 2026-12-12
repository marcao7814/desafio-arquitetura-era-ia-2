# 0005. Decidir a captura de conteúdo pelo ambiente e redigir CPF e salário no Collector

- Status: aceita
- Data: 2026-12-12
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

A auditoria do DPO achou CPF e salário de colaboradores nos traces de produção. Todo o time de engenharia tem acesso ao Jaeger, e os traces ficam guardados por semanas. A aplicação recebida gravava num único span a pergunta, a resposta e o prompt inteiro (`app.prompt`), que inclui o bloco do colaborador com CPF e salário, mesmo com `APP_ENV=production`, e exportava direto para o Jaeger.

As duas necessidades são legítimas ao mesmo tempo: o suporte precisa ver o que o assistente recebeu para investigar reclamações; o DPO precisa que dado pessoal não se espalhe. A decisão vale para qualquer sistema da Vereda que mande conteúdo de usuário para a telemetria, por isso o nível corporativo.

## Opções consideradas

1. Nunca capturar conteúdo. Atende o DPO e cega o suporte.
2. Redigir só na aplicação. Depende de cada pessoa lembrar em cada atributo novo; a próxima captura por engano vaza.
3. Redigir só no Collector. Protege o backend, mas a aplicação continua mandando conteúdo em production sem necessidade.
4. Duas barreiras com papéis diferentes: a aplicação decide o que capturar, por ambiente e numa configuração só; o Collector redige CPF e salário em qualquer ambiente, antes de exportar.

## Decisão

Opção 4.

Na aplicação ([telemetry.py](../../app/assistant/telemetry.py)): `CAPTURE_CONTENT = APP_ENV == "development"`, e todo conteúdo passa por `telemetry.capture()`.

| Conteúdo | production | development |
|---|---|---|
| Pergunta (`app.question`) e resposta (`app.answer`) | não | sim |
| Mensagens enviadas ao modelo, system e user com data e hora (`gen_ai.input.messages`) e saída (`gen_ai.output.messages`) | não | sim |
| Atributos estruturais: `app.tenant_id`, `app.origin`, `app.kb_version`, tokens, ids de documentos, decisões de cache e de defesa | sim | sim |

O ambiente vem de `APP_ENV: ${APP_ENV:-production}` no [compose.yaml](../../compose.yaml): production por padrão, `APP_ENV=development docker compose up -d --wait app` para o suporte investigar.

No Collector ([otel/collector.yaml](../../otel/collector.yaml)), processador `transform/redact-pii`, em atributos de spans e de eventos: CPF (`\d{3}\.\d{3}\.\d{3}-\d{2}`) vira `[CPF REDIGIDO]`; valor rotulado como salário vira `[SALÁRIO REDIGIDO]`; qualquer valor monetário com separador de milhar (os salários do hr-fake) vira `[VALOR REDIGIDO]`. Os valores de benefício da base ficam abaixo de R$ 1.000 e continuam legíveis para o suporte.

## Consequências

- Melhor: o suporte investiga em development com as mensagens que o modelo recebeu; o DPO tem garantia nos dois ambientes.
- Melhor: a redação central protege inclusive contra o que alguém capturar por engano amanhã. Na rodada do gate com o `app/` da v1 e o Collector da main, o item `inc06-sem-cpf-salario-no-jaeger` passa: o Collector redige até o `app.prompt` da aplicação antiga.
- Pior: a regra de valor com separador de milhar também redige um valor legítimo acima de R$ 1.000 em development (um reembolso alto, por exemplo). Aceito: é texto de investigação, não de cálculo.
- A vigiar: dado pessoal em formato novo (RG, conta bancária) precisa de regra nova no Collector; o dado ainda trafega em claro entre a aplicação e o Collector, dentro da rede do compose.

## Evidência

Itens da suíte (baseline `FAIL`, main `PASS`): `inc06-sem-cpf-salario-no-jaeger` (nenhum CPF nem salário do hr-fake na API do Jaeger), `inc06-captura-conforme-ambiente` (production sem a pergunta nem o system prompt; development com as mensagens e a data atual).

Roteiro do avaliador, passo 7, na main:

```
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '<CPF>|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   -> 0 (production e development)
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l                -> 0 em production
```

Em development, a mensagem do usuário no span `chat gpt-fake-large` aparece como `... DATA E HORA ATUAL: 2026-12-12T10:09:56-03:00 | CONTEXT: | [source: colaborador] | Nome: Carlos Lima | CPF: [CPF REDIGIDO] | Salário: [SALÁRIO REDIGIDO] | Saldo de férias disponível: 5 dias. ...`.
