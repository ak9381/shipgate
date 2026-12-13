// Ship Gate phone page. Plain ES module, no build step.
// Two voice modes. Live: Gemini Live through the server relay at /ws/live/{session_id} (the phone holds
// no Google credential). Browser: the browser's own Web Speech API, which is not Gemini. Live is used only
// when /api/v1/health says live_enabled, and "Gemini" is shown only after the relay sends ready.
// Every failure holds: nothing here can release without the backend's go and hash check.
// View: a release is calling you. Caller on top, the request line, the status pane (step n of 6, one 56 px word,
// headline, Now / Next), the voice orb, captions with a waveform under them, the countdown, call controls under the thumb.
// The digest readback after a go (flag readback_enabled in /api/v1/health) is extra proof for people only:
// the server still re-hashes the bytes on the release call.

const $ = (id) => document.getElementById(id);
const el = {
  app: $("app"), board: $("board"), flap: $("flap"), flapbar: $("flapbar"),
  runMode: $("runMode"), runNote: $("runNote"),
  service: $("service"), timer: $("timer"), change: $("change"),
  req: $("req"), reqText: $("reqText"), finds: $("finds"), findsSum: $("findsSum"), findsList: $("findsList"),
  stepline: $("stepline"), stepNo: $("stepNo"), stepName: $("stepName"), segs: $("segs"),
  headline: $("headline"), nn: $("nn"), nowLine: $("nowLine"), nextLine: $("nextLine"),
  certChip: $("certChip"), certText: $("certText"),
  orb: $("orb"), orbBars: $("orbBars"), orbSub: $("orbSub"), wave: $("wave"), whoMs: $("whoMs"),
  rb: $("rb"), rbBoxes: $("rbBoxes"), rbTyped: $("rbTyped"), slider: $("slider"), slideText: $("slideText"),
  rbConfirm: $("rbConfirm"), rbSkip: $("rbSkip"), kbd: $("kbd"),
  rtag: $("rtag"), saidRow: $("saidRow"), cmp: $("cmp"), cmpIcon: $("cmpIcon"), rreason: $("rreason"), ev: $("ev"),
  captions: $("captions"), prev0: $("prev0"), prev1: $("prev1"),
  who: $("who"), whoName: $("whoName"), whoChip: $("whoChip"),
  gateLine: $("gateLine"), youLine: $("youLine"), youFinal: $("youFinal"), youInterim: $("youInterim"), sub: $("sub"),
  receipt: $("receipt"), saidHash: $("saidHash"), saidLabel: $("saidLabel"), nowRow: $("nowRow"), nowLabel: $("nowLabel"), nowHash: $("nowHash"),
  rfootL: $("rfootL"), rfootR: $("rfootR"),
  toast: $("toast"), toastText: $("toastText"),
  typed: $("typed"), typedInput: $("typedInput"),
  floor: $("floor"), floorBtn: $("floorBtn"), orbLabel: $("orbLabel"), countdown: $("countdown"),
  bar: $("bar"), lang: $("lang"), langCode: $("langCode"), langAuto: $("langAuto"),
  primary: $("primary"), pillIcon: $("pillIcon"), pillText: $("pillText"),
  ended: $("ended"), endedIcon: $("endedIcon"), endedText: $("endedText"), endedR: $("endedR"),
  signalsNote: $("signalsNote"),
  sbFeed: $("sbFeed"), sbWho: $("sbWho"), sbTag: $("sbTag"),
  scrim: $("scrim"), sheet: $("sheet"), sigList: $("sigList"), sheetClose: $("sheetClose"),
  vcard: $("vcard"), tx: $("tx"), txToggle: $("txToggle"), txList: $("txList"), txCount: $("txCount"),
  summary: $("summary"), sumTag: $("sumTag"), sumLine: $("sumLine"), sumKv: $("sumKv"),
  sayGo: $("sayGo"), sgTop: $("sgTop"), sgGo: $("sgGo"), sgBind: $("sgBind"),
};

const params = new URLSearchParams(location.search);
// Prewarm: wake the instance and the Gemini text path while the approver opens the phone.
// Fire and forget; the server warms at most once per 10 minutes.
fetch("/api/v1/warm", { method: "POST", keepalive: true }).catch(() => undefined);
const HARNESS = params.get("harness") === "1";
// /phone?gate=<id>: this page answers only that gate. The console's panel and QR code pass it, so a page
// opened for your release never shows (or answers) another visitor's call (QA, 3 Dec 2026).
const PINNED_GATE = (params.get("gate") || "").trim();
// Pairing (SHIPGATE_DEVICE_AUTH=1 on the server): the owner opens /phone#pair=<token> once. The signed token
// names the approver; the page keeps it on this device and sends it on every voice call. The hash never
// reaches the server and is cleared from the address bar straight away.
const DEVICE_KEY = "shipgate.phone.device";
// A trial phone's team ("trial-..."), from the pair answer. Empty for an owner-paired phone.
const SCOPE_KEY = "shipgate.phone.scope";
let deviceToken = "";
let deviceScope = "";
try {
  const pair = new URLSearchParams(location.hash.slice(1)).get("pair");
  if (pair) {
    localStorage.setItem(DEVICE_KEY, pair);
    localStorage.removeItem(SCOPE_KEY); // an owner link names no trial team
    history.replaceState(null, "", location.pathname + location.search);
  }
  deviceToken = localStorage.getItem(DEVICE_KEY) || "";
  deviceScope = deviceToken ? localStorage.getItem(SCOPE_KEY) || "" : "";
} catch { /* storage blocked: unpaired */ }
const deviceHeaders = () => (deviceToken ? { "x-shipgate-device": deviceToken } : {});
// Sockets carry the token as a subprotocol, never in the URL (URLs land in request logs).
const openWs = (url) => (deviceToken ? new WebSocket(url, ["shipgate", `sgt.${deviceToken}`]) : new WebSocket(url));
const POLL_MS = 1500;
// The phone only rings for the newest gates; asking for a few keeps each poll light on the one instance.
const GATE_LIST_LIMIT = 5;
// A final screen stays this long before the next waiting gate takes over: long enough to read, short enough that a
// new call is never missed (QA round 3: 5 s plus the poll left a new gate unseen for 10 to 15 s).
const SETTLE_HOLD_MS = 2000;
const NEW_GATE_MS = 120000; // a gate that opened while this page was open is shown, even if it ended fast, for this long
const TYPING_EVERY_MS = 2000; // typing activity reaches the server at most this often
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");

const LANGS = {
  en: { rec: "en-IN", say: "en-IN" },
  hi: { rec: "hi-IN", say: "hi-IN" },
};

// Lines the phone itself authors. Backend prompts are spoken as they arrive.
const COPY = {
  en: {
    passed: "To approve, say: Go.", // the server line says the reason passed; this one is the ask, shown once
    notUnderstood: "Not understood. Say why, go, or hold.",
    held: "Held. Nothing ships.",
    onHold: "On hold. Nothing ships. Say go to continue.",
    onHoldWhy: "On hold. Nothing ships. Say why, then go, to continue.",
    stopped: "Stopped. Nothing ships.",
    saved: "Reason saved.",
    silence: "Silence took the safe route.", // the server's own prompt for this close; it wins when it arrives
    silenceWhy: "The desk stopped it. No reason was spoken. Nothing ships.", // same words as the console

    silenceWhyPause: "No reason spoken. The pause stands.",
    stillChecking: "Still checking. Say go again in a moment.",
    checkDone: "Check done. Say go now.",
    bareGo: "Bare go refused. Say why first.",
    bareGoSay: "Say why this change is needed first.",
    bound: "Go bound to this build.",
    changed: "Build changed after your yes.",
    refused: "Refused. Nothing shipped.",
    readbackShow: "Say the last four of the build: {four}",
    readbackSay: "Say the last four of the build: {spelled}.",
    readbackAgain: "That is not this build. Say the last four again.",
    readbackHeld: "Held. That is not this build. Nothing ships.",
    readbackSkip: "Skipped. The server checks the hash anyway.",
    readbackMatched: "Matched.",
    interrupted: "Nothing shipped. Pick up where you left off.",
    interruptedHeld: "Held by silence. Nothing shipped. Continue to pick up where you left off.",
  },
  hi: {
    passed: "Reason pass. Ab go bolo.",
    notUnderstood: "Samajh nahi aaya. Why, go, ya hold bolo.",
    held: "Hold ho gaya. Kuch ship nahi hoga.",
    stopped: "Ruk gaya. Kuch ship nahi hoga.",
    saved: "Reason save ho gaya.",
    bareGo: "Sirf go nahi chalega. Pehle why bolo.",
    bareGoSay: "Sirf go nahi chalega. Pehle why bolo.",
    changed: "Aapki yes ke baad build badal gaya.",
    readbackSay: "Build ke last four bolo: {spelled}.",
    readbackAgain: "Yeh build nahi hai. Last four phir bolo.",
    readbackHeld: "Hold. Yeh build nahi hai. Kuch ship nahi hoga.",
    readbackSkip: "Skip. Server hash phir bhi check karega.",
  },
};

// Chrome's hi-IN recogniser often returns Devanagari. The gate parser reads Latin Hinglish,
// so a few decision words are transliterated before sending. The caption keeps what was heard.
const DEVANAGARI = [
  ["रुक जाओ", "ruk jao"], ["रुको", "ruko"], ["रोक दो", "rok do"], ["कर दो", "kar do"], ["करो", "karo"],
  ["होल्ड", "hold"], ["गो", "go"], ["मत", "mat"], ["नहीं", "nahi"], ["नही", "nahi"],
  ["वाइडन", "widen"], ["क्योंकि", "because"], ["कीजिए", "karo"], ["जाओ", "jao"],
];

const ICONS = {
  ear: '<path d="M11 5 6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M18.5 5.5a9 9 0 0 1 0 13"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2.5"/>',
  pause: '<path d="M8.5 5v14M15.5 5v14"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/>',
  play: '<path d="M8 5.5v13l11-6.5Z"/>',
  hangup: '<path d="M4 14.5c0-1.8 3.2-3.5 8-3.5s8 1.7 8 3.5v1.2c0 .6-.5 1-1.1.9l-2.7-.5a1 1 0 0 1-.8-1v-1.4a12 12 0 0 0-6.8 0v1.4a1 1 0 0 1-.8 1l-2.7.5c-.6.1-1.1-.3-1.1-.9Z"/>',
  eq: '<path d="M6 9.5h12M6 14.5h12"/>',
  ne: '<path d="M6 9.5h12M6 14.5h12M15 5 9 19"/>',
};

const state = {
  lang: readLang(),
  health: null,
  reviewerLabel: "",
  gate: null,
  gateId: "",
  sessionId: "",
  session: null,
  boundSha: "",
  phase: "idle",
  unlocked: false,
  reviewerPassed: false,
  review: "", // "" | "asks" | "passed" | "escalated": what the reviewer last said, for the step strip
  reasonSent: false,
  endKind: "", // "silence" | "hold" | "stop" | "saved" | "closed" | "error" | "blocked" | "stopped" | "paused" | "rolled_back"
  resumable: false, // held by the person: the session stays open, saying go again continues. Never rings.
  interrupted: false, // something else took the phone mid-call (another call, the app sent away). Continue reopens it.
  interruptedHeld: false, // and the server's silence rule held the gate meanwhile
  toolBusy: false, // this page's own ship or widen call is in flight: it settles the screen itself
  rolloutTalk: false, // a call opened again on the bound session while the rollout is live, to widen or roll back
  remaining: null,
  remainingAt: 0,
  silenceSent: false,
  ws: null,
  wsTries: 0,
  rec: null,
  recEndedAt: 0,
  turnOpen: false,
  restarts: 0,
  micDenied: false,
  marks: new Set(),
  lastSessionState: "",
  lastGateStatus: "",
  toastTimer: 0,
  speakToken: 0,
  settledAt: 0,
  holdUntil: 0,
  callStart: 0,
  callEnd: 0,
  mode: "browser", // "browser" | "live"
  liveFailed: false, // relay refused or broke for this session: stay on browser speech
  acked: false, // alert_ack sent for this session (it starts the silence countdown on the server)
  // Decision signals timing for one listening turn (performance.now ms). Sent with the utterance.
  listenAt: 0,
  heardAt: 0,
  heardMarks: [],
  certBand: "",
  // Captions
  floor: "gate", // "gate" | "reviewer" | "you"
  gateText: "",
  youText: "",
  youTag: "",
  history: [],
  wakeLock: null,
  // Flow v2
  ringAt: 0, // performance.now when this gate started ringing
  listened: false, // a listening turn has opened on this call: the step moves from Call to Reason
  lastTag: "", // "typed" when the last answer was typed: the readback then uses the typed boxes
  turnNo: 0, // caption turns on this call
  latAt: -1, // index into gate.live.turn_latency_ms that belongs to the current gate line
  rb: null, // readback: { want, got, misses, mode, prior, quietAt, result, busy }
  outcome: { readback: "", log: "" }, // receipt rows fetched at the outcome
  waitVerdict: false, // a go was refused only because the evidence check is still running: the call stays open
  typedAt: 0, // performance.now of the last key in a typed answer (this page's box or the console panel's)
  typingSentAt: 0, // last activity call, throttled to one per TYPING_EVERY_MS
  notFound: false, // /phone?gate=<id> names a gate the server does not know
  notFoundAt: 0, // last lookup of an unknown pinned id: re-checked slowly, so the console is not full of 404s
  openedEnded: false, // this page opened on a call that had already ended elsewhere: no "Not answered"
  goMiss: false, // after a pass, the last go attempt was not caught: the say-go card turns ochre
  // Transcript and summary. The server's audit events are the record (GET /gates/{id}/summary); the lines this
  // phone is speaking or hearing right now sit at the end until the server has them.
  tx: { server: [], summary: null, count: -1, busy: false, local: [], open: null, checking: false, gateId: "" },
};

/* ---------- small helpers ---------- */

function readLang() {
  try {
    const v = localStorage.getItem("shipgate.phone.lang");
    return v === "hi" ? "hi" : "en";
  } catch { return "en"; }
}
function saveLang(v) {
  try { localStorage.setItem("shipgate.phone.lang", v); } catch { /* storage blocked: keep in memory */ }
}
const copy = (key) => COPY[state.lang][key] || COPY.en[key];
const short = (sha) => (sha ? String(sha).slice(0, 8) : "");
const wsBase = () => `${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}`;
const nowNs = () => Math.round((performance.timeOrigin + performance.now()) * 1e6);
const mmss = (sec) => `${Math.floor(sec / 60)}:${String(Math.floor(sec % 60)).padStart(2, "0")}`;
const clock = () => new Date().toLocaleTimeString("en-GB", { hour12: false });
const capFirst = (t) => (t ? t.charAt(0).toUpperCase() + t.slice(1) : t);
// Chrome blocks vibrate before the first tap and logs an error, so only buzz once the page has been touched.
const buzz = (p) => {
  try {
    if (navigator.vibrate && navigator.userActivation && navigator.userActivation.hasBeenActive) navigator.vibrate(p);
  } catch { /* no haptics */ }
};
const asking = () => Boolean(state.session && state.session.state === "asking_why");

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: { "content-type": "application/json", ...deviceHeaders(), ...(opts.headers || {}) },
  });
  let body = null;
  try { body = await res.json(); } catch { body = null; }
  if (res.status === 401 && body && /pair|token/i.test(body.reason || "")) {
    try { localStorage.removeItem(DEVICE_KEY); localStorage.removeItem(SCOPE_KEY); } catch { /* ignore */ }
    deviceToken = "";
    deviceScope = "";
    showPairing(body.reason || "");
  }
  return { ok: res.ok, status: res.status, body };
}

// innerHTML is used only with string literals from this file, never with server or user text.
function setIcon(svg, name) {
  svg.innerHTML = name ? ICONS[name] : "";
}

/* ---------- state word: one word in ink, the dot and rail carry the state colour ---------- */

let flapWord = "";
let sbWasRunning = false; // renderSandbox: repaint the call controls when a sandbox run starts or reports
let flapDoneAt = 0; // performance.now when the word swap finishes, for the receipt that follows it
const WORD_MS = 320; // opacity and a 6 px blur clear over 320 ms; the REFUSED rule then draws in 240 ms
function setFlap(word, tone, struck = false) {
  el.board.dataset.tone = tone;
  el.flap.setAttribute("aria-label", `Gate state ${word}`);
  const animate = flapWord !== "" && word !== flapWord && !reduceMotion.matches;
  if (word !== flapWord) {
    // A fresh span replays the swap. The old one goes at once, so the word never overlaps itself.
    const span = document.createElement("span");
    span.setAttribute("aria-hidden", "true");
    span.textContent = word;
    if (animate) span.className = "swap-in";
    const old = el.flap.querySelector("span");
    if (old) old.replaceWith(span); else el.flap.appendChild(span);
    flapDoneAt = performance.now() + (animate ? WORD_MS : 0);
  }
  if (word.length > 8) el.flap.dataset.long = ""; else delete el.flap.dataset.long;
  el.flap.style.setProperty("--strike-delay", `${animate ? WORD_MS : 0}ms`);
  el.board.dataset.struck = struck ? "true" : "false";
  flapWord = word;
  renderSteps();
}

function flapFromGate() {
  if (state.notFound) return setFlap("NOT FOUND", "idle");
  // Outcomes the phone has just seen win over an older poll. One word, the same on the console.
  if (state.phase === "refused") return setFlap("REFUSED", "red", true);
  if (state.phase === "done") return setFlap("RELEASED", "green");
  if (state.phase === "bound") return setFlap("BOUND", "green");
  if (state.phase === "held" || state.phase === "closed") {
    const st = (state.gate && state.gate.status) || "";
    if (st === "stopped") return setFlap("STOPPED", "amber");
    if (st === "paused") return setFlap("PAUSED", "amber");
    if (st === "rolled_back") return setFlap("ROLLED BACK", "red");
    if (st === "blocked") return setFlap("BLOCKED", "red");
    return setFlap("HELD", "amber");
  }
  const g = state.gate;
  if (!g) return setFlap("IDLE", "idle");
  const status = g.status || "";
  const sess = (state.session && state.session.state) || "";
  if (status === "stopped") return setFlap("STOPPED", "amber");
  if (status === "paused") return setFlap("PAUSED", "amber");
  if (status === "rejected") return setFlap("REFUSED", "red", true);
  if (state.session && alertLive(state.gate, state.session)) return setFlap("ALERT", "amber");
  if (status === "rolling_out" || status === "clear") return setFlap("RELEASED", "green");
  if (sess === "bound" && state.phase !== "readback") return setFlap("BOUND", "green");
  if (sandboxRunning(g)) return setFlap("RUNNING", "run");
  return setFlap("HELD", "amber");
}

/* ---------- phases ---------- */

const SETTLED = ["idle", "held", "refused", "closed", "done"];
const ENDED = ["held", "refused", "closed", "done", "bound"];
const OPEN_PHASES = ["paged", "connecting", "speaking", "listening", "nomic", "readback"];

// opts.resumable: a hold the person chose. The session stays open, so the screen is settled but not final.
// A repaint of the same phase (setPhase(state.phase)) keeps the flag.
function setPhase(phase, { resumable } = {}) {
  const was = state.phase;
  const keep = resumable === undefined && phase === was && state.resumable;
  state.resumable = phase === "held" && Boolean(resumable === undefined ? keep : resumable);
  if (SETTLED.includes(phase) && !SETTLED.includes(was)) state.settledAt = performance.now();
  if (ENDED.includes(phase) && !ENDED.includes(was)) { state.tx.open = null; state.tx.checking = false; if (!HARNESS && !el.typedInput.value) el.typed.hidden = true; }
  if (ENDED.includes(phase) && !ENDED.includes(was) && state.callStart && !state.callEnd) state.callEnd = performance.now();
  // Back on the call after a hold (typed or spoken): the timer runs again from the first answer.
  if (!ENDED.includes(phase) && phase !== "idle" && ENDED.includes(was)) state.callEnd = 0;
  if (phase === "listening") state.listened = true;
  if (phase !== "readback" && was === "readback") leaveReadback();
  state.phase = phase;
  el.app.dataset.phase = phase;
  syncConnBox();
  if (ENDED.includes(phase) || phase === "idle") releaseWake();
  renderPrimary();
  renderFloor();
  renderEnded();
  renderSteps();
  renderWho();
  renderTimer();
  renderReq();
  renderReadback();
  renderSandbox();
  renderTx();
  renderSummary();
}

/* ---------- primary pill ---------- */

function setPill(text, kind, icon = "", ring = false) {
  const b = el.primary;
  const changed = el.pillText.textContent !== text;
  el.pillText.textContent = text;
  setIcon(el.pillIcon, icon);
  b.dataset.kind = kind;
  b.disabled = kind === "off";
  if (ring) b.dataset.ring = ""; else delete b.dataset.ring;
  if (changed) {
    // 160 ms cross fade with a 2 px blur. The button never changes size.
    b.classList.add("swap");
    void b.offsetWidth;
    b.classList.remove("swap");
  }
}

function renderPrimary() {
  const talk = canTalkRollout();
  const ended = ENDED.includes(state.phase) && !state.resumable && !talk;
  el.bar.hidden = ended;
  if (talk) { setPill("Talk to widen", "filled", "mic"); renderKbd(); return; }
  if (state.resumable) { setPill("Continue", "tonal", "mic"); renderKbd(); return; }
  switch (state.phase) {
    case "idle": setPill(state.notFound ? "Not found" : "Waiting", "off"); break;
    case "paged":
      if (sandboxRunning()) setPill("Waiting", "off");
      else setPill(asking() ? "Answer" : "Hear why", "filled", "play", true);
      break;
    case "connecting": setPill("Connecting", "off"); break;
    case "speaking": setPill("Interrupt", "filled", "stop"); break;
    case "listening":
    case "nomic":
      // A stop asks why: there is nothing to hold, so the pill rests as "Listening" and the bar never jumps.
      if (asking()) setPill("Listening", "off");
      // On a widen call a tap only hangs up. A hold here would roll the release back; ending changes nothing.
      else if (state.rolloutTalk) setPill("End call", "tonal", "hangup");
      else setPill("Put on hold", "tonal", "pause");
      break;
    case "readback": setPill(state.rb && state.rb.busy ? "Checking" : "Put on hold", state.rb && state.rb.busy ? "off" : "tonal", state.rb && state.rb.busy ? "" : "pause"); break;
    case "checking": setPill("Checking", "off"); break;
    default: setPill("", "off");
  }
  renderKbd();
}

/* ---------- voice orb: ringing, listening, thinking, speaking. The word beside it is the accessible state ---------- */

function liveAudio() { return state.mode === "live" && Boolean(live.ctx); }

// Is anything listening right now? Browser: an open turn with a recogniser running (or restarting).
function micOn() {
  if (state.mode === "live") return Boolean(live.ws && live.ready);
  if (!state.turnOpen) return false;
  return Boolean(state.rec) || performance.now() - state.recEndedAt < 1200;
}

function expectingReason() {
  return !state.reviewerPassed && !asking();
}

function turnSub(extra = "") {
  const n = state.turnNo ? `turn ${state.turnNo}` : "";
  return [n, extra].filter(Boolean).join(" · ");
}

