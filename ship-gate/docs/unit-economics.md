# Unit economics

Prices come from `ship-gate/config/prices.json`: Vertex list prices, us-central1 (non-global price column), read on 2026-12-02. Volumes are labeled `ASSUMPTION`. Nothing here is measured or a bill.

## Prices used

| Item | Price | Source |
| --- | --- | --- |
| gemini-3.8-live input audio | $3.0 per 1M tokens | prices.json: https://cloud.google.com/model-garden/pricing (redirected from https://cloud.google.com/vertex-ai/generative-ai/pricing), Gemini 3.8 Live API and Gemini 3.8 Flash rows, read 2 Dec 2026 |
| gemini-3.8-live output audio | $12.0 per 1M tokens | prices.json: https://cloud.google.com/model-garden/pricing (redirected from https://cloud.google.com/vertex-ai/generative-ai/pricing), Gemini 3.8 Live API and Gemini 3.8 Flash rows, read 2 Dec 2026 |
| gemini-3.8-live input text | $0.75 per 1M tokens | prices.json: https://cloud.google.com/model-garden/pricing (redirected from https://cloud.google.com/vertex-ai/generative-ai/pricing), Gemini 3.8 Live API and Gemini 3.8 Flash rows, read 2 Dec 2026 |
| gemini-3.8-live output text | $4.5 per 1M tokens | prices.json: https://cloud.google.com/model-garden/pricing (redirected from https://cloud.google.com/vertex-ai/generative-ai/pricing), Gemini 3.8 Live API and Gemini 3.8 Flash rows, read 2 Dec 2026 |
| gemini-3.8-flash input through 31 Dec 2026 | $0.75 per 1M tokens | prices.json: https://cloud.google.com/model-garden/pricing (redirected from https://cloud.google.com/vertex-ai/generative-ai/pricing), Gemini 3.8 Live API and Gemini 3.8 Flash rows, read 2 Dec 2026 |
| gemini-3.8-flash output through 31 Dec 2026 | $3.75 per 1M tokens | prices.json: https://cloud.google.com/model-garden/pricing (redirected from https://cloud.google.com/vertex-ai/generative-ai/pricing), Gemini 3.8 Live API and Gemini 3.8 Flash rows, read 2 Dec 2026 |
| gemini-3.8-flash input from 1 Jan 2027 | $1.5 per 1M tokens | prices.json: https://cloud.google.com/model-garden/pricing (redirected from https://cloud.google.com/vertex-ai/generative-ai/pricing), Gemini 3.8 Live API and Gemini 3.8 Flash rows, read 2 Dec 2026 |
| gemini-3.8-flash output from 1 Jan 2027 | $7.5 per 1M tokens | prices.json: https://cloud.google.com/model-garden/pricing (redirected from https://cloud.google.com/vertex-ai/generative-ai/pricing), Gemini 3.8 Live API and Gemini 3.8 Flash rows, read 2 Dec 2026 |
| gemini-3.8-live audio tokens per second | 25.0 tokens per second of audio | prices.json: https://cloud.google.com/model-garden/pricing (redirected from https://cloud.google.com/vertex-ai/generative-ai/pricing), Gemini 3.8 Live API and Gemini 3.8 Flash rows, read 2 Dec 2026 |

Cloud Run free tier per month: 180000 vCPU-s, 360000 GiB-s, 2000000 requests (Cloud Run pricing us-central1, read 26 Nov 2026).

## One decision, modelled

`ASSUMPTION` until measured. One gated decision is one Gemini Live call, one text investigation call and one text reviewer call.

- `ASSUMPTION` live_call_seconds = 60. One Gemini Live call per decision lasts 60 s.
- `ASSUMPTION` live_user_audio_seconds = 60. The phone streams the mic for the whole call, so all 60 s are billed as input audio.
- `ASSUMPTION` live_model_audio_seconds = 30. The model speaks for 30 s in total.
- `ASSUMPTION` live_turns = 4. Four turns: explain the hold, ask why, score the reason, take the go or hold.
- `ASSUMPTION` live_context_text_tokens = 1500. System instruction, tool declarations and tool replies: 1500 text tokens in context each turn.
- `ASSUMPTION` live_text_out_tokens_per_turn = 50. 50 text output tokens per turn for tool calls.
- `ASSUMPTION` investigation_calls = 1. One text investigation call on Gemini Flash.
- `ASSUMPTION` investigation_tokens_in = 10000. Evidence bundle in: 10000 tokens.
- `ASSUMPTION` investigation_tokens_out = 1000. Cited verdict out: 1000 tokens.
- `ASSUMPTION` reviewer_calls = 1. One text reviewer call scores the spoken reason.
- `ASSUMPTION` reviewer_tokens_in = 200. Reviewer prompt and reason: 200 tokens.
- `ASSUMPTION` reviewer_tokens_out = 5. Reviewer reply is one word: 5 tokens.

