/* Held to verdict, split by latency cohort. The overall number is the server's (/api/v1/latency/decisions);
   the split reads the same audit events with the same rule (latency_panel.decision_latency), grouped by the
   cohort each gate recorded. Held to verdict is never voice latency. Nothing here is seeded. */

import { events, type AuditEvent, type Gate } from "./derive";
import type { Timeline } from "./types";

/* What each cohort means, in plain words. Only a landed Gemini text call is "gemini-text". */
export const COHORT_LABEL: Record<string, string> = {
  "gemini-text": "Gemini text, production",
  "gemini-pending": "Gemini verdict not landed yet",
  "gemini-failed": "Gemini call failed, held",
  "gemini-disabled": "Gemini off on this service",
  "local-scripted-fake": "fake model or scripted harness",
  "live-gemini": "Gemini Live",
  "real-device": "phone marks, real device",
};

export function cohortLabel(cohort: string): string {
  return COHORT_LABEL[cohort] ?? (cohort === "none" ? "no cohort recorded" : cohort);
}

export type CohortRow = { cohort: string; label: string; n: number; median_ms: number | null; p95_ms: number | null };
export type HeldSummary = { n: number; median_ms: number | null; p95_ms: number | null; cohorts: CohortRow[] };

function ts(list: AuditEvent[], kind: string): string | undefined {
  return list.find((event) => event.kind === kind && event.ts)?.ts;
}

function parse(value: string | undefined): number | null {
  if (!value) return null;
  /* Python writes microseconds; keep milliseconds so every browser parses it. */
  const ms = Date.parse(value.replace(/(\.\d{3})\d+/, "$1"));
  return Number.isNaN(ms) ? null : ms;
}

function percentile(values: number[], fraction: number): number | null {
  if (!values.length) return null;
  const ordered = [...values].sort((a, b) => a - b);
  if (ordered.length === 1) return ordered[0];
  const rank = (ordered.length - 1) * fraction;
  const low = Math.floor(rank);
  const high = Math.min(low + 1, ordered.length - 1);
  return ordered[low] * (1 - (rank - low)) + ordered[high] * (rank - low);
}

/* Same rule as the server: opened, paged, alerted and answered, then a verdict (release call, else a passed reason). */
export function heldToVerdictMs(gate: Gate): number | null {
  const list = events(gate);
  const held = ts(list, "gate.opened");
  const answer = ts(list, "reviewer.verdict") ?? ts(list, "voice.decision");
  let verdict: string | undefined;
  for (const event of list) if (event.kind === "tool.go" && event.ts) verdict = event.ts;
  if (!verdict) for (const event of list) if (event.kind === "reviewer.verdict" && event.payload?.verdict === "pass" && event.ts) verdict = event.ts;
  if (!held || !ts(list, "page.pushed") || !ts(list, "voice.alerted") || !answer || !verdict) return null;
  const start = parse(held);
  const end = parse(verdict);
  return start == null || end == null ? null : end - start;
}

function realLive(gate: Gate): boolean {
  return events(gate).some((event) => event.kind === "live.turn" && event.payload?.real === true);
}

export function heldSummary(timeline: Timeline | null, gates: Gate[]): HeldSummary {
  const groups = new Map<string, number[]>();
  for (const gate of gates) {
    const ms = heldToVerdictMs(gate);
    if (ms == null) continue;
    const cohort = realLive(gate) ? "live-gemini" : String(gate.latency?.cohort ?? "") || "none";
    groups.set(cohort, [...(groups.get(cohort) ?? []), ms]);
  }
  const cohorts = [...groups.entries()]
    .map(([cohort, values]) => ({ cohort, label: cohortLabel(cohort), n: values.length, median_ms: percentile(values, 0.5), p95_ms: percentile(values, 0.95) }))
    .sort((a, b) => b.n - a.n);
  return { n: timeline?.n ?? 0, median_ms: timeline?.median_ms ?? null, p95_ms: timeline?.p95_ms ?? null, cohorts };
}

/* "gemini-text n 4 · fake model or scripted harness n 2": what the overall number is made of. */
export function cohortMix(summary: HeldSummary): string {
  return summary.cohorts.map((row) => `${row.label} n ${row.n}`).join(" · ");
}
