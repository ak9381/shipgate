/* Run: npm test. The Gate canvas: which lane a gate takes, and how an install gate reads on its lane. */
import assert from "node:assert/strict";
import { test } from "node:test";
import { installNodes, installOutcome, laneDim, laneOf, ledgerLine } from "../src/lanes.ts";
import type { Gate } from "../src/derive.ts";

function g(fields: Record<string, unknown>): Gate {
  return { id: "g_test", kind: "install", repo: "demo-young", status: "awaiting", artefact_sha256: "", ...fields } as Gate;
}
function gateWith(checks: { id: string; decision: string }[]): Gate {
  return g({ checks: checks.map((check) => ({ ...check, name: `check ${check.id}`, reason: `reason ${check.id}` })) });
}

test("lane follows the gate kind", () => {
  assert.equal(laneOf({ kind: "preinstall" } as Gate), "install");
  assert.equal(laneOf({ kind: "install" } as Gate), "install");
  assert.equal(laneOf({ kind: "ci" } as Gate), "release");
  assert.equal(laneOf(null), "release");
});

test("install checks map to their cards", () => {
  const v = installNodes(gateWith([{ id: "1", decision: "hold" }, { id: "5", decision: "allow" }, { id: "2", decision: "block" }]));
  assert.equal(v.pkg_age.state, "held");
  assert.equal(v.pkg_osv.state, "ok");
  assert.equal(v.pkg_scripts.state, "no");
  assert.equal(v.pkg_typo.state, "todo");
});

test("two checks on one card: the stricter one shows", () => {
  const v = installNodes(gateWith([{ id: "registry", decision: "allow" }, { id: "6", decision: "block" }, { id: "11", decision: "hold" }, { id: "5", decision: "allow" }]));
  assert.equal(v.pkg_registry.state, "no");
  assert.equal(v.pkg_osv.state, "held");
});

test("install outcomes", () => {
  assert.equal(installOutcome(g({ status: "installed" })), "installed");
  assert.equal(installOutcome(g({ status: "installed", installed: { alert: [{ id: "MAL-1" }] } })), "rechecked");
  assert.equal(installOutcome(g({ status: "rolled_back" })), "rolled_back_install");
  assert.equal(installOutcome(g({ status: "blocked" })), "blocked_install");
  assert.equal(installOutcome(g({ status: "held" })), "held_install");
  // Awaiting with the call closed and no allow: held. While the call is open: no outcome yet.
  assert.equal(installOutcome(g({ status: "awaiting", session: { state: "closed" } })), "held_install");
  assert.equal(installOutcome(g({ status: "awaiting", session: { state: "awaiting_decision" } })), null);
  assert.equal(installOutcome(null), null);
});

test("the other lane is dimmed, the middle never", () => {
  assert.equal(laneDim("install", "change"), true);
  assert.equal(laneDim("install", "call"), false);
  assert.equal(laneDim("release", "package"), true);
  assert.equal(laneDim("release", "held_install"), true);
  assert.equal(laneDim("install", "blocked"), true);
  for (const id of ["call", "reason", "bind", "audit"] as const) {
    assert.equal(laneDim("install", id), false);
    assert.equal(laneDim("release", id), false);
  }
});

test("package card names its source", () => {
  const v = installNodes(g({ source: "registry proxy", package: "demo-young", ref: "1.0.0" }));
  assert.equal(v.package.fact, "registry proxy");
  assert.equal(v.package.line, "demo-young@1.0.0");
  assert.equal(installNodes(g({ source: "registry proxy", laptop: "dev-mac", package: "demo-young" })).package.fact, "registry proxy · dev-mac");
  assert.equal(installNodes(g({ package: "demo-young" })).package.fact, "source not recorded");
});

test("untrusted check text stays plain text on the card", () => {
  const v = installNodes(g({ checks: [{ id: "3", name: "typosquat", decision: "hold", reason: "<img src=x onerror=alert(1)>" }] }));
  assert.equal(v.pkg_typo.line, "<img src=x onerror=alert(1)>.");
});

test("release dependency card shows the ledger line", () => {
  const gate = g({
    kind: "ci", repo: "demo-payments", change_kind: "dependency",
    checks: [
      { id: "1", name: "publish age", decision: "hold", reason: "package is newer than 72 hours", package: "demo-young@1.0.0" },
      { id: "ledger", name: "team ledger", decision: "allow", reason: "approved on a laptop by alice on 2026-12-11. Their reason: we need it for the console build", package: "demo-young@1.0.0" },
    ],
  });
  assert.equal(ledgerLine(gate), "demo-young@1.0.0 approved on a laptop by alice on 2026-12-11. Their reason: we need it for the console build");
  assert.equal(ledgerLine(g({ checks: [{ id: "ledger", name: "team ledger", decision: "block", reason: "blocked on a laptop by bob on 2026-12-11" }] })), "");
  assert.equal(ledgerLine(null), "");
});
