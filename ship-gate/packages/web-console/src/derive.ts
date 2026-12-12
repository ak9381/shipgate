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

export type ReviewerSnapshot = { verdict?: string; label?: string; question?: string; transcript?: string; voice_check?: import("./voicecheck").VoiceCheck };

export type Gate = {
  id: string;
  kind?: string;
  repo: string;
  /* The verified team that signed the CI call; "trial-..." for a 24 h trial. */
  team?: string;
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
  /* True while the Gemini investigator runs after the gate opened. Ship refuses until it lands. */
  verdict_pending?: boolean;
  created_at?: string;
  session_id?: string;
  session?: { id?: string; state?: string; prompt?: string; prompt_short?: string; silence_remaining_s?: number | null; silence_pending?: boolean; alert_reason?: string | null } | null;
  latency?: Record<string, number | string | boolean | null>;
  rollout?: { percent?: number; paused?: boolean; error_rate?: number | null; baseline_error_rate?: number | null };
  chain?: { ok?: boolean; count?: number };
  audit_events?: AuditEvent[];
  /* The deps check carries one item per dependency finding, grouped by kind (preinstall.advisory_items). */
  checks?: { id: string; name: string; decision: string; reason: string; items?: { kind?: string; package?: string; id?: string; text?: string }[] }[];
  /* An install after npm ran: only the snapshot and the lockfile hash are public. */
  installed?: { snapshot?: Record<string, string>; lockfile_sha256?: string; alert?: { id?: string }[] };
  /* Where an install came from (the registry proxy, the install guard) and which laptop asked. */
  source?: string;
  laptop?: string;
  /* The investigator tools run for the verdict on an install hold (install_tools.TOOL_NAMES). */
  tool_calls?: string[];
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
  /* What kind of change and the class of incident it is built to catch. */
  change_kind?: string;
  incident_class?: string;
  headline?: string;
  package_source?: { kind?: string; label?: string; chip?: string; read_at?: string; package?: string };
  live?: { succeeded?: boolean; turns?: number; usage?: Record<string, number>; turn_latency_ms?: number[] };
  live_provider_label?: string;
  /* Sandbox integration run: checklist rows and live feed. Empty object when none was asked for. */
  sandbox?: import("./Sandbox").SandboxView;
};

export type Replay = { id: string; kind: string; text: string; intent?: string; accepted?: boolean; at?: string };

export type Flap = "HELD" | "BOUND" | "REFUSED" | "CANARY" | "SHIPPED";
export type Tone = "held" | "bound" | "refused" | "plain";

const REFUSED_STATUS = new Set(["rejected", "blocked", "rolled_back"]);
const BOUND_STATUS = new Set(["rolling_out", "clear", "allow_once_granted", "allowed_once"]);
const REFUSAL_EVENTS = new Set(["tool.rejected", "tool.refused"]);

export function events(gate: Gate | null | undefined): AuditEvent[] {
  return Array.isArray(gate?.audit_events) ? gate.audit_events : [];
}

