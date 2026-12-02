/* Approvers view: measured speech facts per voice decision. Not identity, not emotion.
   Every value is computed by the backend from the actual session and carries its source and n. */

import { useEffect, useState } from "react";
import { readJson } from "./api";
import { clock } from "./derive";

export type Band = "low" | "medium" | "high" | "unknown";

export type GateSignals = {
  gate_id: string;
  session_id?: string;
  service?: string;
  change?: string;
  approver?: string;
  approver_source?: string;
  decision?: "go" | "hold" | "stop" | "pending";
  decision_at?: string;
  digest_bound?: string;
  response?: { first_words_s: number | null; source: string; n: number };
  question_to_answer?: { median_s: number | null; n: number; source: string };
  speech_rate?: { wps_mean: number | null; n: number; source: string };
  pauses?: { count: number | null; longest_s: number | null; n: number; source: string };
  wording?: { hedges: string[]; certainty: string[]; n: number; words: number };
  voice?: { pitch_hz_mean: number | null; pitch_hz_var: number | null; loudness_dbfs_var: number | null; voiced_frames: number; label: string } | null;
  followups?: number;
  signals_question?: boolean;
  certainty?: { band: Band; n?: number; rule?: string };
  recorded_at?: string;
};

type Rate = { value: number | null; n: number };
type Summary = {
  approver: string;
  decisions: { n: number };
  outcomes: { go: number; hold: number; stop: number };
  response_s: { median: number | null; n: number };
  followup_rate: Rate;
  hedge_rate: Rate;
  certainty: Record<Band, number>;
  time_of_day_utc: Record<string, number>;
  series: { gate_id: string; response_s: number | null; band?: Band; decision?: string }[];
};
type Listing = { decisions: GateSignals[]; n: number; approvers: Summary[]; rule: string; note: string; model?: string };

/* One word for the board row, only after a reason was heard. */
export function certaintyWord(signals?: GateSignals | null): Band | null {
  const band = signals?.certainty?.band;
  if (!band || band === "unknown" || !(signals?.certainty?.n ?? 0)) return null;
  return band;
}

function src(source?: string): string {
  if (!source || source === "not measured" || source === "none") return "not measured";
  if (source.startsWith("phone")) return "phone";
  if (source.startsWith("Live")) return "Live audio";
  if (source.startsWith("server")) return "server";
  if (source.startsWith("transcript")) return "transcript";
  return source.split(":")[0];
}

function secs(value: number | null | undefined): string {
  return typeof value === "number" ? `${value.toFixed(1)} s` : "–";
}

/* Who decided and how sure, as a sentence. No big-number tiles. Hedges are quoted words. */
function Decided({ row }: { row: GateSignals }) {
  const band = row.certainty?.band ?? "unknown";
  const hedges = row.wording?.hedges ?? [];
  const decision = row.decision ?? "pending";
  const response = row.response?.first_words_s;
  return (
    <section className="decided" aria-label="Who decided">
      <h2 className="decided-line">
        <span className="decided-who">{row.approver ?? "Approver"}</span> said{" "}
        <span className={`decided-word decision-${decision}`}>{decision}</span>
        {band === "unknown" ? (
          <span className="decided-sure"> with no reason heard yet.</span>
        ) : (
          <span className="decided-sure">
            , <span className={`cchip cchip-big band-${band}`}>certainty {band}</span>
          </span>
        )}
      </h2>
      <p className="decided-what mono">
        {row.service} · {row.change}
        {row.digest_bound ? ` · bound ${row.digest_bound.replace(/^sha256:/, "").slice(0, 8)}` : ""}
      </p>
      <p className="decided-hedges">
        {hedges.length ? (
          <>
            Hedged: {hedges.map((phrase) => <q key={phrase}>{phrase}</q>)}
          </>
        ) : (
          "No hedges in the reason."
        )}
      </p>
      <p className="decided-facts mono">
        answered in {typeof response === "number" ? secs(response) : "not measured"} ({src(row.response?.source)}) · {row.followups ?? 0} follow-ups · rule n=
        {row.certainty?.n ?? 0}
      </p>
      <p className="decided-rule">Timing and wording only. Not identity, not emotion. It can only add a question. It never approves.</p>
    </section>
  );
}

/* Below three decisions there is nothing to compare. Say so in one line. */
const MIN_DECISIONS = 3;

