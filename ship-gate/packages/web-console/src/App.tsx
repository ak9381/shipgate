import { useCallback, useEffect, useState } from "react";

type Finding = {
  rule_id: string;
  severity: string;
  summary: string;
};

type Gate = {
  id: string;
  repo: string;
  ref: string;
  status: string;
  artefact_sha256: string;
  findings: Finding[];
  provider_label: string;
  live_gemini: boolean;
  fail_closed: boolean;
  latency: Record<string, number | string | null>;
  rollout: {
    percent?: number;
    error_rate?: number | null;
    baseline_error_rate?: number | null;
  };
  chain?: { ok?: boolean; count?: number };
  audit_events?: { kind: string; hash: string; prev_hash: string }[];
  blast?: { impact?: string; owners?: string[] };
  shields?: { state: string; sha256: string; loaded?: boolean; explanation?: string }[];
  checks?: { id: string; name: string; decision: string; reason: string }[];
  tier?: { tier?: string; reason?: string };
  image_digest?: string;
  attestation?: { sent?: boolean; transport?: string; principal?: string; resourceUri?: string };
  page?: { title?: string; body?: string; sent?: boolean; transport?: string };
  review_record?: {
    risk_level?: string;
    why_needed?: string;
    exact_hash?: string;
    reviewer?: { verdict?: string; label?: string; scores?: Record<string, number> };
  };
};

type Health = {
  ok: boolean;
  provider_label: string;
  live_gemini: boolean;
  note: string;
};

type Chain = { ok?: boolean; count?: number; note?: string; unverified_count?: number };

type Economics = {
  prices: { item: string; usd: number; unit: string; source: string }[];
  assumptions: { name: string; value: number; label: string }[];
  formula: string[];
  free_tier: { vCPU_s: number; GiB_s: number; requests: number; source: string };
  result: {
    monthly_total_usd: number;
    per_dev_usd: number;
    monthly_total_2027_usd: number;
    per_dev_2027_usd: number;
  };
  note: string;
  vertex_note: string;
};

const STATUS: Record<string, string> = {
  awaiting: "Awaiting phone",
  held: "Held",
  blocked: "Blocked",
  clear: "Clear",
  allowed_once: "Allowed once",
  allow_once_granted: "One-time grant",
  swap_recommended: "Swap suggested",
  rolling_out: "In rollout",
  paused: "Paused",
  stopped: "Stopped",
  rolled_back: "Rolled back",
  rejected: "Rejected",
};

function label(status: string): string {
  return STATUS[status] ?? status;
}

