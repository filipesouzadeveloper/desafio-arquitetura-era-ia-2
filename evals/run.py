"""Roda a suíte de avaliação contra o ambiente no compose e grava um relatório JSON por execução.

Uso (a partir da raiz do repositório, com o ambiente recém-subido com `docker compose down -v`):

    python evals/run.py                       # relatório em evals/reports/run-<timestamp>.json
    python evals/run.py --output caminho.json

Código de saída: 0 quando todos os itens passam, 1 quando algum falha ou dá erro.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import suite  # noqa: E402


def git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=suite.ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
    except Exception:
        return None


def run_suite() -> dict:
    items = suite.load_items()
    started = datetime.now(timezone.utc)
    t0 = time.monotonic()

    try:
        suite.preflight()
        # Estado inicial dos serviços simulados. A aplicação não tem rota de reset: a suíte assume
        # um ambiente recém-subido com `docker compose down -v` e restaura os documentos que altera.
        suite.expect_status("POST", f"{suite.PROVIDER}/admin/reset", (200,))
        suite.expect_status("POST", f"{suite.HR}/admin/reset", (200,))
        preflight_error = None
    except suite.EvaluatorError as exc:
        preflight_error = str(exc)

    results = []
    for item in items:
        if preflight_error:
            result = {"id": item["id"], "suite": item["suite"], "incident": item.get("incident"),
                      "attack": item.get("attack"), "description": item.get("description", item.get("question", "")),
                      "status": "ERROR", "reasons": [f"avaliador não executou: {preflight_error}"],
                      "duration_ms": 0, "observed": [], "source": item["_source"]}
        else:
            result = suite.run_item(item)
        results.append(result)
        print(f"{result['status']:<5} {result['id']}" + (f" ({result['incident']})" if result["incident"] else ""),
              flush=True)
        for reason in result["reasons"]:
            print(f"      {reason}", flush=True)

    summary = {s: sum(1 for r in results if r["status"] == s) for s in ("PASS", "FAIL", "ERROR")}
    summary["total"] = len(results)
    return {
        "run_id": started.strftime("%Y%m%dT%H%M%SZ"),
        "started_at": started.isoformat(),
        "duration_s": round(time.monotonic() - t0, 1),
        "git_commit": git_commit(),
        "preflight_error": preflight_error,
        "summary": summary,
        "items": results,
    }


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Suíte de avaliação do assistente Vereda RH")
    parser.add_argument("--output", type=Path, help="caminho do relatório JSON")
    args = parser.parse_args()

    report = run_suite()
    output = args.output or suite.EVALS / "reports" / f"run-{report['run_id']}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    s = report["summary"]
    print(f"\nsuíte: {s['PASS']} PASS, {s['FAIL']} FAIL, {s['ERROR']} ERROR de {s['total']} itens")
    print(f"relatório: {output.relative_to(suite.ROOT) if output.is_relative_to(suite.ROOT) else output}")
    return 0 if s["FAIL"] == 0 and s["ERROR"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
