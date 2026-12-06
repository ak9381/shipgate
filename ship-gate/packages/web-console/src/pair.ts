/* Pairing a phone from the console. The owner key signs one request in this browser (WebCrypto HMAC) and is
   never sent or stored. Mirrors backend/shipgate/device_auth.py proof() byte for byte:
   hex(HMAC-SHA256(key.strip(), "pair-code.<handle stripped, leading @ removed, lowercased>.<ts>")).
   No imports, so node:test can load this file directly (tests/pair.test.ts). */

export const CODE_TTL_S = 600;
export const MIN_KEY_BYTES = 32;

export function normalHandle(handle: string): string {
  return handle.trim().replace(/^@+/, "").toLowerCase();
}

function hex(buffer: ArrayBuffer): string {
  return Array.from(new Uint8Array(buffer), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export async function pairProof(handle: string, ts: number, key: string): Promise<string> {
  const encoder = new TextEncoder();
  const secret = await crypto.subtle.importKey("raw", encoder.encode(key.trim()), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const signed = await crypto.subtle.sign("HMAC", secret, encoder.encode(`pair-code.${normalHandle(handle)}.${Math.trunc(ts)}`));
  return hex(signed);
}

export type PairResult = { ok: true; code: string; principal: string; expiresInS: number } | { ok: false; message: string };

type CodeBody = { ok?: boolean; code?: string; principal?: string; expires_in_s?: number; reason?: string };

/* Plain words for each way it can fail. The server's own reason is kept for a refused proof. */
export function pairError(status: number, reason?: string): string {
  if (status === 404) return "Pairing is off on this server (SHIPGATE_DEVICE_AUTH is not 1).";
  if (status === 403) {
    if (reason && /too old/i.test(reason)) return "The request was too old. Check this computer's clock and try again.";
    if (reason && /not set/i.test(reason)) return "The server has no owner key set, so it cannot pair phones.";
    if (reason && /principal is empty/i.test(reason)) return "Type the approver's GitHub handle.";
    return "Wrong owner key. The server did not accept the signature.";
  }
  if (status === 429) return "Too many requests from this address. Wait a minute.";
  return `The server did not give a code (HTTP ${status}).`;
}

export async function requestPairCode(
  url: string,
  handle: string,
  key: string,
  now: () => number = () => Date.now(),
  doFetch: typeof fetch = (input, init) => fetch(input, init),
): Promise<PairResult> {
  const principal = normalHandle(handle);
  if (!principal) return { ok: false, message: "Type the approver's GitHub handle." };
  if (new TextEncoder().encode(key.trim()).length < MIN_KEY_BYTES) return { ok: false, message: `The owner key is at least ${MIN_KEY_BYTES} characters.` };
  const ts = Math.floor(now() / 1000);
  const proof = await pairProof(principal, ts, key);
  let response: Response;
  try {
    response = await doFetch(url, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ principal, ts, proof }) });
  } catch {
    return { ok: false, message: "Could not reach the gate. Check the network and try again." };
  }
  let body: CodeBody | null = null;
  try {
    body = (await response.json()) as CodeBody;
  } catch {
    body = null;
  }
  if (response.ok && body?.ok && body.code) {
    return { ok: true, code: body.code, principal: body.principal || principal, expiresInS: Number(body.expires_in_s) || CODE_TTL_S };
  }
  return { ok: false, message: pairError(response.status, body?.reason) };
}

export function countdown(seconds: number): string {
  const s = Math.max(0, Math.ceil(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
