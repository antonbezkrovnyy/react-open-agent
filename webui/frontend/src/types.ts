export type Summary = {
  total: number;
  covered: number;
  model_calls: number;
  total_tokens: number;
  duration_seconds: number | null;
};

export type ParserUsage = {
  parser_id: string;
  title: string;
  count: number;
  keysets: number;
};

export type QualityTotals = {
  events: number;
  issues: number;
  residual?: number;
  empty_captures?: number;
  empty_values?: number;
  not_in_raw?: number;
  missing_required?: number;
  undocumented?: number;
  conditional_missing?: number;
  static_mismatch?: number;
  forbidden_field?: number;
  type_errors?: number;
};

export type Overview = {
  release: number;
  summary: Summary;
  families: number;
  parsers: number;
  literals: number;
  atoms: number;
  composites: number;
  semantic_embeddings: number;
  quality: QualityTotals;
  family_usage: ParserUsage[];
  evidence_total: number;
  recent_releases: ReleaseSummary[];
  recent_changes: DiffEntry[];
  drafts_count: number;
  open_feedback: number;
};

export type EventItem = {
  line: number;
  raw: string;
  parser_id: string;
  title: string;
  status: "positive" | "negative";
};

export type FieldSpec = {
  name: string;
  source: string;
  required: boolean;
  category: string;
  type: string;
  role: string;
  description: string;
  value: string | null;
};

export type Layer = {
  id: string;
  source: string | { layer: string; path: string };
  kind: string;
  mode: string;
  composite: string | null;
  codec: string | null;
  params: Record<string, unknown>;
};

export type Applicability = {
  field: string;
  equals: string | null;
  one_of: string[] | null;
  present: boolean | null;
};

export type ParserItem = {
  parser_id: string;
  title: string;
  family: string;
  description: string;
  count: number;
  required_fields: string[];
  record_schema: FieldSpec[];
  layers: Layer[];
  applicability: Applicability[];
  example: string | null;
  evidence: { raw: string; expected: Record<string, unknown> }[];
  negative_evidence: string[];
  family_description?: string;
};

export type EventDetail = EventItem & {
  raw: string;
  captures: Record<string, string>;
  residual: string;
  parser: ParserItem;
};

export type ComponentItem = {
  kind: "literal" | "atom" | "composite";
  name: string;
  description: string;
  syntax: string | null;
  pattern: string | null;
  values: string[] | null;
  dependencies: Record<string, string>;
  positive_examples: string[];
  negative_examples: string[];
};

export type ComponentWork = {
  parsers: ParserItem[];
  family_descriptions: Record<string, string>;
  literals: ComponentItem[];
  atoms: ComponentItem[];
  composites: ComponentItem[];
};

export type NextComponentItem = ComponentItem & {
  matched: string;
  captures: Record<string, unknown>;
  parsers_count: number;
  composites_count: number;
};

export type NextComponentsResult = {
  input: string;
  matched_current: string;
  residual: string;
  complete: boolean;
  done: boolean;
  items: NextComponentItem[];
};

export type Quality = {
  totals: QualityTotals;
  parsers: ParserUsage[];
  issues: QualityIssue[];
  by_kind: Record<string, number>;
};

export type DreamCandidate = {
  candidate_id: string;
  kind: string;
  title: string;
  entities: string[];
  reason: string;
  action: string;
  references: Record<string, { parsers: string[]; composites: string[] }>;
  origin?: string;
  parser_ids?: string[];
  requirement_id?: string;
};

export type DreamReport = {
  release: number;
  trigger?: string;
  requested_by?: string;
  request_note?: string;
  read_only: boolean;
  can_apply: boolean;
  summary: {
    candidates: number;
    duplicate_components: number;
    unused_components: number;
    missing_descriptions: number;
    field_type_conflicts: number;
    localization: number;
    english_descriptions: number;
    proposals?: number;
    normalization_proposals?: number;
  };
  candidates: DreamCandidate[];
  proposal_ids?: string[];
  note: string;
};

export type DraftSummary = {
  draft_id: string;
  base_release: number;
  status: string;
  updated_at: string;
  parser_ids: string[];
};

export type DiffEntry = {
  kind: string;
  name: string;
  status: "added" | "removed" | "changed";
  before: unknown;
  after: unknown;
};

export type DiffResult = {
  ok: boolean;
  draft_id: string;
  counts: Record<string, number>;
  entries: DiffEntry[];
};

export type ValidationIssue = {
  kind: string;
  error: string;
  name?: string;
  parser_id?: string;
  field?: string;
  raw?: string;
  failing_path?: string[];
  remaining_input?: string;
};

export type ValidationResult = {
  ok: boolean;
  issues: ValidationIssue[];
  evidence: number;
  normalization_evidence?: number;
  scopes?: Record<string, { ok: boolean; checks: string[] }>;
  not_checked?: string[];
};

export type ExecuteResult = {
  ok: boolean;
  parser_id?: string;
  captures?: Record<string, string>;
  residual?: string;
  error?: string | null;
  failing_path?: string[];
  matched_prefix?: string;
  remaining_input?: string;
  trace?: unknown[];
};

export type PublishResult = {
  ok: boolean;
  error?: string;
  version?: number;
  status?: string;
  semantic_index?: { mode: string; indexed: number };
};

