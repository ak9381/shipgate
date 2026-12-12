/* One page per card. Every value is read from the gate or a side API on this server. A missing value says so. */

import { useState, type ReactNode } from "react";
import { apiUrl } from "../api";
import { auditLabel, clock, conversation, sinkLine, usd, events, firstEvent, goBound, lastEvent, lastRefusal, liveRan, payload, plainWhy, sentence, shipped, type AuditEvent, type Gate } from "../derive";
import { cardChecks, DOES, flipTiming, liveTurns, readTime, reasonRows, shortSha, STAGE_KEY, type Journey, type NodeId, type NState, type NView } from "../flow";
import { receiptOf, short } from "../digest";
import { CompareMark, Hash } from "../Receipt";
import { CallRecord } from "../CallRecord";
import type { Economics, Meter, SinkStatus, Timeline, Verify } from "../types";
import { NodePage, Rows, type FactRow, type PathItem } from "./NodePage";
import { TITLES, type PageId } from "./meta";

const STEP_OF: Partial<Record<PageId, number>> = {
  change: 1, npm: 2, osv: 2, install: 2, kind: 2, sandbox: 3, resolve: 3, vulns: 3, behave: 3, build: 3, react: 3, call: 4, reason: 5, bind: 6, rehash: 6,
};
const STEP_NAME = ["Change", "Checks", "Sandbox", "Call", "Reason", "Go"];


function item(id: PageId | undefined): PathItem | undefined {
  return id ? { id, title: TITLES[id] } : undefined;
}

/* The ending this release took, as a page id. Re-hash points forward to it, not always to Released. */
function outcomePage(j: Journey): PageId | undefined {
  if (!j.outcome) return undefined;
  return j.outcome === "rolled_back" ? "released" : j.outcome;
}

function pathFor(id: PageId, j?: Journey): { prev?: PathItem; next?: PathItem } {
  const main: Partial<Record<PageId, [PageId | undefined, PageId | undefined]>> = {
    change: [undefined, "npm"],
    npm: ["change", "osv"],
    osv: ["npm", "install"],
    install: ["osv", "kind"],
    kind: ["install", "sandbox"],
    sandbox: ["kind", "call"],
    resolve: ["sandbox", "vulns"],
    vulns: ["resolve", "behave"],
    behave: ["vulns", "build"],
    build: ["behave", "react"],
    react: ["build", "call"],
    call: ["sandbox", "reason"],
    reason: ["call", "bind"],
    bind: ["reason", "rehash"],
    rehash: ["bind", "released"],
    released: ["rehash", "audit"],
    canary: ["kind", "audit"],
    refused: ["rehash", "audit"],
    held: ["call", "audit"],
    blocked: ["kind", "audit"],
    audit: ["rehash", "cloud"],
    cloud: ["audit", "latency"],
    latency: ["cloud", "cost"],
    cost: ["latency", "approvers"],
    approvers: ["cost", "judges"],
    judges: ["approvers", undefined],
  };
  const [prev, next] = main[id] ?? [undefined, undefined];
  const ending = j ? outcomePage(j) : undefined;
  if (id === "rehash" && ending) return { prev: item(prev), next: item(ending) };
  return { prev: item(prev), next: item(next) };
}

function stepLabel(id: PageId): string {
  const n = STEP_OF[id];
  if (n) return `Step ${n} of 6 · ${STEP_NAME[n - 1]}`;
  if (["released", "canary", "refused", "held", "blocked"].includes(id)) return "Outcome";
  if (id === "judges") return "Evidence";
  return "Record";
}

export type PageCtx = {
  gate: Gate | null;
  j: Journey;
  view: Record<NodeId, NView>;
  verify: Verify | null;
  /* With no release selected: the newest finished release (else the newest), and its chain and sink. */
  latest?: Gate | null;
  latestVerify?: Verify | null;
  latestSink?: SinkStatus | null;
  openLatest?: () => void;
  sink: SinkStatus | null;
  insertId: string | null;
  meter: Meter | null;
  economics: Economics | null;
  timeline: Timeline | null;
  onBack: () => void;
  /* Pages whose body lives in App.tsx (pinned strings) or in an existing view. */
  body?: ReactNode;
  testLink?: ReactNode;
};

