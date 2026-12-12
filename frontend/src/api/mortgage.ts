// Mortgage domain API (backend /api/v1/mortgage, Phase 1). Live endpoints, no mock layer.

import { apiDownloadText, apiRequest, type Query } from "./client";
import type { Page } from "./types";

export interface MortgageCase {
  id: string;
  case_number: string;
  product_id: string | null;
  lifecycle_stage: string;
  status: string;
  loan_purpose: string | null;
  property_state: string | null;
  opened_at: string;
  closed_at: string | null;
  version: number;
  created_at: string;
}
export interface Participant {
  id: string;
  role: string;
  display_name: string;
  entity_id: string | null;
}
export interface CaseDocumentLink {
  id: string;
  document_id: string;
  declared_type: string | null;
  created_at: string;
}
export interface CaseDetail extends MortgageCase {
  participants: Participant[];
  documents: CaseDocumentLink[];
}
export interface Program {
  id: string;
  code: string;
  name: string;
  authority: string;
  description: string;
}
export interface Product {
  id: string;
  program_code: string;
  code: string;
  name: string;
  investor: string | null;
  jurisdiction: string | null;
  version: number;
  status: string;
  effective_from: string;
  effective_to: string | null;
}
export interface Taxonomy {
  lifecycle_stages: string[];
  event_types: { code: string; category: string; sensitive: boolean }[];
  document_types: { code: string; family: string; label: string; typical_stages: string[] }[];
}

export interface EventEvidence {
  document_id: string;
  page: number | null;
  region: number[] | null;
}
export interface MortgageEvent {
  id: string;
  case_id: string;
  entity_id: string | null;
  event_type: string;
  source: string;
  valid_time: string;
  recorded_at: string;
  actor_id: string | null;
  confidence: number | null;
  payload: Record<string, unknown>;
  verification_status: string;
  verified_by: string | null;
  supersedes_event_id: string | null;
  chain_seq: number;
  evidence: EventEvidence[];
}
export interface Fact {
  id: string;
  entity_id: string;
  fact_type: string;
  value: Record<string, unknown>;
  valid_from: string;
  valid_to: string | null;
  recorded_at: string;
}
export interface FactsResponse {
  as_of: string;
  known_at: string;
  facts: Fact[];
}
export interface Integrity {
  ok: boolean;
  checked: number;
  first_break_seq: number | null;
}

const enc = encodeURIComponent;

export const getTaxonomy = () => apiRequest<Taxonomy>("GET", "/mortgage/taxonomy");
export const listPrograms = () => apiRequest<Program[]>("GET", "/mortgage/programs");
export const listProducts = () => apiRequest<Product[]>("GET", "/mortgage/products");
export const listCases = (q: Query) => apiRequest<Page<MortgageCase>>("GET", "/mortgage/cases", { query: q });
export const getCase = (id: string) => apiRequest<CaseDetail>("GET", `/mortgage/cases/${enc(id)}`);
export const createCase = (body: {
  case_number: string;
  product_id?: string | null;
  lifecycle_stage?: string;
  loan_purpose?: string | null;
  property_state?: string | null;
}) => apiRequest<CaseDetail>("POST", "/mortgage/cases", { body });
export const changeStage = (id: string, stage: string, expectedVersion: number) =>
  apiRequest<CaseDetail>("POST", `/mortgage/cases/${enc(id)}/stage`, { body: { stage, expected_version: expectedVersion } });
export const addParticipant = (id: string, role: string, displayName: string) =>
  apiRequest<CaseDetail>("POST", `/mortgage/cases/${enc(id)}/participants`, { body: { role, display_name: displayName } });
export const linkDocument = (id: string, documentId: string, declaredType: string | null) =>
  apiRequest<CaseDetail>("POST", `/mortgage/cases/${enc(id)}/documents`, { body: { document_id: documentId, declared_type: declaredType } });

