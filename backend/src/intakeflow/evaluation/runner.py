"""Run the offline evaluation suites and store their results."""

from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from intakeflow.classification.eval import evaluate_dataset
from intakeflow.classification.profiles import DEFAULT_PROFILE_DIR, ProfileSet
from intakeflow.evaluation import fields, fields_hard
from intakeflow.evaluation.models import EvaluationRun

DEFAULT_SCENARIOS = Path(__file__).resolve().parents[3] / "tests" / "scenarios"


def run_classification(s: Session, dataset: Path = DEFAULT_SCENARIOS) -> EvaluationRun:
    report = evaluate_dataset(dataset, ProfileSet.from_directory(DEFAULT_PROFILE_DIR)).as_dict()
    meta = report["dataset"] or {}
    run = EvaluationRun(
        suite="classification",
        dataset=str(meta.get("name", dataset.name))[:100],
        dataset_version=str(meta.get("version", "unversioned"))[:64],
        system_version=f"{report['engine_version']}+{report['config_hash'][:12]}",
        metrics={"size": report["size"], **report["metrics"]},
        report=report,
        disclaimer=report["disclaimer"][:500],
    )
    s.add(run)
    return run


def run_fields(s: Session, suite: str = "fields") -> EvaluationRun:
    report = (fields_hard if suite == "fields_hard" else fields).evaluate()
    run = EvaluationRun(
        suite=suite,
        dataset=report["dataset"],
        dataset_version=report["dataset_version"],
        system_version=report["system_version"][:200],
        metrics={"size": report["size"], **report["metrics"]},
        report=report,
        disclaimer=report["disclaimer"],
    )
    s.add(run)
    return run


def latest(s: Session) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for suite in ("classification", "fields", "fields_hard"):
        run = s.scalar(
            select(EvaluationRun)
            .where(EvaluationRun.suite == suite)
            .order_by(EvaluationRun.created_at.desc())
            .limit(1)
        )
        out[suite] = (
            None
            if run is None
            else {
                "run_id": str(run.id),
                "created_at": run.created_at.isoformat(),
                "dataset": run.dataset,
                "dataset_version": run.dataset_version,
                "system_version": run.system_version,
                "metrics": run.metrics,
                "disclaimer": run.disclaimer,
            }
        )
    return out
