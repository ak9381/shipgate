---
description: Stress-test the Ship Gate idea one question at a time (who has the problem, how they cope, what competitors get wrong, who pays, the data moat, and whether it dies if a platform ships the feature). Saves docs/IDEA-GRILL.md. No building.
argument-hint: "[idea or aspect, optional]"
disable-model-invocation: true
---

Run an idea grill on $ARGUMENTS (if empty, Ship Gate as it stands in `README.md`, `HANDOVER.md` and `docs/handover/01-product-requirements.md`).

This command is original to this project. It uses a one-question-at-a-time style.

## Rules
1. First read `CLAUDE.md`, `docs/handover/01-product-requirements.md`, `HACKATHON-RULES.md` and `docs/IDEA-GRILL.md` if it exists. Do not re-ask settled facts. State in two lines what you already took.
2. Ask **one question at a time**. Each message: the question, then "My pick: ..." so the owner can say "yes" or correct it. Never two questions in one message.
3. You may look up public competitor docs and reviews. Never invent a review, a price, a customer or a quote. If you cannot find it, say so and ask.
4. Use fictional services only (the demo uses `demo-payments`). Do not name any real company as a customer.
5. Do not write app code, tickets or a spec. This is a go, change, or stop conversation.

## Cover these, roughly in this order (skip what the docs already answer firmly)
1. **Who has the problem.** One named role in one moment, for example the engineer who runs `npm install` on a payments service on release day. Not "developers".
2. **How they cope today.** Lockfile review, a package firewall, a Slack approval, a manual checklist. What it costs in time or incidents.
3. **What competitors get wrong.** Look at what existing supply-chain tools and cloud deploy approvals do and where a human approval is a click, not a decision. Use public sources.
4. **Why voice.** What does speaking add that a button does not: a spoken reason, a live check by the reviewer agent, hands-free paging, a recorded answer. Be hard on this one.
5. **Who pays.** Which team writes the cheque and why. Mark as a proposal anything not confirmed. There are zero customers and zero revenue today. Say so.
6. **The data moat.** What accumulates (audit chain, reviewer answers, campaign fingerprints) that a late copy would not have.
7. **Dies if a platform adds it?** If a package manager, a CI vendor or Cloud Deploy shipped a "phone approval", what still holds: the reviewer check, the digest-bound confirm, the audit log, the install gate on every dependency.

Ask follow-ups only when an answer is load-bearing and still unclear. Then stop.

## Done when you can write, without hedging
- The person and the moment.
- The problem and today's workaround.
- Why a platform cannot paste this on next quarter.
- Who pays and what is still unknown.
- A verdict: **go**, **go with changes** (list them), or **not this idea**, with the weakest point named.

Save that to `docs/IDEA-GRILL.md`. Tell the owner it is ready and wait. Do not start a build until asked.
