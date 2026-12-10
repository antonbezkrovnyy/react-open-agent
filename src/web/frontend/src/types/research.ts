import type { FieldSpec } from "./parser";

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
