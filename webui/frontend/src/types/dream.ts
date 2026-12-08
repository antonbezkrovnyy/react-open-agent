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