function decisionRows(gate: Gate | null): FactRow[] {
  return events(gate)
    .filter((event) => event.kind === "voice.decision")
    .map((event) => {
      const body = payload(event);
      const ok = body.accepted === true;
      return { status: (ok ? "ok" : "no") as NState, word: ok ? "Accepted" : "Refused", name: `“${String(body.intent ?? "")}”`, line: ok ? `bound to ${short(String(body.artefact_sha256 ?? ""))}` : sentence(body.reason || "refused"), time: clock(event.ts), raw: body };
    });
}

function checkRows(gate: Gate | null, id: string): FactRow[] {
  return cardChecks(gate, id).map((check) => ({
    status: (check.decision === "block" ? "no" : check.decision === "hold" ? "warn" : "ok") as NState,
    word: check.decision === "block" ? "Blocked" : check.decision === "hold" ? "Flag" : "Pass",
    name: sentence(check.name).replace(/\.$/, ""),
    line: sentence(check.reason),
    time: readTime(check.source) || (/fixture/i.test(String(check.source ?? "")) ? "fixture" : ""),
    raw: check as unknown as Record<string, unknown>,
  }));
}

function Kv({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="pg-kv">
      {rows.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd className="mono">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function ReceiptBig({ gate }: { gate: Gate }) {
  const r = receiptOf(gate);
  const timing = flipTiming(gate);
  return (
    <div className="pg-receipt">
      <p className="pg-receipt-head">
        <span>The receipt · Ship Gate check</span>
        {timing ? <span className="mono">{timing === "after" ? "you flipped one bit (test)" : "one bit changed before the yes (test)"}</span> : null}
      </p>
      <div className="pg-receipt-pair">
        <div>
          <span className="lab">Said yes to</span>
          <Hash hex={r.said} none="no yes yet" />
        </div>
        <CompareMark compare={r.compare} size={20} />
        <div>
          <span className="lab">Build now</span>
          <Hash hex={r.now} against={r.compare === "ne" ? r.said : undefined} none={r.said ? "not hashed yet" : "none yet"} />
        </div>
      </div>
    </div>
  );
}

function eventIndex(gate: Gate, event: AuditEvent | undefined): string {
  if (!event) return "";
  const index = events(gate).indexOf(event);
  return index >= 0 ? `#${index + 1}` : "";
}

function AuditTable({ gate }: { gate: Gate }) {
  const [filter, setFilter] = useState("all");
  const groups: Record<string, (kind: string) => boolean> = {
    all: () => true,
    checks: (kind) => /^(gate|scan|evidence|verdict|tier|sandbox)\./.test(kind),
    voice: (kind) => /^(voice|live|page|signals)\./.test(kind),
    reviewer: (kind) => /^review/.test(kind),
    release: (kind) => /^(tool|fixture|rollout|allow_once)\./.test(kind),
    desk: (kind) => /^console\./.test(kind),
  };
  const names: Record<string, string> = { all: "All", checks: "Checks", voice: "Call and voice", reviewer: "Reviewer", release: "Release", desk: "Desk" };
  const list = events(gate);
  const shown = list.map((event, index) => ({ event, index })).filter(({ event }) => groups[filter](event.kind));
  return (
    <div className="pg-audit">
      <div className="pg-filter" role="group" aria-label="Filter events">
        {Object.keys(groups).map((key) => (
          <button key={key} type="button" className="pg-filterbtn" aria-pressed={filter === key} onClick={() => setFilter(key)}>
            {names[key]} <span className="mono">{list.filter((event) => groups[key](event.kind)).length}</span>
          </button>
        ))}
      </div>
      <div className="pg-tablewrap">
        <table className="pg-table">
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">Time</th>
              <th scope="col">Event</th>
              <th scope="col">Kind</th>
              <th scope="col">Hash</th>
              <th scope="col">Previous</th>
            </tr>
          </thead>
          <tbody>
            {shown.map(({ event, index }) => (
              <tr key={`${event.hash}-${index}`}>
                <td className="mono">{index + 1}</td>
                <td className="mono">{event.ts ? new Date(event.ts).toLocaleTimeString([], { hour12: false }) : ""}</td>
                <td>{auditLabel(event).text}</td>
                <td className="mono">{event.kind}</td>
                <td className="mono">{event.hash.slice(0, 10)}</td>
                <td className="mono">{String(event.prev_hash ?? "").slice(0, 10) || "genesis"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function CardPage({ id, ctx }: { id: PageId; ctx: PageCtx }) {
  const { gate, j, view } = ctx;
  const node = (id in view ? view[id as NodeId] : null) as NView | null;
  const meta = gate ? [gate.repo, String(gate.package_source?.package || gate.package || "").replace(/@(?=[^@]*$)/, " "), `build ${shortSha(gate)}`].filter(Boolean).join(" · ") : "no release selected";
  const latestName = ctx.latest ? `${ctx.latest.repo} · build ${shortSha(ctx.latest)}` : "";
  const notice =
    !gate && ctx.openLatest ? (
      <p className="pg-notice">
        No release selected.{" "}
        <button type="button" className="link pg-linkbtn" onClick={ctx.openLatest}>
          Open the latest release
        </button>
        <span className="mono"> {latestName}</span>
      </p>
    ) : undefined;
  const base = {
    notice,
    title: TITLES[id],
    step: stepLabel(id),
    state: (node?.state ?? "todo") as NState,
    word: node?.word ?? "",
    does: "",
    meta,
    path: pathFor(id, j),
    onBack: ctx.onBack,
  };
  const noGate = (
    <p className="pg-empty">{ctx.latest ? "No release selected. Open the latest release above, or start one from the canvas." : "No release on this canvas yet. Start one from the canvas."}</p>
  );
  const nextFor = (next: PageId) => item(next);

  switch (id) {
    case "change": {
      const ci = (gate as (Gate & { ci?: { run_url?: string } }) | null)?.ci?.run_url;
      return (
        <NodePage
          {...base}
          does="Receives one change and gives it a build digest."
          found={
            gate ? (
              <Kv
                rows={[
                  ["Source", gate.kind === "ci" ? "from CI (webhook)" : gate.package_source?.kind === "fixture" ? "replay, fictional data" : "typed here"],
                  ["Service", gate.repo],
                  ["Package", String(gate.package_source?.package || gate.package || "none")],
                  ["Change kind", gate.change_kind || gate.kind || "release"],
                  ["Digest", <Hash key="d" hex={gate.artefact_sha256} none="none" groups={4} />],
                  ["Opened", clock(gate.created_at)],
                  ["CI run", ci ? <a key="ci" className="link" href={ci} target="_blank" rel="noreferrer">{ci.replace(/^https:\/\/github\.com\//, "")}</a> : gate.kind === "ci" ? "no run link" : "not from CI"],
                ]}
              />
            ) : (
              noGate
            )
          }
          why={gate ? "A change always opens a gate. The digest is what any yes will be bound to." : "Nothing is waiting."}
          next="Four automatic checks read the package and sort the change."
          nextLink={nextFor("npm")}
        />
      );
    }
    case "npm":
    case "osv":
    case "install":
    case "kind": {
      const rows = checkRows(gate, id);
      const does: Record<string, string> = {
        npm: "Reads the package from npm, live.",
        osv: "Looks up known flaws for this exact version.",
        install: "Finds code that runs at install.",
        kind: "Runs every check and sorts the change so the right rule applies.",
      };
      const excerpts = id === "install" ? (gate?.findings ?? []).filter((finding) => /install/i.test(finding.detail ?? "")) : [];
      return (
        <NodePage
          {...base}
          does={does[id]}
          found={
            gate ? (
              <>
                {id === "kind" ? (
                  <Kv
                    rows={[
                      ["Type", gate.change_kind || gate.kind || "release"],
                      ["Rule", gate.tier?.tier ?? "not recorded"],
                      ["Incident class", gate.incident_class || "not recorded"],
                    ]}
                  />
                ) : null}
                <Rows rows={rows} empty="No check of this kind ran on this change." />
                {excerpts.map((finding, index) => (
                  <div className="pg-excerpt" key={index}>
                    <p className="pg-name">{sentence(finding.summary)}</p>
                    {(finding as { excerpt_text?: string }).excerpt_text ? <pre className="pg-raw mono">{(finding as { excerpt_text?: string }).excerpt_text}</pre> : null}
                  </div>
                ))}
              </>
            ) : (
              noGate
            )
          }
          why={node?.state === "warn" ? `${node.line} A person has to say why before this goes on.` : node?.state === "no" ? `${node.line} Nothing can talk it through.` : node?.state === "ok" ? "Nothing here needs a person." : "Not run yet."}
          next={id === "kind" ? "The gate decides: hold for a call, canary, or block." : "The other checks finish, then the gate decides."}
          nextLink={nextFor(id === "kind" ? "sandbox" : (pathFor(id).next?.id as PageId))}
        />
      );
    }
    case "sandbox":
    case "resolve":
    case "vulns":
    case "behave":
    case "build":
    case "react": {
      const box = (gate?.sandbox ?? {}) as NonNullable<Gate["sandbox"]> & { run_url?: string; route?: string };
      const row = id === "sandbox" ? null : (box.rows ?? []).find((r) => r.key === STAGE_KEY[id]);
      return (
        <NodePage
          {...base}
          wide
          does={id === "sandbox" ? "Installs and builds the change on a throwaway CI runner with the network cut, and reports what it did." : DOES[id]}
          found={box.state ? ctx.body : <p className="pg-empty">No sandbox run was asked for on this release. The checks went straight to the call.</p>}
          why={
            <>
              <p>{box.state ? (row ? sentence(row.line) : sentence(box.headline ?? "")) : "Sandbox runs only when the change asks for one."}</p>
              <p className="quiet">Runner text is untrusted. It is quoted, never obeyed.</p>
              {box.run_url ? (
                <p>
                  <a className="link" href={box.run_url} target="_blank" rel="noreferrer">
                    Actions run
                  </a>
                </p>
              ) : box.run_id ? (
                <p className="mono quiet">run {box.run_id}</p>
              ) : null}
            </>
          }
          next={box.route === "block" ? "Blocked. Nothing was sent and no call was made." : box.state === "running" ? "When it reports, the phone rings." : "The phone rings with what it found."}
          nextLink={nextFor(box.route === "block" ? "blocked" : "call")}
        />
      );
    }
    case "call": {
      const alerted = firstEvent(gate, "voice.alerted");
      const answered = firstEvent(gate, (event) => ["voice.prompt_spoken", "live.opened", "voice.decision", "reviewer.verdict"].includes(event.kind));
      return (
        <NodePage
          {...base}
          does="Holds the release and rings the approver. The gate says why first."
          found={
            gate ? (
              <>
              <Kv
                rows={[
                  ["Paged at", alerted ? clock(alerted.ts) : "not paged"],
                  ["Answered at", answered ? clock(answered.ts) : "ringing"],
                  ["Last line said", String(gate.session?.prompt_short || gate.session?.prompt || "none")],
                  ["Voice", liveRan(gate) ? "Gemini Live" : "browser voice on the phone, not Gemini Live"],
                  ["Turns", liveRan(gate) ? String(gate.live?.turns ?? 0) : "not counted outside Gemini Live"],
                ]}
              />
              <CallRecord gate={gate} />
              </>
            ) : (
              noGate
            )
          }
          why={gate ? plainWhy(gate) || "A check held it." : "Nothing is ringing."}
          next="The approver hears why, then says why it is needed."
          nextLink={nextFor("reason")}
        />
      );
    }
    case "reason": {
      const lines = gate ? conversation(gate, []) : [];
      const verdicts = events(gate).filter((event) => event.kind === "reviewer.verdict");
      const turns = gate ? reasonRows(gate) : [];
      const rows: FactRow[] = lines.map((line) => ({
        status: line.tone === "bound" ? "ok" : line.tone === "refused" ? "no" : line.tone === "held" ? "warn" : undefined,
        word: line.tag ?? "",
        name: `${line.who}${line.whoNote ? ` (${line.whoNote})` : ""}`,
        line: [line.act, line.text].filter(Boolean).join(" "),
        time: line.whoNote === "typed" ? "typed" : line.who === "You" ? (liveTurns(gate).length ? "" : "not measured") : "",
      }));
      return (
        <NodePage
          {...base}
          does="The approver says why, and a reviewer checks the reason. A go only counts after a pass."
          found={
            gate ? (
              <>
                <CallRecord gate={gate} />
                <details className="pg-more">
                  <summary>Every voice event</summary>
                  <Rows rows={rows} empty="No words yet." />
                </details>
              </>
            ) : (
              noGate
            )
          }
          why={
            verdicts.length ? (
              <>
                {verdicts.map((event, index) => {
                  const body = payload(event);
                  return (
                    <p key={index}>
                      <b>{String(body.verdict) === "pass" ? "Passed" : String(body.verdict) === "escalate" ? "Escalated" : "Asked again"}.</b> {((body.reasons as string[] | undefined) ?? []).map((r) => sentence(r)).join(" ")}{" "}
                      <span className="mono quiet">{String(body.label ?? "")}</span>
                    </p>
                  );
                })}
                <p className="quiet">Voice turn time: {turns.some((t) => /\d ms/.test(t.m ?? "")) ? "measured per turn above" : "not measured on this run"}.</p>
              </>
            ) : (
              "No reason given yet. A bare go is refused until one passes."
            )
          }
          next={view.reason.state === "ok" ? "The approver says go. It binds to this build." : "The approver gives a reason. The reviewer checks it."}
          nextLink={nextFor("bind")}
        />
      );
    }
    case "bind": {
      const go = lastEvent(gate, (event) => event.kind === "voice.decision" && payload(event).accepted === true && String(payload(event).intent) === "go");
      const readback = lastEvent(gate, "voice.readback");
      const typed = events(gate).some((event) => event.kind === "voice.typed" && payload(event).intent === "go");
      return (
        <NodePage
          {...base}
          does="Binds the spoken go to one build digest."
          found={
            gate ? (
              <>
                <Kv
                  rows={[
                    ["Go heard at", go ? clock(go.ts) : "no go bound"],
                    ["Channel", go ? (typed ? "typed" : "spoken") : "none"],
                    ["Bound to", go ? <Hash key="b" hex={String(payload(go).artefact_sha256 ?? gate.artefact_sha256)} none="none" groups={4} /> : "nothing yet"],
                    ["Readback", readback ? `${String(payload(readback).result ?? "").replace("_", " ")}, ${String(payload(readback).mode ?? "")}` : "not on the record"],
                  ]}
                />
                <Rows rows={decisionRows(gate)} empty="No spoken decision yet." />
              </>
            ) : (
              noGate
            )
          }
          why={goBound(gate as Gate) ? "A reason passed, then a go was heard. The yes counts for this digest only." : "The go opens only after the reviewer passes a reason."}
          next="The release call hashes the build again and compares."
          nextLink={nextFor("rehash")}
        />
      );
    }
    case "rehash": {
      const refusal = gate ? lastRefusal(gate) : undefined;
      const release = lastEvent(gate, (event) => ["tool.go", "tool.rejected", "tool.refused"].includes(event.kind));
      const go = lastEvent(gate, (event) => event.kind === "voice.decision" && payload(event).accepted === true);
      const readback = lastEvent(gate, "voice.readback");
      const r = gate ? receiptOf(gate) : null;
      const timing = flipTiming(gate);
      return (
        <NodePage
          {...base}
          does="When the release is called, the server hashes the build again and compares it with the digest the yes was bound to."
          found={
            gate ? (
              <>
                <ReceiptBig gate={gate} />
                <Rows
                  rows={[
                    { name: "Go heard", line: go ? clock(go.ts) : "no yes bound", time: go ? "voice session" : "" },
                    { name: "Bound to digest", line: r?.said ? `${short(r.said)}…` : "nothing yet" },
                    { name: "Readback", line: readback ? String(payload(readback).result ?? "").replace("_", " ") : "not on the record", time: "extra proof only" },
                    { name: "Release call", line: release ? clock(release.ts) : "not called yet", time: release ? "server hashed the build again" : "" },
                    {
                      status: refusal ? "no" : shipped(gate) ? "ok" : undefined,
                      word: refusal ? "409" : shipped(gate) ? "200" : "",
                      name: "Result",
                      line: refusal ? `409 ${sentence(payload(refusal).reason)}` : shipped(gate) ? "same bytes, rollout started" : "waiting",
                      time: refusal ? "nothing shipped" : "",
                    },
                    { name: "Audit event", line: release ? `${eventIndex(gate, release)} ${release.kind}` : "none yet", time: ctx.verify?.result ? `chain ${ctx.verify.result === "ok" ? "intact" : "broken"}` : "" },
                  ]}
                  empty=""
                />
              </>
            ) : (
              noGate
            )
          }
          whyTitle={refusal ? "Why it was refused" : "Why it passed"}
          why={
            refusal ? (
              <>
                <p>{goBound(gate as Gate) ? "The build changed after the yes. The marked groups differ, so the yes does not count for it." : "The build changed before the go, so the go was refused at once."}</p>
                {timing ? <p className="quiet">{timing === "after" ? "You flipped one bit as a test, after the yes." : "One bit was changed as a test, before the yes."}</p> : null}
                <p className="quiet">The spoken readback is extra proof. The server compare is what decides.</p>
              </>
            ) : shipped(gate as Gate) ? (
              "Same bytes as the yes. The rollout started."
            ) : (
              "Nothing to compare until a go is bound and the release is called."
            )
          }
          next={refusal ? "The gate is closed and the record is sealed. Start another release for the new build." : "Same bytes roll out. Changed bytes are refused with a 409."}
          nextLink={nextFor(refusal ? "refused" : "audit")}
          extra={
            ctx.testLink ? (
              <section className="glass strong pg-card">
                <h2 className="pg-h">Try it yourself</h2>
                <div className="pg-prose">{ctx.testLink}</div>
              </section>
            ) : null
          }
        />
      );
    }
    case "released":
    case "canary":
    case "refused":
    case "held":
    case "blocked": {
      const taken = node?.state !== "skip" && node?.state !== "todo";
      const meaning: Record<string, string> = {
        released: "The same bytes the yes was bound to started rolling out. Wider only by the approver’s voice.",
        canary: "A config push inside every limit goes to the canary ring with no phone page.",
        refused: "The release call found different bytes from the yes. Nothing shipped.",
        held: "Silence, a spoken hold, an escalation or a wrong readback keeps it held. Nothing ships.",
        blocked: "A check or the sandbox blocked it before any call. Nothing was sent.",
      };
      return (
        <NodePage
          {...base}
          does={meaning[id]}
          found={gate ? <p className="pg-lead">{taken ? j.sentence : j.outcome ? `Not taken on this run. This run ended ${j.word}.` : "No ending yet on this run."}</p> : noGate}
          whyTitle={taken ? "Why it was taken" : "Why not"}
          why={taken ? j.now : j.outcome ? "Only one ending is taken per release." : "The release is still moving."}
          next={taken ? j.next : "Nothing. This ending was not taken."}
          nextLink={nextFor("audit")}
          extra={ctx.testLink && id === "released" && taken ? <section className="glass strong pg-card"><h2 className="pg-h">Try it yourself</h2><div className="pg-prose">{ctx.testLink}</div></section> : null}
        />
      );
    }
    case "audit": {
      const v = gate ? ctx.verify : ctx.latestVerify;
      const scope = gate ? "on this gate" : "on the latest release";
      return (
        <NodePage
          {...base}
          wide
          does="Every event is chained by hash and re-walked on request."
          found={gate ? <AuditTable gate={gate} /> : noGate}
          whyTitle="Chain verify"
          why={
            v?.result ? (
              <p>
                {v.result === "ok" ? "Intact." : `Broken at event ${v.broken_at ?? "unknown"}.`} {v.chain_count ?? 0} events re-walked from genesis, {v.gate_events ?? 0} {scope}.
              </p>
            ) : ctx.latest ? (
              "Reading the chain."
            ) : (
              "No events yet. Start a release to fill the chain."
            )
          }
          next={
            gate || ctx.latest ? (
              <p className="pg-links">
                <a className="link mono" href={apiUrl(`/api/v1/gates/${(gate ?? ctx.latest)?.id}/audit-verify`)} target="_blank" rel="noreferrer">audit-verify</a>
                <a className="link mono" href={apiUrl(`/api/v1/gates/${(gate ?? ctx.latest)?.id}/audit-export`)} target="_blank" rel="noreferrer">audit-export</a>
                <a className="link mono" href={apiUrl(`/api/v1/gates/${(gate ?? ctx.latest)?.id}/compliance-report?format=md`)}>compliance report</a>
              </p>
            ) : (
              "Start a release to fill the chain."
            )
          }
          nextLink={nextFor("cloud")}
        />
      );
    }
    case "cloud": {
      const sink = gate ? ctx.sink : (ctx.latestSink ?? null);
      const ids = sink?.integrated ? (sink.insert_ids ?? []) : [];
      return (
        <NodePage
          {...base}
          does="Writes each event to Cloud Logging with its entry id."
          found={
            <>
              <Kv
                rows={[
                  ["Sink", sink?.sink ?? "not reported"],
                  ["Written", gate || !ctx.latest ? sinkLine(sink) : `${sinkLine(sink)} · latest release`],
                  ["Log name", sink?.log_name ?? "none"],
                  ["Last entry", ctx.insertId ?? (ids.length ? ids[ids.length - 1] : "none")],
                  ["Last error", sink?.last_error ?? "none"],
                ]}
              />
              {ids.length ? (
                <ul className="pg-ids mono">
                  {ids.slice(-12).map((value) => (
                    <li key={value}>{value}</li>
                  ))}
                </ul>
              ) : null}
            </>
          }
          whyTitle="What it is"
          why={<p>Cloud Logging audit sink. Not a Gemini Enterprise integration.</p>}
          next="The local hash chain stays the source of truth. The sink is a copy."
          nextLink={nextFor("latency")}
        />
      );
    }
    case "cost": {
      const cost = ctx.meter?.per_decision;
      const priced = typeof cost?.usd === "number" && (cost?.n ?? 0) > 0;
      const econ = ctx.economics;
      return (
        <NodePage
          {...base}
          does="What one decision cost, from measured token and audio use at list price."
          found={
            <>
              <Kv
                rows={[
                  ["Per decision", priced ? `${usd(cost?.usd as number)} · n ${cost?.n} · list price` : "not measured"],
                  ["Price read on", cost?.read_on ?? "not read"],
                  ["Source", cost?.source ?? "none"],
                  ...Object.entries(cost?.breakdown ?? {}).map(([k, v]) => [k.replace(/_/g, " "), typeof v === "number" ? `${usd(v)} · list price` : String(v)] as [string, ReactNode]),
                ]}
              />
              {econ?.result ? (
                <Kv
                  rows={[
                    ["Monthly total · ASSUMPTION", typeof econ.result.monthly_total_usd === "number" ? `${usd(econ.result.monthly_total_usd)}` : "not loaded"],
                    ["Per developer · ASSUMPTION", typeof econ.result.per_dev_usd === "number" ? `${usd(econ.result.per_dev_usd)}` : "not loaded"],
                  ]}
                />
              ) : null}
            </>
          }
          whyTitle="Why this number"
          why={priced ? "Measured on real Gemini runs only. A list price, not a bill." : cost?.reason ? sentence(cost.reason) : "No measured Gemini run yet, so there is no number. The fake model costs nothing and is not counted."}
          next="Monthly figures are a model with stated assumptions, labelled ASSUMPTION."
          nextLink={nextFor("approvers")}
        />
      );
    }
    default: {
      /* latency, approvers, judges, replica: the body comes from App.tsx or an existing view. */
      const copy: Record<string, { does: string; whyTitle: string; why: ReactNode; next: string; nextId?: PageId }> = {
        latency: { whyTitle: "Where the times come from", does: "How long each part took, measured. A missing number reads not measured.", why: "Times come from the audit log and the voice relay. Nothing is seeded.", next: "Cost uses the same measured runs.", nextId: "cost" },
        approvers: {
          whyTitle: "What it shows",
          does: "Shows how each answer was given, so the team can see when one more question was asked and why.",
          why: (
            <>
              <p>Your team sees how you answered: tone, pitch, pace, pauses and wording, with your name. Never anything else about you.</p>
              <p className="quiet">It never approves. It never blocks by itself.</p>
            </>
          ),
          next: "A low band asks one more question, once.",
          nextId: "judges",
        },
        judges: { whyTitle: "How to read it", does: "The three things judges asked for, each with its number and one link.", why: "Never fills in a number that was not measured.", next: "See the same release without Ship Gate: one tap, nothing checked.", nextId: "replica" },
        replica: { whyTitle: "What it shows", does: "A one-tap approval, simulated in this browser. It calls no API and touches no gate.", why: "Nobody asked why, and nothing compared the bytes.", next: "Back to the real gate.", nextId: "judges" },
      };
      const c = copy[id] ?? { does: "", whyTitle: "Why it held or passed", why: "", next: "" };
      return <NodePage {...base} wide does={c.does} found={ctx.body} whyTitle={c.whyTitle} why={c.why} next={c.next} nextLink={c.nextId ? nextFor(c.nextId) : undefined} />;
    }
  }
}