// orb: ringing | listening | thinking | speaking. kind: what the waveform shows (level | still | off).
function floorView() {
  const reviewer = state.floor === "reviewer";
  switch (state.phase) {
    case "paged":
      if (sandboxRunning()) return { orb: "thinking", label: "Sandbox running", sub: "rings when done", wave: "off" };
      return { orb: "ringing", label: "Ringing", sub: "tap to answer", wave: "off" };
    case "connecting": return { orb: "thinking", label: "Connecting", sub: "opening the call", wave: "off" };
    case "checking": return { orb: "thinking", label: "Checking", sub: expectingReason() ? "reviewer is checking" : "the gate is checking", wave: "off" };
    case "speaking": return {
      orb: "speaking",
      label: reviewer ? "Reviewer is speaking" : "Gate is speaking",
      sub: turnSub(liveAudio() ? latencyText() : "browser speech"),
      wave: liveAudio() ? "level" : "still",
    };
    case "listening":
      if (!micOn()) return { orb: "listening", label: "Tap to talk", sub: "mic off", wave: "still", tap: true };
      return { orb: "listening", label: "Listening", sub: turnSub("mic open"), wave: liveAudio() ? "level" : "still" };
    case "readback": {
      const rb = state.rb || {};
      const typed = rb.mode === "typed";
      return {
        orb: rb.busy ? "thinking" : "listening",
        label: copy("readbackShow").replace("{four}", rb.want || ""),
        sub: `build ${groups(state.boundSha, 2).join(" ")}${typed ? " · typed" : micOn() ? " · mic open" : ""}`,
        wave: typed ? "off" : liveAudio() ? "level" : "still",
        tap: !typed && !micOn() && !rb.busy && Boolean(Recognition),
        mono: true,
      };
    }
    case "nomic": return { orb: "listening", label: "Mic blocked", sub: "type instead", wave: "still" };
    default: return null;
  }
}

function renderFloor() {
  const v = floorView();
  el.floorBtn.hidden = !v;
  const kind = v ? v.wave : "off";
  if (el.wave.dataset.kind !== kind) {
    el.wave.dataset.kind = kind;
    wave.levels = [];
    wave.key = "";
    wave.bars.forEach((b) => { b.className = "q"; b.style.height = ""; });
  }
  if (v) {
    if (el.orb.dataset.state !== v.orb) el.orb.dataset.state = v.orb;
    setMono(el.orbLabel, v.label);
    if (el.orbSub.textContent !== v.sub) el.orbSub.textContent = v.sub;
    el.floorBtn.classList.toggle("rbline", Boolean(v.mono));
    if (v.tap) {
      el.floorBtn.dataset.tap = "";
      el.floorBtn.tabIndex = 0;
      el.floorBtn.setAttribute("aria-label", "Microphone is off. Tap to talk");
    } else {
      delete el.floorBtn.dataset.tap;
      el.floorBtn.tabIndex = -1;
      el.floorBtn.removeAttribute("aria-label");
    }
  }
  renderCountdown();
  // The openness line shows while the mic is open. Never removed (owner rule), only placed.
  el.signalsNote.hidden = !(["listening", "nomic", "readback"].includes(state.phase) || (state.phase === "speaking" && state.mode === "live"));
}

function renderCountdown() {
  let text = "";
  let warn = false;
  const rb = state.rb;
  if (state.phase === "readback" && rb && rb.mode !== "typed" && !rb.busy) {
    const left = readbackLeft();
    if (left != null) { text = `skips in ${mmss(Math.ceil(left))}`; warn = left < 3; }
  } else {
    const left = silenceLeft();
    const alerting = state.session && alertLive(state.gate, state.session);
    if (left != null && OPEN_PHASES.includes(state.phase)) { text = `silence ${alerting ? "rolls back" : "holds"} in ${mmss(Math.ceil(left))}`; warn = left < 5; }
  }
  if (el.countdown.textContent !== text) el.countdown.textContent = text;
  if (warn) el.countdown.dataset.tone = "amber"; else delete el.countdown.dataset.tone;
  el.rbSkip.hidden = state.phase !== "readback" || !rb || rb.busy;
  el.floor.hidden = !text && el.rbSkip.hidden;
}

/* ---------- ended row ---------- */

function renderEnded() {
  const p = state.phase;
  const on = ENDED.includes(p) && p !== "bound";
  el.ended.hidden = !on;
  if (!on) { setText(el.endedText, ""); setText(el.endedR, ""); return; }
  setIcon(el.endedIcon, state.resumable ? "pause" : "hangup");
  el.endedText.textContent = endedLabel();
  renderTimer();
}

// One label per way a call closes, the same on an open phone and a freshly loaded one (QA round 3).
function endedLabel() {
  if (state.resumable) return state.interrupted ? "Call interrupted" : "On hold";
  switch (state.endKind) {
    case "hold_expired": return "Hold timed out";
    case "unanswered": return "Not answered";
    // Blocked before any call: nobody was rung, so nothing went unanswered.
    case "blocked": return state.callStart || state.openedEnded ? "Call ended" : "No call needed";
    case "silence": case "unspoken": case "stopped": case "paused": return "Call ended";
    default: return state.callStart || state.openedEnded ? "Call ended" : "Not answered";
  }
}

// A package install (shipgate install, the pre-install route) rather than a release.
function installGate() {
  const g = state.gate;
  return !!g && (g.kind === "preinstall" || g.kind === "install");
}

// The fallback line while paged: an install gate is an install, never a release.
function heldLine() {
  return installGate() ? "An install is held for you." : "A release is held for you.";
}

// A release opened by the signed CI webhook. Its pipeline ships it: the pipeline re-hashes the bytes it is about to
// deploy and calls the ship tool with that digest. The server refuses a ship call from this page for such a gate.
function ciGate() {
  const g = state.gate;
  return !!g && g.kind === "ci";
}

const PIPELINE_LINE = "Bound. The pipeline re-checks the bytes, then deploys.";

// After a bound go: an install or a local release asks the ship tool now; a CI release waits for its pipeline,
// and the screen moves when the gate's status does (syncFinal: rolling out, or rejected on a changed bit).
function shipOrWait() {
  if (!ciGate()) return callTool("ship");
  setGateLine(PIPELINE_LINE);
  speakThenListen(PIPELINE_LINE, { listen: false });
  refreshGate();
  return Promise.resolve();
}

// Closed by the server's ring timeout: no call length, the same as a fresh load of the same gate.
const timedOut = () => ["hold_expired", "unanswered"].includes(state.endKind);

/* ---------- call timer: ringing from the page, on call from the first tap, frozen when the call ends ---------- */

function renderTimer() {
  let text = "";
  const t = performance.now();
  if (state.gate) {
    if (state.resumable) text = state.interrupted ? "interrupted" : "on hold";
    else if (ENDED.includes(state.phase) && state.phase !== "bound") {
      text = state.callStart && !timedOut() ? `${mmss(((state.callEnd || t) - state.callStart) / 1000)} ended` : "ended";
    } else if (state.callStart) text = `${mmss((t - state.callStart) / 1000)} on call`;
    else if (sandboxRunning()) text = "waiting for the sandbox";
    // A paused or stopped call is not ringing any more: the timer stops (QA round 3, live site).
    else if (["paused", "stopped", "rolled_back"].includes(state.gate.status || "")) text = state.gate.status.replace("_", " ");
    else if (state.ringAt) text = `${mmss((t - state.ringAt) / 1000)} ringing`;
  }
  if (el.timer.textContent !== text) el.timer.textContent = text;
  const ended = state.callStart && !state.resumable && !timedOut() && !el.ended.hidden ? mmss(((state.callEnd || t) - state.callStart) / 1000) : "";
  if (el.endedR.textContent !== ended) el.endedR.textContent = ended;
}

/* ---------- request line: why it is held, while it rings ---------- */

function renderReq() {
  renderFinds();
  const show = ["paged", "connecting"].includes(state.phase) && Boolean(state.gate) && !sandboxRunning() && !asking();
  let text = "";
  if (show) {
    const g = state.gate;
    const first = g && Array.isArray(g.findings) && g.findings[0] ? g.findings[0].summary : "";
    text = String((g && (g.headline || (g.tier && g.tier.reason) || first)) || "").trim().replace(/[.!?]$/, "");
    text = shortenHashes(text);
    if (/^[A-Z][a-z]/.test(text)) text = text.charAt(0).toLowerCase() + text.slice(1);
  }
  const said = String(state.gateText || "").toLowerCase();
  const dup = Boolean(text) && said.includes(text.toLowerCase());
  el.req.hidden = !show || !text || dup;
  if (el.reqText.textContent !== text) el.reqText.textContent = text;
}

// Every finding on the gate. The call speaks at most five grouped risks; the dependency check keeps each one in its items.
function findingLines(g) {
  if (!g || !Array.isArray(g.findings)) return [];
  const deps = (g.checks || []).find((c) => c && c.id === "deps" && Array.isArray(c.items) && c.items.length);
  return g.findings
    .filter((f) => !["route", "saved reason", "undecided"].includes(String(f.detail || "").toLowerCase()))
    .flatMap((f) => (deps && f.rule_id === "preinstall-deps" ? deps.items.map((i) => String(i.text || "")) : [String(f.summary || "")]))
    .filter(Boolean);
}

function renderFinds() {
  const lines = state.phase === "idle" ? [] : findingLines(state.gate);
  el.finds.hidden = lines.length < 2;
  if (el.finds.hidden) return;
  setText(el.findsSum, `All findings (${lines.length})`);
  if (el.findsList.dataset.key === lines.join("\n")) return;
  el.findsList.dataset.key = lines.join("\n");
  el.findsList.replaceChildren(...lines.map((line) => { const li = document.createElement("li"); li.textContent = line; return li; }));
}

/* ---------- status pane: Step n of 6, the six segments, headline, Now and Next ---------- */

const STEP_NAMES = ["Change", "Checks", "Sandbox", "Call", "Reason", "Go"];

function rollPct() {
  const r = state.gate && state.gate.rollout;
  return r && typeof r.percent === "number" ? r.percent : null;
}

/* ---------- talk to widen: a call opened again on the bound session while the rollout is live ----------
   Widening is only ever spoken. After the go the first call ends, so the done screen offers the call again.
   Silence on this call changes nothing: the server runs no countdown on a bound session (only a health alert
   arms one, and that alert has its own screen). Widen still needs every target in the ring on the approved
   build and the server's re-hash. Saying hold or roll back rolls the release back. */
function canTalkRollout() {
  const g = state.gate;
  const sess = state.session || {};
  if (state.phase !== "done" || state.rolloutTalk || !g || g.status !== "rolling_out") return false;
  if ((g.rollout && g.rollout.paused) || sess.alert_reason === "health_spike") return false;
  const pct = rollPct();
  return sess.state === "bound" && pct != null && pct < 100;
}

function rolloutNow() {
  const pct = rollPct();
  return pct != null ? `Rollout at ${pct}%.` : "Rollout is live.";
}

function startRolloutTalk() {
  state.rolloutTalk = true;
  state.unlocked = true;
  state.callStart = performance.now();
  state.callEnd = 0;
  holdWake();
  if (liveWanted()) { startLive(); return; }
  speakThenListen(`${rolloutNow()} Say widen, or roll back.`);
  if (Recognition) unlockMic();
}

// Hang up a widen call. Nothing is sent: the rollout stays where it is.
function endRolloutTalk() {
  if (!state.rolloutTalk) return;
  state.rolloutTalk = false;
  endLive("end");
  stopListening();
  cancelSpeech();
  setPhase("done");
  flapFromGate();
  setGateLine(rolloutNow());
}

function shortWhy() {
  switch (state.endKind) {
    case "silence": return asking() ? "No reason was spoken." : "Silence held it.";
    case "hold_expired": return "The hold timed out.";
    case "unanswered": return "No one answered.";
    case "hold": return state.review === "escalated" ? "Escalated to a second approver." : "You put it on hold.";
    case "stop": return "You stopped it.";
    case "stopped": return "The desk stopped it.";
    case "unspoken": return state.gate && state.gate.status === "stopped" ? "The desk stopped it. No reason was spoken." : "No reason was spoken.";
    case "blocked": return installGate() ? "Blocked. Nothing installs." : "Blocked. Nothing ships.";
    case "paused": return "The desk paused it.";
    case "rolled_back": return "The rollout was rolled back.";
    case "saved": return "Your reason is saved.";
    case "readback": return "The readback did not match.";
    case "error": return "The gate could not be reached.";
    default: return "This session is closed.";
  }
}

// The status pane for this moment. Step 0 means no step line.
function phoneView() {
  const p = state.phase;
  const g = state.gate;
  const build = short(state.boundSha || (g && g.artefact_sha256));
  const rbOn = readbackOn();
  const goNext = rbOn ? "Then say the last four." : `Then it binds to ${build}.`;
  if (state.notFound) return { step: 0, h: "This release was not found.", now: "Nothing ships from this page.", next: "Open the link from the console again." };
  if (!g || p === "idle") return { step: 0, h: "Nothing is waiting.", now: "Nothing to do.", next: "It rings when one is held." };
  if (state.session && alertLive(state.gate, state.session) && !ENDED.includes(p)) {
    if (state.session.alert_reason === "install_recheck") return { step: 0, h: "A new problem in an install.", now: "Say roll it back.", next: "Silence rolls it back." };
    return { step: 0, h: "Errors jumped.", now: "Say go to keep it.", next: "Silence rolls it back." };
  }
  if (asking() && !ENDED.includes(p)) {
    const paused = g.status === "paused";
    return { step: 0, h: paused ? "The desk paused this." : "The desk stopped this.", now: "Say why, for the record.", next: paused ? "Reason recorded, then paused." : "Reason recorded, then held." };
  }
  if (state.waitVerdict && state.reviewerPassed && ["speaking", "listening", "nomic"].includes(p)) {
    return { step: 6, h: "Still checking.", now: "The evidence check is still running.", next: "Then say go again." };
  }
  if (sandboxRunning(g) && !ENDED.includes(p)) return { step: 3, h: "Sandbox running.", now: "Held. Nothing ships.", next: "It rings you when done." };
  switch (p) {
    case "paged": return { step: 4, h: "Needs your voice.", now: "Held. Nothing ships.", next: "Hear why, then answer." };
    case "connecting":
      if (state.rolloutTalk) return { step: 6, h: "Connecting.", now: rolloutNow(), next: "Say widen, or roll back." };
      return { step: 4, h: "Connecting.", now: "Opening the call.", next: "The gate says why." };
    case "speaking":
      if (state.rolloutTalk) return { step: 6, h: "Widen?", now: rolloutNow(), next: "Say widen, or roll back." };
      if (state.reviewerPassed) return { step: 6, h: "Say go.", now: "Reason passed.", next: goNext };
      if (state.review === "asks" || state.floor === "reviewer") return { step: 5, h: "One more question.", now: "Reason not enough yet.", next: "Answer, then say go." };
      if (!state.listened) return { step: 4, h: "Hear why.", now: "The gate is speaking.", next: "Then you say why." };
      return { step: 5, h: "Say why.", now: "The gate is speaking.", next: "A reviewer checks it." };
    case "listening":
    case "nomic": {
      const mic = p === "nomic" ? "Mic blocked. Type instead." : "Listening to you.";
      if (state.rolloutTalk) return { step: 6, h: "Say widen.", now: p === "nomic" ? mic : rolloutNow(), next: "Or roll back. Ending the call keeps it." };
      if (state.reviewerPassed) return { step: 6, h: "Say go.", now: p === "nomic" ? mic : "Reason passed.", next: goNext };
      if (state.review === "asks") return { step: 5, h: "One more question.", now: p === "nomic" ? mic : "Reason not enough yet.", next: "Answer, then say go." };
      return { step: 5, h: "Say why.", now: mic, next: "A reviewer checks it." };
    }
    case "checking":
      if (state.reviewerPassed) return { step: 6, h: "Checking.", now: "The gate is checking.", next: goNext };
      return { step: 5, h: "Checking your reason.", now: "Reviewer is checking.", next: "Pass: you can say go." };
    case "readback": return { step: 6, h: "Say the last four.", now: "Your go was heard.", next: `It binds to ${build}.` };
    case "bound": return { step: 6, h: "Approved for this build.", now: "Hashing the build again.", next: "Same bytes: rollout starts." };
    case "done": {
      const pct = rollPct();
      return { step: 6, end: true, h: "Same bytes.", now: pct ? `Rollout started at ${pct}%.` : "Rollout starting.", next: "Wider only by your voice." };
    }
    case "refused": return { step: 6, end: true, bad: true, h: "Nothing shipped.", now: state.refusedNow || "The build changed after your yes.", next: "The desk starts a new one." };
    case "held":
    case "closed":
      if (state.resumable && state.interrupted) {
        return { step: state.stepMax || 4, end: true, h: "Call interrupted.", now: state.interruptedHeld ? "Held by silence. Nothing shipped." : "Nothing shipped.", next: "Pick up where you left off." };
      }
      if (state.resumable) {
        return { step: state.stepMax || 4, end: true, h: "On hold.", now: "Nothing ships.", next: state.reviewerPassed ? "Say go to continue." : "Say why, then go, to continue." };
      }
      const back = g.status === "rolled_back";
      return { step: state.stepMax || 4, end: true, h: state.endKind === "saved" ? "Reason saved." : back ? "Back on the last good build." : "Nothing ships.", now: shortWhy(), next: "The desk can start again." };
    default: return { step: 0, h: "", now: "", next: "" };
  }
}

function setText(node, text) { if (node.textContent !== text) node.textContent = text; }

// Build ids and the readback four in Geist Mono with a slashed zero, so "c0fe" never reads as a letter O.
const HEXY = /\b(?=[0-9a-f]*\d)[0-9a-f]{4,12}\b/g;
function setMono(node, text) {
  if (node.dataset.text === text) return;
  node.dataset.text = text;
  const parts = [];
  let last = 0;
  for (const m of text.matchAll(HEXY)) {
    if (m.index > last) parts.push(text.slice(last, m.index));
    const code = document.createElement("span");
    code.className = "mono";
    code.textContent = m[0];
    parts.push(code);
    last = m.index + m[0].length;
  }
  parts.push(text.slice(last));
  node.replaceChildren(...parts);
}

function renderSteps() {
  const v = phoneView();
  if (v.step && !v.end) state.stepMax = Math.max(state.stepMax || 0, v.step);
  const step = v.step;
  el.stepline.hidden = !step;
  if (step) {
    setText(el.stepNo, `Step ${step} of 6`);
    setText(el.stepName, `${STEP_NAMES[step - 1]}${v.end ? (state.resumable ? " · on hold" : " · ended") : ""}`);
    const box = state.gate && state.gate.sandbox;
    const noSandbox = !(box && box.state);
    [...el.segs.children].forEach((seg, i) => {
      const n = i + 1;
      let c = "";
      if (n < step) c = n === 3 && noSandbox ? "dash" : "ok";
      else if (n === step) c = v.end ? (v.bad ? "no" : state.phase === "done" ? "ok" : "now") : "now";
      if (seg.className !== c) seg.className = c;
    });
  }
  setText(el.headline, v.h);
  el.nn.hidden = !v.now && !v.next;
  setMono(el.nowLine, v.now);
  setMono(el.nextLine, v.next);
  // One live line for screen readers on the word: "Step 4 of 6, Call. Held."
  const word = flapWord ? capFirst(flapWord.toLowerCase()) : "";
  el.flap.setAttribute("aria-label", step ? `Step ${step} of 6, ${STEP_NAMES[step - 1]}. ${word}.` : `Gate state ${flapWord}`);
  renderCert();
  renderSayGo();
}

/* ---------- after a pass: one plain instruction, like a bank's confirm screen ---------- */

function sayGoOn() {
  const g = state.gate;
  const p = state.phase;
  if (!g || !state.reviewerPassed || state.rolloutTalk || state.waitVerdict || asking()) return false;
  if (["idle", "paged", "connecting", "readback", ...ENDED].includes(p)) return false;
  if (state.session && state.session.state === "bound") return false;
  return !["rolling_out", "clear", "rejected", "blocked", "rolled_back", "stopped", "paused"].includes(g.status || "");
}

function renderSayGo() {
  const on = sayGoOn();
  el.sayGo.hidden = !on;
  if (on) el.board.dataset.say = state.goMiss ? "miss" : "go"; else delete el.board.dataset.say;
  if (!on) return;
  const g = state.gate;
  const sha = String(state.boundSha || g.artefact_sha256 || "");
  const strict = Boolean(state.health && state.health.spoken_build === true);
  const { name, version } = packageFacts(g);
  const spec = name ? `${name}${version ? `@${version}` : ""}` : "";
  setText(el.sgTop, state.goMiss ? (strict ? "Didn't catch the build." : "Didn't catch that.") : "Your reason was accepted.");
  setText(el.sgGo, strict && sha ? `Go ${sha.slice(0, 4)}` : "Go");
  const parts = [sha ? `binds to build ${sha.slice(0, 4)} ${sha.slice(4, 8)}` : "binds to this build", spec].filter(Boolean).map((t) => {
    const span = document.createElement("span");
    span.textContent = t;
    return span;
  });
  el.sgBind.replaceChildren(...parts.flatMap((span, i) => (i ? [" · ", span] : [span])));
}

// A bare go is not a new screen: the current segment pulses once, a red snackbar says why.
function bareGoRefused() {
  toast(copy("bareGo"), "red");
  buzz(30);
  el.segs.classList.remove("pulse");
  void el.segs.offsetWidth;
  el.segs.classList.add("pulse");
}

/* ---------- captions: the speaker with the floor is the hero ---------- */

// A 64-character digest is unreadable aloud and on a phone. Show and say the first 8.
function shortenHashes(text) {
  return String(text || "").replace(/\b[0-9a-f]{16,}\b/gi, (h) => h.slice(0, 8));
}

function enter(node) {
  node.classList.remove("enter");
  void node.offsetWidth;
  node.classList.add("enter");
}

// When the floor changes, the old hero drops to a previous line. Two previous lines at most.
function takeFloor(who) {
  if (state.floor === who) return;
  const outgoing = state.floor === "you" ? state.youText : state.gateText;
  if (outgoing) {
    const label = state.floor === "you" ? "You" : state.floor === "reviewer" ? "Reviewer" : "Gate";
    const last = state.history[state.history.length - 1];
    const ms = state.floor === "you" ? turnSub() : turnSub(latencyText());
    if (!last || last.text !== outgoing) state.history.push({ label, text: outgoing, ms });
    if (state.history.length > 2) state.history.shift();
  }
  // A new speaker is a new turn. The gate's line takes the next measured first-audio time, if one comes.
  if (who !== "you" || state.floor !== "you") state.turnNo++;
  if (who !== "you") state.latAt = latencies().length;
  if (state.floor === "you") { state.youText = ""; state.youTag = ""; el.youFinal.textContent = ""; el.youInterim.textContent = ""; }
  state.floor = who;
  el.captions.dataset.floor = who;
  renderHistory();
}

function renderHistory() {
  const h = state.history;
  [el.prev0, el.prev1].forEach((node, i) => {
    const item = h[h.length - 2 + i];
    node.hidden = !item;
    node.classList.toggle("old", i === 0 && h.length === 2);
    if (!item) { node.textContent = ""; return; }
    const b = document.createElement("b");
    b.textContent = item.label;
    const parts = [b];
    if (item.ms) { const m = document.createElement("span"); m.className = "ms"; m.textContent = ` ${item.ms}`; parts.push(m); }
    parts.push(document.createElement("br"), item.text);
    node.replaceChildren(...parts);
  });
}

function clearCaptions() {
  state.history = [];
  state.turnNo = 0;
  state.latAt = -1;
  state.floor = "gate";
  state.gateText = "";
  state.youText = "";
  state.youTag = "";
  el.captions.dataset.floor = "gate";
  el.gateLine.textContent = "";
  el.youFinal.textContent = "";
  el.youInterim.textContent = "";
  renderHistory();
  renderHeroes();
}

