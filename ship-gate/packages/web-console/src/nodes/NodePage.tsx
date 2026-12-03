/* The shell every card page shares: Back to canvas, a short path, the title with its state, what the step does,
   then what it found (left), why it held or passed and what happens next (right). Opening a page never changes the gate. */

import { useEffect, useRef, type ReactNode } from "react";
import { Icon } from "../icons";
import type { NState } from "../flow";

export type PathItem = { id: string; title: string };

const STATE_TONE: Record<NState, string> = { todo: "grey", run: "grey", ok: "sage", warn: "amber", held: "amber", no: "coral", skip: "grey" };

export function Chip({ state, word }: { state: NState; word: string }) {
  if (!word) return null;
  return (
    <span className={`pg-chip tn-${STATE_TONE[state]}`}>
      {state === "ok" ? <Icon name="check" size={12} width={2} /> : state === "no" ? <Icon name="cross" size={12} width={2} /> : <i className="nd-dot" aria-hidden="true" />}
      {word}
    </span>
  );
}

export type FactRow = { status?: NState; word?: string; name: string; line: ReactNode; time?: string; raw?: Record<string, unknown> | string | null };

/* Dense rows: verdict pill first, name, one line, time last. Each row opens to its raw facts. */
export function Rows({ rows, empty }: { rows: FactRow[]; empty: string }) {
  if (!rows.length) return <p className="pg-empty">{empty}</p>;
  return (
    <ul className="pg-rows">
      {rows.map((row, index) => {
        const head = (
          <>
            {row.status ? <Chip state={row.status} word={row.word ?? ""} /> : <span />}
            <span className="pg-name">{row.name}</span>
            <span className="pg-line">{row.line}</span>
            <span className="pg-time mono">{row.time ?? ""}</span>
          </>
        );
        return (
          <li key={index}>
            {row.raw ? (
              <details>
                <summary className="pg-row">{head}</summary>
                <pre className="pg-raw mono">{typeof row.raw === "string" ? row.raw : JSON.stringify(row.raw, null, 2)}</pre>
              </details>
            ) : (
              <div className="pg-row">{head}</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export function NodePage({
  notice,
  title,
  step,
  state,
  word,
  does,
  meta,
  path,
  found,
  foundTitle = "What it found",
  why,
  whyTitle = "Why it held or passed",
  next,
  nextLink,
  extra,
  wide,
  onBack,
}: {
  notice?: ReactNode;
  title: string;
  step: string;
  state: NState;
  word: string;
  does: string;
  meta: string;
  path: { prev?: PathItem; next?: PathItem };
  found: ReactNode;
  foundTitle?: string;
  why: ReactNode;
  whyTitle?: string;
  next: ReactNode;
  nextLink?: PathItem;
  extra?: ReactNode;
  wide?: boolean;
  onBack: () => void;
}) {
  const head = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    head.current?.focus({ preventScroll: true });
  }, [title]);
  return (
    <main className="pg" aria-labelledby="pg-title">
      <nav className="pg-nav" aria-label="Page path">
        <a
          className="pg-back"
          href="#/"
          onClick={(event) => {
            event.preventDefault();
            onBack();
          }}
        >
          <Icon name="back" />
          Back to canvas
        </a>
        <ol className="pg-path">
          {path.prev ? (
            <li>
              <a href={`#/node/${path.prev.id}`}>{path.prev.title}</a>
            </li>
          ) : null}
          <li aria-current="page">{title}</li>
          {path.next ? (
            <li>
              <a href={`#/node/${path.next.id}`}>{path.next.title}</a>
            </li>
          ) : null}
        </ol>
        <span className="pg-meta mono">{meta}</span>
      </nav>
      <header className="pg-head">
        <p className="pg-step">{step}</p>
        <div className="pg-titlerow">
          <h1 id="pg-title" tabIndex={-1} ref={head}>
            {title}
          </h1>
          <Chip state={state} word={word} />
        </div>
        <p className="pg-does">{does}</p>
        {notice}
      </header>
      <div className={`pg-cols${wide ? " is-wide" : ""}`}>
        <section className="pg-found glass strong" aria-labelledby="pg-found-title">
          <h2 id="pg-found-title" className="pg-h">
            {foundTitle}
          </h2>
          {found}
        </section>
        <div className="pg-side">
          <section className="glass strong pg-card" aria-labelledby="pg-why-title">
            <h2 id="pg-why-title" className="pg-h">
              {whyTitle}
            </h2>
            <div className="pg-prose">{why}</div>
          </section>
          <section className="glass strong pg-card" aria-labelledby="pg-next-title">
            <h2 id="pg-next-title" className="pg-h">
              What happens next
            </h2>
            <div className="pg-prose">{next}</div>
            {nextLink ? (
              <a className="link pg-nextlink" href={`#/node/${nextLink.id}`}>
                {nextLink.title}
                <Icon name="right" size={14} />
              </a>
            ) : null}
          </section>
          {extra}
        </div>
      </div>
    </main>
  );
}
