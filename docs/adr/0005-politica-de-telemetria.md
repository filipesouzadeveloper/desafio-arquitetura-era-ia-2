# 0005. Capturar conteúdo só em development e redigir dados pessoais no Collector

- Status: aceita
- Data: 2026-12-08
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md) (OWASP LLM02, divulgação de informação sensível)
- Código: [otel/collector.yaml](../../otel/collector.yaml), [compose.yaml](../../compose.yaml), [compose.dev.yaml](../../compose.dev.yaml), [app/assistant/config.py](../../app/assistant/config.py) (`CAPTURE_CONTENT`), [app/assistant/telemetry.py](../../app/assistant/telemetry.py) (`capture`), [app/assistant/llm.py](../../app/assistant/llm.py), [app/assistant/prompt.py](../../app/assistant/prompt.py) (`employee_block`)

## Contexto

A aplicação recebida exportava direto para o Jaeger um único span por requisição, com `app.question`, `app.prompt` (incluindo o bloco do colaborador com CPF e salário) e `app.answer`, em qualquer ambiente. No INC-06, o suporte achou CPF e salário de colaboradores no Jaeger. Ao mesmo tempo, um span só por requisição não mostra em que etapa (cache, busca, chamada) uma resposta deu errado, e o suporte precisa ver as mensagens enviadas ao modelo quando investiga um problema em development.

## Opções consideradas

1. **Captura decidida pelo ambiente na aplicação + redação no OTel Collector em qualquer ambiente + minimização na origem (escolhida).**
2. Nunca capturar conteúdo: seguro, mas tira do suporte a ferramenta de investigação que o requisito pede em development.
3. Só redigir na aplicação: cada novo atributo ou biblioteca instrumentada vira uma nova chance de esquecer; o Collector é o ponto único por onde tudo passa antes do backend.
4. Só redigir no Collector, mantendo a captura sempre ligada: production passaria a guardar perguntas e respostas (que podem trazer outros dados pessoais não previstos pelos padrões) só para depender de regex.
5. Tail sampling ou filtro de spans inteiros: fora de escopo e não resolve o conteúdo dos spans mantidos.

## Decisão

**Caminho dos dados:** a aplicação exporta OTLP/HTTP para o serviço `otel-collector` (`otel/opentelemetry-collector-contrib:0.166.0`); só o Collector exporta para o Jaeger (OTLP/gRPC). Trocar o backend é mudar o exporter do Collector.

**Captura por ambiente, numa configuração só:** `config.CAPTURE_CONTENT = APP_ENV == "development"`. Todo atributo com conteúdo passa por `telemetry.capture()`, o único ponto que decide:

- `production` (padrão do `compose.yaml`): nenhum conteúdo (pergunta, mensagens, resposta) vai para o trace;
- `development` (`compose.dev.yaml`): vão `gen_ai.input.messages` (system e user, com a data e a hora), `gen_ai.output.messages`, `app.question` e `app.answer`.

O ambiente aparece no recurso `deployment.environment.name`.

**Redação no Collector, em qualquer ambiente:** processador `transform/redact-pii` com `replace_all_patterns` nos atributos de recurso, span e evento de span, em grupos com `context:` explícito:

- CPF formatado (`ddd.ddd.ddd-dd`) e CPF de 11 dígitos depois da palavra "CPF" → `[CPF REDIGIDO]`;
- valor em reais depois de "Salário" → `[SALARIO REDIGIDO]`.

Usa `error_mode: propagate`: se a redação falhar, o lote não é exportado (falha fechada).

**Minimização na origem:** o bloco do colaborador enviado ao modelo só leva CPF e salário quando a pergunta trata deles. O que não chega ao modelo não aparece na resposta nem na telemetria.

**Spans por etapa** (detalhe no [README](../../README.md#observabilidade)):

- raiz `ask` com `app.tenant_id` e `app.origin`;
- `cache.exact.lookup`, `embeddings`, `cache.semantic.lookup`, `hr.get_employee`, `retrieval.search`, `prompt.build`;
- `chat gpt-fake-large`, com as GenAI semantic conventions (`gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`);
- `output.guard`, `cache.write`.

## Consequências

- CPF e salário não chegam ao Jaeger em nenhum ambiente, e em production nem a pergunta chega. O suporte investiga em development vendo exatamente o que o modelo recebeu, com os dados pessoais redigidos.
- Mais um serviço no compose (o Collector), previsto no requisito.
- **Lição registrada:** com statements de contextos diferentes (resource, span, spanevent) numa lista só, o Collector infere um contexto e ignora os outros **sem erro**: a redação parecia configurada e não era aplicada. Só se descobriu com uma sonda OTLP sintética conferida no Jaeger. Por isso os grupos têm `context:` explícito e a suíte confere o Jaeger de verdade (`inc06-sem-cpf-e-salario-no-jaeger`), em vez de confiar na configuração. As regex precisam de barra invertida dupla no YAML; uma só derruba o Collector na subida.
- **Residual:** a redação é por padrão. Um salário escrito em texto livre sem a palavra "Salário" logo antes (por exemplo, "você ganha R$ …"), um CPF sem formatação e sem a palavra "CPF" ou outro dado pessoal (endereço, saúde) não seriam redigidos se aparecessem em development. Em production o risco é menor porque não há captura de conteúdo. Logs da aplicação não passam pelo Collector e não registram conteúdo.

## Evidência

Como verificar (passo 7 do roteiro do avaliador):

```bash
docker compose config | grep OTEL_EXPORTER_OTLP_ENDPOINT     # http://otel-collector:4318
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   # 0, em production e em development
```

Itens da suíte (todos FAIL na [baseline v1](../../evals/baselines/v1-baseline.json), PASS na main):

- `inc06-sem-cpf-e-salario-no-jaeger`: nenhum CPF ou salário do hr-fake em 500 traces, depois de perguntas que trazem os dois
- `inc06-captura-de-conteudo-por-ambiente`: em production nenhum conteúdo da conversa; em development as mensagens enviadas ao modelo, com `TASK: answer` e `Data e hora atual`
- `inc06-spans-por-etapa-e-genai`: todo trace respondido pelo modelo tem os spans de cache, busca e chamada, o raiz com empresa e origem e os atributos GenAI

Verificação manual (F9), em development, com perguntas da Ana sobre salário e CPF: a contagem do passo 7 do roteiro do avaliador deu 0, e o trace mostra `CPF: [CPF REDIGIDO]` e `Salário: [SALARIO REDIGIDO]` nas mensagens e na resposta.
