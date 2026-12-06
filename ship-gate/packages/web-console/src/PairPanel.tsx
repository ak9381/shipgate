/* Pair a phone from the console. The owner types the approver's GitHub handle and the owner key; this browser
   signs one request with WebCrypto and the server answers with a 6-digit code (10 minutes, one use). The key
   lives only in the field until the request is signed, then it is cleared. It is never sent or stored. */

import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { apiUrl } from "./api";
import { Icon } from "./icons";
import { countdown, requestPairCode } from "./pair";
import { qrPath } from "./qr";

type Issued = { code: string; principal: string; until: number };

function phonePageUrl(): string {
  const base = apiUrl("/phone");
  return base.startsWith("http") ? base : `${window.location.origin}${base}`;
}

export function PairQr({ text }: { text: string }) {
  const code = useMemo(() => {
    try {
      return qrPath(text);
    } catch {
      return null;
    }
  }, [text]);
  if (!code) return null;
  return (
    <svg className="pair-qr" viewBox={`0 0 ${code.size} ${code.size}`} role="img" aria-label={`QR code that opens ${text}`} shapeRendering="crispEdges">
      <rect width={code.size} height={code.size} fill="#ffffff" />
      <path d={code.path} fill="#0d1419" />
    </svg>
  );
}

export function PairPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const dialog = useRef<HTMLDivElement>(null);
  const first = useRef<HTMLInputElement>(null);
  const out = useRef<HTMLElement>(null);
  const [handle, setHandle] = useState("");
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [issued, setIssued] = useState<Issued | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const url = phonePageUrl();

  /* On close: drop the key and any code from state. */
  useEffect(() => {
    if (open) {
      window.setTimeout(() => first.current?.focus(), 0);
      return;
    }
    setKey("");
    setIssued(null);
    setError(null);
    setBusy(false);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onClose();
        return;
      }
      /* Keep Tab inside the dialog. */
      if (event.key !== "Tab" || !dialog.current) return;
      const items = Array.from(dialog.current.querySelectorAll<HTMLElement>("button:not(:disabled), input:not(:disabled), a[href]"));
      if (!items.length) return;
      const head = items[0];
      const tail = items[items.length - 1];
      if (event.shiftKey && document.activeElement === head) {
        event.preventDefault();
        tail.focus();
      } else if (!event.shiftKey && document.activeElement === tail) {
        event.preventDefault();
        head.focus();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [open, onClose]);

  /* The form folds away once a code shows; focus follows to the code, and back to the form for another. */
  const hasCode = Boolean(issued);
  useEffect(() => {
    if (!open) return;
    window.setTimeout(() => (hasCode ? out.current?.focus() : first.current?.focus()), 0);
  }, [hasCode, open]);

  useEffect(() => {
    if (!issued) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [issued]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    setIssued(null);
    try {
      const result = await requestPairCode(apiUrl("/api/v1/devices/code"), handle, key);
      if (result.ok) {
        const at = Date.now();
        setNow(at);
        setIssued({ code: result.code, principal: result.principal, until: at + result.expiresInS * 1000 });
      } else {
        setError(result.message);
      }
    } finally {
      setKey("");
      setBusy(false);
    }
  }

  if (!open) return null;

  const left = issued ? (issued.until - now) / 1000 : 0;
  const expired = Boolean(issued) && left <= 0;

  return (
    <div className="pair-scrim" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <div ref={dialog} className="pair glass strong" role="dialog" aria-modal="true" aria-labelledby="pair-title" aria-describedby="pair-sub">
        <header className="pair-head">
          <Icon name="phone" />
          <h2 id="pair-title">Pair a phone</h2>
          <button type="button" className="pp-x" onClick={onClose} aria-label="Close. Esc also closes.">
            <Icon name="cross" size={14} />
          </button>
          <p id="pair-sub" className="pair-sub">
            Get a one-time code for an approver's phone.
          </p>
          <p className="pair-judge">
            Only the gate's owner has this key. Judging? You do not need it:{" "}
            <a className="link" href="#/demo" onClick={onClose}>
              the chai-shop demo
            </a>{" "}
            runs without a phone.
          </p>
        </header>

        {issued ? null : (
        <form className="pair-form" onSubmit={submit}>
          <label className="pair-label" htmlFor="pair-handle">
            GitHub handle of the approver
            <span className="pair-hint">as in CODEOWNERS</span>
          </label>
          <input
            id="pair-handle"
            ref={first}
            className="pair-input mono"
            value={handle}
            onChange={(event) => setHandle(event.target.value)}
            placeholder="@octocat"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            required
          />
          <label className="pair-label" htmlFor="pair-key">
            Owner key <span className="mono">(SHIPGATE_DEVICE_KEY)</span>
          </label>
          <input
            id="pair-key"
            className="pair-input mono"
            type="password"
            value={key}
            onChange={(event) => setKey(event.target.value)}
            autoComplete="off"
            spellCheck={false}
            required
            aria-describedby="pair-key-note"
          />
          <p id="pair-key-note" className="pair-note">
            Used only in this browser to sign the request. Never sent or stored.
          </p>
          <button type="submit" className="solid" disabled={busy || !handle.trim() || !key.trim()}>
            {busy ? "Signing…" : "Get pairing code"}
          </button>
          {error ? (
            <p className="pair-error" role="alert">
              {error}
            </p>
          ) : null}
        </form>
        )}

        {issued ? (
          <section ref={out} tabIndex={-1} className="pair-out" aria-label="Pairing code">
            <div className="pair-codebox">
              <p className="pair-for">
                Code for <b className="mono">@{issued.principal}</b>
              </p>
              <p className={`pair-code mono${expired ? " is-expired" : ""}`} aria-live="polite">
                {issued.code.slice(0, 3)}
                <span aria-hidden="true"> </span>
                {issued.code.slice(3)}
              </p>
              <p className="pair-timer mono" aria-live="off">
                {expired ? "Expired. Get a new code." : `${countdown(left)} left`}
              </p>
            </div>
            <div className="pair-scan">
              <PairQr text={url} />
              <a className="link mono pair-url" href={url} target="_blank" rel="noreferrer">
                {url.replace(/^https?:\/\//, "")}
              </a>
            </div>
            <ol className="pair-steps">
              <li>1. Open the phone page (scan the QR).</li>
              <li>2. Type this code into Pair this phone.</li>
              <li className="pair-fine">Code works once, for 10 minutes.</li>
            </ol>
            <button type="button" className="tonal pair-again" onClick={() => setIssued(null)}>
              Get another code
            </button>
          </section>
        ) : null}
      </div>
    </div>
  );
}