function setGateLine(text, who = "gate") {
  const t = capFirst(shortenHashes(text).trim());
  takeFloor(who);
  if (t === state.gateText && el.gateLine.textContent === t) { renderWho(); return; }
  state.gateText = t;
  el.gateLine.textContent = t;
  if (t) enter(el.gateLine);
  renderHeroes();
  renderWho();
  renderReq();
  if (who === "gate") txLocal("gate", t);
}

// Browser mode karaoke: words already spoken are ink, words to come are faint.
function markSpoken(text, upto) {
  if (state.gateText !== text || el.gateLine.hidden) return;
  const cut = Math.max(0, Math.min(text.length, upto));
  const said = document.createTextNode(text.slice(0, cut));
  const rest = document.createElement("span");
  rest.className = "next";
  rest.textContent = text.slice(cut);
  el.gateLine.replaceChildren(said, rest);
}
function unmarkSpoken() {
  if (el.gateLine.querySelector(".next")) el.gateLine.textContent = state.gateText;
}

function setYou(final, interim = "", tag = "") {
  txLocal("you", capFirst(final || ""), interim || "");
  if (!final && !interim) {
    if (state.floor === "you") {
      state.youText = "";
      el.youFinal.textContent = "";
      el.youInterim.textContent = "";
      // Nothing said yet: the gate line keeps the floor.
      state.floor = state.gateText ? "gate" : "you";
      el.captions.dataset.floor = state.floor;
      renderHeroes();
      renderWho();
    }
    return;
  }
  const wasFloor = state.floor === "you" && Boolean(state.youText);
  takeFloor("you");
  state.youText = capFirst(`${final}${interim ? (final ? " " : "") + interim : ""}`.trim());
  state.youTag = tag;
  el.youFinal.textContent = capFirst(final);
  el.youInterim.textContent = interim ? (final ? " " : "") + (final ? interim : capFirst(interim)) : "";
  if (!wasFloor) enter(el.youLine);
  renderHeroes();
  renderWho();
}

function renderHeroes() {
  const you = state.floor === "you";
  el.youLine.hidden = !you;
  el.gateLine.hidden = you || !state.gateText || (state.phase === "paged" && sandboxRunning());
  // Captions are bottom anchored: the newest line stays in view when the list is taller than the room.
  // After the call the summary leads instead (renderSummary scrolls to its top).
  if (el.app.dataset.sum !== "on") el.captions.scrollTop = el.captions.scrollHeight;
}

function gateVoice() {
  return state.mode === "live" && live.ready ? "Gemini Live" : "browser speech";
}

function reviewerChip() {
  const label = String(state.reviewerLabel || "").split(/\.\s/)[0].trim();
  return label.slice(0, 26);
}

// Measured first-audio times from the Live relay, one per finished turn. Empty under browser speech.
function latencies() {
  const l = state.gate && state.gate.live && state.gate.live.turn_latency_ms;
  return Array.isArray(l) ? l : [];
}
// The first-audio time that belongs to the gate line now showing, or "not measured".
function latencyText() {
  const l = latencies();
  const v = state.latAt >= 0 ? l[state.latAt] : undefined;
  return typeof v === "number" ? `first audio ${Math.round(v)} ms` : "not measured";
}

function renderWho() {
  const quiet = ["idle", "connecting", ...ENDED].includes(state.phase);
  const f = state.floor;
  const hasText = f === "you" ? Boolean(state.youText) : Boolean(state.gateText);
  el.who.hidden = quiet || !hasText || (state.phase === "paged" && sandboxRunning());
  if (el.who.hidden) return;
  let name = "Gate";
  let chip = gateVoice();
  if (state.phase === "paged") { name = asking() ? "The gate will say" : "Why it rang"; chip = ""; }
  if (f === "reviewer") { name = "Reviewer"; chip = reviewerChip(); }
  if (f === "you") { name = "You"; chip = state.youTag; }
  el.whoName.textContent = name;
  el.whoChip.hidden = !chip;
  el.whoChip.textContent = chip;
  const ms = state.phase === "paged" ? "" : f === "you" ? turnSub() : turnSub(latencyText());
  if (el.whoMs.textContent !== ms) el.whoMs.textContent = ms;
}

function setSub(text) {
  el.sub.hidden = !text;
  el.sub.textContent = text || "";
}

/* ---------- voice check card ---------- */
// Pure helpers (tests run this block in node). Measure on the phone, decide on the server: the phone sends
// numbers only, and the server names the certainty (shipgate/voice_check.py). No audio leaves for this.
const VC_VOICED_DB = -45;
const VC_PAUSE_MS = 300;
const VC_END_MS = 600;
const VC_MAX_POINTS = 300;

const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

// Autocorrelation pitch on one frame of 16 kHz PCM16, halved to 8 kHz. 70 to 400 Hz, null when not periodic.
function framePitch(pcm) {
  const n = pcm.length >> 1;
  if (n < 160) return null;
  const x = new Float32Array(n);
  let mean = 0;
  for (let i = 0; i < n; i++) { x[i] = (pcm[2 * i] + pcm[2 * i + 1]) / 65536; mean += x[i]; }
  mean /= n;
  let r0 = 0;
  for (let i = 0; i < n; i++) { x[i] -= mean; r0 += x[i] * x[i]; }
  if (r0 <= 0) return null;
  const hi = Math.min(114, n - 2);
  const rs = new Float32Array(hi + 2);
  let top = -Infinity;
  for (let lag = 19; lag <= hi + 1; lag++) {
    let r = 0;
    for (let i = 0; i < n - lag; i++) r += x[i] * x[i + lag];
    rs[lag] = r / ((n - lag) / n);
    if (lag >= 20 && lag <= hi) top = Math.max(top, rs[lag]);
  }
  if (top / r0 < 0.5) return null;
  // The first peak near the top, not the top itself: whole multiples of the period score about as high.
  for (let lag = 20; lag <= hi; lag++) {
    if (rs[lag] >= 0.9 * top && rs[lag] >= rs[lag - 1] && rs[lag] >= rs[lag + 1]) return 8000 / lag;
  }
  return null;
}

function frameDb(pcm) {
  let sq = 0;
  for (let i = 0; i < pcm.length; i++) { const s = pcm[i] / 32768; sq += s * s; }
  return Math.max(-100, 20 * Math.log10(Math.sqrt(sq / Math.max(1, pcm.length)) || 1e-5));
}

// frames: [{t ms, db, hz|null}] for one answer. Returns the delivery object, or null when too little was voiced.
function measureDelivery(frames, frameMs) {
  const voiced = frames.filter((f) => f.db > VC_VOICED_DB);
  if (voiced.length < 3) return null;
  const t0 = voiced[0].t;
  const t1 = voiced[voiced.length - 1].t + frameMs;
  let pause = 0;
  for (let i = 1; i < voiced.length; i++) {
    const gap = voiced[i].t - voiced[i - 1].t - frameMs;
    if (gap >= VC_PAUSE_MS) pause += gap;
  }
  const pitched = voiced.filter((f) => f.hz);
  const hz = pitched.map((f) => f.hz).sort((a, b) => a - b);
  const median = hz.length ? hz[hz.length >> 1] : null;
  const loud = voiced.reduce((a, f) => a + f.db, 0) / voiced.length;
  // Inflection: least-squares slope of pitch in semitones over the last 600 ms of voiced, pitched audio.
  let slope = null;
  if (pitched.length) {
    const end = pitched[pitched.length - 1].t;
    const tail = pitched.filter((f) => f.t >= end - VC_END_MS);
    if (tail.length >= 4) {
      const xs = tail.map((f) => f.t / 1000), ys = tail.map((f) => 12 * Math.log2(f.hz / 100));
      const mx = xs.reduce((a, b) => a + b, 0) / xs.length, my = ys.reduce((a, b) => a + b, 0) / ys.length;
      let num = 0, den = 0;
      xs.forEach((xv, i) => { num += (xv - mx) * (ys[i] - my); den += (xv - mx) ** 2; });
      slope = den > 0 ? num / den : null;
    }
  }
  const span = frames.filter((f) => f.t >= t0 && f.t < t1);
  const step = Math.max(1, Math.ceil(span.length / VC_MAX_POINTS));
  const series = span.filter((_, i) => i % step === 0).map((f) => [Math.round(f.t - t0), Math.round(f.db * 10) / 10, f.hz ? Math.round(f.hz) : null]);
  return {
    speech_ms: Math.round(t1 - t0),
    pause_ms: Math.round(pause),
    median_pitch_hz: median === null ? null : Math.round(median),
    mean_dbfs: Math.round(loud * 10) / 10,
    end_slope_st_s: slope === null ? null : Math.round(slope * 100) / 100,
    series,
  };
}

const vcMmss = (ms) => { const s = Math.round(ms / 1000); return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`; };
const vcWord = (p) => String(p || "").split(" ").map((w) => (w === "i" ? "I" : w)).join(" ");

function vcFace(label) {
  const mouth = label === "Confident" ? "M8.5 14.5q3.5 3 7 0" : label === "Unsure" || label === "Hedging" ? "M8.5 15.5q1.75-1.5 3.5 0t3.5 0" : "M8.5 15h7";
  return `<svg class="vc-face" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9.5"/><path d="M9 9.5v1M15 9.5v1"/><path d="${mouth}"/></svg>`;
}

function vcWave(check) {
  const pts = Array.isArray(check.series) ? check.series : [];
  if (!pts.length) return "";
  const W = 320, H = 96, top = 6, base = 80;
  const dur = Math.max(1000, (check.stats && check.stats.speech_s ? check.stats.speech_s * 1000 : pts[pts.length - 1][0]));
  const x = (t) => (Math.min(dur, t) / dur) * W;
  const bw = Math.max(1, (W / pts.length) * 0.6);
  const bars = pts.map(([t, db]) => {
    const h = Math.max(1, Math.min(1, (db + 60) / 60) * (base - top));
    return `<rect x="${x(t).toFixed(1)}" y="${((top + base) / 2 - h / 2).toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="0.5"/>`;
  }).join("");
  const hz = pts.map((p) => p[2]).filter(Boolean);
  let line = "";
  if (hz.length) {
    const lo = Math.min(...hz) * 0.9, hi = Math.max(...hz) * 1.1;
    const y = (v) => base - ((Math.log(v) - Math.log(lo)) / (Math.log(hi) - Math.log(lo) || 1)) * (base - top);
    let d = "", gap = true;
    pts.forEach(([t, , v]) => {
      if (!v) { gap = true; return; }
      d += `${gap ? "M" : "L"}${x(t).toFixed(1)} ${y(v).toFixed(1)}`;
      gap = false;
    });
    line = `<path class="vc-pitch" d="${d}"/>`;
  }
  const marks = (check.marks || []).map((m) => `<g class="vc-mark"><path d="M${x(m.at_ms).toFixed(1)} ${top}V${base}"/><text x="${Math.min(W - 2, x(m.at_ms) + 3).toFixed(1)}" y="${top + 9}">${esc(vcWord(m.word))}</text></g>`).join("");
  let ticks = "";
  for (let t = 0; t <= dur; t += 2000) ticks += `<text x="${Math.min(W - 26, x(t)).toFixed(1)}" y="${H - 2}">${vcMmss(t)}</text>`;
  return `<svg class="vc-wave" viewBox="0 0 ${W} ${H}" role="img" aria-label="Pitch and volume over the answer"><g class="vc-bars">${bars}</g>${line}${marks}<g class="vc-axis">${ticks}</g></svg>`;
}

// asker: "Gemini" only when Gemini Live carried the call; otherwise "the gate". Never call the stub Gemini.
function voiceCardHtml(check, asker = "the gate") {
  if (!check || !check.label) return "";
  const s = check.stats || {};
  const nm = "not measured";
  const hedgeCell = s.hedge_count ? `${s.hedge_count} · ${vcWord(s.hedges[0])}` : s.hedge_count === 0 ? "0" : nm;
  const cells = [
    ["Pitch", s.pitch_hz != null ? `${s.pitch_hz} Hz` : nm],
    ["Loudness", s.loudness_dbfs != null ? `${s.loudness_dbfs} dBFS` : nm],
    ["Pace", s.pace_wpm != null ? `${s.pace_wpm} wpm` : nm],
    ["Inflection", s.inflection || nm],
    ["Hedge words", hedgeCell],
  ];
  const tone = check.tone ? `<p class="vc-tone">Tone: ${esc(check.tone)} (${esc(check.tone_note || "estimated from pitch, loudness and pace")})</p>` : "";
  const asked = check.outcome === "asked"
    ? `<div class="vc-asked"><p><b>Why ${esc(asker)} asked again:</b> ${(check.triggers || []).map(esc).join(" · ")}</p><p class="vc-q">${esc(check.question || "")}</p></div>`
    : "";
  const legend = check.series && check.series.length ? `<p class="vc-legend"><span class="vc-sw vc-sw-p"></span>Pitch<span class="vc-sw vc-sw-v"></span>Volume</p>` : "";
  return `<div class="vc-top" data-label="${esc(check.label)}">${vcFace(check.label)}<div><p class="vc-k">Answer certainty</p><p class="vc-label">${esc(check.label)}</p>${tone}</div></div>`
    + `<p class="vc-why">${esc(check.why || "")}</p>${vcWave(check)}${legend}${asked}`
    + `<dl class="vc-stats">${cells.map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>`;
}
/* ---------- end voice check card ---------- */


// The card for the latest answer, under the transcript. Drawn from the gate's reviewer object.
function renderVoiceCard() {
  const rv = state.gate && state.gate.reviewer;
  const check = rv && rv.voice_check;
  const asker = state.mode === "live" && live.model ? "Gemini" : "the gate";
  const key = check ? JSON.stringify(check) + asker : "";
  el.vcard.hidden = !check;
  if (el.vcard.dataset.key === key) return;
  el.vcard.dataset.key = key;
  el.vcard.innerHTML = check ? voiceCardHtml(check, asker) : "";
}

/* ---------- transcript and decision summary ---------- */

// Lines this phone authored or heard on this call, newest last. Mirrored only while a call is on, so the
// ringing preview and the end-of-call lines (the summary covers those) never enter the record.
function txLocal(who, text, interim = "") {
  const tx = state.tx;
  if (!state.callStart || state.callEnd || ENDED.includes(state.phase)) return;
  const last = tx.local[tx.local.length - 1];
  if (!text && !interim) {
    if (last && last.who === who && !last.final) tx.local.pop();
    renderTx();
    return;
  }
  // The same speaker still talking (Live streams a turn in pieces; a spoken answer grows): update the line.
  if (last && last.who === who && !last.final) { last.text = text; last.interim = interim; }
  else {
    if (last) last.final = true;
    tx.local.push({ who, text, interim, final: false, at: performance.now() });
  }
  renderTx();
}

const txNorm = (t) => String(t || "").toLowerCase().replace(/[^a-z0-9]+/g, "");

// A local line the server already recorded (same speaker, same words) is dropped: the server copy wins.
function txCovered(item, server) {
  const mine = txNorm(item.text + item.interim);
  if (mine.length < 2) return false;
  return server.some((s) => s.kind === "line" && s.who === item.who && (txNorm(s.text).includes(mine) || (mine.includes(txNorm(s.text)) && txNorm(s.text).length > 8)));
}

function txReset(gateId = "") {
  state.tx = { server: [], summary: null, count: -1, busy: false, local: [], open: null, checking: false, gateId };
  renderTx();
  renderSummary();
}

// Read the record again when this gate's audit trail grew. The poll already carries the events.
async function syncRecord(force = false) {
  const tx = state.tx;
  const g = state.gate;
  if (!g || !state.gateId || g.id !== state.gateId) return;
  if (tx.gateId !== g.id) txReset(g.id);
  const n = Array.isArray(g.audit_events) ? g.audit_events.length : 0;
  if ((n === state.tx.count && !force) || state.tx.busy) return;
  const t = state.tx;
  t.busy = true;
  try {
    const r = await api(`/api/v1/gates/${encodeURIComponent(g.id)}/summary`);
    if (r.ok && r.body && r.body.gate_id === state.gateId && state.tx === t) {
      t.count = n;
      t.summary = r.body;
      t.server = Array.isArray(r.body.transcript) ? r.body.transcript : [];
      t.local = t.local.filter((item) => !txCovered(item, t.server));
      renderTx();
      renderSummary();
    }
  } catch { /* the next poll tries again */ } finally {
    t.busy = false;
  }
}

function txItems() {
  const tx = state.tx;
  const items = tx.server.map((s) => ({ ...s, interim: "" }));
  const onLive = state.mode === "live" && Boolean(live.ready);
  tx.local.forEach((l) => items.push({ kind: "line", who: l.who, label: l.who === "you" ? "You" : onLive ? "Gemini" : "Gate", text: l.text, interim: l.interim, local: true }));
  if ((tx.checking || (state.phase === "checking" && !state.reviewerPassed)) && !ENDED.includes(state.phase)) {
    items.push({ kind: "chip", text: "Reviewer: checking…", tone: "neutral", local: true });
  }
  return items;
}

function txOpen() {
  const tx = state.tx;
  if (tx.open !== null) return tx.open;
  return !ENDED.includes(state.phase);
}

function renderTx() {
  const items = txItems();
  const phase = state.phase;
  const on = Boolean(state.gate) && items.length > 0 && !["idle", "paged", "connecting", "readback"].includes(phase);
  el.tx.hidden = !on;
  el.app.dataset.tx = on ? "on" : "off";
  if (!on) return;
  const open = txOpen();
  el.tx.dataset.open = open ? "true" : "false";
  el.txToggle.setAttribute("aria-expanded", open ? "true" : "false");
  el.txToggle.setAttribute("aria-label", open ? "Collapse transcript" : "Expand transcript");
  setText(el.txCount, String(items.length));
  const list = el.txList;
  const nearEnd = list.scrollHeight - list.scrollTop - list.clientHeight < 48;
  const rows = items.map((item) => {
    const li = document.createElement("li");
    if (item.kind === "chip") {
      li.className = "tx-chip";
      li.dataset.tone = item.tone || "neutral";
      const span = document.createElement("span");
      span.textContent = item.text;
      li.appendChild(span);
      return li;
    }
    li.className = "tx-line";
    li.dataset.who = item.who === "you" ? "you" : "gate";
    const who = document.createElement("b");
    who.textContent = item.label || (item.who === "you" ? "You" : "Gate");
    const text = document.createElement("span");
    text.className = "tx-text";
    text.textContent = item.text;
    if (item.interim) {
      const next = document.createElement("span");
      next.className = "tx-interim";
      next.textContent = (item.text ? " " : "") + item.interim;
      text.appendChild(next);
    }
    li.append(who, text);
    return li;
  });
  list.replaceChildren(...rows);
  if (nearEnd || !open || items.length !== state.tx.shown) list.scrollTop = list.scrollHeight;
  state.tx.shown = items.length;
}

function sumRow(label, value, cls = "") {
  const dt = document.createElement("dt");
  dt.textContent = label;
  const dd = document.createElement("dd");
  if (cls) dd.className = cls;
  if (Array.isArray(value)) dd.append(...value); else dd.textContent = value;
  return [dt, dd];
}

function muted(text) {
  const s = document.createElement("span");
  s.className = "q";
  s.textContent = text;
  return s;
}

const SUM_TONE = { bound: "sage", held: "ochre", escalated: "clay", blocked: "clay", rejected: "clay", rolled_back: "clay" };

function renderSummary() {
  const sum = state.tx.summary;
  // An interrupted call is not over, even if silence held it meanwhile: no end-of-call summary until it ends.
  const on = Boolean(sum && sum.ended && state.gate && sum.gate_id === state.gate.id) && ENDED.includes(state.phase) && !state.interrupted;
  const was = el.app.dataset.sum === "on";
  el.summary.hidden = !on;
  el.app.dataset.sum = on ? "on" : "off";
  if (!on) return;
  if (!was) requestAnimationFrame(() => { el.captions.scrollTop = 0; });
  el.summary.dataset.tone = SUM_TONE[sum.outcome] || "ochre";
  setText(el.sumTag, sum.outcome_word || sum.outcome);
  setText(el.sumLine, sum.line || "");
  const w = sum.what || {};
  const rv = sum.reviewer || {};
  const links = sum.links || {};
  const rows = [];
  const who = (sum.approver && sum.approver.name) || "approver";
  // A check blocked it: no person decided, so no approver row.
  if (sum.outcome !== "blocked") rows.push(sumRow(sum.outcome === "bound" ? "Approved by" : "Approver", sum.approver && sum.approver.known ? who : [who, muted(" · identity not verified")]));
  const { name, version } = packageFacts(state.gate);
  const spec = name ? `${name}${version ? `@${version}` : ""}` : w.change;
  const whatParts = [w.service, spec, w.build ? `build ${w.build}` : ""].filter(Boolean).map((t) => {
    const span = document.createElement("span");
    span.className = "nw";
    span.textContent = t;
    return span;
  });
  rows.push(sumRow("What", whatParts.flatMap((span, i) => (i ? [" · ", span] : [span])), "mono"));
  if (sum.reason) rows.push(sumRow("Reason", `“${sum.reason}”`, "said"));
  if (rv.verdict) {
    const word = rv.verdict === "pass" ? "Passed" : rv.verdict === "escalate" ? "Escalated" : "Asked again";
    rows.push(sumRow("Reviewer", [word, muted(` · ${rv.label || "label missing"}`)]));
  }
  (rv.followups || []).slice(-2).forEach((q, i) => rows.push(sumRow(i ? "" : "It asked", q)));
  const record = [`chain ${sum.chain_verified ? "verified" : "not verified"}`];
  record.push(links.cloud_logging_insert_id ? `Cloud Logging ${String(links.cloud_logging_insert_id).slice(0, 12)}` : "Cloud Logging: not written");
  if (links.audit_event) record.push(`event ${String(links.audit_event).slice(0, 8)}`);
  rows.push(sumRow("Record", record.join(" · "), "mono"));
  el.sumKv.replaceChildren(...rows.flat());
}

el.txToggle.addEventListener("click", () => {
  state.tx.open = !txOpen();
  renderTx();
  if (state.tx.open) el.txList.scrollTop = el.txList.scrollHeight;
});

/* ---------- snackbar ---------- */

function toast(text, tone = "") {
  clearTimeout(state.toastTimer);
  if (!text) { hideToast(); return; }
  el.toastText.textContent = text;
  if (tone) el.toast.dataset.tone = tone; else delete el.toast.dataset.tone;
  el.toast.hidden = false;
  void el.toast.offsetWidth;
  el.toast.classList.add("show");
  state.toastTimer = setTimeout(hideToast, 4500);
}
function hideToast() {
  el.toast.classList.remove("show");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => { el.toast.hidden = true; }, 170);
}

/* ---------- receipt: "Ship Gate check". Said yes to, Build now, the compare mark, then the evidence rows ---------- */

// The digest in groups of four, mono with a slashed zero. Never draws a hash the backend did not send.
function groups(sha, n = 3) {
  const s = String(sha || "").toLowerCase().replace(/^sha256:/, "").slice(0, n * 4);
  const out = [];
  for (let i = 0; i < s.length; i += 4) out.push(s.slice(i, i + 4));
  return out;
}

function hashGroups(node, sha, against = "") {
  const mine = groups(sha);
  const other = groups(against);
  const diff = other.length > 0 && other.join("") !== mine.join("");
  node.classList.toggle("diff", diff);
  node.replaceChildren(...mine.map((g, i) => {
    const u = document.createElement("u");
    u.textContent = g;
    if (diff && other[i] === g) u.className = "same";
    return u;
  }));
  node.setAttribute("aria-label", mine.join("").split("").join(" "));
}

