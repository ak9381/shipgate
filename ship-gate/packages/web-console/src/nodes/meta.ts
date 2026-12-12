/* Page ids and titles for #/node/<id>. */

import type { NodeId } from "../flow";
import type { InstallNodeId, InstallOutcomeId } from "../lanes";

/* Install lane cards open Installs and security, not a card page. */
export type PageId = Exclude<NodeId, InstallNodeId | InstallOutcomeId> | "judges" | "replica";

export const TITLES: Record<PageId, string> = {
  change: "Change",
  npm: "npm registry",
  osv: "OSV.dev",
  install: "Install code",
  kind: "Checks",
  sandbox: "Sandbox",
  resolve: "Resolve",
  vulns: "Vulnerabilities",
  behave: "Install behaviour",
  build: "Build and tests",
  react: "React security",
  call: "Call",
  reason: "Reason",
  bind: "Go",
  rehash: "Re-hash",
  released: "Released",
  canary: "Canary",
  refused: "Refused 409",
  held: "Held",
  blocked: "Blocked",
  audit: "Audit chain",
  cloud: "Cloud Logging",
  latency: "Latency",
  cost: "Cost",
  approvers: "Approvers",
  judges: "Judges’ evidence",
  replica: "Without Ship Gate",
};

export const ORDER: PageId[] = [
  "change", "npm", "osv", "install", "kind", "sandbox", "resolve", "vulns", "behave", "build", "react",
  "call", "reason", "bind", "rehash", "released", "canary", "refused", "held", "blocked",
  "audit", "cloud", "latency", "cost", "approvers", "judges",
];

export function isPageId(id: string): id is PageId {
  return id in TITLES;
}