export const listEvents = (caseId: string) => apiRequest<MortgageEvent[]>("GET", `/mortgage/cases/${enc(caseId)}/events`);
export const recordEvent = (
  caseId: string,
  body: { event_type: string; valid_time: string; entity_id?: string | null; evidence?: { document_id: string; page?: number | null }[] },
) => apiRequest<MortgageEvent>("POST", `/mortgage/cases/${enc(caseId)}/events`, { body });
export const verifyEvent = (eventId: string, status: "verified" | "disputed") =>
  apiRequest<MortgageEvent>("POST", `/mortgage/events/${enc(eventId)}/verify`, { body: { status } });
export const listFacts = (caseId: string, q: Query) => apiRequest<FactsResponse>("GET", `/mortgage/cases/${enc(caseId)}/facts`, { query: q });
export const assertFact = (body: { entity_id: string; fact_type: string; value: Record<string, unknown>; valid_from: string }) =>
  apiRequest<Fact>("POST", "/mortgage/facts", { body });
export const correctFact = (factId: string, reason: string, value: Record<string, unknown> | null) =>
  apiRequest<Fact | null>("POST", `/mortgage/facts/${enc(factId)}/correct`, { body: { reason, value } });
export const getIntegrity = () => apiRequest<Integrity>("GET", "/mortgage/integrity/events");

export interface GuidelineSection {
  id: string;
  section_ref: string;
  title: string;
  summary: string;
}
export interface GuidelineVersion {
  id: string;
  label: string;
  status: string;
  effective_from: string;
  effective_to: string | null;
  sections: GuidelineSection[];
}
export interface GuidelineSource {
  id: string;
  code: string;
  title: string;
  authority: string;
  versions: GuidelineVersion[];
}
export interface RuleTest {
  id: string;
  name: string;
  context: Record<string, unknown>;
  expect_match: boolean;
}
export interface RuleVersion {
  id: string;
  rule_id: string;
  rule_code: string;
  rule_name: string;
  category: string;
  version_number: number;
  status: string;
  definition: Record<string, unknown>;
  guideline_section_id: string | null;
  effective_from: string;
  effective_to: string | null;
  created_by: string | null;
  approved_by: string | null;
  applicability: { program_code: string | null; product_code: string | null; lifecycle_stage: string | null; jurisdiction: string | null }[];
  tests: RuleTest[];
}
export interface Evaluation {
  id: string;
  rule_version_id: string;
  rule_code: string;
  version_number: number;
  effective_date: string;
  matched: boolean;
  trace: { fact: string; op: string; present: boolean; actual?: unknown; expected?: unknown; result: boolean }[];
  evaluated_at: string;
}
export interface WorkflowAction {
  id: string;
  case_id: string;
  rule_version_id: string;
  action_type: string;
  params: Record<string, unknown>;
  status: string;
  created_at: string;
}

const post = <T>(path: string, body?: unknown) => apiRequest<T>("POST", path, { body: body ?? {} });
export const listGuidelines = () => apiRequest<GuidelineSource[]>("GET", "/mortgage/guidelines");
export const createGuidelineSource = (b: { code: string; title: string; authority: string }) => post<GuidelineSource>("/mortgage/guidelines/sources", b);
export const createGuidelineVersion = (b: { source_id: string; label: string; effective_from: string }) => post<GuidelineVersion>("/mortgage/guidelines/versions", b);
export const addGuidelineSection = (versionId: string, b: { section_ref: string; title: string; summary: string }) =>
  post<GuidelineVersion>(`/mortgage/guidelines/versions/${enc(versionId)}/sections`, b);
export const setGuidelineStatus = (versionId: string, status: "approved" | "retired") => post<GuidelineVersion>(`/mortgage/guidelines/versions/${enc(versionId)}/status`, { status });
export const listRules = () => apiRequest<RuleVersion[]>("GET", "/mortgage/rules");
export const createRule = (b: { code: string; name: string; category: string }) => post<string>("/mortgage/rules", b);
export const createRuleVersion = (ruleId: string, b: unknown) => post<RuleVersion>(`/mortgage/rules/${enc(ruleId)}/versions`, b);
export const addRuleTest = (versionId: string, b: { name: string; context: Record<string, unknown>; expect_match: boolean }) =>
  post<RuleVersion>(`/mortgage/rule-versions/${enc(versionId)}/tests`, b);
