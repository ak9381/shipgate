/* Shapes of the side APIs the console reads. Optional everywhere: the backend adds fields over time. */

export type SourceLatency = { source: string; n: number; median_ms: number | null; p95_ms: number | null; label?: string; measured_by?: string };
export type Timeline = {
  n: number;
  median_ms: number | null;
  p95_ms: number | null;
  note?: string;
  sources?: Record<string, SourceLatency>;
  main?: SourceLatency | null;
  live_turns?: { source?: string; n: number; median_ms: number | null; p95_ms: number | null; note?: string };
};
export type PerDecision = { usd: number | null; n: number; reason?: string | null; source?: string; read_on?: string; breakdown?: Record<string, number> };
export type Meter = { usd_per_decision: number | null; usd_per_month: number | null; pushes?: number; note?: string; per_decision?: PerDecision };
export type SinkStatus = { sink?: string; label?: string; integrated?: boolean; insert_ids?: string[]; last_error?: string | null; log_name?: string | null; events?: number; written?: number; failed?: number; note?: string };
export type Verify = { result?: "ok" | "broken"; broken_at?: number | null; chain_count?: number; gate_events?: number; note?: string; sink?: SinkStatus };
export type Economics = {
  assumptions?: { name: string; value: number; label: string }[];
  formula?: string[];
  result?: { monthly_total_usd?: number; per_dev_usd?: number; monthly_total_2027_usd?: number; per_dev_2027_usd?: number };
  note?: string;
};
export type AuditExport = { insertId?: string; sink?: SinkStatus };
export type ReleaseLine = {
  line: string;
  name: string;
  change_kind: string;
  incident_class: string;
  data: string;
  replay: boolean;
  title?: string;
  package?: string;
  caption?: string;
};
