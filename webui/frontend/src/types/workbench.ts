import type { ExecuteResult } from "./draft";
import type { ComponentItem } from "./parser";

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
