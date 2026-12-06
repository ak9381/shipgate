# Latency benchmark

> Historical note, written on or before 2 Dec 2026, before the Cloud Run deploy and the first Gemini calls. It is kept as a record and is out of date. Current state: the top-level `README.md` and `SETUP.md`.

Cohort: local-scripted-fake. Not live Gemini. Not GitHub Actions. Loopback only.

Scripted delay, not a person: 0.05 seconds. human_turn_ms in this cohort includes that delay.

scan_ms includes npm test and npm pack, because t0 is the start of the build.

No live Gemini Live session has been run.

```
{
  "provider_label": "fake-LLM",
  "live_gemini": false,
  "note": "Cohorts are not mixed. Not live Gemini Live latency unless cohort is live-gemini.",
  "samples": 10,
  "cohorts": {
    "local-scripted-fake": {
      "n": 10,
      "complete_runs": 10,
      "live_gemini": false,
      "provider_label": "fake-LLM",
      "stages": {
        "scan_ms": {
          "p50": 348.574,
          "p95": 389.394,
          "n": 10
        },
        "voice_dispatch_ms": {
          "p50": 193.74,
          "p95": 335.338,
          "n": 10
        },
        "human_turn_ms": {
          "p50": 50.605,
          "p95": 50.802,
          "n": 10
        },
        "release_commit_ms": {
          "p50": 15.485,
          "p95": 16.126,
          "n": 10
        },
        "total_e2e_ms": {
          "p50": 607.999,
          "p95": 787.015,
          "n": 10
        }
      },
      "note": null
    },
    "live-gemini": {
      "n": 0,
      "complete_runs": 0,
      "live_gemini": false,
      "provider_label": null,
      "stages": {
        "scan_ms": {
          "p50": null,
          "p95": null,
          "n": 0
        },
        "voice_dispatch_ms": {
          "p50": null,
          "p95": null,
          "n": 0
        },
        "human_turn_ms": {
          "p50": null,
          "p95": null,
          "n": 0
        },
        "release_commit_ms": {
          "p50": null,
          "p95": null,
          "n": 0
        },
        "total_e2e_ms": {
          "p50": null,
          "p95": null,
          "n": 0
        }
      },
      "note": "No live Gemini Live session has been run."
    }
  },
  "stages": {
    "scan_ms": {
      "p50": 348.574,
      "p95": 389.394,
      "n": 10
    },
    "voice_dispatch_ms": {
      "p50": 193.74,
      "p95": 335.338,
      "n": 10
    },
    "human_turn_ms": {
      "p50": 50.605,
      "p95": 50.802,
      "n": 10
    },
    "release_commit_ms": {
      "p50": 15.485,
      "p95": 16.126,
      "n": 10
    },
    "total_e2e_ms": {
      "p50": 607.999,
      "p95": 787.015,
      "n": 10
    }
  }
}
```
