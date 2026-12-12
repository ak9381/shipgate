/* The release journey and the workflow canvas, derived from real gate fields only.
   journey(): where the release is (step, word, sentence, Now, Next).
   nodes(): one view per card. edges(): one state per edge. Pure functions; no timers, no fake ticks. */

import {
  bareGoRefused,
  blockedLine,
  clock,
  conversation,
  digestsDiffer,
  events,
  firstEvent,
  goBound,
  isAuto,
  lastEvent,
  lastRefusal,
  lastReviewerQuestion,
  lastReviewerVerdict,
  liveRan,
  payload,
  personBlocked,
  phoneSpoke,
  plainWhy,
  sentence,
  shipped,
  type AuditEvent,
  type Gate,
} from "./derive";
import { sandboxRows, type SandboxEvent } from "./Sandbox";
import {
  INSTALL_CHECK_IDS,
  INSTALL_DOES,
  INSTALL_OUTCOME_IDS,
  installNodes,
  installOutcome,
  installOutcomeNodes,
  laneDim,
  laneOf,
  ledgerLine,
  type InstallNodeId,
  type InstallOutcomeId,
} from "./lanes";

export const STEP_NAMES = ["Change", "Checks", "Sandbox", "Call", "Reason", "Go"] as const;

export type Outcome = "released" | "canary" | "refused" | "held" | "blocked" | "rolled_back";
export type Sub =
  | "start"
  | "checking"
  | "sandbox_running"
  | "ringing"
  | "listening"
  | "bare_go"
  | "asks"
  | "asks_low"
  | "passed"
  | "readback"
  | "bound"
  | "stopped"
  | "paused"
  | Outcome;
export type Tone = "grey" | "amber" | "sage" | "coral";
export type Mark = "done" | "now" | "no" | "skip" | "todo";

export type Journey = {
  step: number;
  sub: Sub;
  word: string;
  tone: Tone;
  outcome: Outcome | null;
  marks: Mark[];
  sentence: string;
  now: string;
  next: string;
  /* For a held outcome: why, in a few words. */
  why?: string;
};

export function shortSha(gate: Gate | null | undefined): string {
  return String(gate?.artefact_sha256 ?? "").replace(/^sha256:/, "").slice(0, 8);
}

function firstSentence(text: string): string {
  const clean = text.replace(/\s+/g, " ").trim();
  const match = /^(.+?[.!?])(\s|$)/.exec(clean);
  return match ? match[1] : clean;
}

export function sandboxSkipped(gate: Gate | null | undefined): boolean {
  return !gate?.sandbox?.state;
}

type SandboxPlus = NonNullable<Gate["sandbox"]> & { route?: string; run_url?: string };

function sb(gate: Gate | null | undefined): SandboxPlus {
  return (gate?.sandbox ?? {}) as SandboxPlus;
}

function sandboxBlocks(gate: Gate): boolean {
  return Boolean(sb(gate).state) && sb(gate).route === "block" && gate.status === "blocked";
}

/* A spoken widen moved the rollout past its first step, so "started at" would be wrong. */
function widened(gate: Gate | null | undefined): boolean {
  return (gate?.audit_events ?? []).some((event) => event.kind === "tool.widen");
}

function readbackMismatch(gate: Gate): boolean {
  return events(gate).some((event) => event.kind === "voice.readback" && payload(event).held === true);
}

/* Why a held gate closed, in a few words. Empty when it is not a held ending. */
export function heldWhy(gate: Gate): string {
  if (shipped(gate) || lastRefusal(gate)) return "";
  const desk = deskEnding(gate);
  if (desk) return desk;
  if (readbackMismatch(gate)) return "the readback did not match";
  if (lastReviewerVerdict(gate) === "escalate") return "escalated to a second approver";
  if (personBlocked(gate)) return "the approver blocked it";
  const kinds = new Set(events(gate).map((event) => event.kind));
  if (kinds.has("voice.silence") || kinds.has("reviewer.silence")) {
    /* A call closed for being idle (ring timeout) is not silence after the call began. Say what happened. */
    const last = lastEvent(gate, "voice.silence");
    const silence = last ? payload(last) : {};
    if (silence.effect === "hold_expired") return "the hold timed out";
    if (silence.source === "ring_timeout") return phoneSpoke(gate) ? "the call timed out with no decision" : "nobody answered";
    return phoneSpoke(gate) ? "silence after the call began" : "nobody answered";
  }
  const hold = lastEvent(gate, (event) => event.kind === "voice.decision" && payload(event).accepted === true && ["hold", "stop"].includes(String(payload(event).intent)));
  if (hold) return "the approver held it";
  if (kinds.has("voice.barge_in")) return "the approver held it";
  if (gate.status === "held" && gate.session?.state === "closed") return "the call closed";
  return "";
}

/* A desk Stop or Pause whose why-call has closed: the gate ends stopped or paused, not held by silence. */
function deskEnding(gate: Gate): string {
  if (gate.status !== "stopped" && gate.status !== "paused") return "";
  const verb = gate.status === "stopped" ? "stopped" : "paused";
  const list = events(gate);
  let at = -1;
  list.forEach((event, index) => {
    if (event.kind === "console.stop" || event.kind === "console.pause") at = index;
  });
  const silentAfter = list.slice(at + 1).some((event) => event.kind === "voice.silence");
  const saidWhy = list.slice(at + 1).some((event) => event.kind === "voice.why" || event.kind === "reviewer.verdict");
  if (saidWhy) return `the desk ${verb} it; reason recorded`;
  /* Same words as the phone: "The desk stopped it. No reason was spoken." */
  if (silentAfter || gate.session?.state === "closed") return `the desk ${verb} it. No reason was spoken`;
  return `the desk ${verb} it`;
}

/* Stopped or paused rather than held, for the word on screen. */
export function deskWord(gate: Gate | null): "STOPPED" | "PAUSED" | null {
  if (!gate) return null;
  return gate.status === "stopped" ? "STOPPED" : gate.status === "paused" ? "PAUSED" : null;
}

/* A go said while the verdict was still pending was refused ("still checking"), and nothing was bound since. */
export function goRefusedPending(gate: Gate): boolean {
  const list = events(gate);
  let refused = -1;
  list.forEach((event, index) => {
    if (event.kind === "voice.refused" && /still checking/i.test(String(payload(event).reason ?? ""))) refused = index;
  });
  return refused >= 0 && !goBound(gate);
}

