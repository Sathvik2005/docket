# 05a — Classification Reference Diagrams

Adapted from the owner's reference diagrams to IntakeFlow: provider-neutral (no named classifier), insurance-claim packages, synthetic data. Companion to [05-classification-strategy.md](05-classification-strategy.md).

## Layer map

```mermaid
flowchart TB
  subgraph ADMIN["1 Admin knowledge"]
    K1["Knowledge Profiles per document type"]
    K2["Policy: per-decision thresholds,<br/>tier caps, bundle policy, hold alarm"]
  end
  subgraph EVID["2 Evidence layer (deterministic)"]
    E1["Zone-aware anchors"]
    E2["Identifiers, hashes, pagination chain"]
  end
  subgraph REASON["3 Reasoning"]
    R1["Identity rules engine"]
    R2["Boundary and instance engine"]
    R3["Optional voters: text model, vision"]
  end
  subgraph POLICY["4 Policy layer"]
    P1["Agreement check"]
    P2["Six grade records"]
    P3["Hold and routing"]
  end
  subgraph QC["5 Next-step router (downstream)"]
    Q1["Routing rules"]
  end
  subgraph FLOW["6 Per-document flow"]
    D1["Extraction"] --> D2["Validation"] --> D3["Field review"]
  end
  ADMIN --> EVID
  ADMIN --> POLICY
  EVID --> REASON --> POLICY --> QC --> FLOW
  POLICY -->|"held items"| H["Review queue"]
```

## Cost-ordered cascade with hard caps

```mermaid
flowchart TD
  P["All pages and transitions"] --> T1["Tier 1: evidence + profile rules<br/>cost zero"]
  T1 -->|"uncontested"| OK["Accept with grades"]
  T1 -->|"contested: low margin, anchor conflict,<br/>look-alike fires, AMBIGUOUS"| T2["Tier 2: text model vote<br/>cap: share of pages per run"]
  T2 -->|"resolved and agrees with evidence"| OK
  T2 -->|"low text, visual type,<br/>look-alike unresolved"| T3["Tier 3: vision vote<br/>smaller cap"]
  T3 -->|"resolved"| OK
  T3 -->|"unresolved or disagrees with a strong anchor"| H["Hold and human review"]
  T2 -.->|"cap reached / disabled"| H
  T3 -.->|"cap reached / disabled"| H
```

In local/demo mode Tiers 2 and 3 are disabled, so every contested item holds. That is the intended safe default, not a gap.

## One boundary decision

```mermaid
flowchart TD
  T["Transition: page N to N+1"] --> D1{"Decisive new-instance signal?<br/>pagination restart, new claim / invoice / estimate number,<br/>form number change, clear new opening title"}
  D1 -->|"yes"| S["START_NEW"]
  D1 -->|"no"| D2{"Strong combination, none decisive alone?<br/>different vendor + different document date,<br/>different service period + different reference"}
  D2 -->|"yes"| S
  D2 -->|"no"| D3{"Continuation evidence?<br/>Page X of Y chain, terminal marker not reached,<br/>'continued' text"}
  D3 -->|"yes"| C["CONTINUE"]
  D3 -->|"no"| D4{"Only a heading, layout<br/>or content change?"}
  D4 -->|"yes"| C2["CONTINUE<br/>do-not-split principle"]
  D4 -->|"no: weak or conflicting"| A["AMBIGUOUS<br/>never defaulted"]
  A --> CC["Contested: voter if enabled, else hold that document"]
```

## Instance assembly and false-merge protection

```mermaid
flowchart TD
  P["Pages assigned to a type"] --> K{"Instance differentiator<br/>configured in the profile?"}
  K -->|"yes"| U["Use it: invoice number, estimate number,<br/>service period, signature state"]
  K -->|"no"| W["Weigh all distinguishing evidence together<br/>(no universal key)"]
  U --> Q{"Evidence settles same or different?"}
  W --> Q
  Q -->|"different"| N["New instance"]
  Q -->|"same"| M["Same instance"]
  Q -->|"cannot settle"| A["AMBIGUOUS<br/>keep both segmentations"]
  SH["Shared claimant, policy number,<br/>claim reference or vendor"] -.->|"corroborates only, never decides"| Q
```

## Identity outcomes

```mermaid
flowchart TD
  PG["Page evidence + profile signals"] --> AN["Zone-only anchors<br/>title, form id, issuer"]
  PG --> RS["Rules engine candidate list"]
  AN --> AG{"Anchor and candidate agree?"}
  RS --> AG
  AG -->|"yes"| EX["EXACT<br/>grade from evidence"]
  AG -->|"no, or look-alike pair fires"| HD["Hold with both candidates<br/>voter if enabled"]
  HD -->|"resolved"| EX
  RS -->|"no configured type fits"| CL{"Known family or<br/>look-alike close enough?"}
  CL -->|"yes"| CS["CLOSEST<br/>type + note, held"]
  CL -->|"no"| UN["UNKNOWN<br/>proposed label → catalog gap queue"]
  RS -->|"type known but not enabled"| KU["KNOWN_UNSUPPORTED<br/>visible, never hidden"]
```

## Evidence layer

```mermaid
flowchart LR
  subgraph IN["Inputs per page"]
    I1["Text with word positions<br/>(text layer or OCR)"]
    I2["Page image"]
    I3["Page and text hashes"]
  end
  subgraph EX["Deterministic extractors, versioned and unit-tested"]
    X1["Title and footer zones"]
    X2["Form id, issuer"]
    X3["Page X of Y, with fax header<br/>and package-stamp filter"]
    X4["Identifiers as masked tokens"]
    X5["Blank / separator / cover detector"]
    X6["Look-alike discriminators"]
    X7["Reset signatures per family"]
  end
  OUT["Evidence records:<br/>signal, tier, masked match, page, zone, extractor version"]
  IN --> EX --> OUT --> USE["Anchors · boundary/instance engine · grades · next-step router"]
```

