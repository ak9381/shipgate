/* "Try it": a five step guided tour for a judge on a laptop. Each step completes from real gate state,
   never from a timer. The phone page sits beside the board in an iframe (same origin), so desktop
   Chrome's mic works. A typed answer is a fallback, labelled typed in the audit; it goes through the
   same gate rules and cannot release anything: the release step stays with the phone's ship call. */

import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { apiUrl, postJson, type Health } from "./api";
import { flapFor, goBound, type AuditEvent, type Gate } from "./derive";
import { qrPath } from "./qr";

export type FlipResult = { ok: boolean; status: number; text: string };

type Saved = { step: number; gateId: string | null; testGateId: string | null; done: boolean[] };

const KEY = "shipgate-tour";
const STEPS = ["Start a release", "The phone call", "A bare “go”", "Reason, then “go”", "Flip one bit"] as const;
const FRESH: Saved = { step: 0, gateId: null, testGateId: null, done: [false, false, false, false, false] };

function load(): Saved {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (!raw) return FRESH;
    const parsed = JSON.parse(raw) as Partial<Saved>;
    const done = Array.isArray(parsed.done) && parsed.done.length === 5 ? parsed.done.map(Boolean) : FRESH.done;
    const step = typeof parsed.step === "number" && parsed.step >= 0 && parsed.step <= 5 ? parsed.step : 0;
    return { step, gateId: parsed.gateId ?? null, testGateId: parsed.testGateId ?? null, done };
  } catch {
    return FRESH;
  }
}

function save(state: Saved) {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(state));
  } catch {
    /* Resume is a convenience only. */
  }
}

function events(gate: Gate | null | undefined): AuditEvent[] {
  return Array.isArray(gate?.audit_events) ? gate.audit_events : [];
}

function body(event: AuditEvent): Record<string, unknown> {
  return event.payload && typeof event.payload === "object" ? event.payload : {};
}

const has = (gate: Gate | null | undefined, kind: string) => events(gate).some((event) => event.kind === kind);

function phoneSpoke(gate: Gate | null | undefined): boolean {
  return events(gate).some((event) => ["voice.prompt_spoken", "voice.decision", "reviewer.verdict", "live.opened"].includes(event.kind));
}

function bareGoRefused(gate: Gate | null | undefined): boolean {
  return events(gate).some(
    (event) => event.kind === "voice.decision" && body(event).accepted !== true && String(body(event).intent) === "go" && /reviewer/i.test(String(body(event).reason ?? "")),
  );
}

function flipRefused(gate: Gate | null | undefined): boolean {
  if (!gate || !has(gate, "fixture.bitflip")) return false;
  return flapFor(gate).word === "REFUSED";
}

function silenced(gate: Gate | null | undefined): boolean {
  return has(gate, "voice.silence");
}

function rolledOut(gate: Gate | null | undefined): boolean {
  return has(gate, "tool.go") || gate?.status === "rolling_out";
}

function lastReviewerQuestion(gate: Gate | null | undefined): string {
  const last = [...events(gate)].reverse().find((event) => event.kind === "reviewer.verdict");
  if (!last || body(last).verdict === "pass") return "";
  return String(body(last).question ?? "");
}

function packageName(gate: Gate | null | undefined, health: Health | null): string {
  const raw = gate?.package_source?.package || gate?.package || health?.demo_package || "this package";
  const at = raw.lastIndexOf("@");
  return at > 0 ? raw.slice(0, at) : raw;
}

function hasDemoKey(): boolean {
  try {
    return Boolean(window.sessionStorage.getItem("shipgate-demo-key"));
  } catch {
    return false;
  }
}

function phoneUrl(): string {
  const base = apiUrl("/phone");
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
    <svg className="tour-qr" viewBox={`0 0 ${code.size} ${code.size}`} role="img" aria-label={`QR code for ${text}`} shapeRendering="crispEdges">
      <rect width={code.size} height={code.size} fill="#e9eef2" />
      <path d={code.path} fill="#0a1013" />
    </svg>
  );
}

