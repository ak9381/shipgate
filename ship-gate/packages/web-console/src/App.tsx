import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { apiUrl, postJson, readHealth, readJson, wsUrl, type Health } from "./api";
import {
  STEPS,
  auditLabel,
  clock,
  conversation,
  digestsDiffer,
  findingChip,
  findingChips,
  flapFor,
  goBound,
  needsReplays,
  recentEvents,
  refusalCode,
  routeFor,
  stateLine,
  type Gate,
  type Replay,
} from "./derive";
import { SplitFlap } from "./SplitFlap";
import { ApproversView, certaintyWord } from "./Signals";

type Chain = { ok?: boolean; count?: number; note?: string; unverified_count?: number };
type SourceLatency = { source: string; n: number; median_ms: number | null; p95_ms: number | null; label?: string };
type Timeline = {
  n: number;
  median_ms: number | null;
  p95_ms: number | null;
  note?: string;
  sources?: Record<string, SourceLatency>;
  main?: SourceLatency | null;
};
type PerDecision = { usd: number | null; n: number; reason?: string | null; source?: string; breakdown?: Record<string, number> };
type Meter = { usd_per_decision: number | null; usd_per_month: number | null; pushes?: number; note?: string; per_decision?: PerDecision };
type SinkStatus = { sink?: string; integrated?: boolean; insert_ids?: string[]; last_error?: string | null };
type Verify = { result?: "ok" | "broken"; broken_at?: number | null; sink?: SinkStatus };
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

const SEGMENTS = ["scan_ms", "voice_dispatch_ms", "human_turn_ms", "release_commit_ms", "total_e2e_ms"] as const;

function newestFirst(gates: Gate[]): Gate[] {
  return [...gates].sort((a, b) => String(b.created_at ?? "").localeCompare(String(a.created_at ?? "")));
}

function groups(hex: string): string {
  return (hex.slice(0, 12).match(/.{1,4}/g) ?? []).join(" ");
}

