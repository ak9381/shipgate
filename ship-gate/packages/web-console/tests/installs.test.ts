/* Run: npm test. Which tab a URL opens, and the install findings in the order the call says them. */
import assert from "node:assert/strict";
import { test } from "node:test";
import { allFindings, findingGroups, laptopLine, osvUrl, sourceLabel, spokenRisks, tabFromUrl, toolsLine, verdictLine } from "../src/installs.ts";
import type { Gate } from "../src/derive.ts";

test("a hash picks the tab", () => {
  assert.deepEqual(tabFromUrl("", "#/installs"), { tab: "installs", gate: null });
  assert.deepEqual(tabFromUrl("", "#/installs/g_abc123"), { tab: "installs", gate: "g_abc123" });
  assert.deepEqual(tabFromUrl("?page=installs", "#/"), { tab: "releases" });
  // Setup, demo and card pages are not tabs.
  assert.equal(tabFromUrl("", "#/setup"), null);
  assert.equal(tabFromUrl("", "#/demo"), null);
  assert.equal(tabFromUrl("", "#/node/judges"), null);
  // An id that is not a gate id is dropped, never used.
  assert.deepEqual(tabFromUrl("", "#/installs/<img src=x>"), { tab: "installs", gate: null });
});

test("?page= and a ?gate= link pick the tab when there is no hash", () => {
  assert.deepEqual(tabFromUrl("?page=installs", ""), { tab: "installs", gate: null });
  assert.deepEqual(tabFromUrl("?page=installs&gate=g_1", ""), { tab: "installs", gate: "g_1" });
  assert.deepEqual(tabFromUrl("?page=releases", ""), { tab: "releases" });
  // A gate link opens the page for that gate's kind.
  assert.deepEqual(tabFromUrl("?gate=g_1", "", "install"), { tab: "installs", gate: "g_1" });
  assert.deepEqual(tabFromUrl("?gate=g_1", "", "preinstall"), { tab: "installs", gate: "g_1" });
  assert.deepEqual(tabFromUrl("?gate=g_1", "", "ci"), { tab: "releases" });
  assert.deepEqual(tabFromUrl("?gate=g_1", ""), { tab: "releases" });
  assert.deepEqual(tabFromUrl("?tour=1", ""), { tab: "releases" });
  // A bare URL is the home page.
  assert.equal(tabFromUrl("", ""), null);
});

/* The same twelve findings as backend tests/test_spoken_risks.py, plus install scripts not inspected. */
function gate(): Gate {
  const items = [
    ...["young-g", "young-h", "young-i", "young-j"].map((n) => ({ kind: "young", package: `${n}@1.0.0`, text: `${n}@1.0.0 was published less than 72 hours ago.` })),
    { kind: "unread", package: "", text: "The publish time of 2 dependencies were not read, so a person checks them." },
    ...[["cve-c", "CVE-2022-24785"], ["cve-d", "CVE-2023-0001"], ["cve-e", "CVE-2023-0002"]].map(([n, id]) => ({ kind: "advisory", package: `${n}@1.0.0`, id, text: `OSV lists GHSA-x-${n}, ${id} for ${n}@1.0.0.` })),
    { kind: "unknown", package: "unknown-f@1.0.0", id: "advisory-unknown", text: "advisory state for unknown-f@1.0.0 is unknown; fail closed." },
    ...["mal-a", "mal-b", "mal-c"].map((n, i) => ({ kind: "malicious", package: `${n}@1.0.0`, id: `MAL-2026-${i}`, text: `${n}@1.0.0 is listed as malicious (MAL-2026-${i}).` })),
  ];
  return {
    id: "g_1",
    kind: "preinstall",
    repo: "top",
    package: "top",
    ref: "1.0.0",
    status: "blocked",
    decision: "block",
    artefact_sha256: "ab".repeat(32),
    checks: [
      { id: "2", name: "install scripts", decision: "block", reason: "install scripts were not inspected" },
      { id: "deps", name: "dependencies", decision: "block", reason: "many", items },
    ],
    findings: [
      { rule_id: "preinstall-2", severity: "block", summary: "install scripts were not inspected", detail: "install scripts" },
      { rule_id: "preinstall-deps", severity: "block", summary: "many", detail: "dependencies" },
      { rule_id: "route", severity: "high", summary: "process", detail: "route" },
    ],
  };
}

test("findings group malicious first, then unknown, CVEs, under 72 hours, not read, then the other checks", () => {
  const groups = findingGroups(gate());
  assert.deepEqual(groups.map((group) => group.kind), ["malicious", "unknown", "advisory", "young", "unread", "other"]);
  assert.equal(groups[0].rows.length, 3);
  assert.equal(groups[0].rows[0].url, "https://osv.dev/vulnerability/MAL-2026-0");
  assert.equal(groups[1].rows[0].url, null, "advisory-unknown is not an OSV id");
  assert.deepEqual(groups[5].rows.map((row) => row.text), ["Install scripts were not inspected."]);
  // A line that starts with a package name keeps the name as written.
  assert.equal(groups[0].rows[0].text, "mal-a@1.0.0 is listed as malicious (MAL-2026-0).");
});

