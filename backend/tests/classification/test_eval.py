import json
import shutil
from pathlib import Path

import yaml

from intakeflow.classification import ProfileSet
from intakeflow.classification.__main__ import main
from intakeflow.classification.eval import evaluate_dataset

DATASET = Path(__file__).resolve().parents[1] / "scenarios"


def test_eval_reports_the_eight_metrics_with_denominators(profiles: ProfileSet) -> None:
    r = evaluate_dataset(DATASET, profiles).as_dict()
    keys = set(r["metrics"])
    for k in (
        "1_page_identity_accuracy",
        "2_boundary_accuracy",
        "3_instance_assembly_accuracy",
        "4_false_split_count",
        "5_false_merge_count",
        "6_sequence_findings_precision",
        "7_completeness_accuracy",
        "8_missing_page_precision",
        "silent_wrong_rate_instances",
        "hold_rate",
        "ambiguous_transition_rate",
    ):
        assert k in keys
    assert r["dataset"]["version"] == "classification-scenarios-v1"
    assert r["size"]["scenarios"] >= 20 and r["metrics"]["1_page_identity_accuracy"]["den"] > 0
    assert "do not establish production accuracy" in r["disclaimer"]


def test_wrong_label_is_counted_and_fails_the_cli(tmp_path: Path, profiles: ProfileSet) -> None:
    src = DATASET / "CLS-0001-two-invoices-same-vendor"
    dst = tmp_path / "CLS-9001"
    shutil.copytree(src, dst)
    data = yaml.safe_load((dst / "scenario.yaml").read_text())
    data["id"] = "CLS-9001"
    data["expected"]["instances"] = [
        {"pages": [1, 2, 3], "type": "repair_invoice"}
    ]  # a deliberately wrong merge
    (dst / "scenario.yaml").write_text(yaml.safe_dump(data))
    r = evaluate_dataset(tmp_path, profiles).as_dict()
    assert r["metrics"]["3_instance_assembly_accuracy"]["value"] == 0.0
    assert r["metrics"]["4_false_split_count"] == 1
    assert (
        r["metrics"]["silent_wrong_rate_instances"]["num"] == 2
    )  # two unheld instances that differ from the label
    out = tmp_path / "report.json"
    assert main(["eval", "scenarios", "--dataset", str(tmp_path), "--json", str(out)]) == 1
    assert json.loads(out.read_text())["metrics"]["scenarios_passed"]["num"] == 0


def test_cli_passes_on_the_committed_dataset(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["eval", "classify", "--dataset", str(DATASET)]) == 0
    assert "1_page_identity_accuracy" in capsys.readouterr().out
