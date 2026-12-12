/* Thin fetch layer. Every path is relative unless VITE_SHIPGATE_API is set,
   so the built console works when FastAPI serves it at "/". */

import type { AgentRuntime } from "./derive";
import type { Laptop } from "./installs";

const BASE = String(import.meta.env.VITE_SHIPGATE_API ?? "").replace(/\/+$/, "");

export function apiUrl(path: string): string {
  return `${BASE}${path}`;
}

export function wsUrl(path: string): string {
  if (BASE) return `${BASE.replace(/^http/, "ws")}${path}`;
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${window.location.host}${path}`;
}

/* Who is looking: the phone token the phone page on this origin keeps (phone.js DEVICE_KEY) and the owner's demo key
   (session storage, never the URL). The server shows laptop names only to the owner or the laptop's own trial. */
export function viewerHeaders(): Record<string, string> {
  const headers: Record<string, string> = {};
  try {
    const device = window.localStorage.getItem("shipgate.phone.device");
    if (device) headers["x-shipgate-device"] = device;
    const key = window.sessionStorage.getItem("shipgate-demo-key");
    if (key) headers["x-shipgate-demo-key"] = key;
  } catch {
    /* Storage blocked: an anonymous view. */
  }
  return headers;
}

export async function readJson<T>(path: string): Promise<T> {
  const response = await fetch(apiUrl(path), { headers: viewerHeaders() });
  if (!response.ok) throw new Error(String(response.status));
  return (await response.json()) as T;
}

export async function postJson<T>(
  path: string,
  body?: unknown,
  extraHeaders?: Record<string, string>,
): Promise<{ ok: boolean; status: number; body: T | null }> {
  const headers: Record<string, string> = { ...(extraHeaders ?? {}) };
  if (body !== undefined) headers["content-type"] = "application/json";
  const response = await fetch(apiUrl(path), {
    method: "POST",
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let parsed: T | null = null;
  try {
    parsed = (await response.json()) as T;
  } catch {
    parsed = null;
  }
  return { ok: response.ok, status: response.status, body: parsed };
}

export type Health = {
  ok: boolean;
  llm?: string;
  provider_label?: string;
  live_gemini?: boolean;
  note?: string;
  fixture_mutation_enabled?: boolean;
  live_enabled?: boolean;
  live_model?: string;
  reviewer_label?: string;
  registry_live?: boolean;
  demo_package?: string;
  /* Optional link to the demo video. Hidden when absent. */
  video_url?: string;
  limits?: { fixture_flip_needs_demo_key?: boolean };
  /* True when only a paired phone may answer a non-demo gate (SHIPGATE_DEVICE_AUTH=1). */
  device_auth?: boolean;
  /* True when this server hands out 24 h trials (SHIPGATE_TRIAL=1). */
  trial_enabled?: boolean;
  /* Which runtime ran the investigator's tool step: ADK or the local loop. */
  agent_runtime?: AgentRuntime;
};

/* The Laptops panel. scoped false: this viewer is anonymous and sees no laptops. */
export async function readLaptops(): Promise<{ laptops: Laptop[]; scoped: boolean }> {
  return await readJson<{ laptops: Laptop[]; scoped: boolean }>("/api/v1/laptops");
}

/* /api/v1/health first; /healthz is reserved on Cloud Run but still works locally. */
export async function readHealth(): Promise<Health> {
  try {
    return await readJson<Health>("/api/v1/health");
  } catch {
    return await readJson<Health>("/healthz");
  }
}
