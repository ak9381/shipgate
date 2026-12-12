/* Run: npm test. The trial result steps: the handle, the code and the template link are there; the key never is. */
import assert from "node:assert/strict";
import { test } from "node:test";
import { isTrialTeam, trialError, trialSteps, tryLine, type TrialResult } from "../src/setupApi.ts";

const R: TrialResult = {
  team_id: "trial-abc123",
  key: "test-key-not-real",
  code: "042917",
  principal: "octocat",
  repo: "octocat/chai-shop",
  expires_at: "2026-12-13T10:00:00Z",
  code_expires_in_s: 600,
  api_url: "https://gate.example",
};

test("steps name the handle, the code and the template, never the key", () => {
  const steps = trialSteps(R);
  assert.equal(steps.length, 8);
  const all = steps.join("\n");
  assert.ok(all.includes("* @octocat"));
  assert.ok(all.includes("042917"));
  assert.ok(all.includes("github.com/ak9381/chai-shop"));
  assert.equal(steps[2], "In your copy, replace the line in .github/CODEOWNERS with: * @octocat, and commit it to main.");
  for (const step of steps) assert.ok(!step.includes(R.key));
});

test("trial steps include the laptop path", () => {
  const steps = trialSteps(R);
  assert.ok(steps.some((s) => s.includes("shipgate registry on")));
  assert.ok(steps.some((s) => s.includes(R.team_id)));
  assert.equal(steps[4], "On your laptop, install the CLI: curl -fsSL https://gate.example/install.sh | sh (Windows: irm https://gate.example/install.ps1 | iex).");
  assert.equal(steps[5], "Set SHIPGATE_TEAM_ID=trial-abc123 and set SHIPGATE_TEAM_KEY to the key shown above, then run shipgate registry on (or shipgate guard on).");
  assert.equal(steps[6], "Run npm install moment@2.29.1. It has known security advisories, so the gate holds it and your phone rings.");
  assert.equal(steps[7], "Run the Release workflow. Your phone rings.");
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
