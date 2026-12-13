// Legacy: used only by legacy/ScriptedPrototype.tsx, not by the app. The app is the web-view shell in App.tsx.
export function readEnv(name: string): string | undefined {
  const holder = globalThis as { process?: { env?: Record<string, string | undefined> } };
  return holder.process?.env?.[name];
}

export const API_BASE = process.env.EXPO_PUBLIC_SHIPGATE_API ?? "http://127.0.0.1:8741";

export type GateSummary = {
  id: string;
  repo: string;
  status: string;
  session_id: string | null;
  artefact_sha256: string;
  provider_label: string;
  live_gemini: boolean;
};

export type VoiceView = {
  session: {
    id: string;
    state: string;
    prompt: string;
    alert_reason: string;
    silence_remaining_s: number | null;
  };
  gate: GateSummary | null;
};

export async function listGates(): Promise<GateSummary[]> {
  const response = await fetch(`${API_BASE}/api/v1/gates`);
  if (!response.ok) throw new Error("gate list failed");
  const body = (await response.json()) as { gates: GateSummary[] };
  return body.gates;
}

export async function readVoice(sessionId: string): Promise<VoiceView> {
  const response = await fetch(`${API_BASE}/api/v1/voice/${sessionId}`);
  if (!response.ok) throw new Error("voice session failed");
  return (await response.json()) as VoiceView;
}

export async function startRelease(text: string): Promise<void> {
  const response = await fetch(`${API_BASE}/api/v1/talk`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ text }),
  });
  if (!response.ok) throw new Error("release was not started");
}

export async function speak(sessionId: string, text: string, artefactSha256: string): Promise<void> {
  const response = await fetch(`${API_BASE}/api/v1/voice/${sessionId}/utterance`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ text, artefact_sha256: artefactSha256 }),
  });
  if (!response.ok) throw new Error("utterance failed");
  const body = (await response.json()) as { intent?: string; accepted?: boolean };
  if (!body.accepted) return;
  if (body.intent !== "go" && body.intent !== "widen") return;
  const path = body.intent === "go" ? "ship" : "widen";
  const tool = await fetch(`${API_BASE}/api/v1/gates/${await gateFor(sessionId)}/tools/${path}`, {
    method: "POST",
    headers: { "X-Shipgate-Voice-Session": sessionId },
  });
  if (!tool.ok) throw new Error("hash check refused that action");
}

async function gateFor(sessionId: string): Promise<string> {
  const view = await readVoice(sessionId);
  if (!view.gate) throw new Error("missing gate");
  return view.gate.id;
}

export function voiceSocketUrl(sessionId: string): string {
  const base = API_BASE.replace(/^http/, "ws");
  return `${base}/ws/voice/${sessionId}`;
}
