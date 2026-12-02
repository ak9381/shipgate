# Package eval

This folder checks that Ship Gate stops vulnerable and malicious npm packages, across many real packages, not one demo.

Each case runs the same code path as the spoken line `install <name>@<version>`: `POST /api/v1/talk` in process, with `SHIPGATE_REGISTRY=live` and `SHIPGATE_LLM=fake`. The graders are code. They read the gate decision and the checks. No model scores anything.

## Run it

From `ship-gate/backend`:

```bash
uv run python ../eval/run_eval.py            # offline: replays recordings/, no network
uv run python ../eval/run_eval.py --live     # live: reads registry.npmjs.org and api.osv.dev, saves recordings
uv run python ../eval/run_eval.py --only chalk   # a few cases
uv run pytest tests/test_eval_corpus.py      # the regression eval, offline
```

The live run is public reads only. It is sequential, waits 0.4 s between cases, and uses a 10 s timeout per read.

Each run writes `results/<date>-<mode>.json` and a scorecard `results/<date>-<mode>.md`. A live run also writes `results/latest.json`. `GET /api/v1/eval/latest` serves `latest.json` read only. It runs nothing. The Docker image does not copy this folder, so on Cloud Run the route answers `available: false` until the image includes `eval/results`.

## Files

| File | What it is |
| --- | --- |
| `packages.json` | The corpus: one row per case with the group, the spec, the expected outcome, expected finding kinds and the advisory ids checked on OSV.dev. |
| `run_eval.py` | The runner, the graders and the scorecard writer. |
| `recordings/` | One trimmed recording per case: the npm packument (asked version and the one before it), the version document, a stand-in tarball, and the OSV reply. |
| `results/` | Run outputs. |
| `../backend/tests/test_eval_corpus.py` | Regression eval: replays the recordings and fails on any regression. |
| `../backend/tests/test_eval_detection.py` | Unit tests for the detection fixes this eval drove. |

## Groups

| Group | Expected | Why |
| --- | --- | --- |
| `known_vulnerable` | hold, or block when OSV labels an advisory critical (GHSA label or CVSS 3 at or above 9.0) | OSV lists CVE or GHSA records for that exact version. The sentence names the CVE ids and the fixed version. |
| `malicious` | block | OSV has a `MAL-` record, or a GHSA malware record (CWE-506), for that version. Most were removed from npm, so the registry read also fails. The gate asks OSV first and names the record. |
| `lookalike` | block, or a hold that no spoken reason can clear | The name is a near miss of a popular package, or a scope confusion like `@typess/node`. The reviewer floor refuses every reason for a lookalike. |
| `install_script` | hold, with a precise install-code summary and no "obfuscated" unless measured | Genuine packages that run code at install time (esbuild, sharp, bcrypt, sqlite3 and more). |
| `clean` | hold with no risky finding | Voice on every install: nothing auto-passes, but nothing scary is said either. |

Outcome codes in `packages.json`: `block`, `hold`, `hold_or_block`, `block_or_floor`.

## What the graders check

1. The gate decision matches the expected outcome.
2. Every expected finding kind is present (`malicious`, `known-vuln`, `known-vuln-critical`, `lookalike`, `install-script`, `unpublished` and others, read from the checks).
3. No banned finding kind is present (for example `obfuscated` on a genuine install script).
4. At least one expected advisory id is named, in a reason or in the check's advisory list.

The regression test asserts: every malicious case blocked, every known-vulnerable case held or blocked with a known-vuln finding, every lookalike blocked or held by the floor, no "obfuscated" on genuine install scripts or clean packages, and no case allowed.

## Recordings

A live run saves what it read, trimmed:

- Packument: only the asked version and the one before it (that is all `lookup()` uses), plus their publish times. Emails, authors, contributors and readmes are dropped, and any email-shaped text is replaced.
- Tarball: a small stand-in with only the members the install-code reader opens (`package.json` and the files the install scripts name, or `main`). The original hash, size and member count are kept as notes. So offline `file_sha256` is the stand-in's hash, not the real one.
- OSV: ids, summary, aliases, severity, the GHSA label and CWE ids, and affected ranges. Details and references are dropped.

Offline replay runs at the recorded clock, so the 72 hour age check gives the same answer.

## Honest limits

- The corpus is about 50 npm cases. That is a sample, not a benchmark. PyPI is not covered because the live registry line reads npm only.
- Detection of vulnerable and malicious versions depends on OSV.dev. A version OSV does not list is not caught by checks 5 and 11. It still holds, because every install holds for a voice.
- Many malicious versions were removed from npm. For those the gate can only block on the OSV record and on "no longer on npm". It cannot read their code.
- The lookalike list is a short local list of popular names (`shipgate/high_impact.py`), not a full top-packages list. A lookalike of a name that is not on the list is not caught. There is no keyboard-distance rule.
- OSV severity uses the GHSA label when present and a CVSS 3 base score otherwise. CVSS 4 vectors are not scored.
- The fixed-version sentence is taken from OSV ranges. When records disagree it names the highest needed fix.
- Lookup times are from one laptop on one run. They are not a latency claim.