export function outcomeOf(gate: Gate | null): Outcome | null {
  if (!gate) return null;
  if (isAuto(gate)) return gate.status === "rolled_back" ? "rolled_back" : "canary";
  if (gate.status === "rolled_back") return "rolled_back";
  if (lastRefusal(gate) && !shipped(gate)) return "refused";
  if (gate.status === "rejected") return "refused";
  if (shipped(gate) || gate.status === "rolling_out") return "released";
  if (gate.status === "blocked" && !personBlocked(gate)) return "blocked";
  if (["stopped", "paused"].includes(gate.status) && gate.session?.state !== "closed") return null;
  if (heldWhy(gate)) return "held";
  return null;
}

const WORD: Record<Sub, string> = {
  start: "READY",
  checking: "CHECKING",
  sandbox_running: "RUNNING",
  ringing: "HELD",
  listening: "HELD",
  bare_go: "HELD",
  asks: "HELD",
  asks_low: "HELD",
  passed: "HELD",
  readback: "HELD",
  bound: "BOUND",
  stopped: "STOPPED",
  paused: "PAUSED",
  released: "RELEASED",
  canary: "CANARY",
  refused: "REFUSED",
  held: "HELD",
  blocked: "BLOCKED",
  rolled_back: "ROLLED BACK",
};

export function toneOf(word: string): Tone {
  if (["BOUND", "RELEASED", "CANARY"].includes(word)) return "sage";
  if (["REFUSED", "BLOCKED", "ROLLED BACK"].includes(word)) return "coral";
  if (["HELD", "STOPPED", "PAUSED"].includes(word)) return "amber";
  return "grey";
}

function marksFor(step: number, gate: Gate | null, mode: "live" | "outcome", failAt?: number): Mark[] {
  const skipSandbox = Boolean(gate) && sandboxSkipped(gate) && step > 3;
  return STEP_NAMES.map((_, index) => {
    const n = index + 1;
    if (n === 3 && skipSandbox) return "skip";
    if (failAt === n) return "no";
    if (n < step) return "done";
    if (n === step) return mode === "outcome" ? (failAt ? "todo" : "done") : "now";
    return "todo";
  });
}

function newestStage(gate: Gate): string {
  const timeline: SandboxEvent[] = sb(gate).timeline ?? [];
  const last = timeline[timeline.length - 1];
  const stage = last?.stage ?? "";
  const words: Record<string, string> = {
    resolve: "Resolving the package tree.",
    vulnerabilities: "Reading known flaws.",
    install: "Installing with the network cut.",
    build_test: "Running the build and tests.",
    react: "Scanning for unsafe React code.",
  };
  return words[stage] ?? (last ? sentence(last.text) : "Waiting for the first event.");
}

function lowCertainty(gate: Gate): boolean {
  const last = lastEvent(gate, "reviewer.verdict");
  const band = ((payload(last ?? ({} as AuditEvent)).certainty ?? {}) as Record<string, unknown>).band;
  return band === "low";
}

/* The step a held or stopped gate had reached. */
function reachedStep(gate: Gate): number {
  if (goBound(gate) || lastReviewerVerdict(gate) === "pass") return 6;
  if (phoneSpoke(gate)) return 5;
  if (events(gate).some((event) => event.kind === "voice.alerted" || event.kind === "page.pushed")) return 4;
  if (sb(gate).state === "running") return 3;
  return 2;
}