function fewDecisionsLine(n: number): string {
  if (n === 0) return "No decisions yet. Signals fill in as people answer.";
  return `${n} decision${n === 1 ? "" : "s"} so far. Signals fill in as people answer.`;
}

export function ApproversView({ focusGateId }: { focusGateId?: string | null }) {
  const [data, setData] = useState<Listing | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let stop = false;
    const pull = async () => {
      try {
        const body = await readJson<Listing>("/api/v1/signals/decisions");
        if (!stop) {
          setData(body);
          setFailed(false);
        }
      } catch {
        if (!stop) setFailed(true);
      }
    };
    void pull();
    const timer = window.setInterval(() => void pull(), 2000);
    return () => {
      stop = true;
      window.clearInterval(timer);
    };
  }, []);

  if (failed && !data) return <p className="empty">Gate API unreachable.</p>;
  if (!data) return <p className="empty">Reading decisions.</p>;

  return (
    <section className="signals" aria-label="Approvers">
      <h1 className="signals-title">Approvers</h1>
      {data.n < MIN_DECISIONS ? (
        <p className="signals-few">{fewDecisionsLine(data.n)}</p>
      ) : (
        <>
          {(() => {
            const focus = data.decisions.find((row) => row.gate_id === focusGateId) ?? data.decisions[0];
            return focus ? <Decided key={`${focus.gate_id}-${focus.decision_at ?? ""}`} row={focus} /> : null;
          })()}

          <div className="ledger-wrap">
            <table className="ledger">
              <caption className="quiet mono">decisions n={data.n}</caption>
              <thead>
                <tr>
                  <th scope="col">Time</th>
                  <th scope="col">Service</th>
                  <th scope="col">Change</th>
                  <th scope="col">Decision</th>
                  <th scope="col">Certainty</th>
                  <th scope="col" className="num">Response</th>
                  <th scope="col" className="num">Follow-ups</th>
                  <th scope="col">Hedges</th>
                  <th scope="col" className="num">Pauses</th>
                  <th scope="col">Voice</th>
                </tr>
              </thead>
              <tbody>
                {data.decisions.map((row) => {
                  const band = row.certainty?.band ?? "unknown";
                  const hedges = row.wording?.hedges ?? [];
                  return (
                    <tr key={`${row.gate_id}-${row.session_id ?? ""}`}>
                      <td className="mono">{clock(row.decision_at || row.recorded_at)}</td>
                      <td>{row.service}</td>
                      <td className="mono">{row.change}</td>
                      <td>
                        <span className={`decision decision-${row.decision}`}>{row.decision}</span>
                        {row.digest_bound ? <span className="quiet mono sub">{row.digest_bound.slice(0, 8)}</span> : null}
                      </td>
                      <td>
                        <span className={`cchip band-${band}`} title={row.certainty?.rule}>
                          {band === "unknown" ? "no reason" : band}
                        </span>
                        <span className="quiet mono sub">rule · n={row.certainty?.n ?? 0}</span>
                      </td>
                      <td className="num mono">
                        {secs(row.response?.first_words_s)}
                        <span className="quiet sub">{src(row.response?.source)}</span>
                      </td>
                      <td className="num mono">
                        {row.followups ?? 0}
                        <span className="quiet sub">audit</span>
                      </td>
                      <td>
                        {hedges.length ? (
                          <span className="mono">{hedges.map((phrase) => `“${phrase}”`).join(" ")}</span>
                        ) : (
                          <span className="quiet mono">none</span>
                        )}
                        <span className="quiet mono sub">words · n={row.wording?.n ?? 0}</span>
                      </td>
                      <td className="num mono">
                        {row.pauses?.count == null ? "–" : `${row.pauses.count} · ${secs(row.pauses.longest_s)}`}
                        <span className="quiet sub">{src(row.pauses?.source)}</span>
                      </td>
                      <td className="mono">
                        {row.voice && typeof row.voice.pitch_hz_mean === "number" ? (
                          <>
                            {Math.round(row.voice.pitch_hz_mean)} Hz ±{Math.round(Math.sqrt(row.voice.pitch_hz_var ?? 0))}
                            <span className="quiet sub">Live audio · not emotion</span>
                          </>
                        ) : (
                          <span className="quiet">no Live audio</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <details className="details rule">
            <summary>Rule</summary>
            <p className="rule-text">{data.rule}</p>
          </details>
        </>
      )}
    </section>
  );
}
