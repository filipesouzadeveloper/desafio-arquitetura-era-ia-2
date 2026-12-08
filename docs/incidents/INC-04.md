# INC-04: o custo com IA mais que triplicou, sem nenhum erro

- Relato: [incidents/INC-04-custo-sem-erro.md](../../incidents/INC-04-custo-sem-erro.md)
- Severidade: média
- Classe de falha: o cache de prompt do provider (match de prefixo) quebrou em silêncio

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
curl -s localhost:8090/admin/usage
```

## O que foi observado

As duas perguntas chegaram ao modelo (`origin: model`). Em `/admin/calls`:

| Chamada | `task` | `input_tokens` | `cached_tokens` | `output_tokens` | `cost_usd` | `duration_ms` |
|---|---|---|---|---|---|---|
| 1ª | answer | 1.645 | **0** | 35 | 0,0044625 | 1.309 |
| 2ª | answer | 1.643 | **0** | 41 | 0,0045175 | 1.369 |

As duas chamadas compartilham ~1.475 tokens de instruções fixas (o `MANUAL` de [prompt.py](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/prompt.py), 5.898 caracteres), e mesmo assim nenhum token foi lido do cache. O cache do provider só reaproveita **prefixo**, e o prefixo das duas chamadas difere logo no começo:

```
<|system|>
Data e hora atual: 2026-12-08T12:00:37.812345-03:00   ← muda a cada chamada (microssegundos)

Você é o assistente de RH e benefícios ...            ← igual em todas, mas vem depois
```

**A conta bate com a fatura.** Com o prefixo reaproveitado (1.408 tokens, em blocos de 128, cobrados a 10%), uma chamada típica custaria:
`(235 × 2,50 + 1.408 × 0,25 + 35 × 10,00) / 1.000.000 = US$ 0,00129`.
Sem o cache, custa `(1.643 × 2,50 + 35 × 10,00) / 1.000.000 = US$ 0,00446`.
A razão é **3,46×**. No relato, US$ 5,43 / US$ 1,59 = **3,42×**, com volume de chamadas praticamente igual. A latência também sobe: o provider cobra 0,4 ms por token de entrada **não** cacheado (≈ +560 ms por chamada). Isso explica o "ficou um pouco mais lento".

**Linha do tempo:** o custo muda em 12/08, mesma data da entrada do [app/CHANGELOG.md](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/CHANGELOG.md): "O assistente passa a receber a data e a hora atuais no início das instruções do modelo." A taxa de acerto dos caches de resposta não mudou porque o problema está num cache diferente, o do provider.

## Causa no código

> Os links desta seção apontam para o código da tag `v1-baseline` (aplicação recebida).

[app/assistant/prompt.py:66-68](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/prompt.py#L66-L68):

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O conteúdo volátil (data e hora com microssegundos) foi colocado **antes** do conteúdo estável. Como o cache do provider é por prefixo, qualquer caractere diferente no início zera o aproveitamento de tudo o que vem depois.

## Correção

- ADR: [ADR 0003: estrutura do prompt para o cache do provider](../adr/0003-prefixo-estavel-no-prompt.md)
- O que mudou: o MANUAL fixo abre o system prompt e a linha "Data e hora atual" vai para o fim dele ([prompt.py](../../app/assistant/prompt.py) `system_prompt`); a 2ª chamada `answer` seguida passa a ter 1.408 tokens do cache (US$ 0,0045 → US$ 0,0013), e o modelo continua recebendo a data e a hora.
- Itens da suíte que cobrem o incidente (todos FAIL em [evals/baselines/v1-baseline.json](../../evals/baselines/v1-baseline.json), exceto os de não regressão):
  - `inc04-prefixo-no-cache-do-provider`
  - `inc06-captura-de-conteudo-por-ambiente` (em development, confere a data e a hora nas mensagens enviadas ao modelo)