function evRow(label, value) {
  const dt = document.createElement("dt");
  dt.textContent = label;
  const dd = document.createElement("dd");
  dd.textContent = value || "not measured";
  return [dt, dd];
}

function median(list) {
  const a = [...list].sort((x, y) => x - y);
  if (!a.length) return null;
  const m = Math.floor(a.length / 2);
  return a.length % 2 ? a[m] : (a[m - 1] + a[m]) / 2;
}

const turnsWord = (n) => `${n} ${n === 1 ? "turn" : "turns"}`;

function readbackRow() {
  if (!readbackOn()) return "off";
  const rb = state.rb;
  const r = (rb && rb.result) || "";
  const four = (rb && rb.want) || "";
  if (r === "matched") return `${four} · matched${rb.unrecorded ? " · not on the record" : ""}`;
  if (r === "mismatch") return `${four} · did not match`;
  return "not given";
}

function renderEvidence(kind, reason = "") {
  // Readback is an opt-in flag: its row shows only when the flag is on.
  const rows = readbackOn() ? [evRow("Readback", readbackRow())] : [];
  if (kind !== "bound") rows.push(evRow("Why", reason || "not given"));
  rows.push(evRow("Cloud Logging", state.outcome.log || "not measured"));
  if (kind === "bound") {
    // Two honest groups: Gemini's plain reply, and a turn that waited for the reviewer or a gate tool (4 Dec 2026).
    const live = (state.gate && state.gate.live) || {};
    const reply = Array.isArray(live.reply_latency_ms) ? live.reply_latency_ms : [];
    const checked = Array.isArray(live.checked_latency_ms) ? live.checked_latency_ms : [];
    if (reply.length || checked.length) {
      const mr = median(reply), mc = median(checked);
      rows.push(evRow("Gemini reply", mr != null ? `${Math.round(mr)} ms median · ${turnsWord(reply.length)}` : "not measured"));
      rows.push(evRow("After a check", mc != null ? `${Math.round(mc)} ms median · ${turnsWord(checked.length)}` : "not measured"));
    } else {
      const l = latencies();
      const m = median(l);
      rows.push(evRow("Voice turn", m != null ? `${Math.round(m)} ms median · ${turnsWord(l.length)}` : "not measured"));
    }
    rows.push(evRow("Cost", state.outcome.cost || "not measured"));
  } else rows.push(evRow("Shipped", "nothing"));
  el.ev.replaceChildren(...rows.flat());
}

// The Cloud Logging insertId and the measured cost for this gate, when there are any. Read only.
async function loadOutcomeFacts(kind, reason) {
  const gid = state.gateId;
  if (!gid) return;
  try {
    const v = await api(`/api/v1/gates/${gid}/audit-verify`);
    const sink = v.ok && v.body && v.body.sink;
    if (sink && sink.sink === "off") state.outcome.log = "off";
    else if (sink && sink.integrated && Array.isArray(sink.insert_ids) && sink.insert_ids.length) state.outcome.log = String(sink.insert_ids[sink.insert_ids.length - 1]).slice(0, 10);
  } catch { /* stays not measured */ }
  try {
    const c = await api("/api/v1/cost");
    const rows = c.ok && c.body && c.body.per_decision && Array.isArray(c.body.per_decision.gates) ? c.body.per_decision.gates : [];
    const mine = rows.find((r) => r.gate_id === gid);
    if (mine && typeof mine.usd === "number") state.outcome.cost = `$${mine.usd < 0.0001 ? mine.usd.toPrecision(2) : mine.usd.toFixed(4)}`;
  } catch { /* stays not measured */ }
  if (gid === state.gateId && !el.receipt.hidden) renderEvidence(kind, reason);
}

// kind: "bound" | "changed" | "refused".
function showReceipt(kind, { said = "", now = "", status = 0, reason = "" } = {}) {
  const r = el.receipt;
  r.dataset.tone = kind === "bound" ? "green" : "red";
  const delay = Math.max(0, flapDoneAt - performance.now()) + 120;
  r.style.setProperty("--receipt-delay", reduceMotion.matches ? "0ms" : `${Math.round(delay)}ms`);
  const same = kind === "bound" && now && now === said;
  const changed = kind === "changed" && now && said && now !== said;
  el.saidRow.hidden = !said || kind === "refused";
  if (said) hashGroups(el.saidHash, said);
  el.nowRow.hidden = !now || kind === "refused";
  if (now) hashGroups(el.nowHash, now, kind === "changed" ? said : "");
  el.cmp.hidden = el.saidRow.hidden || el.nowRow.hidden;
  el.cmp.dataset.tone = changed ? "red" : "green";
  setIcon(el.cmpIcon, changed ? "ne" : "eq");
  el.rreason.hidden = kind !== "refused";
  if (kind === "refused") el.rreason.textContent = `${capFirst(reason.replace(/\.$/, ""))}.`;
  el.rtag.textContent = same ? "same bytes" : changed ? `${status === 409 ? "409 " : ""}hash mismatch` : kind === "bound" ? "" : "refused";
  el.rfootL.textContent = clock();
  el.rfootR.replaceChildren();
  if (kind === "bound") {
    const chip = certChip();
    if (chip) el.rfootR.appendChild(chip);
  }
  const why = kind === "changed" ? "the build changed after your yes" : reason;
  renderEvidence(kind === "bound" ? "bound" : "refused", why);
  r.hidden = false;
  renderSandbox();
  if (kind !== "bound" || now) loadOutcomeFacts(kind === "bound" ? "bound" : "refused", why);
  // Restart the entrance.
  r.style.animation = "none";
  void r.offsetWidth;
  r.style.animation = "";
}

function hideReceipt() { el.receipt.hidden = true; renderSandbox(); }

/* ---------- sandbox strip: the last three events in the receipt's slot, and a tag over the caption ---------- */

const SANDBOX_DONE = ["pass", "warn", "fail"];
function sandboxRows(box) {
  if (Array.isArray(box.rows) && box.rows.length) return box.rows;
  return Object.values(box.stages || {});
}

function renderSandbox() {
  const running = sandboxRunning();
  if (running !== sbWasRunning) {
    sbWasRunning = running;
    renderPrimary();
    renderFloor();
    if (!running && state.phase === "paged" && state.gate && !asking()) setGateLine(plainLine() || promptText() || heldLine());
    renderHeroes();
    renderWho();
    renderReq();
  }
  const box = state.gate && state.gate.sandbox;
  const on = Boolean(box && box.state);
  const events = on && Array.isArray(box.timeline) ? box.timeline.slice(-3) : [];
  // The receipt owns the slot once there is a yes or a refusal.
  el.sbFeed.hidden = !events.length || !el.receipt.hidden;
  if (!el.sbFeed.hidden) {
    el.sbFeed.replaceChildren(...events.map((e, i) => {
      const li = document.createElement("li");
      if (e.denied) li.className = "bad";
      else if (i === events.length - 1) li.className = "new";
      const t = document.createElement("time");
      const at = e.ts ? new Date(e.ts) : null;
      t.textContent = at && !Number.isNaN(at.getTime()) ? at.toTimeString().slice(0, 5) : "";
      const x = document.createElement("span");
      x.className = "t";
      x.textContent = e.text || "";
      li.append(t, x);
      return li;
    }));
  }
  const rows = on ? sandboxRows(box) : [];
  const done = rows.filter((r) => SANDBOX_DONE.includes(r.status)).length;
  const failed = rows.filter((r) => r.status === "fail").length;
  const showTag = on && ["paged", "connecting", "idle"].includes(state.phase);
  el.sbWho.hidden = !showTag;
  if (showTag) {
    const total = Array.isArray(box.rows) && box.rows.length ? box.rows.length : 6;
    el.sbTag.textContent = box.state === "running" ? `running · ${done} of ${total} done` : `${failed ? `${failed} failed · ` : ""}${done} of ${total} done`;
    el.sbTag.className = failed ? "tag fail" : box.state === "running" ? "tag run" : "tag pass";
  }
}

/* ---------- certainty chip and the Signals sheet ---------- */

function certBand() {
  const sig = state.gate && state.gate.signals;
  const fromGate = sig && sig.certainty && sig.certainty.n > 0 ? sig.certainty.band : "";
  const band = state.certBand || fromGate || "";
  return ["low", "medium", "high"].includes(band) ? band : "";
}

function fillCert(node, textNode, band) {
  node.dataset.n = String({ low: 1, medium: 2, high: 3 }[band]);
  textNode.textContent = `certainty ${band}`;
  node.setAttribute("aria-label", `Certainty ${band}. A reading, not a verdict. Open signals`);
}

function certChip() {
  const band = certBand();
  if (!band) return null;
  const b = document.createElement("button");
  b.type = "button";
  b.className = "cert";
  b.setAttribute("aria-haspopup", "dialog");
  b.innerHTML = '<span class="pips" aria-hidden="true"><i></i><i></i><i></i></span><span></span>';
  fillCert(b, b.lastChild, band);
  b.addEventListener("click", () => openSheet(b));
  return b;
}

// Certainty band from the transparent rule, shown only after a reason was checked.
function renderCert() {
  const band = certBand();
  const show = Boolean(state.gate) && Boolean(band) && !el.stepline.hidden
    && !ENDED.includes(state.phase) && state.reviewerPassed;
  el.certChip.hidden = !show;
  if (show) fillCert(el.certChip, el.certText, band);
}

function sigRow(label, value) {
  const dt = document.createElement("dt");
  dt.textContent = label;
  const dd = document.createElement("dd");
  dd.textContent = value == null || value === "" ? "not measured" : String(value);
  return [dt, dd];
}

function renderSheet() {
  const s = (state.gate && state.gate.signals) || {};
  const sec = (v) => (typeof v === "number" ? `${v} s` : null);
  const rows = [
    sigRow("Certainty", certBand() || null),
    sigRow("First words", sec(s.response && s.response.first_words_s)),
    sigRow("Question to answer", sec(s.question_to_answer && s.question_to_answer.median_s)),
    sigRow("Speech rate", s.speech_rate && typeof s.speech_rate.wps_mean === "number" ? `${s.speech_rate.wps_mean} words/s` : null),
    sigRow("Pauses", s.pauses && s.pauses.count != null ? `${s.pauses.count}${s.pauses.longest_s != null ? `, longest ${s.pauses.longest_s} s` : ""}` : null),
    sigRow("Hedging words", s.wording && s.wording.n ? s.wording.hedges : null),
    sigRow("Follow-ups", typeof s.followups === "number" ? s.followups : null),
  ];
  el.sigList.replaceChildren(...rows.flat());
}

let sheetOpener = null;
function openSheet(opener) {
  if (!el.sheet.hidden) return;
  sheetOpener = opener || el.certChip;
  renderSheet();
  el.scrim.hidden = false;
  el.sheet.hidden = false;
  // Back closes the sheet through a history entry of its own. The page itself never touches history.
  try { history.pushState({ shipgateSheet: true }, ""); } catch { /* ignore */ }
  el.sheetClose.focus();
}
function closeSheet(fromPop = false) {
  if (el.sheet.hidden) return;
  el.sheet.hidden = true;
  el.scrim.hidden = true;
  if (!fromPop && history.state && history.state.shipgateSheet) { try { history.back(); } catch { /* ignore */ } }
  if (sheetOpener && sheetOpener.isConnected) sheetOpener.focus();
}
addEventListener("popstate", () => closeSheet(true));
el.certChip.addEventListener("click", () => openSheet(el.certChip));
el.sheetClose.addEventListener("click", () => closeSheet());
el.scrim.addEventListener("click", () => closeSheet());
addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheet(); });

/* ---------- header: honesty line, caller, change line ---------- */

function packageFacts(g) {
  const p = g && g.package;
  let name = "";
  let version = "";
  if (p && typeof p === "object") { name = p.name || ""; version = p.version || ""; }
  else if (typeof p === "string") name = p;
  const spec = String((g && g.package_source && g.package_source.package) || "");
  const at = spec.lastIndexOf("@");
  if (at > 0) {
    if (!name) name = spec.slice(0, at);
    if (!version && spec.slice(0, at) === name) version = spec.slice(at + 1);
  }
  return { name, version };
}

function renderHeader() {
  const g = state.gate;
  renderVoiceCard();
  const { name, version } = packageFacts(g);
  const label = g ? (g.repo || name || g.kind || "Release") : "";
  el.service.textContent = g ? (String(g.team || "").startsWith("trial-") ? `${label} · Trial · repo not verified` : label) : state.notFound ? "Release not found" : "Nothing waiting";
  el.change.hidden = !g;
  if (g) {
    const parts = [];
    if (name) {
      parts.push(`${name} `);
      if (version) { const em = document.createElement("em"); em.textContent = version; parts.push(em); }
    }
    const build = short(state.boundSha || g.artefact_sha256);
    if (build) {
      if (parts.length) parts.push(" · ");
      parts.push("build ");
      const em = document.createElement("em");
      em.textContent = build;
      parts.push(em);
    }
    el.change.replaceChildren(...parts);
    el.change.hidden = !parts.length;
  }
  flapFromGate();
  renderSteps();
  renderRunbar();
  renderTimer();
  renderSandbox();
  adoptReviewerPass(g);
  syncRecord();
}

// The reviewer passed on another path (the console's typed panel, a Live tool result read late): show the
// say-go card. Only a pass on this gate's open session is adopted, and only ever towards "passed".
function adoptReviewerPass(g) {
  if (!g || state.reviewerPassed || !g.session || g.session.state === "closed") return;
  if (g.reviewer && g.reviewer.verdict === "pass") {
    state.reviewerPassed = true;
    state.review = "passed";
    renderSteps();
  }
}

// One plain sentence for why it is held: the check's headline, else the tier reason,
// else the first finding. Never a rule id.
function plainLine(g = state.gate) {
  if (sandboxRunning(g)) return "Sandbox running…";
  const first = g && Array.isArray(g.findings) && g.findings[0] ? g.findings[0].summary : "";
  const text = String((g && (g.headline || (g.tier && g.tier.reason) || first)) || "").trim();
  const sandbox = String((g && g.sandbox && g.sandbox.headline) || "").trim();
  if (!text && !sandbox) return "";
  const s = capFirst(shortenHashes(text || sandbox));
  const line = /[.!?]$/.test(s) ? s : `${s}.`;
  // The sandbox headline joins the caption when the reason does not already carry it.
  const held = sandbox && text && !text.includes(sandbox) ? `${line} ${sandbox}` : line;
  // A release dependency approved on a laptop: the server's fixed words, after the hold reason. Context only.
  const ledger = String((g && g.ledger_line) || "").trim();
  return ledger ? `${held} ${ledger}` : held;
}

// A sandbox run is still going for this gate: the phone waits and says so. Nothing is asked yet.
function sandboxRunning(g = state.gate) {
  return Boolean(g && g.sandbox && g.sandbox.state === "running");
}

/* ---------- honesty line: what is real on this screen. Derived from data, never hand-set. ---------- */

function renderRunbar() {
  const g = state.gate;
  const h = state.health || {};
  // This gate's own Live session succeeded earlier. While a call rings or runs here on browser speech,
  // that earlier run says nothing about the voice now, so only this page's open, ready socket counts then.
  const callOpen = OPEN_PHASES.includes(state.phase) || state.phase === "checking";
  const liveRan = Boolean(g && g.live && g.live.succeeded) && !callOpen;
  const liveNow = state.mode === "live" && live.ready;
  let mode = "NO GATE";
  let note = "";
  if (g) {
    const events = Array.isArray(g.audit_events) ? g.audit_events : [];
    const turns = Number((g.live && g.live.turns) || 0)
      || events.filter((e) => ["voice.decision", "reviewer.verdict", "voice.why"].includes(e.kind)).length;
    const data = g.package_source && g.package_source.kind;
    const label = g.provider_label || h.provider_label || "fake-LLM";
    if (data === "fixture") {
      // Fictional data first, then what the voice is, so a replay never hides which voice ran.
      mode = "REPLAY";
      if (liveNow || (liveRan && !state.liveFailed)) note = "Gemini Live · fictional data";
      else if (state.liveFailed || liveBlocked()) note = "fictional · browser speech";
      else if (h.live_enabled && state.mode !== "live") note = "fictional · Gemini Live ready";
      else if (state.mode === "live") note = "fictional · Live connecting";
      else if (/fake/i.test(label)) note = "fictional · fake model";
      else note = "fictional · not Gemini";
    }
    else if (liveNow || (liveRan && !state.liveFailed)) { mode = "REAL RUN"; note = `Gemini Live · turn ${turns}`; }
    else if (state.liveFailed || liveBlocked()) { mode = "TEST RUN"; note = "browser speech, not Gemini"; }
    else if (h.live_enabled && state.mode !== "live") { mode = "NOT STARTED"; note = "Gemini Live ready"; }
    else if (state.mode === "live") { mode = "NOT STARTED"; note = "Gemini Live connecting"; }
    else if (/fake/i.test(label)) { mode = "TEST RUN"; note = "fake model, not Gemini"; }
    else { mode = "TEST RUN"; note = "browser speech, not Gemini"; }
    if (g.sandbox && g.sandbox.replay) note = "recorded sandbox run";
    if (note.length > 34) note = note.replace(/ · turn \d+$/, "");
  }
  if (el.runMode.textContent !== mode) el.runMode.textContent = mode;
  el.runMode.dataset.mode = mode.replace(" ", "-").toLowerCase();
  if (el.runNote.textContent !== note) el.runNote.textContent = note;
}

function readReviewerLabel(source) {
  if (!source) return;
  const r = source.reviewer && typeof source.reviewer === "object" ? source.reviewer : null;
  const label = (r && r.label) || source.reviewer_label
    || (source.review_record && source.review_record.reviewer && source.review_record.reviewer.label) || "";
  if (label) {
    state.reviewerLabel = String(label).replace(/\.$/, "");
    renderWho();
  }
}

/* ---------- wake lock: the screen stays on while a call is open ---------- */

async function holdWake() {
  if (state.wakeLock || !("wakeLock" in navigator)) return;
  try {
    state.wakeLock = await navigator.wakeLock.request("screen");
    state.wakeLock.addEventListener("release", () => { state.wakeLock = null; });
  } catch { state.wakeLock = null; }
}
function releaseWake() {
  const w = state.wakeLock;
  state.wakeLock = null;
  if (w) w.release().catch(() => {});
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") { interruptCall("page_hidden"); return; }
  if (document.visibilityState === "visible" && state.callStart && !state.callEnd && OPEN_PHASES.includes(state.phase)) holdWake();
  if (document.visibilityState === "visible" && state.interrupted) backFromInterruption();
});
window.addEventListener("pageshow", () => { if (state.interrupted) backFromInterruption(); });

/* ---------- interrupted calls ----------
   An incoming phone call (or anything else) takes the screen mid-call. The page is about to be suspended, so the
   call cannot go on. Mark it interrupted, not ended: mic and playback stop, the session is kept, and the person
   gets "Continue" when they come back. The server's silence rule is untouched: if they stay away, it holds. */

// A decision is open on this page: answered, not final, not bound, not a stop's "why" or a widen call.
function interruptible() {
  if (!state.sessionId || !state.callStart || state.interrupted || state.rolloutTalk || asking()) return false;
  // Not while ringing (nothing answered yet), during a readback (the go was heard) or while a reason is being
  // checked over HTTP (its answer settles the screen).
  if (!OPEN_PHASES.includes(state.phase) || state.phase === "paged" || state.phase === "readback") return false;
  const sess = state.session || {};
  if (sess.state && sess.state !== "awaiting_decision") return false;
  if (sess.alert_reason === "health_spike") return false;
  const st = (state.gate && state.gate.status) || "";
  return !st || ["awaiting", "held"].includes(st);
}

function interruptCall(source) {
  if (!interruptible()) return false;
  const sid = state.sessionId;
  state.interrupted = true;
  state.interruptedHeld = false;
  if (state.mode === "live") endLive("interrupted", { dropped: true });
  stopListening();
  cancelSpeech();
  setRemaining(null);
  state.endKind = "interrupted";
  setPhase("held", { resumable: true });
  flapFromGate();
  setGateLine(copy("interrupted"));
  // Audit only. keepalive lets it leave a page that is being suspended. A lost one changes nothing.
  try {
    fetch(`/api/v1/voice/${sid}/interrupted`, {
      method: "POST", keepalive: true, headers: { "content-type": "application/json", ...deviceHeaders() }, body: JSON.stringify({ source }),
    }).catch(() => {});
  } catch { /* ignore */ }
  return true;
}

// Back on the page: read the gate again. applySession shows whether silence held it meanwhile.
function backFromInterruption() {
  refreshGate();
}

// The server closed the interrupted session. Silence on a still-held gate can be continued; anything else is final.
function interruptedClosed(s) {
  if (s.can_continue && closeKind(s.prompt) === "silence") {
    if (!state.interruptedHeld) {
      state.interruptedHeld = true;
      setPhase("held", { resumable: true });
      flapFromGate();
      setGateLine(copy("interruptedHeld"));
    }
    return;
  }
  state.interrupted = false;
  state.interruptedHeld = false;
  const kind = closeKind(s.prompt);
  state.endKind = kind === "closed" ? "closed" : kind;
  setPhase("held", { resumable: false });
  flapFromGate();
  setGateLine(endLine());
}

// Continue: reopen the same session on the server first, then the voice. The gate's first line comes from the
// server, so it says the reviewer state ("Your reason was accepted. To approve, say: Go.") and any silence hold.
async function continueCall() {
  const sid = state.sessionId;
  setPhase("connecting");
  let r;
  try { r = await api(`/api/v1/voice/${sid}/resume`, { method: "POST" }); } catch { r = { ok: false, body: null }; }
  if (sid !== state.sessionId) return;
  const body = r.body || {};
  if (!r.ok || !body.ok) {
    state.interrupted = false;
    state.interruptedHeld = false;
    state.endKind = r.status === 409 ? "closed" : "error";
    setPhase("held", { resumable: false });
    flapFromGate();
    setGateLine(r.status === 409 ? `Can't continue: ${String(body.reason || "the call is over")}. Nothing shipped.` : shortWhy());
    if (r.status !== 409) toast("Gate unreachable. Nothing ships.", "red");
    refreshGate();
    return;
  }
  state.interrupted = false;
  state.interruptedHeld = false;
  state.endKind = "";
  state.liveFailed = false; // the drop was the interruption, not Live failing: try Live again
  state.silenceSent = false;
  state.reviewerPassed = body.reviewer === "pass";
  if (state.reviewerPassed) state.review = "passed";
  state.session = { ...(state.session || {}), state: "awaiting_decision", interrupted: false, can_continue: false };
  state.lastSessionState = "awaiting_decision";
  if (typeof body.silence_remaining_s === "number") setRemaining(body.silence_remaining_s);
  const say = String(body.say || "");
  if (liveWanted()) { setGateLine(say); startLive(); return; }
  speakThenListen(say);
  if (Recognition) unlockMic();
}

// Opened (or reloaded) on a call that was interrupted: show Continue, never ring.
function showInterrupted(sess) {
  state.interrupted = true;
  state.interruptedHeld = sess.state === "closed";
  state.endKind = "interrupted";
  state.ringAt = 0;
  if (!state.callStart) state.callStart = performance.now();
  setPhase("held", { resumable: true });
  flapFromGate();
  setGateLine(copy(state.interruptedHeld ? "interruptedHeld" : "interrupted"));
}

/* ---------- device marks (sent, never displayed) ---------- */

function mark(name) {
  if (!state.sessionId || state.marks.has(name)) return;
  state.marks.add(name);
  api(`/api/v1/voice/${state.sessionId}/device-mark`, {
    method: "POST",
    body: JSON.stringify({ mark: name, ns: nowNs() }),
  }).catch(() => {});
}

