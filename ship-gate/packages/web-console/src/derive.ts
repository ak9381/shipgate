/* Pure functions that turn a public gate snapshot into what the board shows.
   Everything reads optional fields defensively: the backend adds fields over time. */

export type Finding = { rule_id: string; severity: string; summary: string; detail?: string };

export type AuditEvent = {
  kind: string;
  hash: string;
  prev_hash?: string;
  ts?: string;
  payload?: Record<string, unknown>;
};

export type ReviewerSnapshot = { verdict?: string; label?: string; question?: string; transcript?: string };

export type Gate = {
  id: string;
  kind?: string;
  repo: string;
  ref?: string;
  package?: string;
  status: string;
  decision?: string;
  artefact_sha256: string;
  recomputed_sha256?: string;
  findings?: Finding[];
  provider_label?: string;
  live_gemini?: boolean;
  fail_closed?: boolean;
  created_at?: string;
  session_id?: string;
  session?: { id?: string; state?: string; prompt?: string } | null;
  latency?: Record<string, number | string | boolean | null>;
  rollout?: { percent?: number; paused?: boolean; error_rate?: number | null; baseline_error_rate?: number | null };
  chain?: { ok?: boolean; count?: number };
  audit_events?: AuditEvent[];
  checks?: { id: string; name: string; decision: string; reason: string }[];
  tier?: { tier?: string; reason?: string };
  image_digest?: string;
  attestation?: { sent?: boolean; transport?: string; principal?: string; resourceUri?: string };
  page?: { title?: string; body?: string; sent?: boolean; transport?: string };
  review_record?: {
    risk_level?: string;
    why_needed?: string;
    exact_hash?: string;
    approver_principal?: string;
    reviewer?: ReviewerSnapshot & { scores?: Record<string, number> };
  };
  /* Additive fields the backend may add. Read with optional chaining only. */
  reviewer?: ReviewerSnapshot;
  reviewer_verdict?: string;
  /* Decision signals: measured speech facts, not identity or emotion. */
  signals?: import("./Signals").GateSignals | null;
};

export type Replay = { id: string; kind: string; text: string; intent?: string; accepted?: boolean; at?: string };

export type Flap = "HELD" | "BOUND" | "REFUSED";
export type Tone = "held" | "bound" | "refused";

const REFUSED_STATUS = new Set(["rejected", "blocked", "rolled_back"]);
const BOUND_STATUS = new Set(["rolling_out", "clear", "allow_once_granted", "allowed_once"]);
const REFUSAL_EVENTS = new Set(["tool.rejected", "tool.refused"]);

function events(gate: Gate | null | undefined): AuditEvent[] {
  return Array.isArray(gate?.audit_events) ? gate.audit_events : [];
}

function payload(event: AuditEvent): Record<string, unknown> {
  return event.payload && typeof event.payload === "object" ? event.payload : {};
}

function isAcceptedGo(event: AuditEvent): boolean {
  const body = payload(event);
  return event.kind === "voice.decision" && body.accepted === true && ["go", "allow", "allow_once"].includes(String(body.intent));
}

export function goBound(gate: Gate): boolean {
  return events(gate).some(isAcceptedGo);
}

export function lastRefusal(gate: Gate): AuditEvent | undefined {
  return [...events(gate)].reverse().find((event) => REFUSAL_EVENTS.has(event.kind));
}

export function shipped(gate: Gate): boolean {
  return events(gate).some((event) => event.kind === "tool.go");
}

export function flapFor(gate: Gate): { word: Flap; tone: Tone } {
  if (REFUSED_STATUS.has(gate.status) || (lastRefusal(gate) && !shipped(gate))) return { word: "REFUSED", tone: "refused" };
  if (BOUND_STATUS.has(gate.status) || (goBound(gate) && gate.status !== "stopped" && gate.status !== "paused")) {
    return { word: "BOUND", tone: "bound" };
  }
  return { word: "HELD", tone: "held" };
}

export function digestsDiffer(gate: Gate): boolean {
  return Boolean(gate.recomputed_sha256) && gate.recomputed_sha256 !== gate.artefact_sha256;
}

/* One sentence per state. Never a rule id, never a raw HTTP code. */
export function stateLine(gate: Gate): string {
  const flap = flapFor(gate);
  const refusal = lastRefusal(gate);
  if (flap.tone === "refused") {
    const reason = String(refusal ? payload(refusal).reason ?? "" : "");
    if (reason.includes("hash") || digestsDiffer(gate)) return "Build changed after your yes.";
    if (gate.status === "rolled_back") return "Rolled back.";
    return "Kept out.";
  }
  if (gate.status === "stopped") return "Stopped. Phone asked why.";
  if (gate.status === "paused") return "Paused. Phone asked why.";
  if (gate.status === "rolling_out") return `Rolling out at ${gate.rollout?.percent ?? 0}%.`;
  if (flap.tone === "bound") return `Yes bound to ${gate.artefact_sha256.slice(0, 8)}.`;
  if (digestsDiffer(gate)) return "Build changed. Still held.";
  return "Waiting on the phone.";
}

