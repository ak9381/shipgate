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
