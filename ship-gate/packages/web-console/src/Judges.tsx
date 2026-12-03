/* "Judges’ asks": the three things the judges asked for on the idea, each with live evidence or "not yet".
   Every value comes from an API on this server. Nothing here is typed in by hand. */

import { useEffect, useState } from "react";
import { readJson } from "./api";
import { clock, flapFor, sinkLine, stateLine, usd, type Gate } from "./derive";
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
}: {
  gates: Gate[];
  selected: Gate | null;
  /* With nothing selected: the newest finished release, else the newest, so the chain and sink show this service. */
  latest?: Gate | null;
  timeline: Timeline | null;
  meter: Meter | null;
  economics: Economics | null;
  compact: boolean;
}) {
  const ci = latestCi(gates);
  const target = ci ?? selected ?? latest;
  const targetWord = ci ? "CI gate" : selected ? "this release" : "latest release";
  /* "the CI gate", "this release", "the latest release": never "the this release". */
  const targetPhrase = selected && !ci ? targetWord : `the ${targetWord}`;
  const [verify, setVerify] = useState<Verify | null>(null);
  const [exported, setExported] = useState<Exported | null>(null);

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
  const ciStatus: Status = ci && voice ? "shown" : ci || voice ? "partly" : "not yet";

  const sink = verify?.sink ?? exported?.sink;
  const ids = sink?.integrated ? (sink.insert_ids ?? []) : [];
  const sinkOn = sink?.sink === "cloud-logging";
  const chainOk = verify?.result === "ok";
  const govStatus: Status = chainOk && ids.length > 0 ? "shown" : chainOk || ids.length > 0 || sinkOn ? "partly" : "not yet";

  const cost = meter?.per_decision;
  const priced = typeof cost?.usd === "number" && (cost?.n ?? 0) > 0;
  const modelled = economics?.result?.monthly_total_usd != null;
  const econStatus: Status = priced ? "shown" : modelled ? "partly" : "not yet";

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
            ? `A GitHub Actions run opened a gate. ${voice ? `Gemini Live voice median ${Math.round(voice.median_ms ?? 0)} ms, n=${voice.n}.` : "No Gemini Live voice turn measured yet."}`
            : voice
              ? `No CI gate yet. Gemini Live voice median ${Math.round(voice.median_ms ?? 0)} ms, n=${voice.n}.`
              : "No CI gate and no measured Gemini Live voice turn yet."
        }
        status={ciStatus}
        compact={compact}
      >
        <Ev label="CI gate" empty={!ci}>
          {ci ? (
            <>
              {ci.repo} · {flapFor(ci).word} · {clock(ci.created_at)}
              <span className="sub">{stateLine(ci)}</span>
            </>
          ) : (
            "not yet"
          )}
        </Ev>
        <Ev label="Run link" empty={!link}>
          {link ? (
            <a className="link" href={link} target="_blank" rel="noreferrer">
              {link.replace(/^https:\/\/github\.com\//, "")}
            </a>
          ) : (
            "not on this gate"
          )}
        </Ev>
        <Ev label="Voice latency" empty={!voice}>
          {voice ? (
            <>
              median {Math.round(voice.median_ms ?? 0)} ms · p95 {voice.p95_ms == null ? "not measured" : `${Math.round(voice.p95_ms)} ms`} · n={voice.n}
              <span className="sub">Gemini Live turns · end of speech to first audio, server side</span>
            </>
          ) : (
            <>
              not measured · n={live?.n ?? 0}
              <span className="sub">only real Gemini Live turns count</span>
            </>
          )}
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
        <Ev label="Note">The Live API is part of Gemini Enterprise Agent Platform.</Ev>
      </Card>

      <Card
        ask="Clear unit economics"
        answer={priced ? `Measured: ${usd(cost?.usd as number)} per decision at list price, n=${cost?.n}.` : "No measured run yet. The modelled cost is an assumption."}
        status={econStatus}
        compact={compact}
      >
        <Ev label="Per decision" empty={!priced}>
          {priced ? (
            <>
              {usd(cost?.usd as number)} · n={cost?.n}
              <span className="sub">list price read {cost?.read_on ?? "date unknown"} · not a bill</span>
            </>
          ) : (
            "no measured run yet"
          )}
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
