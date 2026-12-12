"""``classify_package``: the six decisions, graded independently, plus holds.

Order of work (doc 05 / 05a):

1. Tier 1 evidence per page (deterministic, zero cost).
2. Page-local identity from the page's own evidence.
3. Optional identity voters on contested pages only (disabled by default).
4. Boundary walk: one decision per page-to-page transition, using the
   accumulated context of the instance being assembled (optional boundary
   voters on AMBIGUOUS transitions only).
5. Cross-page identity: continuation pages inherit the instance's identity.
6. Orphan reattachment (non-contiguous / out-of-order pages of one instance).
7. Per instance: sequence, completeness, six grades, typed findings.
8. Policy layer: per-instance hold or proceed; page conservation asserted.

The engine never takes claim type, program or required-document input:
requirement logic is out of scope by construction.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field

from intakeflow.classification.boundary import (
    SegmentContext,
    boundary_maturity,
    collect_signals,
    decide,
    has_section_heading,
)
from intakeflow.classification.completeness import evaluate_completeness
from intakeflow.classification.evidence import PageEvidence, extract_page_evidence, mask
from intakeflow.classification.identity import (
    LocalIdentity,
    decide_local_identity,
    inferred_label,
    score_profile,
)
from intakeflow.classification.models import (
    GRADE_ORDER,
    NO_PROFILE_STATEMENT,
    UNKNOWN_TYPE,
    BoundaryDecision,
    BoundarySignal,
    ClassifiedInventory,
    CompletenessState,
    Conservation,
    EvidenceTier,
    Finding,
    Grade,
    GradeLevel,
    Hold,
    IdentityDecision,
    IdentitySource,
    IdentityState,
    InstanceResult,
    InstanceState,
    Maturity,
    PageInput,
    PageResult,
    RelatedInstance,
    Routing,
    SequenceFindingCode,
    Severity,
    SignalDirection,
    SignalStrength,
    SixGrades,
    Transition,
    UnassignedPage,
    VoterUsage,
)
from intakeflow.classification.policy import DEFAULT_POLICY, Policy
from intakeflow.classification.profiles import Criticality, KnowledgeProfile, ProfileSet
from intakeflow.classification.sequence import analyze_sequence
from intakeflow.classification.voters import (
    BoundaryVoter,
    BoundaryVoteRequest,
    IdentityVoter,
    IdentityVoteRequest,
    VoterBudget,
)

ENGINE_VERSION = "classification-engine-1.0.0"


class ConservationError(RuntimeError):
    """A page was lost or assigned twice. Fails the attempt; never ignored."""


class InputError(ValueError):
    pass


def _min_grade(grades: Sequence[Grade]) -> Grade:
    return min(grades, key=lambda g: GRADE_ORDER[g.level])


def _at_least(level: GradeLevel, minimum: GradeLevel) -> bool:
    return GRADE_ORDER[level] >= GRADE_ORDER[minimum]


def config_hash(profiles: ProfileSet, policy: Policy) -> str:
    return hashlib.sha256(f"{profiles.digest()}:{policy.digest()}".encode()).hexdigest()


@dataclass
class _Segment:
    idx: list[int]
    ctx: SegmentContext
    reattached: bool = False
    ambiguous_with: list[int] = field(default_factory=list)  # other segment ids
    orphan_note: str = ""


@dataclass
class _Run:
    pages: Sequence[PageInput]
    profiles: ProfileSet
    policy: Policy
    evs: list[PageEvidence]
    local: list[LocalIdentity]
    id_budget: VoterBudget
    b_budget: VoterBudget
    identity_voters: list[IdentityVoter]
    boundary_voters: list[BoundaryVoter]
    transitions: list[Transition] = field(default_factory=list)
    into: dict[int, int] = field(default_factory=dict)  # page index -> transition index
    segments: list[_Segment] = field(default_factory=list)
    unassigned: list[UnassignedPage] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    statements: list[str] = field(default_factory=list)


def classify_package(
    pages: Sequence[PageInput],
    profiles: ProfileSet,
    policy: Policy = DEFAULT_POLICY,
    *,
    identity_voters: Sequence[IdentityVoter] = (),
    boundary_voters: Sequence[BoundaryVoter] = (),
) -> ClassifiedInventory:
    """Classify an ordered package of pages. Pages are never reordered."""
    numbers = [p.source_page_number for p in pages]
    if len(set(numbers)) != len(numbers):
        raise InputError("source page numbers must be unique")
    enabled = policy.voters_enabled
    run = _Run(
        pages=pages,
        profiles=profiles,
        policy=policy,
        evs=[extract_page_evidence(p, profiles, policy) for p in pages],
        local=[],
        id_budget=VoterBudget(len(pages), policy.tier2_max_share, policy.tier3_max_share),
        b_budget=VoterBudget(
            max(len(pages) - 1, 0), policy.tier2_max_share, policy.tier3_max_share
        ),
        identity_voters=sorted(identity_voters, key=lambda v: v.tier) if enabled else [],
        boundary_voters=sorted(boundary_voters, key=lambda v: v.tier) if enabled else [],
    )
    run.local = [decide_local_identity(ev, profiles) for ev in run.evs]
    for i in range(len(run.local)):
        run.local[i] = _vote_identity(run, i)

    _walk(run)
    page_identity, page_id_grades, seg_types, foreign = _cross_page_identity(run)
    _reattach_orphans(run, seg_types)
    _page_findings(run, page_identity)
    instances, page_instance = _build_instances(
        run, page_identity, page_id_grades, seg_types, foreign
    )

    holds = [
        Hold(
            instance_id=inst.instance_id,
            pages=inst.pages,
            reasons=inst.hold_reasons,
            competing_readings=inst.competing_readings,
        )
        for inst in instances
        if inst.routing is Routing.HOLD
    ]
    hold_rate = len(holds) / len(instances) if instances else 0.0
    alarm = hold_rate > policy.hold_rate_alarm
    if alarm:
        run.statements.append(
            f"Hold rate {hold_rate:.0%} is above the alarm level {policy.hold_rate_alarm:.0%}: "
            "fix the cause; held items are never auto-released."
        )
    n_trans = len(run.transitions)
    ambiguous = sum(t.decision is BoundaryDecision.AMBIGUOUS for t in run.transitions)
    contested = (
        any(
            not li.known
            and li.decision.reasons
            and li.decision.reasons[0] in ("tie", "look_alike_unresolved")
            for li in run.local
        )
        or ambiguous
    )
    if contested and not enabled:
        run.statements.append(
            "Escalation tiers 2 and 3 are disabled: contested items are held for review."
        )

    page_results = _page_results(run, page_identity, page_id_grades, page_instance, instances)
    conservation = _conserve(run, instances)
    usage = [
        VoterUsage(
            voter=name,
            tier=budget.tiers[name],
            calls=budget.calls.get(name, 0),
            cap=budget.cap_for(budget.tiers[name]),
            cap_reached=budget.cap_hit.get(name, False),
        )
        for budget in (run.id_budget, run.b_budget)
        for name in sorted(budget.tiers)
    ]
    return ClassifiedInventory(
        engine_version=ENGINE_VERSION,
        config_hash=config_hash(profiles, policy),
        profile_versions=profiles.versions(),
        pages=tuple(page_results),
        transitions=tuple(run.transitions),
        instances=tuple(instances),
        unassigned=tuple(run.unassigned),
        anomalies=tuple(run.findings),
        holds=tuple(holds),
        hold_rate=hold_rate,
        hold_rate_alarm=alarm,
        ambiguous_transition_rate=ambiguous / n_trans if n_trans else 0.0,
        voter_usage=tuple(usage),
        conservation=conservation,
        statements=tuple(dict.fromkeys(run.statements)),
    )


# --------------------------------------------------------------------------- voting


def _vote_identity(run: _Run, i: int) -> LocalIdentity:
    li = run.local[i]
    reason = li.decision.reasons[0] if li.decision.reasons else ""
    contested = [c.document_type for c in li.decision.candidates if c.strong > 0]
    if li.known or reason not in ("tie", "look_alike_unresolved") or not contested:
        return li
    if not run.identity_voters:
        return li
    ev = run.evs[i]
    notes: list[str] = []
    for voter in run.identity_voters:
        if not run.id_budget.try_spend(voter.name, voter.tier):
            notes.append(f"voter_cap_reached:{voter.name}")
            run.findings.append(
                Finding(
                    code="voter_cap_reached",
                    severity=Severity.WARNING,
                    message=f"Tier {voter.tier} voter {voter.name} cap reached; page held instead.",
                    pages=(ev.page,),
                )
            )
            continue
        req = IdentityVoteRequest(
            page=ev.page,
            untrusted_text=run.pages[i].text,
            candidates=tuple(contested),
            evidence=li.grade.evidence_refs,
            image_hash=ev.image_hash,
        )
        try:
            vote = voter.vote(req)
        except Exception:  # a failing provider is an abstention, never a decision
            notes.append(f"voter_error:{voter.name}")
            continue
        if vote.choice is None:
            notes.append(f"voter_abstained:{voter.name}")
            continue
        if vote.choice not in contested:
            notes.append(f"voter_disagrees_with_evidence:{voter.name}")
            break
        prof = run.profiles[vote.choice]
        s = score_profile(ev, prof)
        reasons = (*li.decision.reasons, *notes, f"resolved_by_tier{voter.tier}:{voter.name}")
        decision = IdentityDecision(
            document_type=vote.choice,
            state=IdentityState.EXACT,
            source=IdentitySource.VOTER,
            decided_by=f"tier{voter.tier}:{voter.name}",
            candidates=li.decision.candidates,
            reasons=reasons,
        )
        grade = Grade(
            level=GradeLevel.MEDIUM,
            reasons=reasons,
            evidence_refs=tuple(s.refs),
            profile_maturity=prof.maturity("identity"),
            provider_reported=vote.provider_reported,
        )
        return LocalIdentity(decision, grade, s.title_strong, s.refs)
    if notes:
        li.decision = li.decision.model_copy(update={"reasons": (*li.decision.reasons, *notes)})
    return li


def _vote_boundary(run: _Run, t: Transition, a: int, b: int) -> Transition:
    if t.decision is not BoundaryDecision.AMBIGUOUS or not run.boundary_voters:
        return t
    notes: list[str] = []
    for voter in run.boundary_voters:
        if not run.b_budget.try_spend(voter.name, voter.tier):
            notes.append(f"voter_cap_reached:{voter.name}")
            run.findings.append(
                Finding(
                    code="voter_cap_reached",
                    severity=Severity.WARNING,
                    message=f"Tier {voter.tier} voter {voter.name} cap reached; transition held.",
                    transition=(t.from_page, t.to_page),
                )
            )
            continue
        req = BoundaryVoteRequest(
            from_page=t.from_page,
            to_page=t.to_page,
            untrusted_previous_text=run.pages[a].text,
            untrusted_next_text=run.pages[b].text,
            signals=t.signals,
        )
        try:
            vote = voter.vote(req)
        except Exception:
            notes.append(f"voter_error:{voter.name}")
            continue
        if vote.choice is None:
            notes.append(f"voter_abstained:{voter.name}")
            continue
        try:
            choice = BoundaryDecision(vote.choice)
        except ValueError:
            notes.append(f"voter_invalid_choice:{voter.name}")
            break
        direction = (
            SignalDirection.START
            if choice is BoundaryDecision.START_NEW
            else SignalDirection.CONTINUE
        )
        if choice is BoundaryDecision.AMBIGUOUS or not any(
            s.direction is direction for s in t.signals
        ):
            notes.append(f"voter_choice_unsupported_by_evidence:{voter.name}")
            break
        reasons = (*t.reasons, *notes, f"resolved_by_tier{voter.tier}:{voter.name}")
        return t.model_copy(
            update={
                "decision": choice,
                "decided_by": f"tier{voter.tier}:{voter.name}",
                "reasons": reasons,
                "competing_readings": (),
                "grade": t.grade.model_copy(
                    update={
                        "level": GradeLevel.MEDIUM,
                        "reasons": reasons,
                        "provider_reported": vote.provider_reported,
                    }
                ),
            }
        )
    if notes:
        return t.model_copy(update={"reasons": (*t.reasons, *notes)})
    return t


# --------------------------------------------------------------------------- boundary walk


def _walk(run: _Run) -> None:
    evs, local = run.evs, run.local
    current: _Segment | None = None
    sep_pending = False

    def push(t: Transition, i: int) -> None:
        run.into[i] = len(run.transitions)
        run.transitions.append(t)

    for i, ev in enumerate(evs):
        prev = evs[i - 1].page if i else None
        prev_in_current = current is not None and (i - 1) in current.idx
        if ev.is_unreadable:
            run.unassigned.append(
                UnassignedPage(
                    source_page_number=ev.page, reason=f"unreadable:{ev.ingest_state.value}"
                )
            )
            if prev is not None:
                push(
                    decide(
                        prev,
                        ev.page,
                        [],
                        Maturity.NONE,
                        forced_ambiguous=(
                            "context_insufficient_unreadable_page",
                            "visual_evidence_recommended",
                        ),
                    ),
                    i,
                )
            continue
        if ev.is_separator:
            run.unassigned.append(
                UnassignedPage(source_page_number=ev.page, reason="separator_sheet")
            )
            if prev is not None:
                sig = BoundarySignal(
                    code="separator_sheet",
                    direction=SignalDirection.START,
                    strength=SignalStrength.DECISIVE,
                )
                push(decide(prev, ev.page, [sig], Maturity.FULL), i)
            sep_pending = True
            continue
        if ev.is_blank:
            if current is not None and prev_in_current:
                current.idx.append(i)
                push(
                    Transition(
                        from_page=prev or ev.page,
                        to_page=ev.page,
                        decision=BoundaryDecision.CONTINUE,
                        signals=(),
                        grade=Grade(
                            level=GradeLevel.LOW, reasons=("blank_page_attached_do_not_split",)
                        ),
                        reasons=("blank_page_attached_do_not_split",),
                    ),
                    i,
                )
            else:
                run.unassigned.append(
                    UnassignedPage(source_page_number=ev.page, reason="blank_outside_instance")
                )
                if prev is not None:
                    sig = BoundarySignal(
                        code="previous_page_unassigned",
                        direction=SignalDirection.START,
                        strength=SignalStrength.DECISIVE,
                    )
                    push(decide(prev, ev.page, [sig], Maturity.FULL), i)
            continue

        # A content page.
        if current is None:
            if prev is not None:
                sig = BoundarySignal(
                    code="previous_page_unassigned",
                    direction=SignalDirection.START,
                    strength=SignalStrength.DECISIVE,
                )
                push(decide(prev, ev.page, [sig], Maturity.FULL), i)
            current = _Segment(idx=[i], ctx=SegmentContext())
            current.ctx.add(ev, local[i], run.profiles)
            run.segments.append(current)
            sep_pending = False
            continue

        last = current.ctx.last
        assert last is not None and prev is not None
        bridged = last.page if last.page != prev else None
        signals = collect_signals(
            current.ctx, ev, local[i], run.profiles, separator_between=sep_pending
        )
        forced: tuple[str, ...] = ()
        if ev.text_hash == last.text_hash:
            forced = ("exact_duplicate_of_previous_page",)
        t = decide(
            prev,
            ev.page,
            signals,
            boundary_maturity(current.ctx, local[i], run.profiles),
            bridged_from=bridged,
            forced_ambiguous=forced,
        )
        t = _vote_boundary(run, t, evs.index(last), i)
        push(t, i)
        sep_pending = False
        if t.decision is BoundaryDecision.CONTINUE:
            current.idx.append(i)
            current.ctx.add(ev, local[i], run.profiles)
            if any(s.direction is SignalDirection.START for s in t.signals) or has_section_heading(
                ev
            ):
                run.findings.append(
                    Finding(
                        code="false_split_risk_avoided",
                        severity=Severity.INFO,
                        message="Heading, section or single new-instance cue did not split "
                        "the document "
                        "(do-not-split principle).",
                        pages=(prev, ev.page),
                        transition=(prev, ev.page),
                    )
                )
            continue
        prev_seg = len(run.segments) - 1
        current = _Segment(idx=[i], ctx=SegmentContext())
        current.ctx.add(ev, local[i], run.profiles)
        run.segments.append(current)
        if t.decision is BoundaryDecision.AMBIGUOUS:
            current.ambiguous_with.append(prev_seg)
            run.segments[prev_seg].ambiguous_with.append(len(run.segments) - 1)
            run.findings.append(
                Finding(
                    code="ambiguous_boundary",
                    severity=Severity.WARNING,
                    message="Transition is AMBIGUOUS: "
                    + ", ".join(t.reasons)
                    + ". Readings: continue current instance | start new instance.",
                    transition=(prev, ev.page),
                    pages=(prev, ev.page),
                    evidence_refs=t.grade.evidence_refs,
                )
            )

    for i, t_idx in run.into.items():
        t = run.transitions[t_idx]
        if t.decision is BoundaryDecision.AMBIGUOUS and evs[i].is_unreadable:
            run.findings.append(
                Finding(
                    code="ambiguous_boundary",
                    severity=Severity.WARNING,
                    message="Page is unreadable, context is insufficient for a boundary decision; "
                    "visual evidence recommended.",
                    transition=(t.from_page, t.to_page),
                    pages=(t.to_page,),
                )
            )


# --------------------------------------------------------------------------- cross-page identity


def _transitions_between(run: _Run, seg: _Segment, a: int, b: int) -> list[Transition]:
    lo, hi = min(a, b), max(a, b)
    return [run.transitions[run.into[j]] for j in seg.idx if lo < j <= hi and j in run.into]


def _cross_page_identity(
    run: _Run,
) -> tuple[dict[int, IdentityDecision], dict[int, Grade], dict[int, str], dict[int, set[int]]]:
    page_identity: dict[int, IdentityDecision] = {i: li.decision for i, li in enumerate(run.local)}
    page_grade: dict[int, Grade] = {i: li.grade for i, li in enumerate(run.local)}
    seg_types: dict[int, str] = {}
    foreign: dict[int, set[int]] = {}
    for s_id, seg in enumerate(run.segments):
        content = [j for j in seg.idx if run.evs[j].is_content]
        known = [j for j in content if run.local[j].known]
        foreign[s_id] = set()
        if not known:
            seg_types[s_id] = UNKNOWN_TYPE
            continue
        anchor = max(known, key=lambda j: (GRADE_ORDER[run.local[j].grade.level], -j))
        seg_type = run.local[anchor].document_type
        seg_types[s_id] = seg_type
        prof = run.profiles[seg_type]
        anchor_grade = run.local[anchor].grade
        for j in content:
            li = run.local[j]
            if li.known:
                if li.document_type != seg_type:
                    foreign[s_id].add(run.evs[j].page)
                continue
            path = _transitions_between(run, seg, anchor, j)
            levels = [anchor_grade.level, *(t.grade.level for t in path)]
            level = min(levels, key=lambda lv: GRADE_ORDER[lv])
            reasons = [f"inherited_from_page_{run.evs[anchor].page}", *li.decision.reasons]
            if score_profile(run.evs[j], prof).negative:
                level = GradeLevel.LOW
                reasons.append("own_negative_evidence_for_inherited_type")
            page_identity[j] = IdentityDecision(
                document_type=seg_type,
                state=IdentityState.EXACT if prof.enabled else IdentityState.KNOWN_UNSUPPORTED,
                source=IdentitySource.CROSS_PAGE,
                decided_by="tier1:cross_page_context",
                candidates=li.decision.candidates,
                reasons=tuple(reasons),
            )
            page_grade[j] = Grade(
                level=level,
                reasons=tuple(reasons),
                evidence_refs=anchor_grade.evidence_refs[:3],
                profile_maturity=prof.maturity("identity"),
            )
    return page_identity, page_grade, seg_types, foreign


# --------------------------------------------------------------------------- reattachment


def _internal(run: _Run, seg: _Segment) -> tuple[set[int], int | None]:
    nums: set[int] = set()
    totals: set[int] = set()
    for j in seg.idx:
        p = run.evs[j].pagination
        if p:
            nums.add(p.page)
            totals.add(p.total)
    return nums, (totals.pop() if len(totals) == 1 else None)


def _differentiators(run: _Run, seg: _Segment, prof: KnowledgeProfile | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if prof is None:
        return out
    for name in prof.instance.differentiators:
        for j in seg.idx:
            m = run.evs[j].fields.get(name)
            if m and m.value:
                out[name] = m.value.casefold()
                break
    return out


def _reattach_orphans(run: _Run, seg_types: dict[int, str]) -> None:
    """Rejoin pages of one instance that were split apart (orphan pages).

    A merge needs affirmative evidence: same type, same stated page total,
    disjoint internal page numbers, and an equal configured differentiator. With
    the pagination fit but no differentiator to confirm it, both segments are
    kept and marked AMBIGUOUS instead.
    """
    merged_into: dict[int, int] = {}
    for s_id, seg in enumerate(run.segments):
        typ = seg_types[s_id]
        if typ == UNKNOWN_TYPE or s_id in merged_into:
            continue
        nums, total = _internal(run, seg)
        if total is None or not nums or 1 in nums:
            continue
        prof = run.profiles[typ]
        mine = _differentiators(run, seg, prof)
        confirmed: list[int] = []
        plausible: list[int] = []
        for h_id, host in enumerate(run.segments):
            if h_id == s_id or h_id in merged_into or seg_types[h_id] != typ:
                continue
            h_nums, h_total = _internal(run, host)
            if h_total != total or (h_nums & nums):
                continue
            theirs = _differentiators(run, host, prof)
            shared = set(mine) & set(theirs)
            if shared and all(mine[k] == theirs[k] for k in shared):
                confirmed.append(h_id)
            elif not shared:
                plausible.append(h_id)
        if len(confirmed) == 1:
            h_id = confirmed[0]
            host = run.segments[h_id]
            later_first = max(seg.idx[0], host.idx[0])
            host.idx = sorted(host.idx + seg.idx)
            host.reattached = True
            merged_into[s_id] = h_id
            if abs(h_id - s_id) == 1:
                # Adjacent pieces: the transition between them is revised to one instance.
                t_idx = run.into.get(later_first)
                if t_idx is not None:
                    t = run.transitions[t_idx]
                    reasons = (*t.reasons, "revised_orphan_reattached_same_instance")
                    run.transitions[t_idx] = t.model_copy(
                        update={
                            "decision": BoundaryDecision.CONTINUE,
                            "decided_by": "tier1:orphan_reattachment",
                            "reasons": reasons,
                            "competing_readings": (),
                            "grade": t.grade.model_copy(
                                update={"level": GradeLevel.MEDIUM, "reasons": reasons}
                            ),
                        }
                    )
        elif plausible or len(confirmed) > 1:
            others = confirmed or plausible
            seg.ambiguous_with.extend(others)
            seg.orphan_note = (
                "orphan pages fit the pagination of another instance; no differentiator confirms it"
            )
            for h_id in others:
                run.segments[h_id].ambiguous_with.append(s_id)
    if merged_into:
        keep = [s for k, s in enumerate(run.segments) if k not in merged_into]
        remap = {
            old: new
            for new, old in enumerate(k for k in range(len(run.segments)) if k not in merged_into)
        }
        for k, s in enumerate(run.segments):
            if k in merged_into:
                continue
            s.ambiguous_with = sorted(
                {
                    remap[merged_into.get(a, a)]
                    for a in s.ambiguous_with
                    if merged_into.get(a, a) != k
                }
            )
        new_types = {remap[k]: seg_types[k] for k in remap}
        run.segments = keep
        seg_types.clear()
        seg_types.update(new_types)


# --------------------------------------------------------------------------- instances


def _instance_grade(
    run: _Run,
    seg: _Segment,
    prof: KnowledgeProfile | None,
    internal: list[Transition],
    diffs: dict[str, str],
) -> Grade:
    maturity = prof.maturity("instance") if prof else Maturity.NONE
    if seg.ambiguous_with:
        return Grade(
            level=GradeLevel.LOW, reasons=("instance_ambiguous",), profile_maturity=maturity
        )
    if seg.reattached:
        return Grade(
            level=GradeLevel.MEDIUM,
            reasons=("orphan_reattached_by_differentiator_and_pagination",),
            profile_maturity=maturity,
        )
    reasons: list[str] = []
    if prof is None:
        return Grade(
            level=GradeLevel.LOW,
            reasons=("no_profile_generic_reasoning",),
            profile_maturity=maturity,
        )
    if prof.instance.differentiators and diffs:
        level, reasons = GradeLevel.HIGH, ["instance_differentiator_present"]
    elif prof.instance.differentiators:
        level, reasons = GradeLevel.MEDIUM, ["differentiator_configured_not_found"]
    else:
        level, reasons = (
            GradeLevel.MEDIUM,
            ["no_differentiator_configured_evidence_weighed_collectively"],
        )
    worst = [
        t
        for t in internal
        if t.decision is BoundaryDecision.CONTINUE and t.grade.level is GradeLevel.LOW
    ]
    if worst:
        level = GradeLevel.LOW
        reasons.append("internal_continuation_only_by_do_not_split")
    if maturity is not Maturity.FULL and level is GradeLevel.HIGH:
        level = GradeLevel.MEDIUM
    return Grade(level=level, reasons=tuple(reasons), profile_maturity=maturity)


def _build_instances(
    run: _Run,
    page_identity: dict[int, IdentityDecision],
    page_grade: dict[int, Grade],
    seg_types: dict[int, str],
    foreign: dict[int, set[int]],
) -> tuple[list[InstanceResult], dict[int, str]]:
    policy = run.policy
    order = sorted(range(len(run.segments)), key=lambda k: run.segments[k].idx[0])
    ids = {k: f"inst-{n + 1:03d}" for n, k in enumerate(order)}
    page_instance: dict[int, str] = {}
    built: dict[int, InstanceResult] = {}
    seg_diffs: dict[int, dict[str, str]] = {}
    seg_hashes: dict[int, tuple[str, ...]] = {}

    for k in order:
        seg = run.segments[k]
        iid = ids[k]
        typ = seg_types.get(k, UNKNOWN_TYPE)
        prof = run.profiles.get(typ) if typ != UNKNOWN_TYPE else None
        evs = [run.evs[j] for j in seg.idx]
        for j in seg.idx:
            page_instance[j] = iid

        # Identity grade of the instance: its anchor; conflict lowers it.
        content = [j for j in seg.idx if run.evs[j].is_content]
        own = [j for j in content if run.local[j].known and run.local[j].document_type == typ]
        if own:
            anchor = max(own, key=lambda j: (GRADE_ORDER[page_grade[j].level], -j))
            id_grade = page_grade[anchor]
        else:
            first = content[0] if content else seg.idx[0]
            id_grade = page_grade[first]
        seg_foreign = set(foreign.get(k, set()))
        for j in content:
            li = run.local[j]
            if li.known and li.document_type != typ:
                seg_foreign.add(run.evs[j].page)
        if seg_foreign:
            id_grade = id_grade.model_copy(
                update={
                    "level": GradeLevel.LOW,
                    "reasons": (*id_grade.reasons, "identity_conflict_within_instance"),
                }
            )
            run.findings.append(
                Finding(
                    code="identity_conflict",
                    severity=Severity.WARNING,
                    message="Pages inside one instance carry strong evidence for different types.",
                    pages=tuple(sorted(seg_foreign)),
                    instance_ids=(iid,),
                )
            )

        # Boundary grade: weakest transition touching the instance.
        touching: list[Transition] = []
        internal: list[Transition] = []
        idx_set = set(seg.idx)
        pages_set = {run.evs[j].page for j in seg.idx}
        for j in seg.idx:
            if j in run.into:
                t = run.transitions[run.into[j]]
                touching.append(t)
                if j != seg.idx[0]:
                    internal.append(t)
        for j, t_idx in run.into.items():
            t = run.transitions[t_idx]
            if j not in idx_set and (t.bridged_from or t.from_page) in pages_set:
                touching.append(t)
        if touching:
            b_grade = _min_grade([t.grade for t in touching])
        else:
            b_grade = Grade(level=GradeLevel.HIGH, reasons=("whole_package_single_instance",))
        if prof is not None:
            b_grade = b_grade.model_copy(update={"profile_maturity": prof.maturity("boundary")})

        diffs = _differentiators(run, seg, prof)
        seg_diffs[k] = diffs
        seg_hashes[k] = tuple(sorted(ev.text_hash for ev in evs if ev.is_content))
        inst_grade = _instance_grade(run, seg, prof, internal, diffs)

        positions = list(seg.idx)
        seq, seq_grade, mp_grade = analyze_sequence(evs, positions, prof, seg_foreign)
        has_opening = any(
            run.local[j].known and run.local[j].title_strong and run.local[j].document_type == typ
            for j in content
        ) or any((pg := run.evs[j].pagination) is not None and pg.page == 1 for j in content)
        comp, comp_grade = evaluate_completeness(evs, prof, seq, has_opening=has_opening)

        # Typed findings from sequence and completeness.
        _sequence_findings(run, iid, seq)
        if comp.state is CompletenessState.INCOMPLETE and comp.reasons[0] != "pagination_gap":
            run.findings.append(
                Finding(
                    code=comp.reasons[0],
                    severity=Severity.WARNING,
                    message=f"Instance incomplete: {comp.reasons[0].replace('_', ' ')}"
                    + (f" ({', '.join(comp.missing_sections)})" if comp.missing_sections else ""),
                    pages=tuple(ev.page for ev in evs),
                    instance_ids=(iid,),
                )
            )
        if comp.state is CompletenessState.PARTIAL_EXCERPT:
            run.findings.append(
                Finding(
                    code="partial_excerpt",
                    severity=Severity.INFO,
                    message="Instance is part of a larger document; "
                    "missing scope cannot be established.",
                    pages=tuple(ev.page for ev in evs),
                    instance_ids=(iid,),
                )
            )

        state = InstanceState.AMBIGUOUS if seg.ambiguous_with else InstanceState.ASSIGNED
        readings: tuple[str, ...] = ()
        if seg.ambiguous_with:
            others = sorted({ids[o] for o in seg.ambiguous_with if o in ids})
            all_pages = sorted(
                {
                    run.evs[j].page
                    for o in [k, *seg.ambiguous_with]
                    if o < len(run.segments)
                    for j in run.segments[o].idx
                }
            )
            readings = (
                f"separate instances: {', '.join([iid, *others])}",
                f"one instance: pages {', '.join(map(str, all_pages))}",
            )
            run.findings.append(
                Finding(
                    code="ambiguous_instance",
                    severity=Severity.WARNING,
                    message=seg.orphan_note
                    or "Instance membership is AMBIGUOUS; both readings are kept.",
                    pages=tuple(ev.page for ev in evs),
                    instance_ids=(iid, *others),
                )
            )

        if prof is None:
            identity_state = IdentityState.UNKNOWN
        elif prof.enabled:
            identity_state = IdentityState.EXACT
        else:
            identity_state = IdentityState.KNOWN_UNSUPPORTED
        first_content = content[0] if content else seg.idx[0]
        label = None if prof else (inferred_label(run.evs[first_content]))
        grades = SixGrades(
            identity=id_grade,
            boundary=b_grade,
            instance=inst_grade,
            sequence=seq_grade,
            completeness=comp_grade,
            missing_page=mp_grade,
        )
        criticality = prof.criticality.value if prof else Criticality.STANDARD.value
        hold_reasons = _hold_reasons(policy, typ, grades, touching, state)
        if prof is not None and not prof.enabled:
            hold_reasons.insert(0, "type_known_but_not_enabled")
        built[k] = InstanceResult(
            instance_id=iid,
            document_type=typ,
            family=prof.family if prof else None,
            criticality=criticality,
            identity_state=identity_state,
            inferred_label=label,
            statement=None if prof else NO_PROFILE_STATEMENT,
            state=state,
            competing_readings=readings,
            pages=tuple(ev.page for ev in evs),
            differentiators={n: mask(v) for n, v in diffs.items()},
            version_markers=tuple(sorted({m for ev in evs for m in ev.version_markers})),
            sequence=seq,
            completeness=comp,
            grades=grades,
            routing=Routing.HOLD if hold_reasons else Routing.PROCEED,
            hold_reasons=tuple(hold_reasons),
        )

    _relations(run, built, ids, seg_types, seg_diffs, seg_hashes, order)
    instances = []
    for k in order:
        inst = built[k]
        if inst.routing is not Routing.HOLD:
            flagged = any(
                g.level in (GradeLevel.LOW, GradeLevel.INDETERMINATE)
                for g in (
                    inst.grades.identity,
                    inst.grades.boundary,
                    inst.grades.instance,
                    inst.grades.sequence,
                    inst.grades.completeness,
                    inst.grades.missing_page,
                )
            ) or any(
                f.severity is not Severity.INFO
                and (
                    inst.instance_id in f.instance_ids
                    or (not f.instance_ids and set(f.pages) & set(inst.pages))
                )
                for f in run.findings
            )
            inst = inst.model_copy(
                update={"routing": Routing.PROCEED_WITH_FLAG if flagged else Routing.PROCEED}
            )
        instances.append(inst)
    return instances, page_instance


def _hold_reasons(
    policy: Policy,
    typ: str,
    grades: SixGrades,
    touching: list[Transition],
    state: InstanceState,
) -> list[str]:
    reasons: list[str] = []
    if typ == UNKNOWN_TYPE and policy.hold_on_unknown_identity:
        reasons.append("identity_unknown")
    elif not _at_least(grades.identity.level, policy.identity_min):
        reasons.append(f"identity_below_{policy.identity_min.value}")
    if policy.hold_on_ambiguous_boundary and any(
        t.decision is BoundaryDecision.AMBIGUOUS for t in touching
    ):
        reasons.append("ambiguous_boundary")
    elif not _at_least(grades.boundary.level, policy.boundary_min):
        reasons.append(f"boundary_below_{policy.boundary_min.value}")
    if state is InstanceState.AMBIGUOUS and policy.hold_on_ambiguous_instance:
        reasons.append("ambiguous_instance")
    elif not _at_least(grades.instance.level, policy.instance_min):
        reasons.append(f"instance_below_{policy.instance_min.value}")
    return reasons


_SEQ_CODES = {
    SequenceFindingCode.MISSING: ("pagination_gap", Severity.WARNING),
    SequenceFindingCode.DUPLICATE: ("duplicate_page", Severity.WARNING),
    SequenceFindingCode.OUT_OF_ORDER: ("out_of_order_pages", Severity.WARNING),
    SequenceFindingCode.UNEXPECTED: ("unexpected_page", Severity.INFO),
    SequenceFindingCode.NON_CONTIGUOUS: ("non_contiguous_pages", Severity.WARNING),
}


def _sequence_findings(run: _Run, iid: str, seq: object) -> None:
    from intakeflow.classification.models import SequenceResult

    assert isinstance(seq, SequenceResult)
    for f in seq.findings:
        if f.code in _SEQ_CODES:
            code, sev = _SEQ_CODES[f.code]
            run.findings.append(
                Finding(
                    code=code,
                    severity=sev,
                    message=f.detail or code.replace("_", " "),
                    pages=f.source_pages or seq.source_pages,
                    instance_ids=(iid,),
                )
            )


def _relations(
    run: _Run,
    built: dict[int, InstanceResult],
    ids: dict[int, str],
    seg_types: dict[int, str],
    seg_diffs: dict[int, dict[str, str]],
    seg_hashes: dict[int, tuple[str, ...]],
    order: list[int],
) -> None:
    """Copies, versions and shared differentiators stay separate instances."""
    for n, a in enumerate(order):
        for b in order[n + 1 :]:
            if seg_types[a] != seg_types[b] or seg_types[a] == UNKNOWN_TYPE:
                continue
            ia, ib = built[a], built[b]
            same_diff = bool(seg_diffs[a]) and seg_diffs[a] == seg_diffs[b]
            if seg_hashes[a] and seg_hashes[a] == seg_hashes[b]:
                relation, code, sev = "exact_copy_of", "duplicate_instance", Severity.WARNING
                msg = "Exact copy of another instance; kept as a separate instance."
            elif same_diff and ia.version_markers != ib.version_markers:
                relation, code, sev = "version_variant_of", "version_variant", Severity.INFO
                msg = (
                    "Another version of the same document (version markers differ); kept separate."
                )
            elif same_diff:
                relation, code, sev = (
                    "shares_differentiator_with",
                    "shared_differentiator",
                    Severity.WARNING,
                )
                msg = "Shares its differentiator with another instance; kept separate."
            else:
                adjacent = abs(order.index(a) - order.index(b)) == 1
                shared = _shared_attributes(run, a, b)
                if adjacent and shared:
                    run.findings.append(
                        Finding(
                            code="false_merge_risk_avoided",
                            severity=Severity.INFO,
                            message="Adjacent instances of the same type share "
                            + ", ".join(shared)
                            + " but separate evidence keeps them apart.",
                            instance_ids=(ia.instance_id, ib.instance_id),
                            pages=(*ia.pages, *ib.pages),
                        )
                    )
                continue
            built[b] = ib.model_copy(
                update={
                    "related": (
                        *ib.related,
                        RelatedInstance(instance_id=ia.instance_id, relation=relation),
                    )
                }
            )
            ib = built[b]
            run.findings.append(
                Finding(
                    code=code,
                    severity=sev,
                    message=msg,
                    instance_ids=(ia.instance_id, ib.instance_id),
                    pages=(*ia.pages, *ib.pages),
                )
            )
            run.findings.append(
                Finding(
                    code="false_merge_risk_avoided",
                    severity=Severity.INFO,
                    message="Same type and same differentiator do not make the same instance.",
                    instance_ids=(ia.instance_id, ib.instance_id),
                    pages=(*ia.pages, *ib.pages),
                )
            )


def _shared_attributes(run: _Run, a: int, b: int) -> list[str]:
    def vals(k: int) -> dict[str, str]:
        out: dict[str, str] = {}
        for j in run.segments[k].idx:
            for name, m in run.evs[j].fields.items():
                if m.value:
                    out.setdefault(name, m.value.casefold())
        return out

    va, vb = vals(a), vals(b)
    return sorted(n for n in set(va) & set(vb) if va[n] == vb[n])


# --------------------------------------------------------------------------- page-level


def _page_findings(run: _Run, page_identity: dict[int, IdentityDecision]) -> None:
    for i, ev in enumerate(run.evs):
        li = run.local[i]
        if ev.is_blank:
            run.findings.append(
                Finding(
                    code="blank_page",
                    severity=Severity.INFO,
                    message="Blank page.",
                    pages=(ev.page,),
                )
            )
        elif ev.is_separator:
            run.findings.append(
                Finding(
                    code="separator_page",
                    severity=Severity.INFO,
                    message="Separator or cover sheet.",
                    pages=(ev.page,),
                )
            )
        elif ev.is_unreadable:
            run.findings.append(
                Finding(
                    code="unreadable_page",
                    severity=Severity.ERROR,
                    message=f"Page is {ev.ingest_state.value}; text evidence unavailable. "
                    "Visual evidence recommended; page kept in the unassigned bucket.",
                    pages=(ev.page,),
                )
            )
            run.statements.append(
                f"Context insufficient for page {ev.page} ({ev.ingest_state.value}): "
                "visual evidence recommended."
            )
        if ev.truncated:
            run.findings.append(
                Finding(
                    code="page_text_truncated",
                    severity=Severity.WARNING,
                    message="Page text exceeded the configured limit; "
                    "evidence taken from the first part only.",
                    pages=(ev.page,),
                )
            )
        if ev.embedded_instructions:
            run.findings.append(
                Finding(
                    code="embedded_instruction_text",
                    severity=Severity.WARNING,
                    message="Page contains instruction-like text; "
                    "treated as data, it has no effect.",
                    pages=(ev.page,),
                    evidence_refs=tuple(
                        ev.ref("embedded_instruction", EvidenceTier.STRUCTURAL, m)
                        for m in ev.embedded_instructions[:3]
                    ),
                )
            )
        final = page_identity[i]
        if ev.is_content and not li.known:
            reason = li.decision.reasons[0] if li.decision.reasons else "no_signal"
            thin = sum(not c.isspace() for c in run.pages[i].text) < 80
            if final.state is not IdentityState.EXACT and (
                thin or reason in ("tie", "look_alike_unresolved")
            ):
                run.statements.append(
                    f"Text evidence for page {ev.page} cannot resolve identity ({reason}): "
                    "visual evidence recommended."
                )
            if reason in ("tie", "look_alike_unresolved"):
                run.findings.append(
                    Finding(
                        code="identity_contested",
                        severity=Severity.WARNING,
                        message=f"Identity contested ({reason}) between "
                        + ", ".join(c.document_type for c in li.decision.candidates if c.strong)
                        + ".",
                        pages=(ev.page,),
                        evidence_refs=li.grade.evidence_refs,
                    )
                )
            elif final.state is IdentityState.UNKNOWN:
                run.findings.append(
                    Finding(
                        code="unknown_document_type",
                        severity=Severity.WARNING,
                        message=NO_PROFILE_STATEMENT
                        + (
                            f" Inferred label: {li.decision.inferred_label}."
                            if li.decision.inferred_label
                            else ""
                        ),
                        pages=(ev.page,),
                    )
                )
        refd = [r for r in li.refs if r.tier is EvidenceTier.REFERENCED]
        if refd:
            run.findings.append(
                Finding(
                    code="referenced_title_not_counted",
                    severity=Severity.INFO,
                    message="A document title appears as a reference or outside its zone; "
                    "it did not set identity.",
                    pages=(ev.page,),
                    evidence_refs=tuple(refd),
                )
            )


def _page_results(
    run: _Run,
    page_identity: dict[int, IdentityDecision],
    page_grade: dict[int, Grade],
    page_instance: dict[int, str],
    instances: list[InstanceResult],
) -> list[PageResult]:
    by_id = {inst.instance_id: inst for inst in instances}
    unassigned_grade = Grade(level=GradeLevel.INDETERMINATE, reasons=("unassigned_page",))
    out = []
    for i, ev in enumerate(run.evs):
        iid = page_instance.get(i)
        inst = by_id.get(iid) if iid else None
        if i in run.into:
            b_grade = run.transitions[run.into[i]].grade
        else:
            b_grade = Grade(level=GradeLevel.HIGH, reasons=("package_start",))
        if inst is not None:
            g = inst.grades
            grades = SixGrades(
                identity=page_grade[i],
                boundary=b_grade,
                instance=g.instance,
                sequence=g.sequence,
                completeness=g.completeness,
                missing_page=g.missing_page,
            )
        else:
            grades = SixGrades(
                identity=page_grade[i],
                boundary=b_grade,
                instance=unassigned_grade,
                sequence=unassigned_grade,
                completeness=unassigned_grade,
                missing_page=unassigned_grade,
            )
        out.append(
            PageResult(
                source_page_number=ev.page,
                ingest_state=ev.ingest_state,
                identity=page_identity[i],
                internal_page_number=ev.pagination.page if ev.pagination else None,
                declared_total=ev.pagination.total if ev.pagination else None,
                instance_id=iid,
                grades=grades,
                evidence=tuple(ev.refs),
                text_hash=ev.text_hash,
            )
        )
    return out


def _conserve(run: _Run, instances: list[InstanceResult]) -> Conservation:
    assigned = [p for inst in instances for p in inst.pages]
    unassigned = [u.source_page_number for u in run.unassigned]
    every = assigned + unassigned
    expected = [p.source_page_number for p in run.pages]
    ok = sorted(every) == sorted(expected) and len(every) == len(set(every))
    if not ok:
        raise ConservationError(
            f"page conservation violated: input {sorted(expected)}, assigned {sorted(assigned)}, "
            f"unassigned {sorted(unassigned)}"
        )
    return Conservation(
        input_pages=len(expected),
        assigned_pages=len(assigned),
        unassigned_pages=len(unassigned),
        ok=True,
    )
