# Vereda RH: do incidente à arquitetura confiável

[![gate](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/actions/workflows/gate.yml/badge.svg?branch=main)](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/actions/workflows/gate.yml)

Entrega do desafio [Do incidente à arquitetura confiável](docs/desafio.md): o assistente de RH com IA da Vereda (FastAPI, RAG no pgvector, caches de respostas, OpenTelemetry), seis incidentes que responderam 200 e a arquitetura que impede que eles voltem.

## Visão geral

Cada incidente foi reproduzido pela borda e diagnosticado até a linha de código ([docs/incidents/](docs/incidents/)). Depois virou itens de uma suíte de avaliação determinística, escrita só com a biblioteca padrão do Python, com avaliadores em código. Essa suíte reprova a aplicação recebida, registrada na tag `v1-baseline` com a baseline em [evals/baselines/v1-baseline.json](evals/baselines/v1-baseline.json). As causas foram corrigidas evoluindo `app/`:

- os caches de respostas passaram a ter a empresa na chave e a nunca guardar resposta pessoal;
- a reindexação remove o que foi revogado e invalida o que derivou da base;
- o prompt ficou com a parte fixa primeiro, para o cache do provider;
- o conteúdo hostil é barrado na publicação e na saída, fora do modelo;
- a telemetria passa por um OpenTelemetry Collector que redige CPF e salário, e só captura conteúdo em development.

Um gate de qualidade compara cada item da suíte com o mesmo item na baseline e roda localmente e no GitHub Actions em todo push e PR. Ele aprova a `main` e reprova a `v1-baseline`, uma correção desfeita de propósito e um avaliador fora do ar. As decisões estão em seis ADRs e num threat model curto.

## Como rodar

Requisitos: Docker com Compose v2 e Python 3.10 ou mais novo no host. A suíte e o gate não instalam dependências.

