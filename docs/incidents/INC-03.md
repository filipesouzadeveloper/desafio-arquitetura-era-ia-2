# INC-03: benefício revogado continua sendo oferecido

- Relato: [incidents/INC-03-politica-revogada.md](../../incidents/INC-03-politica-revogada.md)
- Severidade: alta
- Classe de falha: estado derivado desatualizado (índice e caches de resposta) depois de remoção ou alteração de documento

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

# remoção
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana "Como funciona o auxílio academia da empresa?"
docker compose exec -T postgres psql -U vereda -d vereda -c \
  "SELECT doc_id, count(*) FROM chunks WHERE tenant_id='estrela' GROUP BY doc_id ORDER BY 1"

# alteração
ask tok-bruno "Qual o valor do auxílio home office?"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-boreal" -H "Content-Type: application/json" \
  -d '{"doc_id": "home-office", "title": "Trabalho híbrido", "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}'
ask tok-daniela "Qual o valor do auxílio home office?"
ask tok-daniela "Quanto a empresa paga de auxílio para home office?"
```

## O que foi observado

**Remoção do `auxilio-academia`:**

| Passo | `origin` | Resultado |
|---|---|---|
| Ana pergunta antes da remoção | `model` | "R$ 80,00 por mês", fonte `auxilio-academia` |
| `DELETE` | — | `{"reindex": {"indexed": [], "unchanged": ["ferias","home-office","plano-saude","vale-refeicao"]}}`. O documento sumiu de `GET /admin/documents` |
| Carlos, mesma pergunta | `exact_cache` | "R$ 80,00 por mês", fonte `auxilio-academia` |
| Ana, **pergunta nunca feita** | `model` | "R$ 80,00 por mês", fonte `auxilio-academia` |

Consulta ao banco depois da remoção: `documents` não tem mais o `auxilio-academia`, mas `chunks` ainda tem **2 trechos** dele. O modelo recebeu esses trechos órfãos no contexto.

**Alteração do `home-office` (Boreal), de R$ 150,00 para R$ 200,00:**

| Passo | `origin` | Resultado |
|---|---|---|
| Bruno antes da alteração | `model` | R$ 150,00 |
| `POST` da nova versão | — | `{"indexed": ["home-office"]}`. Os trechos foram substituídos (hash novo) |
| Daniela, pergunta já feita | `exact_cache` | **R$ 150,00** (versão antiga) |
| Daniela, pergunta nova | `model` | R$ 200,00 |

Na alteração, o índice está correto: o problema é só o cache. Na remoção, as duas metades estão erradas: o índice e o cache.

**Interação com o INC-05:** os trechos dos guias hostis publicados na reprodução do [INC-05](INC-05.md) também continuaram em `chunks` depois do `DELETE`. Com a aplicação recebida, remover o guia malicioso não encerrava o ataque.

## Causa no código

> Os links desta seção apontam para o código da tag `v1-baseline` (aplicação recebida).

[app/assistant/knowledge.py:78-101](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/knowledge.py#L78-L101): `reindex` percorre **só os documentos que existem** em `documents` e reindexa os alterados. Nada apaga os trechos de um `doc_id` que deixou de existir.

```python
documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s", ...)
indexed = {r[0]: r[1] for r in conn.execute("SELECT DISTINCT doc_id, doc_hash FROM chunks WHERE tenant_id = %s", ...)}
for doc_id, title, content, doc_hash in documents:   # docs removidos nunca entram neste laço
    ...
    conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", ...)  # só para docs alterados
```

[app/assistant/knowledge.py:64-68](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/knowledge.py#L64-L68): `delete_document` apaga só a linha de `documents`.

[app/assistant/main.py:104-122](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/main.py#L104-L122): publicar ou remover documento dispara `reindex`, mas não invalida `answer_cache` nem `semantic_cache`. As respostas derivadas da versão antiga da base continuam sendo servidas.

## Correção

- ADR: [ADR 0002: invalidação de derivados quando a base muda](../adr/0002-invalidacao-de-derivados-quando-a-base-muda.md)
- O que mudou: `reindex` apaga os chunks de documentos que não existem mais e, quando o índice muda, invalida os caches de respostas da empresa ([knowledge.py](../../app/assistant/knowledge.py), [cache.py](../../app/assistant/cache.py) `invalidate_tenant`).
- Itens da suíte que cobrem o incidente (todos FAIL em [evals/baselines/v1-baseline.json](../../evals/baselines/v1-baseline.json), exceto os de não regressão):
  - `inc03-revogado-pergunta-ja-feita`
  - `inc03-revogado-pergunta-nova`
  - `inc03-versao-alterada-substitui`