Identifiers are stored masked (e.g. `CLM-****-4821`) in evidence records so evidence can be shown to any reviewer without exposing full values.

## Completeness: four states

```mermaid
flowchart TD
  I["Assembled instance"] --> T{"Terminal indicator reached, mandatory sections present,<br/>or pagination count satisfied?"}
  T -->|"affirmative evidence"| C["COMPLETE"]
  T -->|"no"| G{"Pagination gap, unreached mandatory section,<br/>or reference to absent content?"}
  G -->|"yes"| IN["INCOMPLETE<br/>name the missing pages or sections"]
  G -->|"no"| P{"Clearly part of a larger document,<br/>missing scope unknown?"}
  P -->|"yes"| PE["PARTIAL_EXCERPT"]
  P -->|"no"| ID["INDETERMINATE<br/>legitimate output"]
  NOTE["A required document missing elsewhere in the package<br/>never changes any of these"] -.-> I
```

## Life of one document through classification

```mermaid
stateDiagram-v2
  [*] --> Received
  Received --> Evidence : pages ingested
  Evidence --> Candidate : anchors + rules
  Candidate --> Assembled : boundary + instance
  Assembled --> Graded : six grades
  Graded --> Accepted : meets thresholds
  Graded --> Contested : below threshold
  Contested --> Graded : voter (if enabled)
  Contested --> Held : cap reached / unresolved / no voter
  Held --> Graded : reviewer decision
  Accepted --> Inventory : classified inventory
  Inventory --> NextStep : router
  NextStep --> [*]
```

## Next-step routing (first match wins)

Downstream of classification, one-way. "Critical" types (claim form) are the equivalent of the reference's Tier A.

```mermaid
flowchart TD
  R1{"Page conservation violated?"} -->|"yes"| B1["Block package, human review"]
  R1 -->|"no"| R2{"Duplicate of another page or document?"}
  R2 -->|"yes"| B2["Link to the original, skip"]
  R2 -->|"no"| R3{"Blank, separator or cover?"}
  R3 -->|"yes"| B3["Skip, counted for conservation"]
  R3 -->|"no"| R4{"Identity LOW or look-alike conflict?"}
  R4 -->|"yes"| B4["Critical: hold. Standard: validate with flag. Informational: note"]
  R4 -->|"no"| R5{"Identity UNKNOWN?"}
  R5 -->|"yes"| B5["Review + catalog gap queue;<br/>skip extraction for non-critical"]
  R5 -->|"no"| R6{"Boundary or instance AMBIGUOUS?"}
  R6 -->|"yes"| B6["Critical: hold that instance, siblings run.<br/>Others: extract the finer reading provisionally"]
  R6 -->|"no"| R7{"Completeness INCOMPLETE or PARTIAL?"}
  R7 -->|"yes"| B7["Extract fields present,<br/>flag 'request missing pages'"]
  R7 -->|"no"| OK["Extract, then validate.<br/>INDETERMINATE runs but blocks completeness-dependent rules"]
```

## Review and correction loop

```mermaid
flowchart LR
  RV["Reviewer splits, merges<br/>or retypes an instance"] --> ST["Store correction with the engine's answer,<br/>evidence and pre-correction assembly"]
  ST --> RE["Re-run extraction + validation<br/>only for affected instances"]
  ST --> CL["Cluster corrections<br/>by type, family and signal"]
  CL --> PR["Propose profile changes<br/>(human-approved, versioned)"]
  PR -.->|"never auto-applied"| ADMIN["Knowledge Profiles"]
```

## Observability for classification

Per run: effective config hash (profiles + thresholds), engine version, which tier decided each item. Dashboards: hold rate (alarm above 15%, never auto-release), AMBIGUOUS rate, silent-wrong rate on labelled fixtures, error taxonomy (`merge`, `split`, `shift`, `type`), voter usage against caps.

## Hold isolation: one document holds, the rest keep moving

```mermaid
sequenceDiagram
  participant Pipe as Pipeline
  participant Pol as Policy layer
  participant Q as Review queue
  participant Oth as Other instances
  Pipe->>Pol: grades for instance 7, instance decision AMBIGUOUS
  Pol->>Q: hold instance 7 only, with both readings and evidence
  Pol->>Oth: all other instances continue to extraction
  Q-->>Pol: reviewer picks a reading
  Pol->>Pipe: resume instance 7 from assembly
  Note over Pol,Q: hold rate above alarm level raises an alert, never auto-release
```

## No-regression gate for classifier changes

Any change to profiles, thresholds, or an enabled voter is evaluated before it becomes the default:

```mermaid
flowchart TD
  B["Baseline: current config<br/>config hash recorded"] --> R["Paired replay<br/>same text/OCR input"]
  N["Candidate config behind a flag"] --> R
  R --> G["Labelled fixtures + sealed set<br/>(sealed set never used for tuning)"]
  G --> M["Eight metrics, silent-wrong rate,<br/>voter usage, wall time"]
  M --> Q{"No metric worse,<br/>sealed set passes?"}
  Q -->|"yes"| PR["Promote: shadow → default"]
  Q -->|"no"| SH["Stay in shadow, fix, replay"]
```

## Ingest page states

Before evidence extraction each page gets an ingest state: `ok`, `blank`, `corrupt`, `encrypted`, `unreadable`. Non-`ok` pages are still counted for page conservation and surfaced as anomalies; they are never silently dropped.