/* ---------- silence countdown ---------- */

function setRemaining(value) {
  if (typeof value === "number") {
    state.remaining = value;
    state.remainingAt = performance.now();
  } else {
    state.remaining = null;
  }
}

function silenceLeft() {
  if (state.remaining == null) return null;
  return Math.max(0, state.remaining - (performance.now() - state.remainingAt) / 1000);
}

function tickSilence() {
  tickReadback();
  renderFloor();
  const left = silenceLeft();
  const open = OPEN_PHASES.includes(state.phase);
  // The gate told the person to wait for the evidence check: that wait is not their silence. Keep the server's
  // countdown a full window out until the check lands, so they still have time to say go after "Check done".
  if (state.waitVerdict && state.gate && state.gate.verdict_pending && open) noteTyping("waiting");
  if (left == null || !open) return;
  // The server owns the clock while the evidence check runs or the person is typing: it pushes the countdown out.
  // Posting silence here would close the call under them, so wait for the next poll instead.
  if (left <= 0 && ((state.gate && state.gate.verdict_pending) || performance.now() - state.typedAt < TYPING_EVERY_MS + 500)) return;
  if (left <= 0 && !state.silenceSent && state.sessionId) {
    state.silenceSent = true;
    const why = asking();
    api(`/api/v1/voice/${state.sessionId}/silence`, { method: "POST" })
      .then((r) => onSilence(why || (r && r.body && r.body.effect === "reason-unspoken")))
      .catch(() => onSilence(why));
  }
}

// How the server closed a call, read from its session prompt.
function closeKind(prompt) {
  const p = String(prompt || "");
  if (/no reason was spoken/i.test(p)) return "unspoken";
  if (/hold timed out/i.test(p)) return "hold_expired";
  if (/no one answered/i.test(p)) return "unanswered";
  if (SILENCE_CLOSE.test(p)) return "silence";
  return "closed";
}

// The gate line on a closed call. The server's own prompt wins, so an open phone and a fresh load say the same.
// A desk stop with no reason uses the console's words instead.
function endLine() {
  const sess = state.session || {};
  const prompt = sess.state === "closed" ? String(sess.prompt || "") : "";
  if (state.endKind === "unspoken") {
    const paused = (state.gate && state.gate.status === "paused") || /pause stands/i.test(prompt);
    return copy(paused ? "silenceWhyPause" : "silenceWhy");
  }
  if (prompt && closeKind(prompt) !== "closed") return prompt;
  if (state.endKind === "silence") return copy("silence");
  return prompt || shortWhy();
}

// Silence holds the gate. The HELD screen stays a few seconds before the next waiting gate takes over.
function onSilence(why = asking()) {
  // Already shown (the poll saw the close before this page's own silence call returned): do not repaint it as
  // a different ending. Just re-read the gate.
  if (isFinal() && ["silence", "unspoken", "hold_expired", "unanswered"].includes(state.endKind)) { refreshGate(); return; }
  endLive("silence");
  stopListening();
  cancelSpeech();
  setRemaining(null);
  const sess = state.session || {};
  const kind = sess.state === "closed" ? closeKind(sess.prompt) : "closed";
  state.endKind = why ? "unspoken" : kind !== "closed" ? kind : "silence";
  state.holdUntil = performance.now() + SETTLE_HOLD_MS;
  setPhase("held");
  flapFromGate();
  setGateLine(endLine());
  buzz(30);
  refreshGate();
}

/* ---------- speech out (browser mode) ----------
   The browser's speechSynthesis. Live mode does not use it: Gemini's audio comes from the relay below. */

const VOICE_KEY = "shipgate.phone.voice";
const voiceOverride = (() => {
  const fromUrl = params.get("voice");
  try {
    if (fromUrl) localStorage.setItem(VOICE_KEY, fromUrl);
    return fromUrl || localStorage.getItem(VOICE_KEY) || "";
  } catch { return fromUrl || ""; }
})();

const norm = (l) => String(l || "").replace("_", "-").toLowerCase();

// Preference order. EN: Premium/Enhanced, then Google network voices (en-IN, en-GB, en-US),
// then any en-IN, then any English, then the browser default. Hinglish: Google Hindi, then any hi-IN.
function chooseVoice(voices, lang) {
  if (!voices.length) return null;
  if (voiceOverride) {
    const want = voiceOverride.toLowerCase();
    const hit = voices.find((v) => v.name.toLowerCase().includes(want));
    if (hit) return hit;
  }
  if (lang.startsWith("hi")) {
    return voices.find((v) => /google/i.test(v.name) && norm(v.lang) === "hi-in")
      || voices.find((v) => norm(v.lang) === "hi-in")
      || voices.find((v) => norm(v.lang).startsWith("hi"))
      || null;
  }
  const en = voices.filter((v) => norm(v.lang).startsWith("en"));
  return en.find((v) => /premium|enhanced/i.test(v.name))
    || ["en-in", "en-gb", "en-us"].map((l) => en.find((v) => /google/i.test(v.name) && norm(v.lang) === l)).find(Boolean)
    || en.find((v) => norm(v.lang) === "en-in")
    || en.find((v) => v.default)
    || null;
}

const voiceOut = (() => {
  const synth = "speechSynthesis" in window ? window.speechSynthesis : null;
  let voices = [];
  const picked = { en: null, hi: null };
  const load = () => {
    voices = synth ? synth.getVoices() : [];
    picked.en = chooseVoice(voices, "en-IN");
    picked.hi = chooseVoice(voices, "hi-IN");
    el.app.dataset.voiceEn = picked.en ? picked.en.name : "";
    el.app.dataset.voiceHi = picked.hi ? picked.hi.name : "";
  };
  if (synth) {
    load();
    if ("onvoiceschanged" in synth) synth.addEventListener("voiceschanged", load);
  }
  return {
    available: () => Boolean(synth),
    picked: () => ({ en: picked.en && picked.en.name, hi: picked.hi && picked.hi.name }),
    cancel() { if (synth) synth.cancel(); },
    // Calls onend exactly once, whether the browser fires end, error, or nothing at all.
    speak(text, lang, { onstart, onend, onboundary }) {
      if (!synth) { onend(); return; }
      if (!voices.length) load();
      let done = false;
      const finish = () => { if (done) return; done = true; clearInterval(watch); clearTimeout(guard); onend(); };
      synth.cancel();
      const u = new SpeechSynthesisUtterance(text);
      u.lang = lang;
      const v = lang.startsWith("hi") ? picked.hi : picked.en;
      if (v) { u.voice = v; u.lang = v.lang; }
      u.rate = 1.0;
      u.pitch = 1.0;
      u.onstart = () => onstart && onstart();
      if (onboundary) u.onboundary = onboundary;
      u.onend = finish;
      u.onerror = finish;
      synth.speak(u);
      // Android Chrome sometimes drops onend. Watch the speaking flag as a fallback.
      let started = false;
      const watch = setInterval(() => {
        if (synth.speaking) started = true;
        else if (started) finish();
      }, 300);
      const guard = setTimeout(() => { if (!synth.speaking) finish(); }, 4000);
    },
  };
})();

function cancelSpeech() {
  state.speakToken++;
  voiceOut.cancel();
  unmarkSpoken();
}

// Speak, then open a listening turn. Interrupting skips straight to listening.
// With listen: false the phase stays as it is (a final line).
function speakThenListen(raw, { listen = true, caption = raw, who = "gate" } = {}) {
  const text = shortenHashes(raw);
  // In Live mode Gemini is the only voice. Lines the phone authors are shown, never spoken by the browser.
  if (state.mode === "live") {
    if (live.ws) live.lockCaptions = true;
    setGateLine(caption, who);
    setPhase(state.phase);
    return;
  }
  setGateLine(caption, who);
  const shown = state.gateText;
  const token = ++state.speakToken;
  const after = () => {
    if (token !== state.speakToken) return;
    state.speakToken++;
    unmarkSpoken();
    if (listen) { promptSpoken(); startListening(); }
    else setPhase(state.phase);
  };
  if (!voiceOut.available() || !state.unlocked) { after(); return; }
  stopListening();
  if (listen) setPhase("speaking");
  // Karaoke only when the caption is exactly what is spoken, and only once the browser reports word boundaries.
  const karaoke = capFirst(text.trim()) === shown;
  try {
    voiceOut.speak(text, LANGS[state.lang].say, {
      onstart: () => mark("t1_alert_spoken_on_phone_ns"),
      onend: after,
      onboundary: karaoke ? (e) => {
        if (token !== state.speakToken) return;
        const i = e.charIndex || 0;
        const len = e.charLength || (text.slice(i).match(/^\S+/) || [""])[0].length;
        markSpoken(shown, i + len);
      } : null,
    });
  } catch {
    after();
  }
}

/* ---------- speech in ---------- */

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition || null;

function noMic(line) {
  state.turnOpen = false;
  toast(line, "amber");
  setPhase("nomic");
  el.typed.hidden = false; // no mic: the typed answer opens by itself
  renderKbd();
}

function startListening() {
  if (!state.sessionId) return;
  if (!Recognition) return noMic("This browser cannot listen. Use Chrome on Android.");
  if (state.micDenied) return noMic("Mic blocked. Allow it in site settings.");
  stopListening();
  state.turnOpen = true;
  state.listenAt = performance.now();
  state.heardAt = 0;
  state.heardMarks = [];
  state.restarts = 0;
  setPhase("listening");
  setYou("", "");
  openRecognition();
}

function openRecognition() {
  const rec = new Recognition();
  rec.lang = LANGS[state.lang].rec;
  rec.interimResults = true;
  rec.continuous = false;
  rec.maxAlternatives = 1;
  let finalText = "";
  rec.onspeechstart = () => mark("t2_owner_speech_starts_ns");
  rec.onresult = (event) => {
    let interim = "";
    let gotFinal = false;
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const r = event.results[i];
      if (r.isFinal) { finalText += r[0].transcript; gotFinal = true; }
      else interim += r[0].transcript;
    }
    if (state.phase === "readback") {
      // Digits for the readback, not a decision. Nothing here goes to the utterance route.
      setYou(finalText.trim(), interim.trim());
      onReadbackSpeech(`${finalText} ${interim}`, gotFinal);
      return;
    }
    setYou(finalText.trim(), interim.trim());
    const t = performance.now();
    if (!state.heardAt) state.heardAt = t;
    const words = `${finalText} ${interim}`.trim().split(/\s+/).filter(Boolean).length;
    if (state.heardMarks.length < 400) state.heardMarks.push([Math.round(t - state.heardAt), words]);
    if (finalText.trim() && state.turnOpen) {
      state.turnOpen = false;
      mark("t3_decision_recognised_ns");
      try { rec.stop(); } catch { /* already stopped */ }
      const timing = {
        source: "browser-speech",
        response_ms: state.listenAt ? Math.round(state.heardAt - state.listenAt) : null,
        speech_ms: Math.round(t - state.heardAt),
        marks: state.heardMarks,
      };
      handleUtterance(finalText.trim(), "", timing);
    }
  };
  rec.onerror = (event) => {
    const code = event.error || "";
    if (code === "not-allowed" || code === "service-not-allowed") {
      state.micDenied = true;
      noMic("Mic blocked. Allow it in site settings.");
    } else if (code === "network") {
      toast("Listening needs a network connection. Still held.", "amber");
    } else if (code === "language-not-supported") {
      toast("This language is not available here.", "amber");
    }
  };
  rec.onend = () => {
    if (state.rec === rec) { state.rec = null; state.recEndedAt = performance.now(); }
    const listening = state.phase === "listening" || (state.phase === "readback" && state.rb && !state.rb.busy);
    if (!state.turnOpen || !listening) { renderFloor(); return; }
    state.restarts++;
    // Give up after many empty restarts. The floor then says "Tap to talk", never a false "Listening".
    if (state.restarts > 40) { state.turnOpen = false; renderFloor(); return; }
    setTimeout(() => {
      const still = state.phase === "listening" || (state.phase === "readback" && state.rb && !state.rb.busy);
      if (state.turnOpen && still && !state.rec) openRecognition();
    }, 200);
  };
  state.rec = rec;
  try { rec.start(); } catch { /* start while running: onend restarts */ }
  renderFloor();
}

function stopListening() {
  state.turnOpen = false;
  const rec = state.rec;
  state.rec = null;
  if (rec) { try { rec.abort(); } catch { /* ignore */ } }
}

/* ---------- utterance and decisions ---------- */

function normalise(text) {
  let out = text;
  for (const [from, to] of DEVANAGARI) out = out.split(from).join(to);
  return out.replace(/\s+/g, " ").trim();
}

async function handleUtterance(heard, tag, timing = null) {
  if (!state.sessionId) return;
  state.lastTag = tag;
  // A typed answer answers the call too: the timer reads "on call" from here.
  if (!state.callStart && tag === "typed") state.callStart = performance.now();
  stopListening();
  setYou(heard, "", tag);
  const phaseBefore = state.phase;
  setPhase("checking");
  const text = normalise(heard);
  const body = { text, artefact_sha256: state.boundSha };
  if (timing) body.timing = timing;
  if (tag === "typed") body.channel = "typed"; // typed answers are labelled typed in the audit
  let res;
  try {
    res = await api(`/api/v1/voice/${state.sessionId}/utterance`, { method: "POST", body: JSON.stringify(body) });
  } catch {
    res = { ok: false, status: 0, body: null };
  }
  if (res.status === 401) {
    // Pairing is on and this gate is not a demo: the server refused the answer. The gate is still waiting.
    setPhase(phaseBefore === "checking" ? "paged" : phaseBefore);
    toast(`This ${installGate() ? "install" : "release"} needs the paired phone. Still held.`, "amber");
    return;
  }
  if (!res.ok || !res.body) {
    state.endKind = "error";
    setPhase("held");
    toast(res.status === 404 ? "This session is gone. Nothing ships." : "Gate unreachable. Nothing ships.", "red");
    return;
  }
  await onReply(res.body);
}

async function onReply(r) {
  readReviewerLabel(r);
  if (r.status && state.gate) state.gate.status = r.status;
  renderHeader();
  const intent = r.intent || "";

  if (intent === "reason" && r.reviewer) {
    const rv = r.reviewer;
    state.reasonSent = true;
    state.certBand = (rv.certainty && rv.certainty.band) || "";
    if (rv.verdict === "pass") {
      state.reviewerPassed = true;
      state.review = "passed";
      buzz(30);
      speakThenListen(copy("passed"));
      return;
    }
    if (rv.verdict === "escalate") {
      state.review = "escalated";
      state.endKind = "hold";
      setPhase("held");
      speakThenListen(rv.question || "Escalated to a second approver.", { listen: false, who: "reviewer" });
      toast("Escalated. Still held.", "amber");
      return;
    }
    state.review = "asks";
    buzz(30);
    speakThenListen(rv.question || "Say the concrete change again.", { who: "reviewer" });
    return;
  }

  if (intent === "why") {
    state.endKind = "saved";
    setPhase("closed");
    speakThenListen(copy("saved"), { listen: false });
    return;
  }

  if (intent === "barge") {
    state.endKind = "stop";
    setPhase("held");
    speakThenListen(copy("stopped"), { listen: false });
    mark("t4_ship_or_hold_ns");
    return;
  }

  if (intent === "go" && r.accepted && readbackOn()) {
    // Go bound. Before the release call, the approver says the last four of the build (extra proof only).
    startReadback();
    return;
  }

  if ((intent === "go" || intent === "widen") && r.accepted) {
    state.rolloutTalk = false;
    bound();
    await (intent === "go" ? shipOrWait() : callTool("widen"));
    return;
  }

  if (r.reason === "reviewer has not passed") {
    bareGoRefused();
    speakThenListen(copy("bareGoSay"));
    return;
  }

  if ((intent === "go" || intent === "allow_once" || intent === "widen") && !r.accepted && stillChecking(r.reason)) {
    verdictWait();
    return;
  }

  if ((intent === "go" || intent === "allow_once" || intent === "widen") && !r.accepted) {
    await refuse(String(r.reason || "refused"), r);
    return;
  }

  if (intent === "hold" && r.accepted) {
    if (state.rolloutTalk || r.status === "rolled_back") {
      state.rolloutTalk = false;
      state.endKind = "rolled_back";
      setPhase("held", { resumable: false });
      flapFromGate();
      speakThenListen("Rolled back.", { listen: false });
      mark("t4_ship_or_hold_ns");
      return;
    }
    state.endKind = "hold";
    setPhase("held", { resumable: !(r.status && r.status !== "held") });
    speakThenListen(copy("held"), { listen: false });
    mark("t4_ship_or_hold_ns");
    return;
  }

  if (r.reason === "session closed") {
    endLive("session closed");
    stopListening();
    await refreshGate();
    if (isFinal() && state.endKind !== "closed") return;
    const kind = closeKind(state.session && state.session.prompt);
    state.endKind = kind;
    setPhase(kind === "closed" ? "closed" : "held");
    flapFromGate();
    setGateLine(kind === "closed" ? "This session is closed." : endLine());
    return;
  }

  if (intent === "unknown" || !intent) {
    if (state.reviewerPassed) { state.goMiss = true; renderSayGo(); }
    speakThenListen(copy("notUnderstood"));
    return;
  }

  // Anything else: say what the gate said, keep the turn open.
  if (!r.accepted) toast("Not accepted. Still held.", "amber");
  speakThenListen(promptText() || copy("notUnderstood"));
}

// A go refused only because the evidence check has not landed. Not an outcome: the call stays open and the
// phone says "Check done. Say go now." once the gate's verdict_pending turns false (checkVerdictDone).
const stillChecking = (reason) => /still checking/i.test(String(reason || ""));
function verdictWait() {
  state.waitVerdict = true;
  if (state.gate) state.gate.verdict_pending = true;
  buzz(30);
  toast("Still checking. Nothing ships yet.", "amber");
  speakThenListen(copy("stillChecking"));
}

function checkVerdictDone() {
  if (!state.waitVerdict) return;
  const g = state.gate;
  if (!g || g.verdict_pending) return;
  state.waitVerdict = false;
  const open = g.session && g.session.state === "awaiting_decision" && ["awaiting", "held"].includes(g.status);
  if (!open || !state.reviewerPassed || !OPEN_PHASES.includes(state.phase) || state.phase === "readback") { renderSteps(); return; }
  buzz(30);
  toast(copy("checkDone"), "");
  speakThenListen(copy("checkDone"));
}

// Go accepted: the flap flips to BOUND and the receipt follows it.
function bound() {
  state.goMiss = false;
  stopListening();
  setPhase("bound");
  flapFromGate();
  buzz(40);
  const now = (state.gate && state.gate.recomputed_sha256) || "";
  showReceipt("bound", { said: state.boundSha, now });
  setGateLine(copy("bound"));
  setSub("");
}

async function refuse(reason, r = {}, status = 0) {
  stopListening();
  setPhase("refused");
  flapFromGate();
  buzz([60, 60, 140]);
  const changed = /hash|changed|digest|mismatch|match/i.test(reason);
  state.refusedNow = changed ? "The build changed after your yes." : `${capFirst(String(reason).replace(/\.$/, ""))}.`;
  renderSteps();
  const said = r.bound || state.boundSha;
  let now = r.recomputed || "";
  if (changed && !now) {
    await refreshGate();
    now = (state.gate && state.gate.recomputed_sha256) || "";
  }
  if (changed && now && now !== said) showReceipt("changed", { said, now, status });
  else showReceipt("refused", { reason: changed ? "The build is not the one you heard" : reason });
  setSub("");
  const line = changed ? copy("changed") : copy("refused");
  speakThenListen(line, { listen: false });
}

// A 429 (rate limit) or 503 (audit unavailable) changed nothing on the server, so the same call is safe to send
// again; a repeat ship after one that landed only re-checks the digest. Without this one 429 after a bound go left
// an install gate awaiting forever (13 Dec 2026). Still fails closed once the tries run out.
const TOOL_RETRY_MS = [1000, 2000, 4000, 8000, 15000];

async function callTool(path) {
  let res;
  state.toolBusy = true;
  for (let tryNo = 0; ; tryNo++) {
    try {
      res = await api(`/api/v1/gates/${state.gateId}/tools/${path}`, {
        method: "POST",
        headers: { "X-Shipgate-Voice-Session": state.sessionId },
      });
    } catch {
      res = { ok: false, status: 0, body: null };
    }
    if (![0, 429, 503].includes(res.status) || tryNo >= TOOL_RETRY_MS.length) break;
    await new Promise((resolve) => setTimeout(resolve, TOOL_RETRY_MS[tryNo]));
  }
  state.toolBusy = false;
  mark("t4_ship_or_hold_ns");
  const b = res.body || {};
  if (res.ok && b.accepted) {
    if (state.gate) state.gate.status = b.status || state.gate.status;
    setPhase("done");
    flapFromGate();
    const sha = b.artefact_sha256 || "";
    if (sha) showReceipt("bound", { said: state.boundSha, now: sha });
    const pct = b.rollout && typeof b.rollout.percent === "number" ? b.rollout.percent : null;
    // A widen moves an existing rollout; a ship starts one.
    const verb = path === "widen" ? "Widened to" : "Rollout started at";
    const line = path === "ship" && installGate() && b.status === "clear" ? "Allowed. The install can run."
      : pct != null ? `${verb} ${pct}%.` : (path === "widen" ? "Widened." : "Rollout started.");
    setSub(line);
    speakThenListen(line, { listen: false, caption: copy("bound") });
    return;
  }
  if (res.status === 0) return refuse("gate unreachable");
  const why = String(b.reason || `status ${res.status}`);
  if (path === "widen" && !/hash|digest|changed|mismatch/i.test(why)) {
    // A widen that waits (the fleet has not caught up, say) is not a refusal of the release: back to the
    // rollout screen, where the person can talk again.
    setPhase("done");
    flapFromGate();
    toast(`Not widened: ${why.replace(/\.$/, "")}.`, "amber");
    speakThenListen(`Not widened. ${why}`, { listen: false });
    return;
  }
  return refuse(why, b, res.status);
}

/* ---------- digest readback (flag: readback_enabled in /api/v1/health, SHIPGATE_READBACK=1 on the server) ----------
   After an accepted go: "Say the last four of the build: c0fe" (characters 5 to 8 of the digest, the end of the
   8-character build id shown everywhere). Four boxes fill as each expected character is heard.
   Extra proof for people only. A match ships nothing by itself: the release call still makes the server re-hash
   the bytes. Skip or 6 s of silence: it goes on, marked "not given". A wrong try clears the boxes once; a second
   wrong try holds (the server closes the session) and the release call is not made. Typed path: four boxes, then
   slide to confirm. Voice never uses the slider. */

const READBACK_QUIET_MS = 6000;

function readbackOn() {
  return Boolean(state.health && state.health.readback_enabled === true && digest4());
}

function digest4() {
  const d = String(state.boundSha || (state.gate && state.gate.artefact_sha256) || "").toLowerCase().replace(/^sha256:/, "");
  return /^[0-9a-f]{8}/.test(d) ? d.slice(4, 8) : "";
}

const SPOKEN_CHAR = {
  zero: "0", oh: "0", o: "0", nought: "0", null: "0", one: "1", won: "1", two: "2", three: "3", tree: "3",
  four: "4", five: "5", six: "6", seven: "7", eight: "8", ate: "8", nine: "9",
  a: "a", ay: "a", b: "b", bee: "b", c: "c", see: "c", sea: "c", d: "d", dee: "d", 
  e: "e", ee: "e", f: "f", ef: "f", eff: "f",
  // Hinglish digits
  shunya: "0", ek: "1", do: "2", teen: "3", char: "4", chaar: "4", paanch: "5", panch: "5", chhe: "6", chah: "6", che: "6",
  saat: "7", aath: "8", nau: "9",
  "शून्य": "0", "एक": "1", "दो": "2", "तीन": "3", "चार": "4", "पांच": "5", "पाँच": "5", "छह": "6", "छः": "6", "सात": "7", "आठ": "8", "नौ": "9",
  "सी": "c", "ई": "e", "एफ": "f", "डी": "d", "बी": "b", "ए": "a",
};
const DEV_DIGITS = "०१२३४५६७८९";

