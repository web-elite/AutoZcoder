# Free GLM Credits and Provider Routing

The dashboard's **Free GLM Credits** section manages independent provider credentials and exposes configured GLM models through this gateway.

## Supported providers

Offer data below was checked on 2026-11-29. Offers, regions, model IDs, pricing and eligibility can change; confirm them in each provider's own dashboard before relying on them.

| Provider | API base URL | Suggested GLM model | Offer category |
|---|---|---|---|
| Z.AI | `https://api.z.ai/api/paas/v4` | `glm-4.7-flash` | Ongoing free model tier |
| ModelScope | `https://api-inference.modelscope.cn/v1` | `ZhipuAI/GLM-5.2` | Daily Magicube allowance |
| NVIDIA NIM | `https://integrate.api.nvidia.com/v1` | `z-ai/glm-5.3-flash` | Free endpoint / trial terms |
| Fireworks AI | `https://api.fireworks.ai/inference/v1` | `accounts/fireworks/models/glm-5p3` | One-time trial credit |
| Regolo.ai | `https://api.regolo.ai/v1` | `glm5.2` | Trial allowance |
| Sarvam AI | `https://api.sarvam.ai/v2` | `glm5.3` | Signup-credit eligibility must be checked |
| Baseten | `https://inference.baseten.co/v1` | `zai-org/GLM-5.3` | One-time trial credit |
| W&B Inference | `https://api.inference.wandb.ai/v1` | `zai-org/GLM-5.2` | Trial/free-tier limits |
| OpenRouter | `https://openrouter.ai/api/v1` | Set only when a free GLM route is listed | Aggregator; no free GLM tier assumed |

## Setup

1. Open **Free GLM Credits** in the gateway dashboard.
2. Open the provider's signup / offer page and obtain an API key from your own account.
3. Paste one or more API keys (one per line), confirm the exact model ID, and enable the provider.
4. Save, then use **Test API key**. The test only checks the provider's `/models` endpoint; it does not spend inference tokens.
5. The gateway lists enabled providers with saved keys under `GET /v1/models`.

The API key file is stored next to the configured SQLite database as `free-glm-credits.json`. On POSIX systems the file is written with mode `0600`; protect the gateway data directory and backups as secrets.

## Calling a provider through this gateway

The provider model name is namespaced as `provider-id::model-id`. For example:

```json
{
  "model": "nvidia::z-ai/glm-5.3-flash",
  "messages": [
    {"role": "user", "content": "Write a short Python example"}
  ],
  "stream": true
}
```

The same namespaced model works on both OpenAI Chat Completions (`/v1/chat/completions`) and Anthropic Messages (`/v1/messages`) endpoints. Existing clients continue using the same gateway URL and client key; only the model name changes.

The gateway currently uses the configured model ID exactly as entered. It does not silently substitute a different model. Provider errors and quota/rate-limit responses are returned to the caller.

## Claims and daily rewards

The provider links in the dashboard open the official offer or account page. AutoClaw daily login rewards and ModelScope Magicubes must be claimed in the relevant account UI unless the provider publishes a documented claim API. No browser automation, bulk account creation, CAPTCHA bypass, identity/device spoofing, or anti-abuse evasion is part of this feature.

## Operational notes

- Provider enable/disable is independent; disabling a provider immediately prevents its namespaced models from being used.
- Multiple API keys can be saved for one provider. The gateway may try another saved key after an authentication failure or transient server error. It never rotates keys to work around HTTP 429 rate limits or exhausted-credit responses.
- A provider marked **Verify offer** is included as a configurable API adapter, not a promise of free credit.
- Free credits are usually non-transferable, time-limited, or restricted to personal/non-commercial use. Check the provider's terms before exposing the gateway to other users.
