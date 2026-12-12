"""Improvement proposals, replay, release, rollback and post-release monitoring."""

import uuid
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from intakeflow.audit import service as audit
from intakeflow.core.clock import utcnow
from intakeflow.core.errors import AppError
from intakeflow.identity.deps import Principal
from intakeflow.identity.tenancy import get_owned
from intakeflow.mortgage import rules_engine as engine
from intakeflow.mortgage import rules_service as rules
from intakeflow.mortgage.improvement_models import (
    ImprovementProposal,
    ReleaseRecord,
    ReplayCaseResult,
    ReplayJob,
)
from intakeflow.mortgage.models import LoanProduct, MortgageCase
from intakeflow.mortgage.rules_models import (
    RuleApplicability,
    RuleEvaluation,
    RuleTestCase,
    RuleVersion,
    WorkflowExecution,
)

MAX_REPLAY_CASES = 500


def create_proposal(
    s: Session,
    p: Principal,
    *,
    title: str,
    rationale: str,
    candidate_id: uuid.UUID,
    baseline_id: uuid.UUID | None,
) -> ImprovementProposal:
    candidate = get_owned(s, RuleVersion, candidate_id, p)
    if candidate.status not in ("draft", "pending_approval"):
        raise AppError(422, "candidate_not_open", "The candidate must be a draft or submitted")
    if baseline_id is not None:
        baseline = get_owned(s, RuleVersion, baseline_id, p)
        if baseline.status != "approved":
            raise AppError(422, "baseline_not_live", "The baseline must be an approved version")
        if baseline.rule_id != candidate.rule_id:
            raise AppError(422, "different_rule", "Baseline and candidate must be the same rule")
    prop = ImprovementProposal(
        tenant_id=p.tenant_id,
        title=title,
        rationale=rationale,
        baseline_rule_version_id=baseline_id,
        candidate_rule_version_id=candidate_id,
        created_by=p.user_id,
    )
    s.add(prop)
    s.flush()
    audit.record(
        s,
        p.actor,
        "improvement_proposal.created",
        entity_type="improvement_proposal",
        entity_id=prop.id,
    )
    return prop


def _outcome(
    s: Session, v: RuleVersion, case: MortgageCase, ctx: dict[str, Any], jurisdiction: str | None
) -> tuple[bool, list[Any]]:
    """Would version `v` match this case, and which actions would it propose? Pure."""
    rows = list(
        s.scalars(select(RuleApplicability).where(RuleApplicability.rule_version_id == v.id))
    )
    if not any(rules._applies(a, case, ctx, jurisdiction) for a in rows):
        return False, []
    spec = engine.parse(v.definition)
    matched, _ = engine.evaluate(spec, ctx)
    actions = [a.model_dump() for a in spec.then] if matched else []
    return matched, actions


def replay(
    s: Session,
    p: Principal,
    proposal: ImprovementProposal,
    *,
    as_of: date | None,
    stage: str | None,
    limit: int,
) -> ReplayJob:
    """Evaluate baseline and candidate against historical cases. Writes only replay rows."""
    if proposal.status not in ("draft", "replayed"):
        raise AppError(409, "not_replayable", "This proposal can no longer be replayed")
    limit = min(limit, MAX_REPLAY_CASES)
    candidate = s.get(RuleVersion, proposal.candidate_rule_version_id)
    assert candidate is not None
    baseline = (
        s.get(RuleVersion, proposal.baseline_rule_version_id)
        if proposal.baseline_rule_version_id
        else None
    )
    day = as_of or utcnow().date()
    stmt = select(MortgageCase).where(MortgageCase.tenant_id == p.tenant_id)
    if stage:
        stmt = stmt.where(MortgageCase.lifecycle_stage == stage)
    cases = list(s.scalars(stmt.order_by(MortgageCase.created_at, MortgageCase.id).limit(limit)))
    if not cases:
        raise AppError(422, "no_cases", "No cases match the replay selection")
    tests = rules.run_tests(s, candidate)
    job = ReplayJob(
        tenant_id=p.tenant_id,
        proposal_id=proposal.id,
        as_of=day,
        selection={"stage": stage, "limit": limit},
        summary={},
        created_by=p.user_id,
    )
    s.add(job)
    s.flush()
    changed = newly = lost = 0
    for case in cases:
        ctx = rules.build_context(s, case, None, day)
        product = s.get(LoanProduct, case.product_id) if case.product_id else None
        juris = (product.jurisdiction if product else None) or case.property_state
        b_match, b_actions = _outcome(s, baseline, case, ctx, juris) if baseline else (None, [])
        c_match, c_actions = _outcome(s, candidate, case, ctx, juris)
        diff = (bool(b_match) != c_match) or b_actions != c_actions
        if diff:
            changed += 1
            newly += int(c_match and not b_match)
            lost += int(bool(b_match) and not c_match)
        s.add(
            ReplayCaseResult(
                tenant_id=p.tenant_id,
                job_id=job.id,
                case_id=case.id,
                baseline_matched=b_match,
                candidate_matched=c_match,
                baseline_actions=b_actions,
                candidate_actions=c_actions,
                changed=diff,
            )
        )
    job.summary = {
        "cases": len(cases),
        "changed": changed,
        "newly_matched": newly,
        "no_longer_matched": lost,
        "candidate_tests_passing": all(t["passed"] for t in tests) and bool(tests),
        "candidate_tests": len(tests),
        "has_baseline": baseline is not None,
    }
    proposal.status = "replayed"
    s.flush()
    audit.record(
        s,
        p.actor,
        "improvement_proposal.replayed",
        entity_type="improvement_proposal",
        entity_id=proposal.id,
        details=job.summary,
    )
    return job


