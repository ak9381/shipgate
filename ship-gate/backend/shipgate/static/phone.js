// Ship Gate phone page. Plain ES module, no build step.
// Two voice modes. Live: Gemini Live through the server relay at /ws/live/{session_id} (the phone holds
// no Google credential). Browser: the browser's own Web Speech API, which is not Gemini. Live is used only
// when /api/v1/health says live_enabled, and "Gemini" is shown only after the relay sends ready.
// Every failure holds: nothing here can release without the backend's go and hash check.

const $ = (id) => document.getElementById(id);
const el = {
  app: $("app"), chips: $("chips"), board: $("board"), flap: $("flap"),
  service: $("service"), digest: $("digest"), gateLine: $("gateLine"),
  youLine: $("youLine"), youFinal: $("youFinal"), youInterim: $("youInterim"), youTag: $("youTag"),
  statusLine: $("statusLine"), monoLine: $("monoLine"), toast: $("toast"),
  typed: $("typed"), typedInput: $("typedInput"), note: $("note"),
  orbLabel: $("orbLabel"), primary: $("primary"),
  honest: $("honest"), lang: $("lang"), langNote: $("langNote"),
  certLine: $("certLine"), certChip: $("certChip"), signalsNote: $("signalsNote"),
  runMode: $("runMode"), runNote: $("runNote"), runModel: $("runModel"), runTurn: $("runTurn"), runClock: $("runClock"),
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
  mode: "browser", // "browser" | "live"
  liveFailed: false, // relay refused or broke for this session: stay on browser speech
  acked: false, // alert_ack sent for this session (it starts the silence countdown on the server)
  // Decision signals timing for one listening turn (performance.now ms). Sent with the utterance.
  listenAt: 0,
  heardAt: 0,
  heardMarks: [],
  certBand: "",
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

const ORB = { speaking: "Speaking", listening: "Listening", checking: "Checking", connecting: "Connecting" };
const ORB_ANIM = { connecting: "checking" };

const SETTLED = ["idle", "held", "refused", "closed", "done"];
const OPEN_PHASES = ["paged", "connecting", "speaking", "listening", "nomic"];

function setPhase(phase) {
  if (SETTLED.includes(phase) && !SETTLED.includes(state.phase)) state.settledAt = performance.now();
  state.phase = phase;
  el.app.dataset.phase = phase;
  const orb = ORB[phase] ? (ORB_ANIM[phase] || phase) : "";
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
    case "connecting": b.textContent = "Connecting"; b.disabled = true; break;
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

function toast(text, tone = "") {
  clearTimeout(state.toastTimer);
  el.toast.hidden = false;
  el.toast.textContent = text;
  if (tone) el.toast.dataset.tone = tone; else delete el.toast.dataset.tone;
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

// Certainty band from the transparent rule, shown only after a reason was checked.
function renderCert() {
  const sig = state.gate && state.gate.signals;
  const fromGate = sig && sig.certainty && sig.certainty.n > 0 ? sig.certainty.band : "";
  const band = state.certBand || fromGate || "";
  const show = Boolean(state.gate) && ["low", "medium", "high"].includes(band);
  el.certLine.hidden = !show;
  el.certChip.textContent = show ? `certainty ${band}` : "";
  if (show) el.certChip.dataset.band = band; else delete el.certChip.dataset.band;
  el.signalsNote.hidden = !state.gate;
}

function renderHeader() {
  const g = state.gate;
  el.service.textContent = g ? (g.repo || g.package?.name || g.kind || "Release") : "No gate";
  el.digest.hidden = !g;
  el.digest.textContent = g ? short(state.boundSha || g.artefact_sha256) : "";
  flapFromGate();
  renderChips();
  renderCert();
  renderRunbar();
}

// One plain sentence for why it is held: the check's headline, else the tier reason. Never a rule id.
function plainLine(g = state.gate) {
  const text = String((g && (g.headline || (g.tier && g.tier.reason))) || "").trim();
  if (!text) return "";
  const s = text.charAt(0).toUpperCase() + text.slice(1);
  return /[.!?]$/.test(s) ? s : `${s}.`;
}

/* ---------- label bar: what is real on this screen. Derived from data, never hand-set. ---------- */

function renderRunbar() {
  const g = state.gate;
  const h = state.health || {};
  const liveRan = Boolean(g && g.live && g.live.succeeded);
  let mode = "NO GATE";
  let note = "";
  if (g) {
    const data = g.package_source && g.package_source.kind;
    if (data === "fixture") { mode = "REPLAY"; note = "fictional data"; }
    else if (liveRan) { mode = "REAL RUN"; note = data === "live" ? "live npm" : ""; }
    else { mode = "TEST RUN"; note = "no Gemini Live"; }
  }
  let model;
  if (state.mode === "live" && live.model) model = `Gemini Live · ${live.model}`;
  else if (liveRan && h.live_gemini) model = `Gemini Live · ${h.live_model || "model unknown"}`;
  else if (state.liveFailed) model = "Gemini Live failed · held";
  else {
    const label = (g && g.provider_label) || h.provider_label || "fake-LLM";
    model = /fake/i.test(label) ? "fake-LLM · not Gemini" : `${label} · not Live`;
  }
  el.runMode.textContent = mode;
  el.runMode.dataset.mode = mode.replace(" ", "-").toLowerCase();
  el.runNote.textContent = note;
  el.runModel.textContent = model;
  if (!g) { el.runTurn.textContent = ""; el.runClock.textContent = ""; return; }
  const events = Array.isArray(g.audit_events) ? g.audit_events : [];
  const turns = Number((g.live && g.live.turns) || 0)
    || events.filter((e) => ["voice.decision", "reviewer.verdict", "voice.why"].includes(e.kind)).length;
  el.runTurn.textContent = `turn ${turns}`;
  const start = Date.parse(g.created_at || "");
  if (Number.isNaN(start)) { el.runClock.textContent = ""; return; }
  const settled = SETTLED.includes(state.phase) || state.phase === "bound";
  const lastTs = events.length ? Date.parse(events[events.length - 1].ts || "") : NaN;
  const end = settled && !Number.isNaN(lastTs) ? lastTs : Date.now();
  const sec = Math.max(0, Math.round((end - start) / 1000));
  el.runClock.textContent = `run ${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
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
  const open = OPEN_PHASES.includes(state.phase);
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
  endLive("silence");
  stopListening();
  cancelSpeech();
  setRemaining(null);
  const why = state.session && state.session.state === "asking_why";
  setPhase("held");
  setStatus(why ? "No reason spoken. The stop stands." : "Silence held it.", "amber");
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
  // In Live mode Gemini is the only voice. Lines the phone authors are shown, never spoken by the browser.
  if (state.mode === "live") {
    if (live.ws) live.lockCaptions = true;
    setGateLine(shortenHashes(caption));
    setPhase(state.phase);
    return;
  }
  setGateLine(shortenHashes(caption));
  const token = ++state.speakToken;
  const after = () => {
    if (token !== state.speakToken) return;
    state.speakToken++;
    if (listen) { promptSpoken(); startListening(); }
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

async function handleUtterance(heard, tag, timing = null) {
  if (!state.sessionId) return;
  stopListening();
  setYou(heard, "", tag);
  setPhase("checking");
  setStatus("Checking.");
  setMono("");
  const text = normalise(heard);
  const body = { text, artefact_sha256: state.boundSha };
  if (timing) body.timing = timing;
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
    state.certBand = (rv.certainty && rv.certainty.band) || "";
    renderCert();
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
  speakThenListen(promptText() || copy("notUnderstood"));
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
  let line = "Speech by this browser. Not Gemini.";
  if (state.mode === "live") line = live.model ? `Voice: Gemini Live (${live.model})` : "Voice: connecting.";
  el.honest.textContent = line;
  syncLang();
  renderRunbar();
}

async function startLive() {
  const sid = state.sessionId;
  state.mode = "live";
  live.model = "";
  renderVoiceMode();
  setPhase("connecting");
  setStatus("");
  let ctx;
  try {
    ctx = new AudioContext({ latencyHint: "interactive" });
    live.ctx = ctx;
    ctx.resume().catch(() => {});
  } catch {
    return fallbackToBrowser("Live voice cannot start here. Using browser speech.");
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch (err) {
    if (err && (err.name === "NotAllowedError" || err.name === "SecurityError")) state.micDenied = true;
    return fallbackToBrowser(state.micDenied ? "Microphone is blocked for this page." : "No microphone. Using browser speech.");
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
    return fallbackToBrowser("Live voice cannot start here. Using browser speech.");
  }
  if (sid !== state.sessionId) return endLive("moved");
  openLiveSocket(sid);
}

function openLiveSocket(sid) {
  let ws;
  try { ws = new WebSocket(`${wsBase()}/ws/live/${sid}`); } catch {
    return fallbackToBrowser("Live voice unreachable. Using browser speech.");
  }
  ws.binaryType = "arraybuffer";
  live.ws = ws;
  live.ready = false;
  live.readyTimer = setTimeout(() => {
    if (live.ws === ws && !live.ready) fallbackToBrowser("Live voice did not answer. Using browser speech.");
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
    if (OPEN_PHASES.includes(state.phase)) fallbackToBrowser("Live voice dropped. Using browser speech.");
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
      break;
    case "tool":
      onLiveTool(m);
      break;
    case "relay_off":
      fallbackToBrowser("Live voice is off. Using browser speech.");
      break;
    case "error":
      if (m.code === "cap") fallbackToBrowser("Live voice limit reached. Using browser speech.");
      else fallbackToBrowser("Live voice failed. Using browser speech. Still held.");
      break;
    case "closed":
      if (m.reason === "end") break;
      if (OPEN_PHASES.includes(state.phase)) {
        fallbackToBrowser(m.reason === "time cap" ? "Live time cap reached. Using browser speech." : "Live voice closed. Using browser speech.");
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

// Called every 50 ms: notices when the gate's audio has drained, and feeds the orb.
function liveTick() {
  if (!live.ctx) { if (el.app.dataset.level != null) { delete el.app.dataset.level; el.app.style.removeProperty("--level"); } return; }
  const playing = live.sources.size > 0;
  if (playing && live.analyser) {
    const buf = new Float32Array(live.analyser.fftSize);
    live.analyser.getFloatTimeDomainData(buf);
    let sq = 0;
    for (let i = 0; i < buf.length; i++) sq += buf[i] * buf[i];
    live.outLevel = Math.min(1, Math.sqrt(sq / buf.length) * 5);
  } else live.outLevel = 0;
  if (live.gateSpoke && !playing && performance.now() - live.lastAudioAt > TURN_GAP_MS) onGateTurnEnd();
  if (state.phase !== "speaking" && state.phase !== "listening") {
    delete el.app.dataset.level;
    return;
  }
  const level = state.phase === "speaking" ? live.outLevel : live.inLevel;
  el.app.dataset.level = "";
  el.app.style.setProperty("--level", level.toFixed(2));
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
  setYou(live.youFinal, "");
}

function finishGateLine() {
  if (live.lastWho === "gate") live.lastWho = "gate-done";
}

const TOOL_OK = {
  submit_reason: () => "Reason sent to reviewer",
  say_go: () => `Go bound to ${short(state.boundSha)}`,
  hold: () => "Held. Nothing ships.",
  stop: () => "Stopped. Nothing ships.",
};

function onLiveTool(m) {
  const name = String(m.name || "");
  if (name === "get_hold_reasons" && m.accepted) return;
  if (!m.accepted) {
    const reason = String(m.reason || "refused").replace(/\.\s.*$/, "").replace(/\.$/, "");
    toast(`Refused: ${reason}`, "red");
    if (name === "say_go") mark("t3_decision_recognised_ns");
    return;
  }
  toast((TOOL_OK[name] || (() => name))(), name === "hold" || name === "stop" ? "amber" : "");
  if (name === "submit_reason") return;
  mark("t3_decision_recognised_ns");
  if (name === "say_go") {
    // The model cannot ship. The phone asks the ship tool, which re-hashes the bytes, exactly as in browser mode.
    setFlap("BOUND", "green");
    setPhase("bound");
    setStatus(copy("shipping"), "green");
    endLiveAfterTurn();
    callTool("ship");
    return;
  }
  setPhase("held");
  setStatus(copy(name === "stop" ? "stopped" : "held"), "amber");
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
  setPhase("held");
  setStatus(res.ok ? copy("held") : "Gate unreachable. Nothing ships.", res.ok ? "amber" : "red");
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
}

// Close the Live session. The model's name stays on the honesty line: that conversation was Gemini.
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

// The relay is off or broke. One line, browser speech from here on, and the gate stays held.
function fallbackToBrowser(line) {
  endLive("fallback");
  state.liveFailed = true;
  state.mode = "browser";
  live.model = "";
  renderVoiceMode();
  showNote(line);
  if (!OPEN_PHASES.includes(state.phase) || !state.sessionId) return;
  const sess = state.session || {};
  const say = state.reviewerPassed ? copy("passed") : (promptText() || el.gateLine.textContent);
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
  if (s.state === "closed" && prev && prev !== "closed" && OPEN_PHASES.includes(state.phase)) {
    endLive("session closed");
    stopListening();
    cancelSpeech();
    setPhase("closed");
    setGateLine(s.prompt || "This session is closed.");
    setStatus("");
  }
}

function onAlert(m) {
  leaveLiveForBrowser();
  const prompt = m.prompt_short || m.prompt || "Rollout errors jumped. Stay quiet to roll back. Do not widen.";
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
  leaveLiveForBrowser();
  const prompt = m.prompt_short || m.prompt || "Why?";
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
  endLive("new gate");
  state.mode = "browser";
  state.liveFailed = false;
  state.acked = false;
  live.model = "";
  renderVoiceMode();
  stopListening();
  cancelSpeech();
  closeSocket();
  state.gate = g;
  state.gateId = g.id;
  state.sessionId = g.session_id;
  state.session = g.session || null;
  state.boundSha = g.artefact_sha256 || "";
  state.reviewerPassed = Boolean(g.session && g.review_record && g.review_record.reviewer && g.review_record.reviewer.verdict === "pass");
  state.certBand = "";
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
  setGateLine(plainLine(g) || promptText() || "A release is held for you.");
  setStatus("");
  setPhase("paged");
  openSocket();
}

function goIdle() {
  endLive("idle");
  stopListening();
  cancelSpeech();
  closeSocket();
  Object.assign(state, { gate: null, gateId: "", sessionId: "", session: null, boundSha: "", reviewerPassed: false, certBand: "" });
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
      renderVoiceMode();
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
      if (liveWanted()) {
        // AudioContext and getUserMedia start inside the tap so the browser counts them as user-started.
        startLive();
        break;
      }
      // Speak inside the tap so the browser counts it as user-started audio. The caption stays the plain why.
      speakThenListen(promptText() || el.gateLine.textContent, { caption: plainLine() || promptText() || el.gateLine.textContent });
      if (Recognition) unlockMic();
      break;
    }
    case "speaking":
      // Stops this phone's speech only. The session stays open; the server records the tap.
      sendStopSpeaking();
      if (state.mode === "live" && live.ws) { liveInterrupt(); break; }
      cancelSpeech();
      promptSpoken(); // the person heard enough to cut in: the silence countdown starts now
      startListening();
      break;
    case "listening":
    case "nomic":
      if (state.mode === "live" && live.ws) { liveHold(); break; }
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
  const liveOn = state.mode === "live" && Boolean(live.model);
  document.querySelectorAll(".lang button").forEach((b) => {
    b.setAttribute("aria-pressed", String(!liveOn && b.dataset.lang === state.lang));
    b.disabled = liveOn;
  });
  el.lang.dataset.off = String(liveOn);
  el.langNote.hidden = !liveOn;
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
renderVoiceMode();
setFlap("IDLE", "idle");
setPhase("idle");
if (!Recognition) showNote("This browser cannot listen. Use Chrome on Android.");
loadHealth();
poll();
setInterval(poll, POLL_MS);
setInterval(tickSilence, 250);
setInterval(loadHealth, 30000);
setInterval(liveTick, 50);
setInterval(renderRunbar, 1000);
addEventListener("pagehide", () => endLive("leave"));
if (HARNESS) window.__shipgatePhone = { state, live: () => ({ ...live, sources: live.sources.size }) };
