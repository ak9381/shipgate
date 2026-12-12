/* Setup checks, read from GET /api/v1/setup/status. The server answers each part with a state and a plain
   label; this file only maps them to a tone and words. Fail closed: anything not "ok" is not green, and a
   network error or a bad answer reads as "could not check", never as connected. */

/* "unchecked" is this page's own: nothing asked yet. The server never sends it. */
export type CheckState = "ok" | "waiting" | "off" | "unknown" | "missing" | "invalid" | "unchecked";
export type Tone = "green" | "grey" | "amber" | "red";
export type Part = "phone" | "repo" | "ci";

export type Check = { state: CheckState; label: string; when: string | null };
export type SetupStatus = { phone: Check; repo: Check; ci: Check; connected: number };

/* The status route allows 30 calls a minute per client. Polls never run faster than this, and stop after
   two minutes or as soon as the part goes green. */
export const POLL_MS = 10_000;
export const POLL_FOR_MS = 120_000;

const STATES: readonly CheckState[] = ["ok", "waiting", "off", "unknown", "missing", "invalid"];
const HANDLE_RE = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$/;
const REPO_RE = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})\/[A-Za-z0-9._-]{1,100}$/;

export function toneOf(state: CheckState): Tone {
  if (state === "ok") return "green";
  if (state === "unknown") return "amber";
  if (state === "missing" || state === "invalid") return "red";
  return "grey";
}

/* Words for the state, so the dot is never the only signal. */
export function stateWord(state: CheckState): string {
  switch (state) {
    case "ok":
      return "Connected";
    case "unknown":
      return "Could not check";
    case "missing":
      return "Not found";
    case "invalid":
      return "Check the input";
    case "off":
      return "Off on this server";
    case "unchecked":
      return "Not checked";
    default:
      return "Waiting";
  }
}

export function cleanHandle(value: string): string {
  return value.trim().replace(/^@+/, "");
}

export function handleOk(value: string): boolean {
  return HANDLE_RE.test(cleanHandle(value));
}

export function repoOk(value: string): boolean {
  return REPO_RE.test(value.trim());
}

/* owner/name from a GitHub link, owner/name or git@github.com:owner/name.git; null for anything else.
   The same rules as scripts/shipgate_connect.parse_repo, so the console never shows a command the CLI refuses. */
const LINK_PREFIXES = ["https://github.com/", "https://www.github.com/", "http://github.com/", "http://www.github.com/", "github.com/", "www.github.com/", "git@github.com:"];
export function parseRepoLink(value: string): string | null {
  let text = (value ?? "").trim();
  const prefix = LINK_PREFIXES.find((item) => text.toLowerCase().startsWith(item));
  if (prefix) text = text.slice(prefix.length);
  if (text.endsWith("/")) text = text.slice(0, -1);
  if (text.endsWith(".git")) text = text.slice(0, -4);
  if (!REPO_RE.test(text) || [".", ".."].includes(text.split("/")[1])) return null;
  return text;
}

/* The gate's own installer. origin is window.location.origin: this gate, never typed text. */
export function installCommand(origin: string, shell: "bash" | "powershell"): string {
  return shell === "bash" ? `curl -fsSL ${origin}/install.sh | sh` : `irm ${origin}/install.ps1 | iex`;
}

export function linkConnectCommand(repo: string, trial: boolean): string {
  return `shipgate connect https://github.com/${repo}${trial ? " --trial" : ""}`;
}

/* "owner/name" -> "name", used as the service name in the snippets. */
export function serviceOf(repo: string): string {
  const name = repo.trim().split("/")[1] ?? "";
  return name || "my-service";
}

function stamp(value: unknown): string | null {
  if (typeof value === "number" && Number.isFinite(value) && value > 0) return new Date(value * 1000).toISOString();
  if (typeof value === "string" && value && !Number.isNaN(Date.parse(value))) return value;
  return null;
}

const REPO_MISSING = "No Ship Gate workflow found. If the repo is private, use the CI test.";

function part(raw: unknown, whenKey?: string): Check {
  const body = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const state = STATES.includes(body.state as CheckState) ? (body.state as CheckState) : "unknown";
  const label = typeof body.label === "string" && body.label ? body.label : "could not check right now";
  return { state, label, when: whenKey ? stamp(body[whenKey]) : null };
}

export function parseStatus(raw: unknown): SetupStatus {
  const body = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const phone = part(body.phone, "last_seen");
  /* The server sends no time for the repo check. */
  const repo = part(body.repo);
  /* Plainer words for the repo check's "not found" answers. */
  if (repo.state === "missing") repo.label = REPO_MISSING;
  const ci = part(body.ci, "last_signed");
  /* Counted here from the parts, so a stray "connected" field can never turn on the canvas button. */
  const connected = [phone, repo, ci].filter((check) => check.state === "ok").length;
  return { phone, repo, ci, connected };
}

