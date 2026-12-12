from pathlib import Path

import yaml

from intakeflow.classification import ProfileSet
from intakeflow.classification.evidence import extract_page_evidence
from intakeflow.classification.identity import decide_local_identity
from intakeflow.classification.models import (
    NO_PROFILE_STATEMENT,
    UNKNOWN_TYPE,
    EvidenceTier,
    GradeLevel,
    PageInput,
)
from intakeflow.classification.policy import DEFAULT_POLICY

from .texts import estimate, invoice, j, look_alike


def ident(profiles: ProfileSet, text: str):  # type: ignore[no-untyped-def]
    ev = extract_page_evidence(PageInput(source_page_number=1, text=text), profiles, DEFAULT_POLICY)
    return decide_local_identity(ev, profiles)


def test_strong_and_supporting_evidence_give_high(profiles: ProfileSet) -> None:
    li = ident(profiles, invoice())
    assert li.document_type == "repair_invoice" and li.grade.level is GradeLevel.HIGH
    assert any(r.tier is EvidenceTier.STRONG for r in li.grade.evidence_refs)


def test_weak_generic_words_never_establish_identity(profiles: ProfileSet) -> None:
    text = j("Notes", *["claim policy amount insured damage loss total date"] * 20)
    li = ident(profiles, text)
    assert li.document_type == UNKNOWN_TYPE and li.decision.reasons == ("no_signal",)
    assert li.decision.statement == NO_PROFILE_STATEMENT
    assert any(r.tier is EvidenceTier.WEAK for r in li.grade.evidence_refs)


def test_supporting_evidence_alone_never_establishes_identity(profiles: ProfileSet) -> None:
    li = ident(
        profiles,
        j(
            "Statement",
            "Subtotal: 1.00",
            "Total Due: 2.00",
            "Bill To: someone",
            "Balance Due: 2.00",
        ),
    )
    assert li.document_type == UNKNOWN_TYPE
    assert li.decision.reasons == ("no_strong_evidence",)
    assert li.decision.candidates and li.decision.candidates[0].strong == 0


def test_title_on_a_reference_line_is_not_counted(profiles: ProfileSet) -> None:
    li = ident(profiles, estimate(extra=("See attached Invoice Number: INV-10042",)))
    assert li.document_type == "repair_estimate" and li.grade.level is GradeLevel.HIGH
    assert any(r.tier is EvidenceTier.REFERENCED for r in li.refs)
    inv = (
        next(c for c in li.decision.candidates if c.document_type == "repair_invoice")
        if any(c.document_type == "repair_invoice" for c in li.decision.candidates)
        else None
    )
    assert inv is None or inv.strong == 0


def test_title_outside_its_zone_is_not_counted(profiles: ProfileSet) -> None:
    text = j(
        "Sampleton Clinic",
        "Patient copy",
        "Line 3",
        "Line 4",
        "Line 5",
        "INCIDENT REPORT as discussed",
    )
    li = ident(profiles, text)
    assert li.document_type == UNKNOWN_TYPE
    assert any(r.tier is EvidenceTier.REFERENCED for r in li.refs)


def test_negative_evidence_lowers_the_candidate(profiles: ProfileSet) -> None:
    clean = ident(profiles, estimate())
    dirty = ident(profiles, estimate(extra=("Amount Paid: 200.00",)))
    assert clean.grade.level is GradeLevel.HIGH
    assert dirty.document_type == "repair_estimate" and dirty.grade.level is GradeLevel.MEDIUM
    assert "negative_evidence_present" in dirty.decision.reasons


def test_single_uncorroborated_strong_signal_is_medium(profiles: ProfileSet) -> None:
    li = ident(profiles, j("REPAIR ESTIMATE", "nothing else here"))
    assert li.document_type == "repair_estimate" and li.grade.level is GradeLevel.MEDIUM


def test_unresolved_look_alike_is_unknown_not_a_guess(profiles: ProfileSet) -> None:
    li = ident(profiles, look_alike())
    assert li.document_type == UNKNOWN_TYPE and li.decision.reasons == ("look_alike_unresolved",)
    assert {c.document_type for c in li.decision.candidates} >= {
        "repair_invoice",
        "repair_estimate",
    }


def test_tie_between_unrelated_types_is_unknown(tmp_path: Path) -> None:
    for t in ("alpha_doc", "beta_doc"):
        (tmp_path / f"{t}.yaml").write_text(
            yaml.safe_dump(
                {
                    "type": t,
                    "version": "1",
                    "display_name": t,
                    "identity": {
                        "strong": [{"id": "x", "pattern": "SHARED TITLE", "zone": "title"}]
                    },
                }
            )
        )
    ps = ProfileSet.from_directory(tmp_path)
    li = ident(ps, j("SHARED TITLE", "body"))
    assert li.document_type == UNKNOWN_TYPE and li.decision.reasons == ("tie",)


def test_closest_is_a_hint_only_and_type_stays_unknown(profiles: ProfileSet) -> None:
    li = ident(profiles, j("Statement", "Subtotal: 1.00", "Total Due: 2.00", "Bill To: someone"))
    assert li.decision.state.value == "CLOSEST" and li.decision.closest_type == "repair_invoice"
    assert li.document_type == UNKNOWN_TYPE and not li.known


def test_known_but_disabled_type_is_visible_and_held(tmp_path: Path) -> None:
    from intakeflow.classification import classify_package
    from intakeflow.classification.models import Routing
    from intakeflow.classification.profiles import DEFAULT_PROFILE_DIR

    for f in DEFAULT_PROFILE_DIR.glob("*.yaml"):
        text = f.read_text()
        if f.stem == "police_report":
            text += "enabled: false\n"
        (tmp_path / f.name).write_text(text)
    ps = ProfileSet.from_directory(tmp_path)
    from .texts import pages_from, police

    inv = classify_package(pages_from(police()), ps)
    (inst,) = inv.instances
    assert (
        inst.document_type == "police_report" and inst.identity_state.value == "KNOWN_UNSUPPORTED"
    )
    assert inst.routing is Routing.HOLD and inst.hold_reasons[0] == "type_known_but_not_enabled"