export function refusalCode(gate: Gate): string | null {
  const refusal = lastRefusal(gate);
  if (!refusal) return null;
  return refusal.kind === "tool.rejected" || refusal.kind === "tool.refused" ? "409" : null;
}

/* Up to three short chips from findings. The detail field names the check. */
const CHIP_BY_DETAIL: Record<string, string> = {
  "maintainer change": "New publisher",
  "install scripts": "Install script",
  "published age": "Brand new",
};
const CHIP_BY_RULE: Record<string, string> = {
  "install-hook": "Install script",
  "suspicious-script": "Odd script",
  "age-under-72h": "Brand new",
  "binding-gyp": "Native build",
  "path-traversal": "Path escape",
  "tarball-symlink": "Symlink",
  "campaign-memory": "Seen before",
  "resolution-failed": "Did not resolve",
};

function lookalike(summary: string): string | null {
  const match = /from ([@\w./-]+)\s*$/.exec(summary) ?? /to ([@\w./-]+)\s*$/.exec(summary);
  return match ? `Looks like ${match[1]}` : null;
}

export function findingChip(finding: Finding): string | null {
  const detail = (finding.detail ?? "").toLowerCase();
  if (detail === "typosquat" || finding.rule_id === "typosquat") return lookalike(finding.summary) ?? "Lookalike name";
  return CHIP_BY_DETAIL[detail] ?? CHIP_BY_RULE[finding.rule_id] ?? null;
}

export function findingChips(gate: Gate, limit = 3): string[] {
  const order = ["Looks like", "New publisher", "Install script"];
  const chips = Array.from(new Set((gate.findings ?? []).map(findingChip).filter((chip): chip is string => Boolean(chip))));
  chips.sort((a, b) => rank(a) - rank(b));
  return chips.slice(0, limit);
  function rank(chip: string): number {
    const index = order.findIndex((prefix) => chip.startsWith(prefix));
    return index === -1 ? order.length : index;
  }
}

/* Route strip: six steps from audit events. */
export const STEPS = ["Voice", "Checklist", "Held", "Reviewer", "Go bound", "Ship"] as const;
export type StepState = "passed" | "current" | "refused" | "todo";

function lastReviewerVerdict(gate: Gate): string | undefined {
  const event = [...events(gate)].reverse().find((item) => item.kind === "reviewer.verdict");
  if (event) return String(payload(event).verdict ?? "");
  return gate.reviewer?.verdict ?? gate.reviewer_verdict ?? gate.review_record?.reviewer?.verdict;
}

export function routeFor(gate: Gate): StepState[] {
  const kinds = new Set(events(gate).map((event) => event.kind));
  const verdict = lastReviewerVerdict(gate);
  const passed = [
    kinds.has("gate.opened") || events(gate).length > 0,
    kinds.has("scan.completed") || kinds.has("verdict.ready"),
    kinds.has("voice.alerted") || kinds.has("page.pushed"),
    verdict === "pass",
    goBound(gate),
    shipped(gate),
  ];
  const refused = [
    false,
    gate.status === "blocked" && !kinds.has("voice.alerted"),
    false,
    verdict === "escalate" || kinds.has("reviewer.silence"),
    false,
    Boolean(lastRefusal(gate)) && !shipped(gate),
  ];
  const states: StepState[] = [];
  let stopped = false;
  let currentSet = false;
  for (let index = 0; index < STEPS.length; index += 1) {
    if (stopped) {
      states.push("todo");
    } else if (refused[index]) {
      states.push("refused");
      stopped = true;
    } else if (passed[index]) {
      states.push("passed");
    } else if (!currentSet) {
      states.push("current");
      currentSet = true;
    } else {
      states.push("todo");
    }
  }
  return states;
}

/* Conversation: phone, you, reviewer, gate. Built from the audit chain in order. */
export type Line = { id: string; who: "Phone" | "You" | "Reviewer" | "Gate" | "Desk"; text: string; tag?: string; tone?: Tone | "neutral" };

