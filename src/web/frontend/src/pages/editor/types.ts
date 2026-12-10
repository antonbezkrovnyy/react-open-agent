import type { Applicability, ComponentItem, FieldSpec, Layer, ParserItem } from "../../types";

export type EvidenceEditor = { raw: string; expected: Record<string, unknown> };
export type ParserDetail = ParserItem & { components: ComponentItem[] };

export type StoredComponent = {
  name: string;
  description: string;
  negative_examples: string[];
  values?: string[] | null;
  pattern?: string | null;
  syntax?: string | null;
  dependencies?: Record<string, string>;
  positive_examples?: string[];
};

export type DraftDetail = {
  draft_id: string;
  snapshot: {
    parsers: ParserItem[];
    family_descriptions: Record<string, string>;
    literals: StoredComponent[];
    atoms: StoredComponent[];
    composites: StoredComponent[];
  };
};

export type WorkRecovery = {
  version: 1;
  id: string;
  family: string;
  description: string;
  familyDescription: string;
  components: ComponentItem[];
  existingNames: string[];
  layers: Layer[];
  applicability: Applicability[];
  fields: FieldSpec[];
  evidence: EvidenceEditor[];
  negative: string[];
  rootComposite: string;
  rootDraftPattern: string;
  detailsUnlocked: boolean;
  selectedName: string | null;
  testRaw: string;
  inputCodec: string;
  inputPath: string;
  formatTouched: boolean;
  pathTouched: boolean;
  draftId: string | null;
  savedWorkKey: string;
};
