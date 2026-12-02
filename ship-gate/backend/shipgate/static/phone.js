// Ship Gate phone page. Plain ES module, no build step.
// Speech in and out is the browser's own Web Speech API. It is not Gemini.
// Every failure holds: nothing here can release without the backend's go and hash check.

const $ = (id) => document.getElementById(id);
const el = {
  app: $("app"), chips: $("chips"), board: $("board"), flap: $("flap"),
  service: $("service"), digest: $("digest"), gateLine: $("gateLine"),
  youLine: $("youLine"), youFinal: $("youFinal"), youInterim: $("youInterim"), youTag: $("youTag"),
  statusLine: $("statusLine"), monoLine: $("monoLine"), toast: $("toast"),
  typed: $("typed"), typedInput: $("typedInput"), note: $("note"),
  orbLabel: $("orbLabel"), primary: $("primary"),
};

const params = new URLSearchParams(location.search);
const HARNESS = params.get("harness") === "1";
const POLL_MS = 1500;
const FLAP_CELLS = 7;
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");

const LANGS = {
  en: { rec: "en-IN", say: "en-IN" },
  hi: { rec: "hi-IN", say: "hi-IN" },
};

// Lines the phone itself authors. Backend prompts are spoken as they arrive.
const COPY = {
  en: {
    passed: "Reviewer passed. Now say go.",
    notUnderstood: "Not understood. Say why, go, or hold.",
    held: "Held. Nothing ships.",
    stopped: "Stopped. Nothing ships.",
    shipping: "Bound. Shipping now.",
    saved: "Reason saved.",
  },
  hi: {
    passed: "Reviewer passed. Ab go bolo.",
    notUnderstood: "Samajh nahi aaya. Why, go, ya hold bolo.",
    held: "Hold ho gaya. Kuch ship nahi hoga.",
    stopped: "Ruk gaya. Kuch ship nahi hoga.",
    shipping: "Bound. Ab ship ho raha hai.",
    saved: "Reason save ho gaya.",
  },
};

// Chrome's hi-IN recogniser often returns Devanagari. The gate parser reads Latin Hinglish,
// so a few decision words are transliterated before sending. The caption keeps what was heard.
const DEVANAGARI = [
  ["रुक जाओ", "ruk jao"], ["रुको", "ruko"], ["रोक दो", "rok do"], ["कर दो", "kar do"], ["करो", "karo"],
  ["होल्ड", "hold"], ["गो", "go"], ["मत", "mat"], ["नहीं", "nahi"], ["नही", "nahi"],
  ["वाइडन", "widen"], ["क्योंकि", "because"], ["कीजिए", "karo"], ["जाओ", "jao"],
];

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
  remaining: null,
  remainingAt: 0,
  silenceSent: false,
  ws: null,
  wsTries: 0,
  rec: null,
  turnOpen: false,
  restarts: 0,
  micDenied: false,
  marks: new Set(),
  lastSessionState: "",
  lastGateStatus: "",
  toastTimer: 0,
  speakToken: 0,
  settledAt: 0,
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

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: { "content-type": "application/json", ...(opts.headers || {}) },
  });
  let body = null;
  try { body = await res.json(); } catch { body = null; }
  return { ok: res.ok, status: res.status, body };
}

/* ---------- split-flap status cell ---------- */

let flapWord = "";
function setFlap(word, tone, struck = false) {
  el.board.dataset.tone = tone;
  el.board.dataset.struck = struck ? "true" : "false";
  el.flap.setAttribute("aria-label", `Gate state ${word}`);
  if (word === flapWord && el.flap.children.length) return;
  const padded = word.padEnd(FLAP_CELLS, " ").slice(0, FLAP_CELLS);
  if (!el.flap.children.length) {
    for (let i = 0; i < FLAP_CELLS; i++) {
      const tile = document.createElement("span");
      tile.className = "tile";
      tile.setAttribute("aria-hidden", "true");
      tile.appendChild(document.createElement("span"));
      el.flap.appendChild(tile);
    }
  }
  const animate = flapWord !== "" && !reduceMotion.matches;
  [...el.flap.children].forEach((tile, i) => {
    const inner = tile.firstChild;
    const ch = padded[i] === " " ? "" : padded[i];
    if (inner.textContent === ch) return;
    inner.textContent = ch;
    if (!animate) return;
    tile.classList.remove("flip");
    inner.style.animationDelay = `${i * 40}ms`;
    void tile.offsetWidth; // restart the animation
    tile.classList.add("flip");
  });
  flapWord = word;
}

