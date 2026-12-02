// Ship Gate phone page. Plain ES module, no build step.
// Two voice modes. Live: Gemini Live through the server relay at /ws/live/{session_id} (the phone holds
// no Google credential). Browser: the browser's own Web Speech API, which is not Gemini. Live is used only
// when /api/v1/health says live_enabled, and "Gemini" is shown only after the relay sends ready.
// Every failure holds: nothing here can release without the backend's go and hash check.
// View: a release is calling you. Caller on top, one flap word, captions, call controls under the thumb.

const $ = (id) => document.getElementById(id);
const el = {
  app: $("app"), board: $("board"), flap: $("flap"),
  runMode: $("runMode"), runNote: $("runNote"),
  service: $("service"), timer: $("timer"), change: $("change"),
  steprow: $("steprow"), stepWhy: $("stepWhy"), stepReview: $("stepReview"), stepGo: $("stepGo"),
  certChip: $("certChip"), certText: $("certText"),
  captions: $("captions"), prev0: $("prev0"), prev1: $("prev1"),
  who: $("who"), whoName: $("whoName"), whoChip: $("whoChip"),
  gateLine: $("gateLine"), youLine: $("youLine"), youFinal: $("youFinal"), youInterim: $("youInterim"), sub: $("sub"),
  receipt: $("receipt"), saidHash: $("saidHash"), nowRow: $("nowRow"), nowLabel: $("nowLabel"), nowHash: $("nowHash"),
  rfootL: $("rfootL"), rfootR: $("rfootR"),
  toast: $("toast"), toastText: $("toastText"),
  typed: $("typed"), typedInput: $("typedInput"),
  floor: $("floor"), floorBtn: $("floorBtn"), meter: $("meter"), orbLabel: $("orbLabel"), countdown: $("countdown"),
  bar: $("bar"), lang: $("lang"), langCode: $("langCode"), langAuto: $("langAuto"),
  primary: $("primary"), pillIcon: $("pillIcon"), pillText: $("pillText"),
  ended: $("ended"), endedIcon: $("endedIcon"), endedText: $("endedText"), endedR: $("endedR"),
  signalsNote: $("signalsNote"),
  sbFeed: $("sbFeed"), sbWho: $("sbWho"), sbTag: $("sbTag"),
  scrim: $("scrim"), sheet: $("sheet"), sigList: $("sigList"), sheetClose: $("sheetClose"),
};

const params = new URLSearchParams(location.search);
const HARNESS = params.get("harness") === "1";
const POLL_MS = 1500;
const SETTLE_HOLD_MS = 5000; // a final screen stays this long before the next waiting gate takes over
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");

const LANGS = {
  en: { rec: "en-IN", say: "en-IN" },
  hi: { rec: "hi-IN", say: "hi-IN" },
};

// Lines the phone itself authors. Backend prompts are spoken as they arrive.
const COPY = {
  en: {
    passed: "Reason passed. Say go.",
    notUnderstood: "Not understood. Say why, go, or hold.",
    held: "Held. Nothing ships.",
    stopped: "Stopped. Nothing ships.",
    saved: "Reason saved.",
    silence: "Silence holds it. Nothing ships.",
    silenceWhy: "No reason spoken. The stop stands.",
    bareGo: "Bare go refused. Say why first.",
    bareGoSay: "Say why this change is needed first.",
    bound: "Go bound to this build.",
    changed: "Build changed after your yes.",
    refused: "Refused. Nothing shipped.",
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
  endKind: "", // "silence" | "hold" | "stop" | "saved" | "closed" | "error"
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
const buzz = (p) => { try { if (navigator.vibrate) navigator.vibrate(p); } catch { /* no haptics */ } };
const asking = () => Boolean(state.session && state.session.state === "asking_why");

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: { "content-type": "application/json", ...(opts.headers || {}) },
  });
  let body = null;
  try { body = await res.json(); } catch { body = null; }
  return { ok: res.ok, status: res.status, body };
}

function setIcon(svg, name) {
  svg.innerHTML = name ? ICONS[name] : "";
}

/* ---------- state word: one word in ink, the dot and rail carry the state colour ---------- */

let flapWord = "";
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
  el.flap.style.setProperty("--strike-delay", `${animate ? WORD_MS : 0}ms`);
  el.board.dataset.struck = struck ? "true" : "false";
  flapWord = word;
}

