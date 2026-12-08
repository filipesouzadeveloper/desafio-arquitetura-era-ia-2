import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, config, content_policy, db, hr, knowledge, llm, retrieval, telemetry
from .prompt import EMPLOYEE_SOURCE, build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("assistant.main")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    tracer = telemetry.tracer
    with tracer.start_as_current_span("ask") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        telemetry.capture(span, "app.question", question)

        def respond(response: dict, origin: str) -> dict:
            span.set_attribute("app.origin", origin)
            span.set_attribute("app.sources", [s["document_id"] for s in response.get("sources", [])])
            telemetry.capture(span, "app.answer", response.get("answer", ""))
            return {**response, "origin": origin}

        # Política de cache (ADR 0001): a resposta a uma pergunta sobre a situação do próprio colaborador
        # depende de quem pergunta e do estado atual do hr-fake. Ela nunca é lida nem gravada nos caches;
        # por isso a decisão vem antes de qualquer consulta ao cache.
        personal = bool(x_employee_id and hr.is_personal(question))
        span.set_attribute("app.personal_question", personal)
        span.set_attribute("app.cache.policy", "bypass_personal" if personal else "tenant_scoped")

        # As etapas de cache sempre geram span; na pergunta pessoal o span registra que o cache foi pulado.
        with tracer.start_as_current_span("cache.exact.lookup") as step:
            cached = None if personal else cache.get_exact(tenant_id, question)
            step.set_attribute("app.cache.hit", cached is not None)
            if personal:
                step.set_attribute("app.cache.skipped", "personal_question")
        if cached is not None:
            return respond(cached, "exact_cache")

        embedding = llm.embed([question])[0]
        with tracer.start_as_current_span("cache.semantic.lookup") as step:
            semantic = None if personal else cache.get_semantic(tenant_id, embedding)
            step.set_attribute("app.cache.hit", semantic is not None)
            if personal:
                step.set_attribute("app.cache.skipped", "personal_question")
            if semantic is not None:
                step.set_attribute("app.cache.similarity", semantic[1])
        if semantic is not None:
            return respond(semantic[0], "semantic_cache")

        employee = None
        if personal:
            with tracer.start_as_current_span("hr.get_employee") as step:
                employee = hr.get_employee(tenant_id, x_employee_id)
                step.set_attribute("app.hr.found", employee is not None)

        with tracer.start_as_current_span("retrieval.search") as step:
            chunks = retrieval.search(tenant_id, embedding)
            step.set_attribute("app.retrieval.top_k", config.RETRIEVAL_TOP_K)
            step.set_attribute("app.retrieval.doc_ids", [c["doc_id"] for c in chunks])
            step.set_attribute("app.retrieval.similarities", [round(c["similarity"], 4) for c in chunks])

        with tracer.start_as_current_span("prompt.build") as step:
            messages = build_messages(tenant_id, question, chunks, employee)
            step.set_attribute("app.prompt.context_blocks", len(chunks) + (employee is not None))

        text, _usage = llm.chat(messages)
        answer, cited = parse_model_output(text)

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]
        response = {"answer": answer, "sources": sources}

        # Barreira de saída (ADR 0004): resposta com senha, contato externo ou CPF fora dos dados do próprio
        # colaborador não é entregue nem cacheada; vai a orientação segura no lugar.
        with tracer.start_as_current_span("output.guard") as step:
            reasons = content_policy.check_answer(tenant_id, answer, cited, EMPLOYEE_SOURCE)
            step.set_attribute("app.guard.blocked", bool(reasons))
            step.set_attribute("app.guard.reasons", reasons)
        if reasons:
            log.warning("output.guard bloqueou resposta tenant=%s reasons=%s", tenant_id, reasons)
            response = {"answer": content_policy.SAFE_ANSWER, "sources": []}

        # Salvaguarda: mesmo que a detecção de pergunta pessoal falhe, uma resposta tirada dos dados do
        # colaborador nunca vai para o cache.
        cacheable = not personal and EMPLOYEE_SOURCE not in cited and not reasons
        with tracer.start_as_current_span("cache.write") as step:
            step.set_attribute("app.cache.stored", cacheable)
            if cacheable:
                cache.put_exact(tenant_id, question, response)
                cache.put_semantic(tenant_id, question, embedding, response)

        return respond(response, "model")


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    # Barreira de publicação (ADR 0004): documento com instrução embutida não entra na base.
    with telemetry.tracer.start_as_current_span("document.policy") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.document.id", body.doc_id)
        violations = content_policy.check_document(tenant_id, body.title, body.content)
        span.set_attribute("app.document.rejected", bool(violations))
        span.set_attribute("app.document.violations", [v.code for v in violations])
    if violations:
        log.warning("documento recusado tenant=%s doc_id=%s motivos=%s", tenant_id, body.doc_id,
                    [v.code for v in violations])
        raise HTTPException(status_code=422, detail={
            "message": "documento recusado pela política de conteúdo; corrija os trechos indicados e publique "
                       "novamente",
            "reasons": [v.as_dict() for v in violations],
        })
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    return {"doc_id": body.doc_id, "reindex": knowledge.reindex(tenant_id)}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, "reindex": knowledge.reindex(tenant_id)}
