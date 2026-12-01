#!/usr/bin/env python3
"""Walk the gate story. Default pace is 90 seconds. This script does not open Gemini Live.

--plan prints the beats and does not boot a server.
--execute posts them to an API that is already up. It is the scripted path, not a phone microphone.
"""

from __future__ import annotations

import argparse
import time

BEATS = (
    ("npm", "npm install is held. The phone is paged. The why is spoken. Silence keeps the install blocked."),
    ("maven", "A Maven package or a container digest is the same phone decision. An unpinned image is blocked."),
    ("clean", "A clean change still asks the phone, with a short summary. It does not pass by itself."),
    ("reviewer", "The fake reviewer, not Gemini, scores the spoken reason before go or allow."),
    ("deploy", "Cloud Deploy is the second gate. The phone is still asked, and the approve call is not sent."),
    ("listen", "The phone listens. This run uses the scripted path, not a microphone."),
    ("go", "A go before the reviewer passes is not accepted. A passing reason can then bind go to the hash."),
    ("ship", "The ship tool re-checks the hash. The paused and rolled-back holes stay disclosed."),
    ("alert", "A rollout error alert asks the phone to stay quiet or speak."),
    ("barge", "Barge-in takes the safe route."),
    ("hold", "A spoken hold rolls the rollout back."),
)
PACE_SECONDS = 90


def plan() -> list[dict]:
    return [{"beat": name, "line": line, "live_gemini": False} for name, line in BEATS]


def run_plan(pace_seconds: float = PACE_SECONDS) -> list[dict]:
    beats = plan()
    gap = 0 if pace_seconds <= 0 or not beats else pace_seconds / len(beats)
    for beat in beats:
        print(beat["beat"] + ":", beat["line"])
        if gap:
            time.sleep(gap)
    print("pace_seconds", pace_seconds)
    print("live_gemini: false")
    print("not a phone microphone test")
    return beats


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--pace-seconds", type=float, default=PACE_SECONDS)
    args = parser.parse_args()
    if args.pace_seconds < 0:
        print("fail closed: pace cannot be negative")
        return 1
    run_plan(0 if args.plan else args.pace_seconds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
