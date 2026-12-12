"""Evaluation over a labelled scenario dataset: the eight metrics, reported separately.

1. page identity accuracy (+ per-class precision/recall, confusion matrix with UNKNOWN)
2. boundary accuracy
3. instance assembly accuracy (exact page-range match)
4. false-split count
5. false-merge count
6. sequence findings precision
7. completeness accuracy
8. missing-page precision
plus AMBIGUOUS rate, hold rate and silent-wrong rate (wrong and not held).

Each metric is computed only over items a scenario labels; denominators are
reported so a metric over few labels is visibly weak. Fixture results describe
the fixtures, not production accuracy.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from intakeflow.classification.engine import ENGINE_VERSION, config_hash
from intakeflow.classification.models import BoundaryDecision, IngestState, Routing
from intakeflow.classification.policy import DEFAULT_POLICY, Policy
from intakeflow.classification.profiles import ProfileSet
from intakeflow.classification.scenarios import (
    ScenarioOutcome,
    discover,
    load_dataset_meta,
    load_scenario,
    run_scenario,
)

DISCLAIMER = (
    "Synthetic fixture results written by the same team as the rules; they describe these "
    "fixtures only and do not establish production accuracy."
)


@dataclass
class Ratio:
    num: int = 0
    den: int = 0

    def add(self, ok: bool) -> None:
        self.den += 1
        self.num += int(ok)

    @property
    def value(self) -> float | None:
        return self.num / self.den if self.den else None

    def as_dict(self) -> dict[str, Any]:
        return {"value": self.value, "num": self.num, "den": self.den}


@dataclass
class Report:
    dataset: dict[str, Any]
    engine_version: str
    config_hash: str
    scenarios: int
    pages: int
    metrics: dict[str, Any]
    per_class: dict[str, dict[str, float | None]]
    confusion: dict[str, dict[str, int]]
    per_scenario: list[dict[str, Any]]
    per_edge_case: dict[str, dict[str, Any]]
    disclaimer: str = DISCLAIMER
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "dataset": self.dataset,
            "engine_version": self.engine_version,
            "config_hash": self.config_hash,
            "size": {"scenarios": self.scenarios, "pages": self.pages},
            "metrics": self.metrics,
            "per_class": self.per_class,
            "confusion": self.confusion,
            "per_scenario": self.per_scenario,
            "per_edge_case": self.per_edge_case,
            "disclaimer": self.disclaimer,
            "notes": self.notes,
        }


def evaluate(
    outcomes: list[ScenarioOutcome], profiles: ProfileSet, policy: Policy, meta: dict[str, Any]
) -> Report:
    identity, boundary, assembly, completeness = Ratio(), Ratio(), Ratio(), Ratio()
    seq_prec, mp_prec = Ratio(), Ratio()
    silent_inst, silent_page = Ratio(), Ratio()
    false_split = false_merge = 0
    n_trans = n_amb = n_inst = n_held = 0
    confusion: dict[str, Counter[str]] = defaultdict(Counter)
    per_scenario: list[dict[str, Any]] = []
    per_edge: dict[str, dict[str, Any]] = {}
    pages_total = 0

    for out in outcomes:
        sc, inv = out.loaded.scenario, out.inventory
        exp = sc.expected
        pages_total += len(inv.pages)
        n_trans += len(inv.transitions)
        n_amb += sum(t.decision is BoundaryDecision.AMBIGUOUS for t in inv.transitions)
        n_inst += len(inv.instances)
        n_held += sum(i.routing is Routing.HOLD for i in inv.instances)
        held_pages = {p for h in inv.holds for p in h.pages}

        # Page identity labels: explicit, then from labelled instances (content pages only).
        labels: dict[int, str] = {}
        ok_pages = {p.source_page_number for p in inv.pages if p.ingest_state is IngestState.OK}
        for e in exp.instances or ():
            if e.type:
                for p in e.pages:
                    if p in ok_pages:
                        labels[p] = e.type
        labels.update(exp.page_identity)
        by_page = {p.source_page_number: p for p in inv.pages}
        for page, truth in labels.items():
            got = by_page[page].identity.document_type
            identity.add(got == truth)
            confusion[truth][got] += 1
            silent_page.add(got != truth and page not in held_pages)

        trans = {(t.from_page, t.to_page): t for t in inv.transitions}
        for key, want in exp.boundaries.items():
            a, _, b = key.partition("->")
            t = trans.get((int(a), int(b)))
            boundary.add(t is not None and t.decision is want)

        if exp.instances is not None and exp.instances_exhaustive:
            truth_sets = [set(e.pages) for e in exp.instances]
            pred = {tuple(i.pages): i for i in inv.instances}
            for e in exp.instances:
                inst = pred.get(tuple(e.pages))
                assembly.add(inst is not None and (e.type is None or inst.document_type == e.type))
                parts = {i.instance_id for i in inv.instances if set(i.pages) & set(e.pages)}
                if len(parts) > 1:
                    false_split += 1
                if inst is not None and e.completeness is not None:
                    completeness.add(inst.completeness.state is e.completeness)
            for inst in inv.instances:
                overlaps = [s for s in truth_sets if s & set(inst.pages)]
                if len(overlaps) > 1:
                    false_merge += 1
                match = next(
                    (e for e in exp.instances if tuple(e.pages) == tuple(inst.pages)), None
                )
                wrong = match is None or (
                    match.type is not None and match.type != inst.document_type
                )
                silent_inst.add(wrong and inst.routing is not Routing.HOLD)
        elif exp.instances is not None:
            for e in exp.instances:
                inst = next((i for i in inv.instances if tuple(i.pages) == tuple(e.pages)), None)
                if inst is not None and e.completeness is not None:
                    completeness.add(inst.completeness.state is e.completeness)

        # Precision of sequence findings and missing pages, over instances that label them.
        for e in exp.instances or ():
            inst = next((i for i in inv.instances if tuple(i.pages) == tuple(e.pages)), None)
            if inst is None:
                continue
            if e.sequence_findings is not None:
                truth_codes = set(e.sequence_findings)
                for f in inst.sequence.findings:
                    seq_prec.add(f.code in truth_codes)
            if e.missing_pages is not None:
                for p in inst.completeness.missing_internal_pages:
                    mp_prec.add(p in e.missing_pages)

        per_scenario.append(
            {
                "id": sc.id,
                "title": sc.title,
                "passed": out.passed,
                "failures": out.failures,
                "sealed": sc.sealed,
            }
        )
        for cid in sc.covers:
            entry = per_edge.setdefault(cid, {"scenarios": [], "passed": True})
            entry["scenarios"].append(sc.id)
            entry["passed"] = entry["passed"] and out.passed

    classes = sorted(set(confusion) | {g for row in confusion.values() for g in row})
    per_class: dict[str, dict[str, float | None]] = {}
    for c in classes:
        tp = confusion[c][c] if c in confusion else 0
        pred_c = sum(row[c] for row in confusion.values())
        true_c = sum(confusion[c].values()) if c in confusion else 0
        per_class[c] = {
            "precision": tp / pred_c if pred_c else None,
            "recall": tp / true_c if true_c else None,
            "support": float(true_c),
        }
    metrics = {
        "1_page_identity_accuracy": identity.as_dict(),
        "2_boundary_accuracy": boundary.as_dict(),
        "3_instance_assembly_accuracy": assembly.as_dict(),
        "4_false_split_count": false_split,
        "5_false_merge_count": false_merge,
        "6_sequence_findings_precision": seq_prec.as_dict(),
        "7_completeness_accuracy": completeness.as_dict(),
        "8_missing_page_precision": mp_prec.as_dict(),
        "ambiguous_transition_rate": {
            "value": n_amb / n_trans if n_trans else None,
            "num": n_amb,
            "den": n_trans,
        },
        "hold_rate": {"value": n_held / n_inst if n_inst else None, "num": n_held, "den": n_inst},
        "silent_wrong_rate_instances": silent_inst.as_dict(),
        "silent_wrong_rate_pages": silent_page.as_dict(),
        "scenarios_passed": {
            "value": sum(o.passed for o in outcomes) / len(outcomes) if outcomes else None,
            "num": sum(o.passed for o in outcomes),
            "den": len(outcomes),
        },
    }
    notes = []
    if not any(o.loaded.scenario.sealed for o in outcomes):
        notes.append(
            "No sealed scenarios in this dataset: every scenario was visible "
            "while the rules were written."
        )
    return Report(
        dataset={**meta, "path": str(outcomes[0].loaded.directory.parent) if outcomes else ""},
        engine_version=ENGINE_VERSION,
        config_hash=config_hash(profiles, policy),
        scenarios=len(outcomes),
        pages=pages_total,
        metrics=metrics,
        per_class=per_class,
        confusion={k: dict(v) for k, v in confusion.items()},
        per_scenario=per_scenario,
        per_edge_case=dict(sorted(per_edge.items())),
        notes=notes,
    )


def evaluate_dataset(
    dataset: Path, profiles: ProfileSet, policy: Policy = DEFAULT_POLICY
) -> Report:
    outcomes = [run_scenario(load_scenario(d), profiles, policy) for d in discover(dataset)]
    return evaluate(outcomes, profiles, policy, load_dataset_meta(dataset))


def _fmt(m: Any) -> str:
    if isinstance(m, dict) and "num" in m:
        v = m.get("value")
        pct = f"{v:.1%}" if isinstance(v, float) else "n/a"
        return f"{pct} ({m['num']}/{m['den']})"
    return str(m)


def format_report(r: Report) -> str:
    lines = [
        f"Dataset: {r.dataset.get('version', 'unversioned')}  "
        f"({r.scenarios} scenarios, {r.pages} pages)",
        f"Engine: {r.engine_version}  config: {r.config_hash[:16]}",
        "",
    ]
    for k, v in r.metrics.items():
        lines.append(f"  {k:<34} {_fmt(v)}")
    lines.append("")
    lines.append("Per class (precision / recall / support):")
    for c, d in r.per_class.items():
        p = d["precision"]
        rc = d["recall"]
        lines.append(
            f"  {c:<22} {'n/a' if p is None else f'{p:.2f}'} / "
            f"{'n/a' if rc is None else f'{rc:.2f}'} / {int(d['support'] or 0)}"
        )
    failed = [s for s in r.per_scenario if not s["passed"]]
    lines.append("")
    lines.append(f"Scenarios failing: {len(failed)}")
    for s in failed:
        lines.append(f"  {s['id']} {s['title']}")
        lines += [f"    - {f}" for f in s["failures"]]
    lines.append("")
    lines += [f"Note: {n}" for n in r.notes]
    lines.append(r.disclaimer)
    return "\n".join(lines)