function flapFromGate() {
  // Outcomes the phone has just seen win over an older poll.
  if (state.phase === "refused") return setFlap("REFUSED", "red", true);
  if (state.phase === "bound" || state.phase === "done") return setFlap("BOUND", "green");
  const g = state.gate;
  if (!g) return setFlap("IDLE", "idle");
  const status = g.status || "";
  const sess = (state.session && state.session.state) || "";
  if (status === "stopped") return setFlap("STOPPED", "red");
  if (status === "paused") return setFlap("PAUSED", "amber");
  if (status === "rejected") return setFlap("REFUSED", "red", true);
  if (state.session && state.session.alert_reason === "health_spike" && sess !== "closed") return setFlap("ALERT", "amber");
  if (status === "rolling_out" || status === "clear" || sess === "bound") return setFlap("BOUND", "green");
  return setFlap("HELD", "amber");
}

/* ---------- phases ---------- */

const SETTLED = ["idle", "held", "refused", "closed", "done"];
const ENDED = ["held", "refused", "closed", "done", "bound"];
const OPEN_PHASES = ["paged", "connecting", "speaking", "listening", "nomic"];

function setPhase(phase) {
  const was = state.phase;
  if (SETTLED.includes(phase) && !SETTLED.includes(was)) state.settledAt = performance.now();
  if (ENDED.includes(phase) && !ENDED.includes(was) && state.callStart && !state.callEnd) state.callEnd = performance.now();
  state.phase = phase;
  el.app.dataset.phase = phase;
  if (ENDED.includes(phase) || phase === "idle") releaseWake();
  renderPrimary();
  renderFloor();
  renderEnded();
  renderSteps();
  renderWho();
  renderTimer();
  el.signalsNote.hidden = phase !== "paged";
  renderSandbox();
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
  const ended = ENDED.includes(state.phase);
  el.bar.hidden = ended;
  switch (state.phase) {
    case "idle": setPill("Waiting", "off"); break;
    case "paged": setPill(asking() ? "Answer" : "Hear why", "filled", "ear", true); break;
    case "connecting": setPill("Connecting", "off"); break;
    case "speaking": setPill("Interrupt", "filled", "stop"); break;
    case "listening":
    case "nomic":
      // A stop asks why: there is nothing to hold, so the pill rests as "Listening" and the bar never jumps.
      if (asking()) setPill("Listening", "off");
      else setPill("Hold", "tonal", "pause");
      break;
    case "checking": setPill("Checking", "off"); break;
    default: setPill("", "off");
  }
}

/* ---------- floor strip: voice meter, who has the floor, silence countdown ---------- */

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

function floorView() {
  switch (state.phase) {
    case "paged": return { kind: "flat", label: "Needs your voice" };
    case "connecting": return { kind: "dots", label: "Connecting" };
    case "checking": return { kind: "dots", label: expectingReason() ? "Reviewer checking" : "Checking" };
    case "speaking": return { kind: liveAudio() ? "level" : "wave", label: "Gate speaking" };
    case "listening":
      if (!micOn()) return { kind: "still", label: "Tap to talk", tap: true };
      return { kind: liveAudio() ? "level" : "wave", label: "Listening" };
    case "nomic": return { kind: "still", label: "Mic blocked" };
    default: return null;
  }
}

function renderFloor() {
  const v = floorView();
  el.floor.hidden = !v;
  if (!v) return;
  if (el.meter.dataset.kind !== v.kind) el.meter.dataset.kind = v.kind;
  if (el.orbLabel.textContent !== v.label) el.orbLabel.textContent = v.label;
  if (v.tap) {
    el.floorBtn.dataset.tap = "";
    el.floorBtn.tabIndex = 0;
    el.floorBtn.setAttribute("aria-label", "Microphone is off. Tap to talk");
  } else {
    delete el.floorBtn.dataset.tap;
    el.floorBtn.tabIndex = -1;
    el.floorBtn.removeAttribute("aria-label");
  }
  renderCountdown();
}

function renderCountdown() {
  const left = silenceLeft();
  const show = left != null && OPEN_PHASES.includes(state.phase) && state.phase !== "paged";
  const text = show ? `holds in ${mmss(Math.ceil(left))}` : "";
  if (el.countdown.textContent !== text) el.countdown.textContent = text;
  if (show && left < 5) el.countdown.dataset.tone = "amber"; else delete el.countdown.dataset.tone;
}

