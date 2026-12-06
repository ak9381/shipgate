# Hackathon rules and facts

Build with Google Gemini, run by Hack2skill. This file records what the public sources say. Read on 19 Nov 2026 and reused on 2 Dec 2026. The terms say dates may change and the event page carries the latest schedule, so re-read the official pages before you rely on a date.

If a detail is not in a source I could read, it says **check the dashboard**. Do not guess it.

## Official pages

- Event page: https://hack2skill.com/event/buildwithgemini
- Terms and Participation Guidelines (linked from the event page): https://docs.google.com/document/d/e/2PACX-1vTpwQYnm1XjPMBOIWky60j0WHXwgByAT2F0Z1VcfsrSuman_EsUe_0snleXKgf8iyRAZp9d2GRjen-i/pub
- Registration and submission dashboard: behind a Hack2skill login. Its fields and limits could not be read without logging in.
- Support contact and Discord: listed on the event page.

## Our entry

- Problem statement: **PS 04, Open Innovation: Real-World Voice AI with Google Gemini.**
- Team: **Ship Gate**, solo (teams of 1 to 4 are allowed).
- Status: the idea was shortlisted on 26 Nov 2026.
- Hackathon credit: shortlisted teams get Google Cloud credits for the prototype (the sources say $100). The owner redeemed it on a personal Google account. The credit code is never written down.

## Dates (IST)

| What | When |
| --- | --- |
| Idea submission and registration | 6 Nov to 3 Dec 2026 (closed for us, we are shortlisted) |
| Hands-on session | 26 Nov 2026 |
| Prototype development | to 6 Dec 2026 |
| **Prototype and 1 to 2 minute demo video due** | **Sun 6 Dec 2026, 11:59 PM IST** (the time of day is the owner's working assumption. Check the dashboard for the exact cut-off.) |
| Prototype evaluation | 7 to 13 Dec 2026 |
| Top teams announced | 15 Dec 2026 |
| Virtual demo day | 18 and 19 Dec 2026. Terms say ideally 7 minutes of demo and 3 minutes of questions for invited teams. |

## Judging rubric (published on the event page)

| Criterion | Weight | Organisers' words |
| --- | ---: | --- |
| Use case and business impact | 20% | "Whether the problem is real, and whether the solution would actually be adopted." |
| Gemini Enterprise capability | 25% | "Depth and correctness of Gemini Enterprise usage, and the agentic design behind it." |
| Product quality and execution | 25% | "Whether the prototype works, how it's built, and how complete the demo is." |
| Innovation and presentation | 20% | "Originality of the approach and clarity of the demo video." |
| User generated content | 10% | "How well the team shares its build journey through posts, videos or write-ups on social media, and the reach and engagement they generate." |

Social step on the event page: "Post your build on LinkedIn. Tag Google Cloud, YourStory and Hack2skill and use #BuildwithGemini to be featured." Posting is always the owner's call. Do not post for him.

## PS 04 brief

The four things the submission should define:

1. Target user and setting: who uses the voice agent, and in what place.
2. Operational friction: the business bottleneck and why it needs voice.
3. Action execution path: how spoken intent, in the user's own language, becomes a database or API action.
4. Commercial viability: measurable ROI and unit economics at scale.

Expected loop: voice, understanding, Gemini reasoning, action, measurable outcome. The brief asks for natural turn-taking, barge-in (interruptions), more than one language or code-switched speech such as Hinglish, and a real backend action (mocked systems are acceptable in PS 04). It also asks for visible response latency. Tell the truth about traction: there are zero customers and zero revenue today.

## Feedback received on the shortlisted idea

The judges asked for three things:

1. A **live CI/CD pipeline test** with **measured voice latency**, instead of replayed historical incidents.
2. **Gemini Enterprise governance and audit** integration.
3. **Clear unit economics.**

Where we stand on each is in the README's "The judges' three asks" section (as of 6 Dec 2026). Short version: Ship Gate is deployed on Cloud Run and the code is in the public repo `ak9381/shipgate`. 1. The public Chai Shop repo (`ak9381/chai-shop`) releases through it on GitHub Actions, and voice latency is measured on the server; the recorded numbers, each with its n, are in `ship-gate/evidence/`. 2. The audit chain is hash-linked, has a verify route and is written to Cloud Logging. Gemini Enterprise registration is a request shape only and has never been sent, so it is not an integration. 3. The cost per decision is measured at list prices read on 2 Dec 2026 (`ship-gate/config/prices.json`); it is a model cost only, not a bill.

## Eligibility

From the terms and the event page FAQ. Each participant must:

- be 18 or older and live in **India** (India only, free to enter);
- be **currently employed** at a company or startup that operates in India (students and non-professionals are not eligible);
- register with an **official work email** from the employer. Personal email domains are rejected;
- give accurate details at registration: full name, designation, company name, phone number, work email and LinkedIn URL;
- not submit any confidential or proprietary code, data or information that belongs to an employer or its clients. Participation and the submitted work must follow employer policies.

Gotchas:

- Nothing from any employer or client goes in the repo, the video, the deck or the text. Use fictional data only (the demo service is `demo-payments`).
- Never claim past incidents "would have been stopped". Say the gate is built to catch those moments.
- Never claim Gemini Live does speaker identification or voice biometrics. A spoken reason is a liveness and understanding check, not identity.
- Never claim an App Store release. The phone build is Android only, from Expo.

## Intellectual property (read before any sale or deal)

From the terms, section "Intellectual property rights":

- **6-month right of first refusal.** Each participant grants the organiser a right of first refusal to acquire an exclusive licence to all submitted materials (software, source code, documentation, data and concepts) for 6 months after the hackathon ends. During that time you may not sell, transfer or exclusively license your rights in the materials to a third party without first offering the organiser the same terms. The organiser has 30 days to accept. If it does not, you may accept the third party's offer.
- **Promo licence.** A worldwide, perpetual, irrevocable, non-exclusive licence, with the right to sublicense, to discuss, publicise, market and display content derived from or relating to the entry. Recordings and screenshots from sessions may be published for 10 years, worldwide.
- **No specific open-source licence is required** by the rules. This repo has no licence file today.

## Submission fields and video limits

- Prototype stage, per the event FAQ: "a working prototype and a 1 to 2 minute demo video". The exact fields, character limits, file format, maximum file size, and how the video is uploaded or linked are **check the dashboard**.
- Do not assume a pitch deck is wanted at the prototype stage. **Check the dashboard.**
- If the form caps long answers, 1,024 characters is a guess from other Hack2skill events. It is not confirmed for this one.
- Prepare the submission text and a pre-flight check before the owner submits. Nothing is submitted automatically.

## Standing rules for this project

- Never register, submit a form, post or message anyone without the owner's explicit okay.
- Spend only from the hackathon credit, capped at Rs 2,000, and nothing paid beyond it without the owner.
- Never write a credit code, billing id, secret or email address into the repo.
- No invented facts: prices, quotas, latency, customer counts. Unknown means "check", "assumption" or "not measured".
