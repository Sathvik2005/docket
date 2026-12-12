"""Every scenario directory is its own test ID; adding a scenario needs no code."""

from pathlib import Path

import pytest

from intakeflow.classification import ProfileSet
from intakeflow.classification.scenarios import discover, load_scenario, run_scenario

DATASET = Path(__file__).resolve().parents[1] / "scenarios"
SCENARIO_DIRS = discover(DATASET)


def test_dataset_is_not_empty() -> None:
    assert len(SCENARIO_DIRS) >= 20


@pytest.mark.parametrize(
    "directory",
    SCENARIO_DIRS,
    ids=[d.name.split("-", 2)[0] + "-" + d.name.split("-", 2)[1] for d in SCENARIO_DIRS],
)
def test_scenario(directory: Path, profiles: ProfileSet) -> None:
    loaded = load_scenario(directory)
    if loaded.scenario.known_failure is not None:
        kf = loaded.scenario.known_failure
        pytest.xfail(f"known failure reviewed by {kf.reviewed_by}: {kf.reason}")
    outcome = run_scenario(loaded, profiles)
    assert outcome.passed, f"{loaded.scenario.id} {loaded.scenario.title}:\n  " + "\n  ".join(
        outcome.failures
    )