/* ---------- ended row ---------- */

function renderEnded() {
  const p = state.phase;
  const on = ENDED.includes(p);
  el.ended.hidden = !on;
  if (!on) return;
  let icon = "pause";
  let text = "Held";
  let tone = "amber";
  if (p === "bound" || p === "done") { icon = "check"; text = "Shipping"; tone = "green"; }
  else if (p === "refused") { icon = "x"; text = "Nothing shipped"; tone = "red"; }
  else if (p === "closed") {
    if (state.endKind === "saved") { icon = "check"; text = "Saved"; tone = ""; }
    else { icon = "pause"; text = "Closed"; tone = ""; }
  }
  setIcon(el.endedIcon, icon);
  el.endedText.textContent = text;
  if (tone) el.ended.dataset.tone = tone; else delete el.ended.dataset.tone;
  renderTimer();
}

/* ---------- call timer: from the first tap, frozen when the call ends ---------- */

function renderTimer() {
  let text = "";
  if (state.gate) {
    if (!state.callStart) text = "waiting";
    else text = mmss(((state.callEnd || performance.now()) - state.callStart) / 1000);
  }
  if (el.timer.textContent !== text) el.timer.textContent = text;
  el.timer.classList.toggle("wait", text === "waiting");
  const ended = state.callStart ? `ended ${mmss(((state.callEnd || performance.now()) - state.callStart) / 1000)}` : "ended";
  if (el.endedR.textContent !== ended) el.endedR.textContent = ended;
}

/* ---------- step strip: Why, Review, Go ---------- */

function setStep(node, s, label) {
  if (s) node.dataset.s = s; else delete node.dataset.s;
  const em = node.querySelector("em");
  if (em.textContent !== label) em.textContent = label;
  const words = { now: "current", ok: "passed", no: "refused", "": "pending" };
  node.setAttribute("aria-label", `${label}: ${words[s || ""]}`);
}

function renderSteps() {
  const g = state.gate;
  const status = (g && g.status) || "";
  const hide = !g || state.phase === "idle" || asking() || ["stopped", "paused"].includes(status)
    || (state.session && state.session.alert_reason === "health_spike");
  el.steprow.hidden = hide;
  renderCert();
  if (hide) return;
  const p = state.phase;
  const checkingReason = p === "checking" && expectingReason();
  const whyDone = state.reasonSent || state.reviewerPassed || state.review !== "" || checkingReason;
  setStep(el.stepWhy, whyDone ? "ok" : "now", "Why");
  let rv = "";
  let rvLabel = "Review";
  if (state.reviewerPassed) rv = "ok";
  else if (state.review === "escalated") { rv = "no"; rvLabel = "Escalated"; }
  else if (state.review === "asks") { rv = "now"; rvLabel = "Review asks"; }
  else if (checkingReason || state.reasonSent) rv = "now";
  setStep(el.stepReview, rv, rvLabel);
  let go = "";
  if (p === "bound" || p === "done") go = "ok";
  else if (p === "refused") go = "no";
  else if (state.reviewerPassed) go = "now";
  setStep(el.stepGo, go, "Go");
}

// A bare go is not a new screen: the Why bar pulses once, a red snackbar says why.
function bareGoRefused() {
  toast(copy("bareGo"), "red");
  buzz(30);
  el.stepWhy.classList.remove("pulse");
  void el.stepWhy.offsetWidth;
  el.stepWhy.classList.add("pulse");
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
    if (!last || last.text !== outgoing) state.history.push({ label, text: outgoing });
    if (state.history.length > 2) state.history.shift();
  }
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
    node.replaceChildren(b, ` · ${item.text}`);
  });
}

function clearCaptions() {
  state.history = [];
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
  el.gateLine.hidden = you || !state.gateText;
}

function gateVoice() {
  return state.mode === "live" && live.ready ? "Gemini Live" : "browser speech";
}

function reviewerChip() {
  const label = String(state.reviewerLabel || "").split(/\.\s/)[0].trim();
  return label.slice(0, 26);
}