function Digest({ gate }: { gate: Gate }) {
  const said = gate.artefact_sha256 ?? "";
  const now = gate.recomputed_sha256 || said;
  const differ = digestsDiffer(gate);
  const saidText = groups(said);
  const nowText = groups(now);
  return (
    <span className="digest">
      <span className="digest-line">
        <span className="digest-label">{goBound(gate) ? "said yes to" : "announced"}</span>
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
  const [line, setLine] = useState("ship demo-payments");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ text: string; tone: "ok" | "bad" } | null>(null);
  const [view, setView] = useState<"board" | "approvers">("board");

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

  async function askPhone(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setNotice(null);
    try {
      const result = await postJson<{ gate_id?: string; gate?: { id?: string }; detail?: string }>("/api/v1/talk", { text: line });
      if (!result.ok) {
        setNotice({ text: result.status === 400 ? "Unknown service. Try demo-payments." : "The gate did not open. Nothing moved.", tone: "bad" });
        return;
      }
      const id = result.body?.gate_id ?? result.body?.gate?.id;
      if (id) setSelected(id);
      setNotice({ text: "Held. The phone was paged.", tone: "ok" });
      await refreshList();
    } catch {
      setNotice({ text: "Gate API unreachable. Nothing moved.", tone: "bad" });
    } finally {
      setBusy(false);
    }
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
          ? { text: `One bit flipped. Build is now ${String(result.body?.recomputed ?? "").slice(0, 8)}.`, tone: "bad" }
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
  const route = shown ? routeFor(shown) : null;
  /* Main view: real voice only (gemini-live, then device). Scripted runs never show there. */
  const voice = timeline?.main && timeline.main.n > 0 && timeline.main.median_ms != null ? timeline.main : null;
  const perDecision = meter?.per_decision;
  const priced = typeof perDecision?.usd === "number" && (perDecision?.n ?? 0) > 0;
  const sinkOn = auditExport?.sink?.integrated === true || verify?.sink?.integrated === true;
  const reviewerLabel = shown?.review_record?.reviewer?.label ?? shown?.reviewer?.label;
  const fakeReviewer = !reviewerLabel || /fake|not gemini/i.test(reviewerLabel);
  const providerLabel = health?.provider_label ?? "fake-LLM";
  const liveGemini = health?.live_gemini === true;

  return (
    <div className="console">
      <header className="topbar">
        <span className="brand">Ship Gate</span>
        <span className="chips" aria-label="Honesty labels">
          <span className="chip">{providerLabel}</span>
          <span className="chip">{liveGemini ? "live Gemini" : "not live Gemini"}</span>
          {fakeReviewer ? <span className="chip">fake reviewer</span> : null}
        </span>
        <nav className="views" aria-label="View">
          <button type="button" className="view-tab" aria-pressed={view === "board"} onClick={() => setView("board")}>
            Board
          </button>
          <button type="button" className="view-tab" aria-pressed={view === "approvers"} onClick={() => setView("approvers")}>
            Approvers
          </button>
        </nav>
        <span className="watch">Watch only</span>
      </header>

      {view === "approvers" ? (
        <main className="main">
          <ApproversView />
        </main>
      ) : (
      <main className="main">
        <form className="release" onSubmit={(event) => void askPhone(event)}>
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
                const code = refusalCode(gate);
                const isSelected = gate.id === selected;
                const chips = findingChips(gate);
                const canReject = flap.tone === "held" && gate.status !== "stopped";
                const band = certaintyWord(gate.signals);
                return (
                  <article key={gate.id} className={`row row-${flap.tone}${isSelected ? " is-selected" : ""}`}>
                    <div className="cell cell-service">
                      <button
                        className="service"
                        type="button"
                        aria-pressed={isSelected}
                        onClick={() => setSelected(gate.id)}
                      >
                        {gate.repo}
                      </button>
                    </div>
                    <div className="cell cell-change">
                      <span className="mono change">
                        {gate.package || gate.kind || "change"} {gate.ref && !gate.ref.startsWith("refs/") ? gate.ref : ""}
                      </span>
                      {chips.length ? (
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
                      <span className={`flap-wrap${flap.tone === "refused" ? " struck" : ""}`}>
                        <SplitFlap word={flap.word} tone={flap.tone} />
                      </span>
                      <span className="state">
                        {stateLine(gate)}
                        {code ? <span className="code mono">{code}</span> : null}
                        {band ? (
                          <span className={`cchip band-${band}`} title="Certainty band, fixed rule. Not emotion." aria-label={`certainty ${band}`}>
                            {band}
                          </span>
                        ) : null}
                      </span>
                    </div>
                    <div className="cell cell-digest">
                      <Digest gate={gate} />
                    </div>
                    <div className="cell cell-time">
                      <span className="mono time">{clock(gate.created_at)}</span>
                      {canReject ? (
                        <button className="btn btn-reject" type="button" disabled={busy} onClick={() => void act(gate.id, "stop")}>
                          Reject
                        </button>
                      ) : null}
                    </div>
                  </article>
                );
              })}
            </section>

            {route ? (
              <ol className="route" aria-label="Route">
                {STEPS.map((step, index) => (
                  <li key={step} className={`step step-${route[index]}`} aria-current={route[index] === "current" ? "step" : undefined}>
                    <span className="step-name">{step}</span>
                  </li>
                ))}
              </ol>
            ) : null}

            <div className="columns">
              <section className="pane" aria-label="Conversation">
                <h2 className="pane-title">Conversation</h2>
                {lines.length === 0 ? (
                  <p className="quiet">No words yet.</p>
                ) : (
                  <ul className="lines">
                    {lines.map((item) => (
                      <li className={`line line-${item.who.toLowerCase()}`} key={item.id}>
                        <span className="who">{item.who}</span>
                        <span className="said">{item.text}</span>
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
                {voice ? (
                  <div className="measure">
                    <span className="measure-label">Voice</span>
                    <span className="mono measure-value">
                      {Math.round(voice.median_ms ?? 0)} ms <span className="quiet">n={voice.n} · {voice.source}</span>
                    </span>
                  </div>
                ) : null}
                {priced ? (
                  <div className="measure">
                    <span className="measure-label">Per decision</span>
                    <span className="mono measure-value">
                      ${perDecision?.usd?.toFixed(4)} <span className="quiet">n={perDecision?.n} · list price 2 Dec</span>
                    </span>
                  </div>
                ) : null}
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
    </div>
  );
}
