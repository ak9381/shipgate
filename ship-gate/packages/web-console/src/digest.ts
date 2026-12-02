/* The receipt facts: what the yes was bound to and what the release call hashed. Pure. */

import { digestsDiffer, goBound, lastRefusal, type Gate } from "./derive";

export function hexGroups(hex: string, groups = 3): string[] {
  return (
    hex
      .replace(/^sha256:/, "")
      .slice(0, groups * 4)
      .match(/.{1,4}/g) ?? []
  );
}

export function short(hex: string | undefined): string {
  return String(hex ?? "").replace(/^sha256:/, "").slice(0, 8);
}

export type Compare = "wait" | "eq" | "ne";

/* What the gate says about the two digests. "now" is the release call's hash, else the announced one. */
export function receiptOf(gate: Gate): { said: string; now: string; compare: Compare; refusedAtGo: boolean } {
  const bound = goBound(gate);
  const refusal = lastRefusal(gate);
  const payload = (refusal?.payload ?? {}) as Record<string, unknown>;
  const said = String(payload.bound ?? (bound ? gate.artefact_sha256 : "") ?? "");
  const recomputed = String(gate.recomputed_sha256 || payload.recomputed || "");
  const differ = digestsDiffer(gate);
  const released = (gate.audit_events ?? []).some((event) => event.kind === "tool.go");
  const compare: Compare = differ && (bound || refusal) ? "ne" : released ? "eq" : "wait";
  return {
    said: bound || refusal ? said || gate.artefact_sha256 : "",
    now: released || refusal ? recomputed || gate.artefact_sha256 : "",
    compare,
    refusedAtGo: Boolean(refusal) && !bound,
  };
}
