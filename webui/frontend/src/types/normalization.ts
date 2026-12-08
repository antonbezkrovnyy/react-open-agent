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
