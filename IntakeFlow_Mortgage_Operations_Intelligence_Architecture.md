# IntakeFlow --- Mortgage Operations Intelligence Platform

## Product vision, technical architecture, operating model, implementation plan, and master engineering prompt

**Status:** Proposed target architecture\
**Application:** IntakeFlow\
**Domain:** Mortgage operations across multiple loan programs\
**Core principle:** Evidence-backed, human-governed continuous
improvement

------------------------------------------------------------------------

## 1. Executive summary

The objective is not merely to build a mortgage document extraction
application or a standalone model-training dashboard. The objective is
to evolve IntakeFlow into a **Mortgage Operations Intelligence
Platform**.

The platform must:

1.  Ingest mortgage documents and loan packets.
2.  Process PDFs, scanned pages, images, tables, and supported document
    formats using OCR and multimodal open-source models.
3.  Present classifications, extracted fields, evidence, and validation
    results to human reviewers.
4.  Preserve reviewer corrections, approvals, disputes, exceptions, and
    operational outcomes.
5.  Connect documents and facts to mortgage cases, loan programs,
    lifecycle stages, relevant borrower/property events, and industry
    requirements.
6.  Identify events and determine which approved rules and business
    workflows may apply.
7.  Maintain a durable history of what happened, when it was effective,
    when the system learned it, what evidence supports it, and what
    action followed.
8.  Improve document models, reasoning models, rule coverage, and
    operational workflows using governed feedback.
9.  Replay historical cases against candidate model, rule, and workflow
    versions before release.
10. Provide a unified Studio inside IntakeFlow to inspect, compare,
    evaluate, approve, and govern improvements.

The architecture has three connected engines:

-   **IntakeFlow Execution Engine:** processes documents and runs
    mortgage operations.
-   **Mortgage Intelligence Engine:** understands programs, events,
    rules, relationships, and business responses.
-   **Self-Improvement Engine / Studio:** evaluates and improves models,
    rules, and workflows.

An LLM may identify candidate events, summarize evidence, propose rules,
or generate test cases. It must not independently invent, approve,
publish, or execute production mortgage policy.

------------------------------------------------------------------------

## 2. Product vision and scope

### 2.1 Product statement

**IntakeFlow turns mortgage documents and reviewed operational outcomes
into evidence-backed mortgage intelligence, then uses that intelligence
to improve document processing, event recognition, rules, and business
workflows.**

Keep these concepts separate:

-   A **document** is evidence.
-   An **extracted field** is a model observation.
-   A **human review** is a verification decision.
-   An **event** is something that happened or is asserted to have
    happened.
-   A **fact** is a claim about an entity with provenance and time
    semantics.
-   A **rule** determines how an applicable situation should be
    evaluated.
-   A **workflow** performs an operational response.
-   An **outcome** records what happened after that response.
-   A **training example** is a governed, approved example used to
    improve a model.

### 2.2 In scope

-   Mortgage loan cases and document packets.
-   PDF, scanned PDF, image, and supported office-document ingestion.
-   OCR, layout analysis, multimodal document understanding.
-   Classification, extraction, evidence localization, and validation.
-   Human review, corrections, approvals, disputes, and exception
    handling.
-   Multiple mortgage programs and lender-specific overlays.
-   Mortgage lifecycle events and relevant borrower/property events.
-   Versioned industry knowledge and rule catalogues.
-   Event-to-rule-to-action evaluation.
-   Operational workflow orchestration.
-   Historical comparison across decades, where legally and
    contractually permitted.
-   Temporal facts and immutable event history.
-   Pattern discovery and evidence-backed insights.
-   Open-source multimodal and text/reasoning model evaluation and
    fine-tuning.
-   Dataset curation and versioning.
-   W&B experiment tracking.
-   Historical case replay and regression testing.
-   Security, privacy, retention, auditability, and governance.

### 2.3 Out of scope for autonomous execution

The platform must not, without authorization and controls:

-   Make final credit, underwriting, eligibility, or adverse-action
    decisions.
-   Invent mortgage requirements from model-generated text.
-   Treat an unverified event extraction as a confirmed real-world
    event.
-   Treat every human edit as correct training ground truth.
-   Automatically publish new rules or deploy fine-tuned models.
-   Execute external business actions during historical replay.
-   Infer sensitive life events from weak or unrelated signals.

------------------------------------------------------------------------

## 3. The three-engine architecture

### 3.1 IntakeFlow Execution Engine

This is the operational system used by mortgage operations teams.

Responsibilities:

-   Receive loan cases and documents.
-   Store original documents and immutable versions.
-   Render PDFs into pages and prepare image inputs.
-   Run OCR, classification, extraction, and validation.
-   Create review tasks and present evidence to reviewers.
-   Record corrections, approvals, rejections, and reasons.
-   Evaluate approved rules.
-   Route work and execute permitted internal workflows.
-   Record operational outcomes and audit events.

IntakeFlow remains the operational system of record for cases,
documents, review decisions, and business process state.

### 3.2 Mortgage Intelligence Engine

Responsibilities:

-   Maintain mortgage entities and relationships.
-   Maintain loan program and product context.
-   Maintain mortgage lifecycle stages.
-   Identify candidate transaction events and relevant borrower/property
    events.
-   Resolve event dates, effective dates, evidence, and verification
    status.
-   Retrieve applicable guideline and lender-policy versions.
-   Evaluate approved rules and decision tables.
-   Identify required operational actions.
-   Track workflow execution and outcomes.
-   Maintain temporal facts and historical relationships.
-   Discover candidate patterns and exceptions.

### 3.3 Self-Improvement Engine / Studio

Responsibilities:

-   Compare model providers and versions.
-   Inspect inference results and reviewer feedback.
-   Curate and approve training examples.
-   Build immutable datasets.
-   Launch cloud GPU fine-tuning jobs.
-   Track experiments and metrics with Weights & Biases.
-   Evaluate models against frozen benchmark sets.
-   Propose rule and workflow improvements.
-   Test candidate rules and workflows against historical cases.
-   Compare baseline and candidate outcomes.
-   Require approval before promotion.
-   Track deployment, monitoring, and rollback.

