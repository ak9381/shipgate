/* Sandbox checklist and live feed for the selected gate, plus the slim ticker under the call object.
   Renders only what the backend reports. The sandbox runs on a CI runner or the developer's machine, never on this server. */

export type SandboxRow = {
  key: string;
  label: string;
  status: string;
  line: string;
  findings?: { level: string; text: string; observed_by?: string }[];
};

export type SandboxEvent = {
  seq: number;
  ts?: string;
  type: string;
  stage: string;
  text: string;
  status?: string;
  denied?: boolean;
  observed_by?: string;
};

export type SandboxView = {
  state?: string;
  run_id?: string;
  headline?: string;
  overall?: string;
  label?: string;
  replay?: boolean;
  rows?: SandboxRow[];
  stages?: Record<string, { status?: string; line?: string }>;
  timeline?: SandboxEvent[];
  environment?: { os?: string; isolation_label?: string };
};

const ORDER: [string, string][] = [
  ["resolve", "Resolve"],
  ["vulnerabilities", "Vulnerabilities"],
  ["install", "Install behaviour"],
  ["build_test", "Build and tests"],
  ["react", "React security"],
  ["summary", "Overall"],
];

/* Result pill. A row with no result is Queued, never Pass. */
function pill(status?: string): { cls: string; text: string; icon: string } {
  if (status === "pass") return { cls: "pass", text: "Pass", icon: "M3 8.5l3.2 3.2L13 4.8" };
  if (status === "fail") return { cls: "fail", text: "Fail", icon: "M4 4l8 8M12 4l-8 8" };
  if (status === "warn") return { cls: "warn", text: "Warn", icon: "M8 3v6M8 12v.5" };
  if (status === "running") return { cls: "run", text: "Running", icon: "" };
  return { cls: "queued", text: "Queued", icon: "" };
}

const DONE = new Set(["pass", "warn", "fail"]);

function Mark({ d }: { d: string }) {
  return (
    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={d} />
    </svg>
  );
}

function clock(ts?: string): string {
  if (!ts) return "";
  const at = new Date(ts);
  return Number.isNaN(at.getTime()) ? "" : at.toLocaleTimeString([], { hour12: false });
}

/* Rows from the final report, or filled stage by stage from the live feed while it runs. */
export function sandboxRows(view: SandboxView): SandboxRow[] {
  if (view.rows?.length) return view.rows;
  return ORDER.map(([key, label]) => {
    if (key === "summary") {
      return { key, label, status: view.state === "timed_out" ? "fail" : view.state ?? "waiting", line: view.headline ?? "" };
    }
    const stage = view.stages?.[key];
    return { key, label, status: stage?.status ?? (view.state === "running" ? "waiting" : "none"), line: stage?.line ?? "" };
  });
}

function sandboxProgress(view: SandboxView): { done: number; failed: number; total: number } {
  const rows = sandboxRows(view);
  return { done: rows.filter((row) => DONE.has(row.status)).length, failed: rows.filter((row) => row.status === "fail").length, total: rows.length };
}

/* The slim strip under the receipt: the last three events, the count, and Open. Nothing when there is no run. */
export function SandboxTicker({ view, onOpen }: { view: SandboxView; onOpen: () => void }) {
  if (!view.state) return null;
  const events = (view.timeline ?? []).slice(-3);
  const progress = sandboxProgress(view);
  const rows = sandboxRows(view).filter((row) => row.key !== "summary" && (row.status === "fail" || row.status === "warn"));
  const running = view.state === "running";
  return (
    <div className={`ticker glass strong${running ? " is-live" : ""}`} aria-label="Sandbox feed">
      <span className="src">
        <i aria-hidden="true" />
        Sandbox
      </span>
      <span className="evs">
        {events.length
          ? events.map((event, index) => (
              <span key={event.seq} className={event.denied ? "is-denied" : index === events.length - 1 ? "is-new" : undefined}>
                {event.text}
              </span>
            ))
          : rows.slice(0, 3).map((row) => (
              <span key={row.key} className={row.status === "fail" ? "is-denied" : undefined}>
                {row.label.toLowerCase()} {row.status}
              </span>
            ))}
      </span>
      <span className="cnt">
        {progress.done} of {progress.total}
        {progress.failed ? ` · ${progress.failed} failed` : ""}
      </span>
      <a
        href="#sandbox"
        onClick={(event) => {
          event.preventDefault();
          onOpen();
        }}
      >
        Open
        <Mark d="M6 3.5L10.5 8 6 12.5" />
      </a>
    </div>
  );
}

/* Plain list of what failed or needs a look: failed stages first, then warnings, then the denied actions the
   sandbox saw. Nothing renders when every stage passed. Text comes from the report; nothing is made up here. */
