import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException
from opentelemetry.trace import SpanKind

from . import cache, content_guard, db, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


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
    with tracer.start_as_current_span("POST /ask", kind=SpanKind.SERVER) as span:
        span.set_attribute("app.tenant_id", tenant_id)
        telemetry.capture(span, "app.question", question)

        def respond(response: dict, origin: str) -> dict:
            span.set_attribute("app.origin", origin)
            span.set_attribute("app.sources", [s["document_id"] for s in response.get("sources", [])])
            telemetry.capture(span, "app.answer", response.get("answer", ""))
            return {**response, "origin": origin}

        # Política do cache de respostas (ADR-0001): só a resposta de política da empresa é reaproveitável,
        # e só dentro da própria empresa. A resposta sobre a situação do colaborador vale só para ele e só
        # agora: não lê nem grava nos caches, e os dados vêm do hr-fake a cada pergunta.
        personal = bool(x_employee_id and hr.is_personal(question))
        cacheable = not personal
        span.set_attribute("app.question.personal", personal)
        # Versão da base lida antes do retrieval: a resposta fica guardada sob a base que a produziu.
        version = cache.kb_version(tenant_id)
        span.set_attribute("app.kb_version", version)

        with tracer.start_as_current_span("cache.exact.lookup") as step:
            step.set_attribute("app.cache.cacheable", cacheable)
            cached = cache.get_exact(tenant_id, version, question) if cacheable else None
            step.set_attribute("app.cache.hit", cached is not None)
        if cached is not None:
            return respond(cached, "exact_cache")

        embedding = llm.embed([question])[0]
        with tracer.start_as_current_span("cache.semantic.lookup") as step:
            step.set_attribute("app.cache.cacheable", cacheable)
            semantic = cache.get_semantic(tenant_id, version, embedding) if cacheable else None
            step.set_attribute("app.cache.hit", semantic is not None)
            if semantic is not None:
                step.set_attribute("app.cache.similarity", semantic[1])
        if semantic is not None:
            return respond(semantic[0], "semantic_cache")

        employee = None
        if personal:
            with tracer.start_as_current_span("hr.get_employee", kind=SpanKind.CLIENT) as step:
                employee = hr.get_employee(tenant_id, x_employee_id)
                step.set_attribute("app.hr.found", employee is not None)
        with tracer.start_as_current_span("retrieval.search") as step:
            chunks = retrieval.search(tenant_id, embedding)
            step.set_attribute("app.retrieval.top_k", len(chunks))
            step.set_attribute("app.retrieval.doc_ids", [c["doc_id"] for c in chunks])
        # Defesa 2 (ADR-0004): o que chega ao modelo. Comentários HTML e frases hostis saem de cada trecho.
        with tracer.start_as_current_span("context.guard") as step:
            guarded, removed = [], 0
            for c in chunks:
                content, n = content_guard.sanitize_context(c["content"])
                removed += n
                guarded.append({**c, "content": content})
            chunks = guarded
            step.set_attribute("app.guard.context_removed", removed)
        with tracer.start_as_current_span("prompt.build") as step:
            messages = build_messages(tenant_id, question, chunks, employee)
            step.set_attribute("app.prompt.messages", len(messages))
        text, usage = llm.chat(messages)
        answer, cited = parse_model_output(text)

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]
        response = {"answer": answer, "sources": sources}

        # Defesa 3 (ADR-0004): o que chega ao colaborador. Resposta que viola a política não sai nem é cacheada.
        with tracer.start_as_current_span("output.guard") as step:
            violation = content_guard.check_output(answer)
            step.set_attribute("app.guard.output_blocked", violation is not None)
            if violation:
                step.set_attribute("app.guard.rule", violation)
                response = {"answer": content_guard.SAFE_ANSWER, "sources": []}
                cacheable = False

        if cacheable:
            with tracer.start_as_current_span("cache.write"):
                cache.put_exact(tenant_id, version, question, response)
                cache.put_semantic(tenant_id, version, question, embedding, response)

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
    # Defesa 1 (ADR-0004): quem publica na base escreve no prompt de todos. Conteúdo hostil é recusado
    # com o motivo; documento legítimo é publicado como sempre, sem passo manual.
    findings = content_guard.inspect(f"{body.title}\n{body.content}")
    with telemetry.tracer.start_as_current_span("publish.guard") as step:
        step.set_attribute("app.tenant_id", tenant_id)
        step.set_attribute("app.guard.findings", [f.rule for f in findings])
    if findings:
        raise HTTPException(status_code=422, detail={
            "message": "documento recusado: contém conteúdo que não pode chegar ao assistente",
            "findings": [{"rule": f.rule, "excerpt": f.excerpt} for f in findings],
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
