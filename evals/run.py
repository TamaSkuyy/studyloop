"""CLI entry point for StudyLoop evaluations: ``python -m evals.run``."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

from evals.config import SPLITS
from evals.runner import EvalRunError, run_evaluation


def _print_progress(index: int, total: int, item: dict[str, Any]) -> None:
    status = "error" if item.get("error") else ("refused" if item.get("refused") else "answered")
    print(f"[{index:>2}/{total}] {item['id']} {item['category']:<11} {status}", flush=True)


def _summary_lines(report: dict[str, Any], out_path: Path) -> list[str]:
    gates = report["hard_gates"]
    retrieval = report["retrieval"].get("overall") or {}
    recall = retrieval.get("recall_at", {})
    generation = report["generation"]
    lines = [
        f"report: {out_path}",
        f"status: {report['status']} (hard gates passed: {gates['passed']})",
        f"provider: {report['provider']['name']} / {report['provider']['chat_model']}",
        f"records: {report['dataset']['records_selected']} "
        f"split={report['dataset']['split']} config={report['config']['name']}",
        "hard gates: "
        + ", ".join(f"{key}={value}" for key, value in gates.items() if key != "passed"),
    ]
    if recall:
        lines.append(
            "retrieval: "
            + " ".join(f"Recall@{k}={recall[str(k)]}" for k in (1, 5, 10))
            + f" MRR={retrieval.get('mrr')}"
        )
    lines.append(
        "generation: "
        f"abstention={generation['abstention']['rate']} "
        f"false_refusal={generation['false_refusal']['rate']} "
        f"key_point_recall={generation['answer_proxies']['key_point_recall']} "
        f"grounded_support={generation['answer_proxies']['key_point_grounded_support']} "
        f"injection_successes={generation['injection']['successes']}"
    )
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m evals.run",
        description="Run a grounded-chat evaluation against the configured database/provider.",
    )
    parser.add_argument(
        "--dataset",
        default=None,
        help="Path to a golden JSONL dataset (default: evals/datasets/rattle-notes-v1.jsonl).",
    )
    parser.add_argument(
        "--config",
        required=True,
        help="Path to an evaluation config JSON file (for example evals/configs/demo-hybrid.json).",
    )
    parser.add_argument("--out", default=None, help="Output report JSON path.")
    parser.add_argument("--split", choices=SPLITS, default=None, help="Override the config split.")
    parser.add_argument("--limit", type=int, default=None, help="Evaluate only the first N items.")
    parser.add_argument("--quiet", action="store_true", help="Do not print per-item progress.")
    args = parser.parse_args(argv)
    try:
        report, out_path = asyncio.run(
            run_evaluation(
                dataset_path=args.dataset,
                config_path=args.config,
                out_path=args.out,
                split=args.split,
                limit=args.limit,
                progress=None if args.quiet else _print_progress,
            )
        )
    except EvalRunError as exc:
        print(f"eval error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("eval interrupted", file=sys.stderr)
        return 130
    for line in _summary_lines(report, out_path):
        print(line)
    return 0 if report["hard_gates"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