------------------------------------------------------------------------

## 4. End-to-end operating model

``` mermaid
flowchart TD
    A[Mortgage documents and case data] --> B[IntakeFlow ingestion]
    B --> C[PDF rendering, OCR and multimodal inference]
    C --> D[Classification, extraction and evidence]
    D --> E[Validation and cross-document checks]
    E --> F[Human review and approval]
    F --> G[Verified facts and operational outcomes]
    G --> H[Mortgage event and entity resolution]
    H --> I[Program and guideline applicability]
    I --> J[Approved rule evaluation]
    J --> K[Operational workflow and actions]
    K --> L[Outcome capture and audit]
    L --> M[Historical intelligence and pattern discovery]
    M --> N[Learning and improvement proposals]
    N --> O[Dataset, model, rule or workflow experiments]
    O --> P[Historical replay and evaluation]
    P --> Q{Human / governance approval}
    Q -->|Approved| R[Versioned promotion]
    Q -->|Rejected| S[Record rejection and rationale]
    R --> T[Controlled IntakeFlow deployment]
    T --> A
    S --> M
```

### 4.1 Document intake

A case may contain PDFs, scanned PDFs, images, multi-page statements,
application forms, income, asset, credit, appraisal, title, closing, and
other supporting documents.

For every upload preserve:

-   Original binary object.
-   Cryptographic content hash.
-   Document version.
-   Upload time.
-   Claimed document date, if present.
-   Source and uploader.
-   Tenant and case association.
-   Processing status.
-   Retention classification.

Never overwrite original files when a corrected or newer version is
received.

### 4.2 Multimodal processing

Pipeline:

1.  File validation and malware scanning.
2.  PDF page rendering.
3.  Image normalization and orientation correction.
4.  OCR and layout analysis.
5.  Document classification.
6.  Field extraction.
7.  Table and checkbox interpretation.
8.  Page-level evidence localization.
9.  Schema validation.
10. Cross-document consistency checks.

Every extracted field should retain its source document version, page,
bounding box where available, supporting text, model version, inference
run, and confidence metadata. Model-reported confidence is not
automatically a calibrated probability; accuracy and calibration must be
measured.

### 4.3 Human review

Extend the existing IntakeFlow review workbench rather than creating a
duplicate review application.

Reviewers should be able to view the original page and extracted values
side by side, inspect evidence regions, confirm or correct fields,
reclassify documents, record reasons, dispute unsupported results,
inspect related documents and prior facts, and see model/rule versions.

A reviewer action creates a new decision/correction record. It must not
erase the original model prediction.

### 4.4 Verified facts and events

Preserve the distinction between:

-   Model-extracted candidate.
-   Human-confirmed fact.
-   Externally verified fact.
-   Rule-derived result.
-   Inferred or uncertain observation.
-   Disputed fact.

Each item needs status, provenance, applicable time, recording time, and
source evidence.

### 4.5 Rule evaluation and operations

Evaluate approved rules against event type, loan program,
product/investor context, lifecycle stage, effective date, guideline
version, evidence status, relevant facts, lender overlays, and exception
conditions.

Possible outcomes include no action, additional evidence, revalidation,
human review, escalation, task creation, hold, or an authorized internal
action.

------------------------------------------------------------------------

## 5. Mortgage domain knowledge model

### 5.1 Loan programs

The knowledge model should support:

-   Conventional loans, including applicable Fannie Mae and Freddie Mac
    requirements.
-   FHA-insured loans.
-   VA-guaranteed loans.
-   USDA Rural Development guaranteed loans.
-   Jumbo loans.
-   Non-QM loans.
-   Lender-specific and investor-specific products and overlays.

Each program/product should be versioned and may contain program
identifier, product identifier, authority/investor, eligibility context,
applicable stages, required document types, validation rules, guideline
references, effective dates, jurisdiction, lender overlays, and approval
status.

A generic program label is not enough to select a rule. Resolve the
exact product, policy source, transaction context, and effective date.

### 5.2 Mortgage lifecycle

Initial lifecycle catalogue:

1.  Lead / pre-qualification.
2.  Application.
3.  Initial disclosures.
4.  Processing.
5.  Verification of income/assets/employment.
6.  Credit and liabilities.
7.  Appraisal and property review.
8.  Underwriting submission.
9.  Conditional approval.
10. Conditions management.
11. Clear to close.
12. Closing disclosure and closing preparation.
13. Closing and funding.
14. Delivery / sale / servicing transfer.
15. Servicing.
16. Payment and escrow events.
17. Delinquency and loss mitigation.
18. Forbearance or modification.
19. Payoff, satisfaction, or closure.

Not every loan follows every stage.

### 5.3 Event taxonomy

Transaction and operational event examples:

-   `loan.application_received`
-   `loan.disclosures_issued`
-   `document.received`
-   `document.classified`
-   `document.extracted`
-   `credit.report_received`
-   `appraisal.completed`
-   `underwriting.submitted`
-   `underwriting.condition_issued`
-   `underwriting.condition_cleared`
-   `closing.disclosure_issued`
-   `loan.funded`
-   `loan.transferred`
-   `loan.payment_missed`
-   `loan.forbearance_requested`
-   `loan.modification_approved`
-   `loan.paid_off`

Relevant borrower/property event examples, only when supported and
authorized:

-   `borrower.employment_changed`
-   `borrower.income_changed`
-   `borrower.marital_status_changed`
-   `borrower.deceased`
-   `borrower.bankruptcy_filed`
-   `property.sold`
-   `property.transferred`
-   `property.occupancy_changed`
-   `property.damaged`
-   `property.ownership_changed`

These are event types, not assumptions. Do not infer sensitive
circumstances from weak or unrelated signals.

### 5.4 Event record

Each event should include:

-   Event ID.
-   Tenant ID.
-   Entity/case references.
-   Event type.
-   Event source.
-   Valid/effective time.
-   Recorded/transaction time.
-   Source document and version.
-   Source page and evidence region.
-   Actor type and ID.
-   Verification status.
-   Confidence/uncertainty metadata.
-   Related events.
-   Schema version.
-   Correction/supersession relationship.

