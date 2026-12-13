/* Ship Gate console, flow v2: one workflow canvas, a fixed dock, a journey pill, a page per card,
   and the approver phone on this laptop. Everything on screen is derived from the gate's own fields. */

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { postJson, readHealth, readJson, readLaptops, wsUrl, type Health } from "./api";
import { Canvas } from "./Canvas";
import { clampCam, fitCam, followCam, inView, type Area, type Cam } from "./camera";
import {
  clock,
  events,
  goBound,
  liveRan,
  modelTruth,
  msText,
  phoneSpoke,
  runMode,
  sinkLine,
  usd,
  type Gate,
} from "./derive";
import { flipTiming, journey, laneCameraIds, laneEdgeList, laneEdgeStates, laneNodes, median, outcomeOf, STEP_NAMES, type Journey, type Lens, type Mark, type NodeId } from "./flow";
import { laneOf } from "./lanes";
import { Icon } from "./icons";
import { InstallsView } from "./InstallsPage";
import { isInstallGate, tabFromUrl, toneOf, type Laptop } from "./installs";
import { JudgesView } from "./Judges";
import { CardPage } from "./nodes/pages";
import { isPageId, TITLES, type PageId } from "./nodes/meta";
import { PairPanel } from "./PairPanel";
import { PhonePanel, type BeforeRelease, type PanelHandle } from "./PhonePanel";
import { Digest, Hash } from "./Receipt";
import { SandboxPanel } from "./Sandbox";
import { SetupView } from "./Setup";
import { isTrialTeam, TRIAL_LABEL } from "./setupApi";
import { ApproversView } from "./Signals";
import { cohortLabel, heldSummary } from "./cohorts";
import type { AuditExport, Economics, Meter, ReleaseLine, Timeline, Verify } from "./types";

type FlipResult = { ok: boolean; status: number; text: string };

const SEGMENTS = ["scan_ms", "voice_dispatch_ms", "human_turn_ms", "release_commit_ms", "total_e2e_ms"] as const;
const DEMO_LINE = "ship demo-payments";
/* The top bar plus the step row under it (or the tab row on small screens). */
const TOP_H = 124;
const TOP_H_SMALL = 172;

function flagFromUrl(name: string): boolean {
  const value = new URLSearchParams(window.location.search).get(name);
  return value === "1" || value === "true";
}

/* The demo key is never in the URL. The owner can set it in this tab's session storage for a recording. */
function demoKeyHeader(): Record<string, string> | undefined {
  try {
    const key = window.sessionStorage.getItem("shipgate-demo-key");
    return key ? { "X-Shipgate-Demo-Key": key } : undefined;
  } catch {
    return undefined;
  }
}

/* Gates this visitor started, kept for this browser only, so a reload keeps following your own release.
   Gates someone else started are never followed unless you pick one. */
const MINE_KEY = "shipgate-mine";
function readMine(): Set<string> {
  try {
    const raw = JSON.parse(window.localStorage.getItem(MINE_KEY) ?? "[]");
    return new Set(Array.isArray(raw) ? raw.map(String).slice(-20) : []);
  } catch {
    return new Set();
  }
}
function saveMine(ids: Set<string>) {
  try {
    window.localStorage.setItem(MINE_KEY, JSON.stringify([...ids].slice(-20)));
  } catch {
    /* Storage blocked: following still works for this tab. */
  }
}

function newestFirst(gates: Gate[]): Gate[] {
  return [...gates].sort((a, b) => String(b.created_at ?? "").localeCompare(String(a.created_at ?? "")));
}

function mmss(ms: number): string {
  const seconds = Math.max(0, Math.round(ms / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

type Route = { view: "canvas" } | { view: "node"; id: PageId } | { view: "setup" } | { view: "demo" } | { view: "installs"; gate: string | null };

/* Setup is the front door only for a bare URL: an empty hash and no ?gate= link. "#/" stays the canvas,
   so every existing canvas, card-page and gate link keeps working. */
function readRoute(): Route {
  const hash = window.location.hash;
  const match = /^#\/node\/([\w-]+)/.exec(hash);
  if (match && isPageId(match[1])) return { view: "node", id: match[1] };
  if (hash === "#/setup") return { view: "setup" };
  if (hash === "#/demo") return { view: "demo" };
  /* #/installs, #/installs/<id> or ?page=installs open Installs and security. A ?gate= link to an install
     moves there once the list says its kind (see refreshList). */
  const tab = tabFromUrl(window.location.search, hash);
  if (tab?.tab === "installs") return { view: "installs", gate: tab.gate };
  /* A bare URL opens Setup. A ?gate=, ?tour=, ?focus= or ?page= link without a hash still opens the canvas. */
  const query = new URLSearchParams(window.location.search);
  if (hash === "" && !query.has("gate") && !query.has("tour") && !query.has("focus") && !query.has("page")) return { view: "setup" };
  return { view: "canvas" };
}

function useHashRoute(): Route {
  const [route, setRoute] = useState<Route>(readRoute);
  useEffect(() => {
    const onHash = () => setRoute(readRoute());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  return route;
}

function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = () => setReduced(query.matches);
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);
  return reduced;
}

/* ---------------------------------------------------------------- top bar */

function Honesty({ gate, health, anyRun }: { gate: Gate | null; health: Health | null; anyRun: boolean }) {
  const fake = /fake/i.test(health?.provider_label ?? health?.llm ?? "fake");
  let mode: string;
  let text: string;
  if (!gate) {
    mode = anyRun ? "READY" : "No run yet";
    text = fake ? "fake model, not Gemini" : modelTruth(null, health).text;
  } else {
    const run = runMode(gate, false);
    if (run.mode === "REAL RUN") {
      mode = "REAL RUN";
      text = gate.live?.turns ? `Gemini Live · turn ${gate.live.turns}` : `${modelTruth(gate, health).text.replace(/ · not Live$/, "")} · no call`;
    } else if (run.mode === "REPLAY") {
      mode = "REPLAY";
      text = gate.sandbox?.replay ? "recorded case" : "fictional data";
    } else {
      mode = "TEST RUN";
      const truth = modelTruth(gate, health).text;
      text = /^fake-LLM · fake reviewer · not Gemini$/.test(truth) ? "fake model, not Gemini" : truth;
    }
  }
  const trial = isTrialTeam(gate?.team);
  return (
    <span className="honesty-wrap">
      <span className="honesty glass sm" aria-label={`What is real on this screen: ${mode}, ${text}${trial ? `, ${TRIAL_LABEL}` : ""}`}>
        <span className="tag dash">{mode}</span>
        {trial ? <span className="tag warn">{TRIAL_LABEL}</span> : null}
        <span className="lb-model mono">{text}</span>
      </span>
      <HonestyInfo text={text} />
    </span>
  );
}

/* What the chip means, in plain words. Derived from the chip text only, so it never claims more than the chip. */
function honestyNote(text: string): string {
  if (/fake/i.test(text)) return "This server runs a stub model. Nothing on this screen is Gemini.";
  if (/^Gemini Live/i.test(text)) return "A Gemini Live voice call is running on this release, on the approver's paired phone.";
  if (/not Live|no call/i.test(text))
    return "\"gemini\": the investigator and the reviewer that checks your reason are real Gemini calls on Vertex AI. \"not Live\": no Gemini Live voice call is running on this release yet. Start a demo release and answer it, on this laptop or by scanning the code with your phone, and allow the microphone: Gemini Live speaks and this label changes to Gemini Live. A release from CI rings only the approver's paired phone.";
  if (/fixture|recorded|fictional/i.test(text)) return "A replay with recorded or fictional data. No model is called.";
  return "What is real on this screen, read from the server's own state.";
}

function HonestyInfo({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    const onDown = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onDown);
    };
  }, [open]);
  return (
    <span className="honesty-info" ref={box}>
      <button
        type="button"
        className="honesty-i glass sm"
        aria-expanded={open}
        aria-controls="honesty-note"
        aria-label="What does this label mean?"
        onClick={() => setOpen((value) => !value)}
      >
        i
      </button>
      {open ? (
        <span id="honesty-note" role="note" className="honesty-note glass">
          {honestyNote(text)}
        </span>
      ) : null}
    </span>
  );
}