export function journey(gate: Gate | null, pending: boolean, dwell = false, readbackOn = false, geminiOn = false): Journey {
  if (!gate && !pending) {
    return {
      step: 1,
      sub: "start",
      word: "READY",
      tone: "grey",
      outcome: null,
      marks: ["now", "todo", "todo", "todo", "todo", "todo"],
      sentence: "Risky releases wait for a spoken reason. Your yes counts for one exact build. Try it here, no phone needed.",
      now: "Nothing is waiting.",
      next: "You start one, or CI sends one.",
    };
  }
  const checking: Journey = {
    step: 2,
    sub: "checking",
    word: "CHECKING",
    tone: "grey",
    outcome: null,
    marks: ["done", "now", "todo", "todo", "todo", "todo"],
    sentence: "Four automatic checks. No person, no phone yet.",
    now: pending ? "Reading npm and OSV.dev, live." : "Checks are in. The gate decides.",
    next: "The gate decides: hold or canary.",
  };
  if (!gate) return checking;
  const h = shortSha(gate);
  const outcome = outcomeOf(gate);
  if (outcome) {
    const pct = gate.rollout?.percent;
    const word = WORD[outcome];
    const base = { sub: outcome as Sub, word, tone: toneOf(word), outcome };
    if (outcome === "canary") {
      return {
        ...base,
        step: 2,
        marks: ["done", "done", "skip", "skip", "skip", "skip"],
        sentence: "Shape check passed. No phone page.",
        now: typeof pct === "number" ? `In the ${pct}% ring.` : "In the canary ring.",
        next: "Wider needs a voice call. Not part of this run.",
      };
    }
    if (outcome === "blocked") {
      const bySandbox = sandboxBlocks(gate);
      const step = bySandbox ? 3 : 2;
      const why = bySandbox ? sentence(sb(gate).headline ?? "The sandbox blocked it.") : blockedReason(gate);
      return {
        ...base,
        step,
        marks: marksFor(step, gate, "outcome", step),
        sentence: why,
        now: "No call was needed.",
        next: "Fix the change, then start another.",
      };
    }
    if (outcome === "refused") {
      const refusal = lastRefusal(gate);
      const reason = String(payload(refusal ?? ({} as AuditEvent)).reason ?? "");
      const changed = /hash|digest|changed/i.test(reason) || digestsDiffer(gate);
      return {
        ...base,
        step: 6,
        marks: marksFor(6, gate, "outcome"),
        sentence: changed ? (goBound(gate) ? "Nothing shipped. The build changed after the yes." : "Nothing shipped. The build changed before the go.") : `Nothing shipped. ${sentence(reason) || "The release call was refused."}`,
        now: "Gate closed. The record is sealed.",
        next: "Read the record, or start another.",
      };
    }
    if (outcome === "released" && gate.session?.alert_reason === "health_spike" && gate.session?.state === "awaiting_decision") {
      /* A health probe saw errors jump on the canary: the phone rings again. Same word as the phone. */
      return {
        ...base,
        word: "ALERT",
        tone: "amber",
        step: 6,
        marks: marksFor(6, gate, "outcome"),
        sentence: "Errors jumped on the canary. The phone is ringing.",
        now: "A spoken go keeps this build.",
        next: "Silence rolls it back.",
      };
    }
    if (outcome === "released") {
      return {
        ...base,
        step: 6,
        marks: marksFor(6, gate, "outcome"),
        sentence:
          typeof pct === "number"
            ? widened(gate)
              ? `Same bytes. Rollout widened to ${pct}%.`
              : `Same bytes. Rollout started at ${pct}%.`
            : "Same bytes. Rollout started.",
        now: typeof pct === "number" ? `Rolling out at ${pct}%.` : "Rolling out.",
        next: "Wider only by the approver’s voice.",
      };
    }
    if (outcome === "rolled_back") {
      return {
        ...base,
        step: 6,
        marks: marksFor(6, gate, "outcome"),
        sentence: "Errors rose. The rollout was rolled back.",
        now: "Back on the last good build.",
        next: "Start another when ready.",
      };
    }
    const why = heldWhy(gate);
    const step = reachedStep(gate);
    const desk = deskWord(gate);
    const onHold = why === "the approver held it" && gate.status === "held" && Boolean(gate.session?.state) && gate.session?.state !== "closed";
    return {
      ...base,
      ...(desk ? { word: desk, tone: toneOf(desk) } : {}),
      step,
      marks: marksFor(step, gate, "outcome", step),
      sentence: `Nothing shipped. Why: ${why}.`,
      /* A spoken hold leaves the call open: the phone offers Continue until silence or the ring timeout closes it. */
      now: onHold ? "On hold. The phone can continue." : "Gate closed.",
      next: why.startsWith("escalated") ? "Not part of this run. Start another." : onHold ? "Or start another." : "Start another when ready.",
      why,
    };
  }

  const live = (step: number, sub: Sub, text: string, now: string, next: string): Journey => ({
    step,
    sub,
    word: WORD[sub],
    tone: toneOf(WORD[sub]),
    outcome: null,
    marks: marksFor(step, gate, "live"),
    sentence: text,
    now,
    next,
  });

  if (gate.status === "stopped" || gate.status === "paused") {
    const sub: Sub = gate.status === "stopped" ? "stopped" : "paused";
    const verb = gate.status === "stopped" ? "Stopped" : "Paused";
    const step = reachedStep(gate);
    return phoneSpoke(gate)
      ? live(step, sub, `${verb}. Asking the approver why.`, "The desk stopped this. The phone asks why.", "Reason recorded, then Held.")
      : live(step, sub, `${verb}. Nobody has answered.`, "The phone is still ringing.", "Answer on this laptop, or silence closes it to Held.");
  }
  if (goBound(gate)) {
    const waiting = gate.session?.state === "bound" && !events(gate).some((event) => event.kind === "voice.readback");
    if (readbackOn && waiting) {
      return live(6, "readback", "Go heard. Reading back the build.", "The approver says the last four.", `Then it binds to ${h}.`);
    }
    return live(6, "bound", "Approved for this exact build.", "Hashing the build again.", "Same bytes: rollout. Changed: refused.");
  }
  /* The phone can ring before the model's verdict lands. Ship refuses until it does. */
  const verdictPending = gate.verdict_pending === true;
  /* Name Gemini only when this service runs Gemini; the fake model is never called Gemini. */
  const checker = geminiOn ? "Gemini" : "The model";
  if (lastReviewerVerdict(gate) === "pass" && !bareGoRefused(gate)) {
    if (goRefusedPending(gate)) {
      return verdictPending
        ? live(6, "passed", "Still checking. Say go again in a moment.", "The go came before the check landed. It did not count.", `When it lands, a spoken go binds to ${h}.`)
        : live(6, "passed", "Check done. Say go now.", "The check landed. The earlier go did not count.", `A spoken go binds to ${h}.`);
    }
    return live(
      6,
      "passed",
      verdictPending ? `Reason passed. ${checker} is still checking; nothing ships until it lands.` : "Reason passed. Waiting for the go.",
      "Reviewer passed the reason.",
      `A spoken go binds to ${h}.`,
    );
  }
  if (bareGoRefused(gate)) {
    return live(5, "bare_go", "Bare go refused. No reason was given.", "The approver said go with no reason.", "They must say why first.");
  }
  const verdict = lastReviewerVerdict(gate);
  if (verdict && verdict !== "pass") {
    if (lowCertainty(gate)) return live(5, "asks_low", "One more question. The answer sounded unsure.", "Asked once only.", "They answer, then can say go.");
    const question = lastReviewerQuestion(gate);
    return live(5, "asks", "The reviewer asked again.", question ? sentence(question) : "Reason not enough yet.", "They answer, then can say go.");
  }
  if (phoneSpoke(gate)) {
    return live(5, "listening", "The approver is giving a reason.", "Listening to the approver.", "A reviewer checks it.");
  }
  if (sb(gate).state === "running") {
    return live(3, "sandbox_running", "Trying it in a sandbox, with the network cut.", newestStage(gate), "When it reports, the phone rings.");
  }
  const alerted =
    events(gate).some((event) => event.kind === "voice.alerted" || event.kind === "page.pushed") ||
    gate.session?.state === "awaiting_decision" ||
    (verdictPending && Boolean(gate.session_id));
  if (alerted) {
    if (dwell) return { ...checking, now: "Checks are in. The gate decides." };
    if (verdictPending) return live(4, "ringing", `Ringing. ${checker} is still checking; nothing ships until it lands.`, "Ringing the approver. Not answered yet.", "They hear why, then say why.");
    const timedOut = sb(gate).state === "timed_out";
    const why = timedOut ? "Sandbox did not report in time." : firstSentence(plainWhy(gate)) || "A check held it.";
    return live(4, "ringing", why, "Ringing the approver. Not answered yet.", "They hear why, then say why.");
  }
  return checking;
}

function blockedReason(gate: Gate): string {
  const failed = (gate.checks ?? []).find((check) => check.decision === "block");
  return failed ? sentence(failed.reason) : blockedLine(gate).replace(/ Not sent\.$/, "");
}

/* ---------------------------------------------------------------- cards */