------------------------------------------------------------------------

## 6. Temporal intelligence and 40--50-year history

### 6.1 Bitemporal data

Use two time dimensions:

-   **Valid time:** when a fact or event was true in the real world.
-   **Transaction time:** when the platform recorded or learned the
    fact.

Example: a document uploaded in 2025 may establish that a mortgage rate
changed in 2005. Preserve valid date 2005 and recorded date 2025. Do not
pretend the system knew the fact in 2005.

### 6.2 Historical questions

Support:

-   What was known about this loan as of a particular date?
-   What is now believed to have been true at that date?
-   What changed between two periods?
-   Which documents support the change?
-   Which rule version applied at the time?
-   Which workflow was executed?
-   What did the reviewer decide?
-   Was the historical decision correct according to evidence and policy
    available then?

### 6.3 Temporal fact example

``` json
{
  "fact_id": "uuid",
  "tenant_id": "uuid",
  "entity_id": "uuid",
  "fact_type": "mortgage.interest_rate",
  "value": 5.75,
  "unit": "percent",
  "valid_from": "2005-01-01T00:00:00Z",
  "valid_to": null,
  "recorded_at": "2025-03-12T10:30:00Z",
  "superseded_at": null,
  "verification_status": "human_verified",
  "source_document_id": "uuid",
  "source_document_version_id": "uuid",
  "source_page": 4,
  "schema_version": 1
}
```

### 6.4 Historical UI

Support timeline view, date-range selection, side-by-side comparison,
event filters, program filters, document filters, verification filters,
original/corrected values, rule versions, workflow history, and evidence
drill-down.

### 6.5 Retention

Use encrypted object storage, archive tiers, durable metadata and
indexes, integrity checks, backups, restoration tests, format migration,
legal holds, configurable retention, and deletion workflows. Not every
document, training example, model checkpoint, and audit record has
identical retention obligations.

------------------------------------------------------------------------

## 7. Mortgage Event-to-Action and Rules Engine

### 7.1 Responsibility

The engine determines which approved rules apply to an event and
produces an auditable evaluation result.

Rule evaluation should be deterministic. LLMs may assist with event
identification, source discovery, candidate rule drafting, and
explanations, but cannot publish or execute unapproved rules.

### 7.2 Rule categories

-   Document requirements.
-   Field and data validation.
-   Program and investor requirements.
-   Event applicability.
-   Exception and escalation.
-   Operational workflow.
-   Timing and freshness.
-   Lender-specific overlays.

### 7.3 Illustrative rule

``` yaml
rule_id: conventional.employment.change.review
version: 3

scope:
  program: conventional
  lifecycle_stage: underwriting

source:
  authority: official_guideline_or_approved_lender_policy
  reference_id: approved-source-reference
  source_version: approved-guideline-version

trigger:
  event_type: borrower.employment_changed

conditions:
  - evidence.status == "verified"
  - loan.stage == "underwriting"

evaluation:
  type: decision_table
  result: additional_review_required

actions:
  - create_review_task
  - request_approved_supporting_evidence
  - revalidate_affected_income_fields

effective_from: "2026-01-01"
effective_to: null

governance:
  status: approved
  approved_by: authorized_reviewer
```

This is a structural example, not an actual mortgage requirement.

### 7.4 Rule lifecycle

``` text
DISCOVERED -> DRAFT -> SOURCE_VALIDATED -> TESTED
-> DOMAIN_REVIEW -> APPROVED -> STAGED -> ACTIVE
-> SUPERSEDED / RETIRED
```

Every transition records actor, time, reason, source, test results, and
version.

### 7.5 Versioning

Store rule ID/version, source authority, source section/revision,
publication date, effective dates, program/product scope, loan stage,
conditions, evaluation method, outcome, actions, exceptions, approval
history, regression suite, and deployment history.

Support historical rule selection and current-rule evaluation as
separate operations.

### 7.6 Technology

Start with deterministic Python rule services, versioned decision
tables, Pydantic schemas, explicit policy applicability resolution,
workflow orchestration, and PostgreSQL rule history. Evaluate
DMN-compatible decision tables or Open Policy Agent for suitable
problems. Do not force every mortgage rule into one technology.

------------------------------------------------------------------------

## 8. Self-improvement: Three independent learning loops

### Loop A --- Document AI

``` text
Document processed
 -> Human correction / confirmation
 -> Feedback eligibility checks
 -> Approved training example
 -> Versioned VLM dataset
 -> Fine-tuning
 -> Frozen evaluation
 -> Human approval
 -> Model promotion
```

Improve classification, OCR-assisted understanding, extraction, table
interpretation, and evidence localization.

### Loop B --- Mortgage events and rules

``` text
Reviewed case and outcome
 -> Candidate event / exception / rule gap
 -> Retrieve authoritative guideline and lender policy
 -> Draft candidate rule
 -> Test against historical cases
 -> Domain expert review
 -> Staging
 -> Regression evaluation
 -> Approval and release
```

Rules must be versioned, inspectable, testable artifacts, not hidden in
model weights or prompts.

### Loop C --- IntakeFlow workflows

``` text
IntakeFlow execution
 -> Actual decisions and outcomes
 -> Compare expected with actual workflow
 -> Identify rework, missed checks, unnecessary review, delays
 -> Propose routing / validation / workflow change
 -> Historical replay
 -> Controlled approval
 -> Deployment and monitoring
```

A model improvement does not automatically imply a workflow improvement.
Measure them separately.

------------------------------------------------------------------------

## 9. Model architecture and training

### 9.1 Model roles

**Vision-language model:** images, rendered PDF pages, classification,
tables, checkboxes, layouts, and page-level evidence.

**Text/reasoning model:** reason over normalized evidence-backed facts,
summarize event histories, explain candidate discrepancies, assist rule
discovery, generate candidate tests, and produce structured
explanations.

**Deterministic services:** schema validation, arithmetic, rule
evaluation, program applicability, temporal queries, workflow
transitions, and authorization.

Do not use an LLM for exact deterministic computation or policy
enforcement.

### 9.2 Provider interface

