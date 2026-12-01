# Unit economics

Prices below are copied from the 26 Nov 2026 price sheet. Volumes are labeled `ASSUMPTION`. Vertex AI / Agent Platform prices may differ; ASSUMPTION until confirmed on the Vertex pricing page.

## Prices used

| Item | Price | Source |
| --- | --- | --- |
| gemini-3.5-flash-lite input | $0.3 per 1M tokens | Gemini Developer API pricing page, read 26 Nov 2026 |
| gemini-3.5-flash-lite output | $2.5 per 1M tokens | Gemini Developer API pricing page, read 26 Nov 2026 |
| gemini-3.8-flash input through 31 Dec 2026 | $0.75 per 1M tokens | Gemini Developer API pricing page, read 26 Nov 2026 |
| gemini-3.8-flash output through 31 Dec 2026 | $3.75 per 1M tokens | Gemini Developer API pricing page, read 26 Nov 2026 |
| gemini-3.8-flash input from 1 Jan 2027 | $1.5 per 1M tokens | Gemini Developer API pricing page, read 26 Nov 2026 |
| gemini-3.8-flash output from 1 Jan 2027 | $7.5 per 1M tokens | Gemini Developer API pricing page, read 26 Nov 2026 |
| gemini-3.8-live input audio | $0.005 per minute | Gemini Developer API pricing page, read 26 Nov 2026 |
| gemini-3.8-live output audio | $0.018 per minute | Gemini Developer API pricing page, read 26 Nov 2026 |
| gemini-3.8-live input text | $0.75 per 1M tokens | Gemini Developer API pricing page, read 26 Nov 2026 |
| gemini-3.8-live output text | $4.5 per 1M tokens | Gemini Developer API pricing page, read 26 Nov 2026 |
| Cloud Run CPU | $2.4e-05 per vCPU-s | Cloud Run pricing us-central1, read 26 Nov 2026 |
| Cloud Run memory | $2.5e-06 per GiB-s | Cloud Run pricing us-central1, read 26 Nov 2026 |
| Cloud Run requests | $0.4 per 1M requests | Cloud Run pricing us-central1, read 26 Nov 2026 |

Cloud Run free tier per month: 180000 vCPU-s, 360000 GiB-s, 2000000 requests.

## Assumptions

- `ASSUMPTION` developers = 10
- `ASSUMPTION` scans_per_month = 1000
- `ASSUMPTION` flash_lite_events = 100
- `ASSUMPTION` flash_lite_tokens_in = 2500
- `ASSUMPTION` flash_lite_tokens_out = 150
- `ASSUMPTION` flash_verdict_events = 20
- `ASSUMPTION` flash_verdict_tokens_in = 3000
- `ASSUMPTION` flash_verdict_tokens_out = 400
- `ASSUMPTION` investigation_events = 5
- `ASSUMPTION` investigation_tokens_in = 10000
- `ASSUMPTION` investigation_tokens_out = 1000
- `ASSUMPTION` voice_calls = 50
- `ASSUMPTION` voice_minutes = 1.5
- `ASSUMPTION` voice_text_in = 4000
- `ASSUMPTION` voice_text_out = 400
- `ASSUMPTION` cloud_run_usd = 0

## Arithmetic

- `lite = events * (tokens_in / 1e6 * 0.30 + tokens_out / 1e6 * 2.50)`
- `flash = events * (tokens_in / 1e6 * flash_in + tokens_out / 1e6 * flash_out)`
- `voice = calls * (minutes * (0.005 + 0.018) + text_in / 1e6 * 0.75 + text_out / 1e6 * 4.50)`
- `cloud_run = 0 when the ASSUMPTION says the team stays inside the free tier`
- `total = lite + flash_verdicts + flash_investigations + voice + cloud_run`
- `per_dev = total / developers`

- lite = 0.11249999999999999
- flash verdicts = 0.07500000000000001
- investigations = 0.056249999999999994
- voice = 1.9650000000000005
- cloud run = 0.0
- monthly total = 2.20875
- per developer = 0.220875 (shown as ~$0.22 when the defaults are used)
- 2027 flash rates monthly total = 2.34
- 2027 per developer = 0.234

This build runs the fake model. These are modelled costs, not a bill.

## Measured runs

No measured token counts or per-call usage are on this machine. n = 0. Label: not measured. This is not a bill. The modelled totals above stay the 26 Nov 2026 sheet with ASSUMPTION volumes.

## Per gated decision

Each gated decision has three cost drivers: model tokens, text-to-speech, and the phone push. A cell is filled only from a real run. This machine has none, so each driver stays blank. n = 0. Not a bill.

| Driver | Measured | n |
| --- | --- | --- |
| tokens | not measured | 0 |
| text-to-speech | not measured | 0 |
| push | not measured | 0 |

Gemini Enterprise has a 30-day trial on Business, Standard, and Plus. Standard or Plus is required to register a custom ADK or A2A agent. Agent Platform is billed separately, pay as you go. No product price is set in this file.

Marketplace revenue share, schedule effective 21 April 2025: a new private offer is 3% under $1M, 2% from $1M to under $10M, and 1.5% at $10M or more. A standard offer is 3%. Channel shifts, migrations, and native renewals are 1.5%. Private-offer commit drawdown is capped at 25% of the commitment.

Sources: https://cloud.google.com/gemini-enterprise/faq ; https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent ; https://cloud.google.com/terms/marketplace-revenue-share-schedule ; https://cloud.google.com/blog/topics/partners/upgrades-to-google-cloud-marketplace-for-partners
