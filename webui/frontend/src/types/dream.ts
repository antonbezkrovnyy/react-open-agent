export type DreamCandidate = {
  candidate_id: string;
  kind: string;
  title: string;
  entities: string[];
  reason: string;
  action: string;
  references: Record<string, unknown>;
  origin?: string;
  parser_ids?: string[];
  requirement_id?: string;
};

export type DreamApplyReport = DreamReport & {
  error?: string;
  application?: {
    ok: boolean;
    recovery: {
      observations: number;
      covered_without_model: number;
      researched: unknown[];
      failures: unknown[];
      model_calls: number;
      total_tokens: number;
    };
    feedback: {
      ok: boolean;
      inbox: number;
      extraction: {
        ok: boolean;
        items: { feedback_id: number; status: string; errors?: string[] }[];
      };
      deferred: { feedback_id: number; category: string; reason: string }[];
    };
    compaction: {
      ok: boolean;
      status?: string;
      version?: number;
      error?: string;
      compaction: {
        before: { literals: number; atoms: number; composites: number; parsers: number };
        after: { literals: number; atoms: number; composites: number; parsers: number };
      };
    };
    localization: {
      ok: boolean;
      status?: string;
      version?: number;
      error?: string;
      translated?: string[];
      english_descriptions?: number;
      research?: { ok: boolean; status: string; records: number; text_fields: number };
      model_calls: number;
      total_tokens: number;
    };
    draft_cleanup: {
      ok: boolean;
      deleted: { draft_id: string; release: number }[];
      skipped: { draft_id: string; reason: string }[];
    };
    verification: { ok: boolean; covered: number; unresolved: unknown[] };
  };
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
    model_english_descriptions?: number;
    research_translations?: number;
    proposals?: number;
    normalization_proposals?: number;
  };
  candidates: DreamCandidate[];
  proposal_ids?: string[];
  note: string;
};