``` python
from typing import Protocol

class DocumentModelProvider(Protocol):
    async def analyze_document(
        self,
        pages: list,
        schema: dict,
        context: dict,
    ) -> dict:
        ...

    async def health_check(self) -> bool:
        ...

    def capabilities(self) -> dict:
        ...
```

Capabilities include image support, multiple images, context limits,
input formats, LoRA/QLoRA support, training library compatibility,
adapter export, quantization, and inference runtime compatibility.

### 9.3 Training stack

-   PyTorch.
-   Hugging Face Transformers.
-   PEFT.
-   TRL.
-   Accelerate where required.
-   Weights & Biases.
-   Cloud GPU workers.
-   Versioned artifact storage.

Evaluate current open-weight Qwen and GLM vision-language candidates,
licensing, training support, GPU requirements, and export compatibility
before selection.

### 9.4 Dataset types

-   Mortgage document classification.
-   Mortgage field extraction.
-   Mortgage table understanding.
-   Layout and evidence localization.
-   Cross-document consistency.
-   Mortgage event identification.
-   Temporal question answering.
-   Program applicability.
-   Rule evaluation examples.
-   Workflow outcome classification.

Rule and workflow datasets do not replace actual deterministic rule and
workflow definitions.

### 9.5 Feedback eligibility

  Human action                        Eligibility
  ----------------------------------- -------------------
  Explicit field correction           Candidate
  Explicit confirmation               Candidate
  Document reclassification           Candidate
  Rejection without corrected truth   Not yet eligible
  Reviewer comment                    Not automatically
  Disputed decision                   Quarantine
  Unreviewed prediction               Never
  Conflicting reviewer decisions      Quarantine

Every training example needs provenance, document version, page image,
original prediction, approved target, reviewer decision, schema version,
model version, tenant, and data-use eligibility.

### 9.6 Dataset splitting

Split by loan/case and relevant entity identity, not random page.
Prevent leakage between training, validation, and frozen test sets.
Maintain program-specific evaluation slices.

------------------------------------------------------------------------

## 10. Historical case replay and evaluation

Before deploying a new model, rule, or workflow, replay historical cases
against candidate versions in an isolated environment.

Inputs:

-   Original document versions.
-   Original case context.
-   Historical facts and events.
-   Historical review decisions.
-   Applicable guideline/policy version.
-   Original model and rule versions.
-   Expected outputs and operational outcomes.

Controls:

-   No external partner delivery.
-   No real business action.
-   No mutation of historical production records.
-   Isolated candidate version IDs.
-   Deterministic replay where possible.
-   Explicit handling of nondeterministic model outputs.
-   Full run and artifact provenance.

Metrics:

  Area                    Measures
  ----------------------- -----------------------------------------------
  Classification          Accuracy, macro F1
  Extraction              Field precision, recall, F1, exact match
  Evidence                Correct source document, page, region
  Event detection         Precision and recall
  Program applicability   Correct policy selection
  Rule engine             Correct decisions, coverage, exceptions
  Workflow                Correct route and permitted action
  Human review            Correction rate, reviewer effort
  Operations              Rework, turnaround time, exception rate
  Reliability             Invalid outputs, failures, unsupported claims
  Cost                    Cost per document and loan packet

A historical decision may itself have been wrong. Domain experts must
define ground truth and adjudicate disputed cases.

------------------------------------------------------------------------

## 11. Integrated Studio UI

The Studio must be part of the existing IntakeFlow interface.

### Mortgage Operations

-   Overview.
-   Loan cases.
-   Document inbox.
-   Processing.
-   Review workbench.
-   Mortgage schemas.
-   Case history.

### Mortgage Intelligence Studio

-   Studio overview.
-   Mortgage event explorer.
-   Industry knowledge.
-   Program catalogue.
-   Rules studio.
-   Workflow studio.
-   Historical timeline.
-   Temporal comparison.
-   Relationship explorer.
-   AI insights.

### Model and Learning Studio

-   Model registry.
-   Document lab.
-   Model comparison.
-   Human feedback.
-   Dataset management.
-   Training experiments.
-   Evaluation centre.
-   Model deployments.

### Improvement and Governance

-   Improvement proposals.
-   Historical replay.
-   Regression results.
-   Rule approvals.
-   Workflow approvals.
-   Model promotion.
-   Audit history.
-   Access and retention management.

### Contextual navigation

From a document field, navigate to its source, original prediction,
human correction, related event, applicable program, rule evaluation,
business action, outcome, training example, and model evaluation.

From an event, navigate to evidence, facts, applicable rules, actions,
and later outcomes.

From a rule, navigate to source, versions, tests, affected programs,
replay results, and deployment history.

------------------------------------------------------------------------

## 12. Database architecture

Reuse existing IntakeFlow operational tables where semantics are
appropriate. Do not duplicate case, document, review, or audit systems
without a demonstrated need.

### Operational domain

-   `mortgage_cases`
-   `loan_participants`
-   `loan_products`
-   `case_documents`
-   Existing document/version/processing tables, adapted as appropriate.
-   Existing review task/correction/decision tables, extended as
    appropriate.

### Intelligence domain

-   `entities`
-   `entity_identifiers`
-   `entity_relationships`
-   `mortgage_events`
-   `event_evidence`
-   `temporal_facts`
-   `fact_corrections`
-   `entity_snapshots`
-   `detected_patterns`
-   `pattern_evidence`
-   `insight_records`
-   `insight_evidence`

### Knowledge and rules domain

-   `loan_programs`
-   `loan_products`
-   `guideline_sources`
-   `guideline_versions`
-   `guideline_sections`
-   `lender_overlays`
-   `rule_definitions`
-   `rule_versions`
-   `rule_applicability`
-   `rule_test_cases`
-   `rule_evaluations`
-   `rule_approvals`
-   `workflow_definitions`
-   `workflow_versions`
-   `workflow_executions`
-   `workflow_outcomes`

### AI and learning domain

