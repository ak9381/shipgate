import { spawnSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const binDir = path.resolve(here, "..", "bin");
const GATED = new Set(["install", "i", "add", "update", "up", "ci"]);

export function findRealNpm(env = process.env) {
  if (env.SHIPGATE_REAL_NPM) return env.SHIPGATE_REAL_NPM;
  const parts = (env.PATH || "").split(path.delimiter).filter((entry) => {
    try {
      return path.resolve(entry) !== binDir;
    } catch {
      return true;
    }
  });
  for (const dir of parts) {
    const candidate = path.join(dir, process.platform === "win32" ? "npm.cmd" : "npm");
    if (fs.existsSync(candidate)) return candidate;
  }
  return null;
}

function envWithoutShim(env) {
  const next = { ...env };
  next.PATH = (env.PATH || "")
    .split(path.delimiter)
    .filter((entry) => {
      try {
        return path.resolve(entry) !== binDir;
      } catch {
        return true;
      }
    })
    .join(path.delimiter);
  return next;
}

// The gate saved by `shipgate setup` (only an address, never a key), or "".
/* cli/shipgate.py laptop_label: the hostname's first label, other characters made "-", at most 40. A label only,
   never auth; the gate drops anything that is not a short plain label. */
export function laptopLabel(hostname = os.hostname()) {
  return String(hostname || "").split(".")[0].replace(/[^A-Za-z0-9-]/g, "-").slice(0, 40);
}

// A team (or trial) key signs the body like the CLI does, so the gate is scoped to that team's phone.
// No key: unsigned, as before (the gate then has no team).
export function signedHeaders(raw, env = process.env) {
  const headers = { "content-type": "application/json" };
  const team = (env.SHIPGATE_TEAM_ID || "").trim();
  const key = (env.SHIPGATE_TEAM_KEY || "").trim();
  if (team && key) {
    headers["x-shipgate-team"] = team;
    headers["x-shipgate-signature"] = "sha256=" + crypto.createHmac("sha256", key).update(raw).digest("hex");
  }
  return headers;
}

export function configuredApi(home = os.homedir()) {
  try {
    const value = JSON.parse(fs.readFileSync(path.join(home, ".shipgate", "config.json"), "utf8")).api_url;
    return typeof value === "string" ? value.trim() : "";
  } catch {
    return "";
  }
}

function commandName(argv) {
  for (const arg of argv) {
    if (!arg.startsWith("-")) return arg;
  }
  return "";
}

function readPackage(cwd) {
  try {
    return JSON.parse(fs.readFileSync(path.join(cwd, "package.json"), "utf8"));
  } catch {
    return {};
  }
}

function extractDeps(node, out = [], depth = 0) {
  if (depth > 6 || out.length >= 500 || node == null) return out;
  if (Array.isArray(node)) {
    for (const item of node) extractDeps(item, out, depth + 1);
    return out;
  }
  if (typeof node === "object") {
    if (typeof node.name === "string" && (node.version || node.resolved || node.spec)) {
      out.push({
        name: node.name,
        version: node.version || null,
        spec: node.spec || node.resolved || "",
      });
    }
    for (const value of Object.values(node)) extractDeps(value, out, depth + 1);
  }
  return out;
}

// npm 10 prints the dry-run tree as text lines ("add <name> <version>", "change <name> <old> => <new>")
// before a JSON summary that only holds counts.
export function addedPackages(text) {
  const out = [];
  for (const line of String(text).split(/\r?\n/)) {
    const match = line.trim().match(/^(?:add|change) (\S+) (?:\S+ => )?(\S+)$/);
    if (match) out.push({ name: match[1], version: match[2], spec: "" });
  }
  return out;
}

// Every package npm adds must be checked: fewer "add" lines than npm's added count, or a count that cannot be
// read, refuses. Same rule as the shipgate CLI. "" when the parse is whole.
export function partialParse(text, parsed) {
  const raw = parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed.added : 0;
  const count = raw ? Number(raw) : 0;
  if (!Number.isInteger(count) || count < 0) return "npm dry run gave an unreadable added count";
  const adds = String(text).split(/\r?\n/).filter((line) => /^add \S+ \S+$/.test(line.trim())).length;
  return adds < count ? `npm dry run listed only ${adds} of ${count} added packages` : "";
}

// x@npm:y installs y under the name x, so the gate would check the wrong package. The first such spec, or "".
export function aliasSpec(specs) {
  return specs.find((spec) => spec.includes("npm:")) || "";
}

function specName(spec) {
  const at = spec.indexOf("@", 1);
  return at === -1 ? spec : spec.slice(0, at);
}

// The package the user asked for, not the project. Null for a bare "npm install" of the project itself.
export function requestedTarget(specs, added) {
  const names = specs.map(specName);
  const name = names.find((item) => added.some((pkg) => pkg.name === item)) || names[0];
  if (!name) return null;
  return { name, version: added.find((pkg) => pkg.name === name)?.version || null };
}

function parseJson(text) {
  const start = text.indexOf("{");
  const list = text.indexOf("[");
  const cut = start === -1 ? list : list === -1 ? start : Math.min(start, list);
  if (cut === -1) return null;
  try {
    return JSON.parse(text.slice(cut));
  } catch {
    return null;
  }
}

function fail(message) {
  process.stderr.write(`ship-gate install-guard: fail closed: ${message}. Nothing was installed.\n`);
  return 3;
}

// How to run npm or npx without a shell. On Windows npm.cmd cannot be spawned without one (Node 20.12 and newer
// refuse with EINVAL), so run npm's own npm-cli.js or npx-cli.js with this node. null when that file is missing.
export function toolCommand(real, tool, platform = process.platform, exists = fs.existsSync, node = process.execPath) {
  if (platform === "win32") {
    const cli = path.win32.join(path.win32.dirname(real), "node_modules", "npm", "bin", `${tool}-cli.js`);
    return exists(cli) ? [node, [cli]] : null;
  }
  const bin = tool === "npm" ? real : path.posix.join(path.posix.dirname(real), tool);
  return exists(bin) ? [bin, []] : null;
}

function spawnNpm(command, args, cwd, env) {
  return spawnSync(command[0], [...command[1], ...args], {
    cwd,
    env: envWithoutShim(env),
    encoding: "utf8",
  });
}

export async function run(tool, argv, env = process.env, cwd = process.cwd()) {
  const real = findRealNpm(env);
  if (!real) {
    process.stderr.write("ship-gate install-guard: fail closed: real npm was not found.\n");
    return 127;
  }
  const npm = toolCommand(real, "npm");
  const final = tool === "npx" ? toolCommand(real, "npx") : npm;
  if (!npm || !final) {
    process.stderr.write(`ship-gate install-guard: fail closed: could not find how to run ${tool} next to ${real}. Nothing was run.\n`);
    return 127;
  }
  const gated = tool === "npx" || GATED.has(commandName(argv));
  if (!gated) {
    const passed = spawnNpm(npm, argv, cwd, env);
    if (passed.stdout) process.stdout.write(passed.stdout);
    if (passed.stderr) process.stderr.write(passed.stderr);
    return passed.status ?? 1;
  }

  const specs = tool === "npx" ? [commandName(argv)] : argv.slice(argv.indexOf(commandName(argv)) + 1).filter((arg) => !arg.startsWith("-"));
  const alias = aliasSpec(specs);
  if (alias) return fail(`npm alias specs like ${alias} are not checked here. Install the real package name`);

  let dryArgs;
  let dryCwd = cwd;
  if (tool === "npx") {
    const spec = argv.find((arg) => !arg.startsWith("-"));
    if (!spec) return fail("npx needs a package spec");
    dryCwd = fs.mkdtempSync(path.join(os.tmpdir(), "shipgate-npx-"));
    fs.writeFileSync(path.join(dryCwd, "package.json"), '{"name":"shipgate-npx-resolve","private":true}\n');
    dryArgs = ["install", spec, "--dry-run", "--json", "--ignore-scripts", "--prefix", dryCwd];
  } else {
    const extra = ["--dry-run", "--json", "--ignore-scripts"];
    dryArgs = [...argv.filter((arg) => !extra.includes(arg)), ...extra];
  }

  const dry = spawnNpm(npm, dryArgs, tool === "npx" ? dryCwd : cwd, env);
  const parsed = parseJson(`${dry.stdout || ""}\n${dry.stderr || ""}`);
  if (dry.status !== 0 || !parsed) {
    return fail("npm dry-run did not resolve a package tree");
  }

  const partial = partialParse(dry.stdout || "", parsed);
  if (partial) return fail(partial);
  const added = addedPackages(dry.stdout || "");
  const target = requestedTarget(specs, added);
  // Already installed at that version: npm prints no add line, so read the installed copy.
  if (target && !target.version && /^(@[\w.-]+\/)?[\w][\w.-]*$/.test(target.name)) {
    target.version = readPackage(path.join(tool === "npx" ? dryCwd : cwd, "node_modules", target.name)).version || null;
  }
  if (target && !target.version) return fail(`could not resolve the version of ${target.name}`);
  const dependencies = [...added, ...extractDeps(parsed)];
  if (Number(parsed.added) > 0 && !dependencies.length) return fail("npm dry run listed no packages to check");
  process.stderr.write("ship-gate install-guard: Dependency age is not checked here. Use shipgate install for the full check.\n");
  const pkg = target ? { name: target.name, version: target.version } : readPackage(cwd);
  const api = (env.SHIPGATE_API_URL || configuredApi() || "http://127.0.0.1:8741").replace(/\/$/, "");
  const body = {
    package_name: pkg.name || commandName(argv.slice(1)) || "unknown",
    version: pkg.version || null,
    // The requested package's scripts are not in the dry run; say so instead of sending "none".
    ...(target ? { scripts_inspected: false } : { scripts: pkg.scripts || {} }),
    dependencies,
    dry_run: parsed,
    description: pkg.description || "",
    requested_by: "install-guard",
    laptop: laptopLabel(),
    command: `${tool} ${argv.join(" ")}`.trim(),
  };
  const raw = JSON.stringify(body);
  let response;
  try {
    response = await fetch(`${api}/api/v1/install/check`, {
      method: "POST",
      headers: signedHeaders(raw, env),
      body: raw,
      signal: AbortSignal.timeout(4000),
    });
  } catch (error) {
    return fail(`gate API unreachable at ${api} (${error.name || "error"})`);
  }
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok || !payload || payload.decision !== "allow") {
    const why = payload?.reasons?.join("; ") || `HTTP ${response.status}`;
    return fail(`gate decision is ${payload?.decision || "unknown"} (${why})`);
  }
  // npx runs npx after an allow; npm install runs npm.
  const installed = spawnNpm(final, argv, cwd, env);
  if (installed.stdout) process.stdout.write(installed.stdout);
  if (installed.stderr) process.stderr.write(installed.stderr);
  return installed.status ?? 1;
}