export type NodeId =
  | "change"
  | "npm"
  | "osv"
  | "install"
  | "kind"
  | "sandbox"
  | "resolve"
  | "vulns"
  | "behave"
  | "build"
  | "react"
  | "call"
  | "reason"
  | "bind"
  | "rehash"
  | "released"
  | "canary"
  | "refused"
  | "held"
  | "blocked"
  | "audit"
  | "cloud"
  | "latency"
  | "cost"
  | "approvers"
  | InstallNodeId
  | InstallOutcomeId;

export type NState = "todo" | "run" | "ok" | "warn" | "held" | "no" | "skip";
export type Row = { k: string; v: string; m?: string; denied?: boolean };
export type NView = { state: NState; word: string; line: string; fact?: string; note?: string; rows?: Row[]; active: boolean; receipt?: boolean; link?: string };

export const STAGE_KEY: Record<string, string> = { resolve: "resolve", vulns: "vulnerabilities", behave: "install", build: "build_test", react: "react" };
export const STAGE_IDS = ["resolve", "vulns", "behave", "build", "react"] as const;
export const CHECK_IDS = ["npm", "osv", "install", "kind"] as const;
export const OUTCOME_IDS = ["released", "canary", "refused", "held", "blocked"] as const;
/* The Releases canvas. The install-only check cards (npm, osv, install) are off it: installs have their own
   page. Their card pages stay, so old links still open. The one checks card sums every check. All five sandbox
   stages stay: they are the CI release sandbox sections (sandbox_gate.SECTIONS). */
export const CANVAS_CHECKS = ["kind"] as const;
export const CANVAS_STAGES = STAGE_IDS;

/* What each card does, in one line. Shown while it has nothing to report. */
export const DOES: Record<NodeId, string> = {
  change: "One change comes in and gets a build digest.",
  npm: "Reads the package from npm, live.",
  osv: "Looks up known flaws for this version.",
  install: "Finds code that runs at install.",
  kind: "Runs every check and sorts the change.",
  sandbox: "Installs and builds it with the network cut.",
  resolve: "Resolves the package tree.",
  vulns: "Reads known flaws in the tree.",
  behave: "Watches what install does.",
  build: "Runs the build and tests.",
  react: "Scans for unsafe React code.",
  call: "Holds the release and rings the approver.",
  reason: "The approver says why. A reviewer checks.",
  bind: "Binds a spoken go to one build digest.",
  rehash: "The release call hashes the build again.",
  released: "Same bytes. Rollout starts.",
  canary: "Clean config, small ring, no call.",
  refused: "Build changed after the yes.",
  held: "Silence or a spoken hold.",
  blocked: "A check blocked it.",
  audit: "Every event, chained by hash.",
  cloud: "Each event written to Cloud Logging.",
  latency: "How long each part took.",
  cost: "What this decision cost.",
  approvers: "How each answer was given.",
  ...INSTALL_DOES,
};

type Check = NonNullable<Gate["checks"]>[number] & { source?: string };
const META_CHECKS = /^(route|saved reason|undecided)$/i;

export function cardChecks(gate: Gate | null, id: string): Check[] {
  const list = ((gate?.checks ?? []) as Check[]).filter((check) => !META_CHECKS.test(check.name));
  const isOsv = (check: Check) => /\bOSV\b/i.test(String(check.source ?? "")) || /advisory|vuln/i.test(check.name);
  const isInstall = (check: Check) => /install/i.test(check.name);
  const isNpm = (check: Check) => /npm registry/i.test(String(check.source ?? ""));
  if (id === "osv") return list.filter(isOsv);
  if (id === "install") return list.filter((check) => !isOsv(check) && isInstall(check));
  if (id === "npm") return list.filter((check) => !isOsv(check) && !isInstall(check) && isNpm(check));
  if (id === "kind") return list;
  return [];
}

export function readTime(source: string | undefined): string {
  const match = /read (\d{4}-\d{2}-\d{2}T[\d:.]+Z?)/.exec(String(source ?? ""));
  return match ? clock(match[1]) : "";
}

export type Lens = {
  chainCount: number | null;
  chainOk: boolean | null;
  sinkIds: number;
  sinkOn: boolean;
  /* The sink in a few words (sinkLine in derive.ts). */
  sinkText: string;
  voiceMedianMs: number | null;
  voiceN: number;
  costUsd: number | null;
  costN: number;
};

/* Measured voice turns on this gate: real Gemini Live turns with a number. */
export function liveTurns(gate: Gate | null): { text: string; ms: number | null; at?: string }[] {
  return events(gate)
    .filter((event) => event.kind === "live.turn")
    .map((event) => {
      const body = payload(event);
      const ms = body.real === true && typeof body.latency_ms === "number" ? body.latency_ms : null;
      return { text: String(body.user_text ?? ""), ms, at: event.ts };
    });
}

