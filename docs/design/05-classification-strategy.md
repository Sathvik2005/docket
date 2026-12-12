# 05 — Classification and Package Assembly

Classification answers one question: **what did we receive, what is it, how should its pages be assembled, and is each received instance structurally complete?** It never answers "what should this claim package contain"; that belongs to a separate downstream requirements/next-step step.

This contract is model-independent. The rule-based engine built first, and any learned or multimodal model added later, must produce the same output shape with the same meaning. Swapping a provider changes evidence quality, never the contract.

The scenario is insurance-claim packages (synthetic data): a broker may submit one PDF containing a claim form, two invoices, a repair estimate and photos, in any order.

## The six decisions

Made independently, per page or per transition, each with its own grade. They are never blended into one score.

| # | Decision | Output values |
|---|---|---|
| 1 | **Identity**: what document type is this page? | a type from a Knowledge Profile, `UNKNOWN`, or an inferred type labelled "No configured Knowledge Profile, inferred classification" |
| 2 | **Boundary**: for each page transition | `CONTINUE`, `START_NEW`, `AMBIGUOUS` |
| 3 | **Instance**: which occurrence/copy/version | an instance ID, or `AMBIGUOUS` with competing readings |
| 4 | **Sequence**: order within the instance | source page number (never reordered), internal page number, findings: `in_order`, `missing`, `duplicate`, `out_of_order`, `unexpected`, `non_contiguous` |
| 5 | **Completeness**: per assembled instance | `COMPLETE`, `INCOMPLETE`, `PARTIAL_EXCERPT`, `INDETERMINATE` |
| 6 | **Anomalies**: typed findings from 2–5 | e.g. `false_split_risk_avoided`, `false_merge_risk_avoided`, `pagination_gap`, `duplicate_page`, `unreached_terminal_section` |

### Six independent grades

`identity`, `boundary`, `instance`, `sequence`, `completeness`, `missing_page`. Each grade record holds: `level` (`HIGH` | `MEDIUM` | `LOW` | `INDETERMINATE`), `reasons`, `evidence_refs` (page, zone, matched pattern, never full text), and `profile_maturity` (how much guidance the Knowledge Profile gave for this decision). Keyword or generic-term matches may raise identity at Supporting/Weak tier only and are never allowed to feed boundary, instance or completeness grades. When the profile gives little guidance for a decision, that grade is capped at `MEDIUM` and does not mirror identity.

Grades are evidence levels, not calibrated probabilities. The rule engine never emits a numeric "confidence"; if a future provider reports one, it is stored as `provider_reported` beside the grade and does not replace it.

## Evidence

Collected deterministically before any model runs (Tier 1, zero cost):

- page zones: title zone (top band), footer zone (bottom band), body
- form number/version, official title, issuer/carrier, vendor
- identifiers: claim reference, policy number, invoice number, estimate number, report number
- dates: incident date, invoice date, document date, execution date; statement/service periods
- "Page X of Y", section titles, continuation/terminal markers ("continued", "end of form", signature block)
- signature indicators, blank-page detection, page text hash and image hash (duplicates)

Evidence tiers for identity:

- **Strong**: form number, official title in the title zone, standardized structure, characteristic sections. Can support `HIGH` identity when not contradicted.
- **Supporting**: expected terminology, known section names, vendor name. Raises identity only together with Strong or other Supporting evidence.
- **Weak/generic**: generic insurance words (claim, policy, amount, insured, damage). Never establishes identity, however frequent.
- **Negative**: evidence inconsistent with a candidate lowers it. A form title that appears as a reference ("see attached Invoice"), an exhibit label, or in body text rather than the title zone does not override structural evidence.
- **Cross-page**: identity is checked against the surrounding pages and the instance being assembled.

## Document Knowledge Profiles

One profile per document type, in versioned config (`profiles/*.yaml`), so a new type is added without pipeline code changes:

```yaml
type: repair_invoice
family: financial            # context only: taxonomy and candidate narrowing, never grouping
version: 2026.10.1
identity:
  strong:    [{pattern: '^\s*INVOICE\b', zone: title}, {pattern: 'Invoice\s+(No|Number)[:#]', zone: any}]
  supporting: [Subtotal, 'Total Due', 'Bill To']
  negative:  [{pattern: 'Claim Form', zone: title}]
look_alikes: [repair_estimate]  # discriminators below must fire to separate them
discriminators:
  repair_estimate: {pattern: '\bEstimate\b', zone: title}
boundary:
  start_signals: [{pattern: 'Page\s+1\s+of\s+\d+', strength: decisive}, {field: invoice_number, change: decisive}]
instance:
  differentiators: [invoice_number]
completeness:
  terminal: ['Total Due']
  pagination: 'Page\s+(\d+)\s+of\s+(\d+)'
```

If no profile matches, the engine does not guess a configured type: it outputs `UNKNOWN` (or an inferred label explicitly marked as such) and holds the page.

## Decision rules

