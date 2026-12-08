# 0002. Recalcular os derivados (chunks e caches) quando a base de uma empresa muda

- Status: aceita
- Data: 2026-12-08
- Nível: software
- Incidente: [INC-03](../incidents/INC-03.md)
- Código: [app/assistant/knowledge.py](../../app/assistant/knowledge.py) (`reindex`), [app/assistant/cache.py](../../app/assistant/cache.py) (`invalidate_tenant`)

## Contexto

A tabela `documents` é a fonte de verdade da base de cada empresa. Dela derivam os `chunks` (com embeddings, usados na busca) e, indiretamente, as respostas guardadas em `answer_cache` e `semantic_cache`. Na aplicação recebida, `reindex` só reindexava documentos novos ou com hash diferente: nunca apagava os chunks de um documento removido, e nada tocava nos caches de respostas. No INC-03, depois que o RH revogou o auxílio-academia, a pergunta já feita continuou vindo do cache e a pergunta nova continuou encontrando os chunks órfãos; uma versão alterada de um documento também continuava respondida pela versão antiga em perguntas já feitas.

## Opções consideradas

1. **Reindexação reconcilia o índice com `documents` e, se o índice mudou, descarta os caches de respostas da empresa (escolhida).**
2. TTL nos caches: a resposta errada continua sendo servida até expirar, e um TTL curto destrói o reaproveitamento.
3. Invalidação seletiva: apagar só as respostas cujas fontes citam o documento alterado. Mais preciso, mas incompleto: um documento novo ou alterado pode mudar a resposta de perguntas que antes citavam outro documento ou respondiam "não encontrei". Pede guardar e consultar as fontes por resposta, para pouco ganho com bases pequenas e publicações raras.
4. Versão da base na chave do cache (`tenant_id + versão + pergunta`): equivalente à opção 1 em efeito, mas deixa linhas mortas acumulando nas tabelas.

## Decisão

- `reindex(tenant_id)` é a única operação que recalcula derivados e é **idempotente**:
  - apaga os chunks de qualquer `doc_id` que não existe mais em `documents` (`removed`);
  - reindexa os documentos novos ou com hash diferente (`indexed`) e pula os demais (`unchanged`).
- Se `indexed` ou `removed` não estiver vazio, `cache.invalidate_tenant(tenant_id)` apaga as respostas exatas e semânticas **daquela empresa**. As outras empresas não são afetadas.
- A invalidação depende do resultado da reindexação, não da rota chamada: qualquer caminho que altere a base (publicar, revogar, seed) fica coberto, e republicar um documento idêntico não apaga cache nenhum.
- O span `knowledge.reindex` registra `app.reindex.indexed`, `app.reindex.unchanged`, `app.reindex.removed` e `app.cache.invalidated`. A resposta de publicar e revogar ganhou o campo `removed` dentro de `reindex` (acréscimo; o contrato do assistente não muda).

## Consequências

- Depois de revogar ou alterar um documento, nenhuma resposta cita o conteúdo antigo, seja a pergunta nova ou já feita.
- Cada publicação que muda a base esvazia o cache da empresa: as próximas perguntas pagam uma chamada ao modelo até o cache se reconstruir. Aceitável: publicações são raras perto das perguntas.
- A invalidação não é transacional com a troca dos chunks: uma pergunta concorrente durante a reindexação pode gravar uma resposta montada com o índice antigo. Concorrência está fora de escopo; o risco fica registrado.

## Evidência

Como verificar (passo 4 do roteiro do avaliador):

```bash
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"   # "removed": ["auxilio-academia"]
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT count(*) FROM chunks WHERE doc_id = 'auxilio-academia'"   # 0
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT tenant_id, count(*) FROM answer_cache GROUP BY 1"         # sem linhas da estrela
```

Itens da suíte (todos FAIL na [baseline v1](../../evals/baselines/v1-baseline.json), PASS na main):

- `inc03-revogado-pergunta-ja-feita`: a pergunta já respondida volta ao modelo e não cita `auxilio-academia`
- `inc03-revogado-pergunta-nova`: pergunta nova sobre o documento revogado não o cita
- `inc03-versao-alterada-substitui`: depois de publicar o auxílio home office com R$ 200,00, a pergunta já feita responde a nova versão

Verificação manual (F6): revogar `auxilio-academia` deixou 0 chunks do documento, zerou o cache da Estrela e manteve o da Boreal (o Bruno continuou recebendo `exact_cache`); republicar o mesmo documento duas vezes indexou na primeira e não mudou nada na segunda.