export function median(values: number[]): number | null {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function voiceLabel(gate: Gate): string {
  if (liveRan(gate)) return `Gemini Live · turn ${gate.live?.turns ?? 0}`;
  if (events(gate).some((event) => event.kind === "live.error" || event.kind === "live.refused")) return "Gemini Live failed · browser voice";
  return "browser voice, not Gemini Live";
}

export function reasonRows(gate: Gate): Row[] {
  const turns = liveTurns(gate).filter((turn) => turn.text);
  if (turns.length) return turns.map((turn, index) => ({ k: "You", v: sentence(turn.text), m: turn.ms == null ? `turn ${index + 1} · not measured` : `turn ${index + 1} · ${Math.round(turn.ms)} ms` }));
  return conversation(gate, [])
    .filter((line) => line.who === "You" || line.who === "Reviewer" || (line.who === "Ship Gate check" && line.tone === "refused"))
    .map((line) => ({
      k: line.who === "Ship Gate check" ? "Check" : line.who,
      v: [line.act.replace(/^“|”$/g, (q) => q), line.text].filter(Boolean).join(" "),
      m: line.whoNote === "typed" ? "typed · not measured" : "not measured",
      denied: line.tone === "refused",
    }));
}

export function nodes(gate: Gate | null, pending: boolean, j: Journey, lens: Lens): Record<NodeId, NView> {
  const out = {} as Record<NodeId, NView>;
  const set = (id: NodeId, view: Omit<NView, "active"> & { active?: boolean }) => {
    out[id] = { active: false, ...view };
  };
  const todo = (id: NodeId, word = "To come") => set(id, { state: "todo", word, line: DOES[id] });
  const auto = isAuto(gate);
  const blockedEarly = j.outcome === "blocked";
  const h = shortSha(gate);

  /* Change */
  if (!gate && !pending) set("change", { state: "held", word: "Waiting", line: DOES.change });
  else if (!gate) set("change", { state: "run", word: "Running", line: "Opening the gate." });
  else {
    const pkg = String(gate.package_source?.package || gate.package || gate.kind || "change").replace(/@(?=[^@]*$)/, " ");
    const source = gate.kind === "ci" ? "from CI" : gate.package_source?.kind === "fixture" ? "replay" : "typed here";
    set("change", { state: "ok", word: "Done", line: `${pkg} into ${gate.repo}`, fact: `${source} · build ${h || "none"}` });
  }

  /* Checks */
  for (const id of CHECK_IDS) {
    if (pending && !gate) {
      set(id, { state: "run", word: "Running", line: id === "osv" ? "Reading OSV.dev, live." : id === "npm" ? "Reading npm, live." : DOES[id] });
      continue;
    }
    if (!gate) {
      todo(id);
      continue;
    }
    const list = cardChecks(gate, id);
    if (id === "kind") {
      const kind = gate.change_kind || gate.kind || "release";
      const blocked = list.find((check) => check.decision === "block");
      const held = list.find((check) => check.decision === "hold");
      const ledger = ledgerLine(gate);
      set(id, {
        state: blocked ? "no" : held ? "warn" : "ok",
        word: blocked ? "Blocked" : held ? "Flag" : "Pass",
        line: blocked ? sentence(blocked.reason) : held ? sentence(held.reason) : `${sentence(kind)} Rule: ${gate.tier?.tier ?? "default"}.`,
        fact: `${kind} · tier ${gate.tier?.tier ?? "not recorded"}`,
        note: ledger || undefined,
      });
      continue;
    }
    if (!list.length) {
      set(id, { state: "todo", word: "Skipped", line: id === "osv" ? "No OSV lookup on this change." : "Nothing to read for this change." });
      continue;
    }
    const blocked = list.find((check) => check.decision === "block");
    const held = list.find((check) => check.decision === "hold");
    const lead = blocked ?? held ?? list[0];
    const when = readTime(lead.source);
    const isLive = /live/i.test(String(lead.source ?? ""));
    set(id, {
      state: blocked ? "no" : held ? "warn" : "ok",
      word: blocked ? "Blocked" : held ? "Flag" : "Pass",
      line: sentence(lead.reason),
      fact: [isLive && when ? `read live ${when}` : /fixture/i.test(String(lead.source ?? "")) ? "fixture data" : "", `${list.length} ${list.length === 1 ? "check" : "checks"}`].filter(Boolean).join(" · "),
    });
  }

  /* Sandbox and its stages */
  const box = sb(gate);
  const pastSandbox = j.step > 3 || Boolean(j.outcome);
  if (!gate || (!box.state && !pastSandbox)) todo("sandbox");
  else if (!box.state || auto) set("sandbox", { state: "skip", word: "Not asked for", line: "No sandbox run on this change." });
  else {
    const rows = sandboxRows(box).filter((row) => row.key !== "summary");
    const done = rows.filter((row) => ["pass", "warn", "fail"].includes(row.status)).length;
    const feed = (box.timeline ?? []).slice(-4).map((event) => ({ k: event.stage || event.type, v: event.text, denied: Boolean(event.denied) || /secret/i.test(event.text) }));
    const run = box.run_url ? "" : box.run_id ? `run ${box.run_id}` : "";
    const fact = [box.replay ? "replay" : "", run, `${done} of 5 stages`].filter(Boolean).join(" · ");
    if (box.state === "running") set("sandbox", { state: "run", word: "Running", line: "On a throwaway CI runner, network cut.", fact, rows: feed, link: box.run_url });
    else if (box.state === "timed_out") set("sandbox", { state: "no", word: "No report", line: "Sandbox did not report in time.", fact, rows: feed, link: box.run_url });
    else if (box.route === "block") set("sandbox", { state: "no", word: "Blocked", line: sentence(box.headline ?? "The sandbox blocked it."), fact, rows: feed, link: box.run_url });
    else if (box.overall === "warn" || box.overall === "fail") set("sandbox", { state: "warn", word: "Warn", line: sentence(box.headline ?? ""), fact, rows: feed, link: box.run_url });
    else set("sandbox", { state: "ok", word: "Pass", line: sentence(box.headline ?? "Sandbox passed."), fact, rows: feed, link: box.run_url });
  }
  for (const id of STAGE_IDS) {
    if (!gate || !box.state) {
      if (out.sandbox.state === "skip") set(id, { state: "skip", word: "Skipped", line: DOES[id] });
      else todo(id, "Queued");
      continue;
    }
    const row = sandboxRows(box).find((item) => item.key === STAGE_KEY[id]);
    const status = row?.status ?? "";
    const line = row?.line ? sentence(row.line) : DOES[id];
    if (status === "pass") set(id, { state: "ok", word: "Pass", line });
    else if (status === "warn") set(id, { state: "warn", word: "Warn", line });
    else if (status === "fail") set(id, { state: "no", word: "Fail", line });
    else if (status === "running") set(id, { state: "run", word: "Running", line });
    else set(id, { state: "todo", word: "Queued", line: box.state === "running" ? "Not started." : DOES[id] });
  }

  /* Call */
  const skipCall = auto || (blockedEarly && !phoneSpoke(gate));
  const alerted = events(gate).some((event) => event.kind === "voice.alerted" || event.kind === "page.pushed");
  if (!gate || (!alerted && !skipCall)) todo("call");
  else if (skipCall) set("call", { state: "skip", word: "Not asked for", line: auto ? "No phone page on the canary path." : "Blocked before any call." });
  else if (phoneSpoke(gate)) set("call", { state: "ok", word: "Answered", line: "The gate said why.", fact: voiceLabel(gate) });
  else if (j.outcome === "held" && deskWord(gate)) set("call", { state: "no", word: deskWord(gate) === "STOPPED" ? "Stopped" : "Paused", line: `The desk ${deskWord(gate) === "STOPPED" ? "stopped" : "paused"} it. No reason spoken.`, fact: voiceLabel(gate) });
  else if (j.outcome === "held") set("call", { state: "no", word: "No answer", line: "Nobody answered. Nothing shipped.", fact: voiceLabel(gate) });
  /* The phone waits for the sandbox: the call is next, it is not ringing yet. */
  else if (sb(gate).state === "running") set("call", { state: "todo", word: "Next", line: "Rings when the sandbox reports.", fact: voiceLabel(gate) });
  else {
    const said = firstSentence(String(gate.session?.prompt_short || gate.session?.prompt || "").replace(/^Here is why this is held\.\s*/, ""));
    const why = firstSentence(plainWhy(gate)) || "A check held it.";
    set("call", {
      state: "held",
      word: "Ringing",
      line: "Held. Ringing the approver.",
      fact: voiceLabel(gate),
      rows: [
        { k: "Why", v: why },
        ...(said && !said.toLowerCase().startsWith(why.toLowerCase().replace(/\.$/, "")) ? [{ k: "Says first", v: `“${said}”` }] : []),
      ],
    });
  }

  /* Reason */
  const verdict = gate ? lastReviewerVerdict(gate) : undefined;
  const rows = gate ? reasonRows(gate).slice(-3) : [];
  const turns = liveTurns(gate).map((turn) => turn.ms).filter((ms): ms is number => ms != null);
  const answers = events(gate).filter((event) => event.kind === "reviewer.verdict" || event.kind === "voice.decision").length;
  const reasonFact = `${answers} ${answers === 1 ? "answer" : "answers"} · ${turns.length ? `median ${Math.round(median(turns) ?? 0)} ms` : "not measured"}`;
  if (!gate || skipCall) {
    if (skipCall) set("reason", { state: "skip", word: "Not asked for", line: DOES.reason });
    else todo("reason");
  } else if (bareGoRefused(gate)) set("reason", { state: "held", word: "Held", line: "A go with no reason. Refused.", fact: reasonFact, rows });
  else if (verdict === "pass") set("reason", { state: "ok", word: "Passed", line: "Reviewer passed the reason.", fact: reasonFact, rows });
  else if (verdict === "escalate") set("reason", { state: "no", word: "Escalated", line: "Two answers were not enough.", fact: reasonFact, rows });
  else if (verdict) set("reason", { state: "held", word: "Held", line: sentence(lastReviewerQuestion(gate) || "Reason not enough yet."), fact: reasonFact, rows });
  else if (j.outcome === "held" && gate.session?.state === "closed") {
    /* The call is over: nobody is listening any more. Say how it ended. */
    const expired = j.why === "the hold timed out";
    set("reason", { state: "no", word: expired ? "Timed out" : "Closed", line: expired ? "The hold timed out. Nothing shipped." : sentence(j.why || "The call closed."), fact: reasonFact, rows });
  } else if (phoneSpoke(gate)) set("reason", { state: "held", word: "Listening", line: "The approver says why.", fact: reasonFact, rows });
  else if (j.outcome === "held") set("reason", { state: "skip", word: "Not reached", line: DOES.reason });
  else todo("reason");

  /* Go */
  const refusal = gate ? lastRefusal(gate) : undefined;
  const readback = lastEvent(gate, "voice.readback");
  const readbackText = readback ? `readback ${String(payload(readback).result ?? "").replace("_", " ")}${payload(readback).mode ? `, ${String(payload(readback).mode)}` : ""}` : "readback not on the record";
  if (!gate || skipCall) {
    if (skipCall) set("bind", { state: "skip", word: "Not asked for", line: DOES.bind });
    else todo("bind", "Locked");
  } else if (goBound(gate)) set("bind", { state: "ok", word: "Bound", line: `Spoken go, bound to ${h}.`, fact: readbackText });
  else if (readbackMismatch(gate)) set("bind", { state: "no", word: "Held", line: "The readback did not match.", fact: readbackText });
  else if (refusal) set("bind", { state: "no", word: "Refused", line: "The build changed before the go.", fact: "no yes was bound" });
  else if (verdict === "pass") set("bind", { state: "held", word: "Waiting", line: `Say go. It binds to ${h}.`, fact: "reason passed" });
  else set("bind", { state: "todo", word: "Locked", line: "Opens only after a reason passes." });

  /* Re-hash */
  const release = lastEvent(gate, (event) => event.kind === "tool.go" || event.kind === "tool.rejected" || event.kind === "tool.refused");
  if (!gate || skipCall) {
    if (skipCall) set("rehash", { state: "skip", word: "Not asked for", line: DOES.rehash });
    else todo("rehash");
  } else if (refusal) {
    const changed = /hash|digest|changed/i.test(String(payload(refusal).reason ?? "")) || digestsDiffer(gate);
    set("rehash", {
      state: "no",
      word: "409",
      line: changed ? (goBound(gate) ? "The build changed after the yes." : "The build changed before the go.") : sentence(payload(refusal).reason),
      fact: `409 · ${clock(refusal.ts)}`,
      receipt: true,
    });
  } else if (shipped(gate)) set("rehash", { state: "ok", word: "Same bytes", line: "The release call hashed the build again.", fact: `200 · ${clock(release?.ts)}`, receipt: true });
  else if (goBound(gate) && !j.outcome) set("rehash", { state: "run", word: "Hashing", line: "Waiting for the release call.", receipt: true });
  else if (j.outcome === "held" || j.outcome === "blocked") set("rehash", { state: "skip", word: "Not reached", line: DOES.rehash });
  else todo("rehash");

  /* Outcomes */
  const taken: Record<string, Outcome[]> = { released: ["released", "rolled_back"], canary: ["canary"], refused: ["refused"], held: ["held"], blocked: ["blocked"] };
  for (const id of OUTCOME_IDS) {
    if (!j.outcome) {
      todo(id, "—");
      out[id].word = "To come";
      continue;
    }
    if (!taken[id].includes(j.outcome)) {
      set(id, { state: "skip", word: "Not taken", line: DOES[id] });
      continue;
    }
    const pct = gate?.rollout?.percent;
    if (j.outcome === "rolled_back") set(id, { state: "no", word: "Rolled back", line: "Errors rose. Back on the last good build." });
    else if (id === "released") set(id, { state: "ok", word: "Now", line: typeof pct === "number" ? (widened(gate) ? `rollout widened to ${pct}%` : `rollout started at ${pct}%`) : "rollout started", fact: "same bytes" });
    else if (id === "canary") set(id, { state: "ok", word: "Now", line: typeof pct === "number" ? `in the ${pct}% ring` : "in the canary ring" });
    else if (id === "refused") set(id, { state: "no", word: "Now", line: goBound(gate as Gate) ? "build changed after the yes" : "build changed before the go", fact: "nothing shipped" });
    else if (id === "held") set(id, { state: "held", word: "Now", line: j.why || "nothing shipped", fact: "nothing shipped" });
    else set(id, { state: "no", word: "Now", line: "not sent", fact: "no call needed" });
  }

  /* Record lane: lenses */
  const lensView = (id: NodeId, fact: string, state: NState = "todo"): void => set(id, { state, word: "", line: DOES[id], fact });
  lensView("audit", lens.chainCount == null ? "no gate yet" : `${lens.chainCount} events · ${lens.chainOk === false ? "broken" : "intact"}`, lens.chainOk === false ? "no" : lens.chainCount ? "ok" : "todo");
  lensView("cloud", lens.sinkText);
  lensView("latency", lens.voiceMedianMs == null ? "not measured" : `${Math.round(lens.voiceMedianMs)} ms`);
  lensView("cost", lens.costUsd == null ? "not measured" : `$${lens.costUsd.toFixed(4)}`);
  const decisions = events(gate).filter((event) => event.kind === "signals.decision").length;
  lensView("approvers", decisions ? String(decisions) : "none yet");

  /* Active set */
  for (const id of activeIds(j, out)) out[id].active = true;
  return out;
}

export function activeIds(j: Journey, view?: Partial<Record<NodeId, NView>>): NodeId[] {
  switch (j.sub) {
    case "start":
      return ["change"];
    case "checking":
      return ["change", ...CANVAS_CHECKS];
    case "sandbox_running": {
      const running = CANVAS_STAGES.filter((id) => view?.[id]?.state === "run");
      return ["sandbox", ...(running.length ? running : [...CANVAS_STAGES])];
    }
    case "ringing":
      return ["call"];
    case "listening":
    case "bare_go":
    case "asks":
    case "asks_low":
      return ["reason"];
    case "passed":
    case "readback":
      return ["bind"];
    case "bound":
      return ["rehash"];
    case "stopped":
    case "paused":
      return [j.step >= 6 ? "bind" : j.step === 5 ? "reason" : j.step === 3 ? "sandbox" : "call"];
    case "canary":
      return ["kind", "canary"];
    case "blocked":
      return [view?.sandbox?.state === "no" ? "sandbox" : "kind", "blocked"];
    case "held":
      return [j.step >= 6 ? "bind" : j.step === 5 ? "reason" : "call", "held"];
    case "released":
    case "rolled_back":
      return ["rehash", "released"];
    case "refused":
      return ["rehash", "refused"];
    default:
      return [];
  }
}

/* Where the camera looks. Usually the active cards; an ending far from where it happened keeps the view on the place it happened. */
export function cameraIds(j: Journey, view: Record<NodeId, NView>): NodeId[] {
  /* The taken outcome card is part of the frame, so the ending is always on screen. */
  if (j.outcome === "blocked") return view.sandbox.state === "no" ? ["sandbox", ...CANVAS_STAGES, "blocked"] : ["kind", "blocked"];
  if (j.outcome === "canary") return ["kind", "canary"];
  if (j.outcome === "held") return [j.step >= 6 ? "bind" : j.step === 5 ? "reason" : "call"];
  return activeIds(j, view);
}

/* ---------------------------------------------------------------- edges */

export type EState = "idle" | "done" | "act" | "no" | "skip";
export type EdgeDef = { id: string; from: NodeId; to: NodeId; kind: "main" | "taken" | "lane" | "through" };

export function edgeList(gate: Gate | null, j: Journey, view: Record<NodeId, NView>): EdgeDef[] {
  const list: EdgeDef[] = [];
  const add = (from: NodeId, to: NodeId, kind: EdgeDef["kind"] = "main") => list.push({ id: `${from}>${to}`, from, to, kind });
  for (const id of CANVAS_CHECKS) add("change", id);
  /* No sandbox asked for: the check edges pass straight through the dashed Sandbox card to Call. */
  const through = view.sandbox.state === "skip" && view.call.state !== "skip";
  for (const id of CANVAS_CHECKS) add(id, "sandbox", through ? "through" : "main");
  if (through) add("sandbox", "call", "through");
  for (const id of CANVAS_STAGES) add("sandbox", id);
  for (const id of CANVAS_STAGES) add(id, "call");
  add("call", "reason");
  add("reason", "bind");
  add("bind", "rehash");
  for (const id of OUTCOME_IDS) add("rehash", id);
  add("audit", "cloud", "lane");
  if (j.outcome === "blocked") add(view.sandbox.state === "no" ? "sandbox" : "kind", "blocked", "taken");
  if (j.outcome === "canary") add("kind", "canary", "taken");
  if (j.outcome === "held") add(j.step >= 6 ? "bind" : j.step === 5 ? "reason" : "call", "held", "taken");
  void gate;
  return list;
}

export function edgeStates(list: EdgeDef[], j: Journey, view: Record<NodeId, NView>, gate: Gate | null): Record<string, EState> {
  const out: Record<string, EState> = {};
  const viaTaken = new Set(list.filter((edge) => edge.kind === "taken").map((edge) => edge.to));
  for (const edge of list) {
    const a = view[edge.from];
    const b = view[edge.to];
    let state: EState = "idle";
    if (edge.kind === "lane") state = a.state === "ok" ? "done" : "idle";
    else if (edge.kind === "through") {
      const call = view.call;
      const from = edge.from === "sandbox" ? call : a;
      state = from.state === "todo" || call.state === "todo" ? "idle" : call.active && call.state === "held" ? "act" : "done";
    }
    else if (a.state === "skip" || b.state === "skip") state = "skip";
    else if (b.state === "run") state = a.state === "todo" ? "idle" : "act";
    else if (b.active && b.state === "held" && a.state !== "todo") state = "act";
    else if (a.state !== "todo" && b.state !== "todo") state = "done";
    /* Outcome fan: only the edge into the taken card is lit; the others stay dashed. */
    if (OUTCOME_IDS.includes(edge.to as (typeof OUTCOME_IDS)[number]) && edge.kind === "main") {
      if (j.outcome && b.state !== "skip" && !viaTaken.has(edge.to)) state = b.state === "no" ? "no" : "done";
      else if (j.outcome) state = "skip";
      else state = "idle";
    }
    if (edge.kind === "taken" && OUTCOME_IDS.includes(edge.to as (typeof OUTCOME_IDS)[number])) state = b.state === "no" ? "no" : "done";
    out[edge.id] = state;
  }
  if (gate && bareGoRefused(gate)) out["reason>bind"] = "no";
  return out;
}

export function edgeNo(gate: Gate | null): string[] {
  return gate && bareGoRefused(gate) ? ["reason>bind"] : [];
}

/* When the go was bound and when the bit was flipped, from the audit chain order. */
export function flipTiming(gate: Gate | null): "after" | "before" | null {
  const list = events(gate);
  const flip = list.findIndex((event) => event.kind === "fixture.bitflip");
  if (flip < 0) return null;
  const go = list.findIndex((event) => event.kind === "voice.decision" && payload(event).accepted === true && String(payload(event).intent) === "go");
  return go >= 0 && go < flip ? "after" : "before";
}

export function firstTs(gate: Gate | null, kind: string): string | undefined {
  return firstEvent(gate, kind)?.ts;
}

/* ---------------------------------------------------------------- the two lanes */

const ALLOW_INTENTS = new Set(["allow_install", "allow_once", "load_it"]);

/* Every card on the Gate canvas. The selected gate's lane is live; the other lane rests on what it does. */
export function laneNodes(gate: Gate | null, pending: boolean, j: Journey, lens: Lens): Record<NodeId, NView> {
  const view = nodes(gate, pending, j, lens);
  const lane = laneOf(gate);
  const install = lane === "install" ? gate : null;
  const checks = installNodes(install);
  const blocking = INSTALL_CHECK_IDS.find((id) => checks[id].state === "no");
  Object.assign(view, checks, installOutcomeNodes(install, blocking ? checks[blocking].line : undefined));
  if (!install) return view;
  for (const id of Object.keys(view) as NodeId[]) {
    if (laneDim("install", id)) view[id] = { state: "todo", word: "", line: DOES[id], active: false };
  }
  /* An install is allowed, not shipped: Go reads as Allow, bound to the same digest. */
  const allow = events(install).find((event) => event.kind === "voice.decision" && payload(event).accepted === true && ALLOW_INTENTS.has(String(payload(event).intent)));
  const h = shortSha(install);
  if (allow) view.bind = { ...view.bind, state: "ok", word: "Allowed", line: `Spoken allow, bound to ${h}.`, fact: clock(allow.ts) };
  else if (view.bind.state === "held" && view.bind.word === "Waiting") view.bind = { ...view.bind, line: `Say allow. It binds to ${h}.` };
  const outcome = installOutcome(install);
  if (outcome === "blocked_install" && blocking) view[blocking].active = true;
  else if (outcome) view[middleReached(view)].active = true;
  else if (!(["call", "reason", "bind"] as NodeId[]).some((id) => view[id].active)) view.call.active = true;
  return view;
}

function middleReached(view: Record<NodeId, NView>): NodeId {
  return view.bind.state !== "todo" && view.bind.state !== "skip" ? "bind" : view.reason.state !== "todo" && view.reason.state !== "skip" ? "reason" : "call";
}

/* Where the camera looks on the install lane. */
export function laneCameraIds(gate: Gate | null, j: Journey, view: Record<NodeId, NView>, wide = true): NodeId[] {
  /* Wide screens frame both lanes' full rows, the outcome column included; the other lane shows dimmed. */
  if (laneOf(gate) === "release") return wide ? [...new Set<NodeId>(["package", "blocked", ...cameraIds(j, view)])] : cameraIds(j, view);
  /* The package and the checks that held or blocked it stay in frame, so the install lane is on screen with the middle.
     A phone has room for one row: it follows the active cards only. */
  const flagged: NodeId[] = wide ? ["package", ...INSTALL_CHECK_IDS.filter((id) => view[id].state === "held" || view[id].state === "no"), "blocked_install"] : [];
  return [...new Set([...flagged, ...(Object.keys(view) as NodeId[]).filter((id) => view[id].active)])];
}

export function laneEdgeList(gate: Gate | null, j: Journey, view: Record<NodeId, NView>): EdgeDef[] {
  /* An install gate never takes a release ending, so the release lane draws no jump to one. */
  const list = edgeList(gate, j, view).filter((edge) => !(laneOf(gate) === "install" && edge.kind === "taken"));
  const add = (from: NodeId, to: NodeId, kind: EdgeDef["kind"] = "main") => list.push({ id: `${from}>${to}`, from, to, kind });
  for (const id of INSTALL_CHECK_IDS) add("package", id);
  for (const id of INSTALL_CHECK_IDS) add(id, "call");
  for (const id of INSTALL_OUTCOME_IDS) add("bind", id);
  if (installOutcome(laneOf(gate) === "install" ? gate : null) === "blocked_install") {
    const blocking = INSTALL_CHECK_IDS.find((id) => view[id].state === "no");
    if (blocking) add(blocking, "blocked_install", "taken");
  }
  return list;
}

export function laneEdgeStates(list: EdgeDef[], j: Journey, view: Record<NodeId, NView>, gate: Gate | null): Record<string, EState> {
  const out = edgeStates(list, j, view, gate);
  const lane = laneOf(gate);
  const outcomes = new Set<string>(INSTALL_OUTCOME_IDS);
  const decided = INSTALL_OUTCOME_IDS.some((id) => view[id].state !== "todo");
  const viaTaken = new Set(list.filter((edge) => edge.kind === "taken").map((edge) => edge.to));
  for (const edge of list) {
    if (laneDim(lane, edge.from) || laneDim(lane, edge.to)) out[edge.id] = "idle";
    /* A check that ran feeds Call: solid once Call is reached, never the dashed waiting line. */
    else if (edge.to === "call" && view[edge.from].state !== "todo" && (INSTALL_CHECK_IDS as readonly string[]).includes(edge.from)) {
      if (out[edge.id] === "act") out[edge.id] = "done";
    } else if (outcomes.has(edge.to)) {
      const b = view[edge.to];
      const taken = b.state !== "todo" && b.state !== "skip";
      if (edge.kind === "taken") out[edge.id] = "no";
      else if (taken && !viaTaken.has(edge.to)) out[edge.id] = b.state === "no" ? "no" : "done";
      else out[edge.id] = decided ? "skip" : "idle";
    }
  }
  return out;
}