| Line | Tokens | USD per 1M | USD |
| --- | --- | --- | --- |
| live input audio (context re-billed each turn) | 4875.0 | 3.0 | 0.014625 |
| live input text (context re-billed each turn) | 6300.0 | 0.75 | 0.004725 |
| live output audio | 750.0 | 12.0 | 0.009 |
| live output text | 200 | 4.5 | 0.0009 |
| investigation input (1 call(s) x 10000 tokens) | 10000 | 0.75 | 0.0075 |
| investigation output (1 call(s) x 1000 tokens) | 1000 | 3.75 | 0.00375 |
| reviewer input (1 call(s) x 200 tokens) | 200 | 0.75 | 0.00015 |
| reviewer output (1 call(s) x 5 tokens) | 5 | 3.75 | 1.875e-05 |
| **Total per decision** | | | **0.04066875** |

USD only: no official USD to INR rate with a date is configured. USD only.

## Monthly assumptions

- `ASSUMPTION` developers = 10
- `ASSUMPTION` scans_per_month = 1000
- `ASSUMPTION` flash_verdict_events = 20
- `ASSUMPTION` flash_verdict_tokens_in = 3000
- `ASSUMPTION` flash_verdict_tokens_out = 400
- `ASSUMPTION` investigation_events = 5
- `ASSUMPTION` voice_calls = 50
- `ASSUMPTION` cloud_run_usd = 0

## Arithmetic

- `a = live_user_audio_seconds * audio_tokens_per_second / live_turns   (new input audio tokens per turn)`
- `b = live_model_audio_seconds * audio_tokens_per_second / live_turns  (output audio tokens per turn)`
- `c = live_text_out_tokens_per_turn`
- `T = live_turns. The Live API bills the whole context again on every turn, so turn k re-reads turns 1..k-1.`
- `live input audio tokens = a * T(T+1)/2 + b * T(T-1)/2`
- `live input text tokens = live_context_text_tokens * T + c * T(T-1)/2`
- `live output audio tokens = b * T ; live output text tokens = c * T`
- `line usd = tokens / 1e6 * price per 1M tokens`
- `per decision = live lines + investigation_calls * text call + reviewer_calls * text call`
- `voice = voice_calls * (live call + reviewer)`
- `flash = flash_verdict_events * text call(flash_verdict_tokens_in, flash_verdict_tokens_out)`
- `investigations = investigation_events * text call(investigation_tokens_in, investigation_tokens_out)`
- `cloud_run = 0 when the ASSUMPTION says the team stays inside the free tier`
- `total = flash + investigations + voice + cloud_run ; per_dev = total / developers`

- per decision = 0.04066875
- flash verdicts = 0.075
- investigations = 0.05625
- voice = 1.4709375
- cloud run = 0.0
- monthly total = 1.6021875
- per developer = 0.16021875
- 2027 text rates monthly total = 1.741875
- 2027 per developer = 0.1741875

Modelled from Vertex list prices in prices.json. Volumes are ASSUMPTION until measured. Not a bill.

## Measured runs

Measured cost per decision is separate: `GET /api/v1/cost` (decision_cost.py) prices real usage only. With no real run it stays blank. n = 0. Label: not measured. This is not a bill.

## Per gated decision

Each gated decision has three cost drivers: model tokens, text-to-speech, and the phone push. A cell is filled only from a real run. This file has none, so each driver stays blank. n = 0. Not a bill.

| Driver | Measured | n |
| --- | --- | --- |
| tokens | not measured | 0 |
| text-to-speech | not measured | 0 |
| push | not measured | 0 |

Gemini Enterprise has a 30-day trial on Business, Standard, and Plus. Standard or Plus is required to register a custom ADK or A2A agent. Agent Platform is billed separately, pay as you go. No product price is set in this file.

Marketplace revenue share, schedule effective 21 April 2025: a new private offer is 3% under $1M, 2% from $1M to under $10M, and 1.5% at $10M or more. A standard offer is 3%. Channel shifts, migrations, and native renewals are 1.5%. Private-offer commit drawdown is capped at 25% of the commitment.

Sources: https://cloud.google.com/gemini-enterprise/faq ; https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent ; https://cloud.google.com/terms/marketplace-revenue-share-schedule ; https://cloud.google.com/blog/topics/partners/upgrades-to-google-cloud-marketplace-for-partners