-   `ai_models`
-   `ai_model_versions`
-   `ai_deployments`
-   `ai_inference_runs`
-   `ai_predictions`
-   `ai_feedback`
-   `ai_datasets`
-   `ai_dataset_versions`
-   `ai_dataset_examples`
-   `ai_training_jobs`
-   `ai_training_metrics`
-   `ai_evaluation_suites`
-   `ai_evaluation_runs`
-   `ai_model_promotions`

### Improvement governance domain

-   `improvement_proposals`
-   `improvement_experiments`
-   `replay_jobs`
-   `replay_case_results`
-   `approval_records`
-   `release_records`
-   `rollback_records`

### Data rules

-   Every tenant-owned record must be tenant-scoped.
-   Use tenant-aware authorization and database controls.
-   Original documents and predictions must be immutable or versioned.
-   Human corrections must not overwrite original outputs.
-   Events must have valid-time and recorded-time semantics where
    applicable.
-   Every insight must link to supporting evidence.
-   Every rule evaluation must record rule version and context.
-   Every workflow execution must record workflow version and outcome.
-   Every training job must record exact base model revision and dataset
    version.
-   Every model promotion must have evaluation and approval records.
-   Large binaries belong in encrypted object storage.
-   Use transactional outbox patterns for reliable event publication.
-   Use idempotency keys for asynchronous processing and action
    execution.

------------------------------------------------------------------------

## 13. Security, privacy, auditability, and reliability

Security is foundational.

### Security pillars

1.  Data encryption at rest and in transit.
2.  Tenant isolation.
3.  Identity, authentication, and least-privilege authorization.
4.  PII and sensitive-data classification.
5.  Secure document and model artifact storage.
6.  Immutable or tamper-evident audit records.
7.  Data retention, deletion, and legal-hold management.
8.  Secure GPU training and inference environments.
9.  Model and rule governance.
10. Backup, disaster recovery, and business continuity.

### Audit record

Capture actor, role, tenant, case, action, object type/ID, before/after
version references, timestamp, reason, source, correlation ID, and
model/rule/workflow version.

For tamper evidence, use cryptographic hashes and periodically signed
checkpoints in separately controlled immutable storage. Hash chaining
makes changes detectable but does not prove source information was
truthful.

### Privacy

-   Do not upload raw borrower documents or PII to W&B by default.
-   Send sanitized metrics and configuration metadata.
-   Keep training artifacts in controlled storage.
-   Apply purpose limitation to sensitive life-event information.
-   Require authorization and data-use eligibility before training.
-   Support legal holds and retention exceptions.
-   Establish model memorization and leakage testing.
-   Ensure deletion and correction processes account for derived
    datasets and model artifacts where legally required.

Consider SOC 2, ISO/IEC 27001, NIST AI RMF, applicable GLBA safeguards,
and applicable federal/state mortgage obligations. Architecture alone
does not establish certification or legal compliance.

------------------------------------------------------------------------

## 14. Cloud infrastructure and technology

  Layer                 Technology direction
  --------------------- ------------------------------------------------------------
  Frontend              Existing React + TypeScript
  API                   Existing FastAPI
  Database              Managed PostgreSQL
  Queue/cache           Existing Redis/job system
  Object storage        Encrypted S3-compatible storage
  PDF rendering         Dedicated processing workers
  OCR                   Pluggable OCR provider
  VLM inference         Independent GPU workers
  Text reasoning        Independent model adapter
  Fine-tuning           PyTorch, Transformers, PEFT, TRL
  Experiment tracking   Weights & Biases
  Model registry        Internal registry plus artifact storage
  Temporal data         PostgreSQL bitemporal tables initially
  Search/retrieval      PostgreSQL full-text and pgvector initially
  Rules                 Deterministic Python service and versioned decision tables
  Workflow              Existing orchestration, extended as needed
  Monitoring            Cloud observability plus ML metrics
  Secrets               Cloud secret manager
  Encryption keys       Cloud KMS
  GPU infrastructure    On-demand cloud GPU workers

Keep application control plane separate from GPU data plane. GPU jobs
should be queued, isolated, quota-controlled, cost-tracked, and shut
down when complete.

------------------------------------------------------------------------

## 15. API and service boundaries

Suggested route groups, adapted to existing API conventions:

``` text
/api/v1/mortgage/cases
/api/v1/mortgage/documents
/api/v1/mortgage/programs
/api/v1/mortgage/events
/api/v1/mortgage/timeline
/api/v1/mortgage/comparisons

/api/v1/intelligence/entities
/api/v1/intelligence/facts
/api/v1/intelligence/patterns
/api/v1/intelligence/insights

/api/v1/knowledge/sources
/api/v1/knowledge/guidelines
/api/v1/knowledge/rules
/api/v1/knowledge/rule-evaluations
/api/v1/knowledge/workflows

/api/v1/ai-studio/models
/api/v1/ai-studio/inference-runs
/api/v1/ai-studio/feedback
/api/v1/ai-studio/datasets
/api/v1/ai-studio/training-jobs
/api/v1/ai-studio/evaluations

/api/v1/improvement/proposals
/api/v1/improvement/replays
/api/v1/improvement/approvals
/api/v1/improvement/releases

/api/v1/governance/audit
/api/v1/governance/retention
```

Long-running inference, training, and replay operations should return
`202 Accepted` with a job ID. The UI should poll or subscribe to job
state. Use idempotency keys and correlation IDs.

------------------------------------------------------------------------

## 16. W&B integration

W&B tracks experiments. It must not become the mortgage case database or
repository for raw borrower documents.

Track:

-   Run ID.
-   Base model and revision.
-   Adapter and training configuration.
-   Dataset version and manifest hash.
-   Code commit.
-   Train and validation loss.
-   GPU memory and utilization.
-   Throughput.
-   Field-level metrics.
-   Classification metrics.
-   Event detection metrics.
-   Rule/workflow evaluation summaries.
-   Cost and duration.
-   Artifact references.

Do not upload unredacted borrower documents, PII, account numbers, or
raw training examples by default.

Every W&B run must link internally to an immutable `ai_training_jobs`
record.

------------------------------------------------------------------------

## 17. Implementation roadmap

### Phase 0 --- Repository and domain audit

-   Inspect current IntakeFlow architecture and tests.
-   Map tables, routes, services, workers, frontend screens,
    permissions, and provider interfaces.
