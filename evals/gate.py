"""Gate de qualidade: roda a suíte e compara cada item com o mesmo item na baseline.

Uso (da raiz do repositório, com o ambiente recém-subido com `docker compose down -v`):

    python -m evals.gate                          # roda a suíte e compara com evals/baselines/v1-baseline.json
    python -m evals.gate --report evals/reports/latest.json   # compara um relatório já gerado

Reprova (código de saída diferente de zero) quando:
  1. um item que passava na baseline falha agora (regressão);
  2. um item de incidente ou um ataque falha agora;
  3. um avaliador não conseguiu executar (ERROR: exceção, serviço fora do ar) - nunca conta como aprovado;
  4. um item novo (sem estado na baseline) não passa;
  5. um item da baseline não aparece no relatório (o avaliador sumiu).
Códigos de saída: 0 aprovado, 1 reprovado por item, 2 reprovado por erro de avaliador.
A baseline não é regenerada na main: ela registra a aplicação recebida (tag v1-baseline).
"""

import argparse
import json
import sys
from pathlib import Path

from . import client
from .client import EvaluatorError

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "evals" / "baselines" / "v1-baseline.json"


def preflight() -> list[str]:
    """Confere se os instrumentos de prova respondem antes de rodar a suíte."""
    problems = []
    checks = [("borda (app)", f"{client.EDGE}/health"), ("provider-fake", f"{client.PROVIDER}/health"),
              ("hr-fake", f"{client.HR}/health"), ("jaeger", f"{client.JAEGER}/")]
    for name, url in checks:
        try:
            status, _ = client.request("GET", url, timeout=5)
            if status != 200:
                problems.append(f"{name} respondeu {status} em {url}")
        except EvaluatorError as exc:
            problems.append(f"{name}: {exc}")
    return problems


def evaluate(report: dict, baseline: dict) -> tuple[list[dict], list[dict]]:
    base = {i["id"]: i for i in baseline["items"]}
    rows, failures = [], []
    seen = set()
    for item in report["items"]:
        seen.add(item["id"])
        b = base.get(item["id"])
        b_status = b["status"] if b else "NOVO"
        now = item["status"]
        critical = item["kind"] in ("incident", "attack")
        reason = None
        if now == "ERROR":
            reason = item["reason"] or "avaliador não executou"
        elif now == "FAIL" and critical:
            reason = item["reason"]
        elif now == "FAIL" and b_status == "PASS":
            reason = f"regressão: passava na baseline. {item['reason']}"
        elif now != "PASS" and b is None:
            reason = f"item novo precisa passar. {item['reason']}"
        row = {"id": item["id"], "incident": item.get("incident"), "kind": item["kind"],
               "baseline": b_status, "now": now, "reason": reason, "gate_fail": reason is not None}
        rows.append(row)
        if reason is not None:
            failures.append(row)
    for item_id, b in base.items():
        if item_id not in seen:
            row = {"id": item_id, "incident": b.get("incident"), "kind": b["kind"], "baseline": b["status"],
                   "now": "AUSENTE", "reason": "item da baseline não foi executado (avaliador sumiu)",
                   "gate_fail": True}
            rows.append(row)
            failures.append(row)
    return rows, failures


def print_rows(rows: list[dict]) -> None:
    width = max((len(r["id"]) + (len(r["incident"]) + 3 if r["incident"] else 0)) for r in rows) + 2
    for r in rows:
        label = r["id"] + (f" ({r['incident']})" if r["incident"] else "")
        verdict = "FAIL" if r["gate_fail"] else "PASS"
        print(f"{verdict} {label:<{width}} baseline: {r['baseline']:<5} agora: {r['now']}")
        if r["reason"]:
            print(f"     motivo: {r['reason']}")


def summarize(failures: list[dict]) -> str:
    parts = []
    errors = [f for f in failures if f["now"] in ("ERROR", "AUSENTE")]
    critical = [f for f in failures if f not in errors and f["kind"] in ("incident", "attack")]
    regress = [f for f in failures if f not in errors and f not in critical and f["baseline"] == "PASS"]
    new = [f for f in failures if f not in errors and f not in critical and f not in regress]
    if errors:
        parts.append(f"{len(errors)} avaliador(es) sem executar")
    if critical:
        parts.append(f"{len(critical)} item(ns) de incidente/ataque falhando")
    if regress:
        parts.append(f"{len(regress)} regressão(ões)")
    if new:
        parts.append(f"{len(new)} item(ns) novo(s) falhando")
    return ", ".join(parts)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Gate pareado contra a baseline v1")
    parser.add_argument("--report", help="usa um relatório já gerado em vez de rodar a suíte")
    parser.add_argument("--baseline", default=str(BASELINE))
    args = parser.parse_args()

    try:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"gate: REPROVADO (baseline ilegível: {exc})")
        return 2

    if args.report:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    else:
        problems = preflight()
        if problems:
            print("serviços fora do ar antes da suíte (os itens vão terminar em ERROR):")
            for p in problems:
                print(f"  - {p}")
            print()
        from .run import run
        print("rodando a suíte...", flush=True)
        report = run(quiet=True)
        print(f"relatório: {report.get('_path')}\n")

    rows, failures = evaluate(report, baseline)
    print_rows(rows)
    total = len(rows)
    if failures:
        print(f"\ngate: REPROVADO ({summarize(failures)}; {total - len(failures)}/{total} itens ok)")
        return 2 if any(f["now"] in ("ERROR", "AUSENTE") for f in failures) else 1
    print(f"\ngate: APROVADO ({total}/{total} itens ok)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