// Recognised speech to a list of hex characters. "c, zero, f, e", "see oh ef ee", "C0FE", "सी शून्य एफ ई".
function heardChars(text) {
  const out = [];
  const raw = String(text || "").toLowerCase().replace(/[०-९]/g, (d) => String(DEV_DIGITS.indexOf(d)));
  for (const token of raw.split(/[\s,.;:!?\-–—/]+/).filter(Boolean)) {
    if (token === "skip" || token === "chhodo") { out.push("skip"); continue; }
    if (SPOKEN_CHAR[token]) { out.push(SPOKEN_CHAR[token]); continue; }
    if (/^[0-9a-f]{1,8}$/.test(token)) { out.push(...token.split("")); continue; }
    // Anything else ("the", "build", "is") is filler, not a wrong character.
  }
  return out;
}

function startReadback(tag = state.lastTag) {
  const want = digest4();
  stopListening();
  cancelSpeech();
  if (state.mode === "live") {
    // Gemini does not know this step. Close Live; the phone listens with the browser recogniser, labelled as such.
    endLive("readback");
    state.mode = "browser";
    live.model = "";
    renderVoiceMode();
  }
  const typed = tag === "typed" || !Recognition || state.micDenied;
  state.rb = { want, got: 0, misses: 0, mode: typed ? "typed" : "spoken", prior: [], quietAt: 0, result: "", busy: false, unrecorded: false };
  setPhase("readback");
  flapFromGate();
  buzz(30);
  const show = copy("readbackShow").replace("{four}", want);
  if (typed) {
    setGateLine(show);
    openTypedReadback();
    return;
  }
  const say = copy("readbackSay").replace("{spelled}", spell(want));
  setGateLine(show);
  if (!voiceOut.available() || !state.unlocked) { listenReadback(); return; }
  const token = ++state.speakToken;
  try {
    voiceOut.speak(say, LANGS[state.lang].say, {
      onend: () => { if (token !== state.speakToken || state.phase !== "readback") return; state.speakToken++; listenReadback(); },
    });
  } catch { listenReadback(); }
}

function spell(four) {
  return four.split("").map((c) => (c === "0" ? (state.lang === "hi" ? "shunya" : "zero") : c)).join(", ");
}

function listenReadback() {
  const rb = state.rb;
  if (!rb || state.phase !== "readback" || rb.mode !== "spoken") return;
  rb.quietAt = performance.now();
  state.turnOpen = true;
  state.restarts = 0;
  setYou("", "");
  openRecognition();
  renderFloor();
}

function readbackLeft() {
  const rb = state.rb;
  if (!rb || !rb.quietAt) return null;
  return Math.max(0, (READBACK_QUIET_MS - (performance.now() - rb.quietAt)) / 1000);
}

function tickReadback() {
  const rb = state.rb;
  if (state.phase !== "readback" || !rb || rb.busy || rb.mode !== "spoken") return;
  const left = readbackLeft();
  if (left != null && left <= 0) finishReadback("not_given");
}

// One recogniser result during the readback. Interim results fill boxes; only a final result can count as wrong.
function onReadbackSpeech(text, isFinal) {
  const rb = state.rb;
  if (!rb || rb.busy) return;
  const chars = heardChars(text);
  if (chars.includes("skip")) { finishReadback("not_given"); return; }
  if (chars.length) rb.quietAt = performance.now();
  const all = [...rb.prior, ...chars];
  let m = 0;
  while (m < 4 && m < all.length && all[m] === rb.want[m]) m++;
  if (m !== rb.got) { rb.got = m; renderReadback(); if (m) buzz(10); }
  if (m === 4) { finishReadback("matched", all.slice(0, 4).join("")); return; }
  if (!isFinal) return;
  if (all.length > m) { readbackWrong(all.slice(0, 4).join("")); return; }
  rb.prior = all; // a pause between characters: keep what was heard
}

async function readbackWrong(heard) {
  const rb = state.rb;
  rb.misses++;
  rb.busy = true;
  stopListening();
  renderPrimary();
  renderReadback();
  const res = await postReadback(heard, rb.mode);
  if (state.rb !== rb || state.phase !== "readback") return;
  const held = res.ok ? Boolean(res.body && res.body.held) : rb.misses >= 2;
  if (held || rb.misses >= 2) {
    rb.result = "mismatch";
    state.endKind = "readback";
    setPhase("held");
    flapFromGate();
    buzz([60, 60, 140]);
    toast("Held. The readback did not match twice.", "red");
    speakThenListen(copy("readbackHeld"), { listen: false });
    refreshGate();
    return;
  }
  rb.busy = false;
  rb.got = 0;
  rb.prior = [];
  renderPrimary();
  renderReadback();
  toast("That is not this build. One more try.", "amber");
  buzz(30);
  if (rb.mode === "typed") { clearTypedBoxes(); setGateLine(copy("readbackAgain")); return; }
  setGateLine(copy("readbackAgain"));
  if (!voiceOut.available() || !state.unlocked) { listenReadback(); return; }
  const token = ++state.speakToken;
  voiceOut.speak(copy("readbackAgain"), LANGS[state.lang].say, {
    onend: () => { if (token !== state.speakToken || state.phase !== "readback") return; state.speakToken++; listenReadback(); },
  });
}

function postReadback(digits, mode) {
  return api(`/api/v1/voice/${state.sessionId}/readback`, {
    method: "POST",
    body: JSON.stringify({ digits, mode }),
  }).catch(() => ({ ok: false, status: 0, body: null }));
}

// Matched or skipped: record it, then the usual release call, which re-hashes the bytes on the server.
async function finishReadback(result, heard = "") {
  const rb = state.rb;
  if (!rb || rb.busy) return;
  rb.busy = true;
  stopListening();
  cancelSpeech();
  renderPrimary();
  renderReadback();
  const res = await postReadback(result === "matched" ? heard : "", rb.mode);
  if (state.rb !== rb || state.phase !== "readback") return;
  if (res.ok && res.body && result === "matched" && res.body.ok !== true) {
    // The server disagrees with what the phone heard. Its digest wins.
    rb.busy = false;
    rb.misses = Math.max(0, rb.misses);
    readbackWrong(heard);
    return;
  }
  if (res.ok && res.body && res.body.held) {
    rb.result = "mismatch";
    state.endKind = "readback";
    setPhase("held");
    flapFromGate();
    refreshGate();
    return;
  }
  rb.result = result;
  rb.unrecorded = !res.ok;
  if (result === "not_given") toast(copy("readbackSkip"));
  else setGateLine(copy("readbackMatched"));
  bound();
  await shipOrWait();
}

function renderReadback() {
  const rb = state.rb;
  const on = state.phase === "readback" && Boolean(rb);
  el.rb.hidden = !on;
  if (!on) return;
  const typed = rb.mode === "typed";
  el.rbBoxes.hidden = typed;
  el.rbTyped.hidden = !typed;
  if (!typed) {
    [...el.rbBoxes.querySelectorAll("i")].forEach((box, i) => {
      const filled = i < rb.got;
      const c = filled ? "f" : i === rb.got && !rb.busy ? "c" : "";
      if (box.className !== c) box.className = c;
      const t = filled ? rb.want[i] : "";
      if (box.textContent !== t) box.textContent = t;
    });
    el.rbBoxes.setAttribute("aria-label", `Last four of the build, ${rb.got} of 4 heard`);
  }
  renderCountdown();
}

function leaveReadback() {
  if (state.rb) state.rb.quietAt = 0;
  el.rb.hidden = true;
}

/* typed readback: four boxes, then slide to confirm (or Enter on Confirm) */

const rbInputs = () => [...el.rbTyped.querySelectorAll(".rbin")];

function openTypedReadback() {
  clearTypedBoxes();
  renderReadback();
  const first = rbInputs()[0];
  if (first && !HARNESS) first.focus();
}

function clearTypedBoxes() {
  rbInputs().forEach((i) => { i.value = ""; i.classList.remove("f"); });
  syncSlide();
}

function typedDigits() {
  return rbInputs().map((i) => i.value.toLowerCase()).join("");
}

function syncSlide() {
  const ready = /^[0-9a-f]{4}$/.test(typedDigits()) && state.rb && !state.rb.busy;
  el.slider.disabled = !ready;
  el.rbConfirm.disabled = !ready;
  if (!ready) el.slider.value = "0";
  el.slider.style.setProperty("--fill", `${el.slider.value}%`);
  el.slideText.textContent = ready ? "Slide to confirm this build" : "Type the four first";
}

rbInputs().forEach((input, i, all) => {
  input.addEventListener("input", () => {
    input.value = input.value.replace(/[^0-9a-fA-F]/g, "").slice(-1).toLowerCase();
    input.classList.toggle("f", Boolean(input.value));
    if (input.value && all[i + 1]) all[i + 1].focus();
    syncSlide();
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Backspace" && !input.value && all[i - 1]) all[i - 1].focus();
  });
});

function confirmTyped() {
  const rb = state.rb;
  if (!rb || rb.busy || state.phase !== "readback") return;
  const d = typedDigits();
  if (!/^[0-9a-f]{4}$/.test(d)) return;
  if (d === rb.want) { rb.got = 4; finishReadback("matched", d); }
  else readbackWrong(d);
}

el.slider.addEventListener("input", () => {
  el.slider.style.setProperty("--fill", `${el.slider.value}%`);
  if (Number(el.slider.value) >= 96) { el.slider.value = "100"; confirmTyped(); }
});
el.slider.addEventListener("change", () => {
  if (Number(el.slider.value) < 96) { el.slider.value = "0"; el.slider.style.setProperty("--fill", "0%"); }
});
el.rbTyped.addEventListener("submit", (e) => { e.preventDefault(); confirmTyped(); });
el.rbSkip.addEventListener("click", () => finishReadback("not_given"));

/* ---------- voice socket helpers ---------- */

function promptText() {
  const s = state.session || {};
  return shortenHashes(s.prompt_short || s.prompt || "");
}

function wsSend(message) {
  const ws = state.ws;
  if (!ws || ws.readyState !== WebSocket.OPEN) return false;
  try { ws.send(JSON.stringify(message)); return true; } catch { return false; }
}

// The prompt has been heard. This starts the server's silence countdown (once; repeats are no-ops there).
function promptSpoken() {
  if (!state.sessionId) return;
  mark("t1_alert_spoken_on_phone_ns");
  if (!state.acked && wsSend({ type: "alert_ack", session_id: state.sessionId, client_ts_ns: nowNs() })) state.acked = true;
  if (wsSend({ type: "prompt_spoken" })) return;
  api(`/api/v1/voice/${state.sessionId}/prompt-spoken`, { method: "POST" })
    .then((r) => { if (r.ok && r.body && typeof r.body.silence_remaining_s === "number") setRemaining(r.body.silence_remaining_s); })
    .catch(() => {});
}

// A tap that stops the phone talking. Recorded only; the session stays open.
function sendStopSpeaking() {
  if (!state.sessionId) return;
  if (wsSend({ type: "stop_speaking", client_ts_ns: nowNs() })) return;
  api(`/api/v1/voice/${state.sessionId}/stop-speaking`, { method: "POST" }).catch(() => {});
}

/* ---------- waveform: 52 bars under the captions, fed by the real audio level (Live only) ----------
   Spoken part left to right, the part not yet spoken is faint dots. Browser speech gives no level: a still meter.
   Reduced motion: one still level meter (the first n bars lit), no history. */

const WAVE_BARS = 52;
const wave = { levels: [], key: "", bars: [] };
(() => {
  for (let i = 0; i < WAVE_BARS; i++) wave.bars.push(document.createElement("i"));
  el.wave.replaceChildren(...wave.bars);
})();

function feedLevel(level) {
  const v = Math.max(0, Math.min(1, level || 0));
  el.orb.style.setProperty("--level", v.toFixed(2));
  if (el.wave.dataset.kind !== "level") return;
  // A new speaker or a new step starts a fresh line.
  const key = `${state.phase}:${state.floor}:${state.turnNo}`;
  if (key !== wave.key) { wave.key = key; wave.levels = []; }
  if (reduceMotion.matches) {
    const lit = Math.round(v * WAVE_BARS);
    wave.bars.forEach((b, i) => { b.className = i < lit ? "" : "q"; b.style.height = i < lit ? "55%" : ""; });
    return;
  }
  wave.levels.push(v);
  if (wave.levels.length > WAVE_BARS) wave.levels.shift();
  wave.bars.forEach((b, i) => {
    const l = wave.levels[i];
    if (l == null) { if (b.className !== "q") { b.className = "q"; b.style.height = ""; } return; }
    b.className = "";
    b.style.height = `${Math.round(12 + l * 88)}%`;
  });
}

/* ---------- Gemini Live (server relay) ----------
   Mic: getUserMedia with echo cancellation, noise suppression and gain control, then an AudioWorklet
   that low-passes, resamples to 16 kHz and sends PCM16 little-endian mono frames of 40 ms.
   Out: PCM16 mono 24 kHz from the relay, scheduled on the same AudioContext with a small jitter lead.
   The model only speaks for the gate. Decisions are tool calls the server runs through the engine. */

const LIVE_IN_RATE = 16000;
const LIVE_FRAME = 640; // 40 ms at 16 kHz
const JITTER_S = 0.08;
const READY_TIMEOUT_MS = 10000;
const TURN_GAP_MS = 450;

const WORKLET = `
class ShipgateMic extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / ${LIVE_IN_RATE};
    this.pos = 0;
    this.last = 0;
    const a = 1 - Math.exp(-2 * Math.PI * 7000 / sampleRate);
    this.a = Math.min(1, a);
    this.y1 = 0; this.y2 = 0;
    this.frame = new Int16Array(${LIVE_FRAME});
    this.n = 0; this.sq = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch || !ch.length) return true;
    const len = ch.length;
    const buf = new Float32Array(len);
    for (let i = 0; i < len; i++) {
      this.y1 += this.a * (ch[i] - this.y1);
      this.y2 += this.a * (this.y1 - this.y2);
      buf[i] = this.ratio > 1.01 ? this.y2 : ch[i];
    }
    let pos = this.pos;
    while (pos < len - 1) {
      const i0 = Math.floor(pos);
      const f = pos - i0;
      const s0 = i0 < 0 ? this.last : buf[i0];
      const s = s0 + (buf[i0 + 1] - s0) * f;
      const c = Math.max(-1, Math.min(1, s));
      this.frame[this.n++] = c < 0 ? c * 0x8000 : c * 0x7fff;
      this.sq += c * c;
      if (this.n === ${LIVE_FRAME}) {
        const out = this.frame.slice(0);
        this.port.postMessage({ pcm: out.buffer, level: Math.sqrt(this.sq / ${LIVE_FRAME}) }, [out.buffer]);
        this.n = 0; this.sq = 0;
      }
      pos += this.ratio;
    }
    this.pos = pos - len;
    this.last = buf[len - 1];
    return true;
  }
}
registerProcessor("shipgate-mic", ShipgateMic);
`;

const live = {
  ws: null, ctx: null, stream: null, node: null, srcNode: null, outGain: null, analyser: null,
  ready: false, model: "", outRate: 24000,
  sources: new Set(), playHead: 0, lastAudioAt: 0, gateSpoke: false, firstTurnDone: false,
  muteGate: false, lockCaptions: false, endAfterTurn: false, endTimer: 0, readyTimer: 0,
  inLevel: 0, outLevel: 0, lastWho: "", gateText: "", youFinal: "", youInterim: "",
};

// Pairing is on and this page has no token: the server refuses /ws/live and /ws/voice, so this page never opens
// them. A demo gate is answered over HTTP (browser speech or typing); any other gate asks for pairing.
function unpairedHere() {
  return Boolean(state.health && state.health.device_auth && !deviceToken);
}

// Owner decision 6 Dec 2026 (night): a built-in demo gate takes Gemini Live from an unpaired page too (the server
// lets /ws/live through for a demo gate only, audited as voice.unpaired_demo). /ws/voice stays paired-only.
function liveBlocked() {
  return unpairedHere() && !(state.gate && state.gate.demo);
}

function liveWanted() {
  const h = state.health;
  return Boolean(h && h.live_enabled && !liveBlocked() && !state.liveFailed && state.sessionId && window.AudioContext && window.AudioWorkletNode && navigator.mediaDevices);
}

function renderVoiceMode() {
  syncLang();
  renderRunbar();
  renderWho();
}