-   Identify insurance-specific assumptions.
-   Identify reusable document/review/audit infrastructure.
-   Produce migration and compatibility plan.

**Deliverable:** Repository architecture and migration specification.

### Phase 1 --- Mortgage domain foundation

-   Introduce mortgage cases, participants, products, and document
    relationships.
-   Define document taxonomy.
-   Define loan program catalogue.
-   Define mortgage lifecycle and event taxonomy.
-   Define canonical extraction schemas.
-   Add tenant-aware permissions.

**Deliverable:** Mortgage-ready domain model.

### Phase 2 --- Temporal and event infrastructure

-   Implement append-only events.
-   Implement bitemporal facts.
-   Add event evidence.
-   Add entity resolution and relationships.
-   Implement historical queries and snapshots.
-   Add integrity and audit controls.

**Deliverable:** Persistent historical intelligence foundation.

### Phase 3 --- Real multimodal document processing

-   Implement PDF rendering.
-   Add real OCR.
-   Add VLM adapter interface.
-   Benchmark initial open models.
-   Implement structured extraction.
-   Store source evidence and predictions.
-   Integrate model outputs into human review.

**Deliverable:** Real mortgage document intelligence.

### Phase 4 --- Mortgage knowledge and rules engine

-   Ingest and version authoritative sources.
-   Implement program applicability.
-   Build rule definitions and decision tables.
-   Implement event-to-rule evaluation.
-   Implement workflow response mapping.
-   Add domain-expert approval.

**Deliverable:** Auditable event-to-action engine.

### Phase 5 --- Human feedback and learning data

-   Extend review feedback.
-   Add training eligibility.
-   Build dataset curation.
-   Add provenance and quality checks.
-   Implement immutable dataset snapshots.
-   Create program-aware splits.

**Deliverable:** Governed training datasets.

### Phase 6 --- AI Studio and fine-tuning

-   Build model registry.
-   Build document/model comparison UI.
-   Build training experiment UI.
-   Configure cloud GPU workers.
-   Implement VLM fine-tuning.
-   Implement text/reasoning fine-tuning.
-   Integrate W&B.

**Deliverable:** Actual fine-tuning capability.

### Phase 7 --- Historical replay and self-improvement

-   Build replay engine.
-   Compare model/rule/workflow versions.
-   Create improvement proposals.
-   Run frozen evaluation.
-   Add approval and release workflows.
-   Implement rollback and monitoring.

**Deliverable:** Controlled self-improvement platform.

### Phase 8 --- Production security and readiness

-   Tenant isolation testing.
-   Security threat modelling.
-   Privacy and retention review.
-   Backup/restore testing.
-   Load testing.
-   GPU cost controls.
-   Model and rule regression tests.
-   Operational runbooks.

**Deliverable:** Production readiness assessment.

------------------------------------------------------------------------

## 18. Acceptance criteria

The platform is not complete merely because the UI exists.

### Document processing

-   Upload supported PDFs and images.
-   Run real OCR and multimodal inference.
-   Generate schema-valid structured outputs.
-   Link extracted values to source evidence.
-   Preserve original predictions.

### Human review

-   Reviewers can correct and confirm results.
-   Decisions and reasons are persisted.
-   Corrections remain linked to source and model versions.
-   Unreviewed outputs cannot enter training datasets.

### Mortgage intelligence

-   Documents associate with loan cases and entities.
-   Events retain effective and recorded timestamps.
-   Events link to evidence.
-   Historical comparisons work.
-   Facts can be reconstructed for an as-of date.

### Rules and operations

-   Program applicability is explicit.
-   Rule versions and sources are retained.
-   Events trigger deterministic rule evaluation.
-   Operational actions are authorized and auditable.
-   Historical rule versions can be evaluated independently.

### Self-improvement

-   Approved examples form immutable datasets.
-   Real GPU fine-tuning jobs execute.
-   W&B runs link to internal jobs.
-   Models evaluate against frozen benchmarks.
-   Rules and workflows replay against historical cases.
-   Candidate changes require approval.
-   Promoted versions can be rolled back.

### Security and governance

-   Tenant isolation tests pass.
-   Sensitive data is not sent to external experiment tracking by
    default.
-   Audit records capture critical actions.
-   Retention and legal-hold policies are implemented.
-   Backup and restoration are tested.

------------------------------------------------------------------------

## 19. Reference architecture

``` mermaid
flowchart TB
    subgraph UX["Integrated IntakeFlow UI"]
      UI1[Loan and Document Workspace]
      UI2[Human Review]
      UI3[Historical Timeline]
      UI4[Rules and Workflow Studio]
      UI5[Model and Training Studio]
      UI6[Evaluation and Audit]
    end

    subgraph APP["Application and Domain Services"]
      CASE[Mortgage Case Service]
      DOC[Document Processing Service]
      REVIEW[Review and Feedback Service]
      TEMP[Temporal Event Service]
      KNOW[Knowledge and Program Service]
      RULE[Rule Evaluation Engine]
      FLOW[Workflow Orchestrator]
      IMP[Improvement Proposal Service]
    end

    subgraph AI["AI Services"]
      OCR[OCR and Layout]
      VLM[Multimodal Model Adapters]
      LLM[Text and Reasoning Adapters]
      TRAIN[Fine-tuning Workers]
      EVAL[Evaluation and Replay]
    end

    subgraph DATA["Persistent Data Layer"]
      PG[(PostgreSQL)]
      OBJ[(Encrypted Object Storage)]
      QUEUE[(Redis / Job Queue)]
      AUDIT[(Immutable Audit Archive)]
      VEC[(Vector Retrieval)]
    end

    subgraph GOV["Governance and Experimentation"]
      WANDB[W&B]
      REG[Internal Model Registry]
      APPROVAL[Human Approval]
      MON[Monitoring and Cost Controls]
    end

    UI1 --> CASE
    UI1 --> DOC
    UI2 --> REVIEW
    UI3 --> TEMP
    UI4 --> RULE
    UI4 --> FLOW
    UI5 --> TRAIN
    UI5 --> EVAL
    UI6 --> AUDIT

    DOC --> OCR
    OCR --> VLM
    VLM --> REVIEW
    REVIEW --> TEMP
    TEMP --> KNOW
    KNOW --> RULE
    RULE --> FLOW
    FLOW --> TEMP

    REVIEW --> TRAIN
    TEMP --> EVAL
    RULE --> EVAL
    FLOW --> EVAL
    TRAIN --> EVAL
    EVAL --> IMP
    IMP --> APPROVAL
    APPROVAL --> REG
    REG --> VLM
    REG --> LLM
    TRAIN --> WANDB

    CASE --> PG
    DOC --> PG
    DOC --> OBJ
    REVIEW --> PG
    TEMP --> PG
    KNOW --> PG
    RULE --> PG
    FLOW --> PG
    TRAIN --> OBJ
    EVAL --> PG
    IMP --> PG
    APP --> QUEUE
    APP --> AUDIT
    KNOW --> VEC
```

