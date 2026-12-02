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

function pct(rate: Rate): string {
  return rate.n > 0 && typeof rate.value === "number" ? `${Math.round(rate.value * 100)}%` : "–";
}

function Spark({ values }: { values: (number | null)[] }) {
  const points = values.map((value, index) => ({ value, index })).filter((item): item is { value: number; index: number } => typeof item.value === "number");
  if (points.length < 2) return <span className="spark-empty mono">{points.length === 1 ? "1 point" : "no points"}</span>;
  const width = 96;
  const height = 24;
  const max = Math.max(...points.map((item) => item.value));
  const min = Math.min(...points.map((item) => item.value));
  const span = max - min || 1;
  const last = values.length - 1 || 1;
  const xy = points.map((item) => [2 + (item.index / last) * (width - 4), height - 3 - ((item.value - min) / span) * (height - 6)]);
  const end = xy[xy.length - 1];
  return (
    <svg className="spark" width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`Response time over ${points.length} decisions, ${min.toFixed(1)} to ${max.toFixed(1)} s`}>
      <polyline points={xy.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ")} fill="none" stroke="currentColor" strokeWidth="1.5" />
      <circle cx={end[0]} cy={end[1]} r="2.5" fill="currentColor" />
    </svg>
  );
}

function ApproverCard({ row }: { row: Summary }) {
  const bands: Band[] = ["low", "medium", "high"];
  return (
    <article className="approver">
      <header className="approver-head">
        <span className="approver-name mono">{row.approver}</span>
        <span className="quiet mono">n={row.decisions.n}</span>
      </header>
      <dl className="approver-kv">
        <div>
          <dt>Response</dt>
          <dd className="mono">
            {secs(row.response_s.median)} <span className="quiet">median · n={row.response_s.n}</span>
          </dd>
        </div>
        <div>
          <dt>Trend</dt>
          <dd className="spark-cell">
            <Spark values={row.series.map((item) => item.response_s)} />
          </dd>
        </div>
        <div>
          <dt>Follow-ups</dt>
          <dd className="mono">
            {pct(row.followup_rate)} <span className="quiet">n={row.followup_rate.n}</span>
          </dd>
        </div>
        <div>
          <dt>Hedged</dt>
          <dd className="mono">
            {pct(row.hedge_rate)} <span className="quiet">n={row.hedge_rate.n}</span>
          </dd>
        </div>
        <div>
          <dt>Certainty</dt>
          <dd className="mono">
            {bands.map((band) => (
              <span key={band} className={`band-count band-${band}`}>
                {band} {row.certainty[band] ?? 0}
              </span>
            ))}
          </dd>
        </div>
        <div>
          <dt>Outcomes</dt>
          <dd className="mono">
            go {row.outcomes.go} · hold {row.outcomes.hold} · stop {row.outcomes.stop}
          </dd>
        </div>
        <div>
          <dt>Hour UTC</dt>
          <dd className="mono">
            {Object.entries(row.time_of_day_utc).map(([bucket, count]) => (
              <span key={bucket} className="hour">
                {bucket} {count}
              </span>
            ))}
          </dd>
        </div>
      </dl>
    </article>
  );
}

/* The 4-second staged shot: who decided, how sure, how fast, what they hedged. */
function Decided({ row }: { row: GateSignals }) {
  const band = row.certainty?.band ?? "unknown";
  const hedges = row.wording?.hedges ?? [];
  const decision = row.decision ?? "pending";
  return (
    <section className="decided" aria-label="Who decided">
      <header className="decided-head">
        <span className="decided-who">{row.approver ?? "approver"}</span>
        <span className={`decided-word decision-${decision}`}>{decision}</span>
        <span className="decided-what mono">
          {row.service} · {row.change}
          {row.digest_bound ? ` · bound ${row.digest_bound.replace(/^sha256:/, "").slice(0, 8)}` : ""}
        </span>
      </header>
      <dl className="facts">
        <div className="fact" style={{ animationDelay: "0ms" }}>
          <dt>Certainty</dt>
          <dd>
            <span className={`cchip cchip-big band-${band}`}>{band === "unknown" ? "no reason yet" : band}</span>
            <span className="fact-sub mono">fixed rule · n={row.certainty?.n ?? 0}</span>
          </dd>
        </div>
        <div className="fact" style={{ animationDelay: "220ms" }}>
          <dt>Response</dt>
          <dd>
            <span className={typeof row.response?.first_words_s === "number" ? "fact-num mono" : "fact-quote quiet"}>
              {typeof row.response?.first_words_s === "number" ? secs(row.response.first_words_s) : "not measured"}
            </span>
            <span className="fact-sub mono">
              {src(row.response?.source)} · n={row.response?.n ?? 0}
            </span>
          </dd>
        </div>
        <div className="fact" style={{ animationDelay: "440ms" }}>
          <dt>Follow-ups</dt>
          <dd>
            <span className="fact-num mono">{row.followups ?? 0}</span>
            <span className="fact-sub mono">from the audit log</span>
          </dd>
        </div>
        <div className="fact" style={{ animationDelay: "660ms" }}>
          <dt>Hedges</dt>
          <dd>
            <span className="fact-quote">{hedges.length ? hedges.map((phrase) => `“${phrase}”`).join(" ") : "none"}</span>
            <span className="fact-sub mono">words · n={row.wording?.n ?? 0}</span>
          </dd>
        </div>
      </dl>
      <p className="decided-rule">Timing and wording only. Not identity, not emotion. It can only add a question. It never approves.</p>
    </section>
  );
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
      {data.n === 0 ? (
        <>
          <p className="signals-note">Measured speech facts. Not identity, not emotion. Can only add a question.</p>
          <p className="empty">No voice decisions yet.</p>
        </>
      ) : (
        <>
          {(() => {
            const focus = data.decisions.find((row) => row.gate_id === focusGateId) ?? data.decisions[0];
            return focus ? <Decided key={`${focus.gate_id}-${focus.decision_at ?? ""}`} row={focus} /> : null;
          })()}
          <div className="approvers">
            {data.approvers.map((row) => (
              <ApproverCard key={row.approver} row={row} />
            ))}
          </div>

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
