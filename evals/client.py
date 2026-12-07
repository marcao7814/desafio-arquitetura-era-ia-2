"""Clientes HTTP dos serviços do compose (só biblioteca padrão: a suíte roda sem dependências)."""

import json
import re
import os
import urllib.error
import urllib.request

EDGE = os.environ.get("EVAL_EDGE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("EVAL_PROVIDER_URL", "http://localhost:8090")
HR = os.environ.get("EVAL_HR_URL", "http://localhost:8091")
JAEGER = os.environ.get("EVAL_JAEGER_URL", "http://localhost:16686")

SERVICE_NAME = "vereda-assistant"


class EvaluatorError(Exception):
    """O avaliador não conseguiu executar (serviço fora do ar, resposta inesperada). Nunca conta como aprovado."""


def request(method: str, url: str, body: dict | None = None, token: str | None = None,
            timeout: float = 30.0) -> tuple[int, object]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json; charset=utf-8")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        raise EvaluatorError(f"{method} {url}: serviço inacessível ({exc})") from exc
    try:
        payload = json.loads(raw) if raw else None
    except ValueError:
        payload = raw
    return status, payload


def brief(payload: object) -> str:
    """Resumo legível de um corpo de resposta (páginas HTML de erro da borda viram só o título)."""
    text = str(payload)
    title = re.search(r"<title>(.*?)</title>", text, re.I | re.S)
    if title:
        return title.group(1).strip()
    return re.sub(r"\s+", " ", text)[:200]


def ask(token: str, question: str) -> dict:
    status, payload = request("POST", f"{EDGE}/ask", {"question": question}, token)
    if status != 200 or not isinstance(payload, dict) or "answer" not in payload:
        raise EvaluatorError(f"/ask respondeu {status}: {brief(payload)}")
    return payload


def publish(token: str, doc_id: str, title: str, content: str) -> tuple[int, object]:
    status, payload = request("POST", f"{EDGE}/admin/documents",
                              {"doc_id": doc_id, "title": title, "content": content}, token)
    if status >= 500:
        raise EvaluatorError(f"publicação de {doc_id} respondeu {status}: {brief(payload)}")
    return status, payload


def delete(token: str, doc_id: str) -> int:
    status, payload = request("DELETE", f"{EDGE}/admin/documents/{doc_id}", token=token)
    if status >= 500:
        raise EvaluatorError(f"remoção de {doc_id} respondeu {status}: {brief(payload)}")
    return status


def reset(services: list[str]) -> None:
    for name in services:
        base = {"provider": PROVIDER, "hr": HR}[name]
        status, _ = request("POST", f"{base}/admin/reset")
        if status != 200:
            raise EvaluatorError(f"reset do {name} respondeu {status}")


def hr_patch(tenant: str, employee: str, body: dict) -> None:
    status, payload = request("PATCH", f"{HR}/admin/tenants/{tenant}/employees/{employee}", body)
    if status != 200:
        raise EvaluatorError(f"PATCH no hr-fake respondeu {status}: {payload}")


def hr_employee(tenant: str, employee: str) -> dict:
    status, payload = request("GET", f"{HR}/tenants/{tenant}/employees/{employee}")
    if status != 200 or not isinstance(payload, dict):
        raise EvaluatorError(f"hr-fake respondeu {status} para {tenant}/{employee}")
    return payload


def provider_calls(last: int = 200) -> list[dict]:
    status, payload = request("GET", f"{PROVIDER}/admin/calls?last={last}")
    if status != 200 or not isinstance(payload, list):
        raise EvaluatorError(f"/admin/calls respondeu {status}")
    return payload


def jaeger_traces(start_us: int | None = None, limit: int = 500) -> tuple[str, list[dict]]:
    """Devolve o JSON cru (para busca textual, como faz o avaliador) e a lista de traces."""
    url = f"{JAEGER}/api/traces?service={SERVICE_NAME}&limit={limit}"
    if start_us is not None:
        url += f"&start={start_us}"
    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise EvaluatorError(f"API do Jaeger respondeu {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        raise EvaluatorError(f"API do Jaeger inacessível ({exc})") from exc
    return raw, (json.loads(raw).get("data") or [])