------------------------------------------------------------------------

# 20. Master engineering prompt for a repository-aware coding agent

Use the following prompt with Claude Code, Codex, Cursor, or another
coding agent after the IntakeFlow repository is available in its
workspace.

## MASTER IMPLEMENTATION PROMPT

You are the Principal Software Architect and Senior Full-Stack/ML
Engineer responsible for evolving the existing IntakeFlow codebase into
a production-oriented Mortgage Operations Intelligence Platform.

### Product objective

Build an integrated platform that combines:

1.  Mortgage document intake and processing.
2.  Multimodal open-source model inference.
3.  Human review and feedback.
4.  Mortgage industry knowledge and loan-program context.
5.  Event identification and temporal intelligence.
6.  Versioned mortgage business rules.
7.  Event-to-action and operational workflow orchestration.
8.  Historical case comparison and replay.
9.  Human-governed model, rule, and workflow improvement.
10. Security, privacy, auditability, and long-term data preservation.

This is NOT a standalone model-training dashboard and NOT merely a
document extraction application.

IntakeFlow is the execution platform. Mortgage Intelligence is the
domain/event/rule engine. Mortgage Operations Intelligence Studio is the
integrated learning, experimentation, evaluation, and governance
environment.

### Step 1 --- Inspect the repository before coding

Inspect the complete existing repository.

Identify:

-   Frontend framework and navigation.
-   Backend framework and module boundaries.
-   Database models and migrations.
-   Existing document upload and lifecycle.
-   Existing processing workers.
-   Existing OCR/classification/extraction providers.
-   Review tasks, field corrections, and review decisions.
-   Existing schemas and validation.
-   Existing audit events.
-   Authentication, roles, and permission codes.
-   Existing API conventions.
-   Test structure and fixtures.
-   Synthetic or demo-only implementations.

Produce a repository audit mapping every reusable component to the
proposed architecture.

Do not assume that a component is production-ready merely because its
interface exists.

Do not replace working infrastructure without a clear technical reason.

### Step 2 --- Establish mortgage domain architecture

Introduce a proper mortgage domain:

-   Mortgage cases.
-   Loan participants.
-   Loan products and programs.
-   Case/document associations.
-   Mortgage document taxonomy.
-   Canonical extraction schemas.
-   Mortgage lifecycle stages.
-   Mortgage transaction event taxonomy.
-   Relevant borrower/property event taxonomy.

Keep the design extensible across conventional, FHA, VA, USDA, jumbo,
Non-QM, and lender-specific products.

Do not encode specific guideline requirements without authoritative
sources and explicit applicability.

### Step 3 --- Implement document intelligence

Build replaceable provider interfaces for OCR, PDF rendering, multimodal
vision-language inference, and text/reasoning inference.

Benchmark at least two compatible open-weight VLM candidates before
choosing a production model.

Evaluate current model checkpoints, licensing, architecture, training
compatibility, hardware needs, inference support, and export formats.

Every extraction result must preserve original document version, page,
evidence region where available, supporting text, model
identifier/revision, inference run, output schema version, and
confidence metadata.

Integrate model output into the existing review workbench.

### Step 4 --- Implement human feedback

Extend existing review workflows rather than creating a duplicate review
system.

Capture original prediction, corrected/confirmed value, reviewer
identity, timestamp, reason code, supporting evidence, decision status,
and training eligibility.

Never overwrite original predictions.

Never automatically use unreviewed predictions as ground truth.

Quarantine disputed or conflicting examples.

### Step 5 --- Implement temporal intelligence

Build append-only event records, bitemporal facts, entity relationships,
event evidence, historical snapshots, historical queries, and
correction/supersession relationships.

Support valid time and transaction time.

Implement queries that distinguish what was true at a particular date
according to current knowledge from what the platform knew at a
particular historical date.

Maintain provenance and tenant isolation.

### Step 6 --- Implement mortgage knowledge and rules

Build a versioned knowledge catalogue for loan programs, authoritative
industry sources, guideline versions, lender overlays, effective dates,
and program applicability.

Implement a deterministic rule evaluation engine.

Rules must be versioned, sourced, testable, approved, and auditable.

LLMs may help draft candidate rules or identify knowledge gaps but
cannot autonomously publish production rules.

Implement event-to-rule-to-action evaluation with explicit outputs and
permitted workflow actions.

### Step 7 --- Implement operational workflows

Represent operational workflow definitions and versions separately from
rules.

Connect event triggers, rule evaluation, required evidence, human
review, routing, escalation, operational task execution, and outcome
capture.

All external or irreversible actions must be explicitly authorized.

Historical replay must run in a sandbox without executing real external
actions.

### Step 8 --- Implement self-improvement

Build three separate improvement pipelines.

**Document model improvement:** human-reviewed examples, dataset
curation, VLM fine-tuning, evaluation, and model promotion.

**Rule improvement:** candidate rule discovery, source verification,
test generation, historical replay, domain expert approval, and rule
release.

**Workflow improvement:** operational outcome analysis, process gap
identification, candidate workflow changes, historical replay, approval,
and release.

Do not conflate these pipelines.

### Step 9 --- Implement training and experiment infrastructure