function renderWho() {
  const quiet = ["idle", "paged", "connecting", ...ENDED].includes(state.phase);
  const f = state.floor;
  const hasText = f === "you" ? Boolean(state.youText) : Boolean(state.gateText);
  el.who.hidden = quiet || !hasText;
  if (el.who.hidden) return;
  let name = "Gate";
  let chip = gateVoice();
  if (f === "reviewer") { name = "Reviewer"; chip = reviewerChip(); }
  if (f === "you") { name = "You"; chip = state.youTag; }
  el.whoName.textContent = name;
  el.whoChip.hidden = !chip;
  el.whoChip.textContent = chip;
}

function setSub(text) {
  el.sub.hidden = !text;
  el.sub.textContent = text || "";
}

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

/* ---------- receipt card: one box for bound and refused ---------- */

function hashGroups(node, sha, against = "") {
  const s = short(sha);
  const groups = [s.slice(0, 4), s.slice(4, 8)];
  const other = short(against);
  const diff = Boolean(other) && other !== s;
  node.classList.toggle("diff", diff);
  node.replaceChildren(...groups.map((g, i) => {
    const u = document.createElement("u");
    u.textContent = g;
    if (diff && other.slice(i * 4, i * 4 + 4) === g) u.className = "same";
    return u;
  }));
  node.setAttribute("aria-label", s.split("").join(" "));
}

// kind: "bound" | "changed" | "refused". Never draws a hash the backend did not send.
function showReceipt(kind, { said = "", now = "", status = 0, reason = "" } = {}) {
  const r = el.receipt;
  r.dataset.tone = kind === "bound" ? "green" : "red";
  const delay = Math.max(0, flapDoneAt - performance.now()) + 120;
  r.style.setProperty("--receipt-delay", reduceMotion.matches ? "0ms" : `${Math.round(delay)}ms`);
  const rowSaid = el.saidHash.parentElement;
  if (kind === "refused") {
    rowSaid.className = "rrow reason";
    rowSaid.firstElementChild.textContent = capFirst(reason.replace(/\.$/, "")) + ".";
    el.saidHash.hidden = true;
    el.nowRow.hidden = true;
  } else {
    rowSaid.className = "rrow";
    rowSaid.firstElementChild.textContent = "You said yes to";
    el.saidHash.hidden = !said;
    if (said) hashGroups(el.saidHash, said);
    el.nowRow.hidden = !now;
    if (now) hashGroups(el.nowHash, now, kind === "changed" ? said : "");
  }
  let foot = clock();
  if (kind === "bound" && now && now === said) foot += " · same bytes";
  if (kind === "changed") foot += ` · ${status === 409 ? "409 " : ""}hash mismatch`;
  el.rfootL.textContent = foot;
  el.rfootR.replaceChildren();
  if (kind === "bound") {
    const chip = certChip();
    if (chip) el.rfootR.appendChild(chip);
  } else el.rfootR.textContent = "Ship Gate check";
  r.hidden = false;
  renderSandbox();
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
      t.textContent = at && !Number.isNaN(at.getTime()) ? at.toTimeString().slice(3, 8) : "";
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
  const show = Boolean(state.gate) && Boolean(band) && !el.steprow.hidden
    && !["bound", "done", "refused"].includes(state.phase) && state.reviewerPassed;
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
  const { name, version } = packageFacts(g);
  el.service.textContent = g ? (g.repo || name || g.kind || "Release") : "No release waiting";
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
  return sandbox && text && !text.includes(sandbox) ? `${line} ${sandbox}` : line;
}

// A sandbox run is still going for this gate: the phone waits and says so. Nothing is asked yet.
function sandboxRunning(g = state.gate) {
  return Boolean(g && g.sandbox && g.sandbox.state === "running");
}

/* ---------- honesty line: what is real on this screen. Derived from data, never hand-set. ---------- */

function renderRunbar() {
  const g = state.gate;
  const h = state.health || {};
  const liveRan = Boolean(g && g.live && g.live.succeeded);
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
      else if (state.liveFailed) note = "fictional · browser speech";
      else if (h.live_enabled && state.mode !== "live") note = "fictional · Gemini Live ready";
      else if (state.mode === "live") note = "fictional · Live connecting";
      else if (/fake/i.test(label)) note = "fictional · fake model";
      else note = "fictional · not Gemini";
    }
    else if (liveNow || (liveRan && !state.liveFailed)) { mode = "REAL RUN"; note = `Gemini Live · turn ${turns}`; }
    else if (state.liveFailed) { mode = "TEST RUN"; note = "browser speech, not Gemini"; }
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
  if (document.visibilityState === "visible" && state.callStart && !state.callEnd && OPEN_PHASES.includes(state.phase)) holdWake();
});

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
  renderFloor();
  const left = silenceLeft();
  const open = OPEN_PHASES.includes(state.phase);
  if (left == null || !open) return;
  if (left <= 0 && !state.silenceSent && state.sessionId) {
    state.silenceSent = true;
    api(`/api/v1/voice/${state.sessionId}/silence`, { method: "POST" })
      .then(() => onSilence())
      .catch(() => onSilence());
  }
}

