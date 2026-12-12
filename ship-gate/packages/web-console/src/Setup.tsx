/* Setup: the front door for a bare URL. Three steps, each with a test that reads real data from
   GET /api/v1/setup/status. Each step shows one honest line; its how-to sits behind a disclosure.
   The live canvas link opens only when all three are green; "Skip to canvas" is always one press away. The demo view is the same page, prefilled with chai-shop, read only, and
   leads with a release you can try without a phone. */

import { useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode, type RefObject } from "react";
import { apiUrl } from "./api";
import { Icon } from "./icons";
import { PairQr } from "./PairPanel";
import {
  POLL_FOR_MS,
  POLL_MS,
  UNCHECKED,
  UNREACHABLE,
  cleanHandle,
  handleOk,
  installCommand,
  linkConnectCommand,
  parseRepoLink,
  readSetupStatus,
  repoOk,
  requestTrial,
  TEMPLATE_URL,
  trialSteps,
  tryLine,
  type TrialResult,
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
const PLACEHOLDER_REPO = "owner/name";

type Checks = Record<Part, Check>;
const FRESH: Checks = { phone: UNCHECKED, repo: UNCHECKED, ci: UNCHECKED };

function phonePageUrl(): string {
  const base = apiUrl("/phone");
  return base.startsWith("http") ? base : `${window.location.origin}${base}`;
}

function readSaved(): { handle: string; repo: string } {
  try {
    const raw = JSON.parse(window.localStorage.getItem(SAVED) ?? "{}") as { handle?: unknown; repo?: unknown };
    const handle = typeof raw.handle === "string" && handleOk(raw.handle) ? raw.handle : "";
    const repo = typeof raw.repo === "string" && repoOk(raw.repo) ? raw.repo : "";
    return { handle, repo };
  } catch {
    return { handle: "", repo: "" };
  }
}

/* Only valid values are kept; an invalid one is stored as empty. */
function save(handle: string, repo: string) {
  try {
    window.localStorage.setItem(SAVED, JSON.stringify({ handle: handleOk(handle) ? cleanHandle(handle) : "", repo: repoOk(repo) ? repo.trim() : "" }));
  } catch {
    /* Storage blocked: the fields still work for this visit. */
  }
}

/* ---------------------------------------------------------------- small parts */

type Shell = "bash" | "powershell";

/* bash or PowerShell for the installer line. Two toggle buttons; the choice is shared by both cards. */
function ShellToggle({ shell, onShell }: { shell: Shell; onShell: (shell: Shell) => void }) {
  return (
    <div className="shell-toggle" role="group" aria-label="Shell">
      {(["bash", "powershell"] as const).map((item) => (
        <button key={item} type="button" aria-pressed={shell === item} onClick={() => onShell(item)}>
          {item === "bash" ? "bash" : "PowerShell"}
        </button>
      ))}
    </div>
  );
}

/* Paste a GitHub link: the installer for this gate and the connect command, built only from the parsed owner/name. */
function LinkConnect({ shell, onShell, trial }: { shell: Shell; onShell: (shell: Shell) => void; trial: boolean }) {
  const [link, setLink] = useState("");
  const repo = parseRepoLink(link);
  const bad = link.trim() !== "" && !repo;
  return (
    <div className="link-connect">
      <label htmlFor="su-link">Paste a GitHub link</label>
      <input
        id="su-link"
        className="mono"
        value={link}
        onChange={(event) => setLink(event.target.value)}
        placeholder="https://github.com/owner/repo"
        autoComplete="off"
        autoCapitalize="off"
        spellCheck={false}
        aria-invalid={bad}
        aria-describedby={bad ? "su-link-err" : undefined}
      />
      {bad ? (
        <p id="su-link-err" className="su-err link-err" role="alert">
          That is not a GitHub repo. Use a link like https://github.com/owner/repo, or owner/repo.
        </p>
      ) : null}
      {repo ? (
        <>
          <ShellToggle shell={shell} onShell={onShell} />
          <CopyLine text={installCommand(window.location.origin, shell)} label="Install the shipgate command from this gate" />
          <CopyLine text={linkConnectCommand(repo, trial)} label="Connect the repo" />
          <p className="su-fine">Run the connect command in a new terminal after the installer.</p>
        </>
      ) : null}
    </div>
  );
}

export function CopyLine({ text, label }: { text: string; label: string }) {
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
    <div className="su-code">
      <div className="su-code-bar">
        <button type="button" className="su-copy" onClick={() => void copy()} aria-label={`Copy: ${label}`}>
          {copied === "ok" ? <Icon name="check" size={13} /> : null}
          {copied === "ok" ? "Copied" : "Copy"}
        </button>
      </div>
      <pre className="mono" tabIndex={0} aria-label={label}>
        <code>{text}</code>
      </pre>
      <span className="vh" aria-live="polite">
        {copied === "ok" ? "Copied." : copied === "no" ? "Copy did not work here. Select the text instead." : ""}
      </span>
    </div>
  );
}

