/* Setup: the front door for a bare URL. Three steps, each with a test that reads real data from
   GET /api/v1/setup/status. The live canvas link opens only when all three are green; "Skip to canvas"
   in the header is always there for visitors. The demo view is the same page, prefilled with chai-shop
   and read only. */

import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { apiUrl } from "./api";
import { Icon } from "./icons";
import { PairQr } from "./PairPanel";
import {
  POLL_FOR_MS,
  POLL_MS,
  UNREACHABLE,
  WAITING,
  cleanHandle,
  handleOk,
  readSetupStatus,
  repoOk,
  serviceOf,
  shortWhen,
  stateWord,
  toneOf,
  type Check,
  type Part,
  type SetupStatus,
} from "./setupApi";
import "./setup.css";

export const DEMO_HANDLE = "ak9381";
export const DEMO_REPO = "ak9381/chai-shop";
const DEMO_LINKS = {
  repo: "https://github.com/ak9381/chai-shop",
  workflow: "https://github.com/ak9381/chai-shop/blob/main/.github/workflows/release.yml",
  runs: "https://github.com/ak9381/chai-shop/actions/workflows/release.yml",
  run51: "https://github.com/ak9381/chai-shop/actions/runs/47617354468",
};
const EXAMPLES = "https://github.com/ak9381/shipgate/tree/main/ship-gate/examples";
const ACTION_PIN = "ak9381/shipgate/ship-gate/gate-action@c4d22e2cbf2b5e459d5ce32d7c233e43d1b52853";
const SAVED = "shipgate-setup";

type Checks = Record<Part, Check>;
const FRESH: Checks = { phone: WAITING, repo: WAITING, ci: WAITING };

function phonePageUrl(): string {
  const base = apiUrl("/phone");
  return base.startsWith("http") ? base : `${window.location.origin}${base}`;
}

function readSaved(): { handle: string; repo: string } {
  try {
    const raw = JSON.parse(window.localStorage.getItem(SAVED) ?? "{}") as { handle?: unknown; repo?: unknown };
    return { handle: typeof raw.handle === "string" ? raw.handle : "", repo: typeof raw.repo === "string" ? raw.repo : "" };
  } catch {
    return { handle: "", repo: "" };
  }
}

function save(handle: string, repo: string) {
  try {
    window.localStorage.setItem(SAVED, JSON.stringify({ handle, repo }));
  } catch {
    /* Storage blocked: the fields still work for this visit. */
  }
}

/* ---------------------------------------------------------------- small parts */

function CopyLine({ text, label, wrap = false }: { text: string; label: string; wrap?: boolean }) {
  const [copied, setCopied] = useState<"" | "ok" | "no">("");
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(""), 2000);
    return () => window.clearTimeout(timer);
  }, [copied]);
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied("ok");
    } catch {
      setCopied("no");
    }
  }
  return (
    <div className={`su-code${wrap ? " su-wrap" : ""}`}>
      <pre className="mono" tabIndex={0} aria-label={label}>
        <code>{text}</code>
      </pre>
      <button type="button" className="su-copy" onClick={() => void copy()} aria-label={`Copy: ${label}`}>
        {copied === "ok" ? <Icon name="check" size={13} /> : null}
        {copied === "ok" ? "Copied" : "Copy"}
      </button>
      <span className="vh" aria-live="polite">
        {copied === "ok" ? "Copied." : copied === "no" ? "Copy did not work here. Select the text instead." : ""}
      </span>
    </div>
  );
}

function Status({ check, when }: { check: Check; when: string }) {
  const tone = toneOf(check.state);
  const at = shortWhen(check.when);
  return (
    <p className={`su-state su-${tone}`} role="status" aria-live="polite">
      <i className="su-dot" aria-hidden="true" />
      <b>{stateWord(check.state)}</b>
      <span>
        {check.label}
        {at ? ` · ${when} ${at}` : ""}
      </span>
    </p>
  );
}

function TestButton({ busy, disabled, onClick, polling }: { busy: boolean; disabled: boolean; onClick: () => void; polling: boolean }) {
  return (
    <div className="su-test">
      <button type="button" className="tonal" disabled={busy || disabled} onClick={onClick}>
        {busy ? "Checking…" : "Test connection"}
      </button>
      {polling ? <span className="su-poll">Checking again every 10 s for 2 minutes.</span> : null}
    </div>
  );
}

