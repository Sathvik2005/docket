from pathlib import Path

import yaml

from intakeflow.classification.scenarios import discover, load_scenario

BACKEND = Path(__file__).resolve().parents[2]
REQUIRED = {
    "id",
    "pillar",
    "dimension",
    "category",
    "description",
    "expected",
    "severity",
    "rule_candidate",
}
DIMENSIONS = {"setup", "data", "instances_versions", "family_links", "stacking", "completeness"}
PILLARS = {"identification", "cross_verification", "validation"}


def catalog() -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    for f in sorted((BACKEND / "catalog").glob("*.yaml")):
        for entry in yaml.safe_load(f.read_text()):
            assert entry["id"] not in out, f"duplicate catalog id {entry['id']}"
            out[entry["id"]] = entry
    return out


def test_catalog_entries_are_well_formed() -> None:
    for cid, entry in catalog().items():
        assert set(entry) >= REQUIRED, cid
        assert entry["dimension"] in DIMENSIONS and entry["pillar"] in PILLARS, cid


def test_every_scenario_cover_exists_in_the_catalog() -> None:
    ids = set(catalog())
    for d in discover(BACKEND / "tests" / "scenarios"):
        sc = load_scenario(d).scenario
        assert sc.covers, f"{sc.id} covers nothing"
        missing = set(sc.covers) - ids
        assert not missing, f"{sc.id} covers unknown edge cases {missing}"
