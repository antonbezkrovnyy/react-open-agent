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
