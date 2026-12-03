# Ship Gate sandbox

Before anyone is asked to approve a new package, the sandbox adds it to a throwaway copy of your
project, runs everything, and tells the gate what happened. The phone then speaks one line, for
example: "Sandbox: install script tried to reach 3 hosts with the network cut. High or critical
advisories found. Tests passed."

## Where it runs

Package code never runs on the Ship Gate server or on Cloud Run. The sandbox runs:

- on an ephemeral GitHub Actions runner (`ubuntu-latest`), inside the release workflow, or
- on a developer's own machine, only when the developer runs it on purpose.

The server only receives HMAC-signed events and one signed report. It validates both, and the
report can only tighten the gate.

## What it checks

Each section is `pass`, `warn` or `fail`, with plain one-line findings and the raw evidence.

| Section | What runs | Fails on |
| --- | --- | --- |
| Resolve | `npm install --package-lock-only --ignore-scripts`, `npm ls --all --json` | peer conflicts (ERESOLVE), invalid or missing deps, two copies of react or react-dom. Warns on engine mismatch, deprecated packages, lockfile drift. |
| Vulnerabilities | `npm audit --json` and OSV.dev `querybatch` for every package@version in the new lockfile | a `MAL-` record, or high/critical audit advisories. Other OSV ids warn. |
| Install behaviour | the `preinstall`/`install`/`postinstall` scripts of new or changed packages, with the network cut | a host or IP attempted, a secret-like env key read (`NPM_TOKEN`, `GITHUB_TOKEN`, `AWS_*`...), a file written outside `node_modules`, a non-zero exit. A spawned process warns. |
| Build and tests | the app's `build` and `test` scripts, same sandbox | a non-zero exit (first error lines shown). |
| React security | OSV for `react`, `react-dom`, `react-server-dom-*`, `next`; a grep of the app and the new package | any OSV id on those packages. Warns on `dangerouslySetInnerHTML` with non-literal input, `eval`/`new Function`, `innerHTML` assignment, `javascript:` URLs (counts with file:line). |
| Overall | worst of the above | one headline for the phone, plus timing. |

React advisories are never hard-coded. The runner asks OSV.dev each run. As a check on the
approach, OSV on 3 Dec 2026 listed for `react-server-dom-webpack` among others
GHSA-fv66-9v8q-g76r (CVE-2025-55182, RCE in React Server Components, published 3 Dec 2025, fixed in
19.0.1, 19.1.2, 19.2.1), GHSA-2m3v-v2m8-q956 (CVE-2025-55184, DoS, 11 Dec 2025) and
GHSA-925w-6v3x-g4j4 (CVE-2025-55183, source code exposure, 11 Dec 2025). `react` and `react-dom`
19.3.1 had none.

## How the install scripts are contained

Package code (lifecycle scripts, build, tests) only runs when both layers are on:

| OS | Network cut by | Watched by | Label in the report |
| --- | --- | --- | --- |
| Linux (CI) | `unshare -rn` (or `sudo -n unshare -n` + `setpriv` back to the runner user when unprivileged user namespaces are off) | `strace -f -e trace=connect,openat,execve,unlink,unlinkat,rename,renameat,renameat2 -s 200` plus the Node hook | `strace+unshare`, `Node hook` |
| macOS (local) | `sandbox-exec` profile: `deny network*`, `deny file-write*` except `node_modules`, the sandbox temp dir and its log dir | the Node hook, plus sandbox denials from `log show --predicate 'sender=="Sandbox"'` (works without sudo on macOS 26; skipped with a note if not readable) | `Node hook`, `sandbox-exec` |
| other, or Linux without a namespace | not run | not run | Linux: `fail` "network not isolated; install scripts not run (fail closed)". Other OS: `warn` "install behaviour not observed on this OS (needs Linux sandbox)". |

`--no-scripts` skips package code everywhere and reports it as not observed.

The Node hook (`hook.cjs`) is loaded with `NODE_OPTIONS=--require` into every Node process. It
logs, as JSON lines: network attempts (`net`, `tls`, `http`, `https`, `http2`, `dns`, `fetch`),
file writes, renames, removes and chmods (sync, callback and promise forms), child processes,
native addon loads, and environment reads (key names only, never values). In the sandbox it also
refuses every network call (`ECONNREFUSED`) and every write outside the allowed folders. It is
JavaScript level: a shell, a native binary or code that reaches Node internals is not covered by
it, which is why the OS layer is always on too.

A package from a file in the repo (`file:vendor/x.tgz` in the lockfile) always has its install
scripts run, even when the lockfile diff is empty: it never came from npm, so its name is not
trusted. `--add` takes such a `.tgz` path directly. Because the environment is empty, the hook hands
a fixed canary value (never a real secret) to any secret-like key that is absent, so a script that
only sends "when the secret is set" still shows what it would do.

Each script runs from an empty environment (`env -i`): `PATH`, a throwaway `HOME` and `TMPDIR`, the
`npm_*` lifecycle keys, and the hook keys. No CI secret is in it.

## Live events

The runner appends one JSON line to `events.jsonl` the moment each thing happens: stage start and
end, findings, lifecycle script start and exit, each network attempt (`host:port`, denied), each
write outside the project, each process, each secret-like env key, build and test results, the
overall line. It tails the hook and strace logs while a script runs, every 0.25 s.

`sender.py` is a separate process that tails that file, batches (every second or 20 events), and
POSTs `{run_id, events}` to `POST /api/v1/gates/{id}/sandbox-events`, HMAC signed, retrying with
backoff. When it sees `run.end` it posts `sandbox_report.json` to
`POST /api/v1/gates/{id}/sandbox-report`. It is the only process with the key: the key arrives on
stdin, the key variable is removed from its environment, and on Linux it marks itself
non-dumpable. It never slows the sandbox.