function flapFromGate() {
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

/* ---------- view ---------- */

const ORB = { speaking: "Speaking", listening: "Listening", checking: "Checking" };

const SETTLED = ["idle", "held", "refused", "closed", "done"];

function setPhase(phase) {
  if (SETTLED.includes(phase) && !SETTLED.includes(state.phase)) state.settledAt = performance.now();
  state.phase = phase;
  el.app.dataset.phase = phase;
  const orb = ORB[phase] ? phase : "";
  if (orb) el.app.dataset.orb = orb; else delete el.app.dataset.orb;
  el.orbLabel.textContent = ORB[phase] || "";
  renderPrimary();
}

function renderPrimary() {
  const b = el.primary;
  b.hidden = false;
  b.disabled = false;
  delete b.dataset.kind;
  switch (state.phase) {
    case "idle": b.textContent = "Waiting"; b.disabled = true; break;
    case "paged": b.textContent = state.session && state.session.state === "asking_why" ? "Answer" : "Hear why"; break;
    case "speaking": b.textContent = "Tap to interrupt"; break;
    case "listening":
      if (state.session && state.session.state === "asking_why") { b.hidden = true; break; }
      b.textContent = "Hold"; b.dataset.kind = "hold"; break;
    case "checking": b.textContent = "Checking"; b.disabled = true; break;
    case "nomic":
      if (state.session && state.session.state === "asking_why") { b.hidden = true; break; }
      b.textContent = "Hold"; b.dataset.kind = "hold"; break;
    default: b.hidden = true;
  }
}

function setGateLine(text) { el.gateLine.textContent = shortenHashes(text); }

// A 64-character digest is unreadable aloud and on a phone. Show and say the first 8.
function shortenHashes(text) {
  return String(text || "").replace(/\b[0-9a-f]{16,}\b/gi, (h) => h.slice(0, 8));
}

function setYou(final, interim = "", tag = "") {
  el.youLine.hidden = !final && !interim;
  el.youFinal.textContent = final;
  el.youInterim.textContent = interim ? (final ? " " : "") + interim : "";
  el.youTag.hidden = !tag;
  el.youTag.textContent = tag;
}

function setStatus(text, tone = "") {
  el.statusLine.textContent = text;
  if (tone) el.statusLine.dataset.tone = tone; else delete el.statusLine.dataset.tone;
}

function setMono(text) {
  el.monoLine.hidden = !text;
  el.monoLine.textContent = text;
}

function showNote(text) {
  el.note.hidden = !text;
  el.note.textContent = text;
}

function toast(text) {
  clearTimeout(state.toastTimer);
  el.toast.hidden = false;
  el.toast.textContent = text;
  state.toastTimer = setTimeout(() => { el.toast.hidden = true; }, 4500);
}

function renderChips() {
  const chips = [];
  const h = state.health;
  const label = (state.gate && state.gate.provider_label) || (h && h.provider_label) || "";
  if (label) chips.push(label === "fake" ? "fake-LLM" : label);
  const live = Boolean((state.gate && state.gate.live_gemini) || (h && h.live_gemini));
  if (h || state.gate) chips.push(live ? "live Gemini" : "not live Gemini");
  if (state.reviewerLabel) chips.push(state.reviewerLabel);
  el.chips.replaceChildren(...chips.map((t) => {
    const s = document.createElement("span");
    s.className = "chip";
    s.textContent = t;
    return s;
  }));
}

function renderHeader() {
  const g = state.gate;
  el.service.textContent = g ? (g.repo || g.package?.name || g.kind || "Release") : "No gate";
  el.digest.hidden = !g;
  el.digest.textContent = g ? short(state.boundSha || g.artefact_sha256) : "";
  flapFromGate();
  renderChips();
}

function readReviewerLabel(source) {
  if (!source) return;
  const r = source.reviewer && typeof source.reviewer === "object" ? source.reviewer : null;
  const label = (r && r.label) || source.reviewer_label
    || (source.review_record && source.review_record.reviewer && source.review_record.reviewer.label) || "";
  if (label) {
    state.reviewerLabel = String(label).replace(/\.$/, "");
    renderChips();
  }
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
  const left = silenceLeft();
  const open = ["paged", "speaking", "listening", "nomic"].includes(state.phase);
  if (left == null || !open) return;
  if (!(state.phase === "listening" && state.reviewerPassed)) {
    const why = state.session && state.session.state === "asking_why";
    setStatus(`${why ? "Silence closes this" : "Silence holds it"} in ${Math.ceil(left)}s.`, "amber");
  }
  if (left <= 0 && !state.silenceSent && state.sessionId) {
    state.silenceSent = true;
    api(`/api/v1/voice/${state.sessionId}/silence`, { method: "POST" })
      .then(() => onSilence())
      .catch(() => onSilence());
  }
}

function onSilence() {
  stopListening();
  cancelSpeech();
  setRemaining(null);
  const why = state.session && state.session.state === "asking_why";
  setPhase("held");
  setStatus(why ? "No reason spoken. The stop stands." : "Silence held it.", "amber");
  refreshGate();
}

/* ---------- speech out ----------
   One isolated speaker. Today it is the browser's speechSynthesis. A Gemini Live audio
   player can replace voiceOut later without touching the state machine: it only needs
   available(), speak(text, lang, { onstart, onend }) and cancel(). */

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
    speak(text, lang, { onstart, onend }) {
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
}

// Speak, then open a listening turn. Interrupting skips straight to listening.
// With listen: false the phase stays as it is (a final line), and only the orb shows speech.
function speakThenListen(raw, { listen = true, caption = raw } = {}) {
  const text = shortenHashes(raw);
  setGateLine(shortenHashes(caption));
  const token = ++state.speakToken;
  const after = () => {
    if (token !== state.speakToken) return;
    state.speakToken++;
    if (listen) startListening();
    else setPhase(state.phase);
  };
  if (!voiceOut.available() || !state.unlocked) { after(); return; }
  stopListening();
  if (listen) setPhase("speaking");
  else { el.app.dataset.orb = "speaking"; el.orbLabel.textContent = ORB.speaking; }
  try {
    voiceOut.speak(text, LANGS[state.lang].say, {
      onstart: () => mark("t1_alert_spoken_on_phone_ns"),
      onend: after,
    });
  } catch {
    after();
  }
}

/* ---------- speech in ---------- */

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition || null;

function noMic(line) {
  state.turnOpen = false;
  showNote(line);
  setPhase("nomic");
  if (HARNESS) { el.typed.hidden = false; }
}

function startListening() {
  if (!state.sessionId) return;
  if (!Recognition) return noMic("This browser cannot listen. Use Chrome on Android.");
  if (state.micDenied) return noMic("Microphone is blocked for this page.");
  stopListening();
  state.turnOpen = true;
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
    if (finalText.trim() && state.turnOpen) {
      state.turnOpen = false;
      mark("t3_decision_recognised_ns");
      try { rec.stop(); } catch { /* already stopped */ }
      handleUtterance(finalText.trim(), "");
    }
  };
  rec.onerror = (event) => {
    const code = event.error || "";
    if (code === "not-allowed" || code === "service-not-allowed") {
      state.micDenied = true;
      noMic("Microphone is blocked for this page.");
    } else if (code === "network") {
      showNote("Listening needs a network connection.");
    } else if (code === "language-not-supported") {
      showNote("This language is not available here.");
    }
  };
  rec.onend = () => {
    if (state.rec === rec) state.rec = null;
    if (!state.turnOpen || state.phase !== "listening") return;
    state.restarts++;
    if (state.restarts > 40) { state.turnOpen = false; return; }
    setTimeout(() => {
      if (state.turnOpen && state.phase === "listening" && !state.rec) openRecognition();
    }, 200);
  };
  state.rec = rec;
  try { rec.start(); } catch { /* start while running: onend restarts */ }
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

// A decision word goes to the backend parser as is. Anything else during the
// "why" turn is the reason, so it is sent as a reason. The reviewer still judges it.
const DECISION = /\b(go|hold|ruko|ruk|rok|stop|no|widen|allow|block|load|ship|swap|mat|nahi|nahin|confirm|wait)\b/i;

async function handleUtterance(heard, tag) {
  if (!state.sessionId) return;
  stopListening();
  setYou(heard, "", tag);
  setPhase("checking");
  setStatus("Checking.");
  setMono("");
  const text = normalise(heard);
  const body = { text, artefact_sha256: state.boundSha };
  const sess = state.session || {};
  if (sess.state === "awaiting_decision" && !state.reviewerPassed && sess.alert_reason !== "health_spike" && !DECISION.test(text)) {
    body.scripted_intent = "reason";
  }
  let res;
  try {
    res = await api(`/api/v1/voice/${state.sessionId}/utterance`, { method: "POST", body: JSON.stringify(body) });
  } catch {
    res = { ok: false, status: 0, body: null };
  }
  if (!res.ok || !res.body) {
    setPhase("held");
    setStatus(res.status === 404 ? "This session is gone. Nothing ships." : "Gate unreachable. Nothing ships.", "red");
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
    if (rv.verdict === "pass") {
      state.reviewerPassed = true;
      setStatus("Reviewer passed.", "green");
      speakThenListen(copy("passed"));
      return;
    }
    if (rv.verdict === "escalate") {
      setPhase("held");
      speakThenListen(rv.question || "Escalated to a second approver.", { listen: false });
      setStatus("Escalated. Still held.", "amber");
      return;
    }
    setStatus("Reviewer asks again.", "amber");
    speakThenListen(rv.question || "Say the concrete change again.");
    return;
  }

  if (intent === "why") {
    setPhase("closed");
    setStatus(copy("saved"));
    speakThenListen(copy("saved"), { listen: false });
    return;
  }

  if (intent === "barge") {
    setPhase("held");
    setStatus(copy("stopped"), "amber");
    speakThenListen(copy("stopped"), { listen: false });
    mark("t4_ship_or_hold_ns");
    return;
  }

  if ((intent === "go" || intent === "widen") && r.accepted) {
    setFlap("BOUND", "green");
    setPhase("bound");
    toast(`Bound to ${short(state.boundSha)}`);
    setStatus(copy("shipping"), "green");
    await callTool(intent === "go" ? "ship" : "widen");
    return;
  }

  if (r.reason === "reviewer has not passed") {
    setStatus("Say why first.", "amber");
    speakThenListen("Say why this change is needed first.");
    return;
  }

  if ((intent === "go" || intent === "allow_once" || intent === "widen") && !r.accepted) {
    refuse(String(r.reason || "refused"), r);
    return;
  }

  if (intent === "hold" && r.accepted) {
    setPhase("held");
    setStatus(copy("held"), "amber");
    speakThenListen(copy("held"), { listen: false });
    mark("t4_ship_or_hold_ns");
    return;
  }

  if (r.reason === "session closed") {
    setPhase("closed");
    setStatus("This session is closed.");
    return;
  }

  if (intent === "unknown" || !intent) {
    setStatus("Not understood.", "amber");
    speakThenListen(copy("notUnderstood"));
    return;
  }

  // Anything else: say what the gate said, keep the turn open.
  setStatus(r.accepted ? "Recorded." : "Not accepted.", r.accepted ? "" : "amber");
  speakThenListen((state.session && state.session.prompt) || copy("notUnderstood"));
}

function refuse(reason, r = {}) {
  stopListening();
  setFlap("REFUSED", "red", true);
  setPhase("refused");
  const changed = /hash|changed|digest|mismatch|match/i.test(reason);
  const line = changed ? "Build changed after your yes." : `Refused: ${reason}.`;
  setStatus(line, "red");
  const bound = r.bound || state.boundSha;
  const now = r.recomputed || (state.gate && state.gate.recomputed_sha256) || "";
  if (changed && now && now !== bound) setMono(`said ${short(bound)}  now ${short(now)}`);
  speakThenListen(line, { listen: false, caption: changed ? "Refused. The build is not the one you heard." : "Refused." });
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
    setFlap("BOUND", "green");
    setPhase("done");
    const pct = b.rollout && typeof b.rollout.percent === "number" ? b.rollout.percent : null;
    const line = pct != null ? `Rollout started at ${pct}%.` : "Rollout started.";
    setStatus(line, "green");
    speakThenListen(line, { listen: false, caption: `Shipped ${short(b.artefact_sha256 || state.boundSha)}.` });
    return;
  }
  if (res.status === 0) return refuse("gate unreachable");
  refuse(String(b.reason || `status ${res.status}`), b);
}

