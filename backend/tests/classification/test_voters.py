from dataclasses import dataclass, field

from intakeflow.classification import Policy, ProfileSet, classify_package
from intakeflow.classification.models import BoundaryDecision, GradeLevel, IdentitySource, Routing
from intakeflow.classification.voters import BoundaryVoteRequest, IdentityVoteRequest, Vote

from .texts import invoice, j, look_alike, pages_from

ON = Policy(voters_enabled=True, tier2_max_share=1.0, tier3_max_share=1.0)


@dataclass
class FakeIdentityVoter:
    choice: str | None
    name: str = "fake-text"
    tier: int = 2
    calls: list[IdentityVoteRequest] = field(default_factory=list)
    fail: bool = False

    def vote(self, request: IdentityVoteRequest) -> Vote:
        self.calls.append(request)
        if self.fail:
            raise RuntimeError("provider down")
        return Vote(choice=self.choice, provider_reported=0.91)


@dataclass
class FakeBoundaryVoter:
    choice: str | None
    name: str = "fake-boundary"
    tier: int = 2
    calls: list[BoundaryVoteRequest] = field(default_factory=list)

    def vote(self, request: BoundaryVoteRequest) -> Vote:
        self.calls.append(request)
        return Vote(choice=self.choice)


def test_voters_are_disabled_by_default(profiles: ProfileSet) -> None:
    voter = FakeIdentityVoter("repair_invoice")
    inv = classify_package(pages_from(look_alike()), profiles, identity_voters=[voter])
    assert voter.calls == [] and inv.instances[0].routing is Routing.HOLD


def test_agreeing_vote_resolves_a_contested_page_at_medium(profiles: ProfileSet) -> None:
    voter = FakeIdentityVoter("repair_estimate")
    inv = classify_package(pages_from(look_alike()), profiles, ON, identity_voters=[voter])
    page = inv.pages[0]
    assert page.identity.document_type == "repair_estimate"
    assert (
        page.identity.source is IdentitySource.VOTER
        and page.identity.decided_by == "tier2:fake-text"
    )
    assert page.grades.identity.level is GradeLevel.MEDIUM
    assert page.grades.identity.provider_reported == 0.91
    assert inv.instances[0].routing is Routing.HOLD  # identity_min HIGH still holds it
    relaxed = classify_package(
        pages_from(look_alike()),
        profiles,
        ON.model_copy(update={"identity_min": GradeLevel.MEDIUM}),
        identity_voters=[voter],
    )
    assert relaxed.instances[0].routing is not Routing.HOLD


def test_vote_without_evidence_is_never_an_override(profiles: ProfileSet) -> None:
    voter = FakeIdentityVoter("police_report")
    inv = classify_package(pages_from(look_alike()), profiles, ON, identity_voters=[voter])
    assert inv.pages[0].identity.document_type == "UNKNOWN"
    assert any("voter_disagrees_with_evidence" in r for r in inv.pages[0].identity.reasons)
    assert inv.instances[0].routing is Routing.HOLD


def test_failing_provider_is_an_abstention(profiles: ProfileSet) -> None:
    voter = FakeIdentityVoter("repair_invoice", fail=True)
    inv = classify_package(pages_from(look_alike()), profiles, ON, identity_voters=[voter])
    assert inv.pages[0].identity.document_type == "UNKNOWN"
    assert any("voter_error" in r for r in inv.pages[0].identity.reasons)


def test_cap_reached_means_hold(profiles: ProfileSet) -> None:
    voter = FakeIdentityVoter("repair_invoice")
    capped = Policy(voters_enabled=True, tier2_max_share=0.10)  # 1 page * 10% -> cap 0
    inv = classify_package(pages_from(look_alike()), profiles, capped, identity_voters=[voter])
    assert voter.calls == []
    assert "voter_cap_reached" in {f.code for f in inv.anomalies}
    usage = {u.voter: u for u in inv.voter_usage}
    assert usage["fake-text"].cap_reached and usage["fake-text"].calls == 0


def test_voter_receives_text_as_untrusted_data_and_only_contested_items(
    profiles: ProfileSet,
) -> None:
    voter = FakeIdentityVoter("repair_invoice")
    classify_package(
        pages_from(invoice("INV-1"), look_alike()), profiles, ON, identity_voters=[voter]
    )
    assert [c.page for c in voter.calls] == [2]
    assert set(voter.calls[0].candidates) == {"repair_invoice", "repair_estimate"}


def test_uncontested_package_is_provider_independent(profiles: ProfileSet) -> None:
    pages = pages_from(invoice("INV-1"), invoice("INV-2"))
    base = classify_package(pages, profiles, ON).model_dump(mode="json")
    with_voters = classify_package(
        pages,
        profiles,
        ON,
        identity_voters=[FakeIdentityVoter("police_report")],
        boundary_voters=[FakeBoundaryVoter("CONTINUE")],
    ).model_dump(mode="json")
    base.pop("voter_usage"), with_voters.pop("voter_usage")
    assert base == with_voters


def test_boundary_vote_needs_a_supporting_signal(profiles: ProfileSet) -> None:
    a = j("PHOTO SHEET", "Photo 1: front", "Taken By: Adjuster A", "Photo Date: 2026-09-15")
    b = j("Photo 2: rear", "Photo Date: 2026-09-18")
    yes = classify_package(
        pages_from(a, b), profiles, ON, boundary_voters=[FakeBoundaryVoter("START_NEW")]
    )
    t = yes.transitions[0]
    assert t.decision is BoundaryDecision.START_NEW and t.decided_by == "tier2:fake-boundary"
    assert t.grade.level is GradeLevel.MEDIUM
    no = classify_package(
        pages_from(a, b), profiles, ON, boundary_voters=[FakeBoundaryVoter("CONTINUE")]
    )
    assert no.transitions[0].decision is BoundaryDecision.AMBIGUOUS