export function payload(event: AuditEvent): Record<string, unknown> {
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

/* A config push that passed the shape check and went to the canary ring with no phone page. */
export function isAuto(gate: Gate | null | undefined): boolean {
  if (!gate) return false;
  return events(gate).some((event) => event.kind === "change.auto_allowed") || (!gate.session_id && gate.provider_label === "automatic");
}

export function flapFor(gate: Gate): { word: Flap; tone: Tone } {
  if (isAuto(gate) && gate.status === "rolling_out") return { word: "CANARY", tone: "bound" };
  if (REFUSED_STATUS.has(gate.status) || (lastRefusal(gate) && !shipped(gate))) return { word: "REFUSED", tone: "refused" };
  if (BOUND_STATUS.has(gate.status) || (goBound(gate) && gate.status !== "stopped" && gate.status !== "paused")) {
    return { word: "BOUND", tone: "bound" };
  }
  return { word: "HELD", tone: "held" };
}

export function digestsDiffer(gate: Gate): boolean {
  return Boolean(gate.recomputed_sha256) && gate.recomputed_sha256 !== gate.artefact_sha256;
}

/* The last spoken decision the check refused, if nothing was accepted after it. */
function lastRefusedDecision(gate: Gate): AuditEvent | undefined {
  const last = [...events(gate)].reverse().find((event) => event.kind === "voice.decision");
  return last && payload(last).accepted !== true ? last : undefined;
}

/* A person said block (install gates). That is a decision, not a check. */
export function personBlocked(gate: Gate): boolean {
  return events(gate).some((event) => event.kind === "voice.decision" && payload(event).accepted === true && String(payload(event).intent).startsWith("block"));
}

/* What blocked a gate before any person could answer. Blocked means nothing can talk it through. */
export function blockedLine(gate: Gate): string {
  if (gate.change_kind === "config") return "Shape check failed. Not sent.";
  if (gate.change_kind === "content") return "Field check failed. Not sent.";
  return "Blocked by a check. Not sent.";
}

/* One sentence per state. Never a rule id, never a raw HTTP code. */
export function stateLine(gate: Gate): string {
  const flap = flapFor(gate);
  const refusal = lastRefusal(gate);
  if (flap.word === "CANARY") return `Canary ${gate.rollout?.percent ?? 10}%. No phone page.`;
  if (flap.tone === "refused") {
    const reason = String(refusal ? payload(refusal).reason ?? "" : "");
    if (reason.includes("hash") || digestsDiffer(gate)) return "Build changed after your yes.";
    if (gate.status === "rolled_back") return "Rolled back.";
    if (gate.status === "blocked" && !refusal) return personBlocked(gate) ? "Blocked by the approver." : blockedLine(gate);
    return "Kept out.";
  }
  if (gate.status === "stopped") return "Stopped. Approver asked why.";
  if (gate.status === "paused") return "Paused. Approver asked why.";
  if (gate.status === "rolling_out") return `Rolling out at ${gate.rollout?.percent ?? 0}%.`;
  if (flap.tone === "bound") return `Yes bound to ${gate.artefact_sha256.replace(/^sha256:/, "").slice(0, 8)}.`;
  if (digestsDiffer(gate)) return "Build changed. Still held.";
  const verdict = lastReviewerVerdict(gate);
  const refusedGo = lastRefusedDecision(gate);
  if (verdict === "pass") return "Reason passed. Say go.";
  if (refusedGo && verdict !== "pass") return "Bare go refused. Give a reason.";
  if (verdict === "escalate") return "Escalated. Second approver needed.";
  if (verdict) return "Reason not enough. Asked again.";
  if (events(gate).some((event) => event.kind === "voice.alerted" || event.kind === "page.pushed")) return "Waiting on the phone.";
  return "Checks ran. Paging the phone.";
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
export const AUTO_STEPS = ["Checklist", "Shape check", "Canary ring", "Widen needs a voice"] as const;
export type StepState = "passed" | "current" | "refused" | "todo";

export function routeSteps(gate: Gate): { steps: readonly string[]; states: StepState[] } {
  if (isAuto(gate)) {
    const rolled = gate.status === "rolled_back";
    return { steps: AUTO_STEPS, states: ["passed", "passed", rolled ? "refused" : "passed", rolled ? "todo" : "current"] };
  }
  return { steps: STEPS, states: routeFor(gate) };
}

export function lastReviewerVerdict(gate: Gate): string | undefined {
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
    /* Blocked by an automatic check: nothing can talk it through, so the route stops at the checklist. */
    gate.status === "blocked" && !lastRefusal(gate) && !personBlocked(gate),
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

/* Conversation. Every line names who acted, so it is plain that the model cannot approve:
   Gemini (or the phone's browser voice) asks and relays; the reviewer scores a reason;
   only the Ship Gate check binds or refuses. Built from the audit chain in order. */
export type Actor = "Gemini" | "Phone voice" | "You" | "Reviewer" | "Ship Gate check" | "Desk";
export type Line = { id: string; who: Actor; whoNote?: string; act: string; text?: string; tag?: string; tone?: Tone | "neutral" };

export function liveRan(gate: Gate | null | undefined): boolean {
  return gate?.live?.succeeded === true;
}

function liveFailed(gate: Gate): boolean {
  return !liveRan(gate) && events(gate).some((event) => event.kind === "live.error" || event.kind === "live.refused");
}

/* "Gemini" only for a real Gemini reviewer label; failed or not-called Gemini reviewers say so. */
export function reviewerNote(label: unknown): string {
  const text = String(label ?? "").toLowerCase();
  if (!text) return "fake";
  if (/fail/.test(text)) return "Gemini failed";
  if (/not called/.test(text)) return "Gemini not called";
  if (text.startsWith("gemini") && !/not gemini/.test(text)) return "Gemini";
  return "fake";
}

/* One plain sentence for why it is held. Never a rule id. */
export function plainWhy(gate: Gate): string {
  const text = String(gate.headline || gate.tier?.reason || "").trim();
  if (!text) return "";
  const sentence = text.charAt(0).toUpperCase() + text.slice(1);
  return /[.!?]$/.test(sentence) ? sentence : `${sentence}.`;
}

/* A caption as a sentence: capital first letter, end stop. Rule ids are dropped (Details keeps them). */
export function sentence(text: unknown): string {
  const clean = String(text ?? "")
    .replace(/\s*\(?\b(?:preinstall|rule)-[\w-]+\)?,?/gi, "")
    .replace(/\s+/g, " ")
    .replace(/\s*\b[A-Za-z]+:\s*\.?$/, "")
    .trim();
  if (!clean) return "";
  const first = clean.charAt(0).toUpperCase() + clean.slice(1);
  return /[.!?”"]$/.test(first) ? first : `${first}.`;
}

function short(hex: unknown): string {
  return String(hex ?? "").replace(/^sha256:/, "").slice(0, 8);
}

function checkRefusal(reason: string): string {
  if (/hash|digest|changed/i.test(reason)) return "refused: build changed after your yes";
  if (/reviewer has not passed/i.test(reason)) return "refused: reviewer has not passed";
  const plain = sentence(reason).replace(/\.$/, "");
  return plain ? `refused: ${plain.charAt(0).toLowerCase()}${plain.slice(1)}` : "refused";
}

export function conversation(gate: Gate, replays: Replay[]): Line[] {
  const lines: Line[] = [];
  const voice: Actor = liveRan(gate) ? "Gemini" : "Phone voice";
  const voiceNote = liveRan(gate) ? undefined : "browser speech";
  const why = plainWhy(gate) || sentence(findingChips(gate).join(", "));
  let sawDecision = false;
  let sawReviewer = false;
  for (const event of events(gate)) {
    const body = payload(event);
    const id = event.hash;
    switch (event.kind) {
      case "change.auto_allowed":
        lines.push({ id, who: "Ship Gate check", act: "allowed to the canary ring", text: sentence(body.reason) || undefined, tag: "auto", tone: "bound" });
        lines.push({ id: `${id}-n`, who: "Ship Gate check", act: "no phone page, no model asked", tone: "neutral" });
        break;
      case "voice.alerted":
        lines.push({
          id,
          who: voice,
          whoNote: voiceNote,
          act: body.reason === "health_spike" ? "alerts: errors jumped" : "asks why",
          text: body.reason === "health_spike" ? undefined : why || undefined,
          tone: "neutral",
        });
        break;
      case "live.opened":
        lines.push({ id, who: "Gemini", act: "joined the call", text: String(body.model ?? "") || undefined, tone: "neutral" });
        break;
      case "live.error":
      case "live.refused":
        lines.push({ id, who: "Ship Gate check", act: "held: Gemini Live failed", tone: "held" });
        break;
      case "live.tool": {
        const tool = String(body.tool ?? "");
        const act: Record<string, string> = {
          get_hold_reasons: "read the findings",
          submit_reason: "passed your reason to the reviewer",
          say_go: "relayed your go. It cannot approve",
          hold: "relayed your hold",
          stop: "relayed your stop",
          widen: "relayed your widen. The gate checks every target",
          rollback: "relayed your roll back",
        };
        lines.push({ id, who: "Gemini", act: act[tool] ?? `called ${tool}`, tone: "neutral" });
        break;
      }
      case "voice.decision": {
        sawDecision = true;
        const accepted = body.accepted === true;
        const intent = String(body.intent ?? "decision");
        lines.push({ id: `${id}-you`, who: "You", act: `“${intent}”`, tone: "neutral" });
        if (accepted && ["go", "allow", "allow_once"].includes(intent)) {
          lines.push({ id, who: "Ship Gate check", act: `bound your ${intent} to ${short(body.artefact_sha256 ?? gate.artefact_sha256)}`, tag: "bound", tone: "bound" });
        } else if (accepted) {
          lines.push({ id, who: "Ship Gate check", act: `recorded ${intent}`, tone: "held" });
        } else {
          lines.push({ id, who: "Ship Gate check", act: checkRefusal(String(body.reason ?? "")), tag: "refused", tone: "refused" });
        }
        break;
      }
      case "reviewer.verdict": {
        sawReviewer = true;
        const verdict = String(body.verdict ?? "");
        const transcript = String(body.transcript ?? "").trim();
        const note = reviewerNote(body.label);
        if (transcript) lines.push({ id: `${id}-you`, who: "You", act: "gave a reason", text: sentence(transcript), tone: "neutral" });
        if (verdict === "pass") lines.push({ id, who: "Reviewer", whoNote: note, act: "passed", text: "Reason matches the change.", tag: "passed", tone: "bound" });
        else if (verdict === "escalate") lines.push({ id, who: "Reviewer", whoNote: note, act: "escalated to a second approver", tag: "held", tone: "held" });
        else lines.push({ id, who: "Reviewer", whoNote: note, act: "asks again", text: sentence(body.question ?? "Say what this change does."), tag: "held", tone: "held" });
        break;
      }
      case "voice.why":
        lines.push({ id, who: "You", act: "said why", text: sentence(body.text) || undefined, tone: "neutral" });
        break;
      case "voice.silence":
      case "reviewer.silence":
        lines.push({ id, who: "Ship Gate check", act: "kept it blocked: silence", tone: "held" });
        break;
      case "fixture.bitflip":
        lines.push({ id, who: "Desk", act: "flipped one bit, as a test", tag: "test", tone: "held" });
        break;
      case "voice.typed": {
        /* The answer before this marker was typed, not spoken. Label it so no screen shows it as voice. */
        for (let index = lines.length - 1; index >= 0; index--) {
          if (lines[index].who !== "You") continue;
          if (lines[index].whoNote !== "typed") lines[index] = { ...lines[index], whoNote: "typed" };
          break;
        }
        break;
      }
      case "tool.rejected":
      case "tool.refused": {
        const reason = String(body.reason ?? "");
        const changed = /hash|digest|changed/i.test(reason);
        lines.push({
          id,
          who: "Ship Gate check",
          act: checkRefusal(reason),
          text: changed && body.bound && body.recomputed ? `said ${short(body.bound)} · now ${short(body.recomputed)}` : undefined,
          tag: "409",
          tone: "refused",
        });
        break;
      }
      case "tool.go":
        lines.push({ id, who: "Ship Gate check", act: "digest matched. Rollout started", tag: "passed", tone: "bound" });
        break;
      case "console.stop":
        lines.push({ id, who: "Desk", act: "stopped it. Phone asks why", tone: "held" });
        break;
      case "console.pause":
        lines.push({ id, who: "Desk", act: "paused it. Phone asks why", tone: "held" });
        break;
      default:
        break;
    }
  }
  if (liveFailed(gate) && !lines.some((line) => line.act.startsWith("held: Gemini"))) {
    lines.push({ id: "live-failed", who: "Ship Gate check", act: "held: Gemini Live failed", tone: "held" });
  }
  if (!sawDecision) {
    for (const replay of replays) {
      if (replay.kind === "why") continue;
      lines.push({
        id: replay.id,
        who: "You",
        act: `“${replay.intent || "decision"}”`,
        text: sentence(replay.text) || undefined,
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
      whoNote: reviewerNote(fallback.label),
      act: pass ? "passed" : "asks again",
      text: pass ? "Reason matches the change." : sentence(fallback.question || "Say what this change does."),
      tag: pass ? "passed" : "held",
      tone: pass ? "bound" : "held",
    });
  }
  return lines;
}

/* The label bar. Derived from data only. REAL RUN needs live data and Gemini Live on this gate. */
export type RunMode = "REAL RUN" | "TEST RUN" | "REPLAY" | "REPLICA" | "NO GATE";
export type HealthLike = { provider_label?: string; live_gemini?: boolean; live_model?: string; llm?: string; reviewer_label?: string } | null;

/* One provider truth line. A failure wins over any configured label, so the screen never shows
   "gemini-failed" next to "gemini-reviewer". The reviewer is named only when it differs from the model. */
export function modelTruth(gate: Gate | null, health: HealthLike): { text: string; live: boolean } {
  if (gate && isAuto(gate)) return { text: "no model · automatic path", live: false };
  if (gate && liveRan(gate) && health?.live_gemini === true) return { text: `Gemini Live · ${health.live_model || "model unknown"}`, live: true };
  if (gate && liveFailed(gate)) return { text: "Gemini Live failed · held", live: false };
  const label = gate?.provider_label || health?.provider_label || "fake-LLM";
  if (gate?.verdict_pending || /pending/i.test(label)) return { text: "Gemini checking · held", live: false };
  if (/fail/i.test(label)) return { text: "Gemini call failed · held", live: false };
  if (label === "unavailable" || label === "unknown") return { text: "model unavailable · held", live: false };
  const reviewer = String(gate?.review_record?.reviewer?.label ?? gate?.reviewer?.label ?? health?.reviewer_label ?? "");
  const fakeReviewer = !reviewer || /fake|not gemini/i.test(reviewer);
  if (/fake/i.test(label)) return { text: fakeReviewer ? "fake-LLM · fake reviewer · not Gemini" : "fake-LLM · Gemini reviewer", live: false };
  return { text: fakeReviewer ? `${label} · fake reviewer · not Live` : `${label} · not Live`, live: false };
}

export function runMode(gate: Gate | null, replica: boolean): { mode: RunMode; note: string } {
  if (replica) return { mode: "REPLICA", note: "nothing deployed" };
  if (!gate) return { mode: "NO GATE", note: "" };
  const data = gate.package_source?.kind;
  if (data === "fixture") return { mode: "REPLAY", note: "fictional data" };
  if (liveRan(gate)) return { mode: "REAL RUN", note: data === "live" ? "live npm" : "" };
  // A real pipeline run is real even when it never reached a call (blocked before any call, 4 Dec 2026).
  const realPipeline = gate.kind === "ci" && !(gate.sandbox && gate.sandbox.replay);
  if (realPipeline) return { mode: "REAL RUN", note: "real pipeline · no call" };
  return { mode: "TEST RUN", note: data === "live" ? "live npm · no Gemini Live" : "no Gemini Live" };
}

/* Turns: Gemini Live counts its own; otherwise each spoken decision, reason or why. */
export function turnCount(gate: Gate | null): number {
  if (!gate) return 0;
  const liveTurns = Number(gate.live?.turns ?? 0);
  if (liveTurns > 0) return liveTurns;
  return events(gate).filter((event) => ["voice.decision", "reviewer.verdict", "voice.why"].includes(event.kind)).length;
}

/* Run clock: from gate open to now while it is held, else to the last audit event. */
export function runClock(gate: Gate | null, nowMs: number): string {
  if (!gate?.created_at) return "--:--";
  const start = Date.parse(gate.created_at);
  if (Number.isNaN(start)) return "--:--";
  const open = flapFor(gate).tone === "held" && !["stopped", "paused"].includes(gate.status);
  const last = [...events(gate)].reverse().find((event) => event.ts)?.ts;
  const end = open ? nowMs : last ? Date.parse(last) : nowMs;
  const seconds = Math.max(0, Math.round(((Number.isNaN(end) ? nowMs : end) - start) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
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
  "voice.typed": "Answer was typed",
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
  "change.auto_allowed": "Auto to canary",
  "signals.decision": "Speech facts measured",
  "live.opened": "Gemini Live joined",
  "live.closed": "Gemini Live left",
  "live.tool": "Gemini relayed",
  "live.error": "Gemini Live failed",
  "live.interrupted": "Interrupted",
};

export function auditLabel(event: AuditEvent): { text: string; tone: Tone | "neutral" } {
  const body = payload(event);
  if (event.kind === "voice.decision") return body.accepted === true ? { text: "Yes bound", tone: "bound" } : { text: "Go refused", tone: "refused" };
  if (event.kind === "reviewer.verdict") {
    return body.verdict === "pass" ? { text: "Reviewer passed", tone: "bound" } : { text: "Reviewer asked again", tone: "refused" };
  }
  const tone: Tone | "neutral" = REFUSAL_EVENTS.has(event.kind) || event.kind === "fixture.bitflip" ? "refused" : event.kind === "tool.go" || event.kind === "change.auto_allowed" ? "bound" : "neutral";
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

/* The phone has started the call: it spoke the prompt, or the approver already answered. */
export function phoneSpoke(gate: Gate | null | undefined): boolean {
  return events(gate).some((event) => ["voice.prompt_spoken", "voice.decision", "reviewer.verdict", "live.opened", "voice.why"].includes(event.kind));
}

/* A go refused because no reason had passed, and no reviewer verdict came after it. */
export function bareGoRefused(gate: Gate | null | undefined): boolean {
  let refusedAt = -1;
  let verdictAt = -1;
  events(gate).forEach((event, index) => {
    const body = payload(event);
    if (event.kind === "voice.decision" && body.accepted !== true && String(body.intent) === "go" && /reviewer/i.test(String(body.reason ?? ""))) refusedAt = index;
    if (event.kind === "reviewer.verdict") verdictAt = index;
  });
  return refusedAt >= 0 && refusedAt > verdictAt;
}

/* Ever refused a bare go on this gate (for the record and the tour of steps). */
export function bareGoEver(gate: Gate | null | undefined): boolean {
  return events(gate).some(
    (event) => event.kind === "voice.decision" && payload(event).accepted !== true && String(payload(event).intent) === "go" && /reviewer/i.test(String(payload(event).reason ?? "")),
  );
}

export function lastReviewerQuestion(gate: Gate | null | undefined): string {
  const last = [...events(gate)].reverse().find((event) => event.kind === "reviewer.verdict");
  if (!last || payload(last).verdict === "pass") return "";
  return String(payload(last).question ?? "");
}

export function lastEvent(gate: Gate | null | undefined, kind: string | ((event: AuditEvent) => boolean)): AuditEvent | undefined {
  const test = typeof kind === "string" ? (event: AuditEvent) => event.kind === kind : kind;
  return [...events(gate)].reverse().find(test);
}

export function firstEvent(gate: Gate | null | undefined, kind: string | ((event: AuditEvent) => boolean)): AuditEvent | undefined {
  const test = typeof kind === "string" ? (event: AuditEvent) => event.kind === kind : kind;
  return events(gate).find(test);
}

/* The Cloud Logging sink in a few words, from one gate's sink status. Never claims a write the server did not report. */
export type SinkLike = { sink?: string; integrated?: boolean; insert_ids?: string[]; events?: number; written?: number; failed?: number } | null | undefined;
export function sinkLine(sink: SinkLike): string {
  if (!sink) return "not reported";
  const ids = sink.integrated ? (sink.insert_ids?.length ?? 0) : 0;
  if (ids > 0) return `written · ${ids} ids`;
  if (sink.sink === "cloud-logging") {
    if ((sink.failed ?? 0) > 0) return `on · ${sink.failed} failed`;
    return `on · ${sink.insert_ids?.length ?? 0} of ${sink.events ?? 0} written so far`;
  }
  if (sink.sink === "unknown") return "unknown setting · writes nothing";
  return "off in this run";
}

/* Dollars for people: cents from ten cents up, four places below, never a long raw float. */
export function usd(value: number): string {
  if (!Number.isFinite(value)) return "not measured";
  if (value === 0) return "$0";
  if (Math.abs(value) >= 0.1) return `$${value.toFixed(2)}`;
  if (Math.abs(value) >= 0.0001) return `$${value.toFixed(4)}`;
  return "under $0.0001";
}

/* A stage time in ms for people: a sub-millisecond gap reads "under 1 ms", not 0.001. */
export function msText(value: unknown): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "not measured";
  if (value < 1) return "under 1 ms";
  return `${Math.round(value)} ms`;
}

export type AgentRuntime = { installed: boolean; mode: "adk" | "local"; last_run: "adk" | "local" | null; reason?: string };

/* The Judges' evidence row for the investigator's runtime, from /api/v1/health agent_runtime. Says ADK only after an ADK run. */
export function agentLine(runtime: AgentRuntime | null | undefined): string {
  if (!runtime) return "not loaded";
  if (!runtime.installed) return "local tools (ADK not installed)";
  if (runtime.last_run === "adk") return "ADK ran";
  if (runtime.last_run === "local") return "local tools ran (ADK installed)";
  return runtime.mode === "adk" ? "ADK installed, not yet run" : "local tools (ADK installed, not in use)";
}
