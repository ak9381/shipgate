# Ship Gate release gate (GitHub Action)

One step holds your release until a person gives a spoken go on the Ship Gate phone page. The go
is bound to the sha256 of the artefact you name. The step passes only when the gate is bound to
that digest after the ship tool re-hashed the bytes. Anything else fails the job.

```yaml
- uses: ak9381/shipgate/ship-gate/gate-action@dcf529b1de9121500680d9abc04c2bc2d0bbf0ae
  with:
    api-url: ${{ vars.SHIPGATE_API_URL }}
    hmac-secret: ${{ secrets.SHIPGATE_CI_HMAC_SECRET }}
    service: demo-payments
    artefact: dist/demo-payments.tgz
```

`@main` keeps the examples short. In a real pipeline pin the action to a commit SHA
(`ak9381/shipgate/ship-gate/gate-action@<40-character sha>`), the same as any third-party action.

## Full example

```yaml
name: release
on:
  workflow_dispatch:
permissions:
  contents: read
jobs:
  release:
    runs-on: ubuntu-latest
    timeout-minutes: 20          # above wait-seconds
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
        with:
          persist-credentials: false
      - run: npm pack --pack-destination dist   # your build; any file works
      - id: gate
        uses: ak9381/shipgate/ship-gate/gate-action@dcf529b1de9121500680d9abc04c2bc2d0bbf0ae
        with:
          api-url: ${{ vars.SHIPGATE_API_URL }}
          hmac-secret: ${{ secrets.SHIPGATE_TEAM_KEY }}
          team-id: payments                     # only with a per-team key
          service: demo-payments
          artefact: dist/demo-payments-1.0.0.tgz
          sandbox-package: esbuild@0.28.2       # optional: sandbox a new package first
          sandbox-project-dir: .
          wait-seconds: "600"
      - name: Deploy only the bytes that were approved
        env:
          BOUND: ${{ steps.gate.outputs.digest }}
        run: |
          now="$(sha256sum dist/demo-payments-1.0.0.tgz | cut -d' ' -f1)"
          [ -n "$BOUND" ] && [ "$now" = "$BOUND" ] || { echo "fail closed: artefact changed"; exit 1; }
          echo "deploy here"
```

For a container image, pass `artefact-digest: sha256:<image digest>` instead of `artefact`. The
gate then binds to a small release manifest that names that digest; the `digest` output is the
manifest's sha256, and the job log prints the image digest it pins.

## Inputs and outputs

| Input | Required | Meaning |
| --- | --- | --- |
| `api-url` | yes | Ship Gate base URL, https |
| `hmac-secret` | yes | shared key, or your team's key |
| `team-id` | no | your team id, when `hmac-secret` is a per-team key |
| `service` | yes | name shown on the phone and console |
| `artefact` / `artefact-digest` | one of them | file to bind, or `sha256:<hex>` |
| `sandbox-package` | no | `name@version` list, or a local `.tgz` path, to sandbox before anyone is asked |
| `sandbox-project-dir` | no | folder with `package.json` and `package-lock.json` (default `.`) |
| `vendor-root` | no | repo folder that `file:` tarball dependencies are relative to (default `.`) |
| `wait-seconds` | no | how long to wait for the go (default 600) |
| `commit-sha` | no | commit to send (default: the commit checked out, `git rev-parse HEAD`) |
| `release-ref` | no | branch or tag shown on the gate (default `GITHUB_REF`) |
| `config-files` | no | changed config files to shape-check against `base-ref` |
| `content-files`, `content-reader`, `content-rollout` | no | changed content files, the reader manifest, the rollout plan |
| `base-ref` | no | git ref with the last good version (default `origin/main`; needs `fetch-depth: 0`) |

Page files (`.html`, `.htm`, `.tsx`, `.jsx`) and `.github/workflows/*.yml` inside a tarball artefact are read by the gate itself: a third-party script with no integrity hash (e15), or a workflow with `pull_request_target`, actions not pinned to a commit SHA, a `write-all` token, a self-hosted runner or secrets sent to the network (e3). The step sends each file's copy from `base-ref` so only what the release adds counts. With no base copy, every such pattern counts. Pack `.github/workflows/` into the artefact if you want workflows checked.
| `tamper-test-seconds` | no | TEST: pause before the ship call (default 0, off) |
| `tamper-test-flip-bit` | no | TEST: change one bit of the local artefact before the ship call; the gate must answer 409 (default false) |

Outputs: `gate-id`, `digest` (set only when bound), `console-url`, `phone-url`.

A dependency from a file in the repo (`"chai-pay-sdk": "file:vendor/chai-pay-sdk-1.4.1.tgz"`) is not
looked up on npm. The gate reads that tarball, from the artefact if it carries it, or else sent from
`vendor-root` next to the artefact. It must match the lockfile's integrity, or the gate blocks. The
gate runs the install-code checks on it and holds with "It is not from npm; it comes from a file in
the repo".

## What it runs

1. A fire-and-forget `POST /api/v1/warm` (no secret).
2. `ship-gate/scripts/ci_release_gate.py --open-only`: opens the gate through the signed webhook.
3. If `sandbox-package` is set, the same steps as `ship-gate/sandbox/action.yml`, run from this
   action's own checkout (so they match the ref you pinned). The gate pages only after the sandbox
   report, or holds at its timeout. The sandbox step gets no secret; only the sender process holds
   the key.
4. `ci_release_gate.py --wait-gate`: waits for an accepted go for this digest, re-hashes the
   artefact, calls the ship tool with that digest, and exits 0 only when bound.

The phone rings only while someone has the Ship Gate phone page or app open. Open `phone-url`
from the job log. See `docs/CONNECT.md` for other CI systems and the limits.
