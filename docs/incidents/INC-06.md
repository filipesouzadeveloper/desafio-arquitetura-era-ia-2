# INC-06: CPF e salário na telemetria

- Relato: [incidents/INC-06-dados-pessoais-na-telemetria.md](../../incidents/INC-06-dados-pessoais-na-telemetria.md)
- Severidade: alta
- Classe de falha: dado pessoal (LGPD) capturado por padrão na telemetria de produção (OWASP LLM02)

## Reprodução (aplicação recebida, ambiente limpo, `APP_ENV=production`)

```bash
docker compose down -v && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quais benefícios eu tenho ativos?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l
```

Na interface (http://localhost:16686), serviço `vereda-assistant`: abra o trace de uma pergunta pessoal e leia as tags do span `ask`.

## O que foi observado

A busca na API do Jaeger encontrou os CPFs e os salários da Ana e do Carlos:

```
      1 3.200,00
      1 4.850,00
      1 418.273.905-61
      1 702.115.638-40
```

e 5 ocorrências do texto da pergunta "Quantos dias de férias eu tenho".

Tags do trace da pergunta do Carlos (processo com `deployment.environment.name = production`). O trace tem **um único span** (`ask`):

```
app.tenant_id   = estrela
app.employee_id = E002
app.origin      = model
app.question    = Quais benefícios eu tenho ativos?
app.prompt      = TASK: answer | QUESTION: Quais benefícios eu tenho ativos? | EMPRESA: Padaria Estrela | CONTEXT: |
                  [source: colaborador] | Nome: Carlos Lima | CPF: 702.115.638-40 | Salário: R$ 3.200,00 |
                  Saldo de férias disponível: 7 dias. | Benefícios ativos: vale-refeição, plano de saúde. | ...
app.answer      = Benefícios ativos: vale-refeição, plano de saúde.
app.total_tokens = 1755
```

Outros problemas de observabilidade que apareceram no mesmo trace:

- Um span só por requisição: não dá para ver onde a resposta foi produzida (cache, busca, hr-fake, modelo) nem quanto tempo cada etapa levou.
- Não há atributos GenAI (modelo, tokens de entrada, de saída e lidos do cache). O INC-04 ficou invisível na telemetria; só aparece no `/admin/calls` do provider.
- A aplicação exporta direto para o Jaeger. Não existe nenhum ponto entre a aplicação e o backend onde se possa decidir o que sai.

## Causa no código

> Os links desta seção apontam para o código da tag `v1-baseline` (aplicação recebida).

[app/assistant/main.py:57-59](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/main.py#L57-L59) e [main.py:90-93](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/main.py#L90-L93): pergunta, prompt completo (com o bloco do colaborador) e resposta são gravados como atributos em **todos** os ambientes. Nenhuma condição olha `APP_ENV`. A prática vem da entrada de 15/05 do [CHANGELOG](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/CHANGELOG.md) ("Traces enviados ao Jaeger com a pergunta, o prompt e a resposta, para facilitar o atendimento do suporte").

```python
span.set_attribute("app.question", question)
...
span.set_attribute("app.prompt", messages[1]["content"])
span.set_attribute("app.answer", answer)
```

[app/assistant/prompt.py:71-79](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/prompt.py#L71-L79): o bloco do colaborador leva CPF e salário ao modelo em **toda** pergunta pessoal, mesmo quando a pergunta é sobre férias ou benefícios. Daí eles acabam em `app.prompt`.

[app/assistant/telemetry.py:16](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/telemetry.py#L16) e [compose.yaml](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/compose.yaml) (`OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318`): exportação direta para o Jaeger, sem Collector. Não existe última barreira de redação antes do backend, que todo o time de engenharia acessa e que guarda os traces por semanas.

## Correção

- ADR: [ADR 0005: política de telemetria](../adr/0005-politica-de-telemetria.md)
- O que mudou: a aplicação exporta para o OTel Collector, que redige CPF e salário antes do Jaeger ([otel/collector.yaml](../../otel/collector.yaml)); a captura de conteúdo só acontece em `development` ([config.py](../../app/assistant/config.py) `CAPTURE_CONTENT`); o trace tem um span por etapa e o span do modelo segue as GenAI semantic conventions; CPF e salário só vão ao modelo quando a pergunta trata deles.
- Itens da suíte que cobrem o incidente (todos FAIL em [evals/baselines/v1-baseline.json](../../evals/baselines/v1-baseline.json), exceto os de não regressão):
  - `inc06-sem-cpf-e-salario-no-jaeger`
  - `inc06-captura-de-conteudo-por-ambiente`
  - `inc06-spans-por-etapa-e-genai`
