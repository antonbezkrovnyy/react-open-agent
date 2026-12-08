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

export type EventItem = {
  line: number;
  raw: string;
  parser_id: string;
  title: string;
  status: "positive" | "negative";
};

export type ConnectionInfo = {
  current: string;
  databases: string[];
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
