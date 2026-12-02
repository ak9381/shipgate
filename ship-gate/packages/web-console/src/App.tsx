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
  routeSteps,
  runClock,
  runMode,
  stateLine,
  turnCount,
  type Flap,
  type Gate,
  type Replay,
  type Tone,
} from "./derive";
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

const BOARD_ROWS = 6;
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

function Intro({ videoUrl, onTry }: { videoUrl: string; onTry: () => void }) {
  return (
    <section className="intro" aria-label="What this is">
      <p className="intro-line">Ship Gate holds a release until the approver says why, out loud, and binds their yes to the exact build.</p>
      <div className="intro-actions">
        <button type="button" className="btn btn-primary" onClick={onTry}>
          Try it
        </button>
        {videoUrl ? (
          <a className="link intro-video" href={videoUrl} target="_blank" rel="noreferrer">
            Watch the 90 s video
          </a>
        ) : null}
      </div>
    </section>
  );
}

function newestFirst(gates: Gate[]): Gate[] {
  return [...gates].sort((a, b) => String(b.created_at ?? "").localeCompare(String(a.created_at ?? "")));
}

function groups(hex: string): string {
  return (hex.replace(/^sha256:/, "").slice(0, 12).match(/.{1,4}/g) ?? []).join(" ");
}

function Digest({ gate, saidLabel }: { gate: Gate; saidLabel?: string }) {
  const said = gate.artefact_sha256 ?? "";
  const now = gate.recomputed_sha256 || said;
  const differ = digestsDiffer(gate);
  const saidText = groups(said);
  const nowText = groups(now);
  return (
    <span className="digest">
      <span className="digest-line">
        <span className="digest-label">{saidLabel ?? (goBound(gate) ? "said yes to" : "announced")}</span>
        <span className="mono">{saidText || "none"}</span>
      </span>
      <span className="digest-line">
        <span className="digest-label">build now</span>
        <span className="mono">
          {differ
            ? nowText.split("").map((char, index) =>
                char !== saidText[index] ? (
                  <mark className="diff" key={index}>
                    {char}
                  </mark>
                ) : (
                  <span key={index}>{char}</span>
                ),
              )
            : nowText || "none"}
        </span>
      </span>
    </span>
  );
}

/* One departure row. The replica uses the same row so "without" and "with" share one layout. */
function BoardRow({
  gate,
  selected,
  onSelect,
  flap,
  state,
  note,
  saidLabel,
  action,
  route,
}: {
  gate: Gate;
  selected: boolean;
  onSelect?: () => void;
  flap?: { word: Flap; tone: Tone };
  state?: ReactNode;
  note?: string;
  saidLabel?: string;
  action?: ReactNode;
  route?: ReactNode;
}) {
  const shownFlap = flap ?? flapFor(gate);
  const code = flap ? null : refusalCode(gate);
  const chips = findingChips(gate);
  /* Certainty comes from speech timing. A typed answer has none, so the board shows no band. */
  const typedAnswer = (gate.audit_events ?? []).some((event) => event.kind === "voice.typed");
  const band = typedAnswer ? null : certaintyWord(gate.signals);
  const auto = !flap && isAuto(gate);
  /* The board carries only a check's own headline, and only while it matters (held, blocked or auto). */
  const why = note ?? ((gate.headline || gate.tier?.reason) && (shownFlap.tone === "held" || auto || gate.status === "blocked") ? plainWhy(gate) : "");
  return (
    <article className={`row row-${shownFlap.tone}${selected ? " is-selected" : ""}`}>
      <div className="cell cell-service">
        {onSelect ? (
          <button className="service" type="button" aria-pressed={selected} onClick={onSelect}>
            {gate.repo}
          </button>
        ) : (
          <span className="service">{gate.repo}</span>
        )}
      </div>
      <div className="cell cell-change">
        {gate.change_kind ? <span className="kind mono">{gate.change_kind}</span> : null}
        <span className="mono change">
          {gate.package || gate.kind || "change"} {gate.ref && !gate.ref.startsWith("refs/") ? gate.ref : ""}
        </span>
        {chips.length && !gate.headline ? (
          <span className="finding-chips">
            {chips.map((chip) => (
              <span className="fchip" key={chip}>
                {chip}
              </span>
            ))}
          </span>
        ) : null}
      </div>
      <div className="cell cell-status">
        <span className={`flap-wrap${shownFlap.tone === "refused" ? " struck" : ""}`}>
          <SplitFlap word={shownFlap.word} tone={shownFlap.tone} />
        </span>
        <span className="state">
          {auto ? <span className="auto mono">AUTO · CANARY</span> : null}
          {state ?? stateLine(gate)}
          {code ? <span className="code mono">{code}</span> : null}
          {band ? (
            <span className={`cchip band-${band}`} title="Certainty band from a fixed rule on timing and wording. Not emotion.">
              certainty {band}
            </span>
          ) : null}
        </span>
        {why ? <span className="why">{why}</span> : null}
      </div>
      <div className="cell cell-digest">
        <Digest gate={gate} saidLabel={saidLabel} />
      </div>
      <div className="cell cell-time">
        <span className="mono time">{clock(gate.created_at)}</span>
        {action}
      </div>
      {route ? <div className="row-route">{route}</div> : null}
    </article>
  );
}