The server dedupes by `(run_id, seq)`, caps the body (64 KB per batch, 50 events, 2000 events per
gate, 256 KB per report), rate limits the routes (bucket `sandbox`, 120 a minute), and pushes each
batch to the console websocket and a short status to the phone.

While a sandbox run is pending the gate does not page the approver: the phone shows "Sandbox
running…" and any spoken go is refused. It pages when the report arrives, or when the run times
out (default 900 s), which holds the gate.

## Policy

- Any `fail` holds the gate with the reason. A `MAL-` record, or a secret-like key read plus a
  network attempt in the same run, blocks it, and the ship tool then refuses. The phone then says:
  "It reads a secret and tries to send data while it installs."
- `warn` holds with the reason.
- `pass` loosens nothing.
- The runner's text is untrusted. It goes into the evidence inside its own nonce fence. The line the
  phone speaks is rebuilt on the server from validated fields (counts, key names, `MAL-` ids).
- One report per gate. A second, or one after the gate shipped, is refused (409).

## Run it locally

Needs Node 20+, npm and Python 3.10+. No pip packages.

```bash
cd ship-gate/sandbox
python3 sandbox.py --add esbuild@0.28.2 --out ./sandbox-out
python3 sandbox.py --add ./fixtures/sg-fixture-postinstall-probe --out ./sandbox-out-probe
python3 sandbox.py --lockfile /path/to/new/package-lock.json --package-json /path/to/package.json
```

Default project: `ship-gate/demo-release/app`, a tiny React 19.3.1 app (one component rendered with
`react-dom/server`, two `node:test` tests). It is not part of the release artefact, so the gate's
`esbuild@0.28.2` dependency check is unchanged.

Stream to a local gate:

```bash
# terminal 1
cd ship-gate/backend && SHIPGATE_CI_HMAC_SECRET=localtest uv run uvicorn shipgate.main:app --port 8807
# terminal 2
cd ship-gate
SHIPGATE_API_URL=http://127.0.0.1:8807 SHIPGATE_CI_HMAC_SECRET=localtest \
  python3 scripts/ci_release_gate.py --commit-sha local1 --sandbox --open-only   # prints the gate id
printf '%s\n' localtest | python3 sandbox/sender.py --key-stdin --api http://127.0.0.1:8807 \
  --gate-id <gate id> --events out/events.jsonl --report out/sandbox_report.json &
python3 sandbox/sandbox.py --add esbuild@0.28.2 --out out --events out/events.jsonl
```

On macOS, run it from a normal terminal. `sandbox-exec` cannot start inside another sandbox.

## Use it from another repo

The folder is a composite action. Add a step after the one that opens your gate:

```yaml
      - uses: ak9381/shipgate/ship-gate/sandbox@<full commit sha>   # pin to the commit that has this folder
        with:
          project-dir: web
          package: some-package@1.2.3
          ship-gate-url: ${{ vars.SHIPGATE_API_URL }}
          gate-id: ${{ steps.open.outputs.gate_id }}
          hmac-key: ${{ secrets.SHIPGATE_CI_HMAC_SECRET }}
```

Outputs: `status`, `headline`, `report`. It uploads `sandbox_report.json`, `events.jsonl` and the raw
logs as the `sandbox-report` artifact. Leave `ship-gate-url` empty to run without streaming. In this
repo, `.github/workflows/ship-gate-release.yml` uses it as `./ship-gate/sandbox`.

## Files

| File | What it is |
| --- | --- |
| `sandbox.py` | The runner. Stdlib Python. |
| `parsers.py` | Pure parsers for npm, OSV, strace, the hook log and macOS sandbox logs. |
| `hook.cjs` | The Node preload. |
| `sender.py` | The event and report sender, the only holder of the key. |
| `action.yml` | The composite GitHub Action. |
| `fixtures/sg-fixture-postinstall-probe/` | A FICTIONAL bad package. Never published. Its postinstall reads `NPM_TOKEN`, tries `collector.example.invalid` and `cdn.example.invalid` (reserved names that never resolve), runs `curl` from a shell, and writes in the home folder. It depends on `lodash@4.17.20` (known advisories) and ships code with the risky React patterns. |
| `testdata/` | Recorded npm, hook and macOS log outputs for the parser tests (paths scrubbed). `strace-probe.log` is hand-written in strace's format, not a recording. |
| `../fixtures/sandbox/demo-sandbox-report.json` | The recorded report the `ship demo-sandbox` replay shows (a real macOS run, 3 Dec 2026). |

## Honest limits

- The Linux path (unshare, strace, `sudo -n unshare -n` fallback, the composite action) has not run
  yet. It is unverified until the first Actions run. Only the macOS path ran on a real machine.
- The hook, strace logs and report are written on the machine the package code ran on. Hostile
  code there could try to edit them. That is why the server only lets a report tighten: a forged
  pass changes nothing, a forged fail only holds.
- The Linux sandbox cuts the network but not the file system. Writes are observed (strace), and
  Node writes outside the project are refused by the hook, but a native binary could still write
  inside the throwaway runner.
- In CI the sender and the sandbox share one job, so they share a runner machine. The sandbox step
  has no secret in its environment and cannot reach the network while package code runs, and the
  sender is non-dumpable, but this is weaker than two separate machines.
- OSV and npm audit need the network. If OSV is unreachable the section warns, it does not pass.
- The React grep is a pattern match, not a data-flow analysis. It counts candidates for a person to
  read.
- macOS sandbox denials come from the unified log. Its lines are filtered to process names the
  sandbox started (`sh`, `node`, `curl`, ...), so a denial from an unrelated app with the same name
  in the same minute could be listed.