export const runRuleTests = (versionId: string) => post<{ name: string; passed: boolean; expected: boolean; actual: boolean }[]>(`/mortgage/rule-versions/${enc(versionId)}/run-tests`);
export const submitRule = (versionId: string) => post<RuleVersion>(`/mortgage/rule-versions/${enc(versionId)}/submit`);
export const decideRule = (versionId: string, approve: boolean, note: string) => post<RuleVersion>(`/mortgage/rule-versions/${enc(versionId)}/decision`, { approve, note });
export const retireRule = (versionId: string) => post<RuleVersion>(`/mortgage/rule-versions/${enc(versionId)}/retire`);
export const evaluateCase = (caseId: string, asOf?: string) => post<Evaluation[]>(`/mortgage/cases/${enc(caseId)}/evaluate`, { as_of: asOf || null });
export const listEvaluations = (caseId: string) => apiRequest<Evaluation[]>("GET", `/mortgage/cases/${enc(caseId)}/evaluations`);
export const listActions = (caseId: string) => apiRequest<WorkflowAction[]>("GET", `/mortgage/cases/${enc(caseId)}/actions`);
export const settleAction = (actionId: string, execute: boolean, note: string) => post<WorkflowAction>(`/mortgage/actions/${enc(actionId)}/${execute ? "execute" : "dismiss"}`, { note });

export interface DatasetVersion {
  id: string;
  dataset_id: string;
  version_number: number;
  params: Record<string, unknown>;
  manifest_hash: string;
  report: {
    candidates: number;
    eligible: number;
    excluded: Record<string, number>;
    by_split: Record<string, number>;
    by_program: Record<string, Record<string, number>>;
    by_document_type: Record<string, number>;
    labels: Record<string, number>;
    warnings: string[];
  };
  created_at: string;
}
export interface Dataset {
  id: string;
  name: string;
  description: string;
  created_at: string;
  versions: DatasetVersion[];
}
export const listDatasets = () => apiRequest<Dataset[]>("GET", "/ai/datasets");
export const createDataset = (b: { name: string; description: string }) => post<Dataset>("/ai/datasets", b);
export const buildDatasetVersion = (id: string, b: { document_types: string[]; seed: string }) => post<DatasetVersion>(`/ai/datasets/${enc(id)}/versions`, b);
export const exportDatasetVersion = (id: string) => apiDownloadText(`/ai/dataset-versions/${enc(id)}/export`);

export interface Replay {
  id: string;
  as_of: string;
  selection: Record<string, unknown>;
  summary: { cases: number; changed: number; newly_matched: number; no_longer_matched: number; candidate_tests_passing: boolean; candidate_tests: number; has_baseline: boolean };
  created_at: string;
}
export interface Release {
  id: string;
  kind: string;
  to_rule_version_id: string;
  note: string;
  created_at: string;
}
export interface Proposal {
  id: string;
  title: string;
  rationale: string;
  status: string;
  rule_code: string;
  baseline_rule_version_id: string | null;
  baseline_version: number | null;
  candidate_rule_version_id: string;
  candidate_version: number;
  candidate_status: string;
  created_at: string;
  replays: Replay[];
  releases: Release[];
}
export interface MonitorSide {
  rule_version_id: string;
  evaluations: number;
  matched: number;
  actions: Record<string, number>;
  dismissal_rate: number | null;
}
export const listProposals = () => apiRequest<Proposal[]>("GET", "/improvement/proposals");
export const createProposal = (b: { title: string; rationale: string; candidate_rule_version_id: string; baseline_rule_version_id: string | null }) =>
  post<Proposal>("/improvement/proposals", b);
export const replayProposal = (id: string, stage: string | null) => post<Proposal>(`/improvement/proposals/${enc(id)}/replay`, { stage });
export const releaseProposal = (id: string, note: string) => post<Proposal>(`/improvement/proposals/${enc(id)}/release`, { note });
export const rollbackProposal = (id: string, note: string) => post<Proposal>(`/improvement/proposals/${enc(id)}/rollback`, { note });
export const monitorProposal = (id: string) => apiRequest<{ baseline?: MonitorSide; candidate?: MonitorSide }>("GET", `/improvement/proposals/${enc(id)}/monitor`);
