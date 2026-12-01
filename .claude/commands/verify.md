---
description: Run the verification loop (backend tests, console build, phone types, secret scan, public-text check) and print a PASS or FAIL report. Use before every push.
disable-model-invocation: true
---

Load the `verification-loop` skill and run it for real. Do not claim a pass you did not see.

Report in the format the skill gives. If anything fails, stop and say what, with the exact command and the last lines of its output. Do not push.