/* Not a live region: the count under the cards is the one place that announces. */
function Pill({ check }: { check: Check }) {
  return (
    <span className="su-pill">
      <i className="su-dot" aria-hidden="true" />
      {stateWord(check.state)}
    </span>
  );
}

function detailOf(check: Check, when: string, polling: boolean): string {
  if (polling) return "Checking again every 10 s for 2 minutes.";
  const at = shortWhen(check.when);
  if (!check.label && !at) return "";
  return `${check.label}${at ? ` · ${when} ${at}` : ""}`;
}

type CardProps = {
  n: number;
  icon: string;
  title: string;
  honest: string;
  check: Check;
  when: string;
  polling: boolean;
  busy: boolean;
  disabled: boolean;
  onTest: () => void;
  show: string;
  hide: string;
  more: ReactNode;
};

/* One step: icon, title, status, one honest line and a test. The how-to sits behind its own disclosure. */
function Card({ n, icon, title, honest, check, when, polling, busy, disabled, onTest, show, hide, more }: CardProps) {
  const [open, setOpen] = useState(false);
  const tone = toneOf(check.state);
  const detail = detailOf(check, when, polling);
  const panel = `su-more-${n}`;
  return (
    <li className={`su-card su-${tone}${polling ? " su-polling" : ""}`} aria-labelledby={`su-step-${n}`}>
      <span className="su-tile" aria-hidden="true">
        <Icon name={icon} size={22} width={1.25} />
        {check.state === "ok" ? (
          <span className="su-badge">
            <Icon name="check" size={11} width={2.2} />
          </span>
        ) : null}
      </span>
      <h2 id={`su-step-${n}`}>
        <span className="vh">Step {n}: </span>
        {title}
      </h2>
      <Pill check={check} />
      <div className="su-honest">
        <p>{honest}</p>
        {detail ? <p className="su-detail">{detail}</p> : null}
      </div>
      <div className="su-foot">
        <button type="button" className="tonal" disabled={busy || disabled} onClick={onTest}>
          {busy ? "Checking…" : "Test connection"}
        </button>
        <button type="button" className="su-disc" aria-expanded={open} aria-controls={panel} onClick={() => setOpen((was) => !was)}>
          {open ? hide : show}
          <Icon name="chev" size={14} width={1.5} />
        </button>
      </div>
      <div id={panel} className="su-more" hidden={!open}>
        {more}
      </div>
    </li>
  );
}

/* What the connect script needs: the gate URL and its signing key in the environment, then the script itself.
   `shown` is always a validated owner/name or the placeholder. */
function connectCommand(shown: string): string {
  return [
    "export SHIPGATE_API_URL=https://<your-gate>",
    "export SHIPGATE_CI_HMAC_SECRET=...   # the gate's signing key",
    `python3 ship-gate/scripts/shipgate_connect.py --repo ${shown}`,
  ].join("\n");
}

/* `shown` is always a validated owner/name or the placeholder, never raw typed text. */
function CiTabs({ shown }: { shown: string }) {
  const [tab, setTab] = useState<"gha" | "shell">("gha");
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const name = shown === PLACEHOLDER_REPO ? serviceOf("") : serviceOf(shown);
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
    `python3 ship-gate/cli/shipgate.py ping --repo ${shown}`,
    "# Approvers come from CODEOWNERS on --base-ref (default origin/main).",
    `python3 ship-gate/cli/shipgate.py release --service ${name} --artefact dist/${name}.tgz`,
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
            <p>Add this step before your deploy. The repo command writes the whole workflow for you.</p>
            <CopyLine text={yaml} label="GitHub Actions step" />
          </>
        ) : (
          <>
            <p>From any CI or a terminal. The ping proves the key works; the release waits for a spoken go.</p>
            <CopyLine text={shell} label="Shell commands" />
          </>
        )}
        <p>
          <a className="link" href={EXAMPLES} target="_blank" rel="noreferrer">
            GitLab and Jenkins examples
          </a>
        </p>
      </div>
    </div>
  );
}

