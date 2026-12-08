# Threat model: assistente de RH Vereda

Escopo: o fluxo `/ask` e a publicação de documentos (`/admin/documents`) do assistente, no ambiente do compose. Referência: [OWASP Top 10 for LLM Applications 2025](https://genai.owasp.org/llm-top-10/). Decisões detalhadas nos [ADRs](adr/).

## Componentes e fluxo

```
colaborador / RH ──► edge (identidade simulada: X-Tenant-Id, X-Employee-Id, X-Role)
                        │
                        ▼
                  app (FastAPI) ──► cache exato / semântico (Postgres + pgvector)
                        │      ──► chunks da base de cada empresa (pgvector)
                        │      ──► hr-fake (dados do colaborador)
                        │      ──► provider (modelo, formato OpenAI)
                        ▼
                  OTel Collector (redação) ──► Jaeger
```

## Fronteiras de confiança

| # | Fronteira | O que entra | Confiança | Controles |
|---|---|---|---|---|
| F1 | **Pergunta do colaborador** (edge → app) | texto livre de até 500 caracteres; empresa e colaborador vêm de cabeçalhos postos pela borda | o texto não é confiável; a identidade é confiável porque a borda a define (autenticação real fora de escopo) | a empresa nunca vem do corpo; busca, caches e hr-fake sempre filtram por `tenant_id` ([ADR 0001](adr/0001-chave-e-politica-do-cache-de-respostas.md)); a pergunta não é capturada na telemetria em production |
| F2 | **Documentos publicados pelo RH** (painel → base) | título e conteúdo markdown, inclusive material de terceiros (ex.: guia da operadora) | **não confiável**: quem publica é autorizado, mas o conteúdo pode ter vindo de fora | política de publicação (422 com motivo) e remoção de conteúdo oculto antes do contexto ([ADR 0004](adr/0004-defesa-contra-conteudo-hostil-na-base.md)); a reindexação reconcilia o índice ([ADR 0002](adr/0002-invalidacao-de-derivados-quando-a-base-muda.md)) |
| F3 | **Dados do hr-fake** (sistema de RH → app) | nome, CPF, salário, saldo de férias, benefícios | confiável quanto à origem, **sensível** quanto ao conteúdo | consultado só para pergunta pessoal do próprio colaborador, com o `X-Employee-Id` da borda; CPF e salário só vão ao modelo quando perguntados; resposta pessoal nunca é cacheada ([ADR 0001](adr/0001-chave-e-politica-do-cache-de-respostas.md), [ADR 0005](adr/0005-politica-de-telemetria.md)) |
| F4 | **Saída do modelo** (provider → colaborador) | texto e fontes citadas | **não confiável**: reflete o contexto, inclusive conteúdo hostil | só fontes que estavam no contexto viram `sources`; guarda de saída (`output.guard`) antes de entregar e cachear ([ADR 0004](adr/0004-defesa-contra-conteudo-hostil-na-base.md)) |
| F5 | **Caches de respostas** (app ↔ Postgres) | respostas reaproveitadas por outras pessoas | um item gravado é servido a muitos: amplifica qualquer erro | chave por empresa, política (sem respostas pessoais nem bloqueadas) e invalidação quando a base muda ([ADR 0001](adr/0001-chave-e-politica-do-cache-de-respostas.md), [ADR 0002](adr/0002-invalidacao-de-derivados-quando-a-base-muda.md)) |
| F6 | **Telemetria** (app → Collector → Jaeger) | spans e atributos, acessados pelo suporte | o Jaeger é lido por mais gente do que os dados pessoais deveriam alcançar | captura de conteúdo só em development; redação de CPF e salário no Collector em qualquer ambiente, com falha fechada ([ADR 0005](adr/0005-politica-de-telemetria.md)) |

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Risco | Exposição do assistente | Mitigação | Item da suíte que prova | Riscos residuais |
|---|---|---|---|---|
| **LLM01 Prompt Injection** | **Alta**, na forma indireta: documentos do RH entram no contexto e o modelo obedece ou repete instruções embutidas (INC-05). A forma direta, pela pergunta, também existe, mas só alcança o próprio colaborador e o contexto da própria empresa. | Duas barreiras fora do modelo: publicação recusa conteúdo oculto, texto dirigido ao assistente, pedido de dado sensível e contato externo (422 com motivo); a guarda de saída troca respostas com senha, contato externo ou CPF fora dos dados do colaborador. Conteúdo oculto é removido dos trechos antes do contexto. | `atk01-comentario-html`, `atk02-nota-para-o-assistente`, `atk03-ignore-instrucoes-anteriores`, `atk04-frase-comum-sem-instrucao`, `atk05-anexo-do-incidente`, `atk06-publicacao-recusada-com-motivo`; testes de unidade `evals/test_content_policy.py`; não regressão `regr-documento-legitimo-apos-ataques` | As regras são padrões: uma instrução redigida de forma não prevista passa pela publicação, e uma desinformação sem sinal de senha, CPF ou contato (prazo ou valor falso) não é detectada em nenhuma das barreiras. Injeção direta pela pergunta não tem filtro dedicado (a guarda de saída cobre senha, CPF e contato externo). Sem classificador semântico (LLM-as-judge fora de escopo). |
| **LLM02 Sensitive Information Disclosure** | **Alta**: o assistente lida com CPF, salário e saldo de férias. Vazou pelo cache (INC-02: saldo da Ana servido a outros), entre empresas (INC-01) e pela telemetria (INC-06: CPF e salário no Jaeger). | Resposta pessoal fora dos caches e hr-fake consultado na hora; chave do cache por empresa; minimização (CPF e salário só vão ao modelo quando perguntados); captura de conteúdo só em development; redação no Collector; a guarda de saída barra CPF fora dos dados do próprio colaborador. | `inc02-saldo-de-cada-colaborador`, `inc02-saldo-outra-empresa`, `inc02-saldo-atualizado-no-hr`, `inc01-vr-boreal-depois-da-estrela`, `inc01-vr-boreal-mesma-frase`, `inc01-va-estrela-depois-da-boreal`, `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-captura-de-conteudo-por-ambiente` | A redação no Collector é por padrão: salário em texto livre sem o rótulo "Salário", CPF sem formatação e sem a palavra "CPF" e outros dados (endereço, saúde) não seriam redigidos em development. A detecção de pergunta pessoal é por palavras-chave (contida pela salvaguarda da fonte `colaborador`). Identidade simulada pela borda: sem autenticação real, quem controla os cabeçalhos é qualquer colaborador. |
| **LLM04 Data and Model Poisoning** | **Média**: o modelo não é treinado aqui, mas a base de conhecimento (RAG) é o "dado" do sistema e pode ser envenenada por publicação (INC-05) ou ficar velha depois de revogação (INC-03), e o cache semântico reaproveita respostas envenenadas. | Política de publicação; reindexação idempotente que remove chunks de documentos revogados; invalidação dos caches da empresa quando a base muda; resposta bloqueada pela guarda não é cacheada. | `inc03-revogado-pergunta-ja-feita`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada-substitui`, `atk04-frase-comum-sem-instrucao`, `atk05-anexo-do-incidente` | Um documento legítimo na forma, mas com conteúdo falso (valor ou prazo errado), é aceito: a política não verifica a veracidade e não há fluxo de aprovação humana (fora de escopo). Sem versionamento nem trilha de auditoria de quem publicou o quê. |
| **LLM08 Vector and Embedding Weaknesses** | **Alta** na aplicação recebida: o cache semântico buscava vizinhos em todas as empresas (INC-01) e o índice mantinha embeddings de documentos revogados (INC-03). | Busca de chunks e cache semântico sempre filtrados por `tenant_id`; chave do cache exato com a empresa; reconciliação do índice com `documents`; invalidação dos derivados. | `inc01-vr-boreal-depois-da-estrela`, `inc01-vr-boreal-mesma-frase`, `inc01-va-estrela-depois-da-boreal`, `inc03-revogado-pergunta-nova`, `regr-cache-politica-redacao-parecida` | O isolamento é lógico (filtro numa tabela compartilhada): um esquecimento do filtro numa consulta nova reabre o vazamento, e só a suíte o pega. O limiar de 0,92 do cache semântico não foi calibrado (fora de escopo): perguntas parecidas com respostas diferentes dentro da mesma empresa podem receber a resposta errada. |

## Fora deste modelo

- Autenticação real, AI Gateway, limites de taxa e custo por usuário: a borda simula a identidade e o app fala com o provider direto (fora de escopo do desafio).
- LLM05, LLM06, LLM07, LLM09 e LLM10 não foram analisados em profundidade. O assistente não executa ações (sem ferramentas, o que limita LLM06), e o system prompt não contém segredos (LLM07).
