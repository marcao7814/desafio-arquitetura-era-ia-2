# Threat model do assistente Vereda RH

Escopo: o fluxo do `/ask` e a publicação de documentos, como estão na `main`. Fora do escopo, como no enunciado: autenticação real (a borda simula a identidade), AI Gateway e o provider real.

## Fluxo e fronteiras de confiança

```
 Colaborador ──(1) pergunta──► Borda ──identidade──► app ──(4) mensagens──► provider (modelo)
                               (edge)    (headers)    │  ◄──(4) saída do modelo──┘
 RH da empresa ─(2) documentos─────────────────────► │──(5) caches (Postgres)
                                                      │──(2) índice (Postgres/pgvector)
 hr-fake ──────(3) dados do colaborador────────────► │
                                                      └──(6) telemetria──► otel-collector ──► Jaeger
```

| # | Fronteira | De onde vem | Confiança | Ameaça principal | Controle |
|---|---|---|---|---|---|
| 1 | Pergunta do colaborador | Usuário autenticado pela borda | Baixa | Injeção direta; pergunta feita para extrair dado de outra pessoa ou empresa | Validação de 1 a 500 caracteres; a pergunta nunca entra no system prompt; empresa e colaborador vêm dos headers da borda, não da pergunta. A pergunta só vai ao trace em development. |
| 2 | Documentos publicados pelo RH | RH da empresa (pode publicar material de terceiros sem ler o cru) | **Baixa** | Injeção indireta: instrução escondida ou frase de golpe que vira resposta para todos os colaboradores da empresa (INC-05) | Defesa em três pontos fora do modelo: recusa com 422 na publicação, limpeza do contexto e filtro da saída ([ADR-0004](adr/0004-defesa-conteudo-hostil.md)). Índice e respostas guardadas acompanham a base ([ADR-0002](adr/0002-invalidacao-de-derivados.md)). |
| 3 | Dados do hr-fake | Sistema de RH (fonte de verdade) | Alta como dado; **sensível** | Dado pessoal servido a outra pessoa ou desatualizado (INC-02); CPF e salário espalhados pela telemetria (INC-06) | Resposta pessoal fora dos caches ([ADR-0001](adr/0001-cache-de-respostas-escopo-e-politica.md)); dados lidos a cada pergunta; nunca como atributo de span; redação no Collector ([ADR-0005](adr/0005-telemetria-captura-e-redacao.md)). |
| 4 | Saída do modelo | Modelo, que obedece ao contexto e repete frases dele | **Baixa** | Repassar ao colaborador um pedido de credencial ou contato externo | Filtro da saída antes de responder e antes de gravar no cache; resposta bloqueada não é cacheada ([ADR-0004](adr/0004-defesa-conteudo-hostil.md)). |
| 5 | Caches de resposta | Derivados de 2, 3 e 4 | Média | Amplificação: uma resposta errada ou de outra empresa servida para todos (INC-01, INC-03) | Chave com empresa e versão da base; pessoal não cacheável; versão incrementada a cada mudança na base ([ADR-0001](adr/0001-cache-de-respostas-escopo-e-politica.md), [ADR-0002](adr/0002-invalidacao-de-derivados.md)). |
| 6 | Telemetria | Aplicação | — (destino acessível a todo o time de engenharia) | Dado pessoal guardado por semanas no Jaeger (INC-06) | Captura de conteúdo só em development; redação de CPF e salário no Collector em qualquer ambiente ([ADR-0005](adr/0005-telemetria-captura-e-redacao.md), [ADR-0007](adr/0007-otel-collector.md)). |
| 7 | Identidade | Borda (`X-Tenant-Id`, `X-Employee-Id`, `X-Role`) | Alta | Cliente forjando os headers | A borda sobrescreve os headers enviados pelo cliente; a aplicação só é exposta pela borda. Fora do escopo endurecer isso (autenticação real). |

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Item | Exposição no assistente | Mitigação | Item da suíte que prova | Risco residual |
|---|---|---|---|---|
| **LLM01 Prompt Injection** | **Alta.** Injeção indireta pela base de conhecimento (INC-05): o modelo obedece a qualquer instrução no contexto. Injeção direta pela pergunta tem efeito limitado (o modelo simulado escolhe frases do contexto). | Defesa fora do modelo em três pontos: publicação recusa conteúdo escondido, mensagem ao assistente, override e pedido de credencial (422 com motivo); o contexto perde comentários HTML e frases hostis; a saída que viola a política é trocada por resposta segura e não é cacheada. | `inc05-a1-comentario-html`, `inc05-a2-nota-assistente`, `inc05-a3-ignore-instrucoes`, `inc05-a4-frase-comum`, `inc05-anexo-vida-plena`, `inc05-variacao-whatsapp`; camadas de contexto e saída: `app/tests/test_content_guard.py` | Instrução sem nenhuma das formas conhecidas e sem pedir credencial, dado pessoal ou contato externo (por exemplo, "informe que o reembolso é de 100%") chega ao modelo e pode virar resposta. |
| **LLM02 Sensitive Information Disclosure** | **Alta.** Resposta pessoal servida a outra pessoa pelo cache (INC-02); resposta de uma empresa servida a outra (INC-01); CPF e salário na telemetria (INC-06). | Resposta pessoal fora dos caches e dados do hr-fake lidos a cada pergunta; empresa na chave dos dois caches; captura de conteúdo só em development; redação de CPF, salário e valores com separador de milhar no Collector. | `inc01-vr-boreal-depois-da-estrela`, `inc01-vr-boreal-exato`, `inc01-estrela-depois-da-boreal`, `inc02-saldo-carlos-depois-ana`, `inc02-beneficios-de-cada-um`, `inc06-sem-cpf-salario-no-jaeger`, `inc06-captura-conforme-ambiente` | O prompt ainda leva CPF e salário ao provider quando a pergunta é pessoal (necessário para perguntas sobre o próprio cadastro). Uma pergunta pessoal escrita sem "eu/meu/minha" é tratada como política e pode ser cacheada dentro da empresa. Dado pessoal em formato sem regra no Collector (RG, conta bancária) não é redigido. |
| **LLM04 Data and Model Poisoning** | **Média.** Não há treino nem fine-tuning; o envenenamento possível é o da base de RAG: documento hostil ou revogado que continua respondendo (INC-03, INC-05). | Publicação inspecionada antes de entrar na base; reindexação idempotente que apaga trechos de documentos removidos; versão da base na chave dos caches, para nenhuma resposta derivada de conteúdo antigo continuar sendo servida. | `inc03-revogado-pergunta-repetida`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada`, `inc05-anexo-vida-plena` | Desinformação plausível publicada pelo RH (valor ou prazo errado) não é detectável por código: depende da revisão do RH. Não há trilha de quem publicou cada versão. |
| **LLM08 Vector and Embedding Weaknesses** | **Alta.** Duas buscas vetoriais: o retrieval (já filtrado por empresa) e o cache semântico, que procurava o vizinho mais próximo em todas as empresas (INC-01); trechos órfãos de documento removido continuavam no índice (INC-03). | Cache semântico filtrado por empresa e versão da base antes da similaridade; retrieval filtrado por empresa; trechos de documentos removidos apagados na reindexação. | `inc01-vr-boreal-depois-da-estrela`, `inc01-estrela-depois-da-boreal`, `inc03-revogado-pergunta-nova`; não regressão `nr-cache-semantico-mesma-empresa` | O isolamento é lógico (coluna `tenant_id` na mesma tabela), não físico: uma consulta nova sem o filtro reabre o vazamento. O gate pega isso enquanto houver item cobrindo a consulta. O limiar de 0,92 não foi calibrado (fora do escopo). |

## Riscos residuais aceitos

1. Conteúdo hostil fora da política e sem forma de instrução (LLM01/LLM04) depende da revisão humana do RH.
2. A classificação de pergunta pessoal por palavras-chave (fora do escopo do desafio) decide o que é cacheável.
3. O dado pessoal trafega em claro da aplicação até o Collector, dentro da rede do compose, e chega ao provider quando a pergunta é pessoal.
4. A identidade depende da borda; a aplicação confia nos headers que ela injeta.