/* ---------------------------------------------------------------- quick start and the 24 h trial */

function QuickStart({ onTry, onTrial, live }: { onTry: () => void; onTrial: (() => void) | null; live: boolean }) {
  return (
    <section className="su-quick" aria-labelledby="su-quick-title">
      <h2 id="su-quick-title">Google Cloud judge? Try it yourself</h2>
      <ol>
        <li>
          <span className="su-n" aria-hidden="true">1</span>
          <button type="button" className="su-qlink" onClick={onTry}>
            {tryLine(live)}
          </button>
        </li>
        <li>
          <span className="su-n" aria-hidden="true">2</span>
          {onTrial ? (
            <button type="button" className="su-qlink" onClick={onTrial}>
              Run it on your own copy of Chai Shop (24 hours).
            </button>
          ) : (
            <span>
              Run it on your own copy of Chai Shop (24 hours). <span className="su-off">Trials are off on this server.</span>
            </span>
          )}
        </li>
        <li>
          <span className="su-n" aria-hidden="true">3</span>
          <a className="su-qlink" href="#/node/judges">
            See the proof.
          </a>
        </li>
      </ol>
    </section>
  );
}

function localWhen(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/* The key lives only in this component's state: shown once, never stored, logged or put in a URL. */
function Trial({ first }: { first: RefObject<HTMLInputElement | null> }) {
  const [handle, setHandle] = useState("");
  const [repo, setRepo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<TrialResult | null>(null);
  const done = useRef<HTMLHeadingElement>(null);
  const phoneUrl = phonePageUrl();

  useEffect(() => {
    if (result) done.current?.focus();
  }, [result]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    if (!handleOk(handle)) return setError(handle.trim() ? "That is not a GitHub handle." : "Type your GitHub handle first.");
    if (!repoOk(repo)) return setError("The repo must look like owner/name.");
    setBusy(true);
    setError(null);
    const answer = await requestTrial(handle, repo, apiUrl(""));
    setBusy(false);
    if ("error" in answer) setError(answer.error);
    else setResult(answer);
  }

  return (
    <section id="su-trial" className="su-trial" aria-labelledby="su-trial-title">
      <h2 id="su-trial-title">Try it on your own repo (24 hours)</h2>
      {result ? (
        <div className="su-trial-out">
          <h3 ref={done} tabIndex={-1}>
            Trial ready for <span className="mono">{result.repo}</span>
          </h3>
          <div className="su-trial-keys">
            <div>
              <p className="su-trial-name mono">SHIPGATE_TEAM_KEY (secret)</p>
              <CopyLine text={result.key} label="SHIPGATE_TEAM_KEY" />
              <p className="su-fine">Shown once. It stops working on {localWhen(result.expires_at)}.</p>
            </div>
            <div>
              <p className="su-trial-name mono">SHIPGATE_TEAM_ID (variable)</p>
              <CopyLine text={result.team_id} label="SHIPGATE_TEAM_ID" />
            </div>
            <div>
              <p className="su-trial-name mono">SHIPGATE_API_URL (variable)</p>
              <CopyLine text={result.api_url} label="SHIPGATE_API_URL" />
            </div>
          </div>
          <ol className="su-trial-steps">
            {trialSteps(result).map((step, index) => (
              <li key={index}>
                {index === 0 ? (
                  <a className="link" href={TEMPLATE_URL} target="_blank" rel="noreferrer">
                    {step}
                  </a>
                ) : (
                  step
                )}
              </li>
            ))}
          </ol>
          <div className="su-phone">
            <PairQr text={phoneUrl} />
            <p>
              Scan to open{" "}
              <a className="link mono" href={phoneUrl} target="_blank" rel="noreferrer">
                {phoneUrl.replace(/^https?:\/\//, "")}
              </a>
            </p>
          </div>
        </div>
      ) : (
        <form className="su-trial-form" onSubmit={(event) => void submit(event)} noValidate>
          <p>A key and a phone code for one repo. Both stop working after 24 hours.</p>
          <div className="su-field">
            <label htmlFor="su-trial-handle">Your GitHub handle</label>
            <input
              id="su-trial-handle"
              ref={first}
              className="mono"
              value={handle}
              onChange={(event) => setHandle(event.target.value)}
              placeholder="octocat"
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
            />
          </div>
          <div className="su-field">
            <label htmlFor="su-trial-repo">Your copy of Chai Shop</label>
            <input
              id="su-trial-repo"
              className="mono"
              value={repo}
              onChange={(event) => setRepo(event.target.value)}
              placeholder="octocat/chai-shop"
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
            />
          </div>
          <button type="submit" className="solid" disabled={busy}>
            {busy ? "Starting…" : "Start the trial"}
          </button>
          <p className="su-err" role="status" aria-live="polite">
            {error ?? ""}
          </p>
        </form>
      )}
    </section>
  );
}

/* ---------------------------------------------------------------- the view */

type Poll = { part: "phone" | "ci"; until: number; round: number };

export function SetupView({
  demo,
  onPair,
  onTry,
  trialEnabled,
  liveEnabled,
  blockedInstall = null,
}: {
  demo: boolean;
  onPair: () => void;
  onTry: () => void;
  trialEnabled: boolean;
  liveEnabled: boolean;
  /* The newest blocked install on this server, for "See a blocked install". */
  blockedInstall?: string | null;
}) {
  const [first] = useState(() => (demo ? { handle: DEMO_HANDLE, repo: DEMO_REPO } : readSaved()));
  const [shell, setShell] = useState<Shell>(() => (/win/i.test(navigator.userAgent) ? "powershell" : "bash"));
  const [handle, setHandle] = useState(first.handle);
  const [repo, setRepo] = useState(first.repo);
  const [checks, setChecks] = useState<Checks>(FRESH);
  const [busy, setBusy] = useState<Part | "all" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [empty, setEmpty] = useState<"handle" | "repo" | null>(null);
  const [poll, setPoll] = useState<Poll | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const handleInput = useRef<HTMLInputElement>(null);
  const repoInput = useRef<HTMLInputElement>(null);
  const auto = useRef(false);
  const trialInput = useRef<HTMLInputElement>(null);

  const cleanRepo = repo.trim();
  const handleValid = handleOk(handle);
  const repoValid = repoOk(cleanRepo);
  /* Every command, YAML line and service name on this page is built from this, never from raw input. */
  const shown = repoValid ? cleanRepo : PLACEHOLDER_REPO;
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

  /* A slow poll after a user's test, only for a part that waits on something outside this page.
     One timer at a time: the next one is set only after the last answer came back, so calls never overlap. */
  useEffect(() => {
    if (!poll) return;
    let stop = false;
    const timer = window.setTimeout(() => {
      void run(poll.part === "phone" ? ["phone"] : ["repo", "ci"], cleanHandle(handle), cleanRepo).then((next) => {
        if (stop) return;
        if (!next || next[poll.part].state !== "waiting" || Date.now() + POLL_MS > poll.until) setPoll(null);
        else setPoll((current) => (current && current.round === poll.round ? { ...current, round: current.round + 1 } : current));
      });
    }, POLL_MS);
    return () => {
      stop = true;
      window.clearTimeout(timer);
    };
  }, [poll, run, handle, cleanRepo]);

  /* A filled but invalid field gets its own words, so the message matches what was typed. */
  function needField(which: "handle" | "repo") {
    const filled = which === "handle" ? handle.trim() !== "" : cleanRepo !== "";
    setEmpty(which);
    if (which === "handle") setError(filled ? "That is not a GitHub handle." : "Type a GitHub handle first.");
    else setError(filled ? "The repo must look like owner/name." : "Type the repo as owner/name first.");
    (which === "handle" ? handleInput : repoInput).current?.focus();
  }

  async function test(part: Part | "all") {
    if (busy) return;
    setPoll(null);
    const parts: Part[] = part === "all" ? ["phone", "repo", "ci"] : part === "phone" ? ["phone"] : ["repo", "ci"];
    const asked = parts.filter((name) => (name === "phone" ? handleValid : repoValid));
    /* Test all three with a typo in one field: say so instead of quietly testing only the other one. */
    if (part === "all" && handle.trim() !== "" && !handleValid) {
      needField("handle");
      return;
    }
    if (part === "all" && cleanRepo !== "" && !repoValid) {
      needField("repo");
      return;
    }
    if (!asked.length) {
      needField(part === "phone" || (part === "all" && !handleValid) ? "handle" : "repo");
      return;
    }
    setEmpty(null);
    if (!demo) save(handle, cleanRepo);
    setBusy(part);
    const next = await run(asked, cleanHandle(handle), cleanRepo);
    setBusy(null);
    if (!next) return;
    /* Keep looking for a phone hello or a CI ping for two minutes. The CI poll runs only when the repo answer
       is cached on the server (green or off), so it never spends the GitHub budget. */
    if (part === "phone" && next.phone.state === "waiting") setPoll({ part: "phone", until: Date.now() + POLL_FOR_MS, round: 0 });
    else if (part === "ci" && next.ci.state === "waiting" && (next.repo.state === "ok" || next.repo.state === "off"))
      setPoll({ part: "ci", until: Date.now() + POLL_FOR_MS, round: 0 });
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void test("all");
  }

  function editHandle(value: string) {
    setHandle(value);
    setPoll(null);
    if (empty === "handle") setEmpty(null);
    setChecks((current) => ({ ...current, phone: UNCHECKED }));
  }

  function editRepo(value: string) {
    setRepo(value);
    setPoll(null);
    if (empty === "repo") setEmpty(null);
    setChecks((current) => ({ ...current, repo: UNCHECKED, ci: UNCHECKED }));
  }

  const phoneUrl = phonePageUrl();
  const ready = connected === 3;

  return (
    <div className={`su${demo ? " su-is-demo" : ""}`}>
      {demo ? null : (
        <section className="paths" aria-labelledby="paths-h">
          <h1 id="paths-h" ref={heading} tabIndex={-1} className="paths-h">
            Two ways to start
          </h1>
          <article className="path glass" aria-labelledby="path-release">
            <span className="path-icon" aria-hidden="true">
              <Icon name="pipe" size={18} width={1.4} />
            </span>
            <h2 id="path-release">Gate a release</h2>
            <p>For CI and CD. Each release waits for a spoken reason and a spoken yes from a person.</p>
            <LinkConnect shell={shell} onShell={setShell} trial={trialEnabled} />
            <div className="su-actions">
              <a className="solid big" href="#/demo">
                <Icon name="play" />
                See the chai-shop demo
              </a>
              <button
                type="button"
                className="tonal big"
                onClick={() => {
                  document.getElementById("su-setup")?.scrollIntoView({ block: "start" });
                  handleInput.current?.focus({ preventScroll: true });
                }}
              >
                Set up a repo
              </button>
            </div>
            <p className="su-fine">Judging? Start with the demo. No setup, no phone needed.</p>
          </article>
          <article className="path glass" aria-labelledby="path-laptop">
            <span className="path-icon" aria-hidden="true">
              <Icon name="term" size={18} width={1.4} />
            </span>
            <h2 id="path-laptop">Guard a laptop</h2>
            <p>Each npm install asks the gate first. A malicious dependency blocks the install and the phone is told why. Known advisories and new packages hold it until you answer on the phone.</p>
            <ShellToggle shell={shell} onShell={setShell} />
            <CopyLine text={installCommand(window.location.origin, shell)} label="Install the shipgate command from this gate" />
            <CopyLine text="shipgate guard on" label="Make npm and npx ask the gate first" />
            <p className="su-fine">Run shipgate guard on in a new terminal after the installer.</p>
            <p className="path-then">
              Then ask before an install: <span className="mono">shipgate install left-pad@1.3.0</span>
            </p>
            <div className="su-actions">
              <a className="tonal big" href={blockedInstall ? `#/installs/${blockedInstall}` : "#/installs"}>
                <Icon name="shield" />
                See a blocked install
              </a>
            </div>
            <p className="su-fine">{blockedInstall ? "Opens the newest blocked install on this server." : "No blocked install on this server yet. The page shows how to start."}</p>
          </article>
        </section>
      )}
      <header className={`su-hero${demo ? "" : " su-hero-card glass"}`} id="su-setup">
        <div className="su-intro">
          {demo ? (
            <h1 ref={heading} tabIndex={-1}>
              The chai-shop demo
            </h1>
          ) : (
            <h2 className="su-h1">Connect your repo</h2>
          )}
          <p className="su-lead">{demo ? "A small public repo. Every release waits for a spoken go." : "Every release waits for a spoken go from a paired phone."}</p>
          {demo ? null : <p className="su-fine">Name the approver and the repo, then test the phone, the repo and CI below.</p>}
          {demo ? (
            <>
              <div className="su-actions">
                <button type="button" className="solid big" onClick={onTry}>
                  <Icon name="play" />
                  Try a release now (no phone needed)
                </button>
                <a className="tonal big" href="#/">
                  Open the live canvas
                </a>
              </div>
              <p className="su-fine">Opens a demo release. Answer it here. CI releases need the phone.</p>
            </>
          ) : null}
        </div>

        <form className="su-ids" onSubmit={onSubmit} aria-label="What to check" noValidate>
          <div className="su-field">
            <label htmlFor="su-handle">Approver's GitHub handle</label>
            <input
              id="su-handle"
              ref={handleInput}
              className="mono"
              value={handle}
              readOnly={demo}
              onChange={(event) => editHandle(event.target.value)}
              placeholder="octocat"
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
              aria-invalid={empty === "handle" || (handle.trim() !== "" && !handleValid)}
              aria-describedby={empty === "handle" ? "su-count" : undefined}
            />
          </div>
          <div className="su-field">
            <label htmlFor="su-repo">Repo</label>
            <input
              id="su-repo"
              ref={repoInput}
              className="mono"
              value={repo}
              readOnly={demo}
              onChange={(event) => editRepo(event.target.value)}
              placeholder={PLACEHOLDER_REPO}
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
              aria-invalid={empty === "repo" || (cleanRepo !== "" && !repoValid)}
              aria-describedby={empty === "repo" ? "su-count" : undefined}
            />
          </div>
          <button type="submit" className="solid" disabled={busy !== null}>
            {busy === "all" ? "Checking…" : "Test all three"}
          </button>
        </form>
      </header>

      <QuickStart
        onTry={onTry}
        live={liveEnabled}
        onTrial={
          trialEnabled
            ? () => {
                document.getElementById("su-trial")?.scrollIntoView({ block: "start" });
                trialInput.current?.focus({ preventScroll: true });
              }
            : null
        }
      />

      {demo ? (
        <>
          <p className="su-truth">Repo and CI go green from real data. The phone goes green only when Akash's paired phone is online.</p>
          <ol className="su-walk" aria-label="What the demo does">
            <li>
              <span className="su-walk-icon" aria-hidden="true">
                <Icon name="pipe" size={17} width={1.4} />
              </span>
              CI calls the gate.
            </li>
            <li>
              <span className="su-walk-icon" aria-hidden="true">
                <Icon name="phone" size={17} width={1.4} />
              </span>
              The gate rings the phone.
            </li>
            <li>
              <span className="su-walk-icon" aria-hidden="true">
                <Icon name="check" size={17} width={1.8} />
              </span>
              A spoken go releases that exact build.
            </li>
          </ol>
        </>
      ) : null}

      <ol className="su-cards">
        <Card
          n={1}
          icon="phone"
          title="Approver's phone"
          honest="Proves this handle's phone is online."
          check={checks.phone}
          when="last seen"
          polling={poll?.part === "phone"}
          busy={busy === "phone"}
          disabled={busy !== null}
          onTest={() => void test("phone")}
          show="How to pair"
          hide="Hide pairing"
          more={
            <>
              <p>{demo ? "Waiting is normal here. The owner pairs this phone, and pairing needs the owner key." : "Pair the phone, then keep its phone page open. It rings when a release waits."}</p>
              <div className="su-phone">
                <PairQr text={phoneUrl} />
                <div>
                  {demo ? null : (
                    <button type="button" className="tonal" onClick={onPair}>
                      <Icon name="phone" />
                      Pair a phone
                    </button>
                  )}
                  <p>
                    Scan to open{" "}
                    <a className="link mono" href={phoneUrl} target="_blank" rel="noreferrer">
                      {phoneUrl.replace(/^https?:\/\//, "")}
                    </a>
                  </p>
                </div>
              </div>
            </>
          }
        />

        <Card
          n={2}
          icon="repo"
          title="Your repo"
          honest="Finds the Ship Gate action in your workflows."
          check={checks.repo}
          when="checked"
          polling={false}
          busy={busy === "repo"}
          disabled={busy !== null}
          onTest={() => void test("repo")}
          show="Show command"
          hide="Hide command"
          more={
            <>
              <p>
                Run this from the root of a clone of{" "}
                <a className="link" href="https://github.com/ak9381/shipgate" target="_blank" rel="noreferrer">
                  github.com/ak9381/shipgate
                </a>
                , with the GitHub CLI signed in. It opens a pull request that adds the release workflow and sets the Actions secret and variable. Add{" "}
                <span className="mono">--dry-run</span> to check first and change nothing.
              </p>
              <CopyLine text={connectCommand(shown)} label="Connect command" />
              <p>The test reads your public workflow files.</p>
            </>
          }
        />

        <Card
          n={3}
          icon="pipe"
          title="CI/CD pipeline"
          honest="Needs one signed call from your CI."
          check={checks.ci}
          when="last signed call"
          polling={poll?.part === "ci"}
          busy={busy === "ci"}
          disabled={busy !== null}
          onTest={() => void test("ci")}
          show="Show CI step"
          hide="Hide CI step"
          more={<CiTabs shown={shown} />}
        />
      </ol>

      <div className="su-bar">
        <div className="su-meter" aria-hidden="true">
          {(["phone", "repo", "ci"] as const).map((part) => (
            <i key={part} className={`su-seg su-${toneOf(checks[part].state)}`} />
          ))}
        </div>
        <p id="su-count" className="su-count" role="status" aria-live="polite">
          <b>{connected} of 3 connected</b>
          {error ? <span className="su-err"> · {error}</span> : null}
        </p>
        {demo ? null : (
          <div className="su-go">
            {ready ? null : (
              <a className="su-skip" href="#/">
                Skip to canvas
              </a>
            )}
            <a
              className={`solid su-golink${ready ? " big" : " is-off"}`}
              href={connected === 3 ? "#/" : undefined}
              role="link"
              tabIndex={0}
              aria-disabled={connected < 3}
              aria-describedby="su-go-why"
              title={ready ? "All three are green." : "Opens when all three are green."}
              onClick={(event) => {
                if (!ready) event.preventDefault();
              }}
            >
              {ready ? null : <Icon name="lock" size={14} width={1.4} />}
              Go to the live canvas
              {ready ? <Icon name="right" size={14} /> : null}
            </a>
            <span id="su-go-why" className="vh">
              {ready ? "All three are green." : "Opens when all three are green."}
            </span>
          </div>
        )}
      </div>

      {trialEnabled ? <Trial first={trialInput} /> : null}

      {demo ? (
        <nav className="su-gh" aria-labelledby="su-gh-title">
          <h2 id="su-gh-title">On GitHub</h2>
          <ul>
            <li>
              <a className="su-chip" href={DEMO_LINKS.repo} target="_blank" rel="noreferrer" title="ak9381/chai-shop">
                Repo
                <Icon name="out" size={12} width={1.4} />
              </a>
            </li>
            <li>
              <a className="su-chip" href={DEMO_LINKS.workflow} target="_blank" rel="noreferrer" title=".github/workflows/release.yml">
                Release workflow
                <Icon name="out" size={12} width={1.4} />
              </a>
            </li>
            <li>
              <a className="su-chip" href={DEMO_LINKS.runs} target="_blank" rel="noreferrer" title="release.yml">
                Actions runs
                <Icon name="out" size={12} width={1.4} />
              </a>
            </li>
            <li>
              <a className="su-chip" href={DEMO_LINKS.run51} target="_blank" rel="noreferrer" title="actions/runs/47617354468">
                Run #51
                <Icon name="out" size={12} width={1.4} />
              </a>
            </li>
          </ul>
        </nav>
      ) : null}
    </div>
  );
}
