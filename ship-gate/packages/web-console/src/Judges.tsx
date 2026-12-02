/* "Judges’ asks": the three things the judges asked for on the idea, each with live evidence or "not yet".
   Every value comes from an API on this server. Nothing here is typed in by hand. */

import { useEffect, useState } from "react";
import { readJson } from "./api";
import { clock, flapFor, stateLine, type Gate } from "./derive";

type SourceLatency = { source: string; n: number; median_ms: number | null; p95_ms: number | null; measured_by?: string };
type Timeline = { main?: SourceLatency | null };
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
  timeline,
  meter,
  economics,
  compact,
}: {
  gates: Gate[];
  selected: Gate | null;
  timeline: Timeline | null;
  meter: Meter | null;
  economics: Economics | null;
  compact: boolean;
}) {
  const ci = latestCi(gates);
  const target = ci ?? selected;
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

  const main = timeline?.main && timeline.main.n > 0 && timeline.main.median_ms != null ? timeline.main : null;
  const link = runLink(ci);
  const ciStatus: Status = ci && main ? "shown" : ci || main ? "partly" : "not yet";

  const sink = verify?.sink ?? exported?.sink;
  const ids = sink?.integrated ? (sink.insert_ids ?? []) : [];
  const chainOk = verify?.result === "ok";
  const govStatus: Status = chainOk && ids.length > 0 ? "shown" : chainOk || ids.length > 0 ? "partly" : "not yet";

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
            ? `A GitHub Actions run opened a gate. ${main ? `Voice median ${Math.round(main.median_ms ?? 0)} ms, n=${main.n}.` : "Voice latency not measured yet."}`
            : main
              ? `No CI gate yet. Voice median ${Math.round(main.median_ms ?? 0)} ms, n=${main.n}.`
              : "No CI gate and no measured voice turn yet."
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
        <Ev label="Voice latency" empty={!main}>
          {main ? (
            <>
              median {Math.round(main.median_ms ?? 0)} ms · p95 {main.p95_ms == null ? "not measured" : `${Math.round(main.p95_ms)} ms`} · n={main.n}
              <span className="sub">{main.source}{main.measured_by ? ` · ${main.measured_by}` : ""}</span>
            </>
          ) : (
            "not measured yet"
          )}
        </Ev>
      </Card>

      <Card
        ask="Gemini Enterprise governance and audit"
        answer={
          ids.length
            ? `Every decision is hash chained and sent to the Cloud Logging audit sink. Chain verify ${verify?.result ?? "not run"}.`
            : `Every decision is hash chained. Chain verify ${verify?.result ?? "not run"}. Cloud Logging off in this run.`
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
              <span className="sub">{target ? `${target.repo} · ${target.id}` : ""}</span>
            </>
          ) : (
            "not run"
          )}
        </Ev>
        <Ev label="Cloud Logging audit sink" empty={!ids.length}>
          {ids.length ? (
            <>
              {ids.length} entries · insertId {ids.slice(-2).map((id) => id.slice(0, 12)).join(", ")}
            </>
          ) : (
            <>off in this run{sink?.sink ? <span className="sub">sink: {sink.sink}</span> : null}</>
          )}
        </Ev>
        <Ev label="Note">The Live API is part of Gemini Enterprise Agent Platform.</Ev>
      </Card>

      <Card
        ask="Clear unit economics"
        answer={priced ? `Measured: $${cost?.usd?.toFixed(4)} per decision, n=${cost?.n}.` : "No measured run yet. The modelled cost is an assumption."}
        status={econStatus}
        compact={compact}
      >
        <Ev label="Per decision" empty={!priced}>
          {priced ? (
            <>
              ${cost?.usd?.toFixed(4)} · n={cost?.n}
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
