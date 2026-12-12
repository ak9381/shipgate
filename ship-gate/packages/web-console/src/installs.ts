/* The Installs and security page, as pure functions: which tab a URL opens, and how an install gate's
   findings read. No React and no runtime imports, so node --test runs it as is.
   The grouping and wording copy the backend (live_relay._dependency_risks, _hold_reasons) and the phone
   (phone.js findingLines). They read the dependency check's items; they never group findings a second way. */

import type { Gate } from "./derive";

export type DepItem = { kind?: string; package?: string; id?: string; text?: string; count?: number };
export type Tone = "blocked" | "held" | "allowed" | "unchecked";

/* engine.INSTALL_KINDS */
export function isInstallGate(gate: { kind?: string } | null | undefined): boolean {
  return gate?.kind === "install" || gate?.kind === "preinstall";
}

export type Tab = { tab: "installs"; gate: string | null } | { tab: "releases" };

const GATE_ID = /^[\w-]{1,64}$/;

/* Which tab a URL opens. A hash wins (#/installs, #/installs/<id>, #/ for releases). With no hash:
   ?page=installs or ?page=releases, else the kind of a ?gate= link when it is known.
   Null: not a tab URL (a bare URL, the setup and demo pages, or a card page). */
export function tabFromUrl(search: string, hash: string, linkedKind?: string | null): Tab | null {
  const installs = /^#\/installs(?:\/([^/?#]*))?$/.exec(hash);
  if (installs) return { tab: "installs", gate: installs[1] && GATE_ID.test(installs[1]) ? installs[1] : null };
  if (/^#\/(node\/|setup$|demo$)/.test(hash)) return null;
  if (hash !== "") return { tab: "releases" };
  const query = new URLSearchParams(search);
  const linked = query.get("gate");
  const gate = linked && GATE_ID.test(linked) ? linked : null;
  const page = query.get("page");
  if (page === "installs") return { tab: "installs", gate };
  if (page === "releases") return { tab: "releases" };
  if (gate && isInstallGate({ kind: linkedKind ?? undefined })) return { tab: "installs", gate };
  if (query.has("gate") || query.has("tour") || query.has("focus")) return { tab: "releases" };
  return null;
}

/* ------------------------------------------------------------ decision and status */

export function toneOf(gate: Gate): Tone {
  if (gate.fail_closed || gate.decision === "block") return "blocked";
  if (gate.decision === "hold") return "held";
  if (gate.decision === "allow") return "allowed";
  return "unchecked";
}

export const TONE_WORD: Record<Tone, string> = { blocked: "Blocked", held: "Held", allowed: "Allowed", unchecked: "Not checked" };

/* awaiting, installed, rolled back: what happened to the install after the check. */
export function statusWord(gate: Gate): string {
  if (gate.status === "installed") return "Installed";
  if (gate.status === "rolled_back") return "Rolled back";
  if (["clear", "allowed_once", "allow_once_granted"].includes(gate.status)) return "Allowed, not installed yet";
  if (["blocked", "rejected", "stopped"].includes(gate.status)) return "Not installed";
  return "Awaiting the phone";
}

/* Which door asked: "laptop npm guard", "shipgate install" or "registry proxy" (engine.install_source). */
export function sourceLabel(gate: Gate): string {
  return gate.source || "source not recorded";
}

const TOOL_WORD: Record<string, string> = { osv_lookup: "OSV", registry_facts: "registry", install_scripts: "scripts", file_list_diff: "file diff" };

/* "Gemini asked: OSV, registry, scripts, file diff". The fake model is never named Gemini. "" when no tool ran. */
export function toolsLine(gate: Gate): string {
  const names = (gate.tool_calls ?? []).map((name) => TOOL_WORD[name]).filter(Boolean);
  if (!names.length) return "";
  const who = gate.provider_label === "gemini" ? "Gemini" : gate.provider_label || "fake-LLM";
  return `${who} asked: ${names.join(", ")}`;
}

/* One row of the Laptops panel (GET /api/v1/laptops). The label is text only, never markup. */
export type Laptop = {
  team?: string;
  laptop: string;
  guard: string;
  last_seen: string;
  last_decision?: { package?: string; decision?: string; gate_id?: string; at?: string };
};

export function laptopLine(row: Laptop): string {
  const last = row.last_decision?.decision ? `${row.last_decision.decision} ${row.last_decision.package ?? ""}`.trim() : "no install yet";
  return `${row.laptop} · ${row.guard} · ${last}`;
}

export function packageLabel(gate: Gate): string {
  const name = gate.package || gate.repo || "unknown package";
  return gate.ref ? `${name}@${gate.ref}` : name;
}

/* ------------------------------------------------------------ findings */

const PROCESS_CHECKS = new Set(["route", "saved reason", "undecided"]);
const OSV_ID = /^(MAL|GHSA|CVE|PYSEC|RUSTSEC|GO|OSV)-[A-Za-z0-9._:-]+$/;
const COUNT = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"];

function depItems(gate: Gate): DepItem[] {
  const deps = (gate.checks ?? []).find((check) => check?.id === "deps" && Array.isArray(check.items) && check.items.length);
  return (deps?.items ?? []).filter((item): item is DepItem => Boolean(item) && typeof item === "object");
}

function sentence(text: string): string {
  return text.replace(/\.+$/, "") + ".";
}

/* Display only: a capital first letter. A line that starts with a package spec (name@version) keeps it as
   written, so a package name is never changed. */
export function cap(text: string): string {
  return /^\S*@/.test(text) ? text : text.charAt(0).toUpperCase() + text.slice(1);
}

export function osvUrl(id: string | undefined): string | null {
  return id && OSV_ID.test(id) ? `https://osv.dev/vulnerability/${encodeURIComponent(id)}` : null;
}

/* Every finding, as the phone lists them under "All findings (N)". */
export function allFindings(gate: Gate): string[] {
  const items = depItems(gate);
  return (gate.findings ?? [])
    .filter((finding) => !PROCESS_CHECKS.has(String(finding.detail ?? "").toLowerCase()))
    .flatMap((finding) => (items.length && finding.rule_id === "preinstall-deps" ? items.map((item) => String(item.text ?? "")) : [String(finding.summary ?? "")]))
    .filter(Boolean)
    .map(cap);
}

/* Findings outside the dependency groups, most serious first (a malicious listing, then blocks). */
function otherFindings(gate: Gate) {
  const items = depItems(gate);
  const said = new Set(items.map((item) => String(item.text ?? "")));
  const rank = (finding: { rule_id?: string; severity?: string }) => (String(finding.rule_id ?? "").startsWith("MAL-") ? 0 : finding.severity === "block" ? 1 : 2);
  return (gate.findings ?? [])
    .filter((finding) => !PROCESS_CHECKS.has(String(finding.detail ?? "").toLowerCase()))
    .filter((finding) => !(items.length && (finding.rule_id === "preinstall-deps" || said.has(sentence(String(finding.summary ?? ""))))))
    .sort((a, b) => rank(a) - rank(b));
}

export type Group = { kind: string; title: string; tone: Tone; rows: { text: string; id?: string; url: string | null }[] };

const GROUPS: { kind: string; title: string; tone: Tone }[] = [
  { kind: "malicious", title: "Listed as malicious", tone: "blocked" },
  { kind: "unknown", title: "Advisory state unknown", tone: "blocked" },
  { kind: "advisory", title: "Known CVEs or advisories", tone: "held" },
  { kind: "young", title: "Published less than 72 hours ago", tone: "held" },
  { kind: "unread", title: "Publish time not read", tone: "held" },
];

/* The groups in the order the call says them, then the checks outside them (install scripts and the rest). */
export function findingGroups(gate: Gate): Group[] {
  const items = depItems(gate);
  const out: Group[] = [];
  for (const group of GROUPS) {
    const rows = items.filter((item) => item.kind === group.kind).map((item) => ({ text: cap(String(item.text ?? "")), id: item.id, url: osvUrl(item.id) }));
    if (rows.length) out.push({ ...group, rows });
  }
  const others = otherFindings(gate);
  const other = others.map((finding) => ({ text: cap(sentence(String(finding.summary ?? ""))), id: finding.rule_id, url: osvUrl(finding.rule_id) }));
  const blocks = others.some((finding) => finding.severity === "block" || String(finding.rule_id ?? "").startsWith("MAL-"));
  if (other.length) out.push({ kind: "other", title: items.length ? "Other checks" : "Findings", tone: blocks ? "blocked" : "held", rows: other });
  return out;
}

function said(pkg: string): string {
  const at = pkg.lastIndexOf("@");
  const name = at >= 0 ? pkg.slice(0, at) : "";
  return name ? `${name.replace(/^@+/, "").split("/").join(" slash ")} at ${pkg.slice(at + 1)}` : pkg;
}

/* live_relay._dependency_risks: the dependency findings as spoken lines, word for word. */
function dependencyRisks(items: DepItem[]): { summary: string; severity: string; malicious: boolean }[] {
  const out = [];
  for (const kind of ["malicious", "unknown", "advisory", "young", "unread"]) {
    const group = items.filter((item) => item.kind === kind);
    if (!group.length) continue;
    const n = kind === "advisory" ? new Set(group.map((item) => item.package)).size : group.length;
    const many = n > 1;
    const word = n < COUNT.length ? COUNT[n] : String(n);
    const Word = word.charAt(0).toUpperCase() + word.slice(1);
    const first = said(String(group[0].package ?? ""));
    const tail = !first ? "." : many ? `, including ${first}.` : `, ${first}.`;
    let line: string;
    if (kind === "malicious") line = `${Word} ${many ? "dependencies are" : "dependency is"} listed as malicious${tail}`;
    else if (kind === "unknown") line = `The advisory state of ${word} ${many ? "dependencies is" : "dependency is"} unknown${tail}`;
    else if (kind === "advisory") {
      const ident = String(group[0].id ?? "");
      const cves = group.every((item) => String(item.id ?? "").startsWith("CVE-"));
      const label = cves ? (many ? "known CVEs" : "a known CVE") : many ? "known advisories" : "a known advisory";
      line = `${Word} ${many ? "dependencies have" : "dependency has"} ${label}, ${many ? "including " : ""}${ident}.`;
    } else if (kind === "young") line = `${Word} ${many ? "dependencies were" : "dependency was"} published less than 72 hours ago${tail}`;
    else line = String(group[0].text ?? "");
    out.push({ summary: line, severity: kind === "malicious" || kind === "unknown" ? "block" : "high", malicious: kind === "malicious" });
  }
  return out;
}

/* live_relay._hold_reasons: at most five lines for the call, most serious first, and how many are left. */
export function spokenRisks(gate: Gate): { lines: string[]; more: number } {
  const grouped = dependencyRisks(depItems(gate));
  const other = otherFindings(gate).map((finding) => ({
    summary: cap(String(finding.summary ?? "")),
    severity: String(finding.severity ?? ""),
    malicious: String(finding.rule_id ?? "").startsWith("MAL-"),
  }));
  const rank = (risk: { severity: string; malicious: boolean }) => (risk.malicious ? 0 : risk.severity === "block" ? 1 : 2);
  const risks = [...grouped, ...other].sort((a, b) => rank(a) - rank(b));
  return { lines: risks.slice(0, 5).map((risk) => risk.summary), more: Math.max(0, risks.length - 5) };
}

/* One line under the verdict, for example "Blocked. 1 dependency is listed as malicious." */
export function verdictLine(gate: Gate): string {
  const tone = toneOf(gate);
  const head = gate.status === "rolled_back" ? "Rolled back" : TONE_WORD[tone];
  const groups = findingGroups(gate);
  const top = groups[0];
  if (!top) return tone === "allowed" ? `${head}. No check held it.` : `${head}.`;
  /* Count like live_relay._dependency_risks: distinct packages for advisories, one per item otherwise. */
  const items = depItems(gate).filter((item) => item.kind === top.kind);
  const n = top.kind === "advisory" ? new Set(items.map((item) => item.package)).size : top.rows.length;
  const deps = n === 1 ? "1 dependency" : `${n} dependencies`;
  const why: Record<string, string> = {
    malicious: `${deps} ${n === 1 ? "is" : "are"} listed as malicious.`,
    unknown: `The advisory state of ${deps} is unknown.`,
    advisory: `${deps} ${n === 1 ? "has a known advisory" : "have known advisories"}.`,
    young: `${deps} ${n === 1 ? "was" : "were"} published less than 72 hours ago.`,
    unread: top.rows[0]?.text ?? "",
  };
  const total = allFindings(gate).length;
  return `${head}. ${why[top.kind] ?? `${total} ${total === 1 ? "finding needs" : "findings need"} a person.`}`.replace(/^(\w)/, (c) => c.toUpperCase());
}

/* ------------------------------------------------------------ timeline */

const DECISION_INTENTS = new Set(["go", "allow_once", "allow_install", "load_it"]);
const FINAL = new Set(["blocked", "rejected", "stopped", "rolled_back"]);

export type Step = { label: string; at: string | null; done: boolean };

export function timeline(gate: Gate): { steps: Step[]; final: boolean } {
  const list = gate.audit_events ?? [];
  const find = (test: (kind: string, body: Record<string, unknown>) => boolean) => list.find((event) => test(event.kind, event.payload ?? {}));
  const last = (kind: string) => [...list].reverse().find((event) => event.kind === kind);
  const checked = find((kind) => kind === "scan.completed") ?? find((kind) => kind === "gate.opened");
  const called = find((kind) => kind === "voice.alerted" || kind === "page.pushed");
  const allowed = find((kind, body) => (kind === "voice.decision" && body.accepted === true && DECISION_INTENTS.has(String(body.intent))) || kind === "tool.go" || kind === "allow_once.consumed");
  const installed = find((kind) => kind === "install.installed");
  const rechecked = last("install.rechecked");
  const rolled = find((_kind, body) => body.effect === "rolled_back");
  const step = (label: string, event: { ts?: string } | undefined, done = Boolean(event)): Step => ({ label, at: event?.ts ?? null, done });
  return {
    steps: [
      step("Checked", checked),
      step("Called", called),
      step("Allowed", allowed, Boolean(allowed) || ["clear", "allowed_once", "allow_once_granted", "installed"].includes(gate.status)),
      step("Installed", installed, Boolean(installed) || gate.status === "installed"),
      step("Re-checked", rechecked),
      step("Rolled back", rolled, Boolean(rolled) || gate.status === "rolled_back"),
    ],
    final: FINAL.has(gate.status),
  };
}