export type ReleaseSummary = {
  version: number;
  created_at: string;
  active: boolean;
  parsers: number;
  literals: number;
  atoms: number;
  composites: number;
};

export type ResearchSummary = {
  id: number;
  created_at: string;
  decision: string;
  parser_id: string | null;
  log_description: string;
  reason: string;
  essence: string;
  structure_count: number;
  schema_count: number;
  uncertainties: { claim: string; confidence: string; field?: string | null; required_context: string }[];
};

export type ResearchDetail = {
  id: number;
  created_at: string;
  response: {
    decision: string;
    parser_id: string | null;
    log_description: string;
    reason: string;
  };
  report: {
    essence: string;
    structure: { path: string; format: string; transform?: string | null; confidence: string }[];
    strategy: string[];
    record_schema: FieldSpec[];
    format_features: { property: string; implication: string; confidence: string }[];
    pitfalls: { name: string; mechanism: string; remediation: string }[];
    uncertainties: ResearchSummary["uncertainties"];
  } | null;
};

export type FeedbackItem = {
  id: number;
  agent: "parser" | "normalization";
  target_agent: "" | "parser" | "normalization";
  category: string;
  summary: string;
  evidence: string[];
  blocking: boolean;
  status: string;
  occurrences: number;
  resolution: string | null;
  proposed_contract: string;
  details: Record<string, unknown>;
  created_at: string;
  updated_at: string;
};

export type TreeNode = {
  kind: "family" | "parser" | "layer" | "composite" | "atom" | "literal";
  name: string;
  description?: string;
  syntax?: string | null;
  shared?: boolean;
  count?: number;
  source?: unknown;
  children: TreeNode[];
};

export type RegistryTree = {
  families: TreeNode[];
  components: TreeNode[];
};

export type QualityIssue = {
  kind: string;
  line: number;
  parser_id: string;
  field: string | null;
  raw: string;
};

export type ConnectionInfo = {
  current: string;
  databases: string[];
};

export type ComponentSearchItem = ComponentItem & {
  score: number;
  exact_score: number;
  semantic_score: number | null;
  match: "exact" | "semantic" | "hybrid";
  composites_count: number;
  parsers_count: number;
  composite_ids: string[];
  parser_ids: string[];
};

export type ProbeMatch = {
  name: string;
  kind: "composite";
  description: string;
  syntax: string;
  matched: string;
  span: [number, number];
  captures: Record<string, string>;
  alternatives: number;
  related_parser_ids?: string[];
};

export type AnalysisResult = {
  status: "covered" | "unknown" | "ambiguous";
  parser_id?: string | null;
  input: string;
  input_error?: string;
  families: { name: string; description: string; score: number; parsers_count: number }[];
  parsers: { parser_id: string; family: string; description: string; score: number }[];
  components: ProbeMatch[];
  other_components: ProbeMatch[];
  probe_complete: boolean;
  recommendation: string;
  advisor?: string;
  advisor_error?: string;
};

export type PreviewResult = {
  state_hash: string;
  input?: string;
  result: ExecuteResult & { matched?: string; span?: [number, number] };
};

export type FieldDefinition = {
  name: string;
  description: string;
  type: string;
  examples: unknown[];
  aliases: string[];
  value_set: string | null;
  parser_ids?: string[];
  score?: number;
};

export type NormalizationComponent = {
  name: string;
  description: string;
  inputs: { name: string; description: string; type: string }[];
  rules: Record<string, unknown>[];
  component_hash: string;
  parser_ids?: string[];
  score?: number;
};

export type NormalizationWork = {
  normalization_fields: FieldDefinition[];
  value_sets: Record<string, unknown>[];
  lookups: Record<string, unknown>[];
  transforms: Record<string, unknown>[];
  normalization_components: NormalizationComponent[];
  normalization_profiles: Record<string, unknown>[];
};

export type NormalizationPreview = {
  ok: boolean;
  state_hash: string;
  parser_id: string;
  raw: string;
  captures: Record<string, unknown>;
  normalized: Record<string, unknown>;
  lineage: {
    field: string;
    value: unknown;
    source_kind: string;
    source_values: Record<string, unknown>;
    rule: string;
    transform: string | null;
    lookup: string | null;
    evidence: string[];
    context: Record<string, unknown>;
    parser_id: string;
    input_type: string;
    output_type: string;
    coercion: string;
    component: string | null;
    component_instance: string | null;
  }[];
  unused_captures: Record<string, unknown>;
  errors: string[];
  fields: Record<string, { description: string; type: string; source: unknown; kind: string } | null>;
};

export type NormalizationSuggestion = {
  ok: boolean;
  text?: string;
  error?: string;
  work?: NormalizationWork;
  preview?: NormalizationPreview;
  changes: Record<string, unknown>[];
  model_metrics?: { model_calls: number; input_tokens: number; output_tokens: number; total_tokens: number };
};


export type NormalizationDreamCandidate = {
  candidate_id: string;
  kind: string;
  title: string;
  entities: string[];
  reason: string;
  action: string;
  parser_ids: string[];
  references: Record<string, { parsers: string[]; composites: string[] }>;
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
    component_candidates?: number;
    missing_evidence: number;
    english_descriptions: number;
  };
  candidates: NormalizationDreamCandidate[];
  note: string;
};
