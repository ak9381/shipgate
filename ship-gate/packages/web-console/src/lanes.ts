/* The Gate canvas has two entry lanes, release and install, that share Call, Reason and Go.
   Pure functions on real gate fields. Kept out of flow.ts so node --test runs them as is (flow.ts pulls in a .tsx). */

import { sentence, type Gate } from "./derive.ts";
import type { NodeId, NState, NView } from "./flow";
import { isInstallGate, sourceLabel } from "./installs.ts";

export type Lane = "release" | "install";

export const INSTALL_IDS = ["package", "pkg_registry", "pkg_osv", "pkg_age", "pkg_scripts", "pkg_typo"] as const;
export const INSTALL_CHECK_IDS = ["pkg_registry", "pkg_osv", "pkg_age", "pkg_scripts", "pkg_typo"] as const;
export const INSTALL_OUTCOME_IDS = ["installed", "rechecked", "rolled_back_install", "held_install", "blocked_install"] as const;
export type InstallNodeId = (typeof INSTALL_IDS)[number];
export type InstallOutcomeId = (typeof INSTALL_OUTCOME_IDS)[number];

/* The release lane's own cards. The shared middle (call, reason, bind) and the record lane belong to both. */
const RELEASE_SIDE = new Set<string>(["change", "npm", "osv", "install", "kind", "sandbox", "resolve", "vulns", "behave", "build", "react", "rehash", "released", "canary", "refused", "held", "blocked"]);
const INSTALL_SIDE = new Set<string>([...INSTALL_IDS, ...INSTALL_OUTCOME_IDS]);

export function laneOf(gate: Gate | null): Lane {
  return isInstallGate(gate) ? "install" : "release";
}

export function laneDim(lane: Lane, id: NodeId): boolean {
  return lane === "install" ? RELEASE_SIDE.has(id) : INSTALL_SIDE.has(id);
}

/* What each install card does, in one line. Shown while it has nothing to report. */
export const INSTALL_DOES: Record<InstallNodeId | InstallOutcomeId, string> = {
  package: "One package version asks to install.",
  pkg_registry: "Reads where the package comes from.",
  pkg_osv: "Looks up malicious and known flaws on OSV.dev.",
  pkg_age: "Checks how long ago it was published.",
  pkg_scripts: "Finds code that runs at install.",
  pkg_typo: "Checks for a look alike name.",
  installed: "Allowed by voice. npm ran.",
  rechecked: "OSV listed it after the install.",
  rolled_back_install: "Taken back out after a re-check.",
  held_install: "Silence or a spoken hold.",
  blocked_install: "A check blocked it.",
};

/* Check id (preinstall.py) to card. Two ids share a card: the stricter decision shows. */
const CARD_OF: Record<string, InstallNodeId> = { registry: "pkg_registry", "6": "pkg_registry", "5": "pkg_osv", "11": "pkg_osv", "1": "pkg_age", "2": "pkg_scripts", "3": "pkg_typo" };
const RANK: Record<string, number> = { block: 3, hold: 2, allow: 1 };
const STATE: Record<string, NState> = { allow: "ok", hold: "held", block: "no" };
const WORD: Record<string, string> = { allow: "Pass", hold: "Held", block: "Blocked" };

export function installNodes(gate: Gate | null): Record<InstallNodeId, NView> {
  const out = {} as Record<InstallNodeId, NView>;
  const name = gate ? String(gate.package || gate.repo || "unknown package") : "";
  out.package = gate
    ? { state: "ok", word: "In", line: gate.ref ? `${name}@${gate.ref}` : name, fact: gate.laptop ? `${sourceLabel(gate)} · ${gate.laptop}` : sourceLabel(gate), active: false }
    : { state: "todo", word: "Waiting", line: INSTALL_DOES.package, active: false };
  const lead: Partial<Record<InstallNodeId, { decision: string; reason: string }>> = {};
  for (const check of gate?.checks ?? []) {
    const card = CARD_OF[String(check?.id)];
    if (!card) continue;
    const decision = String(check.decision);
    if ((RANK[decision] ?? 0) > (RANK[lead[card]?.decision ?? ""] ?? 0)) lead[card] = { decision, reason: String(check.reason ?? "") };
  }
  for (const id of INSTALL_CHECK_IDS) {
    const found = lead[id];
    if (found) out[id] = { state: STATE[found.decision], word: WORD[found.decision], line: sentence(found.reason) || INSTALL_DOES[id], active: false };
    else out[id] = { state: "todo", word: gate ? "Not run" : "To come", line: INSTALL_DOES[id], active: false };
  }
  return out;
}

export function installOutcome(gate: Gate | null): InstallOutcomeId | null {
  if (!gate) return null;
  if (gate.status === "installed") return gate.installed?.alert?.length ? "rechecked" : "installed";
  if (gate.status === "rolled_back") return "rolled_back_install";
  if (gate.status === "blocked" || gate.status === "rejected") return "blocked_install";
  if (gate.status === "held") return "held_install";
  /* Awaiting: no outcome while the call is open; a closed call with no allow is a hold. */
  if (gate.status === "awaiting" && gate.decision !== "allow" && gate.session?.state === "closed") return "held_install";
  return null;
}

const OUTCOME_STATE: Record<InstallOutcomeId, NState> = { installed: "ok", rechecked: "warn", rolled_back_install: "no", held_install: "held", blocked_install: "no" };

export function installOutcomeNodes(gate: Gate | null, blockedLine?: string): Record<InstallOutcomeId, NView> {
  const taken = installOutcome(gate);
  const out = {} as Record<InstallOutcomeId, NView>;
  for (const id of INSTALL_OUTCOME_IDS) {
    if (!taken) out[id] = { state: "todo", word: "To come", line: INSTALL_DOES[id], active: false };
    else if (id !== taken) out[id] = { state: "skip", word: "Not taken", line: INSTALL_DOES[id], active: false };
    else {
      const line = id === "blocked_install" && blockedLine ? blockedLine : INSTALL_DOES[id];
      const fact = id === "installed" || id === "rechecked" ? undefined : "nothing installed";
      out[id] = { state: OUTCOME_STATE[id], word: "Now", line, fact: id === "rolled_back_install" ? undefined : fact, active: true };
    }
  }
  return out;
}

/* A release dependency a person approved on a laptop (the team ledger row the backend adds), on its own line under
   the card's kind line. Words only: the release still makes its call. The row's reason ends "Their reason: ...",
   the person's own words, rendered as text, never as markup. */
export function ledgerLine(gate: Gate | null): string {
  const row = (gate?.checks ?? []).find((check) => check.id === "ledger" && check.decision === "allow") as { package?: string; reason: string } | undefined;
  return row ? `${row.package ?? "dependency"} ${row.reason}` : "";
}
