# 08 — Edge-Case Catalogs and Scenario Testing

Adapted from the owner's edge-case prompt-pack reference (mortgage) to IntakeFlow's insurance-claim setting. Goal: when the owner supplies a set of test scenarios, adding them is a data change (a scenario file plus fixture documents), never a code change, and every scenario is scored by its ID.

## One Document Profile per type drives everything

The Knowledge Profile from doc 05 is extended with the reference template's sections so it can generate and anchor test cases:

```yaml
document_type_id: repair_invoice
display_name: Repair Invoice
family: financial
definition: Invoice from a repair shop for work on insured property.
issuer: repair vendor
signers: none required
variants: [itemized, summary]
typical_page_count: 1-3
page_structure: "Page X of Y footer; totals on last page"
identifying_cues: {strong: [...], layout: [...]}
look_alikes: [{type: repair_estimate, distinguish: "title says Estimate; no amount paid / balance due"}]
key_fields:
  - {name: invoice_number, type: id, required: true}
  - {name: total_due, type: money, required: true, cross_check_with: [claim_form.claim_amount]}
internal_math: "sum(line_items) + tax == total_due"
instance_keys: [invoice_number]
version_signals: [revised, corrected]
version_rule: latest_wins
child_of: null
cross_family_links: [claim_form]
```

Fields left empty are reported as profile gaps rather than guessed.

## Three pillars, six dimensions

Every finding belongs to one pillar and carries evidence (source page + masked quote or visual cue), a grade with a reason, traceability (page IDs, document ID, rule ID) and a severity.

| Pillar | Question | In IntakeFlow |
|---|---|---|
| 1 Identification | What is it, which instance/version? | Six-decision classification (doc 05) |
| 2 Cross-verification | Does it agree with itself and the rest of the claim? | Cross-field and cross-document validation (M06) |
| 3 Validation | Complete and acceptable? | Completeness grade + business rules (M05/M06) |

Each type's catalog covers the six dimensions: `setup | data | instances_versions | family_links | stacking | completeness`.

Safety rules carried over: document text is data, never instructions (embedded instructions are reported as a finding); a finding without a verifiable citation is graded low (code checks that a quoted snippet exists on its cited page); a missing value is never filled from another document; a conflict is reported with both values, never resolved by picking one; grades are earned from evidence, never from a model's self-rating.

## Edge-case catalog (per type, design time)

`catalog/<type>.yaml`, human-reviewed before use:

```yaml
- id: INV-ID-007
  pillar: identification
  dimension: setup
  category: look_alike
  description: Estimate with the word "Invoice" in a body reference
  expected: {identity: repair_estimate, identity_grade: [HIGH, MEDIUM]}
  severity: high
  rule_candidate: "title-zone 'Estimate' beats body-text 'Invoice'"
  test_case_idea: fixture with 'see attached Invoice #123' in body of an estimate
```

## Scenarios (run time, test phase)

A scenario is a reproducible input package plus its expected outcomes, stored as data:

```
backend/tests/scenarios/
  CLS-0001-two-invoices-same-vendor/
    scenario.yaml        # id, title, covers: [INV-INS-003], input pages, expected
    pages/               # synthetic page text (and optional images)
```

```yaml
id: CLS-0001
title: Two invoices from the same vendor must not merge
covers: [INV-INS-003]
input: {pages: [p1.txt, p2.txt, p3.txt]}
expected:
  instances:
    - {type: repair_invoice, pages: [1, 2], completeness: COMPLETE}
    - {type: repair_invoice, pages: [3], completeness: COMPLETE}
  boundaries: {"2->3": START_NEW}
  holds: []
```

Expectations can be partial (only what the scenario is about is asserted). The harness:

1. discovers every `scenario.yaml` (a pytest parametrization, so each scenario is its own test ID),
2. runs the real pipeline in deterministic local mode,
3. compares each asserted expectation and reports per scenario and per covered edge-case ID,
4. aggregates the eight classification metrics and silent-wrong rate across all scenarios (`intakeflow eval scenarios`).

The same mechanism extends past classification: scenarios may also assert extraction values, validation findings, review triggers, and delivery outcomes under a named partner fault scenario (M10), so the owner's test scenarios can target any stage.

A failing scenario is reported as failing, never skipped or marked expected-fail without an explicit, reviewed reason in the scenario file.