def _latest_replay(s: Session, proposal: ImprovementProposal) -> ReplayJob | None:
    return s.scalar(
        select(ReplayJob)
        .where(ReplayJob.proposal_id == proposal.id)
        .order_by(ReplayJob.created_at.desc(), ReplayJob.id.desc())
        .limit(1)
    )


def release(s: Session, p: Principal, proposal: ImprovementProposal, note: str) -> ReleaseRecord:
    if proposal.status != "replayed":
        raise AppError(409, "replay_required", "Replay the proposal before releasing it")
    if proposal.created_by == p.user_id:
        raise AppError(409, "self_approval", "The proposer cannot approve their own proposal")
    job = _latest_replay(s, proposal)
    if job is None or not job.summary.get("candidate_tests_passing"):
        raise AppError(422, "evidence_incomplete", "The replay must show passing candidate tests")
    candidate = get_owned(s, RuleVersion, proposal.candidate_rule_version_id, p)
    # The rule gates (cited approved guideline, passing tests, a different approver) still apply.
    rules.decide(s, p, candidate, True, note or "Released via improvement proposal")
    if proposal.baseline_rule_version_id:
        baseline = get_owned(s, RuleVersion, proposal.baseline_rule_version_id, p)
        if baseline.status == "approved":
            rules.retire(s, p, baseline)
    proposal.status = "released"
    rec = ReleaseRecord(
        tenant_id=p.tenant_id,
        proposal_id=proposal.id,
        kind="release",
        from_rule_version_id=proposal.baseline_rule_version_id,
        to_rule_version_id=candidate.id,
        replay_job_id=job.id,
        approved_by=p.user_id,
        note=note[:500],
    )
    s.add(rec)
    s.flush()
    audit.record(
        s,
        p.actor,
        "improvement_proposal.released",
        entity_type="improvement_proposal",
        entity_id=proposal.id,
    )
    return rec


def rollback(s: Session, p: Principal, proposal: ImprovementProposal, note: str) -> ReleaseRecord:
    """Retire the candidate and restore the baseline as a NEW approved version (history is kept)."""
    if proposal.status != "released":
        raise AppError(409, "not_released", "Only a released proposal can be rolled back")
    candidate = get_owned(s, RuleVersion, proposal.candidate_rule_version_id, p)
    rules.retire(s, p, candidate)
    restored = candidate
    if proposal.baseline_rule_version_id:
        baseline = get_owned(s, RuleVersion, proposal.baseline_rule_version_id, p)
        latest = s.scalar(
            select(func.max(RuleVersion.version_number)).where(
                RuleVersion.rule_id == baseline.rule_id
            )
        )
        restored = RuleVersion(
            tenant_id=p.tenant_id,
            rule_id=baseline.rule_id,
            version_number=(latest or 0) + 1,
            status="draft",
            definition=baseline.definition,
            config_hash=baseline.config_hash,
            guideline_section_id=baseline.guideline_section_id,
            effective_from=utcnow().date(),
            effective_to=None,
            created_by=p.user_id,
        )
        s.add(restored)
        s.flush()
        for a in s.scalars(
            select(RuleApplicability).where(RuleApplicability.rule_version_id == baseline.id)
        ):
            s.add(
                RuleApplicability(
                    tenant_id=p.tenant_id,
                    rule_version_id=restored.id,
                    program_code=a.program_code,
                    product_code=a.product_code,
                    lifecycle_stage=a.lifecycle_stage,
                    jurisdiction=a.jurisdiction,
                )
            )
        for t in s.scalars(select(RuleTestCase).where(RuleTestCase.rule_version_id == baseline.id)):
            s.add(
                RuleTestCase(
                    tenant_id=p.tenant_id,
                    rule_version_id=restored.id,
                    name=t.name,
                    context=t.context,
                    expect_match=t.expect_match,
                )
            )
        s.flush()
        if not all(r["passed"] for r in rules.run_tests(s, restored)):
            raise AppError(422, "tests_failing", "The restored baseline fails its own tests")
        restored.status, restored.approved_by, restored.approved_at = (
            "approved",
            p.user_id,
            utcnow(),
        )
        s.flush()
    proposal.status = "rolled_back"
    rec = ReleaseRecord(
        tenant_id=p.tenant_id,
        proposal_id=proposal.id,
        kind="rollback",
        from_rule_version_id=candidate.id,
        to_rule_version_id=restored.id,
        approved_by=p.user_id,
        note=note[:500],
    )
    s.add(rec)
    s.flush()
    audit.record(
        s,
        p.actor,
        "improvement_proposal.rolled_back",
        entity_type="improvement_proposal",
        entity_id=proposal.id,
    )
    return rec


def monitor(s: Session, proposal: ImprovementProposal) -> dict[str, Any]:
    """Live behaviour of baseline and candidate: evaluations and how people treated the actions."""
    out: dict[str, Any] = {}
    for label, vid in (
        ("baseline", proposal.baseline_rule_version_id),
        ("candidate", proposal.candidate_rule_version_id),
    ):
        if vid is None:
            continue
        evals = s.execute(
            select(RuleEvaluation.matched, func.count())
            .where(RuleEvaluation.rule_version_id == vid)
            .group_by(RuleEvaluation.matched)
        )
        counts = {bool(k): n for k, n in evals}
        actions = dict(
            s.execute(
                select(WorkflowExecution.status, func.count())
                .where(WorkflowExecution.rule_version_id == vid)
                .group_by(WorkflowExecution.status)
            ).all()
        )
        settled = actions.get("executed", 0) + actions.get("dismissed", 0)
        out[label] = {
            "rule_version_id": str(vid),
            "evaluations": sum(counts.values()),
            "matched": counts.get(True, 0),
            "actions": actions,
            "dismissal_rate": round(actions.get("dismissed", 0) / settled, 3) if settled else None,
        }
    return out