**Identity (rules engine).** Score each candidate by distinct Strong/Supporting hits, subtract Negative hits, require at least one Strong hit for `HIGH`. If the best candidate has zero Strong hits, ties another, or a configured look-alike discriminator does not separate them → `UNKNOWN` / `LOW`, reason stated (`no_signal`, `tie`, `look_alike_unresolved`).

**Boundary.** Do-not-split principle: a change of heading, section, layout or content type alone is never a boundary. `START_NEW` requires either (a) one decisive signal (pagination restart, new claim/invoice/report ID, clear new opening title), or (b) a corroborating combination of non-decisive signals (different vendor plus different document date, different service period plus different invoice number). Singular, weak or conflicting evidence → `AMBIGUOUS`. An ambiguous transition never defaults to continue or split.

**Instance.** False-merge protection: same type, same claimant, same policy, same vendor do not make the same instance. Use the profile's instance differentiators when configured; otherwise weigh all distinguishing evidence together. Shared attributes may corroborate but never establish an association. Unresolvable → `AMBIGUOUS` with both readings.

**Sequence.** Source page numbers are reported exactly as received and never reordered. Missing-page findings require affirmative evidence (a "Page 2 of 4" followed by "Page 4 of 4"); a short document is not assumed incomplete.

**Completeness.** Evaluated per assembled instance only after assembly, never blended across instances of the same type, never influenced by what else is or isn't in the package. An incomplete invoice is still an invoice.

**Page conservation.** Every input page appears in exactly one instance or in an explicit `unassigned` bucket. Asserted on every run; a violation fails the attempt.

## Cascade (deterministic first, models only for contested items)

```mermaid
flowchart TD
  P[Pages + transitions] --> T1[Tier 1: evidence layer + profile rules<br/>free, deterministic]
  T1 -->|uncontested| G[Six grade records]
  T1 -->|contested: low margin, look-alike, AMBIGUOUS| T2{Tier 2 configured?<br/>lightweight text classifier}
  T2 -->|no| POL
  T2 -->|yes, one vote| T3{Still contested and<br/>Tier 3 configured?<br/>vision / multimodal}
  T3 -->|no| POL
  T3 -->|yes, one vote| POL
  G --> POL{Policy layer<br/>per-decision thresholds}
  POL -->|meets thresholds| INV[Classified Document Inventory]
  POL -->|below threshold or disagreement| H[Hold that document only<br/>human review with readings + evidence]
  H --> INV
  INV --> NX[Downstream next-step step:<br/>extract / validate / review / request document]
```

- Models are a vote against the evidence, never an override. Disagreement between a model and Strong evidence means hold, not a silent switch.
- Each escalation tier has a hard cap (share of pages per run, configured); reaching the cap means hold.
- Only Tier 1 is built in Milestone 05. Tiers 2 and 3 are interface slots (`IdentityVoter`, `BoundaryVoter`) that are disabled by default.
- Document text is untrusted data. The rules only pattern-match; any future model receives text as data, never as instructions.

## Policy layer: hold, don't guess

- Thresholds are per decision (e.g. identity must be `HIGH` to auto-proceed to extraction; boundary `AMBIGUOUS` always holds).
- **Per-document hold**: only the affected instance is held; every other instance in the package proceeds to extraction.
- Nothing below threshold is auto-released. A hold rate above a configured alarm level (default 15%) raises an operational alert to fix the cause, never an auto-release.
- Routing bands are derived from the grades for a consumer's convenience and are never shown as a confidence.

## Separation from requirements

The downstream next-step step reads the Classified Document Inventory and decides what runs next (extract, validate, review, request a missing document). It is one-way: it never writes back into classification and never chooses an `AMBIGUOUS` reading; it can only open a reclassification review task for a human. Claim-type requirements ("an auto claim needs a repair estimate") live there, never in classification.

## What is stored

Per page: identity decision, evidence refs, grade. Per transition: boundary decision, signals, grade. Per instance: page list, sequence findings, completeness, grades, anomalies. Every run records the effective config hash (profiles + thresholds), engine version, and which tier decided each item. Human decisions (confirmed type, chosen boundary reading) are stored as labels with reviewer and time, and are never silently fed back into the rules.

## Measurement

`intakeflow eval classify --dataset fixtures/packages/v1` on a versioned, labelled synthetic package set reports, separately:

1. page identity accuracy, per-class precision/recall, confusion matrix (with `UNKNOWN`)
2. boundary accuracy
3. instance assembly accuracy (exact page-range match)
4. false-split count
5. false-merge count
6. sequence findings precision
7. completeness accuracy
8. missing-page precision
plus `AMBIGUOUS` rate, hold rate, and **silent-wrong rate** (wrong and not held), the headline safety metric.

Reports state the dataset version, size, and that fixture results do not establish production accuracy. A Tier 2 model is introduced only once the baseline's failure cases are measurable here, and only if it shows no regression on these metrics in a paired replay.
