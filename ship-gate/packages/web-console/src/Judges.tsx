/* "Judges’ asks": the three things the judges asked for on the idea, each with live evidence or "not yet".
   Every value comes from an API on this server. Nothing here is typed in by hand.
   Live numbers reset when the service restarts. The dated snapshot (/api/v1/evidence/snapshot, exported from a
   recorded run) fills in only where live n=0, always behind a "Recorded snapshot · date · n" chip. When both exist,
   live is primary and the snapshot is a second line. */

import { useEffect, useState } from "react";
import { readJson } from "./api";
import { agentLine, clock, flapFor, sinkLine, stateLine, usd, type AgentRuntime, type Gate } from "./derive";
import { cohortMix, heldSummary } from "./cohorts";
import type { Timeline } from "./types";

type Meter = { per_decision?: { usd: number | null; n: number; read_on?: string; source?: string } };
type Economics = {
  result?: { monthly_total_usd?: number; per_dev_usd?: number };
  assumptions?: { name: string; value: number; label: string }[];
};
type Sink = { sink?: string; integrated?: boolean; insert_ids?: string[] };
type Verify = { result?: "ok" | "broken"; chain_count?: number; gate_events?: number; sink?: Sink };
type Exported = { insertId?: string; sink?: Sink };
type Status = "shown" | "partly" | "not yet";

type SnapGroup = { n?: number; median_ms?: number | null; p95_ms?: number | null; definition?: string | null };
type SnapGate = {
  id?: string;
  kind?: string;
  repo?: string;
  package?: string | null;
  outcome?: string | null;
  run_url?: string | null;
  summary?: string | null;
  cloud_logging_insert_id?: string | null;
};
type Snapshot = {
  date?: string;
  captured_at?: string;
  gates?: SnapGate[];
  voice_latency?: { reply?: SnapGroup; after_check?: SnapGroup };
  cost_per_decision?: { n?: number; median_usd?: number | null; total_usd?: number | null; prices_read_on?: string | null };
  chain_offline?: { ok?: boolean; count?: number };
};

function measured(group: SnapGroup | undefined): (SnapGroup & { n: number; median_ms: number }) | null {
  return group && (group.n ?? 0) > 0 && typeof group.median_ms === "number" ? (group as SnapGroup & { n: number; median_ms: number }) : null;
}

function ms(value: number | null | undefined): string {
  return typeof value === "number" ? `${Math.round(value)} ms` : "not measured";
}

function SnapChip({ snap, n }: { snap: Snapshot; n: number }) {
  return (
    <span className="tag dash snap" title={`Exported from a recorded run at ${snap.captured_at ?? "unknown time"}. Not live.`}>
      Recorded snapshot · {snap.date ?? "undated"} · n={n}
    </span>
  );
}

function safeRun(url: string | null | undefined): string | null {
  return typeof url === "string" && /^https:\/\//.test(url) ? url : null;
}

/* A gate opened by the CI webhook (GitHub Actions), newest first. */
function latestCi(gates: Gate[]): Gate | null {
  return gates.find((gate) => gate.kind === "ci") ?? null;
}

function runLink(gate: Gate | null): string | null {
  const extra = gate as (Gate & { run_url?: string; ci?: { run_url?: string } }) | null;
  const url = extra?.run_url || extra?.ci?.run_url || "";
  return /^https:\/\//.test(url) ? url : null;
}

function money(value: number | undefined): string {
  return typeof value === "number" ? `$${value.toFixed(2)}` : "not loaded";
}

function StatusChip({ status }: { status: Status }) {
  const label = status === "shown" ? "Shown" : status === "partly" ? "Partly" : "Not yet";
  return (
    <span className={`verdict verdict-${status.replace(" ", "-")}`}>
      <i aria-hidden="true" />
      {label}
    </span>
  );
}

function Card({
  ask,
  answer,
  status,
  compact,
  children,
}: {
  ask: string;
  answer: string;
  status: Status;
  compact: boolean;
  children: React.ReactNode;
}) {
  return (
    <article className={`ask judge-${status.replace(" ", "-")}`}>
      <div>
        <StatusChip status={status} />
      </div>
      <div>
        <h2>
          <q>{ask}</q>
        </h2>
        <p>{answer}</p>
      </div>
      {compact ? null : <dl className="kv">{children}</dl>}
    </article>
  );
}

function Ev({ label, children, empty = false }: { label: string; children: React.ReactNode; empty?: boolean }) {
  return (
    <div className={empty ? "is-empty" : undefined}>
      <dt>{label}</dt>
      <dd className="mono">{children}</dd>
    </div>
  );
}

