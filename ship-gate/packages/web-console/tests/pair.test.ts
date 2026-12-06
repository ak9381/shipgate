/* Run: npm test. The vectors come from backend/shipgate/device_auth.proof with a dummy test key
   (backend/tests/test_pair_proof_vectors.py pins the same values on the Python side). */
import assert from "node:assert/strict";
import { test } from "node:test";
import { countdown, normalHandle, pairError, pairProof, requestPairCode } from "../src/pair.ts";

const KEY = "  test-only-dummy-key-0123456789abcdef  ";
const TS = 1765000000;

test("proof matches the Python device_auth.proof byte for byte", async () => {
  assert.equal(await pairProof("octocat", TS, KEY), "f92122f134450fbb1b4c869b24dd282b8eb9e77811011b4fa2c4546575df7a5a");
  assert.equal(await pairProof(" @Octo-Cat ", TS, KEY), "7b7289741b690e1f26841b7dc84459aad06c00aaaf0c8b1a8b51ba110019b367");
  assert.equal(await pairProof("@@Mona_Lisa", TS, KEY), "24ad1e1c48f498674143c05db76679c44e8006a85bd0e944344040b9a7dd79a4");
  assert.equal(await pairProof("octocat", TS, KEY.trim()), "f92122f134450fbb1b4c869b24dd282b8eb9e77811011b4fa2c4546575df7a5a");
});

test("handle is normalised like the server", () => {
  assert.equal(normalHandle("  @@Octo-Cat "), "octo-cat");
});

test("request posts principal, ts and proof, never the key", async () => {
  let sent: { url: string; body: string } | null = null;
  const fake = (async (url: string, init: RequestInit) => {
    sent = { url, body: String(init.body) };
    return new Response(JSON.stringify({ ok: true, code: "042917", principal: "octocat", expires_in_s: 600 }), { status: 200 });
  }) as unknown as typeof fetch;
  const result = await requestPairCode("/api/v1/devices/code", "@OctoCat", KEY, () => TS * 1000 + 400, fake);
  assert.deepEqual(result, { ok: true, code: "042917", principal: "octocat", expiresInS: 600 });
  assert.ok(sent);
  const { url, body } = sent as { url: string; body: string };
  assert.equal(url, "/api/v1/devices/code");
  const parsed = JSON.parse(body);
  assert.deepEqual(Object.keys(parsed).sort(), ["principal", "proof", "ts"]);
  assert.equal(parsed.ts, TS);
  assert.equal(parsed.proof, await pairProof("octocat", TS, KEY));
  assert.ok(!body.includes("dummy-key"));
});

test("errors are plain", async () => {
  const reply = (status: number, reason: string) =>
    (async () => new Response(JSON.stringify({ ok: false, reason }), { status })) as unknown as typeof fetch;
  const off = await requestPairCode("/x", "octocat", KEY, undefined, reply(404, "pairing is off"));
  assert.deepEqual(off, { ok: false, message: pairError(404) });
  assert.match(pairError(404), /Pairing is off/);
  const wrong = await requestPairCode("/x", "octocat", KEY, undefined, reply(403, "proof is wrong"));
  assert.ok(!wrong.ok && /Wrong owner key/.test(wrong.message));
  const network = (async () => {
    throw new TypeError("offline");
  }) as unknown as typeof fetch;
  const down = await requestPairCode("/x", "octocat", KEY, undefined, network);
  assert.ok(!down.ok && /reach the gate/.test(down.message));
  const short = await requestPairCode("/x", "octocat", "short", undefined, network);
  assert.ok(!short.ok && /at least 32/.test(short.message));
});

test("countdown", () => {
  assert.equal(countdown(600), "10:00");
  assert.equal(countdown(61.2), "1:02");
  assert.equal(countdown(-3), "0:00");
});