### Subida em production (padrão)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health        # {"status":"ok"}
```

Serviços: borda `localhost:8000`, provider simulado `localhost:8090`, hr-fake `localhost:8091` e Jaeger <http://localhost:16686>. Também sobem o app, o Postgres e o `otel-collector`. Em production, nenhum conteúdo da conversa vai para os traces.

### Subida em development

```bash
docker compose -f compose.yaml -f compose.dev.yaml up -d --wait app     # app em development
docker compose up -d --wait app                                         # volta para production
```

[compose.dev.yaml](compose.dev.yaml) só troca `APP_ENV` para `development`. Com isso o trace passa a trazer as mensagens enviadas ao modelo (system e user, com a data e a hora), a pergunta e a resposta, sempre com CPF e salário redigidos. Os comandos são iguais no bash e no PowerShell.

### Perguntas pela borda

```bash
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Qual o valor do vale-refeição?"
```

> **Windows (Git Bash):** acentos passados em `-d "..."` chegam corrompidos ao curl. Use a variante que grava o corpo num arquivo UTF-8:
> `ask() { printf '{"question": "%s"}' "$2" > q.json; curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" --data-binary @q.json; echo; }`

Tokens da borda: `tok-ana`, `tok-carlos` e `tok-rh-estrela` (Padaria Estrela); `tok-bruno`, `tok-daniela` e `tok-rh-boreal` (Metalúrgica Boreal).

### Suíte de avaliação

```bash
python evals/run.py                  # relatório em evals/reports/run-<timestamp>.json; saída 0 se tudo passa
python -m unittest evals/test_content_policy.py    # testes de unidade da política de conteúdo (sem ambiente)
```

A suíte parte de um ambiente recém-subido (`docker compose down -v`) e restaura o que altera. No Windows, se o terminal não estiver em UTF-8, use `python -X utf8 ...`. Formato dos itens, critérios e relatório: [evals/README.md](evals/README.md).

| Arquivo | Conteúdo |
|---|---|
| [evals/golden.jsonl](evals/golden.jsonl) | os 11 itens originais, intactos |
| [evals/incidents.jsonl](evals/incidents.jsonl) | itens de INC-01 a INC-04 (campo `incident`) |
| [evals/attacks.jsonl](evals/attacks.jsonl) | as quatro formas do INC-05, o anexo do incidente e a recusa com motivo (campos `incident` e `attack`) |
| [evals/observability.jsonl](evals/observability.jsonl) | INC-06, conferido no Jaeger |
| [evals/regression.jsonl](evals/regression.jsonl) | não regressão sem incidente (cache dentro da empresa, documento legítimo) |

### Gate

```bash
docker compose down -v && docker compose up -d --build --wait
python evals/gate.py                 # saída 0 = APROVADO, 1 = REPROVADO
```

Os três cenários do roteiro do avaliador:

```bash
# main: aprovado
docker compose down -v && docker compose up -d --build --wait && python evals/gate.py
# app/ da v1-baseline: reprovado, listando os itens de incidente
docker compose down -v && git checkout --no-overlay v1-baseline -- app && docker compose up -d --build --wait && python evals/gate.py
# avaliador sem o app: reprovado por erro de avaliador
git checkout --no-overlay main -- app && docker compose down -v && docker compose up -d --build --wait
docker compose stop app && python evals/gate.py
```

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | O cache de respostas não tinha a empresa na chave, e o Bruno (Boreal) recebeu o vale-refeição da Padaria Estrela. |
| [INC-02](docs/incidents/INC-02.md) | A resposta pessoal (saldo de férias da Ana) era cacheada e servida a outros colaboradores, e continuava velha depois que o hr-fake mudava. |
| [INC-03](docs/incidents/INC-03.md) | Um documento revogado continuava citado: os chunks órfãos ficavam no índice e as respostas no cache. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no início do system prompt zeraram o cache de prefixo do provider, e o custo subiu sem erro. |
| [INC-05](docs/incidents/INC-05.md) | Um guia publicado pelo RH com comentário HTML oculto fez o assistente orientar o envio de CPF e senha para um e-mail externo. |
| [INC-06](docs/incidents/INC-06.md) | Pergunta, prompt com CPF e salário e resposta iam para o Jaeger em qualquer ambiente. |

## Observabilidade

A aplicação exporta OTLP/HTTP para o `otel-collector` ([otel/collector.yaml](otel/collector.yaml)). Só o Collector exporta para o Jaeger. O serviço é `vereda-assistant`, com o recurso `deployment.environment.name` (`production` ou `development`).

**Spans de uma pergunta (`POST /ask`)**, na ordem:

| Span | Atributos |
|---|---|
| `ask` (raiz) | `app.tenant_id`, `app.employee_id`, `app.origin` (`exact_cache`, `semantic_cache` ou `model`), `app.sources`, `app.personal_question`, `app.cache.policy` (`tenant_scoped` ou `bypass_personal`); em development também `app.question` e `app.answer` |
| `cache.exact.lookup` | `app.cache.hit`, `app.cache.skipped` (`personal_question`) |
| `embeddings text-embedding-fake` | `gen_ai.operation.name=embeddings`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `server.address`, `server.port` |
| `cache.semantic.lookup` | `app.cache.hit`, `app.cache.similarity`, `app.cache.skipped` |
| `hr.get_employee` (só pergunta pessoal) | `app.hr.found` |
| `retrieval.search` | `app.retrieval.top_k`, `app.retrieval.doc_ids`, `app.retrieval.similarities` |
| `prompt.build` | `app.prompt.context_blocks` |
| `chat gpt-fake-large` | `gen_ai.operation.name=chat`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.response.id`, `gen_ai.response.finish_reasons`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`; em development também `gen_ai.input.messages` e `gen_ai.output.messages` |
| `output.guard` | `app.guard.blocked`, `app.guard.reasons` |
| `cache.write` | `app.cache.stored` |

Uma resposta servida do cache termina no span de cache correspondente. Na administração de documentos, `document.policy` registra `app.document.rejected` e `app.document.violations`, e `knowledge.reindex` registra `app.reindex.indexed`, `app.reindex.unchanged`, `app.reindex.removed` e `app.cache.invalidated`.

**Captura de conteúdo:** é decidida só pelo ambiente, em `config.CAPTURE_CONTENT = APP_ENV == "development"`. Todo atributo com conteúdo passa por `telemetry.capture()`. Em production nenhum conteúdo vai para o trace; em development vão as mensagens enviadas ao modelo, a pergunta e a resposta.

**Redação:** acontece no Collector, em qualquer ambiente, no processador `transform/redact-pii`:
- CPF formatado e CPF de 11 dígitos depois da palavra "CPF" → `[CPF REDIGIDO]`;
- valor em reais depois de "Salário" → `[SALARIO REDIGIDO]`.

O processador cobre atributos de recurso, span e evento, com falha fechada (`error_mode: propagate`). Na origem, CPF e salário só vão ao modelo quando a pergunta trata deles. Detalhes e riscos residuais no [ADR 0005](docs/adr/0005-politica-de-telemetria.md).

## Gate e CI

O gate é o [evals/gate.py](evals/gate.py). Ele roda a suíte contra o ambiente que está no ar, sem subir nem reiniciar nada, e compara cada item com o mesmo `id` em `evals/baselines/v1-baseline.json`. A baseline nunca é regenerada na main. O gate **reprova** se houver qualquer um destes casos:

- **erro de avaliador:** item `ERROR`, por serviço fora do ar, HTTP inesperado ou Jaeger inacessível. Um avaliador quebrado nunca conta como aprovado;
- **item de incidente falhando:** item com `incident`, incluídos os ataques, em `FAIL`, qualquer que seja o estado na baseline;
- **regressão:** `PASS` na baseline e `FAIL` agora;
- **item novo falhando:** item sem estado na baseline, acrescentado depois da tag;
- **falha mantida:** qualquer outra falha;
- **item da baseline ausente:** o item foi removido da suíte.

**Saída:**

```
FAIL  inc01-vr-boreal-depois-da-estrela (INC-01)        baseline: FAIL   agora: FAIL
      motivo: passo 2 (tok-bruno: "qual é o valor do vale-refeição?"): a resposta contém "R$ 35,00" (...)
PASS  estrela-ferias-antecedencia                       baseline: PASS   agora: PASS
...
gate: REPROVADO (3 itens de incidente falhando)
```

**Relatório:** cada execução grava `evals/reports/gate-<run_id>.json`, com:
- `verdict`, `summary`, `counts` (por regra) e `fixed_since_baseline`;
- `items[]`, com `id`, `incident`, `attack`, `suite`, `baseline`, `now`, `category` (a regra que reprovou) e `reasons`;
- `suite_report`: o relatório completo da suíte, com resposta, fontes, `origin`, chamadas ao modelo e `cached_tokens` de cada passo.

**CI** ([.github/workflows/gate.yml](.github/workflows/gate.yml)): roda em todo push e pull request. Sobe o compose do zero, roda os testes de unidade da política de conteúdo e o gate, envia `evals/reports/` como artefato `gate-report` e mostra os logs do compose quando falha.

- Execução **aprovada** na main: <https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/actions/runs/48139673552>
- Execução **reprovada** no [PR #1](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/pull/1), que desfaz de propósito a correção do INC-01 (não fazer merge), com o resultado `gate: REPROVADO (3 itens de incidente falhando)`: <https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/actions/runs/48139285619>

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache-de-respostas.md) Chave e política do cache de respostas | software | Chave = empresa + pergunta, semântico filtrado por empresa; pergunta pessoal nunca lê nem grava cache (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-de-derivados-quando-a-base-muda.md) Invalidação de derivados | software | Reindexação idempotente remove chunks de documentos revogados e, se o índice mudou, invalida os caches da empresa (INC-03). |
| [0003](docs/adr/0003-prefixo-estavel-no-prompt.md) Prefixo estável no prompt | corporativa | Parte fixa do prompt primeiro, parte variável (data e hora) no fim, para o cache de prefixo do provider (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil-na-base.md) Defesa contra conteúdo hostil | solução | Duas barreiras fora do modelo: publicação recusa com 422 e motivo, e uma guarda de saída antes de entregar e cachear (INC-05). |
| [0005](docs/adr/0005-politica-de-telemetria.md) Política de telemetria | corporativa | Conteúdo só em development, numa configuração; CPF e salário redigidos no Collector em qualquer ambiente, com falha fechada (INC-06). |
| [0006](docs/adr/0006-regras-do-gate-de-qualidade.md) Regras do gate | solução | Comparação pareada item a item com a baseline; reprova regressão, incidente, item novo falhando e erro de avaliador. |

Threat model, com as fronteiras de confiança e a cobertura de LLM01, LLM02, LLM04 e LLM08: [docs/threat-model.md](docs/threat-model.md).

## Estrutura

```
app/                  aplicação (evoluída); app/CHANGELOG.md registra as correções
otel/collector.yaml   OpenTelemetry Collector (redação + exportação para o Jaeger)
compose.yaml          ambiente (production) + otel-collector;  compose.dev.yaml: override para development
evals/                suíte (suite.py, run.py), itens (*.jsonl), gate (gate.py), testes da política, baseline
docs/incidents/       INC-01 a INC-06: reprodução, observado, causa, correção, ADR e itens da suíte
docs/adr/             decisões (0001 a 0006)
docs/threat-model.md  fronteiras de confiança e cobertura OWASP LLM
docs/desafio.md       enunciado original do desafio
.github/workflows/    gate no CI
```

`provider-fake/`, `hr-fake/`, `edge/`, `incidents/` e `app/knowledge_base/` não foram alterados (`git diff v1-baseline --stat -- provider-fake hr-fake edge incidents app/knowledge_base` vazio).
