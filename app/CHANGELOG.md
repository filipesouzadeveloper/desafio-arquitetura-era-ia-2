# Changelog do assistente

## 2026-12-08
- Telemetria (INC-06): spans por etapa e convenções GenAI no span do modelo; conteúdo (pergunta, mensagens, resposta) só é capturado em `development`; CPF e salário redigidos no OTel Collector em qualquer ambiente; o bloco do colaborador só leva CPF e salário quando a pergunta trata deles.
- Caches (INC-01, INC-02): chave do cache exato e busca do cache semântico passam a considerar a empresa; perguntas sobre a situação do próprio colaborador nunca leem nem gravam cache.
- Prompt (INC-04): a parte fixa das instruções vem primeiro e a data e hora atuais vão no fim, mantendo o prefixo estável para o cache do provider.
- Base de conhecimento (INC-03): a reindexação remove os trechos de documentos revogados e invalida as respostas cacheadas da empresa quando a base muda.
- Conteúdo hostil (INC-05): publicação recusa (422 com motivo) documento com conteúdo oculto, texto dirigido ao assistente, pedido de senha/CPF ou contato fora dos canais da empresa; a resposta do modelo passa por uma guarda de saída antes de ser entregue ou cacheada.

## 2026-08-12
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo. Pedido do produto: responder perguntas que dependem do dia, como prazos de solicitação de férias.

## 2026-07-20
- Cache semântico de respostas no pgvector: perguntas parecidas reaproveitam uma resposta já gerada (similaridade mínima de 0,92). Objetivo: reduzir custo e tempo de resposta.

## 2026-07-01
- Cache exato de respostas: a mesma pergunta não chama o modelo de novo.

## 2026-06-10
- O RH de cada empresa publica e revoga documentos pelo painel (`/admin/documents`), com reindexação automática.

## 2026-05-15
- Traces enviados ao Jaeger com a pergunta, o prompt e a resposta, para facilitar o atendimento do suporte.

## 2026-05-02
- Lançamento do assistente para as duas primeiras empresas clientes: Padaria Estrela e Metalúrgica Boreal.