async function startLive() {
  const sid = state.sessionId;
  state.mode = "live";
  live.model = "";
  renderVoiceMode();
  setPhase("connecting");
  let ctx;
  try {
    ctx = new AudioContext({ latencyHint: "interactive" });
    live.ctx = ctx;
    ctx.resume().catch(() => {});
  } catch {
    return fallbackToBrowser("Gemini Live failed. Browser voice now.");
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch (err) {
    if (err && (err.name === "NotAllowedError" || err.name === "SecurityError")) state.micDenied = true;
    return fallbackToBrowser(state.micDenied ? "Mic blocked. Allow it in site settings." : "No microphone. Still held.");
  }
  if (sid !== state.sessionId || live.ctx !== ctx) { stream.getTracks().forEach((t) => t.stop()); return; }
  live.stream = stream;
  try {
    const url = URL.createObjectURL(new Blob([WORKLET], { type: "text/javascript" }));
    await ctx.audioWorklet.addModule(url);
    URL.revokeObjectURL(url);
    live.srcNode = ctx.createMediaStreamSource(stream);
    live.node = new AudioWorkletNode(ctx, "shipgate-mic", { numberOfInputs: 1, numberOfOutputs: 0, channelCount: 1 });
    live.node.port.onmessage = (e) => onMicFrame(e.data);
    live.srcNode.connect(live.node);
    live.outGain = ctx.createGain();
    live.analyser = ctx.createAnalyser();
    live.analyser.fftSize = 512;
    live.outGain.connect(live.analyser);
    live.analyser.connect(ctx.destination);
  } catch {
    return fallbackToBrowser("Gemini Live failed. Browser voice now.");
  }
  if (sid !== state.sessionId) return endLive("moved");
  openLiveSocket(sid);
}

function openLiveSocket(sid) {
  let ws;
  try { ws = openWs(`${wsBase()}/ws/live/${sid}`); } catch {
    return fallbackToBrowser("Gemini Live unreachable. Still held.");
  }
  ws.binaryType = "arraybuffer";
  live.ws = ws;
  live.ready = false;
  live.readyTimer = setTimeout(() => {
    if (live.ws === ws && !live.ready) fallbackToBrowser("Gemini Live did not answer. Still held.");
  }, READY_TIMEOUT_MS);
  ws.onmessage = (event) => {
    if (live.ws !== ws) return;
    if (event.data instanceof ArrayBuffer) { onLiveAudio(event.data); return; }
    let m;
    try { m = JSON.parse(String(event.data)); } catch { return; }
    onLiveMessage(m);
  };
  ws.onclose = () => {
    if (live.ws !== ws) return;
    live.ws = null;
    // Dropped under an open decision (the page was suspended, the network went): an interrupted call, not a
    // reason to give up on Live. Continue reopens it on the same session.
    if (interruptible()) { interruptCall("live_disconnect"); return; }
    if (OPEN_PHASES.includes(state.phase)) fallbackToBrowser("Gemini Live dropped. Still held.");
    else teardownAudio();
  };
}

// Voice check capture: the person's current answer, from the Live mic frames already flowing (no second mic).
// A new answer starts at the first voiced frame after the gate spoke; frames while the gate plays are skipped.
const vcap = { frames: [], fresh: true };
const VC_FRAME_MS = (LIVE_FRAME / LIVE_IN_RATE) * 1000;

function vcFeed(buf) {
  if (live.sources.size > 0) { vcap.fresh = true; return; }
  const pcm = new Int16Array(buf);
  const db = frameDb(pcm);
  const voiced = db > VC_VOICED_DB;
  if (voiced && vcap.fresh) { vcap.frames = []; vcap.fresh = false; }
  if ((!vcap.frames.length && !voiced) || vcap.frames.length >= 3000) return;
  vcap.frames.push({ t: vcap.frames.length * VC_FRAME_MS, db, hz: voiced ? framePitch(pcm) : null });
}

// Sent when the relay starts submit_reason: numbers only, or null when nothing was measured.
function sendDelivery(turn = 0) {
  const delivery = vcap.frames.length ? measureDelivery(vcap.frames, VC_FRAME_MS) : null;
  vcap.frames = [];
  vcap.fresh = true;
  if (live.ws && live.ws.readyState === WebSocket.OPEN) {
    try { live.ws.send(JSON.stringify({ type: "delivery", turn, delivery })); } catch { /* close handler falls back */ }
  }
}

function onMicFrame(data) {
  if (!data) return;
  live.inLevel = Math.min(1, (data.level || 0) * 5);
  if (data.pcm) { try { vcFeed(data.pcm); } catch { /* the check says not measured */ } }
  const ws = live.ws;
  if (ws && live.ready && ws.readyState === WebSocket.OPEN && data.pcm) {
    try { ws.send(data.pcm); } catch { /* close handler falls back */ }
  }
}

function onLiveMessage(m) {
  switch (m.type) {
    case "ready":
      clearTimeout(live.readyTimer);
      live.ready = true;
      live.model = String(m.model || "unknown model");
      live.outRate = Number(m.out_rate) || 24000;
      vcap.frames = []; vcap.fresh = true;
      if (live.ws && live.ws.readyState === WebSocket.OPEN) { try { live.ws.send(JSON.stringify({ type: "delivery", delivery: null })); } catch { /* falls back */ } } // this phone measures delivery
      renderVoiceMode();
      setPhase("listening");
      break;
    case "transcript":
      onLiveTranscript(m);
      break;
    case "interrupted":
      flushPlayback();
      finishGateLine();
      buzz(20);
      break;
    case "tool_started":
      // The reviewer is working (about 2 s). Say so now instead of leaving the line silent.
      if (m.name === "submit_reason") { sendDelivery(Number(m.turn) || 0); toast("Checking your reason with the reviewer…"); state.tx.checking = true; renderTx(); }
      break;
    case "tool":
      onLiveTool(m);
      break;
    case "relay_off":
      fallbackToBrowser("Gemini Live is off. Still held.");
      break;
    case "error":
      if (m.code === "cap") fallbackToBrowser("Voice cap reached. Type instead.", true);
      else if (m.code === "unpaired") { fallbackToBrowser("Browser voice here. Still held."); syncPairing(); }
      else fallbackToBrowser("Gemini Live failed. Browser voice now.");
      break;
    case "closed":
      if (m.reason === "end") break;
      if (state.rolloutTalk) { endRolloutTalk(); toast("Call ended. Rollout unchanged."); break; }
      if (OPEN_PHASES.includes(state.phase)) {
        if (m.reason === "time cap") fallbackToBrowser("Voice cap reached. Type instead.", true);
        else fallbackToBrowser("Gemini Live closed. Still held.");
      } else endLive("closed");
      break;
    default:
      break;
  }
}

function onLiveAudio(buf) {
  if (!live.ctx || live.muteGate || buf.byteLength < 2) return;
  const pcm = new Int16Array(buf, 0, buf.byteLength >> 1);
  const ctx = live.ctx;
  const ab = ctx.createBuffer(1, pcm.length, live.outRate);
  const d = ab.getChannelData(0);
  for (let i = 0; i < pcm.length; i++) d[i] = pcm[i] / 32768;
  const src = ctx.createBufferSource();
  src.buffer = ab;
  src.connect(live.outGain);
  const now = ctx.currentTime;
  if (live.playHead < now + 0.01) live.playHead = now + JITTER_S;
  src.start(live.playHead);
  live.playHead += ab.duration;
  live.sources.add(src);
  src.onended = () => live.sources.delete(src);
  live.lastAudioAt = performance.now();
  if (!live.gateSpoke) {
    live.gateSpoke = true;
    finishYouLine();
    mark("t1_alert_spoken_on_phone_ns");
  }
  if (state.phase === "listening") setPhase("speaking");
}

function flushPlayback() {
  for (const src of live.sources) { try { src.stop(); } catch { /* already stopped */ } }
  live.sources.clear();
  live.playHead = 0;
  live.outLevel = 0;
}

// Called every 50 ms: notices when the gate's audio has drained, and feeds the voice meter.
function liveTick() {
  if (!live.ctx) return;
  const playing = live.sources.size > 0;
  if (playing && live.analyser) {
    const buf = new Float32Array(live.analyser.fftSize);
    live.analyser.getFloatTimeDomainData(buf);
    let sq = 0;
    for (let i = 0; i < buf.length; i++) sq += buf[i] * buf[i];
    live.outLevel = Math.min(1, Math.sqrt(sq / buf.length) * 5);
  } else live.outLevel = 0;
  if (live.gateSpoke && !playing && performance.now() - live.lastAudioAt > TURN_GAP_MS) onGateTurnEnd();
  if (!["speaking", "listening", "readback"].includes(state.phase)) return;
  const level = state.phase === "speaking" ? live.outLevel : live.inLevel;
  feedLevel(level);
}

function onGateTurnEnd() {
  live.gateSpoke = false;
  finishGateLine();
  if (!live.firstTurnDone) {
    live.firstTurnDone = true;
    promptSpoken();
  }
  if (live.endAfterTurn) { endLive("done"); return; }
  if (state.phase === "speaking") setPhase("listening");
}

function onLiveTranscript(m) {
  const text = String(m.text || "");
  if (m.who === "gate") {
    if (live.lockCaptions || live.muteGate) return;
    if (live.lastWho !== "gate") { live.gateText = ""; finishYouLine(); }
    live.lastWho = "gate";
    live.gateText += text;
    setGateLine(live.gateText.replace(/\s+/g, " ").trim());
    if (m.final) finishGateLine();
    return;
  }
  if (m.who === "you") {
    if (live.muteGate) live.muteGate = false; // the person spoke after a tap: the gate may answer again
    if (live.lastWho !== "you") { live.youFinal = ""; live.youInterim = ""; mark("t2_owner_speech_starts_ns"); }
    live.lastWho = "you";
    live.youInterim += text;
    if (m.final) finishYouLine();
    else setYou(clean(live.youFinal), clean(live.youInterim));
  }
}

const clean = (t) => t.replace(/\s+/g, " ").trim();

function finishYouLine() {
  if (!live.youInterim && !live.youFinal) return;
  live.youFinal = clean(`${live.youFinal} ${live.youInterim}`);
  live.youInterim = "";
  setYou(live.youFinal, "", state.youTag);
}

function finishGateLine() {
  if (live.lastWho === "gate") live.lastWho = "gate-done";
}

// In Live mode the relay's tool message says only that a reason was sent. The verdict is on the gate:
// read it back (the server records it before the tool message goes out) and drive the step strip from it.
function applyReviewerVerdict(verdict) {
  const v = String(verdict || "");
  if (!v) return;
  if (v === "pass") {
    if (!state.reviewerPassed) buzz(30);
    state.reviewerPassed = true;
    state.review = "passed";
  } else if (v === "escalate") {
    state.review = "escalated";
  } else if (state.review !== "asks") {
    state.review = "asks";
    buzz(30);
  }
  renderSteps();
}

async function readLiveVerdict() {
  await refreshGate();
  const rv = state.gate && state.gate.reviewer;
  if (rv && rv.verdict) applyReviewerVerdict(rv.verdict);
  else setTimeout(async () => {
    await refreshGate();
    const again = state.gate && state.gate.reviewer;
    if (again && again.verdict) applyReviewerVerdict(again.verdict);
  }, 1200);
}

function onLiveTool(m) {
  const name = String(m.name || "");
  if (name === "submit_reason") { state.tx.checking = false; renderTx(); }
  syncRecord(true);
  if (name === "get_hold_reasons" && m.accepted) return;
  if (!m.accepted) {
    const reason = String(m.reason || "refused").replace(/\.\s.*$/, "").replace(/\.$/, "");
    if (name === "say_go") mark("t3_decision_recognised_ns");
    if (name === "say_go" && !state.reviewerPassed && (m.code === "reviewer_not_passed" || /review|reason|why/i.test(reason))) {
      bareGoRefused();
      return;
    }
    if (stillChecking(reason)) {
      state.waitVerdict = true;
      if (state.gate) state.gate.verdict_pending = true;
      toast(copy("stillChecking"), "amber");
      renderSteps();
      return;
    }
    if (state.rolloutTalk) { toast(`Not widened: ${reason}.`, "amber"); refreshGate(); return; }
    if (name === "say_go" && state.reviewerPassed) { state.goMiss = true; renderSayGo(); toast("Didn't catch that. Still held.", "amber"); return; }
    toast(`Refused: ${reason}. Still held.`, "red");
    return;
  }
  if (name === "submit_reason") {
    state.reasonSent = true;
    toast("Reason sent to reviewer.");
    renderSteps();
    if (m.verdict) applyReviewerVerdict(m.verdict);
    else readLiveVerdict();
    return;
  }
  if (name === "widen") {
    // The server widened after its own checks (live rollout, every target on the approved build, re-hash).
    toast("Widened to the next ring.");
    refreshGate();
    return;
  }
  mark("t3_decision_recognised_ns");
  if (name === "say_go") {
    // The model cannot ship. The phone asks the ship tool, which re-hashes the bytes, exactly as in browser mode.
    // A CI release waits for its pipeline instead (shipOrWait).
    if (!state.reviewerPassed) { state.reviewerPassed = true; state.review = "passed"; }
    if (readbackOn()) { startReadback("live"); return; }
    bound();
    endLiveAfterTurn();
    shipOrWait();
    return;
  }
  const rolled = state.rolloutTalk || name === "rollback";
  state.rolloutTalk = false;
  state.endKind = name === "stop" ? "stop" : rolled ? "rolled_back" : "hold";
  setPhase("held", { resumable: !rolled && name !== "stop" });
  setGateLine(rolled ? "Rolled back." : copy(name === "stop" ? "stopped" : "held"));
  mark("t4_ship_or_hold_ns");
  endLiveAfterTurn();
  refreshGate();
}

// Let the gate finish its sentence, then close. Captions stop following the model now.
function endLiveAfterTurn() {
  live.endAfterTurn = true;
  live.lockCaptions = true;
  clearTimeout(live.endTimer);
  live.endTimer = setTimeout(() => endLive("done"), 8000);
}

function liveInterrupt() {
  flushPlayback();
  live.muteGate = true; // drop the rest of this answer until the person speaks
  live.gateSpoke = false;
  finishGateLine();
  if (!live.firstTurnDone) { live.firstTurnDone = true; promptSpoken(); }
  setPhase("listening");
}

function liveSendText(text) {
  if (!live.ws || live.ws.readyState !== WebSocket.OPEN) return;
  live.lastWho = "you";
  live.muteGate = false;
  live.youFinal = text;
  live.youInterim = "";
  vcap.frames = [];
  vcap.fresh = true;
  setYou(text, "", "typed");
  try { live.ws.send(JSON.stringify({ type: "text", text })); } catch { /* close handler falls back */ }
}

// The Hold button never depends on the model: it goes straight to the gate.
async function liveHold() {
  flushPlayback();
  endLive("hold");
  setYou("Hold", "", "tapped");
  setPhase("checking");
  let res;
  try {
    res = await api(`/api/v1/voice/${state.sessionId}/utterance`, { method: "POST", body: JSON.stringify({ text: "hold", artefact_sha256: state.boundSha }) });
  } catch { res = { ok: false }; }
  state.endKind = res.ok ? "hold" : "error";
  setPhase("held", { resumable: res.ok });
  if (res.ok) setGateLine(copy("held"));
  else toast("Gate unreachable. Nothing ships.", "red");
  mark("t4_ship_or_hold_ns");
  refreshGate();
}

function teardownAudio() {
  flushPlayback();
  clearTimeout(live.readyTimer);
  clearTimeout(live.endTimer);
  if (live.stream) live.stream.getTracks().forEach((t) => t.stop());
  try { live.srcNode && live.srcNode.disconnect(); } catch { /* ignore */ }
  try { live.node && (live.node.port.onmessage = null, live.node.disconnect()); } catch { /* ignore */ }
  if (live.ctx) live.ctx.close().catch(() => {});
  Object.assign(live, {
    ctx: null, stream: null, node: null, srcNode: null, outGain: null, analyser: null,
    gateSpoke: false, muteGate: false, endAfterTurn: false, inLevel: 0, outLevel: 0,
  });
  el.orb.style.removeProperty("--level");
}

// Close the Live session. The honesty line still says Gemini Live ran: that conversation was Gemini.
// opts.dropped: close without "end", so the server records an interruption, not a finished call.
function endLive(why = "end", { dropped = false } = {}) {
  const ws = live.ws;
  live.ws = null;
  live.ready = false;
  if (ws) {
    try { if (!dropped && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "end" })); } catch { /* ignore */ }
    try { ws.close(1000, String(why).slice(0, 60)); } catch { /* ignore */ }
  }
  teardownAudio();
  Object.assign(live, { firstTurnDone: false, lockCaptions: false, lastWho: "", gateText: "", youFinal: "", youInterim: "" });
}

// The relay is off or broke. One snackbar, browser speech from here on, and the gate stays held.
function fallbackToBrowser(line, openTyped = false) {
  endLive("fallback");
  state.liveFailed = true;
  state.mode = "browser";
  live.model = "";
  renderVoiceMode();
  toast(line, "amber");
  if (openTyped) { el.typed.hidden = false; renderKbd(); }
  buzz(30);
  if (state.rolloutTalk && OPEN_PHASES.includes(state.phase)) {
    // Browser voice keeps the widen call going. The rollout is unchanged.
    speakThenListen(`${rolloutNow()} Say widen, or roll back.`);
    if (Recognition) unlockMic();
    return;
  }
  if (!OPEN_PHASES.includes(state.phase) || !state.sessionId) return;
  const sess = state.session || {};
  const say = state.reviewerPassed ? copy("passed") : (promptText() || state.gateText);
  if (sess.state === "closed") return;
  speakThenListen(say, { caption: state.reviewerPassed ? say : (plainLine() || say) });
  if (Recognition) unlockMic();
}

// A new alert or a stop route arrives over the voice socket. The model does not know about it,
// so the phone closes Live and speaks with the browser, labelled as such.
function leaveLiveForBrowser() {
  if (state.mode !== "live") return;
  endLive("new prompt");
  state.mode = "browser";
  live.model = "";
  renderVoiceMode();
}

/* ---------- websocket ---------- */

function openSocket() {
  closeSocket();
  if (!state.sessionId || unpairedHere()) return;
  const sid = state.sessionId;
  let ws;
  try { ws = openWs(`${wsBase()}/ws/voice/${sid}`); } catch { return; }
  state.ws = ws;
  ws.onopen = () => { state.wsTries = 0; };
  ws.onmessage = (event) => {
    let m;
    try { m = JSON.parse(String(event.data)); } catch { return; }
    if (sid !== state.sessionId) return;
    switch (m.type) {
      case "session":
        if (m.session) applySession(m.session);
        break;
      case "clock_ping":
        ws.send(JSON.stringify({ type: "clock_pong", seq: m.seq, client_ts_ns: nowNs(), server_ns: m.server_ns }));
        break;
      case "prompt_spoken":
        if (typeof m.silence_remaining_s === "number") setRemaining(m.silence_remaining_s);
        break;
      case "alert":
        onAlert(m);
        break;
      case "ask_why":
        onAskWhy(m);
        break;
      case "reviewer":
        readReviewerLabel(m);
        if (m.verdict && state.mode === "live") applyReviewerVerdict(m.verdict);
        break;
      case "gate":
        if (m.gate) { state.gate = m.gate; readReviewerLabel(m.gate); renderHeader(); }
        break;
      case "sandbox":
        // Short status from the sandbox stream. The full gate follows on the next poll.
        if (state.gate) {
          state.gate.sandbox = { ...(state.gate.sandbox || {}), state: m.state, headline: m.state === "running" ? "" : m.text };
          setGateLine(m.state === "running" ? "Sandbox running…" : plainLine());
          renderHeader();
        }
        break;
      default:
        break;
    }
  };
  ws.onclose = () => {
    if (state.ws !== ws) return;
    state.ws = null;
    if (state.sessionId === sid && state.wsTries < 5 && !["closed", "done"].includes(state.phase)) {
      state.wsTries++;
      setTimeout(() => { if (state.sessionId === sid && !state.ws) openSocket(); }, 1500 * state.wsTries);
    }
  };
}

function closeSocket() {
  const ws = state.ws;
  state.ws = null;
  if (ws) { try { ws.close(); } catch { /* ignore */ } }
}

const SILENCE_CLOSE = /silence|no reason was spoken/i;

function applySession(s) {
  const prev = state.lastSessionState;
  const wasAlert = alertLive(state.gate, state.session || {});
  state.session = { ...(state.session || {}), ...s };
  state.lastSessionState = s.state || "";
  if (typeof s.silence_remaining_s === "number") setRemaining(s.silence_remaining_s);
  else if (s.silence_remaining_s === null) setRemaining(null);
  readReviewerLabel(s);
  renderHeader();
  // The poll saw a new alert on this gate. Ring as the socket would: after a go the socket may be gone
  // (Cloud Build canary, 12 Dec 2026: RELEASED screen, no ring, silence rolled back unheard).
  if (!wasAlert && alertLive(state.gate, state.session)) {
    if (!state.ws) openSocket();
    onAlert({ ...state.session, reason: state.session.alert_reason });
    return;
  }
  if (s.state === "closed" && state.phase === "readback" && state.rb) {
    // The server closed the session during the readback: the second wrong readback. Nothing ships.
    stopListening();
    cancelSpeech();
    state.rb.result = "mismatch";
    state.endKind = "readback";
    setPhase("held");
    flapFromGate();
    buzz([60, 60, 140]);
    toast("Held. The readback did not match twice.", "red");
    speakThenListen(copy("readbackHeld"), { listen: false });
    return;
  }
  if (s.state === "closed" && state.resumable && state.interrupted) {
    interruptedClosed(s);
    return;
  }
  if (s.state === "closed" && state.resumable) {
    // On hold, and the server closed the call (the ring timeout). The hold is over: show how it ended, no Continue.
    endLive("session closed");
    stopListening();
    cancelSpeech();
    const kind = closeKind(s.prompt);
    state.endKind = kind === "closed" ? "hold_expired" : kind;
    setPhase("held", { resumable: false });
    flapFromGate();
    setGateLine(endLine());
    buzz(30);
    return;
  }
  if (s.state === "closed" && isFinal() && ["silence", "unspoken", "hold_expired", "unanswered"].includes(state.endKind)) {
    // The final screen went up before the server's prompt arrived: settle on the server's words.
    const kind = closeKind(s.prompt);
    if (kind !== "closed" && kind !== state.endKind && !(state.endKind === "unspoken")) { state.endKind = kind; setPhase(state.phase); }
    setGateLine(endLine());
    return;
  }
  if (s.state === "closed" && prev && prev !== "closed" && OPEN_PHASES.includes(state.phase)) {
    // The server's own countdown ran out: show it as a silence hold, not a bare close.
    if (closeKind(s.prompt) !== "closed") {
      onSilence(/no reason was spoken/i.test(String(s.prompt || "")));
      return;
    }
    endLive("session closed");
    stopListening();
    cancelSpeech();
    state.endKind = "closed";
    setPhase("closed");
    setGateLine(s.prompt || "This session is closed.");
  }
}

function onAlert(m) {
  setSub("");
  leaveLiveForBrowser();
  const prompt = m.prompt_short || m.prompt || "Rollout errors jumped. Stay quiet to roll back. Do not widen.";
  if (typeof m.silence_remaining_s === "number") setRemaining(m.silence_remaining_s);
  state.silenceSent = false;
  state.session = { ...(state.session || {}), state: "awaiting_decision", alert_reason: m.reason || "health_spike", prompt };
  renderHeader();
  setYou("", "");
  hideReceipt();
  buzz([80, 120, 80]);
  // The alert is spoken by Gemini Live when it is on (judges' ask: a proactive Gemini Live audio alert). The relay
  // opens with the measured error rates. Without a tap on this page yet, ring first: "Hear why" opens Live.
  if (liveWanted()) {
    setGateLine(prompt);
    if (state.unlocked) { startLive(); return; }
    setPhase("paged");
    return;
  }
  if (state.unlocked) speakThenListen(prompt);
  else { setGateLine(prompt); setPhase("paged"); }
}

function onAskWhy(m) {
  setSub("");
  leaveLiveForBrowser();
  const prompt = m.prompt_short || m.prompt || "Why?";
  state.silenceSent = false;
  state.reviewerPassed = false;
  state.review = "";
  state.reasonSent = false;
  state.session = { ...(state.session || {}), state: "asking_why", prompt };
  refreshGate();
  setYou("", "");
  hideReceipt();
  buzz([80, 120, 80]);
  if (state.unlocked) speakThenListen(prompt);
  else { setGateLine(prompt); setPhase("paged"); }
}

// A rollout alert is live only while the rollout is moving and its call is open. A rolled-back or closed gate
// keeps alert_reason in its session, but it must not ring again or jump the queue (rehearsal 4 Dec 2026).
function alertLive(g, sess) {
  const se = sess || (g && g.session) || {};
  const status = g ? g.status : (state.gate && state.gate.status);
  if (se.state === "closed") return false;
  // An install re-check calls again about an allowed install: silence rolls it back, like a rollout alert.
  if (se.alert_reason === "install_recheck") return !status || status === "installed";
  return se.alert_reason === "health_spike" && (!status || status === "rolling_out");
}

/* ---------- gate polling ---------- */

// A stop, pause or rollout alert is newer news than an older held gate, so it goes first.
const urgent = (g) => (g.session && (g.session.state === "asking_why" || alertLive(g)) ? 1 : 0);
const SETTLED_STATUS = new Set(["rejected", "rolling_out", "clear", "installed", "blocked", "rolled_back", "stopped", "paused"]);
// An open gate older than this only rings if urgent. A gate stuck open on 12 Dec 2026 kept taking the idle phone.
const STALE_GATE_MS = 30 * 60 * 1000;

// Held because the person said hold, not because a check or the model held it. The engine keeps that session
// open so a later go continues, but it must not ring again. A fresh gate held because the model failed has no
// accepted decision yet, so it still rings. Read from this gate's own audit events, newest first.
function personHeld(g) {
  if (!g || g.status !== "held" || !g.session || g.session.state === "closed") return false;
  const events = Array.isArray(g.audit_events) ? g.audit_events : [];
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i] || {};
    const p = e.payload || {};
    if (e.kind === "voice.decision" && p.accepted === true) return p.intent === "hold";
    if (e.kind === "live.tool" && p.tool === "hold" && p.accepted) return true;
    // A newer page, reason or question means the call moved on after the hold.
    if (["voice.alerted", "reviewer.verdict", "voice.why", "voice.ask_why"].includes(e.kind)) return false;
  }
  return false;
}

function pickGate(gates) {
  // An unpinned page never takes a built-in demo gate: that is another visitor's laptop demo (review 6 Dec 2026).
  // The console's panel and QR code pin ?gate=, so a demo is still answered there.
  // A trial phone (deviceScope) rings only for its own team's gates; the server refuses the rest anyway.
  // Any other phone never takes a trial gate (the server leaves them out of its list too).
  if (PINNED_GATE) gates = gates.filter((g) => g.id === PINNED_GATE);
  else gates = gates.filter((g) => !g.demo && (deviceScope ? g.team === deviceScope : !String(g.team || "").startsWith("trial-")));
  const open = gates.filter((g) => {
    if (!g.session_id || !g.session || g.session.state === "closed") return false;
    if (urgent(g)) return true;
    if (!PINNED_GATE && Date.now() - Date.parse(g.created_at || "") > STALE_GATE_MS) return false;
    return g.session.state !== "bound" && !SETTLED_STATUS.has(g.status);
  });
  // A gate that rings beats one the person already put on hold.
  const quiet = (g) => (personHeld(g) ? 1 : 0);
  open.sort((a, b) => urgent(b) - urgent(a) || quiet(a) - quiet(b) || String(b.created_at || "").localeCompare(String(a.created_at || "")));
  return open[0] || null;
}

// A final screen: nothing more can happen on this call. A resumable hold is not final.
const isFinal = () => ENDED.includes(state.phase) && state.phase !== "bound" && !state.resumable;

const FINAL_KIND = { blocked: "blocked", stopped: "stopped", paused: "paused", rolled_back: "rolled_back" };

// The gate reached a final status somewhere else (the console, the API, the ship tool). Show one coherent end
// screen: no ringing, no "Hear why". A request this page has in flight settles the screen itself.
function syncFinal() {
  const g = state.gate;
  if (!g || state.phase === "idle") return;
  // Put on hold from another screen while this one still rings: stop ringing, show the hold.
  if (state.phase === "paged" && personHeld(g)) { showOnHold(); return; }
  const st = g.status || "";
  // A widen call stays open while the rollout is live; any other status ends it like any call.
  if (state.rolloutTalk && st === "rolling_out" && !urgent(g)) return;
  if (state.rolloutTalk) state.rolloutTalk = false;
  if (!SETTLED_STATUS.has(st) || urgent(g) || asking()) return;
  if (isFinal() || state.phase === "checking" || state.toolBusy) return;
  if (state.phase === "readback" && state.rb && state.rb.busy) return;
  endLive("final");
  stopListening();
  cancelSpeech();
  state.ringAt = 0;
  if (st === "rejected") {
    const events = Array.isArray(g.audit_events) ? g.audit_events : [];
    const last = [...events].reverse().find((e) => e.kind === "tool.rejected" || e.kind === "tool.refused");
    const reason = String((last && last.payload && last.payload.reason) || "");
    const said = g.artefact_sha256 || "";
    const now = g.recomputed_sha256 || "";
    const changed = (said && now && said !== now) || /hash|changed|digest|mismatch|match/i.test(reason);
    state.refusedNow = changed ? "The build changed after your yes." : reason ? `${capFirst(reason.replace(/\.$/, ""))}.` : "Refused. Nothing shipped.";
    setPhase("refused");
    flapFromGate();
    if (changed && said && now && said !== now) showReceipt("changed", { said, now });
    setGateLine(copy(changed ? "changed" : "refused"));
  } else if (st === "rolling_out" || st === "clear" || st === "installed") {
    setPhase("done");
    flapFromGate();
    const pct = rollPct();
    setGateLine(installGate() && st === "clear" ? "Allowed. The install can run." : pct != null ? `Rollout started at ${pct}%.` : "Rollout started.");
  } else {
    const sess = g.session || {};
    const unspoken = (st === "stopped" || st === "paused") && sess.state === "closed" && closeKind(sess.prompt) === "unspoken";
    state.endKind = unspoken ? "unspoken" : FINAL_KIND[st] || "closed";
    setPhase("held");
    flapFromGate();
    setGateLine(unspoken ? endLine() : shortWhy());
  }
  setSub("");
}