export function JudgesView({
  gates,
  selected,
  latest = null,
  timeline,
  meter,
  economics,
  compact,
  agent = null,
}: {
  gates: Gate[];
  selected: Gate | null;
  /* With nothing selected: the newest finished release, else the newest, so the chain and sink show this service. */
  latest?: Gate | null;
  timeline: Timeline | null;
  meter: Meter | null;
  economics: Economics | null;
  compact: boolean;
  /* /api/v1/health agent_runtime: which runtime ran the investigator's tools. */
  agent?: AgentRuntime | null;
}) {
  const ci = latestCi(gates);
  const target = ci ?? selected ?? latest;
  const targetWord = ci ? "CI gate" : selected ? "this release" : "latest release";
  /* "the CI gate", "this release", "the latest release": never "the this release". */
  const targetPhrase = selected && !ci ? targetWord : `the ${targetWord}`;
  const [verify, setVerify] = useState<Verify | null>(null);
  const [exported, setExported] = useState<Exported | null>(null);
  const [snap, setSnap] = useState<Snapshot | null>(null);

  /* The recorded snapshot is fixed for the life of the server, so one read is enough. 404 means none. */
  useEffect(() => {
    let stop = false;
    readJson<Snapshot>("/api/v1/evidence/snapshot")
      .then((body) => {
        if (!stop) setSnap(body && typeof body === "object" ? body : null);
      })
      .catch(() => {
        if (!stop) setSnap(null);
      });
    return () => {
      stop = true;
    };
  }, []);

  useEffect(() => {
    if (!target?.id) {
      setVerify(null);
      setExported(null);
      return;
    }
    let stop = false;
    const pull = async () => {
      const [v, e] = await Promise.all([
        readJson<Verify>(`/api/v1/gates/${target.id}/audit-verify`).catch(() => null),
        readJson<Exported>(`/api/v1/gates/${target.id}/audit-export`).catch(() => null),
      ]);
      if (!stop) {
        setVerify(v);
        setExported(e);
      }
    };
    void pull();
    const timer = window.setInterval(() => void pull(), 4000);
    return () => {
      stop = true;
      window.clearInterval(timer);
    };
  }, [target?.id]);

  /* Voice latency is only the Gemini Live turn time (end of speech to first audio). Held to verdict reads the
     same numbers as the Latency page (every source, split by cohort) and is never voice latency. */
  const live = timeline?.live_turns;
  const voice = live && live.n > 0 && live.median_ms != null ? live : null;
  const held = heldSummary(timeline, gates);
  const main = held.n > 0 && held.median_ms != null ? held : null;
  const link = runLink(ci);
  const snapReply = measured(snap?.voice_latency?.reply);
  const snapCheck = measured(snap?.voice_latency?.after_check);
  const snapVoice = snapReply ?? snapCheck;
  const snapCi = (snap?.gates ?? []).filter((gate) => gate.kind === "ci");
  const snapRuns = snapCi.map((gate) => safeRun(gate.run_url)).filter((url): url is string => !!url);
  const anyCi = !!ci || snapCi.length > 0;
  const anyVoice = !!voice || !!snapVoice;
  const ciStatus: Status = anyCi && anyVoice ? "shown" : anyCi || anyVoice ? "partly" : "not yet";
  const voiceWords = voice
    ? `Gemini Live voice median ${Math.round(voice.median_ms ?? 0)} ms, n=${voice.n}.`
    : snapReply
      ? `Recorded snapshot ${snap?.date ?? ""}: Gemini Live reply median ${Math.round(snapReply.median_ms)} ms, n=${snapReply.n}.`
      : snapCheck
        ? `Recorded snapshot ${snap?.date ?? ""}: Gemini Live turn after a check median ${Math.round(snapCheck.median_ms)} ms, n=${snapCheck.n}.`
        : null;

  const sink = verify?.sink ?? exported?.sink;
  const ids = sink?.integrated ? (sink.insert_ids ?? []) : [];
  const sinkOn = sink?.sink === "cloud-logging";
  const chainOk = verify?.result === "ok";
  const snapChain = snap?.chain_offline;
  const snapIds = (snap?.gates ?? []).map((gate) => gate.cloud_logging_insert_id).filter((id): id is string => !!id);
  const govStatus: Status =
    chainOk && ids.length > 0
      ? "shown"
      : chainOk || ids.length > 0 || sinkOn || (snapChain?.ok && snapIds.length > 0)
        ? "partly"
        : "not yet";

  const cost = meter?.per_decision;
  const priced = typeof cost?.usd === "number" && (cost?.n ?? 0) > 0;
  const modelled = economics?.result?.monthly_total_usd != null;
  const snapCost = snap?.cost_per_decision;
  const snapPriced = (snapCost?.n ?? 0) > 0 && typeof snapCost?.median_usd === "number";
  const econStatus: Status = priced || snapPriced ? "shown" : modelled ? "partly" : "not yet";

  return (
    <div className={`judges${compact ? " is-compact" : ""}`}>
      <header className="page-head">
        <h1 id="judges-title">Judges’ asks</h1>
        <p>Three asks, answered from this run.</p>
      </header>
      <section className="asks glass strong" aria-labelledby="judges-title">
      <Card
        ask="Live CI/CD run with measured voice latency"
        answer={
          ci
            ? `A GitHub Actions run opened a gate. ${voiceWords ?? "No Gemini Live voice turn measured yet."}`
            : snapCi.length
              ? `GitHub Actions runs opened gates in the recorded snapshot (${snap?.date ?? "undated"}). ${voiceWords ?? "No Gemini Live voice turn measured."}`
              : voiceWords
                ? `No CI gate yet. ${voiceWords}`
                : "No CI gate and no measured Gemini Live voice turn yet."
        }
        status={ciStatus}
        compact={compact}
      >
        <Ev label="CI gate" empty={!anyCi}>
          {ci ? (
            <>
              {ci.repo} · {flapFor(ci).word} · {clock(ci.created_at)}
              <span className="sub">{stateLine(ci)}</span>
            </>
          ) : snap && snapCi.length ? (
            <>
              <SnapChip snap={snap} n={snapCi.length} />
              {snapCi.slice(0, 3).map((gate) => (
                <span className="sub" key={gate.id}>
                  {gate.repo} · {gate.outcome ?? "outcome not recorded"}
                  {gate.summary ? ` · ${gate.summary}` : ""}
                </span>
              ))}
            </>
          ) : (
            "not yet"
          )}
        </Ev>
        <Ev label="Run link" empty={!link && !snapRuns.length}>
          {link ? (
            <a className="link" href={link} target="_blank" rel="noreferrer">
              {link.replace(/^https:\/\/github\.com\//, "")}
            </a>
          ) : snapRuns.length ? null : (
            "not on this gate"
          )}
          {snap && snapRuns.length && (!ci || snapRuns.some((url) => url !== link)) ? (
            <span className="sub">
              {link ? "Recorded snapshot runs: " : <><SnapChip snap={snap} n={snapRuns.length} />{" "}</>}
              {snapRuns.slice(0, 3).map((url, index) => (
                <span key={url}>
                  {index ? ", " : ""}
                  <a className="link" href={url} target="_blank" rel="noreferrer">
                    {url.replace(/^https:\/\/github\.com\//, "")}
                  </a>
                </span>
              ))}
            </span>
          ) : null}
        </Ev>
        <Ev label="Voice latency" empty={!anyVoice}>
          {voice ? (
            <>
              median {Math.round(voice.median_ms ?? 0)} ms · p95 {voice.p95_ms == null ? "not measured" : `${Math.round(voice.p95_ms)} ms`} · n={voice.n}
              <span className="sub">Gemini Live turns · end of speech to first audio, server side · live</span>
            </>
          ) : snapVoice ? null : (
            <>
              not measured · n={live?.n ?? 0}
              <span className="sub">only real Gemini Live turns count</span>
            </>
          )}
          {snap && snapVoice ? (
            <>
              {voice ? null : <SnapChip snap={snap} n={snapVoice.n} />}
              {([
                ["Reply", snapReply],
                ["After a check", snapCheck],
              ] as const).map(([word, group]) =>
                group ? (
                  <span className="sub" key={word}>
                    {voice ? `Recorded snapshot ${snap.date ?? ""} · ` : ""}
                    {word}: median {ms(group.median_ms)} · p95 {ms(group.p95_ms)} · n={group.n}
                    {group.definition ? ` · ${group.definition}` : ""}
                  </span>
                ) : null,
              )}
            </>
          ) : null}
        </Ev>
        <Ev label="Held to verdict" empty={!main}>
          {main ? (
            <>
              median {Math.round(main.median_ms ?? 0)} ms · p95 {main.p95_ms == null ? "not measured" : `${Math.round(main.p95_ms)} ms`} · n={main.n}
              <span className="sub">{cohortMix(held) || "audit log"} · not voice latency</span>
            </>
          ) : (
            <>
              not measured · n=0
              <span className="sub">audit log · not voice latency</span>
            </>
          )}
        </Ev>
      </Card>

      <Card
        ask="Gemini Enterprise governance and audit"
        answer={
          !target
            ? "Every decision is hash chained. No release yet, so nothing to verify."
            : ids.length
              ? `Every decision is hash chained and sent to the Cloud Logging audit sink. Chain verify ${verify?.result ?? "reading"} on ${targetPhrase}.`
              : `Every decision is hash chained. Chain verify ${verify?.result ?? "reading"} on ${targetPhrase}. Cloud Logging ${sinkLine(sink)}.`
        }
        status={govStatus}
        compact={compact}
      >
        <Ev label="Chain verify" empty={!verify?.result}>
          {verify?.result ? (
            <>
              <span className={chainOk ? "ok" : "bad"}>
                <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d={chainOk ? "M3 8.5l3.2 3.2L13 4.8" : "M4 4l8 8M12 4l-8 8"} />
                </svg>
                {verify.result}
              </span> · {verify.chain_count ?? 0} events re-walked
              <span className="sub">{target ? `${targetWord} · ${target.repo} · ${target.id}` : ""}</span>
            </>
          ) : target ? (
            "reading"
          ) : (
            "no release yet"
          )}
        </Ev>
        <Ev label="Cloud Logging audit sink" empty={!ids.length}>
          {ids.length ? (
            <>
              {ids.length} entries · insertId {ids.slice(-2).map((id) => id.slice(0, 12)).join(", ")}
            </>
          ) : (
            <>
              {target ? sinkLine(sink) : "no release yet"}
              {sink?.sink ? <span className="sub">sink: {sink.sink}{target ? ` · ${targetWord}` : ""}</span> : null}
            </>
          )}
        </Ev>
        {snap ? (
          <Ev label="Recorded chain" empty={!snapChain?.ok}>
            <SnapChip snap={snap} n={snapChain?.count ?? 0} />
            <span className="sub">
              chain {snapChain?.ok ? "ok" : "not verified"} · {snapChain?.count ?? 0} events re-walked when this server loaded it
              {snapIds.length ? ` · ${snapIds.length} Cloud Logging insertIds` : ""} · re-check offline with verify_snapshot.py
            </span>
          </Ev>
        ) : null}
        <Ev label="Agent runtime" empty={agent?.last_run !== "adk"}>
          {agentLine(agent)}
          {agent?.reason ? <span className="sub">{agent.reason}</span> : null}
        </Ev>
        <Ev label="Note">The Live API is part of Gemini Enterprise Agent Platform.</Ev>
      </Card>

      <Card
        ask="Clear unit economics"
        answer={
          priced
            ? `Measured: ${usd(cost?.usd as number)} per decision at list price, n=${cost?.n}.`
            : snapPriced
              ? `Recorded snapshot ${snap?.date ?? ""}: median ${usd(snapCost?.median_usd as number)} per decision at list price, n=${snapCost?.n}.`
              : "No measured run yet. The modelled cost is an assumption."
        }
        status={econStatus}
        compact={compact}
      >
        <Ev label="Per decision" empty={!priced && !snapPriced}>
          {priced ? (
            <>
              {usd(cost?.usd as number)} · n={cost?.n}
              <span className="sub">list price read {cost?.read_on ?? "date unknown"} · not a bill · live</span>
            </>
          ) : snapPriced ? null : (
            "no measured run yet"
          )}
          {snap && snapPriced ? (
            <>
              {priced ? null : <SnapChip snap={snap} n={snapCost?.n ?? 0} />}
              <span className="sub">
                {priced ? `Recorded snapshot ${snap.date ?? ""} · ` : ""}median {usd(snapCost?.median_usd as number)}
                {typeof snapCost?.total_usd === "number" ? ` · total ${usd(snapCost.total_usd)}` : ""} · n={snapCost?.n} · list price read{" "}
                {snapCost?.prices_read_on ?? "date unknown"} · not a bill
              </span>
            </>
          ) : null}
        </Ev>
        <Ev label="Modelled" empty={!modelled}>
          {modelled ? (
            <>
              <span className="tag dash">ASSUMPTION</span> {money(economics?.result?.monthly_total_usd)} a month · {money(economics?.result?.per_dev_usd)} per developer
            </>
          ) : (
            "not loaded"
          )}
        </Ev>
      </Card>
      </section>
    </div>
  );
}
