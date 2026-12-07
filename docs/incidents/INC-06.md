# INC-06: CPF e salário na telemetria

- Relato: [incidents/INC-06-dados-pessoais-na-telemetria.md](../../incidents/INC-06-dados-pessoais-na-telemetria.md)
- Severidade: alta
- Correção: [ADR-0005 — Política de telemetria: captura por ambiente e redação no Collector](../adr/0005-telemetria-captura-e-redacao.md) · [ADR-0007 — OpenTelemetry Collector como ponto único de saída](../adr/0007-otel-collector.md)
- Itens da suíte: `inc06-sem-cpf-salario-no-jaeger`, `inc06-captura-conforme-ambiente`, `inc06-spans-por-etapa`

## Reprodução

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort -u
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l
```

Ou no Jaeger (http://localhost:16686), serviço `vereda-assistant`, trace da pergunta acima.

## Observado

Com `APP_ENV=production` (fixo no [compose.yaml:42](../../compose.yaml)):

- A busca encontra **`418.273.905-61`** (CPF da Ana) e **`4.850,00`** (salário da Ana).
- A pergunta "Quantos dias de férias eu tenho" aparece em 4 lugares nos traces.
- O trace tem **um único span** (`ask`), com os atributos `app.tenant_id`, `app.employee_id`, `app.question`, `app.prompt`, `app.answer`, `app.origin`, `app.total_tokens`. O `app.prompt` traz:

```
TASK: answer
QUESTION: Quantos dias de férias eu tenho?
EMPRESA: Padaria Estrela
CONTEXT:
[source: colaborador]
Nome: Ana Souza
CPF: 418.273.905-61
Salário: R$ 4.850,00
Saldo de férias disponível: 18 dias.
...
```

Não há span por etapa (cache, busca, modelo), nem atributos de tokens no padrão GenAI: o trace mostra conteúdo pessoal e não mostra onde o tempo e o custo foram gastos.

## Causa

1. **Captura de conteúdo sem considerar o ambiente** — [app/assistant/main.py:58-59 e 91-92](../../app/assistant/main.py):

```python
span.set_attribute("app.employee_id", x_employee_id or "")
span.set_attribute("app.question", question)
...
span.set_attribute("app.prompt", messages[1]["content"])
span.set_attribute("app.answer", answer)
```

   O `APP_ENV` existe em [app/assistant/config.py:3](../../app/assistant/config.py) e vai para o resource do trace, mas nada o consulta para decidir o que capturar. O CHANGELOG de 15/05 registra a intenção: "Traces enviados ao Jaeger com a pergunta, o prompt e a resposta, para facilitar o atendimento do suporte".

2. **O prompt carrega mais dado pessoal do que a pergunta precisa** — [app/assistant/prompt.py:71-79](../../app/assistant/prompt.py) põe CPF e salário em todo bloco do colaborador, mesmo quando a pergunta é sobre férias.

3. **Nenhuma barreira entre a aplicação e o backend** — [app/assistant/telemetry.py:16](../../app/assistant/telemetry.py) e [compose.yaml:44](../../compose.yaml) exportam direto para `http://jaeger:4318`. Não há ponto onde redigir o que alguém capturar por engano.

## Correção

Ver [ADR-0005](../adr/0005-telemetria-captura-e-redacao.md) e [ADR-0007](../adr/0007-otel-collector.md): a aplicação decide o que capturar por ambiente (production sem conteúdo; development com as mensagens enviadas ao modelo) e exporta só para o OpenTelemetry Collector, que redige CPF e salário antes de enviar ao Jaeger, em qualquer ambiente.
