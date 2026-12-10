export type FeedbackItem = {
  id: number;
  agent: "parser" | "normalization";
  target_agent: "" | "parser" | "normalization";
  category: string;
  summary: string;
  evidence: string[];
  blocking: boolean;
  status: string;
  occurrences: number;
  resolution: string | null;
  proposed_contract: string;
  details: Record<string, unknown>;
  created_at: string;
  updated_at: string;
};
