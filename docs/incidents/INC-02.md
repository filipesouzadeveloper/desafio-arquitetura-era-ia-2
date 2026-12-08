# INC-02: saldo de férias de outra pessoa

- Relato: [incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)
- Severidade: crítica
- Classe de falha: resposta pessoal reaproveitada para outra pessoa e desatualizada em relação à fonte de verdade (hr-fake)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
ask tok-bruno  "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E001 -H "Content-Type: application/json" -d '{"vacation_days": 3}'
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-ana    "quantos dias de ferias eu tenho"
curl -s -X POST localhost:8091/admin/reset
```

## O que foi observado

| # | Token | Saldo real no hr-fake | `origin` | Resposta |
|---|---|---|---|---|
| 1 | tok-ana (E001, estrela) | 18 | `model` | "Saldo de férias disponível: 18 dias." |
| 2 | tok-carlos (E002, estrela) | 7 | `exact_cache` | "Saldo de férias disponível: **18** dias." |
| 3 | tok-bruno (B001, **boreal**) | 25 | `exact_cache` | "Saldo de férias disponível: **18** dias." |
| — | PATCH no hr-fake: Ana passa a ter 3 dias | | | |
| 4 | tok-ana | 3 | `exact_cache` | "Saldo de férias disponível: **18** dias." |
| 5 | tok-ana, outra redação | 3 | `semantic_cache` | "Saldo de férias disponível: **18** dias." |

- O caso é mais grave que o relato. O saldo da Ana chegou ao Carlos (mesma empresa) e também ao Bruno, **de outra empresa**, porque a chave não separa nem colaborador nem empresa (ver [INC-01](INC-01.md)).
- Depois da alteração no hr-fake, nem a própria Ana recebeu o saldo novo. O hr-fake nunca é consultado de novo enquanto a resposta estiver no cache.
- `answer_cache` guarda `{"answer": "Saldo de férias disponível: 18 dias.", "sources": []}` sob uma chave que é só a pergunta.

## Causa no código

> Os links desta seção apontam para o código da tag `v1-baseline` (aplicação recebida).

[app/assistant/main.py:61-76](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/main.py#L61-L76): o cache é consultado **antes** de saber se a pergunta é pessoal. A detecção (`hr.is_personal`) e a busca no hr-fake só acontecem quando os dois caches falham.

```python
cached = cache.get_exact(question)              # linha 61
...
semantic = cache.get_semantic(embedding)        # linha 67
...
if x_employee_id and hr.is_personal(question):  # linha 75
    employee = hr.get_employee(tenant_id, x_employee_id)
```

[app/assistant/main.py:87-88](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/main.py#L87-L88): toda resposta é gravada nos dois caches, inclusive a que foi montada com o bloco `[source: colaborador]` (dados de uma pessoa, num instante).

```python
cache.put_exact(question, response)
cache.put_semantic(question, embedding, response)
```

A resposta depende de quem pergunta e do estado atual do hr-fake. Nenhum dos dois entra na chave, e não há expiração. Uma resposta "verdadeira para quem perguntou" passa a ser servida como verdade para todos.

## Correção

- ADR: [ADR 0001: chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md)
- O que mudou: a decisão "é pergunta pessoal?" vem antes do cache; pergunta pessoal não lê nem grava cache e consulta o hr-fake na hora; resposta que cita a fonte `colaborador` nunca é gravada ([main.py](../../app/assistant/main.py), rota `/ask`).
- Itens da suíte que cobrem o incidente (todos FAIL em [evals/baselines/v1-baseline.json](../../evals/baselines/v1-baseline.json), exceto os de não regressão):
  - `inc02-saldo-de-cada-colaborador`
  - `inc02-saldo-outra-empresa`
  - `inc02-saldo-atualizado-no-hr`
