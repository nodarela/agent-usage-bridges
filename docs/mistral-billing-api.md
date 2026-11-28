# The Mistral endpoint the bridge uses

Checked on 2026-11-28. This is a summary of public material, not legal advice.

## Published in the official API specification

[`https://docs.mistral.ai/openapi.yaml`](https://docs.mistral.ai/openapi.yaml):

| Item | Value |
|---|---|
| Operation | `GET /v1/billing/budget` (`billing_api_public_get_budget`) |
| Group | `beta.billing`, shown as "(beta) Billing" |
| Description | "Return the organization's API and Vibe budgets for the current billing period." |
| Permission | "Requires the `see_org_inference_usage` permission." |
| Authentication | `DashboardContextAuth`: a public API key in the `x-api-key` header |
| Response | `vibe_budget` and `api_budget`: `usage_percentage` (0-100), `initial_budget`, `currency` (may be null), `reset_at`, `payg_enabled` (documented as meaningful only for the Vibe budget) |

The [API reference](https://docs.mistral.ai/api/) lists it under "Beta Billing".

## Used by the official CLI

The Apache-2.0 [Mistral Vibe](https://github.com/mistralai/mistral-vibe) CLI (inspected: version
3.1.2, `vibe/app_server/_billing.py`) reads the same endpoint, describes it as part of the public
billing API, and authenticates with a bearer token. The bridge defaults to that header and offers
`--auth-header x-api-key`.

## Using it responsibly

- **Beta:** the endpoint may change or disappear.
- **Your agreement applies:** see Mistral's [terms](https://legal.mistral.ai/terms). Among other
  things they restrict transferring API keys and giving third parties access to your account. The
  bridge runs on your machine with your own key and sends it only to `api.mistral.ai`.
- **Frequency:** the bridge asks only when the app asks, at most once a minute, and backs off after
  failures.
- Nothing here states that Mistral approves or supports this tool.
