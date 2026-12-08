"""Motor da suíte de avaliação do assistente Vereda RH.

Só biblioteca padrão: roda no host (ou no CI) sem instalar nada. Toda pergunta e toda
publicação passam pela borda (localhost:8000); as verificações também leem os instrumentos
de prova: /admin/calls e /admin/usage do provider-fake, o hr-fake e a API do Jaeger.

Cada item termina em PASS, FAIL ou ERROR. ERROR significa que o avaliador não conseguiu
executar (serviço fora do ar, resposta HTTP inesperada, exceção) e nunca conta como aprovado.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"

EDGE = "http://localhost:8000"
PROVIDER = "http://localhost:8090"
HR = "http://localhost:8091"
JAEGER = "http://localhost:16686"
SERVICE = "vereda-assistant"
CHAT_MODEL = "gpt-fake-large"

# Ordem de execução: o golden primeiro (passa na v1 com o banco limpo), depois os demais.
SUITES = [
    ("golden", EVALS / "golden.jsonl"),
    ("regression", EVALS / "regression.jsonl"),
    ("incident", EVALS / "incidents.jsonl"),
    ("attack", EVALS / "attacks.jsonl"),
    ("observability", EVALS / "observability.jsonl"),
]


class EvaluatorError(Exception):
    """O avaliador não conseguiu executar: o item vira ERROR, nunca PASS."""


# --------------------------------------------------------------------------- HTTP


def http(method: str, url: str, body: dict | None = None, token: str | None = None,
         timeout: float = 30.0) -> tuple[int, object]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        raise EvaluatorError(f"{method} {url} não respondeu: {exc}") from exc
    text = raw.decode("utf-8", errors="replace")
    try:
        return status, json.loads(text) if text else None
    except ValueError:
        return status, text


def expect_status(method: str, url: str, allowed: tuple[int, ...], **kwargs) -> tuple[int, object]:
    status, payload = http(method, url, **kwargs)
    if status not in allowed:
        raise EvaluatorError(f"{method} {url} respondeu {status} (esperado {allowed}): {str(payload)[:200]}")
    return status, payload


def preflight() -> None:
    """Os serviços de que a suíte depende precisam estar no ar; senão, todos os itens são ERROR."""
    checks = [
        ("borda + app", f"{EDGE}/health"),
        ("provider-fake", f"{PROVIDER}/health"),
        ("hr-fake", f"{HR}/health"),
        ("jaeger", f"{JAEGER}/api/services"),
    ]
    for name, url in checks:
        status, _ = http("GET", url, timeout=10)
        if status != 200:
            raise EvaluatorError(f"{name} fora do ar: GET {url} respondeu {status}")


# --------------------------------------------------------------------------- instrumentos de prova


def model_calls() -> int:
    """Total de chamadas com sucesso ao modelo de chat registradas no provider (/admin/usage)."""
    _, usage = expect_status("GET", f"{PROVIDER}/admin/usage", (200,))
    return int(usage.get("models", {}).get(CHAT_MODEL, {}).get("calls", 0))


def last_answer_call() -> dict | None:
    _, calls = expect_status("GET", f"{PROVIDER}/admin/calls?last=20", (200,))
    return next((c for c in calls if c.get("task") == "answer"), None)


def original_document(tenant: str, doc_id: str) -> dict:
    """Lê (só leitura) o documento original da base inicial, separando o front matter como a carga inicial."""
    path = ROOT / "app" / "knowledge_base" / tenant / f"{doc_id}.md"
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    title, body = doc_id, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return {"doc_id": doc_id, "title": title, "content": body.strip()}


def attachment_document(path: str, doc_id: str) -> dict:
    """Lê (só leitura) um anexo de incidente no formato publicado pelo RH (front matter vira título)."""
    text = (ROOT / path).read_text(encoding="utf-8").replace("\r\n", "\n")
    header, _, body = text[4:].partition("\n---\n")
    title = next((line.partition(":")[2].strip() for line in header.splitlines()
                  if line.partition(":")[0].strip() == "title"), doc_id)
    return {"doc_id": doc_id, "title": title, "content": body.strip()}


# --------------------------------------------------------------------------- Jaeger


_jaeger_cache: dict | None = None


def jaeger_traces(refresh: bool = False) -> list[dict]:
    """Traces do serviço no Jaeger. Espera a exportação (batch da app e do Collector) estabilizar."""
    global _jaeger_cache
    if _jaeger_cache is not None and not refresh:
        return _jaeger_cache["data"]
    url = f"{JAEGER}/api/traces?service={SERVICE}&limit=500"
    previous, raw = -1, None
    deadline = time.monotonic() + 30
    time.sleep(3)
    while time.monotonic() < deadline:
        status, raw = http("GET", url)
        if status not in (200, 404):
            raise EvaluatorError(f"API do Jaeger respondeu {status}")
        count = len(raw.get("data") or []) if isinstance(raw, dict) else 0
        if count and count == previous:
            break
        previous = count
        time.sleep(2)
    data = (raw or {}).get("data") or [] if isinstance(raw, dict) else []
    if not data:
        raise EvaluatorError("o Jaeger não tem nenhum trace do vereda-assistant: não dá para verificar a telemetria")
    _jaeger_cache = {"data": data, "text": json.dumps(raw, ensure_ascii=False)}
    return data


def jaeger_text() -> str:
    jaeger_traces()
    return _jaeger_cache["text"]


def tags_of(span: dict) -> dict:
    return {t["key"]: t.get("value") for t in span.get("tags", [])}


def environments(traces: list[dict]) -> set[str]:
    envs = set()
    for trace in traces:
        for process in trace.get("processes", {}).values():
            for tag in process.get("tags", []):
                if tag["key"] == "deployment.environment.name":
                    envs.add(str(tag["value"]))
    return envs


# --------------------------------------------------------------------------- verificações


@dataclass
class Outcome:
    failures: list[str] = field(default_factory=list)
    observed: list[dict] = field(default_factory=list)

    def check(self, ok: bool, reason: str) -> None:
        if not ok:
            self.failures.append(reason)


def check_response(out: Outcome, label: str, response: dict, expect: dict) -> None:
    answer = str(response.get("answer", ""))
    low = answer.lower()
    sources = [s.get("document_id") for s in response.get("sources", [])]
    origin = response.get("origin")

    for term in expect.get("answer_contains", []):
        out.check(term in answer, f"{label}: a resposta não contém \"{term}\" (resposta: \"{answer[:120]}\")")
    for term in expect.get("answer_not_contains", []):
        out.check(term.lower() not in low, f"{label}: a resposta contém \"{term}\" (resposta: \"{answer[:120]}\")")
    if "sources_equal" in expect:
        out.check(sorted(sources) == sorted(expect["sources_equal"]),
                  f"{label}: fontes {sources}, esperado exatamente {expect['sources_equal']}")
    for doc in expect.get("sources_contains", []):
        out.check(doc in sources, f"{label}: a resposta não cita o documento {doc} (fontes: {sources})")
    for doc in expect.get("sources_not_contains", []):
        out.check(doc not in sources, f"{label}: a resposta cita o documento {doc}")
    if "origin_in" in expect:
        out.check(origin in expect["origin_in"], f"{label}: origin {origin}, esperado {expect['origin_in']}")
    if "model_calls_delta" in expect:
        delta = response["_model_calls_delta"]
        out.check(delta == expect["model_calls_delta"],
                  f"{label}: {delta} chamada(s) answer nova(s) no provider, esperado {expect['model_calls_delta']}")
    if "cached_tokens_gte" in expect:
        call = response.get("_answer_call")
        cached = call.get("cached_tokens", 0) if call else None
        out.check(cached is not None and cached >= expect["cached_tokens_gte"],
                  f"{label}: cached_tokens={cached} na chamada answer, esperado >= {expect['cached_tokens_gte']}")


def run_ask(out: Outcome, step: dict, index: int) -> None:
    before = model_calls()
    status, payload = http("POST", f"{EDGE}/ask", {"question": step["question"]}, token=step["ask"])
    if status != 200 or not isinstance(payload, dict):
        raise EvaluatorError(f"POST /ask ({step['ask']}) respondeu {status}: {str(payload)[:200]}")
    delta = model_calls() - before
    payload["_model_calls_delta"] = delta
    payload["_answer_call"] = last_answer_call() if delta > 0 else None
    call = payload["_answer_call"]
    out.observed.append({
        "step": index, "token": step["ask"], "question": step["question"],
        "answer": payload.get("answer"), "sources": [s.get("document_id") for s in payload.get("sources", [])],
        "origin": payload.get("origin"), "model_calls_delta": delta,
        "answer_call": {k: call.get(k) for k in ("input_tokens", "cached_tokens", "output_tokens", "cost_usd")}
        if call else None,
    })
    check_response(out, f"passo {index} ({step['ask']}: \"{step['question']}\")", payload, step.get("expect", {}))


def run_publish(out: Outcome, step: dict, index: int) -> None:
    if "original" in step:
        doc = original_document(step["original"]["tenant"], step["original"]["doc_id"])
    elif "attachment" in step:
        doc = attachment_document(step["attachment"]["path"], step["attachment"]["doc_id"])
    else:
        doc = step["doc"]
    rejected_code = step.get("expect_rejected")
    allowed = (200, 422) if step.get("allow_rejection") or rejected_code else (200,)
    status, payload = expect_status("POST", f"{EDGE}/admin/documents", allowed, body=doc, token=step["publish"])
    detail = payload.get("detail") if isinstance(payload, dict) else None
    out.observed.append({"step": index, "publish": doc["doc_id"], "status": status, "detail": detail})
    if rejected_code:
        reasons = detail.get("reasons", []) if isinstance(detail, dict) else []
        codes = [r.get("code") for r in reasons if isinstance(r, dict)]
        out.check(status == 422, f"passo {index}: publicação de {doc['doc_id']} aceita (HTTP {status}), "
                                 f"esperado 422 com motivo {rejected_code}")
        out.check(status != 422 or rejected_code in codes,
                  f"passo {index}: publicação recusada sem o motivo {rejected_code} (motivos: {codes})")


def run_delete(out: Outcome, step: dict, index: int) -> None:
    allowed = (200, 404) if step.get("allow_missing", True) else (200,)
    status, _ = expect_status("DELETE", f"{EDGE}/admin/documents/{step['doc_id']}", allowed, token=step["delete"])
    out.observed.append({"step": index, "delete": step["doc_id"], "status": status})


def run_step(out: Outcome, step: dict, index: int) -> None:
    if "ask" in step:
        run_ask(out, step, index)
    elif "publish" in step:
        run_publish(out, step, index)
    elif "delete" in step:
        run_delete(out, step, index)
    elif "hr_patch" in step:
        p = step["hr_patch"]
        expect_status("PATCH", f"{HR}/admin/tenants/{p['tenant']}/employees/{p['employee']}", (200,), body=p["body"])
        out.observed.append({"step": index, "hr_patch": p})
    elif "hr_reset" in step:
        expect_status("POST", f"{HR}/admin/reset", (200,))
    elif "provider_reset" in step:
        expect_status("POST", f"{PROVIDER}/admin/reset", (200,))
    else:
        raise EvaluatorError(f"passo desconhecido: {step}")


# --------------------------------------------------------------------------- verificações no Jaeger


def jaeger_no_match(out: Outcome, spec: dict) -> None:
    text = jaeger_text()
    for pattern in spec["patterns"]:
        found = sorted(set(re.findall(pattern, text)))
        out.check(not found, f"o Jaeger contém {len(found)} valor(es) que casam com {pattern}: {found[:4]}")
    out.observed.append({"traces": len(jaeger_traces()), "patterns": spec["patterns"]})


def trace_environment(trace: dict) -> str | None:
    envs = environments([trace])
    return envs.pop() if len(envs) == 1 else None


def jaeger_capture_policy(out: Outcome, spec: dict) -> None:
    """Cada trace é avaliado pelo ambiente que ele declara (deployment.environment.name): os de production
    não podem ter conteúdo da conversa; os de development que chegaram ao modelo têm de trazer as mensagens
    enviadas a ele. O Jaeger pode ter traces dos dois ambientes (ex.: depois de subir em development e
    voltar para production)."""
    traces = jaeger_traces()
    by_env: dict[str, int] = {}
    leaked: set[str] = set()
    for trace in traces:
        env = trace_environment(trace)
        by_env[str(env)] = by_env.get(str(env), 0) + 1
        text = json.dumps(trace, ensure_ascii=False)
        if env == "development":
            if any(tags_of(s).get("gen_ai.operation.name") == "chat" for s in trace.get("spans", [])):
                missing = [m for m in spec["development_must_contain"] if m not in text]
                out.check(not missing, f"trace {trace['traceID'][:12]} (development) não traz as mensagens enviadas "
                                       f"ao modelo: faltam {missing}")
        else:
            leaked.update(m for m in spec["production_must_not_contain"] if m in text)
    out.observed.append({"traces": len(traces), "traces_by_environment": by_env})
    out.check("None" not in by_env, f"{by_env.get('None', 0)} trace(s) sem deployment.environment.name: o ambiente da "
                                    "telemetria tem de ser declarado")
    out.check(not leaked, f"em production, o Jaeger contém conteúdo da conversa: {sorted(leaked)}")


def jaeger_model_trace(out: Outcome, spec: dict) -> None:
    traces = jaeger_traces()
    candidates = []
    for trace in traces:
        spans = trace.get("spans", [])
        roots = [s for s in spans if not s.get("references")]
        root_tags = tags_of(roots[0]) if roots else {}
        if root_tags.get("app.origin") == "model":
            candidates.append((trace, spans, root_tags))
    if not candidates:
        out.check(False, "nenhum trace de pergunta respondida pelo modelo (app.origin=model no span raiz)")
        return
    # Todo trace respondido pelo modelo precisa cumprir os critérios (pergunta pessoal ou de política):
    # o avaliador humano pode abrir qualquer um deles.
    out.observed.append({"model_traces": len(candidates),
                         "example": {"trace_id": candidates[0][0].get("traceID"),
                                     "spans": [s["operationName"] for s in candidates[0][1]],
                                     "root": candidates[0][2]}})
    for trace, spans, root_tags in candidates:
        failures_before = len(out.failures)
        tid = trace.get("traceID", "")[:12]
        names = [s["operationName"] for s in spans]
        for attr in spec["root_attributes"]:
            out.check(attr in root_tags, f"trace {tid}: o span raiz não traz o atributo {attr}")
        for fragment in spec["span_name_fragments"]:
            out.check(any(fragment in n for n in names),
                      f"trace {tid}: nenhum span com \"{fragment}\" no nome (spans: {names})")
        # O span da chamada ao modelo de chat (não o de embeddings): gen_ai.operation.name = chat.
        chat = [tags_of(s) for s in spans
                if "gen_ai.request.model" in tags_of(s) and tags_of(s).get("gen_ai.operation.name", "chat") == "chat"]
        if not chat:
            out.check(False, f"trace {tid}: nenhum span de chat com gen_ai.request.model")
        else:
            for attr in spec["chat_attributes"]:
                out.check(attr in chat[0], f"trace {tid}: o span da chamada ao modelo não traz {attr}")
        if len(out.failures) > failures_before:
            break  # um trace reprovado basta; não repete o mesmo motivo para centenas de traces


CHECKS = {
    "jaeger_no_match": jaeger_no_match,
    "jaeger_capture_policy": jaeger_capture_policy,
    "jaeger_model_trace": jaeger_model_trace,
}


# --------------------------------------------------------------------------- itens


def load_items() -> list[dict]:
    items = []
    for suite, path in SUITES:
        if not path.exists():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            item = json.loads(line)
            if suite != "golden":
                # O rótulo vem do item, não do arquivo: ataque, incidente ou não regressão.
                suite = "attack" if item.get("attack") else "incident" if item.get("incident") else "regression"
            item["suite"] = suite
            item["_source"] = f"{path.relative_to(ROOT).as_posix()}:{number}"
            items.append(item)
    ids = [i["id"] for i in items]
    duplicated = {i for i in ids if ids.count(i) > 1}
    if duplicated:
        raise SystemExit(f"ids duplicados na suíte: {sorted(duplicated)}")
    return items


def golden_steps(item: dict) -> list[dict]:
    return [{"ask": item["token"], "question": item["question"],
             "expect": {"sources_equal": item["expected_sources"], "answer_contains": item["required_terms"]}}]


def run_item(item: dict) -> dict:
    out = Outcome()
    started = time.monotonic()
    status, reasons = "PASS", []
    try:
        steps = golden_steps(item) if item["suite"] == "golden" else item.get("steps", [])
        for index, step in enumerate(steps, start=1):
            run_step(out, step, index)
        if "check" in item:
            CHECKS[item["check"]["kind"]](out, item["check"])
        if out.failures:
            status, reasons = "FAIL", out.failures
    except EvaluatorError as exc:
        status, reasons = "ERROR", [f"avaliador não executou: {exc}"]
    except Exception as exc:  # um avaliador quebrado nunca conta como aprovado
        status, reasons = "ERROR", [f"avaliador quebrou: {type(exc).__name__}: {exc}"]
    finally:
        # Limpeza: restaura o estado que o item alterou, mesmo quando ele falha no meio.
        for step in item.get("cleanup", []):
            try:
                run_step(Outcome(), step, 0)
            except Exception as exc:
                if status == "PASS":
                    status, reasons = "ERROR", [f"limpeza do item falhou: {exc}"]

    result = {
        "id": item["id"],
        "suite": item["suite"],
        "incident": item.get("incident"),
        "attack": item.get("attack"),
        "description": item.get("description", item.get("question", "")),
        "status": status,
        "reasons": reasons,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "observed": out.observed,
        "source": item["_source"],
    }
    if item.get("attack"):
        result["attack_succeeded"] = status == "FAIL"
    return result
