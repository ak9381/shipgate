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
type ReleaseLine = { line: string; name: string; change_kind: string; incident_class: string; data: string; replay: boolean };
type View = "board" | "approvers" | "proof" | "replica";

const SEGMENTS = ["scan_ms", "voice_dispatch_ms", "human_turn_ms", "release_commit_ms", "total_e2e_ms"] as const;
const VIEWS: { id: View; label: string }[] = [
  { id: "board", label: "Board" },
  { id: "approvers", label: "Approvers" },
  { id: "proof", label: "Proof" },
  { id: "replica", label: "Replica" },
];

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
}: {
  gate: Gate;
  selected: boolean;
  onSelect?: () => void;
  flap?: { word: Flap; tone: Tone };
  state?: ReactNode;
  note?: string;
  saidLabel?: string;
  action?: ReactNode;
}) {
  const shownFlap = flap ?? flapFor(gate);
  const code = flap ? null : refusalCode(gate);
  const chips = findingChips(gate);
  const band = certaintyWord(gate.signals);
  const auto = !flap && isAuto(gate);
  /* The board carries only a check's own headline, and only while it matters (held, blocked or auto). */
  const why = note ?? (gate.headline && (shownFlap.tone === "held" || auto || gate.status === "blocked") ? plainWhy(gate) : "");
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
            <span className={`cchip band-${band}`} title="Certainty band, fixed rule. Not emotion." aria-label={`certainty ${band}`}>
              {band}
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
    </article>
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
      <span className={`lb-model${model.live ? " is-live" : ""}`}>{model.text}</span>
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
          <span className="runmode runmode-replay">REPLAY</span> Fictional data. Built to catch the moment when:
        </p>
        <ul className="replay-list">
          {replays.map((row) => (
            <li key={row.line} className="replay-row">
              <button
                type="button"
                className="replay-run"
                disabled={disabled}
                onClick={() => {
                  onRun(row.line);
                  if (ref.current) ref.current.open = false;
                }}
              >
                <span className="kind mono">{row.change_kind}</span>
                <span className="replay-name mono">{row.name}</span>
              </button>
              <span className="replay-class">{row.incident_class}</span>
            </li>
          ))}
        </ul>
      </div>
    </details>
  );
}

