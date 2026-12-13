/* The call as a record: transcript and end-of-call decision summary, read from GET /api/v1/gates/{id}/summary.
   The server builds both from the audit trail only (no model call). Spoken words are plain text here. */

import { useEffect, useState } from "react";
import { readJson } from "./api";
import { events, liveRan, type Gate } from "./derive";
import { VoiceCheckCard } from "./VoiceCheckCard";

type TxItem = { id: string; kind: "line" | "chip"; who: "gate" | "you" | null; label: string; text: string; tone: string; ts: string };

export type CallSummary = {
  gate_id: string;
  outcome: string;
  outcome_word: string;
  ended: boolean;
  at: string;
  line: string;
  approver: { name: string; known: boolean };
  what: { service: string; change: string; build: string; build_sha256: string };
  reason: string;
  reviewer: { verdict: string; label: string; gemini: boolean; word: string; followups: string[]; escalated_to: string };
  links: { audit_event: string; cloud_logging_insert_id: string | null; cloud_logging_log: string | null };
  chain_verified: boolean;
  transcript: TxItem[];
};

const TONE: Record<string, string> = { bound: "sage", held: "ochre", escalated: "clay", blocked: "clay", rejected: "clay", rolled_back: "clay", open: "neutral" };

/* Re-reads when the gate's audit trail grows. */
export function useCallSummary(gate: Gate | null): CallSummary | null {
  const [summary, setSummary] = useState<CallSummary | null>(null);
  const id = gate?.id ?? "";
  const count = events(gate).length;
  useEffect(() => {
    if (!id) return;
    let live = true;
    readJson<CallSummary>(`/api/v1/gates/${encodeURIComponent(id)}/summary`)
      .then((body) => { if (live) setSummary(body); })
      .catch(() => { if (live) setSummary(null); });
    return () => { live = false; };
  }, [id, count]);
  return summary && summary.gate_id === id ? summary : null;
}

export function Transcript({ items }: { items: TxItem[] }) {
  if (!items.length) return <p className="pg-empty">No words yet.</p>;
  return (
    <ol className="cr-tx" aria-label="Call transcript">
      {items.map((item) =>
        item.kind === "chip" ? (
          <li key={item.id} className="cr-chip" data-tone={item.tone}>
            <span>{item.text}</span>
          </li>
        ) : (
          <li key={item.id} className="cr-line" data-who={item.who ?? "gate"}>
            <b>{item.label}</b>
            <span>{item.text}</span>
          </li>
        ),
      )}
    </ol>
  );
}

export function SummaryCard({ summary }: { summary: CallSummary }) {
  const time = /T(\d\d:\d\d)/.exec(summary.at)?.[1];
  const rv = summary.reviewer;
  return (
    <section className="cr-sum" data-tone={TONE[summary.outcome] ?? "neutral"} aria-label="Decision summary">
      <p className="cr-tag">{summary.outcome_word}{time ? ` · ${time} UTC` : ""}</p>
      <p className="cr-line1">{summary.line}</p>
      <dl className="cr-kv">
        <dt>{summary.outcome === "bound" ? "Approved by" : "Approver"}</dt>
        <dd>{summary.approver.name}{summary.approver.known ? "" : <span className="quiet"> · identity not verified</span>}</dd>
        <dt>What</dt>
        <dd className="mono">{[summary.what.service, summary.what.change, summary.what.build ? `build ${summary.what.build}` : ""].filter(Boolean).join(" · ")}</dd>
        {summary.reason ? (<><dt>Reason</dt><dd>“{summary.reason}”</dd></>) : null}
        {rv.verdict ? (<><dt>Reviewer</dt><dd>{rv.verdict === "pass" ? "Passed" : rv.verdict === "escalate" ? `Escalated to ${rv.escalated_to}` : "Asked again"} <span className="mono quiet">{rv.label}</span></dd></>) : null}
        {rv.followups.length ? (<><dt>It asked</dt><dd>{rv.followups.join(" / ")}</dd></>) : null}
        <dt>Record</dt>
        <dd className="mono">
          chain {summary.chain_verified ? "verified" : "not verified"} · Cloud Logging {summary.links.cloud_logging_insert_id ? summary.links.cloud_logging_insert_id.slice(0, 16) : "not written"}
          {summary.links.audit_event ? ` · event ${summary.links.audit_event.slice(0, 8)}` : ""}
        </dd>
      </dl>
    </section>
  );
}

/* Summary first once the call has ended, then the transcript. */
export function CallRecord({ gate }: { gate: Gate | null }) {
  const summary = useCallSummary(gate);
  if (!gate) return null;
  if (!summary) return <p className="pg-empty">Reading the call record…</p>;
  return (
    <div className="cr">
      {summary.ended ? <SummaryCard summary={summary} /> : null}
      {gate.reviewer?.voice_check ? <VoiceCheckCard check={gate.reviewer.voice_check} asker={liveRan(gate) ? "Gemini" : "the gate"} /> : null}
      <Transcript items={summary.transcript} />
    </div>
  );
}