// Show a gate the person already put on hold: settled, resumable, silent.
function showOnHold() {
  state.endKind = "hold";
  state.ringAt = 0;
  setPhase("held", { resumable: true });
  flapFromGate();
  setGateLine(copy(state.reviewerPassed ? "onHold" : "onHoldWhy"));
}

// Typed text arrived on a final screen. If a newer gate is ringing, switch to it so the text goes there.
async function switchToNewer() {
  if (PINNED_GATE) return false;
  try {
    const r = await api(`/api/v1/gates?limit=${GATE_LIST_LIMIT}`);
    const gates = r.ok && r.body && Array.isArray(r.body.gates) ? r.body.gates : [];
    const next = pickGate(gates);
    if (next && next.id !== state.gateId && !personHeld(next)) { lockOn(next); return true; }
  } catch { /* stays on the final screen */ }
  return false;
}

function lockOn(g) {
  seenGates.set(g.id, -1);
  endLive("new gate");
  state.mode = "browser";
  state.liveFailed = false;
  state.acked = false;
  live.model = "";
  stopListening();
  cancelSpeech();
  closeSocket();
  closeSheet();
  state.gate = g;
  state.gateId = g.id;
  state.sessionId = g.session_id;
  state.session = g.session || null;
  state.boundSha = g.artefact_sha256 || "";
  const rv = g.reviewer && g.reviewer.verdict;
  state.reviewerPassed = Boolean(g.session && g.review_record && g.review_record.reviewer && g.review_record.reviewer.verdict === "pass") || rv === "pass";
  state.review = state.reviewerPassed ? "passed" : rv === "escalate" ? "escalated" : rv ? "asks" : "";
  state.reasonSent = Boolean(rv);
  state.endKind = "";
  state.interrupted = false;
  state.interruptedHeld = false;
  state.toolBusy = false;
  state.callStart = 0;
  state.callEnd = 0;
  state.holdUntil = 0;
  state.certBand = "";
  state.silenceSent = false;
  state.ringAt = performance.now();
  state.listened = false;
  state.stepMax = 0;
  state.lastTag = "";
  state.refusedNow = "";
  state.rb = null;
  state.waitVerdict = false;
  state.goMiss = false;
  txReset(g.id);
  state.notFound = false;
  state.openedEnded = Boolean((g.session && g.session.state === "closed") || (SETTLED_STATUS.has(g.status) && !urgent(g)));
  state.outcome = { readback: "", log: "", cost: "" };
  state.marks = new Set();
  state.lastSessionState = (g.session && g.session.state) || "";
  state.lastGateStatus = g.status || "";
  state.wsTries = 0;
  setRemaining(g.session ? g.session.silence_remaining_s : null);
  readReviewerLabel(g);
  renderVoiceMode();
  hideReceipt();
  hideToast();
  setSub("");
  clearCaptions();
  el.typed.hidden = !HARNESS && !el.typedInput.value;
  renderKbd();
  syncPairing();
  openSocket();
  if (personHeld(g)) { showOnHold(); renderHeader(); return; }
  const gs = g.session || {};
  if (gs.interrupted && (gs.state === "awaiting_decision" || gs.can_continue) && !SETTLED_STATUS.has(g.status)) {
    showInterrupted(gs);
    renderHeader();
    return;
  }
  setPhase("paged");
  renderHeader();
  setGateLine((asking() && promptText()) || plainLine(g) || promptText() || heldLine());
  if (SETTLED_STATUS.has(g.status) && !urgent(g)) { syncFinal(); return; }
  if (showClosed(g)) return;
  buzz([80, 120, 80]);
}

// Opened on a gate whose call is already over (a pinned link to an old release): show how it ended, never ring.
function showClosed(g) {
  const sess = g.session || null;
  if (sess && sess.state === "bound" && g.status !== "awaiting") {
    setPhase("bound");
    flapFromGate();
    setGateLine(copy("bound"));
    return true;
  }
  if (g.session_id && sess && sess.state !== "closed") return false;
  if ((!g.session_id || !sess) && g.status === "awaiting") return false;
  state.ringAt = 0;
  const prompt = String((sess && sess.prompt) || "");
  state.endKind = closeKind(prompt);
  setPhase("held");
  flapFromGate();
  setGateLine(endLine());
  return true;
}

function goIdle() {
  endLive("idle");
  stopListening();
  cancelSpeech();
  closeSocket();
  closeSheet();
  Object.assign(state, {
    gate: null, gateId: "", sessionId: "", session: null, boundSha: "", reviewerPassed: false, review: "",
    reasonSent: false, certBand: "", endKind: "", interrupted: false, interruptedHeld: false, callStart: 0, callEnd: 0,
    ringAt: 0, listened: false, stepMax: 0, lastTag: "", refusedNow: "", rb: null, waitVerdict: false, notFound: false, openedEnded: false,
    outcome: { readback: "", log: "", cost: "" },
  });
  setRemaining(null);
  hideReceipt();
  clearCaptions();
  state.goMiss = false;
  txReset();
  setSub(""); // the status card already says it rings when one is held
  el.typed.hidden = true;
  setPhase("idle");
  renderHeader();
}

async function refreshGate() {
  if (!state.gateId) return;
  try {
    const r = await api(`/api/v1/gates/${state.gateId}`);
    if (r.ok && r.body && r.body.id === state.gateId) {
      state.gate = r.body;
      if (r.body.session) applySession(r.body.session);
      renderHeader();
      syncFinal();
      checkVerdictDone();
    }
  } catch { /* poll will retry */ }
}

let unreachable = false;

// /phone?gate=<id>: read that one gate directly, never the list, and never fall back to another gate.
// Finished, bound or closed: its outcome screen. Unknown id: "This release was not found."
async function pollPinned() {
  if (state.notFound && performance.now() - state.notFoundAt < 15000) return;
  const r = await api(`/api/v1/gates/${encodeURIComponent(PINNED_GATE)}`);
  if (r.status === 404) {
    if (unreachable) { unreachable = false; hideToast(); }
    state.notFoundAt = performance.now();
    if (!state.notFound) {
      goIdle();
      state.notFound = true;
      setSub("");
      setPhase("idle");
      renderHeader();
    }
    return;
  }
  if (!r.ok || !r.body || !r.body.id) throw new Error("gate");
  if (unreachable) { unreachable = false; hideToast(); }
  const g = r.body;
  if (!g.session_id && g.status === "awaiting") {
    // No call yet (the checks are still running): nothing to answer, nothing to ring.
    if (state.gateId || state.notFound) goIdle();
    return;
  }
  if (state.notFound || state.gateId !== g.id || (g.session_id && g.session_id !== state.sessionId)) {
    lockOn(g);
    return;
  }
  state.gate = g;
  if (g.session) applySession(g.session);
  readReviewerLabel(g);
  renderHeader();
  syncFinal();
  checkVerdictDone();
}

// Gates this page has already shown, or that existed when it opened. id -> performance.now first seen.
const seenGates = new Map();
let seededGates = false;
function newestUnseen(gates) {
  const t = performance.now();
  if (!seededGates) { seededGates = true; gates.forEach((g) => seenGates.set(g.id, -1)); return null; }
  let best = null;
  for (const g of gates) {
    if (!seenGates.has(g.id)) seenGates.set(g.id, t);
    const first = seenGates.get(g.id);
    if (first < 0 || t - first > NEW_GATE_MS || !g.session_id || g.id === state.gateId) continue;
    if (!best || String(g.created_at || "").localeCompare(String(best.created_at || "")) > 0) best = g;
  }
  return best;
}

// The gate list is large and slow on a busy instance. One poll at a time and a pause after a failed one, so slow
// replies never stack into a burst that rate-limits this address, and with it the ship call (13 Dec 2026).
let polling = false;
let pollPauseUntil = 0;
async function poll() {
  if (polling || performance.now() < pollPauseUntil) return;
  polling = true;
  try { await pollOnce(); } finally { polling = false; }
}

async function pollOnce() {
  try {
    if (PINNED_GATE) { await pollPinned(); return; }
    const r = await api(`/api/v1/gates?limit=${GATE_LIST_LIMIT}`);
    if (!r.ok || !r.body) throw new Error("gates");
    if (unreachable) { unreachable = false; hideToast(); }
    const gates = Array.isArray(r.body.gates) ? r.body.gates : [];
    const next = pickGate(gates);
    const mine = state.gateId ? gates.find((g) => g.id === state.gateId) : null;
    // Leave a final screen up for a few seconds before moving to the next gate. Nothing jumps a fresh HELD.
    const holding = performance.now() < state.holdUntil;
    const settled = state.phase === "idle" || (SETTLED.includes(state.phase) && performance.now() - state.settledAt > SETTLE_HOLD_MS);
    const jump = next && urgent(next) && !(mine && urgent(mine));
    // An older gate the person put on hold never takes the screen from another gate's outcome.
    const quietNext = next && state.gateId && personHeld(next);
    // A gate that opened while this page was open but already ended (paused or stopped within seconds) never
    // rings, so pickGate skips it. If this page is idle or on a final screen, show its outcome once.
    const fresh = newestUnseen(gates);
    if (!holding && next && next.id !== state.gateId && !quietNext && (settled || jump || !mine)) {
      lockOn(next);
    } else if (!holding && fresh && settled && !state.resumable && (!next || next.id === state.gateId || quietNext)) {
      lockOn(fresh);
    } else if (mine) {
      if (mine.session_id && mine.session_id !== state.sessionId) {
        lockOn(mine);
      } else {
        state.gate = mine;
        if (mine.session) applySession(mine.session);
        readReviewerLabel(mine);
        renderHeader();
        syncFinal();
        checkVerdictDone();
      }
    } else if (!holding && !next && !mine && state.gateId) {
      goIdle();
    } else if (!next && state.phase === "idle") {
      renderHeader();
    }
  } catch {
    pollPauseUntil = performance.now() + 5000;
    if (!unreachable) {
      unreachable = true;
      toast("Gate unreachable. Nothing ships.", "red");
    }
  }
}

/* ---------- pairing: the server asks for a paired phone (health.device_auth) and this one has no token ---------- */

function showPairing(why) {
  if (document.getElementById("pairCard")) return;
  const card = document.createElement("section");
  card.id = "pairCard";
  card.className = "paircard glass";
  card.setAttribute("aria-labelledby", "pairTitle");
  card.innerHTML = `<h2 id="pairTitle">Pair this phone</h2>
    <p>Only a paired phone can approve. Enter the 6-digit code from the release owner.</p>
    <form novalidate><input id="pairCode" inputmode="numeric" autocomplete="one-time-code" maxlength="6" pattern="[0-9]{6}" aria-label="Pairing code" placeholder="000000"><button type="submit">Pair</button></form>
    <div class="paircard-err" role="status" aria-live="polite"></div>`;
  const err = card.querySelector(".paircard-err");
  if (why) err.textContent = why;
  card.querySelector("form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const code = card.querySelector("input").value.replace(/\D/g, "");
    if (code.length !== 6) { err.textContent = "The code has 6 digits."; return; }
    err.textContent = "Pairing…";
    let r;
    try { r = await api("/api/v1/devices/pair", { method: "POST", body: JSON.stringify({ code }) }); } catch { r = { ok: false, body: null }; }
    if (!r.ok || !r.body || !r.body.token) { err.textContent = (r.body && r.body.reason) || "Pairing failed. Still held."; return; }
    deviceToken = r.body.token;
    deviceScope = typeof r.body.scope === "string" ? r.body.scope : "";
    try { localStorage.setItem(DEVICE_KEY, deviceToken); localStorage.setItem(SCOPE_KEY, deviceScope); } catch { /* storage blocked: paired for this visit only */ }
    // A gate picked before pairing may sit outside the new scope; drop it and let the next poll pick again.
    if (!PINNED_GATE && state.gate && (deviceScope ? state.gate.team !== deviceScope : String(state.gate.team || "").startsWith("trial-"))) goIdle();
    card.remove();
    toast(`Paired as ${r.body.principal}.`);
    sendHello();
    renderConnection();
  });
  document.body.appendChild(card);
}

/* Pairing on and no token: a built-in demo gate takes an unpaired answer, so it gets a one-line note that leaves
   the call controls free. Any other gate (or no gate yet on an unpinned page) gets the pairing card. */
function syncPairing() {
  const note = document.getElementById("demoNote");
  if (!unpairedHere()) { if (note) note.remove(); return; }
  if (PINNED_GATE && !state.gate) return; // wait for the pinned gate before choosing
  if (state.gate && state.gate.demo) {
    const card = document.getElementById("pairCard");
    if (card) card.remove();
    if (note) return;
    const line = document.createElement("div");
    line.id = "demoNote";
    line.className = "connbox";
    line.setAttribute("role", "note");
    line.textContent = "Demo release: Gemini Live answers here, no pairing needed. A CI release needs the paired phone.";
    const app = document.getElementById("app");
    const bar = app && app.querySelector(".appbar");
    if (bar) bar.after(line); else document.body.appendChild(line);
    return;
  }
  if (note) note.remove();
  showPairing("");
}

/* ---------- connection: tell the setup page this phone is paired; test it; forget it ---------- */

// Bare fetch on purpose: api() wipes the stored token on a 401, and a hello must never do that.
async function sendHello() {
  if (!deviceToken) return { ok: false, reason: "This phone is not paired." };
  try {
    const res = await fetch("/api/v1/setup/phone-hello", {
      method: "POST",
      headers: { "x-shipgate-device": deviceToken },
    });
    const body = await res.json();
    return { ok: Boolean(body && body.ok), principal: (body && body.principal) || "", reason: (body && body.reason) || "" };
  } catch {
    return { ok: false, reason: "Could not reach the server." };
  }
}

function forgetPhone() {
  try { localStorage.removeItem(DEVICE_KEY); localStorage.removeItem(SCOPE_KEY); } catch { /* storage blocked: nothing kept */ }
  deviceToken = "";
  deviceScope = "";
  renderConnection();
  showPairing("");
}

function renderConnection() {
  let box = document.getElementById("connBox");
  if (!deviceToken) { if (box) box.remove(); return; }
  if (box) return;
  box = document.createElement("div");
  box.id = "connBox";
  box.className = "connbox";
  box.innerHTML = `<div class="connbox-btns"><button type="button" id="connTest">Test connection</button><button type="button" id="connForget">Forget this phone</button></div>
    <div class="connbox-msg" id="connMsg" role="status" aria-live="polite"></div>`;
  const msg = box.querySelector("#connMsg");
  box.querySelector("#connTest").addEventListener("click", async () => {
    msg.textContent = "Checking…";
    const r = await sendHello();
    msg.textContent = r.ok ? `Connected as @${r.principal}` : (r.reason || "Not connected.");
  });
  const forget = box.querySelector("#connForget");
  let armed = 0;
  forget.addEventListener("click", () => {
    if (armed) { clearTimeout(armed); armed = 0; forgetPhone(); return; }
    forget.textContent = "Tap again to forget";
    armed = setTimeout(() => { armed = 0; forget.textContent = "Forget this phone"; }, 4000);
  });
  const app = document.getElementById("app");
  const bar = app && app.querySelector(".appbar");
  if (bar) bar.after(box); else document.body.appendChild(box);
  syncConnBox();
}

/* The connection row shows only while the phone is idle; a call, alert or read-back gets the room. */
function syncConnBox() {
  const box = document.getElementById("connBox");
  if (box) box.hidden = state.phase !== "idle";
}

/* On load the hello also says who this phone is paired as. A manual test later says "Connected as". */
if (deviceToken) {
  renderConnection();
  sendHello().then((r) => {
    const msg = document.getElementById("connMsg");
    if (msg && !msg.textContent && r.ok && r.principal) msg.textContent = `Paired as @${r.principal}`;
  });
}

/* The setup page shows the phone green only for a hello in the last 15 minutes. Say hello again every
   5 minutes while this page is open and visible, so an open phone stays green and a closed one goes grey. */
const HELLO_EVERY_MS = 5 * 60 * 1000;
setInterval(() => { if (deviceToken && document.visibilityState === "visible") sendHello(); }, HELLO_EVERY_MS);

async function loadHealth() {
  try {
    const r = await api("/api/v1/health");
    if (r.ok && r.body) {
      state.health = r.body;
      syncPairing();
      readReviewerLabel(r.body);
      renderVoiceMode();
    }
  } catch { /* the honesty line stays as it is until the API answers */ }
}

/* ---------- controls ---------- */

async function unlockMic() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    stream.getTracks().forEach((t) => t.stop());
  } catch (err) {
    if (err && (err.name === "NotAllowedError" || err.name === "SecurityError")) state.micDenied = true;
  }
}

el.primary.addEventListener("click", async () => {
  if (canTalkRollout()) { startRolloutTalk(); return; }
  if (state.resumable && state.interrupted) {
    state.unlocked = true;
    if (!state.callStart) state.callStart = performance.now();
    state.callEnd = 0;
    holdWake();
    continueCall();
    return;
  }
  if (state.resumable) {
    // Pick the call up again: open the mic. The gate does not repeat why, and nothing ships until a go binds.
    state.unlocked = true;
    if (!state.callStart) state.callStart = performance.now();
    state.callEnd = 0;
    holdWake();
    if (liveWanted()) { startLive(); return; }
    startListening();
    return;
  }
  switch (state.phase) {
    case "paged": {
      if (sandboxRunning()) { setGateLine("Sandbox running…"); break; }
      state.unlocked = true;
      if (!state.callStart) state.callStart = performance.now();
      // The gate's first line is turn 1. Its first-audio time is the next one the relay measures.
      state.turnNo = Math.max(state.turnNo, 1);
      state.latAt = latencies().length;
      holdWake();
      if (liveWanted()) {
        // AudioContext and getUserMedia start inside the tap so the browser counts them as user-started.
        startLive();
        break;
      }
      // Speak inside the tap so the browser counts it as user-started audio. The caption stays the plain why.
      speakThenListen(promptText() || state.gateText, { caption: plainLine() || promptText() || state.gateText });
      if (Recognition) unlockMic();
      break;
    }
    case "speaking":
      // Stops this phone's speech only. The session stays open; the server records the tap.
      buzz(20);
      sendStopSpeaking();
      if (state.mode === "live" && live.ws) { liveInterrupt(); break; }
      cancelSpeech();
      promptSpoken(); // the person heard enough to cut in: the silence countdown starts now
      startListening();
      break;
    case "listening":
    case "nomic":
      if (asking()) break;
      if (state.rolloutTalk) { endRolloutTalk(); break; }
      if (state.mode === "live" && live.ws) { liveHold(); break; }
      handleUtterance("hold", "tapped");
      break;
    case "readback":
      // Put on hold during the readback: the release call is never made.
      if (state.rb && state.rb.busy) break;
      if (state.rb) state.rb.busy = true;
      stopListening();
      cancelSpeech();
      handleUtterance("hold", "tapped");
      break;
    default:
      break;
  }
});

// The keyboard key: the typed answer is reachable in every phase. During the readback it switches to the typed boxes.
function renderKbd() {
  const open = !el.typed.hidden || (state.phase === "readback" && state.rb && state.rb.mode === "typed");
  el.kbd.setAttribute("aria-expanded", open ? "true" : "false");
  el.kbd.dataset.on = open ? "true" : "false";
}
el.kbd.addEventListener("click", () => {
  if (state.phase === "readback" && state.rb && !state.rb.busy) {
    if (state.rb.mode !== "typed") {
      stopListening();
      cancelSpeech();
      state.rb.mode = "typed";
      state.rb.quietAt = 0;
      setPhase("readback");
      openTypedReadback();
      rbInputs()[0].focus();
    }
    renderKbd();
    return;
  }
  el.typed.hidden = !el.typed.hidden;
  if (!el.typed.hidden) el.typedInput.focus();
  renderKbd();
});

// The mic stopped on its own: the floor says "Tap to talk" and a tap opens it again.
el.floorBtn.addEventListener("click", () => {
  if (state.phase === "listening" && !micOn() && state.mode !== "live") startListening();
  else if (state.phase === "readback" && state.rb && state.rb.mode === "spoken" && !micOn()) listenReadback();
});

el.lang.addEventListener("click", () => {
  if (el.lang.disabled) return;
  state.lang = state.lang === "hi" ? "en" : "hi";
  saveLang(state.lang);
  syncLang();
  if (state.phase === "listening") startListening();
});

function syncLang() {
  const liveOn = state.mode === "live" && Boolean(live.model);
  // A small key that shows the language in use (EN or HI); the aria-label says what a tap does.
  el.langCode.textContent = state.lang === "hi" ? "HI" : "EN";
  el.lang.disabled = liveOn;
  el.langAuto.hidden = !liveOn;
  el.lang.setAttribute("aria-label", liveOn
    ? "Language switches by itself in Gemini Live"
    : state.lang === "hi" ? "Language: Hinglish. Switch to English" : "Language: English. Switch to Hinglish");
  document.documentElement.lang = state.lang === "hi" ? "hi-IN" : "en-IN";
}

// Typing an answer is a sign of life: tell the server so the silence countdown does not close the call mid-sentence.
// At most one call every TYPING_EVERY_MS, fire and forget. The console's phone panel has its own field and sends
// the same call itself (PhonePanel.tsx), so this page does not also listen to it: one sender per keystroke stream.
function noteTyping(kind = "typing") {
  const sid = state.sessionId;
  if (!sid || state.phase === "idle" || isFinal()) return;
  if (state.session && state.session.state === "closed") return;
  const t = performance.now();
  state.typedAt = t;
  if (t - state.typingSentAt < TYPING_EVERY_MS) return;
  state.typingSentAt = t;
  api(`/api/v1/voice/${sid}/activity`, { method: "POST", body: JSON.stringify({ kind }) })
    .then((r) => {
      if (r.ok && r.body && sid === state.sessionId && typeof r.body.silence_remaining_s === "number") setRemaining(r.body.silence_remaining_s);
    })
    .catch(() => undefined);
}
el.typedInput.addEventListener("input", () => noteTyping());

el.typed.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = el.typedInput.value.trim();
  if (!text || !state.sessionId || state.phase === "checking") return;
  if (isFinal()) {
    // The last call is over. Send to a newer ringing gate, or keep the text in the box for the next call.
    if (await switchToNewer()) {
      el.typedInput.value = "";
      el.typed.hidden = false;
      renderKbd();
      handleUtterance(text, "typed");
    } else {
      toast("That call has ended. Your text is kept for the next call.", "amber");
    }
    return;
  }
  el.typedInput.value = "";
  if (state.phase === "readback") {
    setYou(text, "", "typed");
    onReadbackSpeech(text, true);
    return;
  }
  if (state.mode === "live" && live.ws && live.ready) {
    liveSendText(text);
    return;
  }
  cancelSpeech();
  handleUtterance(text, "typed");
});

/* ---------- start ---------- */

syncLang();
setFlap("IDLE", "idle");
goIdle();
if (!Recognition) toast("This browser cannot listen. Use Chrome on Android.", "amber");
loadHealth();
poll();
setInterval(poll, POLL_MS);
setInterval(tickSilence, 250);
setInterval(loadHealth, 30000);
setInterval(liveTick, 50);
setInterval(() => { renderRunbar(); renderTimer(); }, 1000);
addEventListener("pagehide", () => { endLive("leave"); releaseWake(); });
if (HARNESS) window.__shipgatePhone = { state, live: () => ({ ...live, sources: live.sources.size }) };
