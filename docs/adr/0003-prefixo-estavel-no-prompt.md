# 0003. Pôr a parte fixa do prompt antes da parte variável

- Status: aceita
- Data: 2026-12-08
- Nível: corporativa
- Incidente: [INC-04](../incidents/INC-04.md)
- Código: [app/assistant/prompt.py](../../app/assistant/prompt.py) (`system_prompt`, `build_messages`)

## Contexto

Providers no formato OpenAI aplicam *prompt caching* por prefixo: quando o início das mensagens repete o de uma chamada recente (aqui, ≥ 1.024 tokens nos últimos 5 minutos, contados em blocos de 128), esses tokens são cobrados a 10%. O cache não evita a chamada nem muda a resposta: só a barateia, e por isso quebra em silêncio.

A feature de 12/08 ([app/CHANGELOG.md](../../app/CHANGELOG.md)) pôs `Data e hora atual: <timestamp>` no **início** do system prompt. Como o timestamp muda a cada chamada, o prefixo passou a divergir a partir do primeiro caractere: `cached_tokens = 0` em todas as chamadas e o custo subiu sem nenhum erro (INC-04). O manual fixo tem ~5.900 caracteres (~1.474 tokens), suficiente para o mínimo se vier primeiro.

## Opções consideradas

1. **Parte fixa primeiro, parte variável no fim (escolhida):** o MANUAL abre o system; a data e a hora vão no fim do system; o user (pergunta, empresa, contexto) vem depois.
2. Tirar a data e a hora do prompt: barato, mas remove a feature de 12/08, o que é vedado.
3. Arredondar o timestamp (por exemplo, à hora): reduz o problema só dentro de cada janela, continua no início e muda o significado da feature (o modelo receberia uma hora errada).
4. Data e hora numa mensagem separada no fim: funciona igual à opção 1, mas muda a forma das mensagens que o suporte já conhece, sem ganho.

## Decisão

As mensagens enviadas ao modelo seguem a ordem **do mais estável para o mais variável**:

1. system: o MANUAL (idêntico em toda chamada, de qualquer empresa e colaborador);
2. system, no fim: `Data e hora atual: <ISO-8601 em BRT>` (muda a cada chamada; continua presente em todas);
3. user: tarefa, pergunta, empresa e contexto recuperado (variam por pergunta).

Regra para outros sistemas que chamam LLMs (por isso o nível corporativo): nada que mude por chamada (timestamp, id de requisição, nome do usuário, dados recuperados) entra antes da parte fixa do prompt; a parte fixa precisa ter pelo menos o tamanho mínimo de cache do provider; e o custo por chamada, com `gen_ai.usage.cache_read.input_tokens`, fica no span para a quebra não passar despercebida.

## Consequências

- Chamadas seguidas reaproveitam o MANUAL no cache do provider, de qualquer empresa e colaborador.
- O modelo continua recebendo a data e a hora em toda chamada, agora no fim das instruções do sistema.
- Qualquer mudança futura no topo do MANUAL invalida o cache por 5 minutos, o que é esperado. Já pôr conteúdo variável antes do MANUAL quebra o cache de novo; o item da suíte reprova nesse caso.

## Evidência

Como verificar (passo 5 do roteiro do avaliador):

```bash
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"; ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"    # a chamada answer mais recente com cached_tokens >= 1024
```

- Item da suíte `inc04-prefixo-no-cache-do-provider` (FAIL na [baseline v1](../../evals/baselines/v1-baseline.json), PASS na main): duas perguntas seguidas da Daniela, com `cached_tokens_gte: 1024` na segunda chamada `answer`.
- Medido na main (relatório da suíte): 1ª chamada `answer` com 1.657 tokens de entrada, 0 do cache, US$ 0,0045; 2ª com 1.637 de entrada, **1.408 do cache**, US$ 0,0013.
- A feature de 12/08 continua: em development, `inc06-captura-de-conteudo-por-ambiente` exige `Data e hora atual` nas mensagens enviadas ao modelo, e o trace mostra o timestamp depois do MANUAL.