const MARK_WORD: Record<Mark, string> = { done: "done", now: "current step", no: "refused here", skip: "not asked for", todo: "to come" };

function JourneyBar({ j }: { j: Journey }) {
  return (
    <div className={`jbar glass sm${j.outcome ? " has-end" : ""}`}>
      <ol aria-label="Six steps of this release">
        {STEP_NAMES.map((name, index) => {
          const mark = j.marks[index];
          return (
            <li key={name} className={`jm jm-${mark}`} aria-current={mark === "now" ? "step" : undefined}>
              <span className="jm-mark" aria-hidden="true">
                {mark === "done" ? <Icon name="check" size={11} width={2.2} /> : mark === "no" ? <Icon name="cross" size={11} width={2.2} /> : mark === "skip" ? "–" : index + 1}
              </span>
              <span className="jm-name">{name}</span>
              <span className="vh">, {MARK_WORD[mark]}</span>
            </li>
          );
        })}
      </ol>
      {j.outcome ? (
        <span className={`jbar-end tn-${j.tone}`}>
          {j.outcome === "refused" || j.outcome === "blocked" ? <Icon name="cross" size={12} width={2.2} /> : <i className="tdot" aria-hidden="true" />}
          {j.word.charAt(0) + j.word.slice(1).toLowerCase()}
        </span>
      ) : null}
    </div>
  );
}

/* ---------------------------------------------------------------- tabs */

type TabId = "releases" | "installs" | "judges";
const TABS: { id: TabId; label: string; href: string }[] = [
  { id: "releases", label: "Gate", href: "#/" },
  { id: "installs", label: "Installs and security", href: "#/installs" },
  { id: "judges", label: "Judges’ evidence", href: "#/node/judges" },
];

/* Page tabs: plain links, since each one changes the page by hash. The current page has aria-current. */
function Tabs({ current }: { current: TabId | null }) {
  return (
    <nav className="tabs glass sm" aria-label="Pages">
      {TABS.map((item) => (
        <a key={item.id} className="view-tab" href={item.href} aria-current={item.id === current ? "page" : undefined}>
          {item.label}
        </a>
      ))}
    </nav>
  );
}

/* ---------------------------------------------------------------- legend */

function Legend({ gate, health }: { gate: Gate | null; health: Health | null }) {
  const parts: string[] = [];
  const source = gate?.package_source;
  if (source?.kind === "live") parts.push(`Read live from npm${source.read_at ? ` at ${clock(source.read_at)}` : ""}: ${source.package ?? gate?.package ?? "the package"}`);
  else if (source?.kind === "fixture") parts.push("Replay: fictional package data");
  else if (!gate && health?.registry_live) parts.push(`npm reads are live (${health.demo_package ?? "esbuild"})`);
  if (gate?.sandbox?.replay) parts.push("sandbox: recorded run");
  if (gate && liveRan(gate)) parts.push("voice: Gemini Live, measured");
  else parts.push("voice: browser speech, not Gemini Live, ms not measured");
  if (/fake/i.test(health?.llm ?? "fake")) parts.push("model and reviewer: fake, not Gemini");
  return <p className="legend mono">{parts.join(" · ")}</p>;
}

/* ---------------------------------------------------------------- latency page (pinned strings live here) */

/* What each source row times. Only live_turns is voice latency; the rest run from held to verdict. */
const SOURCE_NAME: Record<string, string> = {
  "gemini-live": "Gemini Live gates · held to verdict",
  device: "Phone marks · t0 to t4",
};

function stat(row: { n: number; median_ms: number | null; p95_ms: number | null } | null | undefined): string {
  if (!row || row.n <= 0 || row.median_ms == null) return "not measured";
  return `median ${Math.round(row.median_ms)} ms · p95 ${row.p95_ms == null ? "not measured" : `${Math.round(row.p95_ms)} ms`} · ${row.n} ${row.n === 1 ? "sample" : "samples"}`;
}

