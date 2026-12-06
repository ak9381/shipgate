/* The approver phone, on this laptop. The real /phone page sits in an iframe (same origin), so desktop
   Chrome's mic works. The typed field is always visible: a typed answer goes through the phone page's own
   typed form, so the phone makes the release call exactly as it does for speech. Typed answers are labelled
   typed in the audit. Closing the panel never changes the gate. */

import { useEffect, useImperativeHandle, useMemo, useRef, useState, type FormEvent, type Ref, type RefObject } from "react";
import { apiUrl, postJson } from "./api";
import { goBound, lastReviewerVerdict, type Gate } from "./derive";
import { Icon } from "./icons";
import { qrPath } from "./qr";

export type PanelHandle = {
  /* Press the phone's first action (Hear why) when it is waiting for it. Returns true when pressed. */
  startCall: () => boolean;
  focusHeading: () => void;
};

/* Runs before the phone page's release call, so a test can change one bit after the yes. */
export type BeforeRelease = (gateId: string) => Promise<void>;

/* /phone?gate=<id> answers only this gate: the panel and the QR code never reach another visitor's call. */
function phonePath(gateId?: string | null): string {
  return apiUrl(gateId ? `/phone?gate=${encodeURIComponent(gateId)}` : "/phone");
}

function phoneUrl(gateId?: string | null): string {
  const base = phonePath(gateId);
  return base.startsWith("http") ? base : `${window.location.origin}${base}`;
}

function Qr({ text }: { text: string }) {
  const code = useMemo(() => {
    try {
      return qrPath(text);
    } catch {
      return null;
    }
  }, [text]);
  if (!code) return null;
  return (
    <svg className="pp-qr" viewBox={`0 0 ${code.size} ${code.size}`} role="img" aria-label={`QR code for ${text}`} shapeRendering="crispEdges">
      <rect width={code.size} height={code.size} fill="#ffffff" />
      <path d={code.path} fill="#0d1419" />
    </svg>
  );
}

type FrameWindow = Window & { fetch: typeof fetch; __shipgateWrapped?: boolean };
type Spoken = { accepted?: boolean; reason?: string; intent?: string; detail?: unknown } | null;
type Note = { text: string; bad: boolean; checking?: boolean };

/* What the gate said back to a typed line. A refusal (accepted false, or an HTTP error body with a detail) is
   shown in the gate's own words, never as "sent". */
function noteFor(text: string, result: Spoken, viaPhone: boolean): Note {
  if (result && result.accepted === false && /still checking/i.test(String(result.reason ?? ""))) {
    return { text: "Still checking. Say go again in a moment.", bad: true, checking: true };
  }
  if (result && typeof result.detail === "string" && result.detail) {
    return { text: `Not taken: ${result.detail}`, bad: true };
  }
  if (result && result.accepted === false) {
    return { text: `Not taken${result.reason ? `: ${result.reason}` : ""}. Nothing moved.`, bad: true };
  }
  return { text: viaPhone ? `Sent as typed: “${text}”.` : `Sent as typed: “${text}”. The phone makes the release call after a go.`, bad: false };
}

const TYPING_EVERY_MS = 2000;

