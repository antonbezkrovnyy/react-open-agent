export type ReleaseSummary = {
  version: number;
  created_at: string;
  active: boolean;
  parsers: number;
  literals: number;
  atoms: number;
  composites: number;
};
