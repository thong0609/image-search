export type Step = {
  id: string;
  target_id: string;
  action: "resolve_entity" | "retrieve_images";
  search_text: string;
  entity_mention: string | null;
  conditions: string[];
  count: number | null;
  depends_on: string[];
  graph: Record<string, unknown> | null;
};
export type Plan = {
  query_type: "single" | "multi-target" | "multi-hop" | "unclear";
  needs_clarification: boolean;
  clarification_question: string | null;
  steps: Step[];
};
export type ImageResult = {
  image_id: string;
  image_url: string;
  score: number;
  match?: "strong" | "related";
  caption: string;
  entity_names: string[];
};
export type Group = {
  target_id: string;
  search_text: string;
  status: string;
  results: ImageResult[];
  entity_scope: string[] | null;
  verification_status?: string;
};
export type PaperFallback = {
  mode: string;
  graph_scopes?: number;
  place_scopes?: number;
  locations?: string[];
  error_type?: string;
};
export type RunResult = {
  text: string;
  mode: "planner" | "search";
  method: string;
  planner: {
    status: string;
    plan: Plan | null;
    error_code: string | null;
    /** heuristic: luật cục bộ lập kế hoạch; paper_fallback: tìm cả câu, xếp lại theo graph. */
    route?: string;
    reason?: string;
    version?: string | null;
  };
  execution: {
    status: string;
    question?: string;
    message?: string;
    groups: Group[];
    trace: unknown[];
    paper_fallback?: PaperFallback;
  } | null;
  /** planner, startup, embedding, retrieval, total và các mốc chi tiết khác (ms). */
  timing_ms: Record<string, number>;
};