function RouteStrip({ gate }: { gate: Gate }) {
  const route = routeSteps(gate);
  return (
    <ol className="route" aria-label="Route" style={{ gridTemplateColumns: `repeat(${route.steps.length}, minmax(0, 1fr))` }}>
      {route.steps.map((step, index) => (
        <li key={step} className={`step step-${route.states[index]}`} aria-current={route.states[index] === "current" ? "step" : undefined}>
          <span className="step-name">{step}</span>
        </li>
      ))}
    </ol>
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
            <span className={`act act-${item.tone ?? "neutral"}`}>{item.act}</span>
            {item.text ? <span className="said">{item.text}</span> : null}
          </span>
          {item.tag ? <span className={`tag mono tag-${item.tone ?? "neutral"}`}>{item.tag}</span> : <span />}
        </li>
      ))}
    </ul>
  );
}

function LabelBar({ gate, health, replica, now }: { gate: Gate | null; health: Health | null; replica: boolean; now: number }) {
  const run = runMode(gate, replica);
  const model = replica ? { text: "no model · one tap", live: false } : modelTruth(gate, health);
  const data = !replica && gate?.package_source?.chip && gate.package_source.kind !== "fixture" ? gate.package_source.chip : null;
  return (
    <div className="labelbar" role="status" aria-label="What is real on this screen">
      <span className={`runmode runmode-${run.mode.replace(" ", "-").toLowerCase()}`}>{run.mode}</span>
      {run.note ? <span className="lb-note">{run.note}</span> : null}
      <span className={`lb-model${model.live ? " is-live" : ""}`} aria-label="Provider">
        {model.text}
      </span>
      {data ? <span className="lb-item">{data}</span> : null}
      <span className="lb-right">
        {!replica && gate ? <span className="lb-item">turn {turnCount(gate)}</span> : null}
        {!replica && gate ? <span className="lb-item lb-clock">run {runClock(gate, now)}</span> : null}
      </span>
    </div>
  );
}