export const UNREACHABLE: Check = { state: "unknown", label: "could not reach the gate, try again", when: null };
export const UNCHECKED: Check = { state: "unchecked", label: "", when: null };

export type StatusResult = { ok: true; status: SetupStatus } | { ok: false; message: string };

export async function readSetupStatus(base: string, principal: string, repo: string): Promise<StatusResult> {
  const params = new URLSearchParams();
  if (principal) params.set("principal", cleanHandle(principal));
  if (repo) params.set("repo", repo.trim());
  try {
    const response = await fetch(`${base}/api/v1/setup/status?${params.toString()}`, { headers: { accept: "application/json" } });
    if (response.status === 429) return { ok: false, message: "Too many checks from here. Wait a minute and try again." };
    if (!response.ok) return { ok: false, message: "The gate did not answer the check. Try again." };
    return { ok: true, status: parseStatus(await response.json()) };
  } catch {
    return { ok: false, message: "Could not reach the gate. Try again." };
  }
}

/* "5 Dec, 14:02" in the viewer's time. */
export function shortWhen(iso: string | null): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/* ---------------------------------------------------------------- 24 h trial on your own repo */

/* The 200 answer of POST /api/v1/trial. The key is shown once on the page and never stored or logged. */
export type TrialResult = {
  team_id: string;
  key: string;
  code: string;
  principal: string;
  repo: string;
  expires_at: string;
  code_expires_in_s: number;
  api_url: string;
};

export const TEMPLATE_URL = "https://github.com/ak9381/chai-shop";

/* The numbered steps under a trial. Built from the server's answer, never from the key. */
export function trialSteps(r: TrialResult): string[] {
  return [
    "Make your own copy of Chai Shop: open github.com/ak9381/chai-shop, press Fork, then turn on workflows in the Actions tab of your copy.",
    "In your copy, add the secret SHIPGATE_TEAM_KEY and the variables SHIPGATE_TEAM_ID and SHIPGATE_API_URL.",
    `In your copy, replace the line in .github/CODEOWNERS with: * @${r.principal}, and commit it to main.`,
    `Open the phone page on your phone or laptop and enter the code ${r.code} (10 minutes).`,
    `On your laptop, install the CLI: curl -fsSL ${r.api_url}/install.sh | sh (Windows: irm ${r.api_url}/install.ps1 | iex).`,
    `Set SHIPGATE_TEAM_ID=${r.team_id} and set SHIPGATE_TEAM_KEY to the key shown above, then run shipgate registry on (or shipgate guard on).`,
    "Run npm install moment@2.29.1. It has known security advisories, so the gate holds it and your phone rings.",
    "Run the Release workflow. Your phone rings.",
  ];
}

export function isTrialTeam(team: unknown): boolean {
  return typeof team === "string" && team.startsWith("trial-");
}

/* Quick-start line 1 names Gemini Live only when this server runs it (hard rule 1). */
export function tryLine(live: boolean): string {
  return live ? "Try a release on this laptop. Gemini Live answers." : "Try a release on this laptop. Answer by voice or typing.";
}

export const TRIAL_LABEL = "Trial · repo not verified";

function waitWords(seconds: unknown): string {
  const s = typeof seconds === "number" && seconds > 0 ? seconds : 0;
  if (!s) return "later";
  if (s >= 3600) return `in about ${Math.ceil(s / 3600)} h`;
  return `in about ${Math.max(1, Math.ceil(s / 60))} min`;
}

export function trialError(status: number, body: Record<string, unknown>): string {
  if (status === 404) return "Trials are off on this server.";
  if (status === 400) return `Check the input: ${typeof body.reason === "string" ? body.reason : "handle and repo"}.`;
  if (status === 429) return `No more trials from here for now. Try again ${waitWords(body.retry_after_seconds)}.`;
  if (status === 503) return "This server cannot sign trials right now. Try the laptop demo instead.";
  return "The gate did not answer. Try again.";
}

function isTrial(raw: unknown): raw is TrialResult {
  const b = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  return ["team_id", "key", "code", "principal", "repo", "expires_at", "api_url"].every((k) => typeof b[k] === "string" && b[k] !== "");
}

/* Fail closed: a bad or partial answer is an error, never a half-shown trial. */
export async function requestTrial(handle: string, repo: string, base = "", doFetch: typeof fetch = fetch): Promise<TrialResult | { error: string }> {
  try {
    const response = await doFetch(`${base}/api/v1/trial`, {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json" },
      body: JSON.stringify({ handle: cleanHandle(handle), repo: repo.trim() }),
    });
    let body: unknown = null;
    try {
      body = await response.json();
    } catch {
      body = null;
    }
    if (!response.ok) return { error: trialError(response.status, (body && typeof body === "object" ? body : {}) as Record<string, unknown>) };
    return isTrial(body) ? body : { error: "The gate gave an answer this page cannot read. Try again." };
  } catch {
    return { error: "Could not reach the gate. Try again." };
  }
}