export function Tour({
  health,
  gates,
  loaded,
  detail,
  onClose,
  onOpenRelease,
  onFlip,
  onSelect,
  onShowView,
}: {
  health: Health | null;
  gates: Gate[];
  loaded: boolean;
  detail: Gate | null;
  onClose: () => void;
  onOpenRelease: () => Promise<string | null>;
  onFlip: (gateId: string) => Promise<FlipResult>;
  onSelect: (gateId: string) => void;
  onShowView: (view: "proof" | "judges") => void;
}) {
  const [saved, setSaved] = useState<Saved>(load);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ text: string; tone: "ok" | "bad" } | null>(null);
  const [typed, setTyped] = useState("");
  const [showTyped, setShowTyped] = useState(false);
  const [flipLocked, setFlipLocked] = useState(false);
  const headRef = useRef<HTMLHeadingElement>(null);

  const find = useCallback(
    (id: string | null) => {
      if (!id) return null;
      if (detail && detail.id === id) return detail;
      return gates.find((gate) => gate.id === id) ?? null;
    },
    [detail, gates],
  );
  const tourGate = find(saved.gateId);
  const testGate = find(saved.testGateId);
  /* Step five runs on a fresh gate when the first one already rolled out. */
  const activeGate = saved.step === 4 && testGate ? testGate : tourGate;
  const step = saved.step;

  const update = useCallback((patch: (current: Saved) => Saved) => {
    setSaved((current) => {
      const next = patch(current);
      save(next);
      return next;
    });
  }, []);

  /* A saved gate that the server no longer has (restart, fresh audit) restarts the tour. */
  useEffect(() => {
    if (loaded && saved.gateId && !tourGate) {
      update(() => FRESH);
    }
  }, [loaded, saved.gateId, tourGate, update]);

  /* Real gate state marks steps done. A done step stays done; the tour moves on by itself. */
  useEffect(() => {
    const flags = [
      Boolean(tourGate),
      phoneSpoke(tourGate),
      bareGoRefused(tourGate),
      Boolean(tourGate && goBound(tourGate)),
      flipRefused(tourGate) || flipRefused(testGate),
    ];
    update((current) => {
      const done = current.done.map((value, index) => value || flags[index]);
      const changed = done.some((value, index) => value !== current.done[index]);
      if (!changed) return current;
      let next = current.step;
      while (next < 5 && done[next]) next++;
      return { ...current, done, step: current.done[current.step] ? current.step : Math.max(current.step, next) };
    });
  }, [tourGate, testGate, update]);

  useEffect(() => {
    headRef.current?.focus();
    setNote(null);
    /* The highlighted target on the board for this step. CSS reads the attribute. */
    const target = ["start", "phone", "board", "board", "flip", "board"][Math.min(step, 5)];
    document.documentElement.dataset.tourStep = target;
    return () => {
      delete document.documentElement.dataset.tourStep;
    };
  }, [step]);

  useEffect(() => {
    if (activeGate) onSelect(activeGate.id);
    // Select once per gate change, not on every poll.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeGate?.id]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function startRelease(forTest: boolean) {
    setBusy(true);
    setNote(null);
    const id = await onOpenRelease();
    setBusy(false);
    if (!id) {
      setNote({ text: "The gate did not open. Nothing moved. Try again in a minute.", tone: "bad" });
      return;
    }
    update((current) =>
      forTest
        ? { ...current, testGateId: id }
        : { ...current, gateId: id, testGateId: null, done: [true, false, false, false, false], step: current.step === 0 ? 1 : current.step },
    );
  }

  async function flip() {
    if (!activeGate) return;
    setBusy(true);
    const result = await onFlip(activeGate.id);
    setBusy(false);
    if (!result.ok && (result.status === 403 || result.status === 404 || result.status === 401)) setFlipLocked(true);
    setNote({ text: result.text, tone: result.ok ? "ok" : "bad" });
  }

  async function sendTyped(event: FormEvent) {
    event.preventDefault();
    const text = typed.trim();
    const gate = activeGate;
    if (!text || !gate?.session_id) return;
    setBusy(true);
    try {
      const result = await postJson<{ accepted?: boolean; intent?: string; reason?: string; detail?: string }>(
        `/api/v1/voice/${gate.session_id}/utterance`,
        { text, artefact_sha256: gate.artefact_sha256, channel: "typed" },
      );
      if (result.ok) {
        setTyped("");
        setNote({ text: `Sent as typed: “${text}”.`, tone: "ok" });
      } else if (result.status === 429) {
        setNote({ text: result.body?.detail || "Too many requests from this address. Wait a minute.", tone: "bad" });
      } else {
        setNote({ text: result.status === 404 ? "This session is gone. Start again." : "The gate did not take it. Nothing moved.", tone: "bad" });
      }
    } catch {
      setNote({ text: "Gate API unreachable. Nothing moved.", tone: "bad" });
    } finally {
      setBusy(false);
    }
  }

  function goTo(index: number) {
    update((current) => ({ ...current, step: Math.min(Math.max(index, 0), 5) }));
  }

  function restart() {
    update(() => FRESH);
    setFlipLocked(false);
  }

  const live = health?.registry_live === true;
  const pkg = packageName(tourGate, health);
  const keyNeeded = health?.limits?.fixture_flip_needs_demo_key === true && !hasDemoKey();
  const flipOff = flipLocked || keyNeeded || health?.fixture_mutation_enabled !== true;
  const sessionOpen = Boolean(activeGate?.session_id && activeGate.session?.state !== "closed");
  const stuckSilent = step >= 2 && step <= 3 && silenced(tourGate) && !saved.done[3];
  const needFresh = step === 4 && !testGate && rolledOut(tourGate);
  const question = step === 3 ? lastReviewerQuestion(tourGate) : "";
  const reviewer = health?.reviewer_label || "";
  const fakeReviewer = /fake|not gemini/i.test(reviewer);
  const finished = step >= 5;

  const lines: { line: string; label: string; labelKind: "live" | "fixture" | "test" }[] = [
    {
      line: live ? `Open a held release of ${pkg}, read live from npm.` : `Open a held release of ${pkg}.`,
      label: live ? "live npm read" : "fixture data",
      labelKind: live ? "live" : "fixture",
    },
    {
      line: "Start the call on the phone and allow the mic. Chrome on a laptop works too.",
      label: health?.live_enabled ? "Gemini Live when it connects" : "browser speech, not Gemini Live",
      labelKind: health?.live_enabled ? "live" : "fixture",
    },
    { line: "Say just “go”. No reason yet. The check refuses it.", label: "real gate rule", labelKind: "live" },
    {
      line: "Say why you need it, then say “go”. The board flips to BOUND.",
      label: fakeReviewer ? "fake reviewer, not Gemini" : reviewer || "reviewer",
      labelKind: fakeReviewer ? "fixture" : "live",
    },
    {
      line: needFresh ? "That build already rolled out. Open a fresh one: give the reason, flip one bit, then say “go”." : "Flip one bit of the build, then say “go” again. It must be refused.",
      label: "test control, prepared fixture",
      labelKind: "test",
    },
  ];
  const current = finished ? null : lines[step];

  return (
    <aside className="tour" aria-labelledby="tour-title">
      <div className="tour-card glass strong sm">
      <div className="tour-top">
        <h2 id="tour-title" className="tour-title" tabIndex={-1} ref={headRef}>
          {finished ? "Done" : `Try it · ${step + 1} of 5`}
        </h2>
        <button type="button" className="tour-x" onClick={onClose} aria-label="Close the tour (Esc). Progress is kept.">
          Close
        </button>
      </div>

      <ol className="tour-steps">
        {STEPS.map((name, index) => (
          <li key={name}>
            <button
              type="button"
              className={`tour-step${index === step ? " is-current" : ""}${saved.done[index] ? " is-done" : ""}`}
              aria-current={index === step ? "step" : undefined}
              onClick={() => goTo(index)}
            >
              <span className="tour-num mono" aria-hidden="true">
                {saved.done[index] ? (
                  <svg viewBox="0 0 12 12" width="12" height="12">
                    <path d="M2 6.5 5 9.2 10 3" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                ) : (
                  index + 1
                )}
              </span>
              <span>{name}</span>
              {saved.done[index] ? <span className="sr-only"> (done)</span> : null}
            </button>
          </li>
        ))}
      </ol>

      {current ? (
        <section className="tour-body" aria-live="polite">
          <p className="tour-line">{current.line}</p>
          <p className="tour-label">
            <span className={`tour-chip tour-chip-${current.labelKind} mono`}>{current.label}</span>
          </p>

          {step === 0 ? (
            <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void startRelease(false)}>
              {busy ? "Opening…" : "Start a release"}
            </button>
          ) : null}

          {step === 3 && !question ? (
            <p className="tour-hint">
              For example: <q>We need {pkg} for this release. Its install script runs at install time, and I accept the risk.</q>
            </p>
          ) : null}
          {question ? (
            <p className="tour-hint">
              Reviewer asks: <q>{question}</q>
            </p>
          ) : null}

          {stuckSilent ? (
            <div className="tour-stuck">
              <p>Silence kept it held. That is the safe default.</p>
              <button type="button" className="btn btn-quiet btn-small" disabled={busy} onClick={() => void startRelease(false)}>
                Start again
              </button>
            </div>
          ) : null}

          {step === 4 ? (
            <div className="tour-actions">
              {needFresh ? (
                <button type="button" className="btn btn-quiet btn-small" disabled={busy} onClick={() => void startRelease(true)}>
                  Open a fresh release
                </button>
              ) : null}
              {flipOff ? (
                <p className="tour-locked">Owner-only on the public link; watch the video.</p>
              ) : (
                <button type="button" className="btn btn-fixture btn-small" disabled={busy || !activeGate || needFresh} onClick={() => void flip()}>
                  Flip one bit (test)
                </button>
              )}
            </div>
          ) : null}

          {note ? <p className={`tour-note${note.tone === "bad" ? " is-bad" : ""}`}>{note.text}</p> : null}
        </section>
      ) : (
        <section className="tour-body" aria-live="polite">
          <p className="tour-line">A bare “go” was refused, a reason bound the yes to one build, and one changed bit was refused. Every step is in the audit chain.</p>
          <div className="tour-actions">
            <button type="button" className="btn btn-quiet btn-small" onClick={() => onShowView("proof")}>
              See the proof
            </button>
            <button type="button" className="btn btn-quiet btn-small" onClick={() => onShowView("judges")}>
              Judges’ asks
            </button>
            <button type="button" className="btn btn-quiet btn-small" onClick={restart}>
              Start over
            </button>
          </div>
        </section>
      )}

      {step >= 1 && step <= 4 ? (
        <div className="tour-typed">
          {showTyped ? (
            <form onSubmit={sendTyped}>
              <label className="tour-typed-label" htmlFor="tour-typed">
                Type instead <span className="tour-chip tour-chip-test mono">labelled typed</span>
              </label>
              <div className="tour-typed-row">
                <input
                  id="tour-typed"
                  className="release-input mono"
                  value={typed}
                  onChange={(event) => setTyped(event.target.value)}
                  placeholder={step === 3 ? "your reason, then send “go”" : "type “go”"}
                  autoComplete="off"
                  spellCheck={false}
                  disabled={!sessionOpen}
                />
                <button type="submit" className="btn btn-quiet btn-small" disabled={busy || !typed.trim() || !sessionOpen}>
                  Send typed
                </button>
              </div>
              <p className="tour-fine">Same gate rules as speech. Marked typed in the audit. It never releases a build.</p>
            </form>
          ) : (
            <button type="button" className="tour-link" onClick={() => setShowTyped(true)}>
              No mic? Type instead (labelled typed)
            </button>
          )}
        </div>
      ) : null}

      <div className="tour-nav">
        <button type="button" className="btn btn-quiet btn-small" disabled={step === 0} onClick={() => goTo(step - 1)}>
          Back
        </button>
        {finished ? null : (
          <button type="button" className="btn btn-quiet btn-small" onClick={() => goTo(step + 1)}>
            {saved.done[step] ? "Next" : "Skip"}
          </button>
        )}
      </div>
      </div>

      {step >= 1 && !finished ? (
        <section className="tour-phone glass" aria-label="Phone">
          <details className="tour-qr-box">
            <summary>Have a phone? Scan to answer there</summary>
            <Qr text={phoneUrl()} />
            <a className="link mono" href={apiUrl("/phone")} target="_blank" rel="noreferrer">
              {phoneUrl()}
            </a>
          </details>
          <iframe className="tour-frame" src={apiUrl("/phone")} title="Ship Gate phone page" allow="microphone; autoplay" />
        </section>
      ) : null}

    </aside>
  );
}