function ReplayMenu({ lines, disabled, onRun }: { lines: ReleaseLine[]; disabled: boolean; onRun: (line: string) => void }) {
  const ref = useRef<HTMLDetailsElement>(null);
  const replays = lines.filter((row) => row.replay);
  if (!replays.length) return null;
  return (
    <details className="replays" ref={ref}>
      <summary>
        Replays <span className="lb-tag">fictional data</span>
      </summary>
      <div className="replay-panel">
        <p className="replay-head">
          <span className="runmode runmode-replay">REPLAY</span> Fictional data. Hover a row for the incident class.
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
  const gate: Gate = {
    id: "replica",
    repo: base?.repo ?? "demo-payments",
    package: base?.package ?? "tzdata-lite",
    ref: base?.ref ?? "",
    change_kind: base?.change_kind,
    status: tapped ? "replica-out" : "replica-held",
    artefact_sha256: said,
    recomputed_sha256: tapped ? rebuiltDigest(said) : said,
    created_at: base?.created_at,
  };
  return (
    <section className="replica" aria-label="Without Ship Gate">
      <p className="replica-note">One tap approval. Simulated. Nothing deployed.</p>
      <section className="board" aria-label="Replica departures">
        <BoardRow
          gate={gate}
          selected
          flap={tapped ? { word: "SHIPPED", tone: "plain" } : { word: "HELD", tone: "held" }}
          state={tapped ? "One tap. Nobody asked why." : "Waiting for one tap."}
          note={tapped ? "A different build went out. Nothing checked it." : ""}
          saidLabel={tapped ? "tapped yes to" : "announced"}
          action={
            tapped ? (
              <button className="btn btn-quiet btn-small" type="button" onClick={() => setTapped(false)}>
                Reset
              </button>
            ) : (
              <button className="btn btn-primary btn-small" type="button" onClick={() => setTapped(true)}>
                Accept
              </button>
            )
          }
        />
      </section>
      <ol className="route route-replica" aria-label="Route">
        <li className="step step-plain">Paged</li>
        <li className={`step ${tapped ? "step-plain" : "step-current"}`}>One tap</li>
        <li className={`step ${tapped ? "step-plain" : "step-todo"}`}>Out</li>
      </ol>
    </section>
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
}: {
  gate: Gate | null;
  verify: Verify | null;
  auditExport: AuditExport | null;
  timeline: Timeline | null;
  meter: Meter | null;
}) {
  if (!gate) return <p className="empty">No gate selected.</p>;
  const sink = verify?.sink ?? auditExport?.sink;
  const ids = sink?.integrated ? (sink.insert_ids ?? []) : [];
  const main = timeline?.main && timeline.main.n > 0 && timeline.main.median_ms != null ? timeline.main : null;
  const cost = meter?.per_decision;
  const priced = typeof cost?.usd === "number" && (cost?.n ?? 0) > 0;
  const source = gate.package_source;
  const lastHash = [...(gate.audit_events ?? [])].pop()?.hash;
  const chainRow = (
    <ProofRow label="Chain verify" measured={Boolean(verify?.result)}>
      {verify?.result ? (
        <>
          <span className={verify.result === "ok" ? "ok" : "bad"}>{verify.result}</span>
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
    <section className="proof" aria-labelledby="proof-title">
      <h2 id="proof-title" className="proof-title">
        {ids.length ? "Don’t check our word. Check the log." : "Don’t check our word. Check the chain."}
      </h2>
      <p className="proof-sub mono">
        {gate.repo} · {gate.id}
      </p>
      <dl className="proof-list">
        {ids.length ? logRow : chainRow}
        {ids.length ? chainRow : null}
        <ProofRow label="Voice latency" measured={Boolean(main)}>
          {main ? (
            <>
              median {Math.round(main.median_ms ?? 0)} ms · p95 {main.p95_ms == null ? "not measured" : `${Math.round(main.p95_ms)} ms`} · n={main.n}
              <span className="sub">{main.source}{main.measured_by ? ` · ${main.measured_by}` : ""}</span>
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
      </p>
    </section>
  );
}

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [offline, setOffline] = useState(false);
  const [loading, setLoading] = useState(true);
  const [gates, setGates] = useState<Gate[]>([]);
  const [chain, setChain] = useState<Chain | null>(null);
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

  const listed = gates.find((gate) => gate.id === selected) ?? null;
  const shown = detail && detail.id === selected ? detail : listed;
  /* Newest first. The selected gate always stays on the board, even when it is older than the first six. */
  const firstSix = gates.slice(0, BOARD_ROWS);
  const baseRows = showAll ? gates : shown && !firstSix.some((gate) => gate.id === shown.id) ? [...firstSix, shown] : firstSix;
  const rows = baseRows.map((gate) => (shown && gate.id === shown.id ? shown : gate));
  const hiddenCount = gates.length - rows.length;
  const lines = useMemo(() => (shown ? conversation(shown, replays) : []), [shown, replays]);
  /* Main view: real voice only (gemini-live, then device). Scripted runs never show there. */
  const voice = timeline?.main && timeline.main.n > 0 && timeline.main.median_ms != null ? timeline.main : null;
  const perDecision = meter?.per_decision;
  const priced = typeof perDecision?.usd === "number" && (perDecision?.n ?? 0) > 0;
  const sinkOn = auditExport?.sink?.integrated === true || verify?.sink?.integrated === true;
  const demoLine = releaseLines.find((row) => row.line === line.trim().toLowerCase());
  const releaseHint = demoLine?.package
    ? `${demoLine.package} · ${demoLine.data === "live npm" ? "live npm read" : "fixture data"}`
    : health?.registry_live
      ? `${health.demo_package || "esbuild"} · live npm read`
      : "";
  const focusRows = focus && shown ? [shown] : rows;
  /* Focus mode: the last three lines. The row already shows why it is held, so the line does not repeat it. */
  const rowWhy = shown ? plainWhy(shown) : "";
  const shownLines = focus ? lines.slice(-3).map((item) => (item.text && item.text === rowWhy ? { ...item, text: undefined } : item)) : lines;

  const videoUrl = health?.video_url || VIDEO_URL;
  const showIntro = !tourOpen && !focus && view === "board" && !flagFromUrl("gate");

  return (
    <div className={`console${focus ? " is-focus" : ""}${tourOpen ? " has-tour" : ""}`}>
      <LabelBar gate={view === "replica" ? null : shown} health={health} replica={view === "replica"} now={now} />
      <header className="topbar">
        <span className="brand">Ship Gate</span>
        <nav className="views" aria-label="View">
          {VIEWS.map((item) => (
            <button key={item.id} type="button" className="view-tab" aria-pressed={view === item.id} onClick={() => setView(item.id)}>
              {item.label}
            </button>
          ))}
        </nav>
        <button type="button" className="focus-toggle" aria-pressed={focus} onClick={toggleFocus} title="One row, big, for screen recording. Also ?focus=1">
          Focus
        </button>
        {focus ? null : <span className="watch">Desk view (cannot release)</span>}
        {tourOpen || focus || (showIntro && gates.length === 0) ? null : (
          <button type="button" className="btn btn-primary btn-small try-it" onClick={openTour}>
            Try it
          </button>
        )}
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
        <main className="main">
          <ApproversView focusGateId={selected} />
        </main>
      ) : view === "proof" ? (
        <main className="main">
          <ProofView gate={shown} verify={verify} auditExport={auditExport} timeline={timeline} meter={meter} />
        </main>
      ) : view === "replica" ? (
        <main className="main">
          <ReplicaView base={shown} />
        </main>
      ) : view === "judges" ? (
        <main className="main">
          <JudgesView gates={gates} selected={shown} timeline={timeline} meter={meter} economics={economics} compact={focus} />
        </main>
      ) : (
      <main className="main">
        {focus ? null : (
          <>
            {showIntro ? <Intro videoUrl={videoUrl} onTry={openTour} /> : null}
            <div className="launch" data-tour="start">
              <form className="release" onSubmit={askPhone}>
                <label className="release-label" htmlFor="release-line">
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
                <button className="btn btn-primary" type="submit" disabled={busy || offline || !line.trim()}>
                  Ask the phone
                </button>
                <span id="release-hint" className="release-hint mono">
                  {releaseHint}
                </span>
              </form>
              <ReplayMenu lines={releaseLines} disabled={busy || offline} onRun={(text) => void openLine(text)} />
            </div>
            <p className={`notice ${notice?.tone === "bad" ? "notice-bad" : ""}`} role="status" aria-live="polite">
              {notice?.text ?? ""}
            </p>
          </>
        )}

        {loading ? (
          <p className="empty">Reading the board.</p>
        ) : offline ? (
          <div className="empty empty-offline">
            <span>Gate API unreachable. Nothing is released.</span>
            <button className="btn btn-quiet" type="button" onClick={() => void refreshList()}>
              Retry
            </button>
          </div>
        ) : gates.length === 0 ? (
          <p className="empty">{tourOpen ? "No departures yet. Start a release in the tour." : "No departures yet. Press Try it, or ask the phone to open one."}</p>
        ) : (
          <>
            <section className="board" aria-label="Departures" data-tour="board">
              <div className="board-head" aria-hidden="true">
                <span>Service</span>
                <span>Change</span>
                <span>Status</span>
                <span>Digest</span>
                <span className="right">Time</span>
              </div>
              {focusRows.map((gate) => {
                const flap = flapFor(gate);
                const canReject = flap.tone === "held" && gate.status !== "stopped";
                const isSelected = gate.id === selected;
                return (
                  <BoardRow
                    key={gate.id}
                    gate={gate}
                    selected={isSelected}
                    onSelect={focus ? undefined : () => setSelected(gate.id)}
                    route={isSelected ? <RouteStrip gate={gate} /> : null}
                    action={
                      canReject && !focus ? (
                        <button className="btn btn-reject" type="button" disabled={busy} onClick={() => void act(gate.id, "stop")}>
                          Reject
                        </button>
                      ) : null
                    }
                  />
                );
              })}
              {!focus && (hiddenCount > 0 || showAll) && gates.length > BOARD_ROWS ? (
                <button type="button" className="board-more" aria-expanded={showAll} onClick={() => setShowAll((value) => !value)}>
                  {showAll ? "Show fewer" : `${hiddenCount} more`}
                </button>
              ) : null}
            </section>

            {focus ? (
              <section className="focus-lines" aria-label="Latest conversation">
                {shownLines.length === 0 ? <p className="quiet">No words yet.</p> : <ConversationLines lines={shownLines} />}
              </section>
            ) : (
            <div className="columns">
              <section className="pane" aria-label="Conversation">
                <h2 className="pane-title">
                  Conversation <span className="pane-rule">The model asks and relays. Only the Ship Gate check binds a go.</span>
                </h2>
                {lines.length === 0 ? <p className="quiet">No words yet.</p> : <ConversationLines lines={lines} />}
              </section>

              <aside className="pane pane-side" aria-label="Audit">
                <h2 className="pane-title">
                  Audit{" "}
                  <span className={chain?.ok === false ? "chain chain-bad" : "chain"}>
                    {chain?.ok === false ? "needs a look" : chain ? `intact · ${chain.count ?? 0}` : "loading"}
                  </span>
                  {verify?.result ? (
                    <span className={verify.result === "ok" ? "chain" : "chain chain-bad"}> · verify {verify.result}</span>
                  ) : null}
                  {sinkOn ? <span className="chip chip-sink">Cloud Logging</span> : null}
                </h2>
                <ul className="events">
                  {recentEvents(shown).map((event) => {
                    const label = auditLabel(event);
                    return (
                      <li className="event" key={`${event.hash}-${event.kind}`}>
                        <span className={`event-name ev-${label.tone}`}>{label.text}</span>
                        <span className="mono hash">{event.hash.slice(0, 8)}</span>
                      </li>
                    );
                  })}
                </ul>
                <div className="measure">
                  <span className="measure-label">Voice</span>
                  <span className="mono measure-value">
                    {voice ? (
                      <>
                        {Math.round(voice.median_ms ?? 0)} ms <span className="quiet">n={voice.n} · {voice.source}</span>
                      </>
                    ) : (
                      <span className="quiet">not measured</span>
                    )}
                  </span>
                </div>
                <div className="measure">
                  <span className="measure-label">Per decision</span>
                  <span className="mono measure-value">
                    {priced ? (
                      <>
                        ${perDecision?.usd?.toFixed(4)} <span className="quiet">n={perDecision?.n} · list price {perDecision?.read_on ?? ""}</span>
                      </>
                    ) : (
                      <span className="quiet">not measured</span>
                    )}
                  </span>
                </div>
              </aside>
            </div>
            )}

            {focus ? null : (
              <>
            {shown ? (
              <details className="details">
                <summary>Details</summary>
                <div className="details-grid">
                  <section className="block">
                    <h3>Findings</h3>
                    {(shown.findings ?? []).length === 0 ? (
                      <p className="quiet">None on this build.</p>
                    ) : (
                      <ul className="plain">
                        {(shown.findings ?? []).map((finding, index) => (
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
                    <p>
                      {priced
                        ? `Cost: $${perDecision?.usd?.toFixed(6)} per decision, n=${perDecision?.n}. ${perDecision?.source ?? ""}.`
                        : "Cost: no measured run yet"}
                    </p>
                    <p className="quiet">
                      {String(shown.latency?.cohort ?? "no cohort")} · {String(shown.latency?.provider_label ?? "unlabeled")} · live_gemini{" "}
                      {String(shown.latency?.live_gemini ?? false)}. Not live Gemini Live latency unless the cohort is live-gemini.
                    </p>
                    <p className="quiet">scan_ms includes npm test and npm pack, because timing starts at the build.</p>
                    <dl className="kv">
                      {SEGMENTS.map((key) => (
                        <div key={key}>
                          <dt className="mono">
                            {key}
                            {key === "human_turn_ms" && shown.latency?.cohort === "local-scripted-fake" ? " · scripted delay, not a person" : ""}
                          </dt>
                          <dd className="mono">{shown.latency?.[key] == null ? "not measured" : `${String(shown.latency?.[key])} ms`}</dd>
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
                        <dd className="mono">
                          {sinkOn ? `integrated · ${auditExport?.sink?.insert_ids?.length ?? verify?.sink?.insert_ids?.length ?? 0} entries` : "not integrated"}
                        </dd>
                      </div>
                      <div>
                        <dt>Chain verify</dt>
                        <dd className="mono">
                          {verify?.result ?? "not run"}
                          {verify?.result === "broken" && verify.broken_at != null ? ` at ${verify.broken_at}` : ""}
                        </dd>
                      </div>
                      <div>
                        <dt>Audit entry</dt>
                        <dd className="mono">{auditExport?.insertId || "local chain only"}</dd>
                      </div>
                    </dl>
                  </section>

                  <section className="block">
                    <h3>
                      Unit economics <span className="badge mono">ASSUMPTION</span>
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
                        <dd className="mono">{(shown.image_digest || shown.artefact_sha256 || "none").slice(0, 16)}</dd>
                      </div>
                      <div>
                        <dt>Reviewer</dt>
                        <dd className="mono">{shown.review_record?.reviewer?.verdict ?? shown.reviewer?.verdict ?? "waiting"}</dd>
                      </div>
                      <div>
                        <dt>Risk</dt>
                        <dd className="mono">{shown.review_record?.risk_level ?? shown.tier?.tier ?? "not recorded"}</dd>
                      </div>
                      <div>
                        <dt>Attestation</dt>
                        <dd className="mono">
                          {shown.attestation?.transport || "not built"} · sent {String(shown.attestation?.sent ?? false)}
                        </dd>
                      </div>
                    </dl>
                    <p>
                      <a className="link" href={apiUrl(`/api/v1/gates/${shown.id}/compliance-report?format=md`)}>
                        Compliance report
                      </a>
                    </p>
                  </section>
                </div>
              </details>
            ) : null}
              </>
            )}
          </>
        )}
      </main>
      )}

      {view === "replica" || view === "judges" ? null : (
        <footer className="dock">
          <button className="btn btn-stop" type="button" disabled={!selected || busy || offline} onClick={() => void act(selected, "stop")}>
            Stop
          </button>
          <button className="btn btn-quiet" type="button" disabled={!selected || busy || offline} onClick={() => void act(selected, "pause")}>
            Pause
          </button>
          <span className="dock-note">Stop and Pause both ask the approver why.</span>
          {view === "board" && health?.fixture_mutation_enabled === true ? (
            <button className="btn btn-fixture" type="button" disabled={!selected || busy || offline} onClick={() => void flipBit()} data-tour="flip">
              Demo: flip one bit
            </button>
          ) : null}
        </footer>
      )}
    </div>
  );
}