Use PyTorch, Hugging Face Transformers, PEFT, TRL, cloud GPU workers,
and W&B.

Create model registry, dataset registry, immutable dataset versions,
training job management, model artifact lineage, evaluation suite, and
promotion records.

Training jobs must record exact base model revision, dataset
version/hash, configuration, code commit, and output artifact.

Do not send raw borrower PII or documents to W&B by default.

### Step 10 --- Implement historical replay

Create a replay engine that accepts historical cases, original
documents, historical facts/events, original decisions, candidate model
version, candidate rule version, and candidate workflow version.

Compare baseline and candidate results.

Measure classification, extraction, event identification, program
applicability, rule correctness, workflow outcomes, human review effort,
processing time, reliability, and cost.

Prevent external side effects during replay.

### Step 11 --- Implement the integrated UI

Extend the existing IntakeFlow UI. Do not build a disconnected frontend.

Implement:

1.  Studio overview.
2.  Mortgage Event Explorer.
3.  Industry Knowledge.
4.  Program Catalogue.
5.  Rules Studio.
6.  Workflow Studio.
7.  Historical Timeline.
8.  Temporal Comparison.
9.  Model Registry.
10. Document Lab.
11. Model Comparison.
12. Human Feedback.
13. Dataset Management.
14. Training Experiments.
15. Evaluation Centre.
16. Historical Replay.
17. Self-Improvement Proposals.
18. Model/Rule/Workflow Promotion.
19. Audit and Governance.

Use contextual links so users can navigate from a document to its event,
rule, workflow, review, training example, and evaluation history.

### Step 12 --- Security and governance

Implement tenant isolation, RBAC, sensitive-data classification,
encryption, secure artifact storage, audit logging, retention policies,
legal holds, deletion workflows, model/rule approvals, backup and
recovery, and GPU cost controls.

Ensure every sensitive operation has a traceable actor and purpose.

### Engineering execution rules

1.  Do not attempt a giant rewrite.
2.  Work in small, reviewable phases.
3.  Start with repository audit and architecture decisions.
4.  Preserve existing tests and working behavior.
5.  Add migrations incrementally.
6.  Use typed API contracts and schema validation.
7.  Add unit, integration, and end-to-end tests.
8.  Use realistic synthetic mortgage data for development.
9.  Do not use real borrower data without authorization and safeguards.
10. Do not simulate successful GPU training.
11. Do not mark a feature complete if it is only a placeholder UI.
12. Do not publish rules or models without approval.
13. Document assumptions and unresolved domain questions.
14. Keep all providers replaceable.
15. Ensure each phase has demonstrable acceptance criteria.

### Required outputs before implementation

First produce:

-   Repository audit.
-   Existing-to-target component mapping.
-   Architecture decision records.
-   Domain model.
-   Database relationship diagram.
-   Event taxonomy.
-   Temporal data design.
-   Rules and workflow model.
-   Security threat model.
-   API contract proposal.
-   Frontend screen specification.
-   Phased migration plan.
-   Test strategy.

Do not immediately begin modifying files.

After architecture review, implement Phase 0 and Phase 1. Run tests,
report changed files, explain migrations, and document deviations. Wait
for approval before proceeding to the next major phase.

### Definition of success

Demonstrate a complete, traceable cycle:

A mortgage document enters IntakeFlow. A real multimodal model processes
it. A human reviews and corrects the output. Verified facts and events
are recorded. The mortgage intelligence engine resolves applicable
program and guideline context. Approved rules determine the expected
operational response. IntakeFlow executes permitted workflows and
captures outcomes. The Studio uses those outcomes to propose model,
rule, or workflow improvements. Candidate changes are replayed against
historical cases, evaluated, approved, versioned, and deployed under
governance.

The platform must improve all three dimensions independently while
preserving unified end-to-end evaluation.

**Do not optimize for a visually impressive dashboard at the expense of
the underlying data, event, rule, learning, and governance
architecture.**

------------------------------------------------------------------------

# 21. Primary research and reference sources

Use official, current sources when building the industry knowledge
catalogue. Retain publication/revision and effective dates.

### Mortgage industry

-   Fannie Mae Selling Guide: https://selling-guide.fanniemae.com/
-   Freddie Mac Single-Family Seller/Servicer Guide:
    https://guide.freddiemac.com/
-   HUD FHA Handbook 4000.1:
    https://www.hud.gov/program_offices/housing/sfh/handbook_4000-1
-   VA Lenders Handbook: https://www.benefits.va.gov/warms/pam26_7.asp
-   USDA Rural Development Handbooks:
    https://www.rd.usda.gov/resources/directives/handbooks
-   MISMO: https://www.mismo.org/

### Models and training

-   Hugging Face Transformers: https://huggingface.co/docs/transformers/
-   Hugging Face PEFT: https://huggingface.co/docs/peft/
-   Hugging Face TRL: https://huggingface.co/docs/trl/
-   PyTorch: https://pytorch.org/docs/
-   Weights & Biases: https://docs.wandb.ai/

### Governance

-   NIST AI Risk Management Framework:
    https://www.nist.gov/itl/ai-risk-management-framework
-   NIST Cybersecurity Framework: https://www.nist.gov/cyberframework
-   AICPA SOC resources: https://www.aicpa-cima.com/
-   ISO/IEC 27001: https://www.iso.org/standard/27001

------------------------------------------------------------------------

# 22. Final product definition

**IntakeFlow** is the mortgage operations execution platform.

**Mortgage Intelligence** is the persistent industry, event, temporal,
and rules knowledge layer.

**Mortgage Operations Intelligence Studio** is the integrated
environment that observes, compares, learns, evaluates, and governs
improvements.

The platform connects:

**Documents → AI processing → Human review → Verified facts → Mortgage
events → Program and guideline context → Rules → Business workflows →
Operational outcomes → Learning → Historical replay → Approved
improvement.**

The ultimate goal is not merely a more accurate extraction model. It is
a mortgage operations platform that increasingly understands the
documents, events, requirements, exceptions, and operational responses
involved in mortgage workflows---and improves through evidence, human
expertise, measurable evaluation, and controlled releases.