function WhatWentWrong({ rows, feed }: { rows: SandboxRow[]; feed: SandboxEvent[] }) {
  const bad = rows.filter((row) => row.key !== "summary" && (row.status === "fail" || row.status === "warn"));
  const denied = Array.from(new Set(feed.filter((event) => event.denied).map((event) => event.text))).slice(0, 4);
  if (!bad.length && !denied.length) return null;
  bad.sort((a, b) => (a.status === b.status ? 0 : a.status === "fail" ? -1 : 1));
  return (
    <div className="sandbox-wrong" role="region" aria-label="What went wrong">
      <h3>What went wrong</h3>
      <ul>
        {bad.map((row) => (
          <li key={row.key} data-status={row.status}>
            <span className={`tag ${row.status}`}>{row.status === "fail" ? "Fail" : "Warn"}</span>
            <span>
              <b>{row.label}.</b> {row.line || row.findings?.[0]?.text || ""}
            </span>
          </li>
        ))}
        {denied.map((text) => (
          <li key={text} data-status="denied">
            <span className="tag fail">Blocked</span>
            <span className="mono">{text}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/* A stage page opens its row and brings it into view. */
function openRow(el: HTMLLIElement | null) {
  const details = el?.querySelector("details");
  if (details && !details.open) details.open = true;
  el?.scrollIntoView({ block: "nearest" });
}

export function SandboxPanel({ view, openKey }: { view: SandboxView; openKey?: string }) {
  const rows = sandboxRows(view);
  const timeline = view.timeline ?? [];
  const feed = timeline.slice(-50);
  const running = view.state === "running";
  const progress = sandboxProgress(view);
  const where = [view.environment?.isolation_label, view.environment?.os].filter(Boolean).join(" · ");
  return (
    <section className="sandbox glass strong" aria-label="Sandbox" data-state={view.state}>
      <div className="head">
        <h2>Sandbox</h2>
        {where ? <span className="mono where">{where}</span> : null}
        {view.replay ? <span className="tag dash">{view.label || "REPLAY"}</span> : null}
        <span className="prog">
          <span className="bar" aria-hidden="true">
            {rows.map((row) => (
              <i key={row.key} className={pill(row.status).cls} />
            ))}
          </span>
          {progress.done} of {progress.total} done
        </span>
      </div>
      {view.headline ? <p className="sandbox-headline">{view.headline}</p> : null}
      <WhatWentWrong rows={rows} feed={timeline} />
      <ol className="checks">
        {rows.map((row) => {
          const p = pill(row.key === "summary" && running ? "running" : row.status);
          return (
            <li key={row.key} className={`check ${p.cls}`} data-status={row.status} ref={row.key === openKey ? openRow : undefined}>
              <details>
                <summary>
                  <span className={`tag ${p.cls}`}>
                    {p.icon ? <Mark d={p.icon} /> : p.cls === "run" ? <span className="dots3" aria-hidden="true" /> : null}
                    {p.text}
                  </span>
                  <span>
                    <b>{row.label}</b>
                    <span className="one">{row.line || (p.cls === "queued" ? "Not started." : "")}</span>
                  </span>
                </summary>
                {row.findings?.length ? (
                  <ul className="more">
                    {row.findings.map((item, index) => (
                      <li key={index}>
                        <span className="lvl">{item.level}</span> {item.text}
                        {item.observed_by ? <span className="by"> · {item.observed_by}</span> : null}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="more">No details yet.</p>
                )}
              </details>
            </li>
          );
        })}
      </ol>
      <div className="feedcol term" role="group" aria-label="Sandbox terminal">
        <div className="term-bar">
          <span className="term-dots" aria-hidden="true">
            <i />
            <i />
            <i />
          </span>
          <span className="term-title">sandbox{view.run_id ? ` · ${view.run_id}` : ""}</span>
          <span className="term-net">network off</span>
        </div>
        {feed.length ? (
          <ol className="feed" aria-live="polite" aria-label="Sandbox events, newest last">
            {feed.map((event, index) => (
              <li
                key={event.seq}
                className={`${event.denied ? "sandbox-event is-denied" : "sandbox-event"}${index === feed.length - 1 ? " is-new" : ""}`}
                data-type={event.type}
              >
                <time>{clock(event.ts)}</time>
                <span className="s">{event.stage}</span>
                <span className="t">
                  {event.denied ? <i className="sdot" aria-hidden="true" /> : null}
                  {event.text}
                </span>
              </li>
            ))}
          </ol>
        ) : (
          <p className="feed-empty" aria-live="polite">
            {running ? "Waiting for the first event." : "This run sent no live events. The checklist is from its report."}
          </p>
        )}
        <p className="foot">
          {running ? <span className="dots3 is-live" aria-hidden="true" /> : null}
          {running ? "streaming" : view.state === "timed_out" ? "timed out" : "finished"} · {timeline.length} events
        </p>
      </div>
    </section>
  );
}
