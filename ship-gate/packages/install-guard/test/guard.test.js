import assert from "node:assert/strict";
import { test } from "node:test";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import { addedPackages, aliasSpec, configuredApi, laptopLabel, partialParse, requestedTarget, signedHeaders, toolCommand } from "../lib/guard.js";

const dryRun = "add lodahs 0.0.1\nadd left-pad 1.3.0\nchange is-odd 1.0.0 => 3.0.1\n{\"added\":2}\n";

test("test_shim_reports_the_requested_package_not_the_project", () => {
  const added = addedPackages(dryRun);
  assert.deepEqual(added.map((pkg) => `${pkg.name}@${pkg.version}`), ["lodahs@0.0.1", "left-pad@1.3.0", "is-odd@3.0.1"]);
  assert.deepEqual(requestedTarget(["left-pad@^1.3.0"], added), { name: "left-pad", version: "1.3.0" });
  assert.deepEqual(requestedTarget(["@scope/pkg@2"], [{ name: "@scope/pkg", version: "2.0.0" }]), { name: "@scope/pkg", version: "2.0.0" });
  // a flag value before the spec is skipped when the spec is in the added list
  assert.deepEqual(requestedTarget(["./dir", "left-pad"], added), { name: "left-pad", version: "1.3.0" });
  assert.equal(requestedTarget([], added), null);
});

test("test_shim_refuses_a_partial_parse", () => {
  const text = "add a 1.0.0\n{\"added\":2}\n";
  assert.match(partialParse(text, { added: 2 }), /1 of 2/);
  // change lines are not adds
  assert.match(partialParse("change b 1.0.0 => 2.0.0\n", { added: 1 }), /0 of 1/);
  assert.match(partialParse(text, { added: "two" }), /unreadable/);
  assert.match(partialParse(text, { added: -1 }), /unreadable/);
  assert.equal(partialParse(dryRun, { added: 2 }), "");
  assert.equal(partialParse("", { added: 0 }), "");
  assert.equal(partialParse("", {}), "");
});

test("test_shim_refuses_npm_alias_specs", () => {
  assert.equal(aliasSpec(["x@npm:evil@1.0.0"]), "x@npm:evil@1.0.0");
  assert.equal(aliasSpec(["left-pad@1.3.0", "npm:evil"]), "npm:evil");
  assert.equal(aliasSpec(["left-pad@1.3.0", "@scope/pkg@2"]), "");
});

test("test_shim_reads_the_gate_saved_by_setup", () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "shipgate-home-"));
  assert.equal(configuredApi(home), "");
  fs.mkdirSync(path.join(home, ".shipgate"));
  fs.writeFileSync(path.join(home, ".shipgate", "config.json"), '{"api_url": "https://gate.example.test"}');
  assert.equal(configuredApi(home), "https://gate.example.test");
  fs.writeFileSync(path.join(home, ".shipgate", "config.json"), "not json");
  assert.equal(configuredApi(home), "");
});

test("test_shim_runs_npm_cli_js_with_node_on_windows", () => {
  const real = "C:\\Program Files\\nodejs\\npm.cmd";
  const cli = (tool) => `C:\\Program Files\\nodejs\\node_modules\\npm\\bin\\${tool}-cli.js`;
  const all = (p) => p === cli("npm") || p === cli("npx");
  assert.deepEqual(toolCommand(real, "npm", "win32", all, "C:\\node.exe"), ["C:\\node.exe", [cli("npm")]]);
  assert.deepEqual(toolCommand(real, "npx", "win32", all, "C:\\node.exe"), ["C:\\node.exe", [cli("npx")]]);
  // npm.cmd itself is never the command, and a missing npm-cli.js fails closed.
  assert.equal(toolCommand(real, "npm", "win32", () => false, "C:\\node.exe"), null);
});

test("test_shim_runs_npm_and_its_npx_sibling_on_posix", () => {
  const exists = (p) => p === "/usr/local/bin/npm" || p === "/usr/local/bin/npx";
  assert.deepEqual(toolCommand("/usr/local/bin/npm", "npm", "linux", exists), ["/usr/local/bin/npm", []]);
  assert.deepEqual(toolCommand("/usr/local/bin/npm", "npx", "linux", exists), ["/usr/local/bin/npx", []]);
  assert.equal(toolCommand("/usr/local/bin/npm", "npx", "linux", () => false), null);
});

test("test_shim_sends_the_same_laptop_label_as_the_cli", () => {
  // cli/shipgate.py laptop_label: the hostname's first label, other characters made "-", at most 40.
  assert.equal(laptopLabel("Dev Mac_2.local"), "Dev-Mac-2");
  assert.equal(laptopLabel("x".repeat(60)), "x".repeat(40));
  assert.equal(laptopLabel(""), "");
});

test("signs the body with the team key when both team id and key are set", () => {
  const raw = '{"package_name":"demo-young"}';
  const headers = signedHeaders(raw, { SHIPGATE_TEAM_ID: "trial-x", SHIPGATE_TEAM_KEY: "k".repeat(64) + "\n" });
  assert.equal(headers["x-shipgate-team"], "trial-x");
  assert.equal(headers["x-shipgate-signature"], "sha256=" + crypto.createHmac("sha256", "k".repeat(64)).update(raw).digest("hex"));
});

test("stays unsigned without a team key", () => {
  assert.deepEqual(signedHeaders("{}", { SHIPGATE_TEAM_ID: "trial-x" }), { "content-type": "application/json" });
  assert.deepEqual(signedHeaders("{}", {}), { "content-type": "application/json" });
});