/* ---------- websocket ---------- */

function openSocket() {
  closeSocket();
  if (!state.sessionId) return;
  const sid = state.sessionId;
  let ws;
  try { ws = new WebSocket(`${wsBase()}/ws/voice/${sid}`); } catch { return; }
  state.ws = ws;
  let pongs = 0, sawSession = false, acked = false;
  ws.onopen = () => { state.wsTries = 0; };
  ws.onmessage = (event) => {
    let m;
    try { m = JSON.parse(String(event.data)); } catch { return; }
    if (sid !== state.sessionId) return;
    switch (m.type) {
      case "session":
        sawSession = true;
        if (m.session) applySession(m.session);
        break;
      case "clock_ping":
        // Only the message types the backend knows. Unknown types are treated as speech there.
        ws.send(JSON.stringify({ type: "clock_pong", seq: m.seq, client_ts_ns: nowNs(), server_ns: m.server_ns }));
        pongs++;
        if (pongs >= 3 && sawSession && !acked) {
          acked = true;
          ws.send(JSON.stringify({ type: "alert_ack", session_id: sid, client_ts_ns: nowNs() }));
        }
        break;
      case "alert":
        onAlert(m);
        break;
      case "ask_why":
        onAskWhy(m);
        break;
      case "reviewer":
        readReviewerLabel(m);
        break;
      case "gate":
        if (m.gate) { state.gate = m.gate; readReviewerLabel(m.gate); renderHeader(); }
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

function applySession(s) {
  const prev = state.lastSessionState;
  state.session = { ...(state.session || {}), ...s };
  state.lastSessionState = s.state || "";
  if (typeof s.silence_remaining_s === "number") setRemaining(s.silence_remaining_s);
  else if (s.silence_remaining_s === null) setRemaining(null);
  readReviewerLabel(s);
  renderHeader();
  if (s.state === "closed" && prev && prev !== "closed" && ["paged", "speaking", "listening", "nomic"].includes(state.phase)) {
    stopListening();
    cancelSpeech();
    setPhase("closed");
    setGateLine(s.prompt || "This session is closed.");
    setStatus("");
  }
}

function onAlert(m) {
  const prompt = m.prompt || "Rollout errors jumped. Stay quiet to roll back. Do not widen.";
  if (typeof m.silence_remaining_s === "number") setRemaining(m.silence_remaining_s);
  state.silenceSent = false;
  state.session = { ...(state.session || {}), state: "awaiting_decision", alert_reason: m.reason || "health_spike", prompt };
  renderHeader();
  setYou("", "");
  setMono("");
  if (state.unlocked) speakThenListen(prompt);
  else { setGateLine(prompt); setPhase("paged"); }
}

function onAskWhy(m) {
  const prompt = m.prompt || "Why?";
  state.silenceSent = false;
  state.reviewerPassed = false;
  state.session = { ...(state.session || {}), state: "asking_why", prompt };
  refreshGate();
  setYou("", "");
  setMono("");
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
  stopListening();
  cancelSpeech();
  closeSocket();
  state.gate = g;
  state.gateId = g.id;
  state.sessionId = g.session_id;
  state.session = g.session || null;
  state.boundSha = g.artefact_sha256 || "";
  state.reviewerPassed = Boolean(g.session && g.review_record && g.review_record.reviewer && g.review_record.reviewer.verdict === "pass");
  state.silenceSent = false;
  state.marks = new Set();
  state.lastSessionState = (g.session && g.session.state) || "";
  state.lastGateStatus = g.status || "";
  state.wsTries = 0;
  setRemaining(g.session ? g.session.silence_remaining_s : null);
  readReviewerLabel(g);
  renderHeader();
  setYou("", "");
  setMono("");
  showNote("");
  el.typed.hidden = !HARNESS;
  setGateLine((g.session && g.session.prompt) || "A release is held for you.");
  setStatus("");
  setPhase("paged");
  openSocket();
}

function goIdle() {
  stopListening();
  cancelSpeech();
  closeSocket();
  Object.assign(state, { gate: null, gateId: "", sessionId: "", session: null, boundSha: "", reviewerPassed: false });
  setRemaining(null);
  renderHeader();
  setYou("", "");
  setMono("");
  setGateLine("No gate waiting.");
  setStatus("");
  el.typed.hidden = true;
  setPhase("idle");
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

async function poll() {
  try {
    const r = await api("/api/v1/gates");
    if (!r.ok || !r.body) throw new Error("gates");
    if (state.phase === "idle") setStatus("");
    const gates = Array.isArray(r.body.gates) ? r.body.gates : [];
    const next = pickGate(gates);
    const mine = state.gateId ? gates.find((g) => g.id === state.gateId) : null;
    // Leave a final line on screen for a few seconds before moving to the next gate.
    const settled = state.phase === "idle" || (SETTLED.includes(state.phase) && performance.now() - state.settledAt > 5000);
    const jump = next && urgent(next) && !(mine && urgent(mine));
    if (next && next.id !== state.gateId && (settled || jump || !mine)) {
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
    } else if (!next && !mine && state.gateId) {
      goIdle();
    } else if (!next && state.phase === "idle") {
      renderHeader();
    }
  } catch {
    if (state.phase === "idle") setStatus("Gate unreachable. Nothing will be released.", "red");
  }
}

async function loadHealth() {
  try {
    const r = await api("/api/v1/health");
    if (r.ok && r.body) {
      state.health = r.body;
      readReviewerLabel(r.body);
      renderChips();
    }
  } catch { /* chips stay empty until the API answers */ }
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
      state.unlocked = true;
      const prompt = (state.session && state.session.prompt) || el.gateLine.textContent;
      // Speak inside the tap so the browser counts it as user-started audio.
      speakThenListen(prompt);
      if (Recognition) unlockMic();
      break;
    }
    case "speaking":
      // Only stops this phone's speech. The backend barge_in closes the session, so it is not sent here.
      cancelSpeech();
      startListening();
      break;
    case "listening":
    case "nomic":
      handleUtterance("hold", "tapped");
      break;
    default:
      break;
  }
});

document.querySelectorAll(".lang button").forEach((btn) => {
  btn.addEventListener("click", () => {
    state.lang = btn.dataset.lang === "hi" ? "hi" : "en";
    saveLang(state.lang);
    syncLang();
    if (state.phase === "listening") startListening();
  });
});

function syncLang() {
  document.querySelectorAll(".lang button").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.lang === state.lang));
  });
  document.documentElement.lang = state.lang === "hi" ? "hi-IN" : "en-IN";
}

el.typed.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = el.typedInput.value.trim();
  if (!text || !state.sessionId || state.phase === "checking") return;
  el.typedInput.value = "";
  cancelSpeech();
  handleUtterance(text, "typed");
});

/* ---------- start ---------- */

syncLang();
setFlap("IDLE", "idle");
setPhase("idle");
if (!Recognition) showNote("This browser cannot listen. Use Chrome on Android.");
loadHealth();
poll();
setInterval(poll, POLL_MS);
setInterval(tickSilence, 250);
setInterval(loadHealth, 30000);
