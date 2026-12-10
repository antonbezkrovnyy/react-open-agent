import type { DiffEntry } from "./draft";
import type { ParserItem } from "./parser";

export type NormalizationWork = {
  normalization_fields: Record<string, unknown>[];
  value_sets: Record<string, unknown>[];
  lookups: Record<string, unknown>[];
  transforms: Record<string, unknown>[];
  normalization_components: Record<string, unknown>[];
  normalization_profiles: Record<string, unknown>[];
};

export type NormalizationOverview = {
  release: number;
  parser_release: number;
  normalization_fields: number;
  normalization_components: number;
  normalization_profiles: number;
  value_sets: number;
  lookups: number;
  transforms: number;
  evidence: number;
  research: number;
  open_feedback: number;
  research_queue: number;
  drafts_count: number;
};

export type NormalizationParserDetail = {
  ok: boolean;
  parser: Omit<ParserItem, "evidence"> & { evidence: { raw: string; expected?: Record<string, unknown>; context?: Record<string, unknown> }[] };
  parser_release: number;
  normalization_release: number;
  normalization: NormalizationWork;
  output_contract: { schema_version: string; fields?: Record<string, unknown>[] } & Record<string, unknown>;
};

export type Lineage = {
  field: string;
  value: unknown;
  source_kind: string;
  source_values: Record<string, unknown>;
  rule: string;
  transform?: string | null;
  lookup?: string | null;
  component?: string | null;
  component_instance?: string | null;
  input_type: string;
  output_type: string;
};

export type NormalizationPreview = {
  ok: boolean;
  state_hash: string;
  parser_id: string;
  raw: string;
  captures: Record<string, unknown>;
  normalized: Record<string, unknown>;
  lineage: Lineage[];
  unused_captures: Record<string, unknown>;
  errors: string[];
  fields: Record<string, { description: string; type: string; source: unknown; kind: string }>;
};

export type NormalizationDraft = {
  draft_id: string;
  base_release: number;
  parser_release: number;
  status: string;
  updated_at: string;
  parser_ids: string[];
};

export type NormalizationDiff = {
  ok: boolean;
  draft_id: string;
  counts: Record<string, number>;
  entries: DiffEntry[];
};

export type NormalizationEntity = {
  id: string;
  name?: string;
  kind: string;
  description?: string;
  description_en?: string;
  type?: string;
  parser_ids: string[];
  score?: number;
  provider_mode?: string;
  [key: string]: unknown;
};

export type NormalizationEvidence = {
  evidence_id: string;
  parser_id: string;
  parser_release: number;
  parser_schema_version: string;
  raw: string;
  captures: Record<string, unknown>;
  parser_trace: Record<string, unknown>[];
  context: Record<string, unknown>;
  expected: Record<string, unknown>;
  source: string;
  created_at: string;
};

export type NormalizationResearch = {
  research_id: number;
  evidence_id: string;
  parser_id: string;
  base_release: number;
  parser_release: number;
  task: string;
  status: string;
  model_metrics: { model_calls?: number; total_tokens?: number };
  draft_id?: string | null;
  release?: number | null;
  error?: string | null;
  response_ru?: { text?: string; source_text?: string } | null;
  response?: {
    text?: string;
    decision?: string;
    reason?: string;
    state_hash?: string;
    limitations?: string[];
  } & Record<string, unknown>;
  created_at: string;
  updated_at: string;
};

export type NormalizationRelease = {
  version: number;
  content_hash?: string;
  parser_release: number;
  created_at: string;
  active: boolean;
  normalization_fields?: number;
  normalization_profiles?: number;
  snapshot?: NormalizationWork & { version: number };
};

export type NormalizationRequirement = {
  requirement_id: string;
  parser_id: string;
  family_id: string;
  field: string;
  status: string;
  revision: number;
  parser_release: number;
  current_parser_release?: number;
  stale?: boolean;
  stale_active?: boolean;
  expected_contract: Record<string, unknown>;
  evidence: { sample_rows?: string[]; coverage?: number } & Record<string, unknown>;
  golden_tests: { raw: string; expected: Record<string, unknown> }[];
  impact: Record<string, unknown>;
  history?: Record<string, unknown>[];
};

export type NormalizationDreamCandidate = {
  candidate_id: string;
  kind: string;
  title: string;
  entities: string[];
  reason: string;
  action: string;
  parser_ids?: string[];
  references?: Record<string, unknown>;
};

export type NormalizationDreamReport = {
  release: number;
  parser_release: number;
  read_only: boolean;
  can_apply: boolean;
  summary: {
    candidates: number;
    duplicates: number;
    unused: number;
    stale_profiles: number;
    missing_evidence: number;
    english_descriptions: number;
    semantic_drift?: number;
    temporal_gaps?: number;
  };
  candidates: NormalizationDreamCandidate[];
  note: string;
  application?: {
    ok: boolean;
    discovery: { status?: string; model_calls: number; total_tokens: number; error?: string };
    semantic_compaction: { ok: boolean; status: string; error?: string };
    localization: { ok: boolean; status: string; model_calls: number; total_tokens: number; error?: string };
    equivalence: { ok: boolean; checks: number; issues: unknown[] };
    publication: { ok: boolean; status: string; version: number; error?: string };
    feedback: { ok: boolean; resolved: number[]; deferred: unknown[] };
    draft_cleanup: { ok: boolean; deleted: number };
  };
};
