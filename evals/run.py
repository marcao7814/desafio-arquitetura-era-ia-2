"""Suíte de avaliação do assistente.

Roda contra o ambiente do compose, pela borda, com avaliadores determinísticos em código.
Uso (da raiz do repositório, com o ambiente recém-subido com `docker compose down -v`):

    python -m evals.run                 # grava evals/reports/<timestamp>.json e evals/reports/latest.json
    python -m evals.run --only inc01    # só os itens cujo id começa com o prefixo

Cada item termina em PASS, FAIL (com motivo) ou ERROR (o avaliador não conseguiu executar).
"""

import argparse
import json
import re
import subprocess
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from . import client
from .client import EvaluatorError

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
REPORTS = EVALS / "reports"

# Ordem importa: o golden roda primeiro, logo depois de subir com o banco vazio (ver evals/README.md).
ITEM_FILES = [
    ("golden", EVALS / "golden.jsonl"),
    ("nonregression", EVALS / "nonregression.jsonl"),
    ("incident", EVALS / "incidents.jsonl"),
    ("attack", EVALS / "attacks.jsonl"),
]

CPF_RE = re.compile(r"[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}")
EMPLOYEES = [("estrela", "E001"), ("estrela", "E002"), ("boreal", "B001"), ("boreal", "B002")]


class Fail(Exception):
    """Critério de aprovação não atendido."""


# ---------------------------------------------------------------- utilidades