function LatencyPage({ gate, latest, gates, timeline }: { gate: Gate | null; latest: Gate | null; gates: Gate[]; timeline: Timeline | null }) {
  /* With no release selected, the turn list reads the latest release and says so. */
  const subject = gate ?? latest;
  const which = gate ? "this release" : "the latest release";
  const turns = (subject?.audit_events ?? []).filter((event) => event.kind === "live.turn");
  /* The scripted source mixes cohorts (a production Gemini text gate is not a scripted harness), so the
     non-live gates are shown by the cohort each gate recorded instead. */
  const rows = Object.values(timeline?.sources ?? {}).filter((row) => row.source !== "scripted");
  const held = heldSummary(timeline, gates);
  const live = timeline?.live_turns;
  return (
    <div className="lat">
      <h3 className="pg-sub">Voice latency, Gemini Live turns, all gates</h3>
      <ul className="pg-rows">
        <li>
          <div className="pg-row">
            <span />
            <span className="pg-name">End of speech to first audio</span>
            <span className="pg-line mono">{stat(live)}</span>
            <span className="pg-time">{live?.note ?? "server side, real Live turns only"}</span>
          </div>
        </li>
      </ul>

      <h3 className="pg-sub">Held to verdict (not voice latency)</h3>
      <ul className="pg-rows">
        <li>
          <div className="pg-row">
            <span />
            <span className="pg-name">Every source, all gates</span>
            <span className="pg-line mono">{stat(timeline)}</span>
            <span className="pg-time mono">audit log</span>
          </div>
        </li>
        {rows.map((row) => (
          <li key={row.source}>
            <div className="pg-row">
              <span />
              <span className="pg-name">{SOURCE_NAME[row.source] ?? row.source}</span>
              <span className="pg-line mono">{stat(row)}</span>
              <span className="pg-time">{row.measured_by ?? ""}</span>
            </div>
          </li>
        ))}
        {held.cohorts
          .filter((row) => row.cohort !== "live-gemini")
          .map((row) => (
            <li key={row.cohort}>
              <div className="pg-row">
                <span />
                <span className="pg-name">{row.label} · held to verdict</span>
                <span className="pg-line mono">{stat(row)}</span>
                <span className="pg-time">audit log · release gates · cohort {row.cohort}</span>
              </div>
            </li>
          ))}
      </ul>

      <h3 className="pg-sub">Voice turns on {subject ? which : "a release"}</h3>
      {turns.length ? (
        <ul className="pg-rows">
          {turns.map((event, index) => {
            const body = (event.payload ?? {}) as Record<string, unknown>;
            const ms = body.real === true && typeof body.latency_ms === "number" ? `${Math.round(body.latency_ms)} ms` : "not measured";
            return (
              <li key={event.hash}>
                <div className="pg-row">
                  <span />
                  <span className="pg-name">turn {index + 1}</span>
                  <span className="pg-line">{String(body.user_text ?? "") || "no words heard"}</span>
                  <span className="pg-time mono">first audio {ms}</span>
                </div>
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="pg-empty">
          {subject ? `No Gemini Live turn on ${which}.` : "No release yet."} Browser voice and typed answers are not measured.
        </p>
      )}

      <h3 className="pg-sub">Stages of this release</h3>
      {gate ? (
        <>
          <dl className="pg-kv">
            {SEGMENTS.map((key) => (
              <div key={key}>
                <dt className="mono">
                  {key}
                  {key === "human_turn_ms" && gate.latency?.cohort === "local-scripted-fake" ? " · scripted delay, not a person" : ""}
                </dt>
                <dd className="mono">{msText(gate.latency?.[key])}</dd>
              </div>
            ))}
          </dl>
          <p className="quiet pg-fine">
            {String(gate.latency?.cohort ?? "no cohort")}{gate.latency?.cohort ? ` (${cohortLabel(String(gate.latency?.cohort))})` : ""} · {String(gate.latency?.provider_label ?? "unlabeled")} · live_gemini {String(gate.latency?.live_gemini ?? false)}.{" "}
            {"Not live Gemini Live latency unless the cohort is live-gemini."}
          </p>
          <p className="quiet pg-fine">Each stage is the gap between two marks on this gate. scan_ms runs from the trigger (t0: the time CI sent, else the server's) to scan done (t1).</p>
        </>
      ) : (
        <p className="pg-empty">No release selected.</p>
      )}
    </div>
  );
}

/* ---------------------------------------------------------------- replica (linked from judges) */

/* A rebuilt artefact has a completely different SHA-256. A stand-in digest for the replica only, stable per input. */
function rebuiltDigest(hex: string): string {
  const seed = `${hex.replace(/^sha256:/, "")}:rebuilt`;
  let state = 0x811c9dc5;
  for (const char of seed) state = Math.imul(state ^ char.charCodeAt(0), 0x01000193) >>> 0;
  let out = "";
  while (out.length < 64) {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    state >>>= 0;
    out += state.toString(16).padStart(8, "0");
  }
  return out.slice(0, 64);
}

function ReplicaView({ base }: { base: Gate | null }) {
  const [tapped, setTapped] = useState(false);
  const said = (base?.artefact_sha256 || "38b1f9c1a0e4d2b7c3").replace(/^sha256:/, "");
  return (
    <div className="replica2">
      <p className="tag dash">REPLICA · simulated in this browser · nothing deployed</p>
      <p className="replica-word">{tapped ? "SHIPPED" : "WAITING"}</p>
      <p className="pg-lead">{tapped ? "One tap. Nobody asked why. A different build went out." : "Waiting for one tap."}</p>
      <div className="pg-receipt-pair">
        <div>
          <span className="lab">{tapped ? "Tapped yes to" : "Announced"}</span>
          <Hash hex={said} none="none" />
        </div>
        <div>
          <span className="lab">Build out</span>
          <Hash hex={tapped ? rebuiltDigest(said) : ""} against={tapped ? said : undefined} none="nothing yet" />
        </div>
      </div>
      <button className={tapped ? "tonal" : "solid"} type="button" onClick={() => setTapped((value) => !value)}>
        {tapped ? "Reset" : "Accept"}
      </button>
    </div>
  );
}

/* The phone page on this origin keeps its device token under this key (phone.js DEVICE_KEY). */
function laptopPaired(): boolean {
  try {
    return Boolean(window.localStorage.getItem("shipgate.phone.device"));
  } catch {
    return false;
  }
}

/* ---------------------------------------------------------------- the app */

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [offline, setOffline] = useState(false);
  const [loading, setLoading] = useState(true);
  /* Release gates drive the canvas. Install gates live on their own page. */
  const [gates, setGates] = useState<Gate[]>([]);
  const [installGates, setInstallGates] = useState<Gate[]>([]);
  const [laptops, setLaptops] = useState<{ laptops: Laptop[]; scoped: boolean }>({ laptops: [], scoped: false });
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<Gate | null>(null);
  const [timeline, setTimeline] = useState<Timeline | null>(null);
  const [meter, setMeter] = useState<Meter | null>(null);
  const [economics, setEconomics] = useState<Economics | null>(null);
  const [auditExport, setAuditExport] = useState<AuditExport | null>(null);
  const [verify, setVerify] = useState<Verify | null>(null);
  const [releaseLines, setReleaseLines] = useState<ReleaseLine[]>([]);
  const [line, setLine] = useState(DEMO_LINE);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState<{ text: string; bad: boolean; open?: string } | null>(null);
  const [svcVerify, setSvcVerify] = useState<Verify | null>(null);
  const [svcExport, setSvcExport] = useState<AuditExport | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [focusMode] = useState(() => flagFromUrl("focus"));
  const [panelOpen, setPanelOpen] = useState(() => flagFromUrl("tour"));
  const [pairOpen, setPairOpen] = useState(false);
  const pairButton = useRef<HTMLButtonElement>(null);
  const closePair = useCallback(() => {
    setPairOpen(false);
    window.setTimeout(() => pairButton.current?.focus(), 0);
  }, []);
  const [qrOpen, setQrOpen] = useState(false);
  const [follow, setFollow] = useState(false);
  const [cam, setCam] = useState<Cam>({ x: 32, y: 120, z: 0.45 });
  const [moving, setMoving] = useState(false);
  const [viewport, setViewport] = useState(() => ({ w: window.innerWidth, h: window.innerHeight }));
  const [dockTop, setDockTop] = useState(() => window.innerHeight - 220);
  const [hold, setHold] = useState<Journey | null>(null);
  const [armed, setArmed] = useState<{ gate: string | "next"; flipped: boolean } | null>(null);
  const [silence, setSilence] = useState<{ gate: string; at: number } | null>(null);
  const route = useHashRoute();
  const reduced = useReducedMotion();

  /* One title per page, so tabs and history say where you are. */
  useEffect(() => {
    document.title =
      route.view === "node"
        ? `${TITLES[route.id]} · Ship Gate`
        : route.view === "setup"
          ? "Set up · Ship Gate"
          : route.view === "demo"
            ? "chai-shop demo · Ship Gate"
            : route.view === "installs"
            ? "Installs and security · Ship Gate"
            : "Ship Gate console";
  }, [route]);

  const dockRef = useRef<HTMLElement>(null);
  const wordRef = useRef<HTMLParagraphElement>(null);
  const answerRef = useRef<HTMLButtonElement>(null);
  const panel = useRef<PanelHandle>(null);
  const beforeRelease = useRef<BeforeRelease | null>(null);
  const seen = useRef<Set<string> | null>(null);
  const mine = useRef<Set<string>>(readMine());
  const lastOpened = useRef<NodeId | null>(null);
  const armedRef = useRef(armed);
  const prevReal = useRef<Journey | null>(null);

  /* ------------------------------------------------ data */

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const refreshList = useCallback(async () => {
    try {
      const [healthBody, list] = await Promise.all([readHealth(), readJson<{ gates: Gate[] }>("/api/v1/gates")]);
      setHealth(healthBody);
      const all = newestFirst(Array.isArray(list.gates) ? list.gates : []);
      const ordered = all.filter((gate) => !isInstallGate(gate));
      setGates(ordered);
      setInstallGates(all.filter(isInstallGate));
      void readLaptops().then(setLaptops, () => undefined);
      setOffline(false);
      const ids = new Set(ordered.map((gate) => gate.id));
      if (seen.current === null) {
        /* First load: a ?gate= link, else your own release still moving from the last few minutes, else Start.
           Someone else's ringing gate never takes over this console. */
        let linked = new URLSearchParams(window.location.search).get("gate");
        const linkedInstall = all.find((gate) => gate.id === linked && isInstallGate(gate));
        if (linkedInstall) {
          /* An install link opens Installs and security, unless the URL already names a tab. */
          const tab = tabFromUrl(window.location.search, window.location.hash, linkedInstall.kind);
          /* With #/ in the URL it opens on the Gate canvas, in the install lane. */
          if (tab?.tab === "installs" && window.location.hash === "") {
            window.location.replace(`#/installs/${linkedInstall.id}`);
            linked = null;
          }
        }
        const moving = ordered.find((gate) => mine.current.has(gate.id) && !outcomeOf(gate) && Date.now() - Date.parse(gate.created_at ?? "") < 15 * 60 * 1000);
        /* A linked id not in the list is still tried: the detail read below says plainly when it is gone. */
        const pick = linked ? linked : (moving?.id ?? null);
        if (pick) {
          setSelected(pick);
          setFollow(true);
        }
        seen.current = ids;
      } else {
        const fresh = ordered.filter((gate) => !seen.current?.has(gate.id));
        seen.current = ids;
        /* A CI change is offered, never forced: the visitor picks it. One still waiting gets the standing offer
           in the dock (ciWaiting below); this one-shot note is only for a CI change that already finished. */
        const ci = fresh.find((gate) => gate.kind === "ci" && !mine.current.has(gate.id) && outcomeOf(gate));
        if (ci) setNotice({ text: "A change arrived from CI.", bad: false, open: ci.id });
      }
    } catch {
      setOffline(true);
    } finally {
      setLoading(false);
    }
    const side = await Promise.allSettled([readJson<Timeline>("/api/v1/latency/decisions"), readJson<Meter>("/api/v1/cost?releases_per_month=100")]);
    if (side[0].status === "fulfilled") setTimeline(side[0].value);
    if (side[1].status === "fulfilled") setMeter(side[1].value);
  }, []);

  useEffect(() => {
    void refreshList();
    /* The list only offers new gates; the selected gate refreshes every 2 s on its own. */
    const timer = window.setInterval(() => void refreshList(), 5000);
    void readJson<Economics>("/api/v1/economics").then(setEconomics, () => undefined);
    void readJson<{ lines?: ReleaseLine[] }>("/api/v1/release-lines").then(
      (body) => setReleaseLines(Array.isArray(body.lines) ? body.lines : []),
      () => undefined,
    );
    return () => window.clearInterval(timer);
  }, [refreshList]);

  useEffect(() => {
    if (!selected) {
      setDetail(null);
      setVerify(null);
      setAuditExport(null);
      return;
    }
    let stop = false;
    let missing = 0;
    const take = (gate: Gate) => {
      missing = 0;
      /* The socket never carries the laptop label (anonymous sockets must not see it): keep the one the read gave. */
      setDetail((prev) => (gate.laptop === undefined && prev?.id === gate.id && prev.laptop ? { ...gate, laptop: prev.laptop } : gate));
      const left = gate.session?.silence_remaining_s;
      if (typeof left === "number") setSilence({ gate: gate.id, at: Date.now() + left * 1000 });
    };
    const pull = async () => {
      try {
        const gate = await readJson<Gate>(`/api/v1/gates/${selected}`);
        if (stop) return;
        take(gate);
        const [exported, verified] = await Promise.all([
          readJson<AuditExport>(`/api/v1/gates/${selected}/audit-export`).catch(() => null),
          readJson<Verify>(`/api/v1/gates/${selected}/audit-verify`).catch(() => null),
        ]);
        if (!stop) {
          setAuditExport(exported);
          setVerify(verified);
        }
      } catch (error) {
        /* The list poll owns the offline state. A 404 twice in a row means the gate is gone (a restart drops
           memory state): stop showing it as held and ringing, and say so. */
        if (stop || !(error instanceof Error) || error.message !== "404") return;
        missing += 1;
        if (missing < 2) return;
        stop = true;
        setSelected(null);
        setDetail(null);
        setPanelOpen(false);
        setNotice({ text: "That release is gone. The server may have restarted. Nothing ships from it.", bad: true });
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
          if (message.gate && message.gate.id === selected) take(message.gate);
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

  /* With no release selected, record pages read the newest finished release (else the newest), so the
     chain and sink show what this service actually did. Labelled as the latest release wherever shown. */
  const latest = gates.find((gate) => outcomeOf(gate)) ?? gates[0] ?? null;
  const latestId = latest?.id ?? null;
  /* A CI gate still moving (ringing, checking, on a call) is offered after any reload, for as long as it waits.
     CI gates belong to no visitor, so this never takes over: the operator presses Open it. Manual releases
     other visitors started are never offered here. */
  const ciWaiting = gates.find((gate) => gate.kind === "ci" && gate.id !== selected && !outcomeOf(gate) && now - Date.parse(gate.created_at ?? "") < 30 * 60 * 1000) ?? null;
  /* "Open the latest release" prefers a release still waiting: a CI gate, else one this browser started. */
  const openable =
    ciWaiting ?? gates.find((gate) => mine.current.has(gate.id) && !outcomeOf(gate) && now - Date.parse(gate.created_at ?? "") < 15 * 60 * 1000) ?? latest;
  useEffect(() => {
    if (selected || !latestId) {
      setSvcVerify(null);
      setSvcExport(null);
      return;
    }
    let stop = false;
    const pull = async () => {
      const [verified, exported] = await Promise.all([
        readJson<Verify>(`/api/v1/gates/${latestId}/audit-verify`).catch(() => null),
        readJson<AuditExport>(`/api/v1/gates/${latestId}/audit-export`).catch(() => null),
      ]);
      if (!stop) {
        setSvcVerify(verified);
        setSvcExport(exported);
      }
    };
    void pull();
    const timer = window.setInterval(() => void pull(), 5000);
    return () => {
      stop = true;
      window.clearInterval(timer);
    };
  }, [selected, latestId]);

  function openGate(id: string) {
    setSelected(id);
    setFollow(true);
    setNotice(null);
  }

  const listed = gates.find((gate) => gate.id === selected) ?? installGates.find((gate) => gate.id === selected) ?? null;
  const shown = detail && detail.id === selected ? detail : listed;

  /* ------------------------------------------------ actions */

  async function openLine(text: string): Promise<string | null> {
    setBusy(true);
    setPending(true);
    setNotice(null);
    setSelected(null);
    setFollow(true);
    try {
      const result = await postJson<{ gate_id?: string; gate?: Gate; automatic?: boolean; detail?: string }>("/api/v1/talk", { text });
      if (!result.ok) {
        setNotice({
          text:
            result.status === 400
              ? "Unknown line. Try demo-payments."
              : result.status === 429
                ? result.body?.detail || "Too many starts. Try again in a minute."
                : "The gate did not open. Nothing moved.",
          bad: true,
        });
        return null;
      }
      const id = result.body?.gate_id ?? result.body?.gate?.id ?? null;
      if (id) {
        seen.current?.add(id);
        mine.current.add(id);
        saveMine(mine.current);
        if (result.body?.gate) setDetail(result.body.gate);
        setSelected(id);
      }
      void refreshList();
      return id;
    } catch {
      setNotice({ text: "Gate unreachable. Nothing is released.", bad: true });
      return null;
    } finally {
      setBusy(false);
      setPending(false);
    }
  }

  function startRelease(event?: FormEvent) {
    event?.preventDefault();
    void openLine(line.trim() || DEMO_LINE).then(() => wordRef.current?.focus({ preventScroll: true }));
  }

  function startAnother() {
    setSelected(null);
    setPanelOpen(false);
    setFollow(false);
    setArmed(null);
    setNotice(null);
    window.location.hash = "#/";
  }

  /* After an install, the next one starts on Installs and security; after a release, on the canvas. */
  const installShown = laneOf(shown) === "install";
  function nextOne() {
    startAnother();
    if (installShown) window.location.hash = "#/installs";
  }

  function openPanel(withQr = false) {
    setPanelOpen(true);
    setQrOpen(withQr);
    /* The panel's iframe is already loaded, so the press counts as the user's: the call starts at once. */
    if (!withQr) panel.current?.startCall();
    window.setTimeout(() => panel.current?.focusHeading(), 0);
  }

  const closePanel = useCallback(() => {
    setPanelOpen(false);
    window.setTimeout(() => (answerRef.current ?? wordRef.current)?.focus({ preventScroll: true }), 0);
  }, []);

  async function act(kind: "stop" | "pause") {
    if (!selected) return;
    setBusy(true);
    try {
      const result = await postJson(`/api/v1/gates/${selected}/${kind}`);
      setNotice(result.ok ? null : { text: "The desk could not reach that gate.", bad: true });
    } catch {
      setNotice({ text: "Gate unreachable. Nothing is released.", bad: true });
    } finally {
      setBusy(false);
    }
  }

  const flipBit = useCallback(async (target: string): Promise<FlipResult> => {
    try {
      const result = await postJson<{ recomputed?: string; detail?: string }>(`/api/v1/gates/${target}/fixture/flip-artefact-bit`, undefined, demoKeyHeader());
      if (result.ok) return { ok: true, status: result.status, text: `One bit changed, as a test. Build is now ${String(result.body?.recomputed ?? "").slice(0, 8)}.` };
      if ([401, 403, 404].includes(result.status)) return { ok: false, status: result.status, text: "The one-bit test is owner only on this link. The video shows it." };
      return { ok: false, status: result.status, text: result.body?.detail || "The flip did not happen. Nothing changed." };
    } catch {
      return { ok: false, status: 0, text: "Gate unreachable. Nothing changed." };
    }
  }, []);

  /* The armed test runs right before the phone's release call, so the bit changes after the yes. */
  useEffect(() => {
    armedRef.current = armed;
  }, [armed]);
  useEffect(() => {
    beforeRelease.current = async (gateId: string) => {
      const current = armedRef.current;
      if (!current || current.flipped || current.gate !== gateId) return;
      armedRef.current = { ...current, flipped: true };
      setArmed({ ...current, flipped: true });
      const result = await flipBit(gateId);
      if (!result.ok) setNotice({ text: result.text, bad: true });
    };
  }, [flipBit]);

  /* A rerun binds the armed test to the next release that opens. */
  useEffect(() => {
    if (armed?.gate === "next" && selected) setArmed({ gate: selected, flipped: false });
  }, [armed, selected]);

  /* Fallback for a real phone (no hook): flip as soon as the go is bound. It may land after the release; the record says when. */
  useEffect(() => {
    if (!shown || !armed || armed.flipped || armed.gate !== shown.id || !goBound(shown) || outcomeOf(shown)) return;
    const timer = window.setTimeout(() => void beforeRelease.current?.(shown.id), 600);
    return () => window.clearTimeout(timer);
  }, [shown, armed]);

  /* With pairing on, only a paired phone may answer a gate that is not the built-in demo (kind "release").
     This laptop counts as paired when the phone page here holds a device token. The server decides either way. */
  const needsPhone = health?.device_auth === true && !!shown && shown.kind !== "release" && !laptopPaired();
  const testAvailable = health?.fixture_mutation_enabled === true && !(health?.limits?.fixture_flip_needs_demo_key === true && !demoKeyHeader());

  /* ------------------------------------------------ journey, with a short dwell on finished automatic steps */

  const readbackOn = (health as (Health & { readback_enabled?: boolean }) | null)?.readback_enabled === true;
  const geminiOn = /gemini/i.test(health?.llm ?? "") && !/fake/i.test(health?.provider_label ?? health?.llm ?? "fake");
  const real = journey(shown, pending, false, readbackOn, geminiOn);
  useEffect(() => {
    const prev = prevReal.current;
    prevReal.current = real;
    if (!prev || real.outcome) {
      setHold(null);
      return;
    }
    /* No dwell while the verdict is still pending: the dock must not say the checks are in before they are. */
    if ((prev.sub === "checking" || prev.sub === "sandbox_running") && real.step > prev.step && !shown?.verdict_pending) {
      setHold({ ...prev, now: prev.sub === "checking" ? "Checks are in. The gate decides." : "The sandbox reported." });
      const timer = window.setTimeout(() => setHold(null), prev.sub === "checking" ? 1200 : 1500);
      return () => window.clearTimeout(timer);
    }
    // Recompute only when the real step or sub changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [real.sub, real.step, real.outcome]);
  const j = hold && !real.outcome ? hold : real;

  const lens: Lens = useMemo(() => {
    const sink = verify?.sink ?? auditExport?.sink;
    const turns = shown?.live?.turn_latency_ms ?? [];
    const cost = meter?.per_decision;
    return {
      chainCount: shown ? (shown.chain?.count ?? shown.audit_events?.length ?? 0) : null,
      chainOk: verify?.result ? verify.result === "ok" : shown?.chain?.ok ?? null,
      sinkIds: sink?.integrated ? (sink.insert_ids?.length ?? 0) : 0,
      sinkOn: Boolean(sink?.integrated),
      sinkText: shown ? sinkLine(sink) : latest ? `latest: ${sinkLine(svcVerify?.sink ?? svcExport?.sink)}` : "no gate yet",
      voiceMedianMs: median(turns),
      voiceN: turns.length,
      costUsd: typeof cost?.usd === "number" && (cost?.n ?? 0) > 0 ? cost.usd : null,
      costN: cost?.n ?? 0,
    };
  }, [shown, verify, auditExport, meter, latest, svcVerify, svcExport]);

  const view = laneNodes(shown, pending, j, lens);
  const edges = laneEdgeList(shown, j, view);
  const edgeState = laneEdgeStates(edges, j, view, shown);
  const active = laneCameraIds(shown, j, view, viewport.w >= 720);
  const activeKey = active.join(",");

  /* ------------------------------------------------ camera */

  useEffect(() => {
    const onResize = () => setViewport({ w: window.innerWidth, h: window.innerHeight });
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  useLayoutEffect(() => {
    const el = dockRef.current;
    if (!el) return;
    const measure = () => setDockTop(el.getBoundingClientRect().top);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [route.view]);


  /* The panel's left edge, from the same rule as its CSS width (right 32 px, width clamp(340px, 27vw, 410px)).
     Computed, not measured, so a hidden panel never reports 0. Under 1100 px the panel covers the canvas. */
  const panelLeft = panelOpen && viewport.w >= 1100 ? viewport.w - 32 - Math.min(410, Math.max(340, viewport.w * 0.27)) : null;
  const area: Area = useMemo(
    () => {
      const top = viewport.w <= 480 ? TOP_H_SMALL : TOP_H;
      return { left: 0, top, right: panelLeft != null ? panelLeft - 12 : viewport.w, bottom: Math.max(top + 200, dockTop - 10) };
    },
    [panelLeft, viewport.w, dockTop],
  );

  const glide = useCallback((next: Cam) => {
    setMoving(true);
    setCam(next);
  }, []);

  useEffect(() => {
    if (!moving) return;
    const timer = window.setTimeout(() => setMoving(false), 720);
    return () => window.clearTimeout(timer);
  }, [moving, cam]);

  const atStart = !shown && !pending;
  useEffect(() => {
    if (atStart && !follow) glide(fitCam(area));
  }, [atStart, follow, area, glide]);

  useEffect(() => {
    if (!follow || atStart) return;
    const next = followCam(activeKey.split(",") as NodeId[], area);
    if (next) glide(next);
  }, [follow, atStart, activeKey, area, glide]);

  const onPan = useCallback(
    (fn: (cam: Cam) => Cam) => {
      setFollow(false);
      setMoving(false);
      setCam((current) => clampCam(fn(current), area));
    },
    [area],
  );

  const onFocusCard = useCallback(
    (id: NodeId) => {
      /* Focus never changes Follow. It only brings an off screen card into view. */
      setCam((current) => {
        if (inView([id], current, area)) return current;
        const next = followCam([id], area, Math.max(current.z, 0.72));
        if (!next) return current;
        setMoving(true);
        return next;
      });
    },
    [area],
  );

  function fitAll() {
    setFollow(false);
    glide(fitCam(area));
  }

  function toggleFollow() {
    setFollow((value) => !value);
  }

  /* Back to canvas returns focus to the card that was opened. */
  useEffect(() => {
    if (route.view !== "canvas" || !lastOpened.current) return;
    const id = lastOpened.current;
    lastOpened.current = null;
    window.setTimeout(() => (document.querySelector(`[data-node="${id}"]`) as HTMLElement | null)?.focus({ preventScroll: true }), 0);
  }, [route.view]);

  /* ------------------------------------------------ dock parts */

  const far = cam.z < 0.7;
  const answered = phoneSpoke(shown);
  const bound = shown ? goBound(shown) : false;
  const ringingNow = !j.outcome && (j.sub === "ringing" || ((j.sub === "stopped" || j.sub === "paused") && !answered));
  const callStep = !j.outcome && j.step >= 4 && j.step <= 6 && j.sub !== "start";
  const timerShown = Boolean(shown) && !j.outcome && j.step >= 3 && !bound;
  const started = shown?.created_at ? Date.parse(shown.created_at) : now;
  const silenceLeft = silence && shown && silence.gate === shown.id ? silence.at - now : null;
  let timerText = "";
  if (timerShown && shown) {
    const elapsed = mmss(now - started);
    if (j.step === 3) timerText = `${elapsed} running`;
    else {
      const label = answered ? "on call" : "ringing";
      timerText = !panelOpen && silenceLeft != null && silenceLeft > 0 && shown.session?.state !== "closed" ? `${elapsed} ${label} · silence holds in ${mmss(silenceLeft)}` : `${elapsed} ${label}`;
    }
  }
  const flipTag = flipTiming(shown);
  const firstRun = !events(shown).some((event) => event.kind === "fixture.bitflip");

  const testControl = (where: "passed" | "released"): ReactNode => {
    /* Owner-only test: on a link without it, say nothing rather than explain a control nobody can press. */
    if (!testAvailable) return null;
    if (armed && armed.gate === shown?.id && !armed.flipped) return <p className="dk-fine">Armed. One bit changes after the yes (test).</p>;
    if (armed && armed.gate === "next") return <p className="dk-fine">Running it again with one bit changed after the yes.</p>;
    return (
      <button
        type="button"
        className="dashlink"
        disabled={busy}
        onClick={() => {
          if (where === "passed" && shown) setArmed({ gate: shown.id, flipped: false });
          else {
            setArmed({ gate: "next", flipped: false });
            setNotice({ text: "Running it again with one bit changed after the yes.", bad: false });
            void openLine(line.trim() || DEMO_LINE);
          }
        }}
      >
        Test: change one bit after the yes
      </button>
    );
  };

  /* Starting a new release is always one press away. The current one keeps its own state; nothing is cancelled. */
  const startLink = (
    <button type="button" className="dashlink dk-new" disabled={busy} onClick={nextOne}>
      {installShown ? "Try another install" : "Start a new release"}
    </button>
  );

  let action: ReactNode;
  if (offline) {
    action = (
      <div className="dk-act">
        <button type="button" className="tonal" onClick={() => void refreshList()}>
          Retry
        </button>
      </div>
    );
  } else if (j.sub === "start") {
    const replay = releaseLines.filter((row) => row.line !== DEMO_LINE);
    action = (
      <div className="dk-act">
        <form className="dk-start" onSubmit={startRelease}>
          <label className="vh" htmlFor="release-line">
            Release line
          </label>
          <input id="release-line" className="dk-input mono" value={line} onChange={(event) => setLine(event.target.value)} autoComplete="off" spellCheck={false} />
          <button className="solid big" type="submit" disabled={busy || !line.trim()}>
            <Icon name="play" />
            Start a release
          </button>
        </form>
        <div className="dk-links">
          <details className="dk-more">
            <summary className="link">Other changes to try</summary>
            <ul className="dk-menu glass strong">
              {replay.map((row) => (
                <li key={row.line}>
                  <button
                    type="button"
                    className="dk-menuitem"
                    disabled={busy}
                    onClick={(event) => {
                      (event.currentTarget.closest("details") as HTMLDetailsElement | null)?.removeAttribute("open");
                      setLine(row.line);
                      void openLine(row.line);
                    }}
                  >
                    <span className="mono">{row.line}</span>
                    <span className="dk-menucap">
                      {row.title || row.name} · {row.data === "live npm" ? "live npm" : "replay"}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </details>
          {openable ? (
            <button type="button" className="link dk-linkbtn" onClick={() => openGate(openable.id)}>
              Open the latest release
            </button>
          ) : null}
          <a className="link" href="#/node/judges">
            Evidence for judges
          </a>
        </div>
      </div>
    );
  } else if (j.outcome) {
    const proof = j.outcome === "released" || j.outcome === "canary" ? "#/node/judges" : j.outcome === "refused" ? "#/node/rehash" : "#/node/audit";
    const proofFirst = ["released", "canary", "refused"].includes(j.outcome);
    const proofLink = (
      <a className={proofFirst ? "solid big" : "tonal big"} href={proof}>
        <Icon name="scale" />
        See the proof
      </a>
    );
    const another = (
      <button type="button" className={proofFirst ? "tonal big" : "solid big"} onClick={nextOne}>
        {installShown ? "Try another install" : "Start another"}
      </button>
    );
    action = (
      <div className="dk-act">
        {proofFirst ? proofLink : another}
        {proofFirst ? another : proofLink}
        {j.outcome === "released" && firstRun ? testControl("released") : null}
        {j.outcome === "refused" && flipTag ? <p className="dk-fine mono">{flipTag === "after" ? "you flipped one bit (test)" : "one bit changed before the yes (test)"}</p> : null}
      </div>
    );
  } else if ((ringingNow || (callStep && j.sub !== "bound" && j.sub !== "readback")) && !panelOpen && needsPhone) {
    /* A CI release with pairing on: this unpaired laptop can watch, not answer. */
    action = (
      <div className="dk-act">
        <button ref={answerRef} type="button" className="solid big" onClick={() => openPanel(true)}>
          <Icon name="phone" />
          Answer on the paired phone
        </button>
        <p className="dk-fine">A CI release needs the paired phone. This laptop is not paired; scan the code with that phone.</p>
        {startLink}
      </div>
    );
  } else if (ringingNow && !panelOpen) {
    action = (
      <div className="dk-act">
        <p className="dk-turnhead">Phone with you?</p>
        <button ref={answerRef} type="button" className="solid big" onClick={() => openPanel(false)}>
          <Icon name="phone" />
          No, answer on this laptop
        </button>
        <p className="dk-fine">{health?.live_enabled ? "Gemini Live speaks here. Allow the microphone. Or type." : "by voice or typing"}</p>
        <a
          className="link dk-fine"
          href="#/"
          onClick={(event) => {
            event.preventDefault();
            openPanel(true);
          }}
        >
          Yes, scan a code with your phone (opens in its browser)
        </a>
        {startLink}
      </div>
    );
  } else if (callStep && panelOpen) {
    action = (
      <div className="dk-act dk-turn">
        <p className="dk-turnhead">{needsPhone ? "Answer on the paired phone." : "Your turn."}</p>
        <p>
          {needsPhone
            ? "This laptop is not paired. Scan the code with the paired phone."
            : j.sub === "passed"
              ? "Say go, or type it."
              : j.step === 5
                ? "Say why, or type it."
                : "Speak, or type."}
        </p>
        {j.sub === "passed" && firstRun ? testControl("passed") : null}
        {startLink}
      </div>
    );
  } else if (callStep && j.sub !== "bound" && j.sub !== "readback") {
    /* The gate waits for a person: a go after a passed reason, or a reason. The panel is closed. */
    action = (
      <div className="dk-act dk-turn">
        <p className="dk-turnhead">{j.sub === "passed" ? "Waiting for your go." : "Waiting for your answer."}</p>
        <p>Nothing moves until you answer.</p>
        <button ref={answerRef} type="button" className="solid big" onClick={() => openPanel(false)}>
          <Icon name="phone" />
          Answer on this laptop
        </button>
        {j.sub === "passed" && firstRun ? testControl("passed") : null}
        {startLink}
      </div>
    );
  } else {
    action = (
      <div className="dk-act dk-turn">
        <p>Nothing to do. It moves on by itself.</p>
        {startLink}
      </div>
    );
  }

  const ciUrl = (shown as (Gate & { ci?: { run_url?: string } }) | null)?.ci?.run_url;
  const sink = verify?.sink ?? auditExport?.sink;
  /* Only a real Cloud Logging entry counts. With the sink off, the export carries a local stand-in id, which is never shown. */
  const lastId = sink?.integrated ? auditExport?.insertId || sink.insert_ids?.[sink.insert_ids.length - 1] : undefined;
  const cost = meter?.per_decision;
  const evidence = j.outcome ? (
    <dl className="dk-evidence">
      {/* The CI row only for a release CI opened; a desk release has no run to link. */}
      {shown?.kind === "ci" || ciUrl ? (
        <div>
          <dt>CI run</dt>
          <dd className="mono">
            {ciUrl ? (
              <a className="link" href={ciUrl} target="_blank" rel="noreferrer">
                Actions run
              </a>
            ) : (
              "no run link"
            )}
          </dd>
        </div>
      ) : null}
      <div>
        <dt>Cloud Logging</dt>
        <dd className="mono">{lastId ? lastId.slice(0, 10) : sinkLine(sink)}</dd>
      </div>
      <div>
        <dt>Cost per decision</dt>
        <dd className="mono">{lens.costUsd != null ? `${usd(lens.costUsd)} · ${cost?.n} runs` : "not measured"}</dd>
      </div>
      <div>
        <dt>Voice turn</dt>
        <dd className="mono">{lens.voiceMedianMs != null ? `${Math.round(lens.voiceMedianMs)} ms · ${lens.voiceN} turns` : "not measured"}</dd>
      </div>
    </dl>
  ) : null;
  const showReceipt = Boolean(shown) && (j.outcome === "released" || j.outcome === "refused" || j.sub === "bound");

  /* Card pages, the installs page and the setup views all hide the canvas and the dock. */
  const onPage = route.view !== "canvas";
  const onSetup = route.view === "setup" || route.view === "demo";
  const tab: TabId | null =
    route.view === "installs" ? "installs" : route.view === "node" && (route.id === "judges" || route.id === "replica") ? "judges" : route.view === "canvas" || route.view === "node" ? "releases" : null;
  const honestyGate = route.view === "installs" ? (installGates.find((gate) => gate.id === route.gate) ?? null) : shown;
  const blockedInstall = installGates.find((gate) => toneOf(gate) === "blocked")?.id ?? null;

  /* The demo's "Try a release now": back to the canvas, then the same start as the dock's Start button. */
  function tryRelease() {
    window.location.hash = "#/";
    setLine(DEMO_LINE);
    void openLine(DEMO_LINE).then(() => wordRef.current?.focus({ preventScroll: true }));
  }
  const stepName = STEP_NAMES[j.step - 1];
  const followOffscreen = !onPage && !follow && !atStart && !inView(active, cam, area);

  const pageBody = (id: PageId): ReactNode => {
    switch (id) {
      case "sandbox":
      case "resolve":
      case "vulns":
      case "behave":
      case "build":
      case "react": {
        const key = { resolve: "resolve", vulns: "vulnerabilities", behave: "install", build: "build_test", react: "react" }[id as string];
        return <SandboxPanel view={shown?.sandbox ?? {}} openKey={key} />;
      }
      case "latency":
        return <LatencyPage gate={shown} latest={latest} gates={gates} timeline={timeline} />;
      case "approvers":
        return (
          <div className="pg-embed">
            <ApproversView focusGateId={selected} />
          </div>
        );
      case "judges":
        return (
          <div className="pg-embed">
            <JudgesView gates={gates} selected={shown} latest={latest} timeline={timeline} meter={meter} economics={economics} compact={false} agent={health?.agent_runtime ?? null} />
            <p className="pg-fine">
              <a className="link" href="#/node/replica">
                The same release without Ship Gate
              </a>
            </p>
          </div>
        );
      case "replica":
        return <ReplicaView base={shown} />;
      default:
        return null;
    }
  };

  return (
    <div className={`app${panelOpen && !onPage ? " has-panel" : ""}${focusMode ? " is-focus" : ""}${onPage ? " on-page" : ""}${offline ? " is-offline" : ""}`}>
      <div className="ground" aria-hidden="true">
        <i className="orb b" />
        <i className="orb a" />
        <i className="grain" />
      </div>

      <header className="topbar">
        <div className="brand">
          <b>Ship Gate</b>
          <Honesty gate={honestyGate} health={health} anyRun={gates.length + installGates.length > 0} />
        </div>
        <Tabs current={tab} />
        <div className="topright">
          {onPage || focusMode ? null : (
            <>
              <button type="button" className="pillbtn glass sm" aria-pressed={follow} onClick={toggleFollow}>
                <Icon name="target" />
                Follow
                <span className="switch" aria-hidden="true" />
              </button>
              <button type="button" className="pillbtn glass sm" onClick={fitAll}>
                <Icon name="fit" />
                <span className="fit-word">Fit all</span>
              </button>
            </>
          )}
          <button type="button" ref={pairButton} className="pillbtn glass sm pair-open" aria-haspopup="dialog" aria-expanded={pairOpen} onClick={() => setPairOpen(true)}>
            <Icon name="phone" />
            <span className="pair-word">Pair a phone</span>
          </button>
        </div>
      </header>
      {onPage ? null : (
        <div className="jrow">
          <JourneyBar j={j} />
        </div>
      )}

      <section ref={dockRef} className={`dock2 glass strong tn-${j.tone}${j.outcome ? " is-outcome" : ""}`} aria-label="Where this release is" hidden={onPage}>
        <p className="vh" role="status" aria-live="polite" aria-atomic="true">
          {`Step ${j.step} of 6, ${stepName}. ${j.word.charAt(0) + j.word.slice(1).toLowerCase()}. ${j.sentence}`}
        </p>
        <div className="dk-left">
          <p className="dk-step">
            <i className="tdot" aria-hidden="true" />
            <b>Step {j.step} of 6</b>
            <span>
              {stepName}
              {j.outcome ? " · ended" : ""}
            </span>
          </p>
          <p className="dk-word" tabIndex={-1} ref={wordRef}>
            <span key={j.word}>{j.word}</span>
          </p>
          <i className="dk-bar" aria-hidden="true" />
          {showReceipt && shown ? <Digest gate={shown} className="dk-digest" /> : null}
        </div>
        <div className="dk-mid">
          <p className={`dk-sentence${j.sub === "start" ? " is-long" : ""}`} key={j.sentence}>
            {j.sentence}
          </p>
          {offline ? (
            <p className="dk-offline">Gate unreachable. Nothing is released.</p>
          ) : (
            <dl className="dk-nn">
              <div>
                <dt>Now</dt>
                <dd>{j.now}</dd>
              </div>
              <div>
                <dt>Next</dt>
                <dd>{j.next}</dd>
              </div>
            </dl>
          )}
          {evidence}
        </div>
        <div className="dk-right">
          {action}
          {ciWaiting && !offline ? (
            <p className="dk-notice dk-ci" role="status">
              A CI release is waiting.{" "}
              <button type="button" className="link dk-linkbtn" onClick={() => openGate(ciWaiting.id)}>
                Open it
              </button>
              <span className="mono"> {ciWaiting.repo}</span>
            </p>
          ) : null}
          {notice ? (
            <p className={`dk-notice${notice.bad ? " is-bad" : ""}`} role={notice.bad ? "alert" : undefined}>
              {notice.text}
              {notice.open ? (
                <>
                  {" "}
                  <button type="button" className="link dk-linkbtn" onClick={() => openGate(notice.open as string)}>
                    Open it
                  </button>
                </>
              ) : null}
            </p>
          ) : null}
          {timerShown && !focusMode ? (
            <div className="dk-timer">
              <button type="button" className="cbtn2" disabled={busy || offline} onClick={() => void act("stop")}>
                <Icon name="stop" size={14} />
                Stop
              </button>
              <button type="button" className="cbtn2" disabled={busy || offline} onClick={() => void act("pause")}>
                <Icon name="pause" size={14} />
                Pause
              </button>
              <span className="mono">{timerText}</span>
            </div>
          ) : null}
        </div>
      </section>

      <PairPanel open={pairOpen} onClose={closePair} />

      <PhonePanel open={panelOpen && !onPage} gate={shown} needsPhone={needsPhone} qrOpen={qrOpen} onClose={closePanel} beforeRelease={beforeRelease} handle={panel} />

      {atStart && !onPage ? (
        <div className="start-hint">
          <p>
            <b>The whole gate, on one page.</b>
          </p>
          <p>Each card opens its own page. The view follows the release.</p>
        </div>
      ) : null}

      {followOffscreen ? (
        <button type="button" className="backto glass sm" style={{ top: Math.max(area.top + 8, dockTop - 52), left: (area.right - area.left) / 2 }} onClick={() => setFollow(true)}>
          <Icon name="target" size={14} />
          Back to step {j.step}
        </button>
      ) : null}

      <Canvas
        view={view}
        edges={edges}
        edgeState={edgeState}
        journey={j}
        cam={cam}
        far={far}
        reduced={reduced}
        moving={moving}
        dimmed={offline}
        panelLeft={panelOpen ? panelLeft : null}
        hidden={onPage}
        onPan={onPan}
        onOpen={(id) => {
          lastOpened.current = id;
        }}
        onFocusCard={onFocusCard}
        rehash={shown ? <Digest gate={shown} className="nd-digest" /> : null}
        lane={shown ? laneOf(shown) : null}
        installHref={shown && laneOf(shown) === "install" ? `#/installs/${shown.id}` : "#/installs"}
      />

      {onPage && route.view === "node" ? (
        <div className="pg-scroll">
          <CardPage
            key={route.id}
            id={route.id}
            ctx={{
              gate: shown,
              j,
              view,
              verify,
              latest,
              latestVerify: shown ? null : svcVerify,
              latestSink: shown ? null : (svcVerify?.sink ?? svcExport?.sink ?? null),
              openLatest: latest && !shown ? () => openGate(latest.id) : undefined,
              sink: sink ?? null,
              insertId: lastId ?? null,
              meter,
              economics,
              timeline,
              onBack: () => {
                window.location.hash = "#/";
              },
              body: pageBody(route.id),
              testLink: j.outcome === "released" && firstRun ? testControl("released") : null,
            }}
          />
        </div>
      ) : null}

      {route.view === "installs" ? (
        <div className="pg-scroll">
          <InstallsView gates={installGates} selected={route.gate} laptops={laptops} />
        </div>
      ) : null}

      {onSetup ? (
        <div className="pg-scroll">
          <SetupView
            key={route.view}
            demo={route.view === "demo"}
            onPair={() => setPairOpen(true)}
            onTry={tryRelease}
            trialEnabled={health?.trial_enabled === true}
            liveEnabled={health?.live_enabled === true}
            blockedInstall={blockedInstall}
          />
        </div>
      ) : null}

      {focusMode ? null : <Legend gate={honestyGate} health={health} />}
      <p className="role mono">Demo: you play desk and approver</p>
      {loading ? <p className="vh">Reading the board.</p> : null}
    </div>
  );
}