// Silence holds the gate. The HELD screen stays a few seconds before the next waiting gate takes over.
function onSilence(why = asking()) {
  endLive("silence");
  stopListening();
  cancelSpeech();
  setRemaining(null);
  state.endKind = "silence";
  state.holdUntil = performance.now() + SETTLE_HOLD_MS;
  setPhase("held");
  setGateLine(why ? copy("silenceWhy") : copy("silence"));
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
  if (HARNESS) { el.typed.hidden = false; }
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
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const r = event.results[i];
      if (r.isFinal) finalText += r[0].transcript;
      else interim += r[0].transcript;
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
    if (!state.turnOpen || state.phase !== "listening") { renderFloor(); return; }
    state.restarts++;
    // Give up after many empty restarts. The floor then says "Tap to talk", never a false "Listening".
    if (state.restarts > 40) { state.turnOpen = false; renderFloor(); return; }
    setTimeout(() => {
      if (state.turnOpen && state.phase === "listening" && !state.rec) openRecognition();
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
  stopListening();
  setYou(heard, "", tag);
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

  if ((intent === "go" || intent === "widen") && r.accepted) {
    bound();
    await callTool(intent === "go" ? "ship" : "widen");
    return;
  }

  if (r.reason === "reviewer has not passed") {
    bareGoRefused();
    speakThenListen(copy("bareGoSay"));
    return;
  }

  if ((intent === "go" || intent === "allow_once" || intent === "widen") && !r.accepted) {
    await refuse(String(r.reason || "refused"), r);
    return;
  }

  if (intent === "hold" && r.accepted) {
    state.endKind = "hold";
    setPhase("held");
    speakThenListen(copy("held"), { listen: false });
    mark("t4_ship_or_hold_ns");
    return;
  }

  if (r.reason === "session closed") {
    state.endKind = "closed";
    setPhase("closed");
    setGateLine("This session is closed.");
    return;
  }

  if (intent === "unknown" || !intent) {
    speakThenListen(copy("notUnderstood"));
    return;
  }

  // Anything else: say what the gate said, keep the turn open.
  if (!r.accepted) toast("Not accepted. Still held.", "amber");
  speakThenListen(promptText() || copy("notUnderstood"));
}

// Go accepted: the flap flips to BOUND and the receipt follows it.
function bound() {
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

async function callTool(path) {
  let res;
  try {
    res = await api(`/api/v1/gates/${state.gateId}/tools/${path}`, {
      method: "POST",
      headers: { "X-Shipgate-Voice-Session": state.sessionId },
    });
  } catch {
    res = { ok: false, status: 0, body: null };
  }
  mark("t4_ship_or_hold_ns");
  const b = res.body || {};
  if (res.ok && b.accepted) {
    if (state.gate) state.gate.status = b.status || state.gate.status;
    setPhase("done");
    flapFromGate();
    const sha = b.artefact_sha256 || "";
    if (sha) showReceipt("bound", { said: state.boundSha, now: sha });
    const pct = b.rollout && typeof b.rollout.percent === "number" ? b.rollout.percent : null;
    const line = pct != null ? `Rollout started at ${pct}%.` : "Rollout started.";
    setSub(line);
    speakThenListen(line, { listen: false, caption: copy("bound") });
    return;
  }
  if (res.status === 0) return refuse("gate unreachable");
  return refuse(String(b.reason || `status ${res.status}`), b, res.status);
}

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

function liveWanted() {
  const h = state.health;
  return Boolean(h && h.live_enabled && !state.liveFailed && state.sessionId && window.AudioContext && window.AudioWorkletNode && navigator.mediaDevices);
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
    return fallbackToBrowser("Gemini Live failed. Still held.");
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
    return fallbackToBrowser("Gemini Live failed. Still held.");
  }
  if (sid !== state.sessionId) return endLive("moved");
  openLiveSocket(sid);
}

function openLiveSocket(sid) {
  let ws;
  try { ws = new WebSocket(`${wsBase()}/ws/live/${sid}`); } catch {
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
    if (OPEN_PHASES.includes(state.phase)) fallbackToBrowser("Gemini Live dropped. Still held.");
    else teardownAudio();
  };
}

function onMicFrame(data) {
  if (!data) return;
  live.inLevel = Math.min(1, (data.level || 0) * 5);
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
    case "tool":
      onLiveTool(m);
      break;
    case "relay_off":
      fallbackToBrowser("Gemini Live is off. Still held.");
      break;
    case "error":
      if (m.code === "cap") fallbackToBrowser("Live voice limit reached. Still held.");
      else fallbackToBrowser("Gemini Live failed. Still held.");
      break;
    case "closed":
      if (m.reason === "end") break;
      if (OPEN_PHASES.includes(state.phase)) {
        fallbackToBrowser(m.reason === "time cap" ? "Live voice limit reached. Still held." : "Gemini Live closed. Still held.");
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
  if (state.phase !== "speaking" && state.phase !== "listening") return;
  const level = state.phase === "speaking" ? live.outLevel : live.inLevel;
  el.meter.style.setProperty("--level", level.toFixed(2));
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
  if (name === "get_hold_reasons" && m.accepted) return;
  if (!m.accepted) {
    const reason = String(m.reason || "refused").replace(/\.\s.*$/, "").replace(/\.$/, "");
    if (name === "say_go") mark("t3_decision_recognised_ns");
    if (name === "say_go" && !state.reviewerPassed && (m.code === "reviewer_not_passed" || /review|reason|why/i.test(reason))) {
      bareGoRefused();
      return;
    }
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
  mark("t3_decision_recognised_ns");
  if (name === "say_go") {
    // The model cannot ship. The phone asks the ship tool, which re-hashes the bytes, exactly as in browser mode.
    if (!state.reviewerPassed) { state.reviewerPassed = true; state.review = "passed"; }
    bound();
    endLiveAfterTurn();
    callTool("ship");
    return;
  }
  state.endKind = name === "stop" ? "stop" : "hold";
  setPhase("held");
  setGateLine(copy(name === "stop" ? "stopped" : "held"));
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
  setPhase("held");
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
  el.meter.style.removeProperty("--level");
}

// Close the Live session. The honesty line still says Gemini Live ran: that conversation was Gemini.
function endLive(why = "end") {
  const ws = live.ws;
  live.ws = null;
  live.ready = false;
  if (ws) {
    try { if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "end" })); } catch { /* ignore */ }
    try { ws.close(1000, String(why).slice(0, 60)); } catch { /* ignore */ }
  }
  teardownAudio();
  Object.assign(live, { firstTurnDone: false, lockCaptions: false, lastWho: "", gateText: "", youFinal: "", youInterim: "" });
}

// The relay is off or broke. One snackbar, browser speech from here on, and the gate stays held.
function fallbackToBrowser(line) {
  endLive("fallback");
  state.liveFailed = true;
  state.mode = "browser";
  live.model = "";
  renderVoiceMode();
  toast(line, "amber");
  buzz(30);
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
  if (!state.sessionId) return;
  const sid = state.sessionId;
  let ws;
  try { ws = new WebSocket(`${wsBase()}/ws/voice/${sid}`); } catch { return; }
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
  state.session = { ...(state.session || {}), ...s };
  state.lastSessionState = s.state || "";
  if (typeof s.silence_remaining_s === "number") setRemaining(s.silence_remaining_s);
  else if (s.silence_remaining_s === null) setRemaining(null);
  readReviewerLabel(s);
  renderHeader();
  if (s.state === "closed" && prev && prev !== "closed" && OPEN_PHASES.includes(state.phase)) {
    // The server's own countdown ran out: show it as a silence hold, not a bare close.
    if (SILENCE_CLOSE.test(String(s.prompt || ""))) {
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

/* ---------- gate polling ---------- */

// A stop, pause or rollout alert is newer news than an older held gate, so it goes first.
const urgent = (g) => (g.session && (g.session.state === "asking_why" || g.session.alert_reason === "health_spike") ? 1 : 0);
const SETTLED_STATUS = new Set(["rejected", "rolling_out", "clear", "blocked", "rolled_back", "stopped", "paused"]);

function pickGate(gates) {
  const open = gates.filter((g) => {
    if (!g.session_id || !g.session || g.session.state === "closed") return false;
    if (urgent(g)) return true;
    return g.session.state !== "bound" && !SETTLED_STATUS.has(g.status);
  });
  open.sort((a, b) => urgent(b) - urgent(a) || String(b.created_at || "").localeCompare(String(a.created_at || "")));
  return open[0] || null;
}

function lockOn(g) {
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
  state.callStart = 0;
  state.callEnd = 0;
  state.holdUntil = 0;
  state.certBand = "";
  state.silenceSent = false;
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
  el.typed.hidden = !HARNESS;
  setPhase("paged");
  renderHeader();
  setGateLine(plainLine(g) || promptText() || "A release is held for you.");
  buzz([80, 120, 80]);
  openSocket();
}

function goIdle() {
  endLive("idle");
  stopListening();
  cancelSpeech();
  closeSocket();
  closeSheet();
  Object.assign(state, {
    gate: null, gateId: "", sessionId: "", session: null, boundSha: "", reviewerPassed: false, review: "",
    reasonSent: false, certBand: "", endKind: "", callStart: 0, callEnd: 0,
  });
  setRemaining(null);
  hideReceipt();
  clearCaptions();
  setSub("Ship Gate calls this phone when a release needs your voice.");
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
    }
  } catch { /* poll will retry */ }
}

let unreachable = false;
async function poll() {
  try {
    const r = await api("/api/v1/gates");
    if (!r.ok || !r.body) throw new Error("gates");
    if (unreachable) { unreachable = false; hideToast(); }
    const gates = Array.isArray(r.body.gates) ? r.body.gates : [];
    const next = pickGate(gates);
    const mine = state.gateId ? gates.find((g) => g.id === state.gateId) : null;
    // Leave a final screen up for a few seconds before moving to the next gate. Nothing jumps a fresh HELD.
    const holding = performance.now() < state.holdUntil;
    const settled = state.phase === "idle" || (SETTLED.includes(state.phase) && performance.now() - state.settledAt > SETTLE_HOLD_MS);
    const jump = next && urgent(next) && !(mine && urgent(mine));
    if (!holding && next && next.id !== state.gateId && (settled || jump || !mine)) {
      lockOn(next);
    } else if (mine) {
      if (mine.session_id && mine.session_id !== state.sessionId) {
        lockOn(mine);
      } else {
        state.gate = mine;
        if (mine.session) applySession(mine.session);
        readReviewerLabel(mine);
        renderHeader();
      }
    } else if (!holding && !next && !mine && state.gateId) {
      goIdle();
    } else if (!next && state.phase === "idle") {
      renderHeader();
    }
  } catch {
    if (!unreachable) {
      unreachable = true;
      toast("Gate unreachable. Nothing ships.", "red");
    }
  }
}

async function loadHealth() {
  try {
    const r = await api("/api/v1/health");
    if (r.ok && r.body) {
      state.health = r.body;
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
  switch (state.phase) {
    case "paged": {
      if (sandboxRunning()) { setGateLine("Sandbox running…"); break; }
      state.unlocked = true;
      if (!state.callStart) state.callStart = performance.now();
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
      if (state.mode === "live" && live.ws) { liveHold(); break; }
      handleUtterance("hold", "tapped");
      break;
    default:
      break;
  }
});

// The mic stopped on its own: the floor says "Tap to talk" and a tap opens it again.
el.floorBtn.addEventListener("click", () => {
  if (state.phase === "listening" && !micOn() && state.mode !== "live") startListening();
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
  const code = state.lang === "hi" ? "HI" : "EN";
  el.langCode.textContent = code;
  el.lang.disabled = liveOn;
  el.langAuto.hidden = !liveOn;
  el.lang.setAttribute("aria-label", liveOn
    ? "Language switches by itself in Gemini Live"
    : state.lang === "hi" ? "Language: Hinglish. Switch to English" : "Language: English. Switch to Hinglish");
  document.documentElement.lang = state.lang === "hi" ? "hi-IN" : "en-IN";
}

el.typed.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = el.typedInput.value.trim();
  if (!text || !state.sessionId || state.phase === "checking") return;
  el.typedInput.value = "";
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
