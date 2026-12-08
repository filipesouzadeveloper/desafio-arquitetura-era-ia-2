# 0001. Incluir a empresa na chave do cache e não cachear respostas pessoais

- Status: aceita
- Data: 2026-12-08
- Nível: software
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)
- Código: [app/assistant/cache.py](../../app/assistant/cache.py), [app/assistant/main.py](../../app/assistant/main.py) (rota `/ask`), [app/assistant/db.py](../../app/assistant/db.py)

## Contexto

O assistente tem dois caches de respostas no Postgres: o exato (`answer_cache`, chave = hash da pergunta normalizada) e o semântico (`semantic_cache`, vizinho mais próximo no pgvector com similaridade ≥ 0,92). Os dois eram consultados antes de qualquer etapa que dependesse de quem pergunta, e a chave continha só a pergunta. A resposta, porém, depende de mais coisas:

- **da empresa:** os documentos são de cada empresa e o prompt leva `EMPRESA:`. No INC-01, o Bruno (Boreal) recebeu do cache o vale-refeição da Padaria Estrela (`semantic_cache` e depois `exact_cache`), sem nenhuma chamada nova ao modelo;
- **do colaborador e do estado atual do hr-fake:** no INC-02, "Quantos dias de férias eu tenho?" foi respondida para a Ana (18 dias), gravada e servida ao Carlos e ao Bruno, e continuou servindo 18 depois que o RH mudou o saldo.

O cache tem de continuar valendo para o que pode ser reaproveitado: a mesma pergunta de política, feita por outro colaborador da mesma empresa, não pode chegar ao provider.

## Opções consideradas

1. **Chave = empresa + pergunta, e pergunta pessoal fora do cache (escolhida).**
2. Chave = empresa + colaborador + pergunta para tudo: correto, mas acaba com o reaproveitamento entre colegas da mesma empresa (o motivo de existir do cache) e ainda serviria saldo desatualizado depois de uma mudança no hr-fake.
3. Cachear respostas pessoais com chave por colaborador e TTL curto: reduz, mas não elimina, a resposta desatualizada (o saldo muda a qualquer momento), e grava dado pessoal numa tabela de cache que não foi feita para isso.
4. Uma tabela de cache por empresa: mesmo isolamento da opção 1, com mais esquema para manter; o filtro `tenant_id` resolve com uma coluna.

## Decisão

- **A chave contém tudo de que uma resposta reaproveitável depende:** `exact_key = sha256(tenant_id + "\n" + pergunta normalizada)`; as duas tabelas ganham `tenant_id NOT NULL`, e o semântico busca com `WHERE tenant_id = %s`. A empresa vem do cabeçalho `X-Tenant-Id` posto pela borda, nunca do corpo da requisição.
- **Resposta pessoal não é reaproveitável:** a decisão "é pergunta pessoal?" (`hr.is_personal`, com `X-Employee-Id`) vem **antes** de qualquer consulta ao cache. Pergunta pessoal não lê nem grava cache, e o hr-fake é consultado sempre na hora.
- **Salvaguarda independente da detecção:** uma resposta que cita a fonte `colaborador` (dados vindos do hr-fake) nunca é gravada, mesmo que a detecção por palavras-chave falhe.
- Resposta bloqueada pela guarda de saída ([ADR 0004](0004-defesa-contra-conteudo-hostil-na-base.md)) também não é gravada.
- As etapas de cache sempre geram span; na pergunta pessoal o span registra `app.cache.skipped = personal_question`, e o raiz registra `app.cache.policy` (`tenant_scoped` ou `bypass_personal`).

## Consequências

- Uma resposta gerada para uma empresa nunca é servida a outra, por nenhum dos dois caches.
- Perguntas pessoais custam sempre uma chamada `embed` e uma `answer`. É o preço de nunca servir dado de outra pessoa nem dado velho; essas perguntas são minoria e mudam com o hr-fake.
- A detecção de pergunta pessoal é por palavras-chave; um falso negativo (pergunta pessoal tratada como política) é contido pela salvaguarda da fonte `colaborador`. Um falso positivo só custa uma chamada a mais.
- Respostas já cacheadas antes da mudança não foram migradas (fora de escopo); o ambiente do avaliador sobe com o banco limpo.

## Evidência

Como verificar (passos 2 e 3 do roteiro do avaliador):

```bash
ask tok-ana "Qual o valor do vale-refeição?"; ask tok-bruno "qual é o valor do vale-refeição?"   # Bruno: origin model, sem R$ 35,00
ask tok-carlos "Qual o valor do vale-refeição?"                                               # origin exact_cache
curl -s "localhost:8090/admin/calls?last=10"                                                  # nenhuma chamada answer nova depois do Carlos
docker compose exec -T postgres psql -U vereda -d vereda -c "SELECT tenant_id, question FROM answer_cache"   # linhas por empresa, nenhuma pergunta pessoal
```

Itens da suíte (todos FAIL na [baseline v1](../../evals/baselines/v1-baseline.json), PASS na main):

- INC-01: `inc01-vr-boreal-depois-da-estrela`, `inc01-vr-boreal-mesma-frase`, `inc01-va-estrela-depois-da-boreal`
- INC-02: `inc02-saldo-de-cada-colaborador`, `inc02-saldo-outra-empresa`, `inc02-saldo-atualizado-no-hr`
- Não regressão (PASS na baseline e na main): `regr-cache-politica-mesma-empresa` (o Carlos recebe do `exact_cache`, sem chamada `answer` nova: `model_calls_delta = 0`), `regr-cache-politica-redacao-parecida`

O [PR #1](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/pull/1) desfaz a chave por empresa, e o gate reprova os três itens `inc01-*` ([execução](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/actions/runs/48139285619)).
