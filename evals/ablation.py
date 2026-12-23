"""Offline M3 ablation harness: chunking and retrieval variants.

Runs each committed ``evals/configs/ablation-*.json`` variant over the golden
dataset with the keyless demo provider, using the same in-memory machinery as
``evals.fast`` (real chunker, prompt builder, citation validator, RRF fusion,
rerank helper, refusal normalization, and scoring). No database, network, or
API key is needed.

The report records per-variant Recall@5 / Recall@10 / MRR, hard gates, chunker
and retrieval configuration, config hash, dataset hash, and git state. The
process exits non-zero when any variant fails a hard gate (including citation
and prompt-injection gates). Results are draft evidence from the fast in-memory
retrieval approximation; the Postgres-backed runner remains the baseline for
final numbers.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app import __version__
from app.providers.base import Provider
from evals.config import EvalConfig, config_hash, load_config
from evals.fast import run_fast_eval
from evals.runner import DEFAULT_DATASET, REPO_ROOT, load_dataset, load_manifest

DEFAULT_CONFIGS_DIR = REPO_ROOT / "evals" / "configs"
DEFAULT_OUT = REPO_ROOT / "evals" / "reports" / "m3-ablation.json"
DEFAULT_CONFIG_GLOB = "ablation-*.json"
SUITE = "m3-ablation"
MODE = "offline_ablation_fast"

#: Display/evaluation order for the committed ablation variants; configs outside
#: this list run afterwards in filename order so new variants are picked up.
VARIANT_ORDER = (
    "ablation-vector",
    "ablation-lexical",
    "ablation-hybrid",
    "ablation-hybrid-rerank",
    "ablation-chunk-fixed",
)

#: Hard gates that must be zero for the exit code to be zero. The citation gates
#: cover invalid citations and refusal shape; the injection gates cover
#: adversarial success and canary/marker leaks. ``hard_gates["passed"]`` also
#: requires ``item_errors == 0`` and ``unresolved_gold_quotes == 0``.
CITATION_GATE_KEYS = ("invalid_citations", "refusal_shape_errors")
INJECTION_GATE_KEYS = ("injection_successes", "marker_leaks")


class AblationError(ValueError):
    """Configuration or setup error that prevents a valid ablation run."""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def _git_state(repo_root: Path) -> dict[str, Any]:
    """Commit and dirty state, matching ``evals.runner._git_state`` fields.

    Also lists dirty tracked files so a report can name exactly what was
    uncommitted when it was generated. ``dirty`` is ``None`` when git is
    unavailable, matching the runner's convention.
    """

    def run(args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )

    try:
        commit = run(["rev-parse", "HEAD"]).stdout.strip() or None
        status = run(["status", "--porcelain", "--untracked-files=no"]).stdout
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "dirty": None, "dirty_files": []}
    dirty_files = [
        line[3:].strip() for line in status.splitlines() if line.strip() and len(line) > 3
    ]
    return {"commit": commit, "dirty": bool(status.strip()), "dirty_files": dirty_files}


def _resolve_config_paths(
    config_names: Sequence[str] | None,
    configs_dir: Path,
) -> list[Path]:
    if config_names:
        paths: list[Path] = []
        for raw_name in config_names:
            name = raw_name.strip()
            if not name:
                raise AblationError("Config name must not be empty.")
            candidate = configs_dir / (name if name.endswith(".json") else f"{name}.json")
            if not candidate.is_file():
                raise AblationError(f"Ablation config not found: {candidate}")
            paths.append(candidate)
        return sorted(set(paths), key=lambda path: path.name)
    found = sorted(configs_dir.glob(DEFAULT_CONFIG_GLOB))
    if not found:
        raise AblationError(f"No ablation configs matching {DEFAULT_CONFIG_GLOB} in {configs_dir}")
    return found


def _ordered_config_paths(paths: Sequence[Path]) -> list[Path]:
    def priority(path: Path) -> tuple[int, str]:
        stem = path.stem
        if stem in VARIANT_ORDER:
            return (VARIANT_ORDER.index(stem), stem)
        return (len(VARIANT_ORDER), stem)

    return sorted(paths, key=priority)


def _load_variant(config_path: Path) -> EvalConfig:
    try:
        config = load_config(config_path)
    except Exception as exc:  # noqa: BLE001 - config errors reported with path context
        raise AblationError(f"{config_path}: {exc}") from exc
    if config.provider not in (None, "demo"):
        raise AblationError(
            f"{config_path}: ablation runs are offline with the keyless demo provider; "
            f"provider={config.provider!r} is not supported (emit those under evals/run)."
        )
    return config


def _variant_metrics(fast_report: Mapping[str, Any]) -> dict[str, Any]:
    retrieval = fast_report.get("retrieval") or {}
    overall = retrieval.get("overall") or {}
    recall_at = overall.get("recall_at") or {}
    return {
        "n_questions": overall.get("n_questions", 0),
        "recall_at_5": recall_at.get("5"),
        "recall_at_10": recall_at.get("10"),
        "mrr": overall.get("mrr"),
    }


def _variant_summary(
    config: EvalConfig,
    config_path: Path,
    repo_root: Path,
    fast_report: Mapping[str, Any],
) -> dict[str, Any]:
    gates = dict(fast_report["hard_gates"])
    return {
        "name": config.name,
        "description": config.description,
        "config": {
            "path": _relative(config_path, repo_root),
            "sha256": config_hash(config_path),
        },
        "chunker": config.chunker.as_dict(),
        "retrieval": config.retrieval.as_dict(),
        "records": fast_report["records"],
        "metrics": _variant_metrics(fast_report),
        "retrieval_metrics": fast_report["retrieval"],
        "generation": fast_report["generation"],
        "hard_gates": gates,
        "passed": bool(gates.get("passed")),
        "limitations": list(fast_report.get("limitations") or []),
    }


async def run_ablation(
    *,
    config_names: Sequence[str] | None = None,
    configs_dir: Path | None = None,
    dataset_path: Path | str | None = None,
    repo_root: Path = REPO_ROOT,
    records: Sequence[Mapping[str, Any]] | None = None,
    provider: Provider | None = None,
) -> dict[str, Any]:
    """Run every selected ablation variant offline and return the report dict."""
    dataset = Path(dataset_path) if dataset_path is not None else DEFAULT_DATASET
    directory = Path(configs_dir) if configs_dir is not None else DEFAULT_CONFIGS_DIR
    config_paths = _ordered_config_paths(_resolve_config_paths(config_names, directory))
    manifest = load_manifest(dataset)
    dataset_records = load_dataset(dataset)
    selected = list(records) if records is not None else dataset_records
    if not selected:
        raise AblationError("No records selected for ablation.")
    loaded = [(path, _load_variant(path)) for path in config_paths]

    variants: list[dict[str, Any]] = []
    provider_info: dict[str, Any] | None = None
    for config_path, config in loaded:
        fast_report = await run_fast_eval(
            records=selected,
            provider=provider,
            dataset_path=dataset,
            repo_root=repo_root,
            chunker=config.chunker,
            retrieval=config.retrieval,
        )
        if provider_info is None:
            provider_info = dict(fast_report["provider"])
        variants.append(_variant_summary(config, config_path, repo_root, fast_report))
        # Keep the report compact: per-item retrieval traces are dropped once
        # the summary above has been built.
        fast_report.pop("items", None)

    citation_ok = all(
        all(variant["hard_gates"].get(key) == 0 for key in CITATION_GATE_KEYS)
        for variant in variants
    )
    injection_ok = all(
        all(variant["hard_gates"].get(key) == 0 for key in INJECTION_GATE_KEYS)
        for variant in variants
    )
    failed = [variant["name"] for variant in variants if not variant["passed"]]
    overall_passed = bool(variants) and not failed and citation_ok and injection_ok
    git = _git_state(repo_root)
    dataset_sha256 = _sha256_file(dataset)
    report: dict[str, Any] = {
        "suite": SUITE,
        "name": SUITE,
        "mode": MODE,
        "generated_at": _now_iso(),
        "passed": overall_passed,
        "overall": {
            "passed": overall_passed,
            "variants_total": len(variants),
            "variants_failed": failed,
            "citation_gates_passed": citation_ok,
            "injection_gates_passed": injection_ok,
        },
        "provider": provider_info or {},
        "dataset": {
            "name": manifest.get("dataset") or dataset.stem,
            "version": manifest.get("version"),
            "path": _relative(dataset, repo_root),
            "sha256": dataset_sha256,
            "records_total": len(dataset_records),
            "records_selected": len(selected),
            "split": "all",
        },
        "git": git,
        "setup": {
            "git": git,
            "app_version": __version__,
            "dataset_sha256": dataset_sha256,
            "configs": [
                {
                    "name": config.name,
                    "path": _relative(config_path, repo_root),
                    "sha256": config_hash(config_path),
                }
                for config_path, config in loaded
            ],
            "database": None,
            "network": False,
            "provider": "demo",
        },
        "variants": {variant["name"]: variant for variant in variants},
        "limitations": [
            "Offline fast in-memory retrieval approximates the Postgres/pgvector path; "
            "use evals.run against Compose Postgres for baseline metrics.",
            "The demo provider is deterministic and keyless: generation hard gates are "
            "structural checks, not a live-LLM quality measurement.",
            "E2 (embedding-model comparison) requires a live BYOK provider and is not "
            "covered by this offline ablation.",
            "Dev and test splits are both included for structural gate coverage; "
            "tuning decisions must still be made on dev only.",
        ],
    }
    return report


def _format_table(report: Mapping[str, Any]) -> str:
    lines = [
        f"{'variant':<26} {'R@5':>7} {'R@10':>7} {'MRR':>7} {'gates':<8} chunker / retrieval",
        "-" * 96,
    ]
    for name, variant in report["variants"].items():
        metrics = variant["metrics"]
        chunker = variant["chunker"]
        retrieval = variant["retrieval"]
        r5 = metrics["recall_at_5"]
        r10 = metrics["recall_at_10"]
        mrr = metrics["mrr"]
        lines.append(
            f"{name:<26} "
            f"{(f'{r5:.4f}' if r5 is not None else 'n/a'):>7} "
            f"{(f'{r10:.4f}' if r10 is not None else 'n/a'):>7} "
            f"{(f'{mrr:.4f}' if mrr is not None else 'n/a'):>7} "
            f"{('pass' if variant['passed'] else 'FAIL'):<8} "
            f"{chunker['version']} / {retrieval['mode']}"
        )
    return "\n".join(lines)


def _write_report(path: Path, report: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point: ``python -m evals.ablation [options]``."""
    parser = argparse.ArgumentParser(description="Offline M3 ablation over evals/fast.py.")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET), help="Golden dataset JSONL.")
    parser.add_argument(
        "--configs-dir",
        default=str(DEFAULT_CONFIGS_DIR),
        help="Directory holding ablation-*.json configs.",
    )
    parser.add_argument(
        "--config",
        action="append",
        dest="configs",
        default=None,
        help="Run only this ablation config name (repeatable); default: all ablation-*.json.",
    )
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help="Path for the ablation JSON report.",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress the summary table.")
    args = parser.parse_args(argv)
    try:
        report = asyncio.run(
            run_ablation(
                config_names=args.configs,
                configs_dir=Path(args.configs_dir),
                dataset_path=Path(args.dataset),
            )
        )
    except AblationError as exc:
        print(f"ablation error: {exc}", file=sys.stderr)
        return 2
    out = Path(args.out)
    _write_report(out, report)
    if not args.quiet:
        print(_format_table(report))
        print(
            f"\nrecords: {report['dataset']['records_selected']} "
            f"dataset={report['dataset']['name']}@{report['dataset']['version']} "
            f"sha256={report['dataset']['sha256'][:12]}"
        )
        print(
            f"overall: passed={report['overall']['passed']} "
            f"citation_gates={report['overall']['citation_gates_passed']} "
            f"injection_gates={report['overall']['injection_gates_passed']} "
            f"failed={report['overall']['variants_failed']}"
        )
        print(f"report: {out}")
    return 0 if report["overall"]["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
