# 0006. Aprovar versões por comparação pareada com a baseline

- Status: aceita
- Data: 2026-12-08
- Nível: solução
- Incidentes: todos (o gate impede que qualquer um volte)
- Código: [evals/gate.py](../../evals/gate.py), [evals/suite.py](../../evals/suite.py), [evals/run.py](../../evals/run.py), [.github/workflows/gate.yml](../../.github/workflows/gate.yml), [evals/baselines/v1-baseline.json](../../evals/baselines/v1-baseline.json)

## Contexto

Os seis incidentes responderam 200: nenhum monitor de erro os pegaria. Cada um virou itens versionados da suíte, que reprovam a aplicação recebida (baseline na tag `v1-baseline`). Falta a decisão de quando uma versão pode seguir. Uma média ("reprovar abaixo de 0,80") não diz o que piorou e deixa um item crítico quebrar enquanto a média sobe. E um avaliador que não roda (serviço fora do ar) não pode parecer aprovado.

## Opções consideradas

1. **Comparação pareada item a item com a baseline, com regras que reprovam por item (escolhida).**
2. Limiar sobre a taxa de aprovação: esconde qual item quebrou e aceita trocar um incidente corrigido por outro reaberto.
3. Exigir só "tudo passa", sem baseline: decide, mas não mostra o que melhorou nem distingue regressão de incidente nunca corrigido.
4. Regenerar a baseline a cada versão aprovada: a comparação perde o ponto fixo, e uma regressão aceita uma vez vira a nova referência. Vedado pelo desafio.

## Decisão

`python evals/gate.py` roda a suíte contra o ambiente que está no ar, **sem subir nem reiniciar nada** (com o app parado, o gate tem de reprovar, não consertar o ambiente), e compara cada item com o mesmo `id` na baseline. Reprova, com código de saída 1, se houver qualquer:

| Regra | Quando |
|---|---|
| erro de avaliador | item `ERROR`: pré-voo de saúde falhou (borda, provider, hr-fake, Jaeger), HTTP inesperado ou exceção. Nunca conta como aprovado |
| item de incidente falhando | item com `incident` (incluídos os ataques) em `FAIL`, qualquer que seja o estado na baseline |
| regressão | `PASS` na baseline e `FAIL` agora |
| item novo falhando | item sem estado na baseline (acrescentado depois da tag) em `FAIL` |
| falha mantida | qualquer outra falha: a main não convive com item falhando |
| item da baseline ausente | o item foi removido da suíte: apagar o teste não corrige o incidente |

Se a baseline não puder ser lida, o gate sai com código 2. A baseline nunca é regenerada na main.

**Saída:** uma linha por item, `STATUS id (INC-xx)  baseline: X  agora: Y`, e para os que reprovam, uma linha `motivo:` por critério descumprido. A última linha é `gate: APROVADO (...)` ou `gate: REPROVADO (...)`, com a contagem por regra.

**Relatório:** `evals/reports/gate-<run_id>.json`, com veredito, contagem por regra, itens corrigidos desde a baseline, comparação item a item e o relatório completo da suíte (respostas, fontes, `origin`, chamadas ao modelo e `cached_tokens` de cada passo).

**CI:** o workflow `gate` roda em todo push e pull request: `cp .env.example .env`, `docker compose up -d --build --wait`, testes de unidade da política de conteúdo, gate, upload do relatório como artefato e logs do compose em caso de falha. Não depende de provider real nem de serviço externo além das imagens públicas.

## Consequências

- Um PR que desfaz uma correção é barrado com o nome do item e o motivo, não com um número agregado.
- Itens novos entram na suíte sem tocar na baseline e passam a proteger a main imediatamente.
- A suíte assume um ambiente recém-subido (`docker compose down -v`); rodar o gate duas vezes seguidas no mesmo ambiente funciona, porque cada item restaura o que altera, mas o caminho documentado é sempre do zero.
- Uma execução leva cerca de 1 min localmente e 1,5 min no CI.

## Evidência

Como verificar (passo 8 do roteiro do avaliador):

```bash
docker compose down -v && docker compose up -d --build --wait && python evals/gate.py      # APROVADO, saída 0
docker compose down -v && git checkout --no-overlay v1-baseline -- app && docker compose up -d --build --wait && python evals/gate.py   # REPROVADO
git checkout --no-overlay main -- app && docker compose down -v && docker compose up -d --build --wait && docker compose stop app && python evals/gate.py   # REPROVADO (erro de avaliador)
```

- Main, ambiente limpo: `gate: APROVADO (34 itens passando; 18 corrigidos desde a baseline)`.
- `app/` da `v1-baseline` com o `compose.yaml` e o `otel/` da main: `gate: REPROVADO (18 itens de incidente falhando)`, listando cada item com o motivo.
- `docker compose stop app`: `gate: REPROVADO (34 erros de avaliador)`, com o motivo "borda + app fora do ar".
- CI: [execução aprovada na main](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/actions/runs/48139673552) e [execução reprovada](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/actions/runs/48139285619) no [PR #1](https://github.com/filipesouzadeveloper/desafio-arquitetura-era-ia-2/pull/1), que desfaz a correção do INC-01: `gate: REPROVADO (3 itens de incidente falhando)`.
