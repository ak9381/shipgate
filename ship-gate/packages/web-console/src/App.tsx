import { SandboxPanel, SandboxTicker } from "./Sandbox";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { apiUrl, postJson, readHealth, readJson, wsUrl, type Health } from "./api";
import {
  auditLabel,
  clock,
  conversation,
  digestsDiffer,
  findingChip,
  findingChips,
  flapFor,
  goBound,
  isAuto,
  modelTruth,
  needsReplays,
  plainWhy,
  recentEvents,
  refusalCode,
  reviewerNote,
  runClock,
  runMode,
  stateLine,
  turnCount,
  type Gate,
  type Replay,
  type Tone,
} from "./derive";
import { rail, type RailState } from "./rail";
import { SplitFlap } from "./SplitFlap";
import { ApproversView, certaintyWord } from "./Signals";
import { JudgesView } from "./Judges";
import { Tour, type FlipResult } from "./Tour";

type Chain = { ok?: boolean; count?: number; note?: string; unverified_count?: number };
type SourceLatency = { source: string; n: number; median_ms: number | null; p95_ms: number | null; label?: string; measured_by?: string };
type Timeline = {
  n: number;
  median_ms: number | null;
  p95_ms: number | null;
  note?: string;
  sources?: Record<string, SourceLatency>;
  main?: SourceLatency | null;
};
type PerDecision = { usd: number | null; n: number; reason?: string | null; source?: string; read_on?: string; breakdown?: Record<string, number> };
type Meter = { usd_per_decision: number | null; usd_per_month: number | null; pushes?: number; note?: string; per_decision?: PerDecision };
type SinkStatus = { sink?: string; integrated?: boolean; insert_ids?: string[]; last_error?: string | null; log_name?: string | null; events?: number };
type Verify = { result?: "ok" | "broken"; broken_at?: number | null; chain_count?: number; gate_events?: number; sink?: SinkStatus };
type Economics = {
  assumptions?: { name: string; value: number; label: string }[];
  formula?: string[];
  result?: { monthly_total_usd?: number; per_dev_usd?: number; monthly_total_2027_usd?: number; per_dev_2027_usd?: number };
  note?: string;
};
type Governance = { integrated?: boolean; registered?: boolean; label?: string; note?: string };
type AuditExport = {
  insertId?: string;
  sink?: SinkStatus;
  jsonPayload?: {
    label?: string;
    integrated?: boolean;
    approveRollout?: { id?: string; sent?: boolean };
    binaryAuthorization?: { id?: string; sent?: boolean };
  };
};
type ReleaseLine = {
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
type View = "board" | "approvers" | "proof" | "replica" | "judges";

const SEGMENTS = ["scan_ms", "voice_dispatch_ms", "human_turn_ms", "release_commit_ms", "total_e2e_ms"] as const;
const VIEWS: { id: View; label: string }[] = [
  { id: "board", label: "Board" },
  { id: "approvers", label: "Approvers" },
  { id: "proof", label: "Proof" },
  { id: "replica", label: "Without Ship Gate" },
  { id: "judges", label: "Judges’ asks" },
];

const CALLS_SHOWN = 5;
/* The tour opens the demo line: esbuild read live from npm when the registry is live, else the fixture. */
const TOUR_LINE = "ship demo-payments";

function flagFromUrl(name: string): boolean {
  const value = new URLSearchParams(window.location.search).get(name);
  return value === "1" || value === "true";
}

function setUrlFlag(name: string, on: boolean) {
  try {
    const url = new URL(window.location.href);
    if (on) url.searchParams.set(name, "1");
    else url.searchParams.delete(name);
    window.history.replaceState(null, "", url);
  } catch {
    /* The URL is a convenience only. */
  }
}

/* The demo key is never in the URL. The owner can set it in this tab's session storage for a recording. */
function demoKeyHeader(): Record<string, string> | undefined {
  try {
    const key = window.sessionStorage.getItem("shipgate-demo-key");
    return key ? { "X-Shipgate-Demo-Key": key } : undefined;
  } catch {
    return undefined;
  }
}

const VIDEO_URL = String(import.meta.env.VITE_SHIPGATE_VIDEO_URL ?? "").trim();

/* One stroke icon set, 16 px grid. Decorative: every icon sits beside a word. */
const ICON: Record<string, string> = {
  check: "M3 8.5l3.2 3.2L13 4.8",
  cross: "M4 4l8 8M12 4l-8 8",
  stop: "M5.5 3.5h5a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-5a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2z",
  pause: "M5.5 3.5v9M10.5 3.5v9",
  eye: "M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8s-2.4 4.5-6.5 4.5S1.5 8 1.5 8zM8 6.1a1.9 1.9 0 1 0 0 3.8 1.9 1.9 0 0 0 0-3.8z",
  chev: "M4.5 6.5L8 10l3.5-3.5",
  phone: "M6.5 1.5h3a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-3a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2zM7.2 12h1.6",
  eq: "M4 6h8M4 10h8",
  ne: "M4 6h8M4 10h8M10.5 3l-5 10",
  wait: "M8 2.5a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11zM8 5v3.2l2 1.3",
};

function Icon({ name, size = 16, width = 1.6 }: { name: keyof typeof ICON | string; size?: number; width?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth={width} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={ICON[name] ?? ""} />
    </svg>
  );
}

function Intro({ videoUrl, onTry }: { videoUrl: string; onTry: () => void }) {
  return (
    <div className="intro">
      <p className="intro-line">Ship Gate holds a release until the approver says why, out loud, and binds their yes to the exact build.</p>
      <div className="intro-actions">
        <button type="button" className="solid" onClick={onTry}>
          Try it
        </button>
        {videoUrl ? (
          <a className="link" href={videoUrl} target="_blank" rel="noreferrer">
            Watch the 90 s video
          </a>
        ) : null}
      </div>
    </div>
  );
}

function newestFirst(gates: Gate[]): Gate[] {
  return [...gates].sort((a, b) => String(b.created_at ?? "").localeCompare(String(a.created_at ?? "")));
}

function hexGroups(hex: string): string[] {
  return hex.replace(/^sha256:/, "").slice(0, 12).match(/.{1,4}/g) ?? [];
}

function short(hex: string | undefined): string {
  return String(hex ?? "").replace(/^sha256:/, "").slice(0, 8);
}

/* Hash in groups of four. A group that differs from `against` is a mark: underlined, never colour alone. */
function Hash({ hex, against, none }: { hex: string; against?: string; none: string }) {
  const groups = hexGroups(hex);
  if (!groups.length) {
    return (
      <span className="hash">
        <i className="none">{none}</i>
      </span>
    );
  }
  const other = against ? hexGroups(against) : null;
  return (
    <span className="hash">
      {groups.map((group, index) =>
        other && other[index] !== group ? (
          <mark key={index} aria-label={`${group}, changed`}>
            {group}
          </mark>
        ) : (
          <i key={index}>{group}</i>
        ),
      )}
    </span>
  );
}

type Compare = "wait" | "eq" | "ne";

function Receipt({
  said,
  now,
  against,
  saidLabel,
  nowLabel = "Build now",
  compare,
  end,
}: {
  said: string;
  now: string;
  against?: string;
  saidLabel: string;
  nowLabel?: string;
  compare: Compare;
  end: ReactNode;
}) {
  const label = compare === "ne" ? "does not match" : compare === "eq" ? "matches" : "nothing to compare yet";
  return (
    <section className="receipt glass strong" aria-label="Receipt">
      <div className="rc">
        <span className="lab">{saidLabel}</span>
        <Hash hex={said} none="no yes yet" />
      </div>
      <span className={`cmp cmp-${compare}`} role="img" aria-label={label}>
        <Icon name={compare === "ne" ? "ne" : compare === "eq" ? "eq" : "wait"} />
      </span>
      <div className="rc">
        <span className="lab">{nowLabel}</span>
        <Hash hex={now} against={against} none="none" />
      </div>
      <div className="rcend">{end}</div>
    </section>
  );
}

function lastStamp(gate: Gate): string | undefined {
  return [...(gate.audit_events ?? [])].reverse().find((event) => event.ts)?.ts ?? gate.created_at;
}

function GateReceipt({ gate }: { gate: Gate }) {
  const bound = goBound(gate);
  const differ = digestsDiffer(gate);
  const flap = flapFor(gate);
  const said = gate.artefact_sha256 ?? "";
  const now = gate.recomputed_sha256 || said;
  const code = refusalCode(gate);
  const compare: Compare = differ ? "ne" : bound ? "eq" : "wait";
  let tag: ReactNode;
  if (differ && flap.tone === "refused") tag = <span className="tag state">{code ? `${code} hash mismatch` : "hash mismatch"}</span>;
  else if (differ) tag = <span className="tag fail">build changed</span>;
  else if (bound) tag = <span className="tag pass">same bytes</span>;
  else if (isAuto(gate)) tag = <span className="tag dash">no yes asked</span>;
  else tag = <span className="tag dash">waiting for a yes</span>;
  return (
    <Receipt
      said={bound ? said : ""}
      now={now}
      against={differ ? said : undefined}
      saidLabel="Said yes to"
      compare={compare}
      end={
        <>
          <span className="mono">{clock(lastStamp(gate))}</span>
          {tag}
        </>
      }
    />
  );
}

function Rail({ labels, states }: { labels: string[]; states: RailState[] }) {
  const said: Record<RailState, string> = { passed: "passed", current: "current step", refused: "refused", todo: "not started" };
  return (
    <ol className="rail" aria-label="Steps">
      {labels.map((label, index) => (
        <li key={label} className={states[index]} aria-current={states[index] === "current" ? "step" : undefined}>
          <span>
            {states[index] === "passed" ? <Icon name="check" size={13} width={1.9} /> : null}
            {states[index] === "refused" ? <Icon name="cross" size={13} width={1.9} /> : null}
            {label}
            <span className="vh">, {said[states[index]]}</span>
          </span>
        </li>
      ))}
    </ol>
  );
}

/* One sentence for the call object: the first clause of why it is held, then where it stands. */
function callLine(gate: Gate): string {
  const flap = flapFor(gate);
  const line = stateLine(gate);
  if (flap.tone === "refused") return /not sent|nothing/i.test(line) ? line : `${line} Nothing shipped.`;
  if (flap.tone !== "held" || ["stopped", "paused"].includes(gate.status)) return line;
  const why = plainWhy(gate).split(/(?<=[.!?])\s/)[0] ?? "";
  return why && why.length <= 64 ? `${why} ${line}` : line;
}

function packageLine(gate: Gate): string {
  const pkg = gate.package || gate.kind || "change";
  const ref = gate.ref && !gate.ref.startsWith("refs/") ? gate.ref : "";
  return ref && !pkg.includes(ref) ? `${pkg} ${ref}` : pkg;
}

function CallObject({ gate }: { gate: Gate }) {
  const flap = flapFor(gate);
  const steps = rail(gate);
  return (
    <section className="call glass" aria-label="Release on the line" data-tour="board">
      <div className="caller">
        <h1>{gate.repo}</h1>
        <span className="mono">{packageLine(gate)}</span>
        {isAuto(gate) ? <span className="tag dash">auto · canary</span> : null}
        <span className="mono right">build {short(gate.artefact_sha256) || "none"}</span>
      </div>
      <SplitFlap word={flap.word} tone={flap.tone} />
      <p className="line">{callLine(gate)}</p>
      <Rail labels={steps.labels} states={steps.states} />
    </section>
  );
}

function CallBar({ gate, onBack }: { gate: Gate; onBack: () => void }) {
  const flap = flapFor(gate);
  return (
    <section className="callbar glass" aria-label="Release on the line">
      <SplitFlap word={flap.word} tone={flap.tone} size="compact" />
      <div className="who">
        <b>{gate.repo}</b>
        <span className="mono">
          {packageLine(gate)} · build {short(gate.artefact_sha256) || "none"}
        </span>
      </div>
      <p className="line">{stateLine(gate)}</p>
      <a
        className="back"
        href="#call"
        onClick={(event) => {
          event.preventDefault();
          onBack();
        }}
      >
        Back to the call
      </a>
    </section>
  );
}

function EmptyCall({ children }: { children: ReactNode }) {
  return (
    <section className="call glass is-empty" aria-label="Board">
      {children}
    </section>
  );
}

function ConversationLines({ lines }: { lines: ReturnType<typeof conversation> }) {
  return (
    <ul className="lines">
      {lines.map((item) => (
        <li className={`line actor-${item.who.replace(/\s+/g, "-").toLowerCase()}`} key={item.id}>
          <span className="callout">
            <span className="who">
              {item.who}
              {item.whoNote ? <span className="who-note"> ({item.whoNote})</span> : null}:
            </span>{" "}
            <span className="act">{item.act}</span>
            {item.text ? <span className="said">{item.text}</span> : null}
          </span>
          {item.tag ? <span className={`tag ${tagTone(item.tone)}`}>{item.tag}</span> : <span />}
        </li>
      ))}
    </ul>
  );
}

function tagTone(tone: Tone | "neutral" | undefined): string {
  return tone === "bound" ? "pass" : tone === "refused" ? "fail" : tone === "held" ? "warn" : "";
}

function Honesty({ gate, health, replica }: { gate: Gate | null; health: Health | null; replica: boolean }) {
  const run = runMode(gate, replica);
  const model = replica ? { text: "no model · one tap", live: false } : modelTruth(gate, health);
  /* The pill is short, so a fake model and fake reviewer read as one plain phrase that keeps "not Gemini". */
  const text = /^fake-LLM · fake reviewer · not Gemini$/.test(model.text) ? "fake model, not Gemini" : model.text;
  return (
    <span className="honesty glass sm" role="status" aria-label="What is real on this screen">
      <span className={`tag dash runmode runmode-${run.mode.replace(" ", "-").toLowerCase()}`}>{run.mode}</span>
      <span className="lb-model" title={[model.text, run.note].filter(Boolean).join(" · ")}>
        {text}
      </span>
    </span>
  );
}

function ReplayMenu({ lines, disabled, onRun }: { lines: ReleaseLine[]; disabled: boolean; onRun: (line: string) => void }) {
  const ref = useRef<HTMLDetailsElement>(null);
  const replays = lines.filter((row) => row.replay);
  if (!replays.length) return null;
  return (
    <details className="replays" ref={ref}>
      <summary className="pillbtn glass sm">
        Replays <Icon name="chev" size={14} />
      </summary>
      <div className="replay-panel glass strong">
        <p className="replay-head">
          <span className="tag dash">REPLAY</span> Fictional data. Hover a row for the incident class.
        </p>
        <ul className="replay-list">
          {replays.map((row, index) => {
            const caption = row.caption || row.incident_class;
            const repeat = replays.slice(0, index).some((other) => (other.caption || other.incident_class) === caption);
            return (
              <li key={row.line} className="replay-row">
                <button
                  type="button"
                  className="replay-run"
                  disabled={disabled}
                  aria-describedby={repeat ? undefined : `class-${index}`}
                  onClick={() => {
                    onRun(row.line);
                    if (ref.current) ref.current.open = false;
                  }}
                >
                  <span className="kind mono">{row.change_kind}</span>
                  <span className="replay-name">{row.title || row.name}</span>
                </button>
                {repeat ? null : (
                  <span className="replay-class" id={`class-${index}`}>
                    {caption}
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      </div>
    </details>
  );
}

/* Edge chips: label, value, one mono fact. No prose. */
function Chip({ k, v, m, vClass, children }: { k: string; v?: ReactNode; m?: ReactNode; vClass?: string; children?: ReactNode }) {
  return (
    <div className="echip glass strong sm">
      <span className="k">{k}</span>
      {v ? <span className={`v${vClass ? ` ${vClass}` : ""}`}>{v}</span> : null}
      {m ? <span className="m">{m}</span> : null}
      {children}
    </div>
  );
}

function reviewerChip(gate: Gate, health: Health | null): { v: ReactNode; cls: string; m: string } {
  const event = [...(gate.audit_events ?? [])].reverse().find((item) => item.kind === "reviewer.verdict");
  const payload = (event?.payload ?? {}) as Record<string, unknown>;
  const verdict = String(event ? payload.verdict ?? "" : gate.reviewer?.verdict ?? gate.reviewer_verdict ?? gate.review_record?.reviewer?.verdict ?? "");
  const label = (event ? payload.label : undefined) ?? gate.reviewer?.label ?? gate.review_record?.reviewer?.label ?? health?.reviewer_label;
  const note = reviewerNote(label);
  const m = note === "fake" ? "fake reviewer" : `${note} reviewer`;
  if (verdict === "pass")
    return {
      v: (
        <>
          <Icon name="check" size={14} width={1.9} />
          Passed
        </>
      ),
      cls: "is-pass",
      m,
    };
  if (verdict === "escalate") return { v: "Escalated", cls: "is-warn", m };
  if (verdict) return { v: "Asked again", cls: "is-warn", m };
  return { v: "Waiting", cls: "", m };
}

function heldFact(gate: Gate): string {
  const finding = (gate.findings ?? []).find((item) => findingChip(item)) ?? gate.findings?.[0];
  if (!finding) return "";
  const summary = finding.summary.replace(/\s+/g, " ").trim();
  const tail = summary.includes(": ") ? summary.slice(summary.lastIndexOf(": ") + 2) : summary;
  return tail.length > 48 ? `${tail.slice(0, 46)}…` : tail;
}

function Edges({
  gate,
  gates,
  health,
  voice,
  selected,
  showAll,
  onShowAll,
  onSelect,
  onLog,
  tryIt,
}: {
  gate: Gate | null;
  gates: Gate[];
  health: Health | null;
  voice: SourceLatency | null;
  selected: string | null;
  showAll: boolean;
  onShowAll: () => void;
  onSelect: (id: string) => void;
  onLog: () => void;
  tryIt: ReactNode;
}) {
  const chips = gate ? findingChips(gate) : [];
  const fact = gate ? heldFact(gate) : "";
  const source = gate?.package_source;
  const review = gate ? reviewerChip(gate, health) : null;
  const count = gate?.chain?.count ?? gate?.audit_events?.length ?? 0;
  const chainOk = gate?.chain?.ok !== false;
  const typedAnswer = (gate?.audit_events ?? []).some((event) => event.kind === "voice.typed");
  const band = gate && !typedAnswer ? certaintyWord(gate.signals) : null;
  const calls = showAll ? gates : gates.slice(0, CALLS_SHOWN);
  return (
    <div className="edges">
      <aside className="edge l" aria-label="Why it is held">
        {tryIt}
        {gate && (chips.length || fact) ? <Chip k={flapFor(gate).tone === "held" ? "Held because" : "Found"} v={chips[0] ?? "A check"} m={fact} /> : null}
        {source?.chip ? <Chip k="Package data" v={source.chip} m={source.read_at ? `read ${clock(source.read_at)}` : source.kind === "fixture" ? "fixture file" : "read time not recorded"} /> : null}
        {gates.length > 1 ? (
          <div className="echip glass strong sm calls">
            <span className="k">Calls</span>
            <ul>
              {calls.map((item) => {
                const word = flapFor(item);
                return (
                  <li key={item.id}>
                    <button type="button" className={`call-pick tone-${word.tone}`} aria-pressed={item.id === selected} onClick={() => onSelect(item.id)}>
                      <i className="sdot" aria-hidden="true" />
                      <span className="name">{item.repo}</span>
                      <span className="mono">{word.word.toLowerCase()}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
            {gates.length > CALLS_SHOWN ? (
              <button type="button" className="more" aria-expanded={showAll} onClick={onShowAll}>
                {showAll ? "Show fewer" : `${gates.length - CALLS_SHOWN} more`}
              </button>
            ) : null}
          </div>
        ) : null}
      </aside>
      {gate ? (
        <aside className="edge r" aria-label="Record">
          {review ? <Chip k="Reviewer" v={review.v} vClass={review.cls} m={review.m} /> : null}
          <Chip
            k="Record"
            v={`${count} events`}
            m={
              <span className={chainOk ? "is-pass" : "is-fail"}>
                <Icon name={chainOk ? "check" : "cross"} size={13} width={1.9} />
                {chainOk ? "chain intact" : "needs a look"}
              </span>
            }
          >
            <a
              href="#proof"
              onClick={(event) => {
                event.preventDefault();
                onLog();
              }}
            >
              View log
            </a>
          </Chip>
          <Chip k="Voice latency" m={voice ? `${Math.round(voice.median_ms ?? 0)} ms · n=${voice.n}` : "not measured"} />
          {band ? <Chip k="Certainty" v={band} m="timing and wording, not emotion" /> : null}
        </aside>
      ) : null}
    </div>
  );
}

/* A rebuilt artefact has a completely different SHA-256, never a one-character change.
   This is a stand-in digest for the replica only, mixed from the original so it is stable. */
function rebuiltDigest(hex: string): string {
  const seed = `${hex.replace(/^sha256:/, "")}:rebuilt`;
  let state = 0x811c9dc5;
  for (const char of seed) state = Math.imul(state ^ char.charCodeAt(0), 0x01000193) >>> 0;
  let out = "";
  while (out.length < 64) {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    state >>>= 0;
    out += state.toString(16).padStart(8, "0");
  }
  return out.slice(0, 64);
}

/* REPLICA: a one-tap approval, simulated in this browser. It calls no API and touches no gate. */
function ReplicaView({ base }: { base: Gate | null }) {
  const [tapped, setTapped] = useState(false);
  const said = (base?.artefact_sha256 || "38b1f9c1a0e4d2b7c3").replace(/^sha256:/, "");
  const now = tapped ? rebuiltDigest(said) : said;
  const repo = base?.repo ?? "demo-payments";
  const pkg = base ? packageLine(base) : "tzdata-lite";
  return (
    <div className={`replica ${tapped ? "s-plain" : "s-held"}`}>
      <p className="replica-note">One tap approval. Simulated. Nothing deployed.</p>
      <section className="call glass" aria-label="Without Ship Gate">
        <div className="caller">
          <h1>{repo}</h1>
          <span className="mono">{pkg}</span>
          <span className="tag dash">REPLICA</span>
        </div>
        <SplitFlap word={tapped ? "SHIPPED" : "HELD"} tone={tapped ? "plain" : "held"} />
        <p className="line">{tapped ? "One tap. Nobody asked why. A different build went out." : "Waiting for one tap."}</p>
        <div className="replica-foot">
          <Rail labels={["Paged", "One tap", "Out"]} states={tapped ? ["passed", "passed", "passed"] : ["passed", "current", "todo"]} />
          {tapped ? (
            <button className="tonal" type="button" onClick={() => setTapped(false)}>
              Reset
            </button>
          ) : (
            <button className="solid" type="button" onClick={() => setTapped(true)}>
              Accept
            </button>
          )}
        </div>
      </section>
      <Receipt
        said={said}
        now={now}
        against={tapped ? said : undefined}
        saidLabel={tapped ? "Tapped yes to" : "Announced"}
        compare={tapped ? "ne" : "wait"}
        end={tapped ? <span className="tag fail">nothing checked it</span> : <span className="tag dash">waiting for one tap</span>}
      />
    </div>
  );
}

function ProofRow({ label, children, measured = true }: { label: string; children: ReactNode; measured?: boolean }) {
  return (
    <div className={measured ? "proof-row" : "proof-row is-empty"}>
      <dt>{label}</dt>
      <dd className="mono">{children}</dd>
    </div>
  );
}

function ProofView({
  gate,
  verify,
  auditExport,
  timeline,
  meter,
  economics,
  governance,
  replays,
}: {
  gate: Gate | null;
  verify: Verify | null;
  auditExport: AuditExport | null;
  timeline: Timeline | null;
  meter: Meter | null;
  economics: Economics | null;
  governance: Governance | null;
  replays: Replay[];
}) {
  const lines = useMemo(() => (gate ? conversation(gate, replays) : []), [gate, replays]);
  if (!gate) return <p className="empty">No gate selected.</p>;
  const sink = verify?.sink ?? auditExport?.sink;
  const ids = sink?.integrated ? (sink.insert_ids ?? []) : [];
  const sinkOn = ids.length > 0 || auditExport?.sink?.integrated === true;
  const main = timeline?.main && timeline.main.n > 0 && timeline.main.median_ms != null ? timeline.main : null;
  const cost = meter?.per_decision;
  const priced = typeof cost?.usd === "number" && (cost?.n ?? 0) > 0;
  const source = gate.package_source;
  const lastHash = [...(gate.audit_events ?? [])].pop()?.hash;
  const chainRow = (
    <ProofRow label="Chain verify" measured={Boolean(verify?.result)}>
      {verify?.result ? (
        <>
          <span className={verify.result === "ok" ? "ok" : "bad"}>
            <Icon name={verify.result === "ok" ? "check" : "cross"} size={13} width={1.9} />
            {verify.result}
          </span>
          {verify.result === "broken" && verify.broken_at != null ? ` at event ${verify.broken_at}` : ""} · {verify.chain_count ?? 0} events re-walked ·{" "}
          {verify.gate_events ?? 0} on this gate
        </>
      ) : (
        "not run"
      )}
    </ProofRow>
  );
  const logRow = (
    <ProofRow label="Cloud Logging" measured={ids.length > 0}>
      {ids.length ? (
        <>
          {ids.length} entries · insertId {ids.slice(-2).map((id) => id.slice(0, 12)).join(", ")}
          {sink?.log_name ? <span className="sub">{sink.log_name}</span> : null}
        </>
      ) : (
        <>off in this run{sink?.sink ? <span className="sub">sink: {sink.sink}</span> : null}</>
      )}
    </ProofRow>
  );
  return (
    <div className="proof">
      <header className="page-head">
        <h1 id="proof-title">{ids.length ? "Don’t check our word. Check the log." : "Don’t check our word. Check the chain."}</h1>
        <p className="mono">
          {gate.repo} · {gate.id}
        </p>
      </header>
      <div className="proof-grid">
        <section className="pane glass strong" aria-labelledby="proof-title">
          <dl className="proof-list">
            {ids.length ? logRow : chainRow}
            {ids.length ? chainRow : null}
            <ProofRow label="Voice latency" measured={Boolean(main)}>
              {main ? (
                <>
                  median {Math.round(main.median_ms ?? 0)} ms · p95 {main.p95_ms == null ? "not measured" : `${Math.round(main.p95_ms)} ms`} · n={main.n}
                  <span className="sub">
                    {main.source}
                    {main.measured_by ? ` · ${main.measured_by}` : ""}
                  </span>
                </>
              ) : (
                "not measured"
              )}
            </ProofRow>
            <ProofRow label="Cost per decision" measured={priced}>
              {priced ? (
                <>
                  ${cost?.usd?.toFixed(4)} · n={cost?.n}
                  <span className="sub">list price read {cost?.read_on ?? "date unknown"} · not a bill</span>
                </>
              ) : (
                "not measured"
              )}
            </ProofRow>
            <ProofRow label="Package data" measured={Boolean(source?.chip)}>
              {source?.chip ? (
                <>
                  {source.chip} · {source.package || gate.package}
                  <span className="sub">{source.read_at ? `read ${source.read_at}` : source.kind === "fixture" ? "fixture file, no registry read" : "read time not recorded"}</span>
                </>
              ) : (
                "not recorded"
              )}
            </ProofRow>
            <ProofRow label="Last entry" measured={Boolean(lastHash)}>
              {lastHash ? lastHash.slice(0, 16) : "none"}
            </ProofRow>
            {ids.length ? null : logRow}
          </dl>
          <p className="proof-links">
            <a className="link mono" href={apiUrl(`/api/v1/gates/${gate.id}/audit-verify`)} target="_blank" rel="noreferrer">
              audit-verify
            </a>
            <a className="link mono" href={apiUrl(`/api/v1/gates/${gate.id}/audit-export`)} target="_blank" rel="noreferrer">
              audit-export
            </a>
            <a className="link mono" href={apiUrl(`/api/v1/gates/${gate.id}/compliance-report?format=md`)}>
              compliance report
            </a>
          </p>
        </section>

        <section className="pane glass strong" aria-labelledby="log-title">
          <h2 id="log-title" className="pane-title">
            Record <span className="mono">{gate.chain?.count ?? gate.audit_events?.length ?? 0} events</span>
          </h2>
          <ul className="events">
            {recentEvents(gate, 8).map((event) => {
              const label = auditLabel(event);
              return (
                <li className={`event ev-${label.tone}`} key={`${event.hash}-${event.kind}`}>
                  <i className="sdot" aria-hidden="true" />
                  <span className="event-name">{label.text}</span>
                  <span className="mono hash-s">{event.hash.slice(0, 8)}</span>
                </li>
              );
            })}
          </ul>
        </section>

        <section className="pane glass strong wide" aria-labelledby="talk-title">
          <h2 id="talk-title" className="pane-title">
            Conversation <span className="pane-rule">The model asks and relays. Only the Ship Gate check binds a yes.</span>
          </h2>
          {lines.length === 0 ? <p className="quiet">No words yet.</p> : <ConversationLines lines={lines} />}
        </section>

        <details className="pane glass strong wide more-details">
          <summary>Timing, findings, governance and economics</summary>
          <div className="details-grid">
            <section className="block">
              <h3>Findings</h3>
              {(gate.findings ?? []).length === 0 ? (
                <p className="quiet">None on this build.</p>
              ) : (
                <ul className="plain">
                  {(gate.findings ?? []).map((finding, index) => (
                    <li key={`${finding.rule_id}-${index}`}>
                      {findingChip(finding) ? <strong>{findingChip(finding)}. </strong> : null}
                      {finding.summary}
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="block">
              <h3>Timing</h3>
              <dl className="kv">
                {Object.values(timeline?.sources ?? {}).map((row) => (
                  <div key={row.source}>
                    <dt className="mono">{row.source}</dt>
                    <dd className="mono">
                      {row.n > 0 && row.median_ms != null
                        ? `median ${Math.round(row.median_ms)} ms, p95 ${row.p95_ms == null ? "not measured" : Math.round(row.p95_ms)} ms, n=${row.n}`
                        : "not measured"}
                    </dd>
                  </div>
                ))}
              </dl>
              <p>{priced ? `Cost: $${cost?.usd?.toFixed(6)} per decision, n=${cost?.n}. ${cost?.source ?? ""}.` : "Cost: no measured run yet"}</p>
              <p className="quiet">
                {String(gate.latency?.cohort ?? "no cohort")} · {String(gate.latency?.provider_label ?? "unlabeled")} · live_gemini {String(gate.latency?.live_gemini ?? false)}.{" "}
                {"Not live Gemini Live latency unless the cohort is live-gemini."}
              </p>
              <p className="quiet">scan_ms includes npm test and npm pack, because timing starts at the build.</p>
              <dl className="kv">
                {SEGMENTS.map((key) => (
                  <div key={key}>
                    <dt className="mono">
                      {key}
                      {key === "human_turn_ms" && gate.latency?.cohort === "local-scripted-fake" ? " · scripted delay, not a person" : ""}
                    </dt>
                    <dd className="mono">{gate.latency?.[key] == null ? "not measured" : `${String(gate.latency?.[key])} ms`}</dd>
                  </div>
                ))}
              </dl>
            </section>

            <section className="block">
              <h3>Governance</h3>
              <dl className="kv">
                <div>
                  <dt>{governance?.label ?? auditExport?.jsonPayload?.label ?? "Gemini Enterprise"}</dt>
                  <dd className="mono">integrated: {String(governance?.integrated ?? auditExport?.jsonPayload?.integrated ?? false)}</dd>
                </div>
                <div>
                  <dt>Rollout record</dt>
                  <dd className="mono">{auditExport?.jsonPayload?.approveRollout?.id || "none yet"}</dd>
                </div>
                <div>
                  <dt>Cloud Logging audit sink</dt>
                  <dd className="mono">{sinkOn ? `integrated · ${ids.length} entries` : "not integrated"}</dd>
                </div>
                <div>
                  <dt>Audit entry</dt>
                  <dd className="mono">{auditExport?.insertId || "local chain only"}</dd>
                </div>
              </dl>
            </section>

            <section className="block">
              <h3>
                Unit economics <span className="tag dash">ASSUMPTION</span>
              </h3>
              {economics?.result ? (
                <dl className="kv">
                  <div>
                    <dt>Monthly total</dt>
                    <dd className="mono">${economics.result.monthly_total_usd}</dd>
                  </div>
                  <div>
                    <dt>Per developer</dt>
                    <dd className="mono">${economics.result.per_dev_usd}</dd>
                  </div>
                  {(economics.assumptions ?? []).map((row) => (
                    <div key={row.name}>
                      <dt>{row.name}</dt>
                      <dd className="mono">{row.value}</dd>
                    </div>
                  ))}
                </dl>
              ) : (
                <p className="quiet">Not loaded.</p>
              )}
            </section>

            <section className="block">
              <h3>Release record</h3>
              <dl className="kv">
                <div>
                  <dt>Digest</dt>
                  <dd className="mono">{(gate.image_digest || gate.artefact_sha256 || "none").slice(0, 16)}</dd>
                </div>
                <div>
                  <dt>Reviewer</dt>
                  <dd className="mono">{gate.review_record?.reviewer?.verdict ?? gate.reviewer?.verdict ?? "waiting"}</dd>
                </div>
                <div>
                  <dt>Risk</dt>
                  <dd className="mono">{gate.review_record?.risk_level ?? gate.tier?.tier ?? "not recorded"}</dd>
                </div>
                <div>
                  <dt>Attestation</dt>
                  <dd className="mono">
                    {gate.attestation?.transport || "not built"} · sent {String(gate.attestation?.sent ?? false)}
                  </dd>
                </div>
              </dl>
            </section>
          </div>
        </details>
      </div>
    </div>
  );
}

function stateClass(gate: Gate | null): string {
  if (!gate) return "";
  const tone = flapFor(gate).tone;
  return tone === "plain" ? "" : ` s-${tone}`;
}

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [offline, setOffline] = useState(false);
  const [loading, setLoading] = useState(true);
  const [gates, setGates] = useState<Gate[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<Gate | null>(null);
  const [replays, setReplays] = useState<Replay[]>([]);
  const [timeline, setTimeline] = useState<Timeline | null>(null);
  const [meter, setMeter] = useState<Meter | null>(null);
  const [economics, setEconomics] = useState<Economics | null>(null);
  const [governance, setGovernance] = useState<Governance | null>(null);
  const [auditExport, setAuditExport] = useState<AuditExport | null>(null);
  const [verify, setVerify] = useState<Verify | null>(null);
  const [releaseLines, setReleaseLines] = useState<ReleaseLine[]>([]);
  const [line, setLine] = useState("ship demo-payments");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ text: string; tone: "ok" | "bad" } | null>(null);
  const [view, setView] = useState<View>(() => {
    const asked = new URLSearchParams(window.location.search).get("view");
    return VIEWS.some((item) => item.id === asked) ? (asked as View) : "board";
  });
  const [now, setNow] = useState(() => Date.now());
  const [focus, setFocus] = useState(() => flagFromUrl("focus"));
  const [tourOpen, setTourOpen] = useState(() => flagFromUrl("tour"));
  const [showAll, setShowAll] = useState(false);
  const [sandboxOpen, setSandboxOpen] = useState(() => flagFromUrl("sandbox"));
  const [chain, setChain] = useState<Chain | null>(null);

  function toggleFocus() {
    setFocus((current) => {
      setUrlFlag("focus", !current);
      return !current;
    });
  }

  function openTour() {
    setTourOpen(true);
    setFocus(false);
    setUrlFlag("focus", false);
    setUrlFlag("tour", true);
    setView("board");
  }

  const closeTour = useCallback(() => {
    setTourOpen(false);
    setUrlFlag("tour", false);
  }, []);

  const selectFromTour = useCallback((gateId: string) => {
    setSelected(gateId);
    setView("board");
  }, []);

  const showFromTour = useCallback((next: "proof" | "judges") => setView(next), []);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const refreshList = useCallback(async () => {
    try {
      const [healthBody, list] = await Promise.all([readHealth(), readJson<{ gates: Gate[]; chain?: Chain }>("/api/v1/gates")]);
      setHealth(healthBody);
      const ordered = newestFirst(Array.isArray(list.gates) ? list.gates : []);
      setGates(ordered);
      setChain(list.chain ?? null);
      setOffline(false);
      const linked = new URLSearchParams(window.location.search).get("gate");
      setSelected((current) =>
        current && ordered.some((gate) => gate.id === current)
          ? current
          : linked && ordered.some((gate) => gate.id === linked)
            ? linked
            : (ordered[0]?.id ?? null),
      );
    } catch {
      setOffline(true);
    } finally {
      setLoading(false);
    }
    const side = await Promise.allSettled([
      readJson<Timeline>("/api/v1/latency/decisions"),
      readJson<Meter>("/api/v1/cost?releases_per_month=100"),
    ]);
    if (side[0].status === "fulfilled") setTimeline(side[0].value);
    if (side[1].status === "fulfilled") setMeter(side[1].value);
  }, []);

  useEffect(() => {
    void refreshList();
    const timer = window.setInterval(() => void refreshList(), 2000);
    void readJson<Economics>("/api/v1/economics").then(setEconomics, () => undefined);
    void readJson<Governance>("/api/v1/governance/enterprise").then(setGovernance, () => undefined);
    void readJson<{ lines?: ReleaseLine[] }>("/api/v1/release-lines").then(
      (body) => setReleaseLines(Array.isArray(body.lines) ? body.lines : []),
      () => undefined,
    );
    return () => window.clearInterval(timer);
  }, [refreshList]);

  useEffect(() => {
    if (!selected) {
      setDetail(null);
      return;
    }
    let stop = false;
    const pull = async () => {
      try {
        const gate = await readJson<Gate>(`/api/v1/gates/${selected}`);
        if (stop) return;
        setDetail(gate);
        if (needsReplays(gate)) {
          const body = await readJson<{ replays?: Replay[] }>(`/api/v1/gates/${selected}/replays`).catch(() => null);
          if (!stop) setReplays(Array.isArray(body?.replays) ? body.replays : []);
        } else {
          setReplays([]);
        }
        const exported = await readJson<AuditExport>(`/api/v1/gates/${selected}/audit-export`).catch(() => null);
        if (!stop) setAuditExport(exported);
        const verified = await readJson<Verify>(`/api/v1/gates/${selected}/audit-verify`).catch(() => null);
        if (!stop) setVerify(verified);
      } catch {
        /* The list poll owns the offline state. */
      }
    };
    void pull();
    const timer = window.setInterval(() => void pull(), 2000);
    let socket: WebSocket | null = null;
    try {
      socket = new WebSocket(wsUrl(`/ws/console/${selected}`));
      socket.onmessage = (event) => {
        try {
          const message = JSON.parse(String(event.data)) as { gate?: Gate };
          if (message.gate && message.gate.id === selected) setDetail(message.gate);
        } catch {
          /* Ignore a frame that is not JSON. */
        }
      };
    } catch {
      socket = null;
    }
    return () => {
      stop = true;
      window.clearInterval(timer);
      socket?.close();
    };
  }, [selected]);

  async function openLine(text: string): Promise<string | null> {
    setBusy(true);
    setNotice(null);
    try {
      const result = await postJson<{ gate_id?: string; gate?: { id?: string }; automatic?: boolean; detail?: string }>("/api/v1/talk", { text });
      if (!result.ok) {
        setNotice({
          text:
            result.status === 400
              ? "Unknown line. Try demo-payments."
              : result.status === 429
                ? result.body?.detail || "Too many requests from this address. Wait a minute."
                : "The gate did not open. Nothing moved.",
          tone: "bad",
        });
        return null;
      }
      const id = result.body?.gate_id ?? result.body?.gate?.id;
      if (id) setSelected(id);
      setSandboxOpen(false);
      setNotice(
        result.body?.automatic
          ? { text: "Shape check passed. Canary ring only. No phone page.", tone: "ok" }
          : { text: "Held. The phone was paged.", tone: "ok" },
      );
      setView("board");
      await refreshList();
      return id ?? null;
    } catch {
      setNotice({ text: "Gate API unreachable. Nothing moved.", tone: "bad" });
      return null;
    } finally {
      setBusy(false);
    }
  }

  function askPhone(event: FormEvent) {
    event.preventDefault();
    void openLine(line);
  }

  async function act(gateId: string | null, kind: "stop" | "pause") {
    if (!gateId) return;
    setBusy(true);
    try {
      const result = await postJson(`/api/v1/gates/${gateId}/${kind}`);
      setNotice(
        result.ok
          ? { text: kind === "stop" ? "Stopped. Phone asked why." : "Paused. Phone asked why.", tone: "ok" }
          : { text: "The desk could not reach that gate.", tone: "bad" },
      );
      setSelected(gateId);
      await refreshList();
    } catch {
      setNotice({ text: "Gate API unreachable.", tone: "bad" });
    } finally {
      setBusy(false);
    }
  }

  async function flipBit(target: string | null = selected): Promise<FlipResult> {
    if (!target) return { ok: false, status: 0, text: "No gate selected." };
    setBusy(true);
    let out: FlipResult;
    try {
      const result = await postJson<{ recomputed?: string; detail?: string }>(`/api/v1/gates/${target}/fixture/flip-artefact-bit`, undefined, demoKeyHeader());
      out = result.ok
        ? { ok: true, status: result.status, text: `As a test, one bit flipped. Build is now ${String(result.body?.recomputed ?? "").slice(0, 8)}.` }
        : result.status === 403 || result.status === 401 || result.status === 404
          ? { ok: false, status: result.status, text: "Owner-only on the public link; watch the video." }
          : result.status === 429
            ? { ok: false, status: result.status, text: result.body?.detail || "Too many requests from this address. Wait a minute." }
            : { ok: false, status: result.status, text: "The flip did not happen. Nothing changed." };
      setNotice({ text: out.text, tone: "bad" });
      await refreshList();
    } catch {
      out = { ok: false, status: 0, text: "Gate API unreachable." };
      setNotice({ text: out.text, tone: "bad" });
    } finally {
      setBusy(false);
    }
    return out;
  }

  function pick(id: string) {
    setSelected(id);
    setSandboxOpen(false);
  }

  const listed = gates.find((gate) => gate.id === selected) ?? null;
  const shown = detail && detail.id === selected ? detail : listed;
  /* Main view: real voice only (gemini-live, then device). Scripted runs never show there. */
  const voice = timeline?.main && timeline.main.n > 0 && timeline.main.median_ms != null ? timeline.main : null;
  const demoLine = releaseLines.find((row) => row.line === line.trim().toLowerCase());
  const releaseHint = demoLine?.package
    ? `${demoLine.package} · ${demoLine.data === "live npm" ? "live npm read" : "fixture data"}`
    : health?.registry_live
      ? `${health.demo_package || "esbuild"} · live npm read`
      : "";

  const videoUrl = health?.video_url || VIDEO_URL;
  const flap = shown ? flapFor(shown) : null;
  const callOpen = Boolean(shown && flap?.tone === "held" && !["stopped", "paused"].includes(shown.status));
  const sandboxState = shown?.sandbox?.state;
  const sandboxShown = Boolean(sandboxState) && (sandboxOpen || sandboxState === "running");
  const replica = view === "replica";
  const dockShown = !(view === "replica" || view === "judges");
  const tryChip =
    tourOpen || focus || gates.length === 0 ? null : (
      <div className="echip glass strong sm try">
        <span className="k">New here</span>
        <span className="m">Five steps, about two minutes.</span>
        <button type="button" className="solid small" onClick={openTour}>
          Try it
        </button>
      </div>
    );

  let board: ReactNode;
  if (loading) {
    board = (
      <EmptyCall>
        <p className="empty">Reading the board.</p>
      </EmptyCall>
    );
  } else if (offline) {
    board = (
      <EmptyCall>
        <p className="empty">Gate API unreachable. Nothing is released.</p>
        <button className="tonal" type="button" onClick={() => void refreshList()}>
          Retry
        </button>
      </EmptyCall>
    );
  } else if (!shown) {
    board = (
      <EmptyCall>
        <p className="empty-title">No release on the line.</p>
        {tourOpen ? <p className="empty">Start a release in the tour.</p> : <Intro videoUrl={videoUrl} onTry={openTour} />}
      </EmptyCall>
    );
  } else {
    board = (
      <>
        {sandboxShown && shown.sandbox ? <CallBar gate={shown} onBack={() => setSandboxOpen(false)} /> : <CallObject gate={shown} />}
        {sandboxShown && shown.sandbox ? (
          <SandboxPanel view={shown.sandbox} />
        ) : (
          <>
            <GateReceipt gate={shown} />
            {shown?.sandbox?.state ? <SandboxTicker view={shown.sandbox} onOpen={() => setSandboxOpen(true)} /> : null}
          </>
        )}
      </>
    );
  }

  return (
    <div className={`console${focus ? " is-focus" : ""}${tourOpen ? " has-tour" : ""}${view === "board" ? stateClass(shown) : ""}`}>
      <div className="ground" aria-hidden="true">
        <i className="orb b" />
        <i className="orb a" />
        <i className="grain" />
      </div>

      <header className="top">
        <div className="brand">
          <b>Ship Gate</b>
          <Honesty gate={replica ? null : shown} health={health} replica={replica} />
        </div>
        <nav className="tabs glass sm" aria-label="View">
          {VIEWS.map((item) => (
            <button key={item.id} type="button" className="view-tab" aria-current={view === item.id ? "page" : undefined} onClick={() => setView(item.id)}>
              {item.label}
            </button>
          ))}
          <button type="button" className="view-tab focus-toggle" aria-pressed={focus} onClick={toggleFocus} title="One call, big, for screen recording. Also ?focus=1">
            Focus
          </button>
        </nav>
        <div className="topright">
          <span className="watch">
            <Icon name="eye" />
            Desk view (cannot release)
          </span>
          <ReplayMenu lines={releaseLines} disabled={busy || offline} onRun={(text) => void openLine(text)} />
        </div>
      </header>

      {tourOpen ? (
        <Tour
          health={health}
          gates={gates}
          loaded={!loading && !offline}
          detail={detail}
          onClose={closeTour}
          onOpenRelease={() => openLine(TOUR_LINE)}
          onFlip={(gateId) => flipBit(gateId)}
          onSelect={selectFromTour}
          onShowView={showFromTour}
        />
      ) : null}

      {view === "approvers" ? (
        <main className="stage page">
          <ApproversView focusGateId={selected} />
        </main>
      ) : view === "proof" ? (
        <main className="stage page">
          <ProofView
            gate={shown}
            verify={verify}
            auditExport={auditExport}
            timeline={timeline}
            meter={meter}
            economics={economics}
            governance={governance}
            replays={replays}
          />
        </main>
      ) : view === "replica" ? (
        <main className="stage">
          <ReplicaView base={shown} />
        </main>
      ) : view === "judges" ? (
        <main className="stage page">
          <JudgesView gates={gates} selected={shown} timeline={timeline} meter={meter} economics={economics} compact={focus} />
        </main>
      ) : (
        <main className={`stage${sandboxShown ? " has-sandbox" : ""}`} aria-label="Board">
          {board}
          {focus || loading || offline ? null : (
            <Edges
              gate={shown}
              gates={gates}
              health={health}
              voice={voice}
              selected={selected}
              showAll={showAll}
              onShowAll={() => setShowAll((value) => !value)}
              onSelect={pick}
              onLog={() => setView("proof")}
              tryIt={tryChip}
            />
          )}
        </main>
      )}

      {view === "board" && !focus ? (
        <div className="leftfoot">
          <p className={`notice glass strong sm${notice ? "" : " is-empty"}${notice?.tone === "bad" ? " is-bad" : ""}`} role="status" aria-live="polite">
            {notice ? <i className="sdot" aria-hidden="true" /> : null}
            {notice?.text ?? ""}
          </p>
          <form className="line-in glass strong sm" onSubmit={askPhone} data-tour="start">
            <label className="vh" htmlFor="release-line">
              Release line
            </label>
            <input
              id="release-line"
              className="release-input mono"
              value={line}
              onChange={(event) => setLine(event.target.value)}
              autoComplete="off"
              spellCheck={false}
              aria-describedby="release-hint"
            />
            <button className="solid" type="submit" disabled={busy || offline || !line.trim()}>
              <Icon name="phone" />
              Ask the phone
            </button>
          </form>
          <span id="release-hint" className="release-hint mono">
            {releaseHint}
          </span>
        </div>
      ) : null}

      {dockShown ? (
        <footer className="dock">
          <div className="callpill glass strong sm" role="group" aria-label="Desk controls">
            <button className="cbtn stop" type="button" disabled={!selected || busy || offline} onClick={() => void act(selected, "stop")}>
              <Icon name="stop" />
              Stop
            </button>
            <div className="timer" aria-label="Call time">
              <b>{shown ? runClock(shown, now) : "--:--"}</b>
              <small>{!shown ? "no call" : callOpen ? `on call · turn ${turnCount(shown)}` : "ended"}</small>
            </div>
            <button className="cbtn" type="button" disabled={!selected || busy || offline} onClick={() => void act(selected, "pause")}>
              <Icon name="pause" />
              Pause
            </button>
          </div>
          {view === "board" && health?.fixture_mutation_enabled === true ? (
            <button className="flip" type="button" disabled={!selected || busy || offline} onClick={() => void flipBit()} data-tour="flip">
              Demo: flip one bit
            </button>
          ) : null}
        </footer>
      ) : null}
      {dockShown ? (
        <p className="corner mono">
          Stop and Pause both ask the approver why.
          {chain?.ok === false ? <span className="is-fail"> Chain needs a look.</span> : null}
        </p>
      ) : null}
    </div>
  );
}