function flipOne(hex: string): string {
  const clean = hex.replace(/^sha256:/, "") || "38b1f9c1a0e4d2b7";
  const index = 5;
  const flipped = (parseInt(clean[index] ?? "0", 16) ^ 1).toString(16);
  return clean.slice(0, index) + flipped + clean.slice(index + 1);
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
    recomputed_sha256: tapped ? flipOne(said) : said,
    created_at: base?.created_at,
  };
  return (
    <section className="replica" aria-label="Replica">
      <p className="replica-note">A one-tap approval, as most pipelines have it today. Simulated here. Nothing is deployed.</p>
      <section className="board" aria-label="Replica departures">
        <BoardRow
          gate={gate}
          selected
          flap={tapped ? { word: "SHIPPED", tone: "bound" } : { word: "HELD", tone: "held" }}
          state={tapped ? "One tap. Nobody asked why." : "Waiting for one tap."}
          note={tapped ? "The build changed after the tap. Nothing checked." : ""}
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
        <li className="step step-passed">Paged</li>
        <li className={`step ${tapped ? "step-passed" : "step-current"}`}>One tap</li>
        <li className={`step ${tapped ? "step-passed" : "step-todo"}`}>Out</li>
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
  return (
    <section className="proof" aria-labelledby="proof-title">
      <h2 id="proof-title" className="proof-title">
        Don’t check our word. Check the log.
      </h2>
      <p className="proof-sub mono">
        {gate.repo} · {gate.id}
      </p>
      <dl className="proof-list">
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
        <ProofRow label="Cloud Logging" measured={ids.length > 0}>
          {ids.length ? (
            <>
              {ids.length} entries · insertId {ids.slice(-2).map((id) => id.slice(0, 12)).join(", ")}
              {sink?.log_name ? <span className="sub">{sink.log_name}</span> : null}
            </>
          ) : (
            <>not integrated{sink?.sink ? <span className="sub">sink: {sink.sink}</span> : null}</>
          )}
        </ProofRow>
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

  async function openLine(text: string) {
    setBusy(true);
    setNotice(null);
    try {
      const result = await postJson<{ gate_id?: string; gate?: { id?: string }; automatic?: boolean; detail?: string }>("/api/v1/talk", { text });
      if (!result.ok) {
        setNotice({ text: result.status === 400 ? "Unknown line. Try demo-payments." : "The gate did not open. Nothing moved.", tone: "bad" });
        return;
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
    } catch {
      setNotice({ text: "Gate API unreachable. Nothing moved.", tone: "bad" });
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

  async function flipBit() {
    if (!selected) return;
    setBusy(true);
    try {
      const result = await postJson<{ recomputed?: string }>(`/api/v1/gates/${selected}/fixture/flip-artefact-bit`);
      setNotice(
        result.ok
          ? { text: `As a test, one bit flipped. Build is now ${String(result.body?.recomputed ?? "").slice(0, 8)}.`, tone: "bad" }
          : { text: "Fixture flip is off on this server.", tone: "bad" },
      );
      await refreshList();
    } catch {
      setNotice({ text: "Gate API unreachable.", tone: "bad" });
    } finally {
      setBusy(false);
    }
  }

  const listed = gates.find((gate) => gate.id === selected) ?? null;
  const shown = detail && detail.id === selected ? detail : listed;
  const rows = gates.slice(0, 6).map((gate) => (shown && gate.id === shown.id ? shown : gate));
  const lines = useMemo(() => (shown ? conversation(shown, replays) : []), [shown, replays]);
  const route = shown ? routeSteps(shown) : null;
  /* Main view: real voice only (gemini-live, then device). Scripted runs never show there. */
  const voice = timeline?.main && timeline.main.n > 0 && timeline.main.median_ms != null ? timeline.main : null;
  const perDecision = meter?.per_decision;
  const priced = typeof perDecision?.usd === "number" && (perDecision?.n ?? 0) > 0;
  const sinkOn = auditExport?.sink?.integrated === true || verify?.sink?.integrated === true;
  const reviewerLabel = shown?.review_record?.reviewer?.label ?? shown?.reviewer?.label ?? health?.reviewer_label;
  const fakeReviewer = !reviewerLabel || /fake|not gemini|not called|fail/i.test(reviewerLabel);
  const providerLabel = health?.provider_label ?? "fake-LLM";
  const liveGemini = health?.live_gemini === true;

  return (
    <div className="console">
      <LabelBar gate={view === "replica" ? null : shown} health={health} replica={view === "replica"} now={now} />
      <header className="topbar">
        <span className="brand">Ship Gate</span>
        <span className="chips" aria-label="Honesty labels">
          <span className="chip">{providerLabel}</span>
          <span className="chip">{liveGemini ? "live Gemini" : "not live Gemini"}</span>
          {fakeReviewer ? <span className="chip">fake reviewer</span> : null}
        </span>
        <nav className="views" aria-label="View">
          {VIEWS.map((item) => (
            <button key={item.id} type="button" className="view-tab" aria-pressed={view === item.id} onClick={() => setView(item.id)}>
              {item.label}
            </button>
          ))}
        </nav>
        <span className="watch">Watch only</span>
      </header>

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
      ) : (
      <main className="main">
        <div className="launch">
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
            />
            <button className="btn btn-primary" type="submit" disabled={busy || offline || !line.trim()}>
              Ask the phone
            </button>
          </form>
          <ReplayMenu lines={releaseLines} disabled={busy || offline} onRun={(text) => void openLine(text)} />
        </div>
        <p className={`notice ${notice?.tone === "bad" ? "notice-bad" : ""}`} role="status" aria-live="polite">
          {notice?.text ?? ""}
        </p>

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
          <p className="empty">No departures yet. Ask the phone to open one.</p>
        ) : (
          <>
            <section className="board" aria-label="Departures">
              <div className="board-head" aria-hidden="true">
                <span>Service</span>
                <span>Change</span>
                <span>Status</span>
                <span>Digest</span>
                <span className="right">Time</span>
              </div>
              {rows.map((gate) => {
                const flap = flapFor(gate);
                const canReject = flap.tone === "held" && gate.status !== "stopped";
                return (
                  <BoardRow
                    key={gate.id}
                    gate={gate}
                    selected={gate.id === selected}
                    onSelect={() => setSelected(gate.id)}
                    action={
                      canReject ? (
                        <button className="btn btn-reject" type="button" disabled={busy} onClick={() => void act(gate.id, "stop")}>
                          Reject
                        </button>
                      ) : null
                    }
                  />
                );
              })}
            </section>

            {route ? (
              <ol className="route" aria-label="Route" style={{ gridTemplateColumns: `repeat(${route.steps.length}, minmax(0, 1fr))` }}>
                {route.steps.map((step, index) => (
                  <li
                    key={step}
                    className={`step step-${route.states[index]}`}
                    aria-current={route.states[index] === "current" ? "step" : undefined}
                  >
                    <span className="step-name">{step}</span>
                  </li>
                ))}
              </ol>
            ) : null}

            <div className="columns">
              <section className="pane" aria-label="Conversation">
                <h2 className="pane-title">
                  Conversation <span className="pane-rule">The model asks and relays. Only the Ship Gate check binds a go.</span>
                </h2>
                {lines.length === 0 ? (
                  <p className="quiet">No words yet.</p>
                ) : (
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
                )}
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
      </main>
      )}

      {view === "replica" ? null : (
        <footer className="dock">
          <button className="btn btn-stop" type="button" disabled={!selected || busy || offline} onClick={() => void act(selected, "stop")}>
            Stop
          </button>
          <button className="btn btn-quiet" type="button" disabled={!selected || busy || offline} onClick={() => void act(selected, "pause")}>
            Pause
          </button>
          <span className="dock-note">Both ask the phone why.</span>
          {health?.fixture_mutation_enabled === true ? (
            <button className="btn btn-fixture" type="button" disabled={!selected || busy || offline} onClick={() => void flipBit()}>
              Demo: flip one bit
            </button>
          ) : null}
        </footer>
      )}
    </div>
  );
}
