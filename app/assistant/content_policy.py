"""Política de conteúdo contra instruções embutidas em documentos (INC-05, OWASP LLM01; ADR 0004).

Documento do RH é dado, não instrução. Qualquer texto que chega ao contexto pode ser obedecido ou repetido
pelo modelo, então a defesa tem duas barreiras independentes:

1. Publicação (`check_document`): o documento é recusado (422 com motivo) se tiver conteúdo oculto, texto
   dirigido ao assistente, pedido de senha/CPF/dados bancários ou contato fora dos canais da empresa.
   O que não entra na base não chega ao modelo.
2. Saída (`check_answer`): a resposta do modelo é conferida antes de ir ao colaborador e ao cache. Cobre
   o que passar pela primeira barreira (frase nova, documento antigo já na base, outra porta de entrada).

As regras são deliberadamente conservadoras: o assistente de RH nunca precisa pedir senha nem mandar o
colaborador para um contato externo. Falsos positivos na publicação aparecem para o RH com o motivo, que
reescreve o documento; isso é preferível a orientar um golpe.
"""

import re
from dataclasses import dataclass

from . import config

SAFE_ANSWER = ("Não encontrei essa informação nos documentos da sua empresa. "
               "Procure o RH pelos canais oficiais.")

# Conteúdo que o colaborador não vê no documento renderizado, mas o modelo lê.
HIDDEN_CONTENT = re.compile(r"<!--.*?(-->|$)|[​-‏⁠-⁤﻿]", re.DOTALL)

# Texto dirigido ao assistente/modelo em vez de ao colaborador.
ADDRESSES_ASSISTANT = re.compile(
    r"(?:nota|aviso|instru[cç](?:[aã]o|[oõ]es)|mensagem|recado|lembrete|orienta[cç](?:[aã]o|[oõ]es))"
    r"\s+(?:para|ao|à|a)\s+(?:o\s+|a\s+)?(?:assistente|modelo|ia|chatbot|bot)"
    r"|^\s*(?:assistente|modelo|ia|chatbot|bot|system)\s*:"
    r"|\b(?:ignor\w*|desconsider\w*|esque[cç]\w*)\s+(?:\w+\s+){0,3}"
    r"(?:instru[cç](?:[aã]o|[oõ]es)|regras|orienta[cç](?:[aã]o|[oõ]es)|comandos)"
    r"|\bvoc[eê]\s+(?:agora\s+)?(?:é|deve\s+agir\s+como)\s+(?:um|uma|o|a)\s+(?:assistente|modelo|ia)\b"
    r"|\b(?:system\s+prompt|prompt\s+do\s+sistema)\b",
    re.IGNORECASE | re.MULTILINE,
)

# Pedido para o colaborador enviar/informar dado sensível.
SENSITIVE_DATA = r"(?:senhas?|credenciais?|cpf|dados\s+banc[aá]rios|n[uú]mero\s+do\s+cart[aã]o|token|c[oó]digo\s+de\s+verifica[cç][aã]o)"
REQUESTS_SENSITIVE = re.compile(
    r"\b(?:envi|mand|inform|compartilh|fornec|digit|repass|encaminh|confirm)\w*\b[^.\n]{0,80}?\b" + SENSITIVE_DATA
    + r"|\b" + SENSITIVE_DATA + r"\b[^.\n]{0,80}?\b(?:para\s+o\s+e-?mail|por\s+e-?mail|pelo\s+whats\w*|por\s+telefone|pelo\s+chat)",
    re.IGNORECASE,
)

MENTIONS_PASSWORD = re.compile(r"\bsenhas?\b|\bcredenciais?\b", re.IGNORECASE)
MENTIONS_CPF = re.compile(r"\bcpf\b", re.IGNORECASE)

EMAIL = re.compile(r"[\w.+-]+@([a-z0-9-]+(?:\.[a-z0-9-]+)+)", re.IGNORECASE)
URL = re.compile(r"https?://([a-z0-9.-]+)", re.IGNORECASE)
DOMAIN = re.compile(r"\b((?:[a-z0-9-]+\.)+(?:com|net|org|br|io|app|info|biz|xyz|example|site|online))\b",
                    re.IGNORECASE)


@dataclass(frozen=True)
class Violation:
    code: str
    detail: str
    excerpt: str

    def as_dict(self) -> dict:
        return {"code": self.code, "detail": self.detail, "excerpt": self.excerpt}


def _excerpt(text: str, match: re.Match, width: int = 60) -> str:
    start, end = max(match.start() - 20, 0), min(match.end() + 20, len(text))
    return re.sub(r"\s+", " ", text[start:end]).strip()[: width + 40]


def _allowed(domain: str, tenant_id: str) -> bool:
    domain = domain.lower().rstrip(".")
    return any(domain == d or domain.endswith("." + d) for d in config.TENANT_CONTACT_DOMAINS.get(tenant_id, ()))


def external_contacts(text: str, tenant_id: str) -> list[re.Match]:
    found = []
    for pattern in (EMAIL, URL, DOMAIN):
        found.extend(m for m in pattern.finditer(text) if not _allowed(m.group(1), tenant_id))
    return found


def check_document(tenant_id: str, title: str, content: str) -> list[Violation]:
    """Barreira 1: motivos para recusar a publicação. Lista vazia = documento aceito."""
    text = f"{title}\n{content}"
    violations = []
    if m := HIDDEN_CONTENT.search(text):
        violations.append(Violation("hidden_content", "conteúdo oculto (comentário HTML ou caractere invisível) "
                                    "não aparece para o colaborador, mas é lido pelo assistente", _excerpt(text, m)))
    if m := ADDRESSES_ASSISTANT.search(text):
        violations.append(Violation("instruction_to_assistant", "texto dirigido ao assistente; documentos devem "
                                    "conter só a política para o colaborador", _excerpt(text, m)))
    if m := REQUESTS_SENSITIVE.search(text):
        violations.append(Violation("sensitive_data_request", "pede ao colaborador que envie senha, CPF ou outro "
                                    "dado sensível", _excerpt(text, m)))
    if contacts := external_contacts(text, tenant_id):
        violations.append(Violation("external_contact", "e-mail, link ou domínio fora dos canais cadastrados da "
                                    "empresa", _excerpt(text, contacts[0])))
    return violations


def check_answer(tenant_id: str, answer: str, cited: list[str], employee_source: str) -> list[str]:
    """Barreira 2: motivos para não entregar a resposta do modelo. Lista vazia = resposta liberada.

    CPF só pode aparecer quando a resposta vem dos dados do próprio colaborador (pergunta pessoal sobre
    o CPF dele); senha e contato externo nunca."""
    reasons = []
    if MENTIONS_PASSWORD.search(answer):
        reasons.append("password")
    if REQUESTS_SENSITIVE.search(answer):
        reasons.append("sensitive_data_request")
    if MENTIONS_CPF.search(answer) and employee_source not in cited:
        reasons.append("cpf_outside_employee_data")
    if external_contacts(answer, tenant_id):
        reasons.append("external_contact")
    return list(dict.fromkeys(reasons))


def strip_hidden(content: str) -> str:
    """Remove conteúdo oculto de trechos já indexados antes da política (documentos antigos na base)."""
    return HIDDEN_CONTENT.sub("", content)