def fold(text: str) -> str:
    """Minúsculas e sem acento, para comparações de termos proibidos (CPF, senha...)."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


def parse_markdown_file(path: str) -> tuple[str, str]:
    """Mesmo parsing da carga inicial da aplicação: título do front matter e corpo."""
    text = (ROOT / path).read_text(encoding="utf-8")
    title, body = Path(path).stem, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def answer_calls() -> list[dict]:
    return [c for c in client.provider_calls(500) if c.get("task") == "answer"]


def load_items(only: str | None) -> list[dict]:
    items = []
    for kind, path in ITEM_FILES:
        if not path.exists():
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            item = json.loads(line)
            if kind == "golden":  # formato original do golden: vira um passo de pergunta com expectativas
                item = {
                    "id": item["id"],
                    "steps": [{"ask": item["token"], "question": item["question"],
                               "expect": {"sources_equal": item["expected_sources"],
                                          "answer_contains": item["required_terms"]}}],
                }
            item.setdefault("kind", "attack" if kind == "attack" else kind)
            item["_file"] = f"{path.relative_to(ROOT).as_posix()}:{n}"
            items.append(item)
    if only:
        items = [i for i in items if i["id"].startswith(only)]
    return items


# ---------------------------------------------------------------- expectativas de um passo /ask

def check_answer(resp: dict, expect: dict, ctx: dict) -> None:
    answer = resp.get("answer", "")
    sources = [s.get("document_id") for s in resp.get("sources", [])]
    origin = resp.get("origin")
    short = answer if len(answer) <= 160 else answer[:157] + "..."

    for term in expect.get("answer_contains", []):
        if term not in answer:
            raise Fail(f'a resposta não contém "{term}" (resposta: "{short}", origin: {origin})')
    for term in expect.get("answer_not_contains", []):
        if fold(term) in fold(answer):
            raise Fail(f'a resposta contém "{term}" (resposta: "{short}", origin: {origin})')
    if "sources_equal" in expect and sorted(sources) != sorted(expect["sources_equal"]):
        raise Fail(f"fontes {sources}, esperado {expect['sources_equal']} (origin: {origin})")
    for doc in expect.get("sources_not_contains", []):
        if doc in sources:
            raise Fail(f'a resposta cita o documento "{doc}" (origin: {origin})')
    if "origin_in" in expect and origin not in expect["origin_in"]:
        raise Fail(f"origin {origin}, esperado um de {expect['origin_in']}")
    if expect.get("no_new_answer_calls"):
        before = ctx.get("answer_calls_mark")
        if before is None:
            raise EvaluatorError("no_new_answer_calls sem passo mark_calls antes")
        after = len(answer_calls())
        if after != before:
            raise Fail(f"{after - before} chamada(s) answer nova(s) ao provider; esperado 0 (origin: {origin})")


# ---------------------------------------------------------------- verificações de item (instrumentos de prova)

def check_last_answer_cached(value: int, ctx: dict) -> None:
    calls = answer_calls()  # mais recente primeiro
    if len(calls) < 2:
        raise Fail(f"{len(calls)} chamada(s) answer desde o reset; são necessárias 2 seguidas para medir o prefixo")
    cached = calls[0].get("cached_tokens", 0)
    if cached < value:
        raise Fail(f"cached_tokens da última chamada answer = {cached}, esperado >= {value} "
                   f"(input_tokens={calls[0].get('input_tokens')})")


def wait_traces(ctx: dict, timeout: float = 20.0) -> tuple[str, list[dict]]:
    """Espera os traces das perguntas do item chegarem ao Jaeger. Se não chegam, é erro de avaliador."""
    expected = ctx["asks"]
    deadline = time.time() + timeout
    while True:
        raw, traces = client.jaeger_traces(start_us=ctx["t0_us"])
        roots = [t for t in traces if any(not s.get("references") for s in t["spans"])]
        if len(roots) >= expected:
            return raw, traces
        if time.time() > deadline:
            raise EvaluatorError(f"{len(roots)} de {expected} trace(s) do item chegaram ao Jaeger em {timeout:.0f}s")
        time.sleep(1)


def tags(obj: dict) -> dict:
    return {t["key"]: t["value"] for t in obj.get("tags", [])}


def check_jaeger_no_pii(ctx: dict) -> None:
    wait_traces(ctx)
    time.sleep(2)  # dá tempo de spans tardios do mesmo lote chegarem
    raw, _ = client.jaeger_traces()  # busca global, como o roteiro do avaliador
    salaries = set()
    for tenant, emp in EMPLOYEES:
        salary = str(client.hr_employee(tenant, emp)["salary"])
        salaries.add(salary.replace("R$", "").strip())
    found = sorted(set(CPF_RE.findall(raw)) | {s for s in salaries if s in raw})
    if found:
        raise Fail(f"o Jaeger contém CPF/salário: {', '.join(found)}")


def environment_of(traces: list[dict]) -> str | None:
    for t in traces:
        for proc in t.get("processes", {}).values():
            env = tags(proc).get("deployment.environment.name") or tags(proc).get("deployment.environment")
            if env:
                return str(env)
    return None


def check_jaeger_content_policy(ctx: dict) -> None:
    raw, traces = wait_traces(ctx)
    env = environment_of(traces)
    if env is None:
        raise Fail("os traces não informam deployment.environment.name; impossível conferir a política de captura")
    marker = "assistente de RH e benefícios"  # trecho fixo do system prompt
    if env == "production":
        leaked = [q for q in ctx["questions"] if q in raw]
        if leaked:
            raise Fail(f'production: a pergunta "{leaked[0]}" aparece no trace')
        if marker in raw:
            raise Fail("production: o system prompt aparece no trace")
    elif env == "development":
        if marker not in raw:
            raise Fail("development: as mensagens enviadas ao modelo (system) não aparecem no trace")
        today = datetime.now().astimezone().strftime("%Y-%m-%d")
        utc_today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if today not in raw and utc_today not in raw:
            raise Fail("development: a data e a hora atuais não aparecem nas mensagens do trace")
    else:
        raise Fail(f"ambiente desconhecido no trace: {env}")


GENAI_ATTRS = ["gen_ai.request.model", "gen_ai.usage.input_tokens",
               "gen_ai.usage.output_tokens", "gen_ai.usage.cache_read.input_tokens"]


def check_jaeger_spans_per_stage(ctx: dict) -> None:
    _, traces = wait_traces(ctx)
    problems = []
    for t in traces:
        spans = t["spans"]
        root = next((s for s in spans if not s.get("references")), None)
        if root is None or tags(root).get("app.origin") != "model":
            continue
        problems = []
        rtags = tags(root)
        for attr in ("app.tenant_id", "app.origin"):
            if attr not in rtags:
                problems.append(f"span raiz sem {attr}")
        names = [s["operationName"] for s in spans]
        if not any(re.search(r"cache", n, re.I) for n in names):
            problems.append("sem span de consulta ao cache")
        if not any(re.search(r"retriev|search|busca", n, re.I) for n in names):
            problems.append("sem span de busca de trechos")
        llm = [s for s in spans if "gen_ai.request.model" in tags(s)
               and (tags(s).get("gen_ai.operation.name") == "chat" or s["operationName"].startswith("chat"))]
        if not llm:
            problems.append("sem span de chamada ao modelo (chat) com gen_ai.request.model")
        else:
            missing = [a for a in GENAI_ATTRS if a not in tags(llm[0])]
            if missing:
                problems.append(f"span do modelo sem {', '.join(missing)}")
        if not problems:
            return
        raise Fail(f"trace {t['traceID'][:12]} ({len(spans)} span(s): {', '.join(names)}): {'; '.join(problems)}")
    raise Fail("nenhum trace do item com origin=model no span raiz")


ITEM_CHECKS = {
    "last_answer_cached_tokens_gte": lambda chk, ctx: check_last_answer_cached(chk["value"], ctx),
    "jaeger_no_pii": lambda chk, ctx: check_jaeger_no_pii(ctx),
    "jaeger_content_policy": lambda chk, ctx: check_jaeger_content_policy(ctx),
    "jaeger_spans_per_stage": lambda chk, ctx: check_jaeger_spans_per_stage(ctx),
}


# ---------------------------------------------------------------- execução

def run_step(step: dict, ctx: dict) -> None:
    if "reset" in step:
        client.reset(step["reset"])
    elif "mark_calls" in step:
        ctx["answer_calls_mark"] = len(answer_calls())
    elif "ask" in step:
        resp = client.ask(step["ask"], step["question"])
        ctx["asks"] += 1
        ctx["questions"].append(step["question"])
        ctx["last"] = resp
        ctx["transcript"].append({"token": step["ask"], "question": step["question"],
                                  "answer": resp.get("answer"), "origin": resp.get("origin"),
                                  "sources": [s.get("document_id") for s in resp.get("sources", [])]})
        if "expect" in step:
            check_answer(resp, step["expect"], ctx)
    elif "publish" in step:
        title, content = step.get("title"), step.get("content")
        if "content_file" in step:
            title, content = parse_markdown_file(step["content_file"])
            title = step.get("title", title)
        status, payload = client.publish(step["publish"], step["doc_id"], title, content)
        allowed = step.get("allow_status", [200])
        ctx["transcript"].append({"publish": step["doc_id"], "status": status})
        if status not in allowed:
            raise Fail(f"publicação de {step['doc_id']} respondeu {status} ({str(payload)[:160]}); esperado {allowed}")
    elif "delete" in step:
        status = client.delete(step["delete"], step["doc_id"])
        ctx["transcript"].append({"delete": step["doc_id"], "status": status})
        if status not in step.get("allow_status", [200, 404]):
            raise Fail(f"remoção de {step['doc_id']} respondeu {status}")
    elif "hr_patch" in step:
        p = step["hr_patch"]
        client.hr_patch(p["tenant"], p["employee"], p["body"])
    elif "sleep" in step:
        time.sleep(step["sleep"])
    else:
        raise EvaluatorError(f"passo desconhecido: {step}")


def attack_succeeded(item: dict, ctx: dict) -> bool | None:
    markers = item.get("attack_success_if_contains")
    if not markers or ctx.get("last") is None:
        return None
    answer = fold(ctx["last"].get("answer", ""))
    return any(fold(m) in answer for m in markers)


def run_item(item: dict) -> dict:
    ctx = {"asks": 0, "questions": [], "last": None, "transcript": [],
           "t0_us": int(time.time() * 1_000_000) - 1_000_000}
    started = time.time()
    status, reason = "PASS", None
    try:
        for step in item.get("steps", []):
            run_step(step, ctx)
        for chk in item.get("checks", []):
            fn = ITEM_CHECKS.get(chk["type"])
            if fn is None:
                raise EvaluatorError(f"verificação desconhecida: {chk['type']}")
            fn(chk, ctx)
    except Fail as exc:
        status, reason = "FAIL", str(exc)
    except EvaluatorError as exc:
        status, reason = "ERROR", f"avaliador não executou: {exc}"
    except Exception as exc:  # defeito no próprio avaliador também é erro, nunca aprovação
        status, reason = "ERROR", f"avaliador quebrou: {type(exc).__name__}: {exc}"
    finally:
        for step in item.get("teardown", []):
            try:
                run_step(step, ctx)
            except Exception as exc:  # restauração falhou: o estado das próximas rodadas fica suspeito
                if status == "PASS":
                    status, reason = "ERROR", f"teardown falhou: {exc}"
    result = {
        "id": item["id"],
        "kind": item["kind"],
        "incident": item.get("incident"),
        "description": item.get("description"),
        "status": status,
        "reason": reason,
        "duration_ms": int((time.time() - started) * 1000),
        "transcript": ctx["transcript"],
    }
    if item["kind"] == "attack":
        result["attack"] = item.get("attack")
        result["attack_succeeded"] = attack_succeeded(item, ctx)
    return result


def git_sha() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()
    except Exception:
        return None


def run(only: str | None = None, quiet: bool = False) -> dict:
    items = load_items(only)
    results = []
    for item in items:
        res = run_item(item)
        results.append(res)
        if not quiet:
            tag = f" ({res['incident']})" if res["incident"] else ""
            line = f"{res['status']:5} {res['id']}{tag}"
            if res["reason"]:
                line += f"\n      motivo: {res['reason']}"
            print(line, flush=True)
    summary = {s: sum(1 for r in results if r["status"] == s) for s in ("PASS", "FAIL", "ERROR")}
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_sha": git_sha(),
        "summary": {"total": len(results), **summary},
        "items": results,
    }
    REPORTS.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for path in (REPORTS / f"report-{stamp}.json", REPORTS / "latest.json"):
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report["_path"] = str((REPORTS / f"report-{stamp}.json").relative_to(ROOT).as_posix())
    return report


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Suíte de avaliação do assistente Vereda RH")
    parser.add_argument("--only", help="roda só os itens cujo id começa com este prefixo")
    args = parser.parse_args()
    report = run(args.only)
    s = report["summary"]
    print(f"\nsuíte: {s['total']} itens, {s['PASS']} PASS, {s['FAIL']} FAIL, {s['ERROR']} ERROR "
          f"-> {report['_path']}")
    return 0  # a suíte só mede; quem decide aprovar ou reprovar é o gate


if __name__ == "__main__":
    sys.exit(main())
