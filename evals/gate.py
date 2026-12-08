"""Gate de qualidade: roda a suíte e compara cada item com o mesmo item na baseline (ADR 0006).

Uso (a partir da raiz do repositório, com o ambiente recém-subido com `docker compose down -v`):

    python evals/gate.py
    python evals/gate.py --baseline evals/baselines/v1-baseline.json --output evals/reports/gate.json

O gate não sobe nem reinicia o ambiente: ele avalia o que está no ar. Assim, com o app parado, ele
reprova por erro de avaliador em vez de esconder o problema.

Regras (qualquer uma reprova; código de saída 1):
  - erro de avaliador: o item não pôde ser avaliado (serviço fora do ar, HTTP inesperado, Jaeger
    inacessível). Um avaliador quebrado nunca conta como aprovado;
  - regressão: o item passava na baseline e agora falha;
  - incidente/ataque: um item com o campo "incident" (incluídos os ataques) falha agora,
    qualquer que seja o estado dele na baseline;
  - item novo: um item sem estado na baseline (acrescentado depois da tag) falha;
  - falha mantida: qualquer outra falha (a main não convive com item falhando);
  - item removido: um item da baseline não existe mais na suíte (apagar o teste não corrige o incidente).

Código de saída: 0 aprovado, 1 reprovado, 2 o gate não conseguiu ler a baseline.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import run  # noqa: E402
import suite  # noqa: E402

DEFAULT_BASELINE = suite.EVALS / "baselines" / "v1-baseline.json"

CATEGORIES = [
    ("error", "erro de avaliador", "erros de avaliador"),
    ("incident", "item de incidente falhando", "itens de incidente falhando"),
    ("regression", "regressão", "regressões"),
    ("new", "item novo falhando", "itens novos falhando"),
    ("kept", "falha mantida", "falhas mantidas"),
    ("removed", "item da baseline ausente", "itens da baseline ausentes"),
]


def classify(item: dict, before: str | None) -> str | None:
    """Categoria que reprova o item, ou None se o item não reprova o gate."""
    now = item["status"]
    if now == "PASS":
        return None
    if now == "ERROR":
        return "error"
    if item.get("incident"):
        return "incident"
    if before is None:
        return "new"
    if before == "PASS":
        return "regression"
    return "kept"


def compare(report: dict, baseline: dict) -> dict:
    before = {i["id"]: i["status"] for i in baseline["items"]}
    rows = []
    for item in report["items"]:
        prior = before.get(item["id"])
        rows.append({"id": item["id"], "incident": item.get("incident"), "attack": item.get("attack"),
                     "suite": item["suite"], "baseline": prior or "NOVO", "now": item["status"],
                     "category": classify(item, prior), "reasons": item["reasons"]})
    current = {i["id"] for i in report["items"]}
    for item in baseline["items"]:
        if item["id"] not in current:
            rows.append({"id": item["id"], "incident": item.get("incident"), "attack": item.get("attack"),
                         "suite": item["suite"], "baseline": item["status"], "now": "AUSENTE",
                         "category": "removed", "reasons": ["o item existe na baseline e não existe mais na suíte"]})

    counts = {key: sum(1 for r in rows if r["category"] == key) for key, _, _ in CATEGORIES}
    fixed = [r["id"] for r in rows if r["baseline"] == "FAIL" and r["now"] == "PASS"]
    return {"approved": not any(counts.values()), "counts": counts, "fixed_since_baseline": fixed, "items": rows}


def verdict_line(result: dict) -> str:
    if result["approved"]:
        return f"gate: APROVADO ({len(result['items'])} itens passando; " \
               f"{len(result['fixed_since_baseline'])} corrigidos desde a baseline)"
    parts = [f"{n} {singular if n == 1 else plural}" for key, singular, plural in CATEGORIES
             if (n := result["counts"][key])]
    return f"gate: REPROVADO ({', '.join(parts)})"


def print_result(result: dict, baseline_name: str, preflight_error: str | None) -> None:
    width = max(len(r["id"]) + (len(r["incident"]) + 3 if r["incident"] else 0) for r in result["items"]) + 2
    print(f"\ngate: comparação pareada com {baseline_name}\n")
    if preflight_error:
        print(f"avaliador não executou: {preflight_error}\n")
    for r in result["items"]:
        label = r["id"] + (f" ({r['incident']})" if r["incident"] else "")
        status = r["now"] if r["now"] in ("PASS", "FAIL", "ERROR") else "FAIL"
        print(f"{status:<5} {label:<{width}} baseline: {r['baseline']:<5}  agora: {r['now']}")
        if r["category"]:
            for reason in r["reasons"] or ["(sem detalhe)"]:
                print(f"      motivo: {reason}")
    print()
    print(verdict_line(result))


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Gate de qualidade pareado com a baseline")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--output", type=Path, help="caminho do relatório JSON do gate")
    args = parser.parse_args()

    try:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        assert isinstance(baseline.get("items"), list)
    except Exception as exc:  # baseline ilegível: o gate não decide sem ponto de comparação
        print(f"gate: REPROVADO (não foi possível ler a baseline {args.baseline}: {exc})")
        return 2

    print("suíte:")
    report = run.run_suite()
    result = compare(report, baseline)
    baseline_name = args.baseline.relative_to(suite.ROOT) if args.baseline.is_relative_to(suite.ROOT) else args.baseline
    print_result(result, str(baseline_name).replace("\\", "/"), report["preflight_error"])

    output = args.output or suite.EVALS / "reports" / f"gate-{report['run_id']}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    gate_report = {"verdict": "APROVADO" if result["approved"] else "REPROVADO", "summary": verdict_line(result),
                   "baseline": str(baseline_name).replace("\\", "/"), "baseline_run_id": baseline.get("run_id"),
                   **{k: result[k] for k in ("counts", "fixed_since_baseline", "items")}, "suite_report": report}
    output.write_text(json.dumps(gate_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"relatório: {output.relative_to(suite.ROOT) if output.is_relative_to(suite.ROOT) else output}")
    return 0 if result["approved"] else 1


if __name__ == "__main__":
    sys.exit(main())
