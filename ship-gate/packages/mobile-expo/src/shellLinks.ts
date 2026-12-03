// Pure helpers for the app shell: which URL to load and which links to accept.
// No React Native imports, so checks/shellLinks.check.ts can run them under plain Node.

export const DEFAULT_BASE_URL = "https://ship-gate-387831123481.us-central1.run.app";

// Gate ids are short server-made tokens. Anything else is ignored, never put into a URL.
const GATE_ID = /^[A-Za-z0-9_-]{1,80}$/;

export function normalizeBase(raw: string | undefined): string {
  const value = (raw || "").trim().replace(/\/+$/, "");
  if (!/^https?:\/\/[^/\s]+$/i.test(value)) return DEFAULT_BASE_URL;
  return value;
}

export function phoneUrl(base: string, gateId?: string | null): string {
  if (gateId && GATE_ID.test(gateId)) return `${base}/phone?gate=${encodeURIComponent(gateId)}`;
  return `${base}/phone`;
}

export function originOf(url: string): string {
  const match = /^(https?:\/\/[^/?#\s]+)/i.exec(url.trim());
  return match ? match[1].toLowerCase() : "";
}

export function hostOf(url: string): string {
  return originOf(url).replace(/^https?:\/\//, "");
}

export type LinkTarget = { gateId: string | null };

// Accepts shipgate://gate/<id>, shipgate://phone, and <base>/phone?gate=<id> on the configured origin.
// Returns null for anything else, so a stray link never changes what the app loads.
export function parseIncomingLink(url: string | null | undefined, base: string): LinkTarget | null {
  if (!url) return null;
  const text = url.trim();
  const custom = /^shipgate:\/\/(gate|phone)\/?([^?#/]*)/i.exec(text);
  if (custom) {
    if (custom[1].toLowerCase() === "phone") return { gateId: null };
    const id = decodeURIComponent(custom[2] || "");
    return GATE_ID.test(id) ? { gateId: id } : null;
  }
  if (originOf(text) !== originOf(base)) return null;
  const rest = text.slice(originOf(text).length);
  const path = /^\/phone\/?(\?[^#]*)?(#.*)?$/.exec(rest);
  if (!path) return null;
  const query = path[1] || "";
  const gate = /[?&]gate=([^&#]*)/.exec(query);
  if (!gate) return { gateId: null };
  const id = decodeURIComponent(gate[1]);
  return GATE_ID.test(id) ? { gateId: id } : null;
}

// Navigations the web view may follow in place: the phone page and its own origin.
export function staysInApp(url: string, base: string): boolean {
  if (url === "about:blank") return true;
  return originOf(url) === originOf(base);
}

// Phases the phone page writes to #app[data-phase]. A call is open in these.
export const OPEN_PHASES = ["paged", "connecting", "speaking", "listening", "nomic", "readback"];
export const RINGING_PHASE = "paged";