export function conversation(gate: Gate, replays: Replay[]): Line[] {
  const lines: Line[] = [];
  const chips = findingChips(gate).map((chip) => chip.toLowerCase());
  let sawDecision = false;
  let sawReviewer = false;
  for (const event of events(gate)) {
    const body = payload(event);
    const id = event.hash;
    switch (event.kind) {
      case "voice.alerted":
        lines.push({
          id,
          who: "Phone",
          text: chips.length ? `Held: ${chips.join(", ")}. Why do you need it?` : "Held. Why do you need it?",
          tag: "asked",
          tone: "neutral",
        });
        break;
      case "voice.decision": {
        sawDecision = true;
        const accepted = body.accepted === true;
        const intent = String(body.intent ?? "");
        lines.push({ id, who: "You", text: intent || "decision", tag: accepted ? "bound" : "refused", tone: accepted ? "bound" : "refused" });
        if (!accepted && String(body.reason ?? "").includes("reviewer")) {
          lines.push({ id: `${id}-r`, who: "Gate", text: "Reason first, then the go.", tone: "neutral" });
        }
        break;
      }
      case "reviewer.verdict": {
        sawReviewer = true;
        const verdict = String(body.verdict ?? "");
        const transcript = String(body.transcript ?? "").trim();
        if (transcript) lines.push({ id: `${id}-you`, who: "You", text: transcript, tone: "neutral" });
        if (verdict === "pass") lines.push({ id, who: "Reviewer", text: "Reason matches the change.", tag: "passed", tone: "bound" });
        else if (verdict === "escalate") lines.push({ id, who: "Reviewer", text: "Sent to a second approver.", tag: "refused", tone: "refused" });
        else lines.push({ id, who: "Reviewer", text: String(body.question ?? "Say what this change does."), tag: "refused", tone: "refused" });
        break;
      }
      case "voice.why":
        lines.push({ id, who: "You", text: String(body.text ?? ""), tag: "why", tone: "neutral" });
        break;
      case "voice.silence":
        lines.push({ id, who: "Phone", text: "Silence. Kept blocked.", tag: "silence", tone: "held" });
        break;
      case "fixture.bitflip":
        lines.push({ id, who: "Desk", text: "One bit flipped in the build.", tag: "demo", tone: "held" });
        break;
      case "tool.rejected":
      case "tool.refused":
        lines.push({
          id,
          who: "Gate",
          text: String(body.reason ?? "").includes("hash") ? "Build changed after your yes. Refused." : "Refused.",
          tag: "409",
          tone: "refused",
        });
        break;
      case "tool.go":
        lines.push({ id, who: "Gate", text: "Digest matched. Rollout started.", tag: "passed", tone: "bound" });
        break;
      case "console.stop":
        lines.push({ id, who: "Desk", text: "Stopped. Phone asked why.", tag: "stop", tone: "held" });
        break;
      case "console.pause":
        lines.push({ id, who: "Desk", text: "Paused. Phone asked why.", tag: "pause", tone: "held" });
        break;
      default:
        break;
    }
  }
  if (!sawDecision) {
    for (const replay of replays) {
      if (replay.kind === "why") continue;
      lines.push({
        id: replay.id,
        who: "You",
        text: replay.text || replay.intent || "decision",
        tag: replay.accepted ? "bound" : "refused",
        tone: replay.accepted ? "bound" : "refused",
      });
    }
  }
  const fallback = gate.reviewer ?? (gate.reviewer_verdict ? { verdict: gate.reviewer_verdict } : undefined);
  if (!sawReviewer && fallback?.verdict) {
    const pass = fallback.verdict === "pass";
    lines.push({
      id: "reviewer-snapshot",
      who: "Reviewer",
      text: pass ? "Reason matches the change." : fallback.question || "Say what this change does.",
      tag: pass ? "passed" : "refused",
      tone: pass ? "bound" : "refused",
    });
  }
  return lines;
}

export function needsReplays(gate: Gate | null): boolean {
  return Boolean(gate) && !events(gate).some((event) => event.kind === "voice.decision");
}

/* Audit lines in past tense. */
const PAST: Record<string, string> = {
  "gate.opened": "Gate opened",
  "scan.completed": "Checks ran",
  "evidence.ready": "Evidence fenced",
  "verdict.ready": "Verdict drafted",
  "tier.recorded": "Tier recorded",
  "voice.alerted": "Phone alerted",
  "page.pushed": "Page logged",
  "review.record": "Record written",
  "fixture.bitflip": "Bit flipped",
  "tool.rejected": "Release refused",
  "tool.refused": "Release refused",
  "tool.go": "Rollout started",
  "tool.widen": "Rollout widened",
  "console.stop": "Stopped at desk",
  "console.pause": "Paused at desk",
  "voice.why": "Why recorded",
  "voice.silence": "Silence logged",
  "reviewer.silence": "Block kept",
  "rollout.health": "Health read",
  "allow_once.consumed": "Grant used",
  "shield.refused": "Shield refused",
  "verdict.reviewed": "Verdict reviewed",
};

export function auditLabel(event: AuditEvent): { text: string; tone: Tone | "neutral" } {
  const body = payload(event);
  if (event.kind === "voice.decision") return body.accepted === true ? { text: "Yes bound", tone: "bound" } : { text: "Go refused", tone: "refused" };
  if (event.kind === "reviewer.verdict") {
    return body.verdict === "pass" ? { text: "Reviewer passed", tone: "bound" } : { text: "Reviewer asked again", tone: "refused" };
  }
  const tone: Tone | "neutral" = REFUSAL_EVENTS.has(event.kind) || event.kind === "fixture.bitflip" ? "refused" : event.kind === "tool.go" ? "bound" : "neutral";
  return { text: PAST[event.kind] ?? event.kind, tone };
}

export function recentEvents(gate: Gate | null, limit = 6): AuditEvent[] {
  return [...events(gate)].reverse().slice(0, limit);
}

export function clock(iso?: string): string {
  if (!iso) return "--:--";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "--:--";
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}