async function readJson<T>(path: string): Promise<T> {
  const response = await fetch(path);
  if (!response.ok) throw new Error(String(response.status));
  return (await response.json()) as T;
}

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [offline, setOffline] = useState(false);
  const [loading, setLoading] = useState(true);
  const [gates, setGates] = useState<Gate[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<Gate | null>(null);
  const [busy, setBusy] = useState(false);
  const [economics, setEconomics] = useState<Economics | null>(null);
  const [chain, setChain] = useState<Chain | null>(null);
  const [line, setLine] = useState("ship demo-payments");
  const [timeline, setTimeline] = useState<{ n: number; median_ms: number | null; p95_ms: number | null; note: string } | null>(null);
  const [meter, setMeter] = useState<{ usd_per_decision: number | null; usd_per_month: number | null; pushes: number; note: string } | null>(null);
  const [auditExport, setAuditExport] = useState<{ jsonPayload?: { label?: string; integrated?: boolean; approveRollout?: { id?: string; methodName?: string; sent?: boolean }; binaryAuthorization?: { id?: string; sent?: boolean } }; insertId?: string } | null>(null);

  const refreshList = useCallback(async () => {
    try {
      const [healthBody, list] = await Promise.all([
        readJson<Health>("/healthz"),
        readJson<{ gates: Gate[]; chain?: Chain }>("/api/v1/gates"),
      ]);
      setHealth(healthBody);
      setGates(list.gates);
      setChain(list.chain ?? null);
      setOffline(false);
      setSelected((current) => current ?? list.gates[0]?.id ?? null);
      setEconomics(await readJson<Economics>("/api/v1/economics"));
      setTimeline(await readJson("/api/v1/latency/decisions"));
      setMeter(await readJson("/api/v1/cost?releases_per_month=100"));
    } catch {
      setOffline(true);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshList();
    const timer = window.setInterval(() => void refreshList(), 2000);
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
        const exported = await readJson<typeof auditExport>(`/api/v1/gates/${selected}/audit-export`);
        if (!stop) {
          setDetail(gate);
          setAuditExport(exported);
        }
      } catch {
        if (!stop) setOffline(true);
      }
    };
    void pull();
    const timer = window.setInterval(() => void pull(), 2000);
    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${proto}//${window.location.host}/ws/console/${selected}`);
    socket.onmessage = (event) => {
      const message = JSON.parse(String(event.data)) as { gate?: Gate };
      if (message.gate) setDetail(message.gate);
    };
    return () => {
      stop = true;
      window.clearInterval(timer);
      socket.close();
    };
  }, [selected]);

  async function askPhone() {
    setBusy(true);
    try {
      const response = await fetch("/api/v1/talk", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ text: line }),
      });
      if (!response.ok) throw new Error(String(response.status));
      const body = (await response.json()) as { gate_id?: string };
      await refreshList();
      if (body.gate_id) setSelected(body.gate_id);
    } finally {
      setBusy(false);
    }
  }

  async function act(kind: "stop" | "pause") {
    if (!selected) return;
    setBusy(true);
    try {
      await fetch(`/api/v1/gates/${selected}/${kind}`, { method: "POST" });
      await refreshList();
    } finally {
      setBusy(false);
    }
  }

  const shown = detail ?? gates.find((gate) => gate.id === selected) ?? null;

  return (
    <div className="shell">
      <header className="mast">
        <div>
          <p className="eyebrow">Watch only</p>
          <h1>Ship Gate</h1>
        </div>
        <div className="pills">
          <span className="pill">{health?.provider_label ?? "fake-LLM"}</span>
          <span className="pill">{health?.live_gemini ? "live model" : "not live Gemini"}</span>
        </div>
      </header>
      <section className="panel">
        <p className="eyebrow">Start a release</p>
        <p className="muted">Say or type ship and the service name. The checklist runs, then the phone is asked. This control does not release.</p>
        <p>
          <input aria-label="Release line" value={line} onChange={(event) => setLine(event.target.value)} />{" "}
          <button className="pause" type="button" disabled={busy} onClick={() => void askPhone()}>
            Ask the phone
          </button>
        </p>
        <p className="muted">
          t0 held, t1 paged, t2 speech start, t3 answer, t4 verdict. {timeline?.note ?? "No measured decisions. n = 0."} n=
          {timeline?.n ?? 0} median={timeline?.median_ms == null ? "—" : timeline.median_ms} p95=
          {timeline?.p95_ms == null ? "—" : timeline.p95_ms}
        </p>
        <p className="muted">
          Cost per decision {meter?.usd_per_decision == null ? "unknown" : meter.usd_per_decision}. Per month at the chosen release count{" "}
          {meter?.usd_per_month == null ? "unknown" : meter.usd_per_month}. {meter?.note}
        </p>
      </section>

      {loading ? (
        <section className="panel empty">
          <div>
            <h2>Reading the gate log…</h2>
            <p className="muted">Checks, rollout, and the audit chain land here.</p>
          </div>
        </section>
      ) : offline ? (
        <section className="panel empty">
          <div>
            <h2>The gate API is unreachable.</h2>
            <p className="muted">While it is down, nothing is released.</p>
            <p>
              <button className="gate" type="button" onClick={() => void refreshList()}>
                Try again
              </button>
            </p>
          </div>
        </section>
      ) : gates.length === 0 ? (
        <section className="panel empty">
          <div>
            <h2>No live gate.</h2>
            <p className="muted">
              Install checks and merge webhooks show up here. This screen cannot let anything out.
            </p>
          </div>
        </section>
      ) : (
        <div className="layout">
          <section className="panel stack">
            {gates.map((gate) => (
              <button
                key={gate.id}
                type="button"
                className={gate.id === selected ? "gate active" : "gate"}
                onClick={() => setSelected(gate.id)}
              >
                <strong>{gate.repo}</strong>
                <div>
                  <small>
                    {label(gate.status)} · {gate.id}
                  </small>
                </div>
                <div className="hash">{gate.artefact_sha256.slice(0, 16)}</div>
              </button>
            ))}
          </section>

          <section className="panel">
            <p className="eyebrow">Checks</p>
            <h2>{shown ? label(shown.status) : "Waiting"}</h2>
            <p className="muted">
              Tier {shown?.tier?.tier ?? "unknown"} · {shown?.tier?.reason ?? "no tier yet"}
            </p>
            <p className="hash">{shown?.artefact_sha256}</p>
            <p className="muted">{shown?.ref}</p>
            <div>
              {(shown?.findings ?? []).map((finding) => (
                <div className="finding" key={`${finding.rule_id}-${finding.summary}`}>
                  <span className="sev">{finding.severity}</span>
                  <span>
                    {finding.rule_id}: {finding.summary}
                  </span>
                </div>
              ))}
              {(shown?.findings ?? []).length === 0 ? <p className="muted">No findings on this artefact.</p> : null}
            </div>
            <p className="eyebrow" style={{ marginTop: 16 }}>
              Pre-install
            </p>
            {(shown?.checks ?? []).length === 0 ? (
              <p className="muted">No pre-install checklist on this gate.</p>
            ) : (
              (shown?.checks ?? [])
                .filter((item) => item.decision !== "allow")
                .map((item) => (
                  <p key={`${item.id}-${item.reason}`}>
                    {item.id} {item.decision}: {item.reason}
                  </p>
                ))
            )}
            <p className="eyebrow" style={{ marginTop: 16 }}>
              Shield
            </p>
            {(shown?.shields ?? []).length === 0 ? (
              <p className="muted">No shield is offered.</p>
            ) : (
              (shown?.shields ?? []).map((shield) => (
                <p className="mono" key={shield.sha256}>
                  {shield.state} · {shield.sha256.slice(0, 12)} · {shield.explanation}
                </p>
              ))
            )}
            <p className="eyebrow" style={{ marginTop: 16 }}>
              Rollout
            </p>
            <div className="bar" aria-hidden="true">
              <span style={{ width: `${shown?.rollout.percent ?? 0}%` }} />
            </div>
            <p className="muted">
              {shown?.rollout.percent ?? 0}% · errors {shown?.rollout.error_rate ?? "—"} · baseline{" "}
              {shown?.rollout.baseline_error_rate ?? "—"}
            </p>
            <p className="muted">Impact: {shown?.blast?.impact ?? "limited"}</p>
          </section>

          <section className="panel">
            <p className="eyebrow">Latency</p>
            <p className="muted">
              {String(shown?.latency?.cohort ?? "no cohort")} · {String(shown?.latency?.provider_label ?? "unlabeled")} ·
              live_gemini {String(shown?.latency?.live_gemini ?? false)}. Not live Gemini Live latency unless the
              cohort is live-gemini.
            </p>
            <p className="muted">scan_ms includes npm test and npm pack, because t0 is the start of the build.</p>
            {(
              [
                ["scan_ms", "scan_ms"],
                ["voice_dispatch_ms", "voice_dispatch_ms"],
                ["human_turn_ms", "human_turn_ms"],
                ["release_commit_ms", "release_commit_ms"],
                ["total_e2e_ms", "total_e2e_ms"],
              ] as const
            ).map(([key, label]) => (
              <div className="metric" key={key}>
                <span>
                  {label}
                  {key === "human_turn_ms" && shown?.latency?.cohort === "local-scripted-fake"
                    ? " · scripted delay, not a person"
                    : ""}
                </span>
                <span className="mono">{shown?.latency?.[key] == null ? "—" : `${shown?.latency?.[key]}`} ms</span>
              </div>
            ))}
            <p className="eyebrow" style={{ marginTop: 16 }}>
              Release record
            </p>
            <p className="muted">
              Principal {shown?.attestation?.principal || "none"} · digest {shown?.image_digest || shown?.artefact_sha256 || "none"} ·
              attestation {shown?.attestation?.transport || "not built"} · sent {String(shown?.attestation?.sent ?? false)} · chain{" "}
              {shown?.chain?.ok === false ? "needs a look" : "ok or not loaded"}
            </p>
            <p className="eyebrow" style={{ marginTop: 16 }}>
              Phone page
            </p>
            <p className="muted">
              {shown?.page?.title || "No page yet"} · {shown?.page?.transport || "not sent"} · sent {String(shown?.page?.sent ?? false)}
              . {shown?.page?.body || "The spoken why shows up here when a change is held."}
            </p>
            <p className="eyebrow" style={{ marginTop: 16 }}>
              Reviewer record
            </p>
            <p className="muted">
              Verdict {shown?.review_record?.reviewer?.verdict || "waiting"} · {shown?.review_record?.reviewer?.label || "fake-reviewer. Not Gemini."} ·
              risk {shown?.review_record?.risk_level || "not recorded"} · why {shown?.review_record?.why_needed || "no spoken reason yet"} · hash{" "}
              {shown?.review_record?.exact_hash || "none"}
            </p>
            <p className="eyebrow" style={{ marginTop: 16 }}>
              Governance
            </p>
            <p className="muted">
              {auditExport?.jsonPayload?.label || "Gemini Enterprise-ready"} · integrated {String(auditExport?.jsonPayload?.integrated ?? false)} ·
              ApproveRollout {auditExport?.jsonPayload?.approveRollout?.id || "not on this decision yet"} · BinAuthz{" "}
              {auditExport?.jsonPayload?.binaryAuthorization?.id || "not on this decision yet"} · Cloud Audit Logs entry{" "}
              {auditExport?.insertId || "local chain only"} · sent {String(auditExport?.jsonPayload?.approveRollout?.sent ?? false)}
            </p>
            <p className="eyebrow" style={{ marginTop: 16 }}>
              Recent audit
            </p>
            {(shown?.audit_events ?? []).slice(-6).map((event) => (
              <div className="event mono" key={`${event.hash}-${event.kind}`}>
                {event.kind} {event.hash.slice(0, 10)}
              </div>
            ))}
          </section>
        </div>
      )}

      {chain ? (
        <section className="panel" style={{ marginTop: 14 }}>
          <p className="eyebrow">Audit</p>
          <p>
            {chain.ok
              ? `Intact · ${chain.count ?? 0} events`
              : `Chain needs a look${chain.unverified_count ? ` · ${chain.unverified_count} unverified` : ""}`}
          </p>
          {shown ? (
            <p>
              <a href={`/api/v1/gates/${shown.id}/compliance-report?format=md`}>Download compliance report (md)</a>
            </p>
          ) : (
            <p className="muted">The report link appears when a gate is on screen.</p>
          )}
        </section>
      ) : null}

      {economics ? (
        <section className="panel" style={{ marginTop: 14 }}>
          <p className="eyebrow">Unit economics</p>
          {economics.formula.map((line) => (
            <p className="mono" key={line}>
              {line}
            </p>
          ))}
          <p>
            Monthly total {economics.result.monthly_total_usd} · per developer {economics.result.per_dev_usd}
          </p>
          <p className="muted">
            From 1 Jan 2027 flash rates: {economics.result.monthly_total_2027_usd} · per developer{" "}
            {economics.result.per_dev_2027_usd}
          </p>
          <ul className="assumptions">
            {economics.assumptions.map((row) => (
              <li key={row.name}>
                {row.label}: {row.name} = {row.value}
              </li>
            ))}
          </ul>
          <div className="price-wrap">
            <table className="prices">
              <thead>
                <tr>
                  <th>Item</th>
                  <th>USD</th>
                  <th>Unit</th>
                  <th>Source</th>
                </tr>
              </thead>
              <tbody>
                {economics.prices.map((row) => (
                  <tr key={row.item}>
                    <td>{row.item}</td>
                    <td>{row.usd}</td>
                    <td>{row.unit}</td>
                    <td>{row.source}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted">
            Cloud Run free tier: {economics.free_tier.vCPU_s} vCPU-s, {economics.free_tier.GiB_s} GiB-s,{" "}
            {economics.free_tier.requests} requests. {economics.free_tier.source}
          </p>
          <p className="muted">{economics.vertex_note}</p>
          <p>{economics.note}</p>
        </section>
      ) : null}

      <div className="dock">
        <button className="stop" type="button" disabled={!selected || busy} onClick={() => void act("stop")}>
          Stop
        </button>
        <button className="pause" type="button" disabled={!selected || busy} onClick={() => void act("pause")}>
          Pause
        </button>
        <p className="note">Stop and Pause both ask the phone why. Pause still freezes the rollout.</p>
      </div>
    </div>
  );
}
