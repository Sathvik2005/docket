from pathlib import Path

import pytest
import yaml

from intakeflow.classification import (
    ProfileError,
    ProfileSet,
    classify_package,
    config_hash,
    load_default_profiles,
)
from intakeflow.classification.models import Maturity
from intakeflow.classification.policy import Policy
from intakeflow.classification.profiles import DEFAULT_PROFILE_DIR, KnowledgeProfile

from .texts import UNKNOWN_PAGE, pages_from

BASE = {
    "type": "sample_doc",
    "version": "1",
    "display_name": "Sample",
    "identity": {"strong": [{"id": "t", "pattern": "SAMPLE", "zone": "title"}]},
}


def write(tmp: Path, name: str, data: dict[str, object]) -> None:
    (tmp / f"{name}.yaml").write_text(yaml.safe_dump(data))


def test_default_profiles_cover_the_six_brief_types_and_the_mortgage_types() -> None:
    ps = load_default_profiles()
    assert ps.types == sorted(
        [
            "claim_form",
            "identity_placeholder",
            "police_report",
            "repair_estimate",
            "repair_invoice",
            "supporting_evidence",
            # mortgage (Phase 3)
            "bank_statement",
            "closing_disclosure",
            "pay_stub",
            "urla_1003",
            "w2_wage_statement",
        ]
    )


@pytest.mark.parametrize(
    "patch, message",
    [
        (
            {"identity": {"strong": [{"id": "t", "pattern": "([", "zone": "title"}]}},
            "invalid regex",
        ),
        ({"identity": {"strong": []}}, "at least one strong"),
        ({"discriminators": {"other": {"id": "d", "pattern": "x"}}}, "not in look_alikes"),
        ({"fields": {"f": {"pattern": "no group"}}}, "capture group"),
        ({"unexpected_key": 1}, "Extra inputs"),
    ],
)
def test_invalid_profiles_fail_loudly(
    tmp_path: Path, patch: dict[str, object], message: str
) -> None:
    write(tmp_path, "bad", {**BASE, **patch})
    with pytest.raises(ProfileError, match=message):
        ProfileSet.from_directory(tmp_path)


def test_cross_profile_references_are_checked(tmp_path: Path) -> None:
    write(tmp_path, "a", {**BASE, "look_alikes": ["missing_type"]})
    with pytest.raises(ProfileError, match="unknown look-alikes"):
        ProfileSet.from_directory(tmp_path)
    write(
        tmp_path,
        "a",
        {
            **BASE,
            "boundary": {"start_signals": [{"id": "s", "field": "nope", "strength": "decisive"}]},
        },
    )
    with pytest.raises(ProfileError, match="unknown field"):
        ProfileSet.from_directory(tmp_path)


def test_maturity_and_gaps_reflect_profile_guidance() -> None:
    p = KnowledgeProfile.model_validate(BASE)
    assert p.maturity("instance") is Maturity.LIMITED
    assert p.maturity("completeness") is Maturity.NONE
    assert {"instance.differentiators", "completeness.pagination", "definition"} <= set(p.gaps())
    inv = load_default_profiles()["repair_invoice"]
    assert inv.maturity("boundary") is Maturity.FULL and inv.gaps() == []


def test_config_hash_tracks_profiles_and_policy(tmp_path: Path) -> None:
    ps = load_default_profiles()
    base = config_hash(ps, Policy())
    assert config_hash(ps, Policy()) == base
    assert config_hash(ps, Policy(hold_rate_alarm=0.2)) != base
    for f in DEFAULT_PROFILE_DIR.glob("*.yaml"):
        (tmp_path / f.name).write_text(f.read_text())
    edited = (
        (tmp_path / "repair_invoice.yaml")
        .read_text()
        .replace("version: 2026.10.1", "version: 2026.10.2")
    )
    (tmp_path / "repair_invoice.yaml").write_text(edited)
    assert config_hash(ProfileSet.from_directory(tmp_path), Policy()) != base


def test_new_type_is_onboarded_by_profile_alone(tmp_path: Path) -> None:
    """Adding a document type is a config change, never an engine change."""
    pages = pages_from(UNKNOWN_PAGE)
    before = classify_package(pages, load_default_profiles())
    assert before.instances[0].document_type == "UNKNOWN"
    for f in DEFAULT_PROFILE_DIR.glob("*.yaml"):
        (tmp_path / f.name).write_text(f.read_text())
    write(
        tmp_path,
        "medical_statement",
        {
            "type": "medical_statement",
            "version": "1",
            "display_name": "Medical Statement",
            "identity": {
                "strong": [
                    {
                        "id": "title",
                        "pattern": "statement\\s+of\\s+medical\\s+services",
                        "zone": "title",
                    }
                ],
                "supporting": [{"id": "charges", "pattern": "Total\\s+Charges"}],
            },
        },
    )
    after = classify_package(pages, ProfileSet.from_directory(tmp_path))
    assert after.instances[0].document_type == "medical_statement"
