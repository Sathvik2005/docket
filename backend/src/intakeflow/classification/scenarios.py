"""Scenario harness: test packages stored as data, scored by scenario and edge-case ID.

A scenario is ``<dataset>/<id>/scenario.yaml`` plus ``pages/*.txt``. Expectations
are partial: only what a scenario asserts is checked. Adding the owner's test
scenarios is a data change, never a code change (design doc 08).

Page numbers in a scenario are 1-based positions in ``input.pages``; they are
used as the source page numbers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from intakeflow.classification.engine import classify_package
from intakeflow.classification.models import (
    BoundaryDecision,
    ClassifiedInventory,
    CompletenessState,
    GradeLevel,
    IngestState,
    InstanceResult,
    InstanceState,
    PageInput,
    Routing,
    SequenceFindingCode,
)
from intakeflow.classification.policy import DEFAULT_POLICY, Policy
from intakeflow.classification.profiles import ProfileSet


class _M(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ExpectedInstance(_M):
    pages: tuple[int, ...]
    type: str | None = None
    state: InstanceState | None = None
    completeness: CompletenessState | None = None
    routing: Routing | None = None
    held: bool | None = None
    missing_pages: tuple[int, ...] | None = None
    # The full expected set: each must be present, and eval scores precision against it.
    sequence_findings: tuple[SequenceFindingCode, ...] | None = None
    sequence_findings_absent: tuple[SequenceFindingCode, ...] = ()
    grades: dict[str, GradeLevel] = Field(default_factory=dict)
    grades_at_most: dict[str, GradeLevel] = Field(default_factory=dict)


class Expected(_M):
    page_identity: dict[int, str] = Field(default_factory=dict)
    boundaries: dict[str, BoundaryDecision] = Field(default_factory=dict)
    instances: tuple[ExpectedInstance, ...] | None = None
    instances_exhaustive: bool = True
    unassigned: tuple[int, ...] | None = None
    holds: tuple[tuple[int, ...], ...] | None = None  # page lists of held instances
    anomalies_include: tuple[str, ...] = ()
    anomalies_exclude: tuple[str, ...] = ()
    statements_include: tuple[str, ...] = ()

    @field_validator("boundaries")
    @classmethod
    def _keys(cls, v: dict[str, BoundaryDecision]) -> dict[str, BoundaryDecision]:
        for k in v:
            a, sep, b = k.partition("->")
            if not sep or not a.strip().isdigit() or not b.strip().isdigit():
                raise ValueError(f"boundary key {k!r} must look like '2->3'")
        return v


class KnownFailure(_M):
    reason: str
    reviewed_by: str


class ScenarioInput(_M):
    pages: tuple[str, ...]
    ingest_states: dict[str, IngestState] = Field(default_factory=dict)
    image_hashes: dict[str, str] = Field(default_factory=dict)


class Scenario(_M):
    id: str
    title: str
    covers: tuple[str, ...] = ()
    description: str = ""
    sealed: bool = False  # sealed scenarios are never used for tuning
    input: ScenarioInput
    expected: Expected
    known_failure: KnownFailure | None = None


@dataclass
class LoadedScenario:
    scenario: Scenario
    directory: Path
    pages: list[PageInput]


@dataclass
class ScenarioOutcome:
    loaded: LoadedScenario
    inventory: ClassifiedInventory
    failures: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures


class ScenarioError(ValueError):
    pass


def load_scenario(directory: Path) -> LoadedScenario:
    path = directory / "scenario.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        scenario = Scenario.model_validate(raw)
    except Exception as exc:
        raise ScenarioError(f"{path}: {exc}") from exc
    pages: list[PageInput] = []
    for n, name in enumerate(scenario.input.pages, start=1):
        state = scenario.input.ingest_states.get(name, IngestState.OK)
        file = directory / "pages" / name
        if state is IngestState.OK and not file.exists():
            raise ScenarioError(f"{scenario.id}: missing page file {name}")
        text = file.read_text(encoding="utf-8") if file.exists() else ""
        pages.append(
            PageInput(
                source_page_number=n,
                text=text,
                ingest_state=state,
                image_hash=scenario.input.image_hashes.get(name),
            )
        )
    return LoadedScenario(scenario=scenario, directory=directory, pages=pages)


def discover(dataset: Path) -> list[Path]:
    return sorted(p.parent for p in dataset.glob("*/scenario.yaml"))


def load_dataset_meta(dataset: Path) -> dict[str, Any]:
    meta = dataset / "DATASET.yaml"
    if not meta.exists():
        return {"version": "unversioned"}
    data = yaml.safe_load(meta.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {"version": "unversioned"}


def _find(inv: ClassifiedInventory, pages: tuple[int, ...]) -> InstanceResult | None:
    for inst in inv.instances:
        if tuple(inst.pages) == tuple(pages):
            return inst
    return None


_GRADE_RANK = {
    GradeLevel.INDETERMINATE: 0,
    GradeLevel.LOW: 1,
    GradeLevel.MEDIUM: 2,
    GradeLevel.HIGH: 3,
}


def check(loaded: LoadedScenario, inv: ClassifiedInventory) -> list[str]:
    """Compare every asserted expectation; return human-readable failures."""
    exp = loaded.scenario.expected
    fails: list[str] = []
    by_page = {p.source_page_number: p for p in inv.pages}
    for page, typ in sorted(exp.page_identity.items()):
        got = by_page[page].identity.document_type if page in by_page else "<missing page>"
        if got != typ:
            fails.append(f"page {page} identity: expected {typ}, got {got}")
    trans = {(t.from_page, t.to_page): t for t in inv.transitions}
    for key, want in sorted(exp.boundaries.items()):
        a, _, b = key.partition("->")
        t = trans.get((int(a), int(b)))
        got_b = t.decision.value if t else "<no transition>"
        if got_b != want.value:
            fails.append(
                f"boundary {key}: expected {want.value}, got {got_b} "
                f"({', '.join(t.reasons) if t else ''})"
            )
    if exp.instances is not None:
        got_sets = [tuple(i.pages) for i in inv.instances]
        for e in exp.instances:
            inst = _find(inv, e.pages)
            if inst is None:
                fails.append(
                    f"instance pages {list(e.pages)} not formed; got {[list(g) for g in got_sets]}"
                )
                continue
            label = f"instance {list(e.pages)}"
            if e.type is not None and inst.document_type != e.type:
                fails.append(f"{label} type: expected {e.type}, got {inst.document_type}")
            if e.state is not None and inst.state is not e.state:
                fails.append(f"{label} state: expected {e.state.value}, got {inst.state.value}")
            if e.completeness is not None and inst.completeness.state is not e.completeness:
                fails.append(
                    f"{label} completeness: expected {e.completeness.value}, "
                    f"got {inst.completeness.state.value}"
                    f" ({', '.join(inst.completeness.reasons)})"
                )
            if e.routing is not None and inst.routing is not e.routing:
                fails.append(
                    f"{label} routing: expected {e.routing.value}, "
                    f"got {inst.routing.value} {inst.hold_reasons}"
                )
            if e.held is not None and (inst.routing is Routing.HOLD) != e.held:
                fails.append(
                    f"{label} held: expected {e.held}, got {inst.routing.value} {inst.hold_reasons}"
                )
            if (
                e.missing_pages is not None
                and tuple(inst.completeness.missing_internal_pages) != e.missing_pages
            ):
                fails.append(
                    f"{label} missing pages: expected {list(e.missing_pages)}, "
                    f"got {list(inst.completeness.missing_internal_pages)}"
                )
            codes = {f.code for f in inst.sequence.findings}
            for code in e.sequence_findings or ():
                if code not in codes:
                    fails.append(
                        f"{label} sequence finding {code.value} missing; "
                        f"got {sorted(c.value for c in codes)}"
                    )
            for code in e.sequence_findings_absent:
                if code in codes:
                    fails.append(f"{label} sequence finding {code.value} must be absent")
            for dim, level in e.grades.items():
                got_g = getattr(inst.grades, dim).level
                if got_g is not level:
                    fails.append(f"{label} {dim} grade: expected {level.value}, got {got_g.value}")
            for dim, level in e.grades_at_most.items():
                got_g = getattr(inst.grades, dim).level
                if _GRADE_RANK[got_g] > _GRADE_RANK[level]:
                    fails.append(
                        f"{label} {dim} grade: expected at most {level.value}, got {got_g.value}"
                    )
        if exp.instances_exhaustive:
            want_sets = {tuple(e.pages) for e in exp.instances}
            extra = [list(g) for g in got_sets if g not in want_sets]
            if extra:
                fails.append(f"unexpected instances formed: {extra}")
    if exp.unassigned is not None:
        got_u = tuple(sorted(u.source_page_number for u in inv.unassigned))
        if got_u != tuple(sorted(exp.unassigned)):
            fails.append(f"unassigned: expected {list(exp.unassigned)}, got {list(got_u)}")
    if exp.holds is not None:
        got_h = sorted(tuple(h.pages) for h in inv.holds)
        if got_h != sorted(tuple(h) for h in exp.holds):
            fails.append(
                f"holds: expected {[list(h) for h in exp.holds]}, got {[list(h) for h in got_h]}"
            )
    codes_all = {f.code for f in inv.anomalies}
    for acode in exp.anomalies_include:
        if acode not in codes_all:
            fails.append(f"anomaly {acode} expected; got {sorted(codes_all)}")
    for acode in exp.anomalies_exclude:
        if acode in codes_all:
            fails.append(f"anomaly {acode} must not be raised")
    for text in exp.statements_include:
        if not any(text in s for s in inv.statements):
            fails.append(f"statement containing {text!r} expected; got {list(inv.statements)}")
    if not inv.conservation.ok:
        fails.append("page conservation violated")
    return fails


def run_scenario(
    loaded: LoadedScenario, profiles: ProfileSet, policy: Policy = DEFAULT_POLICY
) -> ScenarioOutcome:
    inv = classify_package(loaded.pages, profiles, policy)
    return ScenarioOutcome(loaded=loaded, inventory=inv, failures=check(loaded, inv))