export function PhonePanel({
  open,
  gate,
  qrOpen,
  onClose,
  beforeRelease,
  handle,
  needsPhone = false,
}: {
  open: boolean;
  /* A CI gate while pairing is on and this laptop is not paired: only the paired phone can answer it. */
  needsPhone?: boolean;
  gate: Gate | null;
  qrOpen: boolean;
  onClose: () => void;
  beforeRelease: RefObject<BeforeRelease | null>;
  handle: Ref<PanelHandle>;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const head = useRef<HTMLHeadingElement>(null);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<Note | null>(null);
  /* The phone page's answer to the next typed line, read from its own fetch (same origin). */
  const waiter = useRef<((result: Spoken) => void) | null>(null);
  const lastTyping = useRef(0);

  function frameDoc(): Document | null {
    try {
      return frame.current?.contentDocument ?? null;
    } catch {
      return null;
    }
  }

  /* Same origin: wrap the phone page's fetch once so an armed one-bit test lands after the yes and before the release call. */
  function wrapFetch() {
    try {
      const win = frame.current?.contentWindow as FrameWindow | null;
      if (!win || win.__shipgateWrapped) return;
      const original = win.fetch.bind(win);
      win.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
        const match = /\/api\/v1\/gates\/([^/]+)\/tools\/ship$/.exec(url);
        const hook = beforeRelease.current;
        if (match && hook) {
          try {
            await hook(decodeURIComponent(match[1]));
          } catch {
            /* The test is best effort; the release call still goes to the gate, which decides. */
          }
        }
        const response = await original(input, init);
        if (/\/api\/v1\/voice\/[^/]+\/utterance$/.test(url) && waiter.current) {
          const resolve = waiter.current;
          waiter.current = null;
          response
            .clone()
            .json()
            .then((body: Spoken) => resolve(body), () => resolve(null));
        }
        return response;
      };
      win.__shipgateWrapped = true;
      /* One typed field only: the panel's own. The phone page's keyboard key and typed form stay hidden here;
         the panel still submits through that form, so the phone makes the release call as it does for speech. */
      const doc = win.document;
      if (!doc.getElementById("sg-panel-style")) {
        const style = doc.createElement("style");
        style.id = "sg-panel-style";
        style.textContent = "#kbd, #typed { display: none !important; }";
        doc.head.appendChild(style);
      }
    } catch {
      /* Cross origin: no test hook. The one-bit test then reports honestly when it landed. */
    }
  }

  useImperativeHandle(handle, () => ({
    startCall() {
      if (navigator.webdriver) return false;
      const doc = frameDoc();
      const app = doc?.getElementById("app");
      const primary = doc?.getElementById("primary") as HTMLButtonElement | null;
      if (!app || !primary || app.dataset.phase !== "paged" || primary.disabled) return false;
      primary.click();
      return true;
    },
    focusHeading() {
      head.current?.focus();
    },
  }));

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const sessionOpen = Boolean(gate?.session_id && gate.session?.state !== "closed");
  const canType = sessionOpen && !needsPhone;

  async function send(event: FormEvent) {
    event.preventDefault();
    const text = typed.trim();
    if (!text || !gate?.session_id || needsPhone) return;
    setBusy(true);
    setNote(null);
    /* First choice: the phone page's own typed form, so the phone makes the release call after a go. */
    const doc = frameDoc();
    const form = doc?.getElementById("typed") as HTMLFormElement | null;
    const input = doc?.getElementById("typedInput") as HTMLInputElement | null;
    const phase = doc?.getElementById("app")?.dataset.phase ?? "";
    if (form && input && ["held", "refused", "closed", "done", "bound", "checking"].includes(phase)) {
      /* The phone is still on the last call's final screen. Sending now would answer that call, not this one. */
      setNote({ text: "The phone panel is switching to this call. Send again in a moment.", bad: true });
      setBusy(false);
      return;
    }
    if (form && input && phase && phase !== "idle") {
      const answered = new Promise<Spoken>((resolve) => {
        waiter.current = resolve;
        window.setTimeout(() => resolve(null), 4000);
      });
      input.value = text;
      form.requestSubmit();
      if (input.value === "") {
        setTyped("");
        const result = await answered;
        waiter.current = null;
        setNote(noteFor(text, result, true));
        setBusy(false);
        return;
      }
      waiter.current = null;
      input.value = "";
    }
    try {
      const result = await postJson<{ detail?: string; accepted?: boolean; reason?: string }>(`/api/v1/voice/${gate.session_id}/utterance`, {
        text,
        artefact_sha256: gate.artefact_sha256,
        channel: "typed",
      });
      if (result.ok) {
        setTyped("");
        setNote(noteFor(text, result.body, false));
      } else if (result.status === 429) setNote({ text: result.body?.detail || "Too many requests from this address. Wait a minute.", bad: true });
      else if (result.status === 401) setNote({ text: "Only the paired phone can answer this release. Nothing moved.", bad: true });
      else setNote({ text: result.status === 404 ? "This session is gone. Start another." : "The gate did not take it. Nothing moved.", bad: true });
    } catch {
      setNote({ text: "Gate unreachable. Nothing moved.", bad: true });
    } finally {
      setBusy(false);
    }
  }

  /* While someone types, tell the gate they are answering, so the silence countdown waits. Fire and forget. */
  function typing(value: string) {
    setTyped(value);
    const sid = gate?.session_id;
    if (!sid || !canType || !value.trim()) return;
    const at = Date.now();
    if (at - lastTyping.current < TYPING_EVERY_MS) return;
    lastTyping.current = at;
    void postJson(`/api/v1/voice/${encodeURIComponent(sid)}/activity`, { kind: "typing" }).catch(() => undefined);
  }

  /* After a "still checking" refusal: once the check lands, say what to do now. */
  let shownNote = note;
  if (note?.checking && gate && gate.verdict_pending !== true && !goBound(gate) && sessionOpen) {
    shownNote = lastReviewerVerdict(gate) === "pass" ? { text: "Check done. Say go now.", bad: false } : { text: "Check done. Say why it is needed, then go.", bad: false };
  }

  return (
    <section className="pp glass strong" role="dialog" aria-modal="false" aria-labelledby="pp-title" hidden={!open}>
      <header className="pp-head">
        <Icon name="phone" />
        <h2 id="pp-title" tabIndex={-1} ref={head}>
          Approver phone, on this laptop
        </h2>
        <button type="button" className="pp-x" onClick={onClose} aria-label="Close the phone panel. The gate does not change.">
          <Icon name="cross" size={14} />
        </button>
        <p className="pp-sub mono">same call as the phone · Esc closes</p>
      </header>
      {/* Only a selected gate loads the phone page: an unpinned page would pick up another visitor's ringing call. */}
      {gate?.id ? (
        <iframe ref={frame} className="pp-frame" src={phonePath(gate.id)} title="Approver phone page" allow="microphone; autoplay" onLoad={wrapFetch} />
      ) : (
        <div className="pp-frame pp-empty">
          <p>Start a release and its call shows here.</p>
        </div>
      )}
      <form className="pp-typed" onSubmit={send}>
        <label className="vh" htmlFor="pp-typed-input">
          Type your answer
        </label>
        <span className="pp-field">
          <Icon name="keys" />
          <input
            id="pp-typed-input"
            value={typed}
            onChange={(event) => typing(event.target.value)}
            placeholder="or type your answer"
            autoComplete="off"
            spellCheck={false}
            disabled={!canType}
            aria-describedby="pp-typed-note"
          />
        </span>
        <button type="submit" className="tonal" disabled={busy || !typed.trim() || !canType}>
          Send typed
        </button>
      </form>
      <p id="pp-typed-note" className={`pp-note${shownNote?.bad ? " is-bad" : ""}`} role={shownNote?.bad ? "alert" : undefined}>
        {shownNote?.text ??
          (needsPhone
            ? "A CI release needs the paired phone. This laptop is not paired: scan the code with that phone."
            : sessionOpen
              ? "Typed answers are labelled typed. Same rules as speech."
              : "No call is open right now.")}
      </p>
      <details className="pp-scan" open={qrOpen || needsPhone || undefined}>
        <summary>or scan a code with your phone</summary>
        <Qr text={phoneUrl(gate?.id)} />
        <a className="link mono" href={phonePath(gate?.id)} target="_blank" rel="noreferrer">
          {phoneUrl(gate?.id)}
        </a>
      </details>
    </section>
  );
}
