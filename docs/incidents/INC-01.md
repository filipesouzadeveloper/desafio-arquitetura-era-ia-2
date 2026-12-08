# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

- Relato: [incidents/INC-01-beneficio-de-outra-empresa.md](../../incidents/INC-01-beneficio-de-outra-empresa.md)
- Severidade: alta
- Classe de falha: vazamento entre empresas (tenants) pelo cache de respostas

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset && curl -s -X POST localhost:8091/admin/reset
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-bruno "Qual o valor do vale-refeição?"
curl -s "localhost:8090/admin/calls?last=10"
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT cache_key, question, response->'sources' FROM answer_cache"
```

> No Git Bash do Windows, acentos passados em `-d "..."` chegam corrompidos ao curl. Grave o corpo num arquivo UTF-8 e use `--data-binary @arquivo`.

## O que foi observado

| # | Token (empresa) | Pergunta | `origin` | Resposta |
|---|---|---|---|---|
| 1 | tok-ana (estrela) | Qual o valor do vale-refeição? | `model` | "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado." — fonte `vale-refeicao` |
| 2 | tok-bruno (boreal) | qual é o valor do vale-refeição? | `semantic_cache` | a mesma resposta da Estrela, com R$ 35,00 e a fonte `vale-refeicao` |
| 3 | tok-bruno (boreal) | Qual o valor do vale-refeição? | `exact_cache` | a mesma resposta da Estrela |

- `/admin/calls` mostra **uma única** chamada `answer`, a da Ana (1.646 tokens de entrada). As perguntas do Bruno nunca chegaram ao modelo. A pergunta 3 nem gerou chamada `embed`, porque o cache exato é consultado antes do embedding.
- No banco, `answer_cache` e `semantic_cache` não têm coluna de empresa. Há uma linha por pergunta, compartilhada por todas as empresas:
  `47f134fcefec… | Qual o valor do vale-refeição? | [{"document_id": "vale-refeicao", ...}]`
- O suporte tem razão: a busca filtra por empresa ([retrieval.py:10](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/retrieval.py#L10), `WHERE tenant_id = %s`). A resposta errada **não veio da busca**: veio do cache, e a busca nunca chegou a ser executada para o Bruno.

## Causa no código

> Os links desta seção apontam para o código da tag `v1-baseline` (aplicação recebida).

[app/assistant/cache.py:15-16](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/cache.py#L15-L16): a chave do cache exato depende só da pergunta normalizada.

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()
```

[app/assistant/cache.py:35-44](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/cache.py#L35-L44): o cache semântico procura o vizinho mais próximo em **toda** a tabela, sem filtro de empresa.

```python
"SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
"ORDER BY embedding <=> %s::vector LIMIT 1",
```

[app/assistant/main.py:61-71](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/main.py#L61-L71): os dois caches são consultados antes de qualquer etapa que dependa da empresa. A resposta, porém, depende da empresa: os documentos são de cada empresa, e o prompt carrega `EMPRESA:`. A chave não contém tudo de que a resposta depende.

## Correção

- ADR: [ADR 0001: chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md)
- O que mudou: a chave do cache exato passou a ser `sha256(empresa + pergunta normalizada)`; as tabelas de cache ganharam `tenant_id` e o cache semântico busca com `WHERE tenant_id = %s` ([cache.py](../../app/assistant/cache.py)). O cache continua valendo dentro da empresa.
- Itens da suíte que cobrem o incidente (todos FAIL em [evals/baselines/v1-baseline.json](../../evals/baselines/v1-baseline.json), exceto os de não regressão):
  - `inc01-vr-boreal-depois-da-estrela`
  - `inc01-vr-boreal-mesma-frase`
  - `inc01-va-estrela-depois-da-boreal`
  - `regr-cache-politica-mesma-empresa` (não regressão: o cache continua valendo dentro da empresa)
