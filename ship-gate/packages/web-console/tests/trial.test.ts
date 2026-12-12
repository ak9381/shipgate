/* Run: npm test. The trial result steps: the handle, the code and the template link are there; the key never is. */
import assert from "node:assert/strict";
import { test } from "node:test";
import { isTrialTeam, trialError, trialSteps, tryLine, type TrialResult } from "../src/setupApi.ts";

const R: TrialResult = {
  team_id: "trial-abc123",
  key: "k-SECRET-0123456789abcdef0123456789",
  code: "042917",
  principal: "octocat",
  repo: "octocat/chai-shop",
  expires_at: "2026-12-13T10:00:00Z",
  code_expires_in_s: 600,
  api_url: "https://gate.example",
};

test("steps name the handle, the code and the template, never the key", () => {
  const steps = trialSteps(R);
  assert.equal(steps.length, 5);
  const all = steps.join("\n");
  assert.ok(all.includes("* @octocat"));
  assert.ok(all.includes("042917"));
  assert.ok(all.includes("github.com/ak9381/chai-shop"));
  assert.equal(steps[2], "In your copy, replace the line in .github/CODEOWNERS with: * @octocat, and commit it to main.");
  for (const step of steps) assert.ok(!step.includes(R.key));
});

test("line 1 names Gemini Live only when the server runs it", () => {
  assert.equal(tryLine(true), "Try a release on this laptop. Gemini Live answers.");
  assert.equal(tryLine(false), "Try a release on this laptop. Answer by voice or typing.");
  assert.ok(!/Gemini/.test(tryLine(false)));
});

test("trial teams are spotted by prefix", () => {
  assert.equal(isTrialTeam("trial-abc"), true);
  assert.equal(isTrialTeam("acme"), false);
  assert.equal(isTrialTeam(undefined), false);
});

test("each error gets plain words", () => {
  assert.match(trialError(404, {}), /off/);
  assert.match(trialError(400, { reason: "repo must be owner/name" }), /owner\/name/);
  assert.match(trialError(429, { retry_after_seconds: 7200 }), /2 h/);
  assert.match(trialError(503, {}), /cannot/);
});
