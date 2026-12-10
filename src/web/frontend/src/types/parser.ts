import type { DiffEntry } from "./draft";
import type { QualityTotals, EventItem } from "./common";
import type { ReleaseSummary } from "./release";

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
  parsers: { parser_id: string; title: string; count: number; keysets: number }[];
  issues: QualityIssue[];
  by_kind: Record<string, number>;
};

export type QualityIssue = {
  kind: string;
  line: number;
  parser_id: string;
  field: string | null;
  raw: string;
};

export type Overview = {
  release: number;
  summary: {
    total: number;
    covered: number;
    model_calls: number;
    total_tokens: number;
    duration_seconds: number | null;
  };
  families: number;
  parsers: number;
  literals: number;
  atoms: number;
  composites: number;
  semantic_embeddings: number;
  quality: QualityTotals;
  family_usage: { parser_id: string; title: string; count: number; keysets: number }[];
  evidence_total: number;
  recent_releases: ReleaseSummary[];
  recent_changes: DiffEntry[];
  drafts_count: number;
  open_feedback: number;
};
