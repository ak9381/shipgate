/* The call object's three-step rail: Why, Review, Go. Folded from the six route steps in derive.ts. */

import { isAuto, routeFor, type AuditEvent, type Gate } from "./derive";

export type RailState = "passed" | "current" | "refused" | "todo";

function events(gate: Gate): AuditEvent[] {
  return Array.isArray(gate.audit_events) ? gate.audit_events : [];
}

function reasonGiven(gate: Gate): boolean {
  return events(gate).some((event) => event.kind === "reviewer.verdict" || event.kind === "voice.why") || Boolean(gate.reviewer?.verdict ?? gate.reviewer_verdict);
}

/* A sandbox report that blocks the gate ends the route before any reason. */
export function sandboxBlocked(gate: Gate): boolean {
  const box = gate.sandbox as (Gate["sandbox"] & { route?: string }) | undefined;
  return Boolean(box?.state) && (box?.route === "block" || box?.state === "timed_out");
}

export function rail(gate: Gate): { labels: string[]; states: RailState[] } {
  if (isAuto(gate)) {
    const rolled = gate.status === "rolled_back";
    return { labels: ["Shape check", "Canary ring", "Widen"], states: ["passed", rolled ? "refused" : "passed", rolled ? "todo" : "current"] };
  }
  const r = routeFor(gate);
  const why: RailState = r.slice(0, 3).includes("refused") || sandboxBlocked(gate) ? "refused" : reasonGiven(gate) || r[3] === "passed" ? "passed" : "current";
  const review: RailState = why === "refused" ? "todo" : r[3] === "passed" ? "passed" : r[3] === "refused" ? "refused" : why === "passed" ? "current" : "todo";
  const go: RailState = r[5] === "refused" ? "refused" : r[5] === "passed" || r[4] === "passed" ? "passed" : review === "passed" ? "current" : "todo";
  return { labels: ["Why", "Review", "Go"], states: [why, review, go] };
}