test("the phone's count: every dependency item plus the other findings", () => {
  assert.equal(allFindings(gate()).length, 13);
});

test("the spoken lines match the backend word for word", () => {
  const { lines, more } = spokenRisks(gate());
  assert.equal(lines[0], "Three dependencies are listed as malicious, including mal-a at 1.0.0.");
  assert.ok(lines.includes("The advisory state of one dependency is unknown, unknown-f at 1.0.0."));
  assert.equal(lines.length, 5);
  assert.equal(more, 1);
  assert.equal(lines[2], "Install scripts were not inspected", "a blocking check is said before the held groups, as in _hold_reasons");
  assert.equal(verdictLine(gate()), "Blocked. 3 dependencies are listed as malicious.");
});

test("an install/check gate: advisory findings are not counted twice in the groups", () => {
  const g: Gate = {
    id: "g_2",
    kind: "install",
    repo: "x",
    status: "blocked",
    decision: "block",
    artefact_sha256: "",
    checks: [{ id: "deps", name: "dependencies", decision: "block", reason: "", items: [{ kind: "malicious", package: "m@1.0.1", id: "MAL-1", text: "m@1.0.1 is listed as malicious (MAL-1)." }] }],
    findings: [
      { rule_id: "scripts-not-inspected", severity: "medium", summary: "install scripts were not inspected" },
      { rule_id: "MAL-1", severity: "block", summary: "m@1.0.1 is listed as malicious (MAL-1)" },
    ],
  };
  assert.deepEqual(findingGroups(g).map((group) => [group.kind, group.rows.length]), [["malicious", 1], ["other", 1]]);
  assert.deepEqual(spokenRisks(g).lines, ["One dependency is listed as malicious, m at 1.0.1.", "Install scripts were not inspected"]);
  assert.equal(verdictLine(g), "Blocked. 1 dependency is listed as malicious.");
});

test("only real OSV ids become links", () => {
  assert.equal(osvUrl("GHSA-abcd-1234"), "https://osv.dev/vulnerability/GHSA-abcd-1234");
  assert.equal(osvUrl("javascript:alert(1)"), null);
  assert.equal(osvUrl("scripts-not-inspected"), null);
});

test("one package with two advisories counts as one dependency, as the backend says it", () => {
  const items = ["GHSA-a", "GHSA-b"].map((id) => ({ kind: "advisory", package: "p@1.0.0", id, text: `OSV lists ${id} for p@1.0.0.` }));
  const g: Gate = {
    id: "g_3",
    kind: "install",
    repo: "x",
    status: "held",
    decision: "hold",
    artefact_sha256: "",
    checks: [{ id: "deps", name: "dependencies", decision: "hold", reason: "", items }],
    findings: items.map((item) => ({ rule_id: item.id, severity: "high", summary: item.text })),
  };
  // live_relay._dependency_risks counts distinct packages for advisories: n = 1, so "a known advisory".
  assert.deepEqual(spokenRisks(g).lines, ["One dependency has a known advisory, GHSA-a."]);
  assert.equal(verdictLine(g), "Held. 1 dependency has a known advisory.");
  assert.equal(findingGroups(g)[0].rows.length, 2, "the screen still lists both advisories");
});

test("install source and laptop line", () => {
  assert.equal(sourceLabel({ source: "registry proxy" } as Gate), "registry proxy");
  assert.equal(sourceLabel({} as Gate), "source not recorded");
  assert.equal(laptopLine({ laptop: "dev-mac", guard: "proxy", last_seen: "2026-12-13T08:00:00Z",
    last_decision: { package: "demo-young@1.0.0", decision: "held" } }), "dev-mac · proxy · held demo-young@1.0.0");
  // A laptop that has not asked for anything yet says so.
  assert.equal(laptopLine({ laptop: "dev-mac", guard: "on", last_seen: "2026-12-13T08:00:00Z" }), "dev-mac · on · no install yet");
});

test("the tools line names what the investigator asked for, and never calls the fake Gemini", () => {
  const all = ["osv_lookup", "registry_facts", "install_scripts", "file_list_diff"];
  assert.equal(toolsLine({ tool_calls: all, provider_label: "gemini" } as Gate), "Gemini asked: OSV, registry, scripts, file diff");
  assert.equal(toolsLine({ tool_calls: ["osv_lookup"], provider_label: "fake-LLM" } as Gate), "fake-LLM asked: OSV");
  assert.equal(toolsLine({} as Gate), "");
});