function Card({ n, title, check, children, when, test }: { n: number; title: string; check: Check; children: ReactNode; when: string; test: ReactNode }) {
  return (
    <li className={`su-card su-c-${toneOf(check.state)}`} aria-labelledby={`su-step-${n}`}>
      <div className="su-card-head">
        <span className="su-num mono" aria-hidden="true">
          {check.state === "ok" ? <Icon name="check" size={14} width={2.2} /> : n}
        </span>
        <h2 id={`su-step-${n}`}>
          <span className="vh">Step {n}: </span>
          {title}
        </h2>
      </div>
      <Status check={check} when={when} />
      <div className="su-body">{children}</div>
      {test}
    </li>
  );
}

function CiTabs({ repo }: { repo: string }) {
  const [tab, setTab] = useState<"gha" | "shell">("gha");
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const name = serviceOf(repo);
  const target = repo || "owner/name";
  const yaml = [
    `- uses: ${ACTION_PIN}`,
    "  with:",
    "    api-url: ${{ vars.SHIPGATE_API_URL }}",
    "    hmac-secret: ${{ secrets.SHIPGATE_CI_HMAC_SECRET }}",
    `    service: ${name}`,
    `    artefact: dist/${name}.tgz`,
  ].join("\n");
  const shell = [
    "export SHIPGATE_API_URL=https://<your-gate>",
    "export SHIPGATE_CI_HMAC_SECRET=...   # from your CI's secret store",
    `python ship-gate/cli/shipgate.py ping --repo ${target}`,
    `python ship-gate/cli/shipgate.py release --service ${name} --artefact dist/${name}.tgz`,
  ].join("\n");
  const order = ["gha", "shell"] as const;
  function onKey(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft" && event.key !== "Home" && event.key !== "End") return;
    event.preventDefault();
    const at = order.indexOf(tab);
    const next = event.key === "Home" ? 0 : event.key === "End" ? order.length - 1 : (at + (event.key === "ArrowRight" ? 1 : -1) + order.length) % order.length;
    setTab(order[next]);
    refs.current[order[next]]?.focus();
  }
  return (
    <div className="su-tabs">
      <div role="tablist" aria-label="Where your release runs" className="su-tablist" onKeyDown={onKey}>
        {order.map((id) => (
          <button
            key={id}
            ref={(el) => {
              refs.current[id] = el;
            }}
            type="button"
            role="tab"
            id={`su-tab-${id}`}
            aria-selected={tab === id}
            aria-controls={`su-panel-${id}`}
            tabIndex={tab === id ? 0 : -1}
            className="su-tab"
            onClick={() => setTab(id)}
          >
            {id === "gha" ? "GitHub Actions" : "Any shell"}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`su-panel-${tab}`} aria-labelledby={`su-tab-${tab}`} className="su-panel">
        {tab === "gha" ? (
          <>
            <p>Add this step before your deploy. Step 2 writes the whole workflow for you.</p>
            <CopyLine text={yaml} label="GitHub Actions step" />
          </>
        ) : (
          <>
            <p>From any CI or a terminal. The ping proves the key works; the release waits for a spoken go.</p>
            <CopyLine text={shell} label="Shell commands" />
          </>
        )}
        <p className="su-fine">
          <a className="link" href={EXAMPLES} target="_blank" rel="noreferrer">
            More: GitLab, Jenkins examples
          </a>
        </p>
      </div>
    </div>
  );
}

/* ---------------------------------------------------------------- the view */

export function SetupView({ demo, onPair, onTry }: { demo: boolean; onPair: () => void; onTry: () => void }) {
  const [first] = useState(() => (demo ? { handle: DEMO_HANDLE, repo: DEMO_REPO } : readSaved()));
  const [handle, setHandle] = useState(first.handle);
  const [repo, setRepo] = useState(first.repo);
  const [checks, setChecks] = useState<Checks>(FRESH);
  const [busy, setBusy] = useState<Part | "all" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [poll, setPoll] = useState<{ part: "phone" | "ci"; until: number } | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const auto = useRef(false);

  const cleanRepo = repo.trim();
  const handleValid = handleOk(handle);
  const repoValid = repoOk(cleanRepo);
  const connected = (["phone", "repo", "ci"] as const).filter((part) => checks[part].state === "ok").length;

  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, [demo]);

  /* Runs one status call. Only the asked parts are updated; the others keep their last answer. */
  const run = useCallback(async (parts: Part[], who: string, where: string): Promise<SetupStatus | null> => {
    const result = await readSetupStatus(apiUrl(""), parts.includes("phone") ? who : "", parts.some((part) => part !== "phone") ? where : "");
    if (!result.ok) {
      setError(result.message);
      setChecks((current) => {
        const next = { ...current };
        for (const part of parts) next[part] = UNREACHABLE;
        return next;
      });
      return null;
    }
    setError(null);
    setChecks((current) => {
      const next = { ...current };
      for (const part of parts) next[part] = result.status[part];
      return next;
    });
    return result.status;
  }, []);

  /* At most one automatic check, on load, when the fields are already filled. */
  useEffect(() => {
    if (auto.current) return;
    auto.current = true;
    const who = cleanHandle(first.handle);
    const where = first.repo.trim();
    const parts: Part[] = [...(handleOk(who) ? (["phone"] as Part[]) : []), ...(repoOk(where) ? (["repo", "ci"] as Part[]) : [])];
    if (!parts.length) return;
    setBusy("all");
    void run(parts, who, where).finally(() => setBusy(null));
  }, [first, run]);

  /* A slow poll after a user's test, only for a part that waits on something outside this page. */
  useEffect(() => {
    if (!poll) return;
    const timer = window.setInterval(() => {
      if (Date.now() > poll.until) {
        setPoll(null);
        return;
      }
      void run(poll.part === "phone" ? ["phone"] : ["repo", "ci"], cleanHandle(handle), cleanRepo).then((next) => {
        if (!next || next[poll.part].state !== "waiting") setPoll(null);
      });
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [poll, run, handle, cleanRepo]);

  async function test(part: Part | "all") {
    if (busy) return;
    setPoll(null);
    const parts: Part[] = part === "all" ? ["phone", "repo", "ci"] : part === "phone" ? ["phone"] : ["repo", "ci"];
    const asked = parts.filter((name) => (name === "phone" ? handleValid : repoValid));
    if (!asked.length) {
      setError(part === "phone" ? "Type a GitHub handle first." : "Type the repo as owner/name first.");
      return;
    }
    if (!demo) save(cleanHandle(handle), cleanRepo);
    setBusy(part);
    const next = await run(asked, cleanHandle(handle), cleanRepo);
    setBusy(null);
    if (!next) return;
    /* Keep looking for a phone hello or a CI ping for two minutes. The CI poll runs only when the repo answer
       is cached on the server (green or off), so it never spends the GitHub budget. */
    if (part === "phone" && next.phone.state === "waiting") setPoll({ part: "phone", until: Date.now() + POLL_FOR_MS });
    else if (part === "ci" && next.ci.state === "waiting" && (next.repo.state === "ok" || next.repo.state === "off"))
      setPoll({ part: "ci", until: Date.now() + POLL_FOR_MS });
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void test("all");
  }

  function editHandle(value: string) {
    setHandle(value);
    setPoll(null);
    setChecks((current) => ({ ...current, phone: WAITING }));
  }

  function editRepo(value: string) {
    setRepo(value);
    setPoll(null);
    setChecks((current) => ({ ...current, repo: WAITING, ci: WAITING }));
  }

  const target = cleanRepo || "owner/name";
  const phoneUrl = phonePageUrl();

  return (
    <div className="su">
      <header className="su-head">
        <p className="su-eyebrow mono">{demo ? "Demo · a real repo" : "Setup · three steps"}</p>
        <h1 ref={heading} tabIndex={-1}>
          {demo ? "The chai-shop demo" : "Connect a repo to Ship Gate"}
        </h1>
        <p className="su-lead">
          {demo
            ? "chai-shop is a small public repo. Its release workflow holds every release until a person gives a spoken go."
            : "Pair a phone, add the gate to your repo, and let CI call it. Each step has a test that reads real data."}
        </p>
        {demo ? <p className="su-truth">Repo and CI go green from real data. The phone goes green only when Akash's paired phone is online.</p> : null}
      </header>

      <form className="su-ids" onSubmit={onSubmit} aria-label="What to check">
        <div className="su-field">
          <label htmlFor="su-handle">
            GitHub handle <span className="su-hint">the approver, as in CODEOWNERS</span>
          </label>
          <input
            id="su-handle"
            className="mono"
            value={handle}
            readOnly={demo}
            onChange={(event) => editHandle(event.target.value)}
            placeholder="octocat"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            aria-invalid={handle.trim() !== "" && !handleValid}
          />
        </div>
        <div className="su-field">
          <label htmlFor="su-repo">
            Repo <span className="su-hint">owner/name</span>
          </label>
          <input
            id="su-repo"
            className="mono"
            value={repo}
            readOnly={demo}
            onChange={(event) => editRepo(event.target.value)}
            placeholder="octocat/hello-world"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            aria-invalid={cleanRepo !== "" && !repoValid}
          />
        </div>
        <button type="submit" className="solid" disabled={busy !== null || (!handleValid && !repoValid)}>
          {busy === "all" ? "Checking…" : "Test all three"}
        </button>
      </form>

      <div className="su-bar">
        <div className="su-meter" aria-hidden="true">
          {(["phone", "repo", "ci"] as const).map((part) => (
            <i key={part} className={`su-seg su-${toneOf(checks[part].state)}`} />
          ))}
        </div>
        <p className="su-count" role="status" aria-live="polite">
          <b>{connected} of 3 connected</b>
          {error ? <span className="su-err"> · {error}</span> : null}
        </p>
        <div className="su-go">
          <a
            className={`solid big su-golink${connected === 3 ? "" : " is-off"}`}
            href={connected === 3 ? "#/" : undefined}
            role="link"
            aria-disabled={connected < 3}
            aria-describedby="su-go-why"
          >
            Go to the live canvas
            <Icon name="right" size={14} />
          </a>
          <span id="su-go-why" className="su-fine">
            {connected === 3 ? "All three are green." : "Opens when all three are green. "}
            {connected === 3 ? null : (
              <a className="link" href="#/">
                Skip to canvas
              </a>
            )}
          </span>
        </div>
      </div>

      <ol className="su-cards">
        <Card
          n={1}
          title="Phone"
          check={checks.phone}
          when="last seen"
          test={<TestButton busy={busy === "phone"} disabled={busy !== null} polling={poll?.part === "phone"} onClick={() => void test("phone")} />}
        >
          <p>{demo ? "The approver's phone keeps the phone page open. It rings when a release waits." : "Pair the approver's phone, then keep the phone page open on it. It rings when a release waits."}</p>
          <div className="su-phone">
            <PairQr text={phoneUrl} />
            <div>
              {demo ? (
                <p className="su-fine">The owner pairs this phone. Pairing needs the owner key.</p>
              ) : (
                <button type="button" className="tonal" onClick={onPair}>
                  <Icon name="phone" />
                  Pair a phone
                </button>
              )}
              <p className="su-fine">
                Scan to open{" "}
                <a className="link mono" href={phoneUrl} target="_blank" rel="noreferrer">
                  {phoneUrl.replace(/^https?:\/\//, "")}
                </a>
              </p>
            </div>
          </div>
          <p className="su-honest">The phone test proves that handle's phone is online.</p>
        </Card>

        <Card
          n={2}
          title="Repo"
          check={checks.repo}
          when="checked"
          test={<TestButton busy={busy === "repo"} disabled={busy !== null} polling={false} onClick={() => void test("repo")} />}
        >
          <p>From a checkout of Ship Gate, with the GitHub CLI signed in. It opens a pull request that adds the release workflow and sets the Actions secret and variable.</p>
          <CopyLine text={`shipgate connect --repo ${target}`} label="Connect command" wrap />
          <p className="su-fine">or, the same script:</p>
          <CopyLine text={`python ship-gate/scripts/shipgate_connect.py --repo ${target}`} label="Connect script" wrap />
          <p className="su-honest">The repo test reads the public workflow files and looks for the Ship Gate action.</p>
        </Card>

        <Card
          n={3}
          title="CI/CD"
          check={checks.ci}
          when="last signed call"
          test={<TestButton busy={busy === "ci"} disabled={busy !== null} polling={poll?.part === "ci"} onClick={() => void test("ci")} />}
        >
          <CiTabs repo={cleanRepo} />
          <p className="su-honest">The CI test proves a holder of the signing secret called.</p>
        </Card>
      </ol>

      {demo ? (
        <section className="su-demo" aria-labelledby="su-demo-title">
          <h2 id="su-demo-title">See it on GitHub</h2>
          <ul className="su-links">
            <li>
              <a className="link" href={DEMO_LINKS.repo} target="_blank" rel="noreferrer">
                The repo
              </a>
              <span className="mono">ak9381/chai-shop</span>
            </li>
            <li>
              <a className="link" href={DEMO_LINKS.workflow} target="_blank" rel="noreferrer">
                The release workflow
              </a>
              <span className="mono">.github/workflows/release.yml</span>
            </li>
            <li>
              <a className="link" href={DEMO_LINKS.runs} target="_blank" rel="noreferrer">
                Actions runs
              </a>
              <span className="mono">release.yml</span>
            </li>
            <li>
              <a className="link" href={DEMO_LINKS.run51} target="_blank" rel="noreferrer">
                Run #51
              </a>
              <span className="mono">actions/runs/47617354468</span>
            </li>
          </ul>
          <div className="su-actions">
            <a className="solid big" href="#/">
              Open the live canvas
            </a>
            <button type="button" className="tonal big" onClick={onTry}>
              <Icon name="play" />
              Try a release now (no phone needed)
            </button>
          </div>
          <p className="su-fine">The try opens a demo release on the canvas. You answer it on this laptop, by voice or typing.</p>
        </section>
      ) : (
        <p className="su-foot">
          Want to see it first?{" "}
          <a className="link" href="#/demo">
            Open the chai-shop demo
          </a>
          , a real repo already wired to this gate.
        </p>
      )}
    </div>
  );
}
