# 0006. Aprovar uma versão por comparação pareada com uma baseline imutável

- Status: aceita
- Data: 2026-12-12
- Nível: corporativa

## Contexto

Os seis incidentes responderam 200: nenhum aparece em monitoramento tradicional, e todos voltam silenciosamente se alguém desfizer uma correção. Uma regra do tipo "reprovar quando a média ficar abaixo de 0,80" não diz o que piorou e deixa um item crítico quebrar enquanto a média sobe. Um avaliador que não consegue rodar (serviço fora do ar, exceção) não pode ser lido como aprovação. E a decisão precisa acontecer onde a mudança é aceita: no pull request.

A regra vale para qualquer sistema com IA da Vereda que tenha suíte de avaliação, por isso o nível corporativo.

## Opções consideradas

1. Limiar de média. Esconde regressões e itens críticos.
2. Exigir que todos os itens passem. Ignora a baseline; não distingue regressão de problema conhecido.
3. Comparação item a item com a baseline da aplicação recebida, com regras explícitas e o mesmo comando local e no CI.

## Decisão

Opção 3, em [evals/gate.py](../../evals/gate.py), com a baseline [evals/baselines/v1-baseline.json](../../evals/baselines/v1-baseline.json) (gerada na tag `v1-baseline`, a partir de ambiente limpo).

O gate reprova (código de saída diferente de zero) quando:

1. um item que passava na baseline falha agora (regressão);
2. um item de incidente ou um ataque falha agora, qualquer que seja o estado na baseline;
3. um avaliador não consegue executar (`ERROR`: serviço fora do ar, resposta 5xx, trace que não chega ao Jaeger, exceção no próprio avaliador). Avaliador quebrado nunca conta como aprovado;
4. um item novo, sem estado na baseline, não passa;
5. um item da baseline não aparece no relatório.

Códigos de saída: `0` aprovado, `1` reprovado por item, `2` reprovado por erro de avaliador. A saída lista cada item com o estado na baseline, o estado agora e o motivo. A baseline não é regenerada na main: mudança de critério entra como item novo.

O workflow [.github/workflows/gate.yml](../../.github/workflows/gate.yml) roda em todo push e pull request: testes unitários da defesa, `docker compose up -d --build --wait` do zero, `python -m evals.gate`, relatório como artefato e logs dos serviços em caso de falha.

## Consequências

- Melhor: a saída diz exatamente o que piorou e por quê; um item de incidente não se esconde em média nenhuma.
- Melhor: infraestrutura quebrada é visível como erro de avaliador, não como aprovação nem como falha de produto.
- Pior: a suíte depende do ambiente completo (cerca de 1 minuto de suíte mais o build no CI) e assume banco recém-criado, porque a aplicação não tem rota para limpar os caches.
- A vigiar: um item que falha na baseline e não é de incidente (nenhum hoje) não bloqueia; se aparecer, precisa virar item de incidente ou ser corrigido.

## Evidência

Local, a partir de ambiente limpo:

```
main                                           -> gate: APROVADO (34/34 itens ok), exit 0
app/ da v1-baseline, compose e otel/ da main   -> gate: REPROVADO (18 item(ns) de incidente/ataque falhando; 16/34 itens ok), exit 1
main com docker compose stop app               -> gate: REPROVADO (34 avaliador(es) sem executar; 0/34 itens ok), exit 2
```

No CI: os links das execuções aprovada (main) e reprovada (PR que desfaz a correção do INC-01) estão no [README](../../README.md#gate-e-ci).
