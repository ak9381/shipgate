/* Run: npm test. The Judges' page says which agent runtime ran, and never claims ADK that did not run. */
import assert from "node:assert/strict";
import { test } from "node:test";
import { agentLine } from "../src/derive.ts";

test("judges row says which agent runtime ran", () => {
  assert.equal(agentLine({ installed: true, mode: "adk", last_run: null }), "ADK installed, not yet run");
  assert.equal(agentLine({ installed: true, mode: "adk", last_run: "adk" }), "ADK ran");
  assert.equal(agentLine({ installed: false, mode: "local", last_run: null }), "local tools (ADK not installed)");
  assert.equal(agentLine({ installed: false, mode: "local", last_run: "local" }), "local tools (ADK not installed)");
  // Installed but the last run fell back: say local, never ADK.
  assert.equal(agentLine({ installed: true, mode: "adk", last_run: "local" }), "local tools ran (ADK installed)");
  assert.equal(agentLine({ installed: true, mode: "local", last_run: null }), "local tools (ADK installed, not in use)");
  assert.equal(agentLine(null), "not loaded");
});
