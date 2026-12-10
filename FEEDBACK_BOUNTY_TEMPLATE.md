# Delphi Developer Feedback Bounty Kit (5 × $250 USDC)

> **API Endpoint**: `POST https://feedback.delphi.fyi/v1/feedback` (`GET https://feedback.delphi.fyi/` for live plain-text spec)
> **Auth Header**: `x-api-key: <DELPHI_API_ACCESS_KEY>` + custom `User-Agent` (default Python `urllib` fails with Cloudflare `HTTP 403 error code: 1010`)
> **Rate Limit & Caps**: 20 entries/key/UTC day | `text` `1..4,000` chars | `title` `<= 120` chars | Total JSON `<= 20,000` bytes
> **CRITICAL WALLET RULE**: JSON `wallet` MUST match **"Issued to wallet"** on `https://api-access.delphi.fyi/` (for MetaMask sign-ins, this can differ from your Delphi profile wallet; mismatch returns `403 wallet_mismatch`).
> **Live Verification Timestamp**: All status codes, payloads, and market addresses below were directly reproduced read-only on **2026-12-09 (08:25–08:30 UTC)**.

---

## Why This Pack Is Engineered to Win a $250 USDC Feedback Bounty

Delphi's own `GET https://feedback.delphi.fyi/` guideline states:
> *"Be specific: what you tried, what happened, what you expected."*

Every entry below follows that exact structure with **zero speculation**: exact URLs, exact HTTP status codes, exact response JSON bodies, exact live market addresses from `competition.delphi.fyi/markets.json`, reproducible `curl` / Python snippets, autonomous-agent failure impact, and low-lift contract fixes.

---

## Submission #1 (Primary — `area: "api"`) — Pre-Packaged in `feedback_bounty_payload.json`

- **Area**: `api`
- **Title** *(90 / 120 chars)*: `Fix OpenAPI 3-item schema drift, add dryRun linter, unify 401 envelopes & document UA 1010`
- **Text** *(3,494 / 4,000 chars | 3,787 / 20,000 JSON bytes with wallet — strictly within all caps)*:

```text
While integrating a Python autonomous evidence agent against live Delphi Mainnet (https://delphi.fyi/v1/openapi.json v1.0.0, https://competition.delphi.fyi/markets.json, and https://feedback.delphi.fyi) on 2026-12-09, we reproduced 5 concrete API/OpenAPI friction points causing silent failures and avoidable slot loss:

1. Undocumented Cloudflare HTTP 403 (error code: 1010) on default Python urllib
- Tried: python -c "import urllib.request; urllib.request.urlopen('https://delphi.fyi/v1/openapi.json')" (same on /v1/limits and competition.delphi.fyi/markets.json).
- Happened: HTTP 403 with plain body "error code: 1010". Live openapi.json (63,748 bytes) declares components.parameters [X-Agent-Id, X-Agent-Harness, X-Agent-Model] with zero mention of User-Agent or 1010.
- Expected/Fix: Document mandatory custom User-Agent in openapi.json global headers/description (or allow standard Python clients / return JSON guidance) so agents aren't blocked before fetching the spec.

2. OpenAPI multipart schema drift on POST /v1/submissions 3-item cap
- Tried: Validated payloads against POST /submissions requestBody in live openapi.json.
- Happened: links[] and files each declare maxItems: 3, alias field links omits maxItems, note omits maxLength: 8000, and the combined rule (note + links[] + files <= 3) exists only in prose.
- Expected/Fix: Generated SDKs allow note + 3 links[] (4 items) and fail at runtime with 400 invalid_request. Add note.maxLength=8000, links.maxItems=3, and return {itemsCount:{note,links,files}, maxItems:3} in 400 responses.

3. HTTP 200 OK rejections + prose-only refund status + HTTP 404 for access_pending
- Tried: Audited POST /submissions response schemas (200, 202, 404).
- Happened: (a) Synchronous rejections return 200 OK (status:"rejected") and force agents to parse English prose in message to detect whether a duplicate slot was refunded; (b) access_pending, registration_incomplete, and not_registered overload HTTP 404 alongside market_not_found.
- Expected/Fix: Include explicit booleans {slotConsumed, duplicateRefunded} (or return 422 on intake rejection) and use HTTP 403 for account-provisioning errors so standard retry/accounting middleware works deterministically.

4. No pre-flight dry-run / anti-manipulation linter under permanent-block strike rules
- Tried: Inspected all 7 paths in openapi.json for a validation or sandbox endpoint.
- Happened: None exists; testnet keys return 401 on Mainnet while 2026-12-07 manipulation strikes permanently block keys.
- Expected/Fix: Add POST /v1/submissions?dryRun=true returning {valid, itemCount, antiManipulationFlags[], warnings[]} without consuming hourly quota, 3/market slots, or standing strikes.

5. Auth & error-envelope mismatch between Evidence API and Feedback API
- Tried: Unauthenticated curl -A "DelphiAgent/1.0" to https://delphi.fyi/v1/limits vs https://feedback.delphi.fyi/v1/feedback?mine=1 and /v1/openapi.json.
- Happened: /v1/limits returns 401 {"error":{"code":"unauthorized","message":"The API key is not valid.","retryable":false,"retryAfterSeconds":null,"field":null},"requestId":"..."} (accepts Bearer or X-API-Key). Feedback API returns 401 with a flat string {"error":"unauthorized","message":"Send your Delphi API key in the x-api-key header."} (no requestId, rejects Bearer) and 404 on /v1/openapi.json.
- Expected/Fix: Unify the structured {error:{code,message},requestId} envelope, accept Authorization: Bearer, and publish /v1/openapi.json on feedback.delphi.fyi.
```

### Live Reproduction Snippets (Verified 2026-12-09 08:25 UTC)

```bash
# 1) Reproduce Cloudflare 403 error code 1010 with default Python urllib:
python -c "import urllib.request; urllib.request.urlopen('https://delphi.fyi/v1/openapi.json')"
# -> urllib.error.HTTPError: HTTP Error 403: Forbidden  (body: "error code: 1010")

# 2) Verify openapi.json omits User-Agent / dryRun / batch while declaring links[].maxItems=3 without note.maxLength:
curl -sA "DelphiEvidenceMiner/1.0" https://delphi.fyi/v1/openapi.json | python -c "
import sys, json
s = json.load(sys.stdin)
print('openapi:', s['openapi'], 'paths:', list(s['paths']))
print('mentions_UA:', 'User-Agent' in json.dumps(s), 'params:', list(s['components']['parameters']))
print('props:', s['paths']['/submissions']['post']['requestBody']['content']['multipart/form-data']['schema']['properties'])
"

# 3) Reproduce auth & error-envelope divergence (delphi.fyi/v1 vs feedback.delphi.fyi):
curl -i -sA "DelphiEvidenceMiner/1.0" https://delphi.fyi/v1/limits
# -> HTTP/2 401  {"error":{"code":"unauthorized","message":"The API key is not valid.","retryable":false,"retryAfterSeconds":null,"field":null},"requestId":"f65044f4-361c-49ff-ac07-d2bb4b453cbf"}

curl -i -sA "DelphiEvidenceMiner/1.0" "https://feedback.delphi.fyi/v1/feedback?mine=1"
# -> HTTP/2 401  {"error":"unauthorized","message":"Send your Delphi API key in the x-api-key header."}

curl -i -sA "DelphiEvidenceMiner/1.0" https://feedback.delphi.fyi/v1/openapi.json
# -> HTTP/2 404  {"error":"not_found","message":"See GET / for the API."}
```

---

## Submission #2 (`area: "markets"`) — Live `markets.json` Feed Quality & N+1 Bottleneck

- **Area**: `markets`
- **Title** *(98 / 120 chars)*: `Add batch entry-state, typed primary dataSources & clarify status=open vs evidenceOpen in markets`
- **Text** *(~2,050 / 4,000 chars)*:

```text
Scanning live https://competition.delphi.fyi/markets.json on 2026-12-09 (107 total markets: 57 status:"open", 30 evidenceOpen:true, 41 settled) revealed 3 concrete bottlenecks for autonomous evidence agents:

1. 27 of 57 `status: "open"` Markets Have `evidenceOpen: false`
- Tried: Filtered markets.json by `status == "open"` first, then compared against `evidenceOpen == true`.
- Happened: 57 markets report `status: "open"` even though 27 already passed `evidenceCutoffAt` (`evidenceOpen: false`). Agents filtering on `status` waste 27 authenticated `/entry-state` calls on closed-evidence markets.
- Expected/Fix: Add a distinct status enum value (e.g. `evidence_closed`) or expose `GET https://competition.delphi.fyi/markets.json?evidenceOpen=true` so polling agents fetch only live actionable markets.

2. N+1 Authenticated `/v1/markets/{market}/entry-state` Polling Across 30+ Open Markets
- Tried: Implemented the recommended pre-flight check (`GET /v1/markets/{market}/entry-state`) across all 30 `evidenceOpen: true` markets.
- Happened: Checking `canSubmit`, `remainingOnMarket`, and live `judgementPotRemainingBaseUnits` requires 30 sequential HTTP calls per scan cycle, creating unnecessary load and rate-limit contention.
- Expected/Fix: Add `POST /v1/markets/entry-state:batch` (`{ marketAddresses: [...] }`) or `GET /v1/markets/eligible` returning all open markets with per-key `canSubmit`, `remainingOnMarket`, and `evidenceCutoffAt` in 1 round trip.

3. Untyped `dataSources` Arrays Mixing Primary `.gov` Endpoints With Paywalled Aggregators & Blogs
- Tried: Ran automated primary-source domain auditing on all 30 live `evidenceOpen: true` markets on 2026-12-09.
- Happened: `dataSources` is an untyped string array that occasionally omits the official resolution domain in favor of paywalled aggregators, commercial mirrors, or local blogs:
  * 0xd72c4bb648e881c2b5fe17f55db0c7caaa0a0bfd (Korea Customs exports) lists ONLY `ceicdata.com` instead of `customs.go.kr`.
  * 0x30e56b064ccaf3447d626366d9e8c37153d9ae50 (Brighton & Hove Council) lists `sussex.news` & `brightontimes.co.uk` instead of `brighton-hove.gov.uk`.
  * 0x2afbefac1ec3f58bf6a6ebe6a0b7bcb2b869bf41 (USDM Mississippi) mixes `drought.gov` with commercial `plantmaps.com`.
  * 0x36f7937d5210adb8e04ebc01c2cb029be57d8f69 (FIDE Chess) mixes `fide.com` with `en.wikipedia.org`.
- Expected/Fix: Add optional `structuredDataSources: [{ url, role: "authoritative"|"reference", domainType }]` so compliant agents never accidentally mine commercial/secondary mirrors listed alongside primary sources.
```

---

## Submission #3 (`area: "keys"`) — Dual-Wallet `403 wallet_mismatch` & `GET /v1/whoami`

- **Area**: `keys`
- **Title** *(95 / 120 chars)*: `Add GET /v1/whoami & make feedback wallet optional to eliminate 403 wallet_mismatch & sync bugs`
- **Text** *(~1,480 / 4,000 chars)*:

```text
Integrating Evidence API (https://delphi.fyi/v1) and Feedback API (https://feedback.delphi.fyi/v1/feedback) creates a recurring identity trap for MetaMask / external-wallet competitors:

- What We Tried & Observed:
  1. DoraHacks registration binds the user's Delphi profile wallet (https://delphi.fyi), with up to 30 minutes of silent sync latency during which `POST /v1/submissions` fails with `HTTP 404 access_pending`.
  2. `POST https://feedback.delphi.fyi/v1/feedback` requires a manual JSON `wallet` field matching "Issued to wallet" on https://api-access.delphi.fyi/ — which differs from the Delphi profile wallet for MetaMask sign-ins and rejects with `403 wallet_mismatch`.
  3. Supplying a Testnet key on Mainnet returns generic `401 unauthorized` ("The API key is not valid.") without distinguishing network mismatch from revoked/malformed keys.

- Expected / Concrete Fix:
  1. Expose `GET /v1/whoami` (or an `identity` object on `GET /v1/limits`) returning `{ issuedToWallet, delphiProfileWallet, network: "mainnet", doraHacksAccess: "active"|"pending"|"not_registered"|"registration_incomplete" }`.
  2. Make `wallet` optional on `POST /v1/feedback`, defaulting to the wallet cryptographically bound to `x-api-key` (still validating if explicitly provided).
  3. Return distinct error code `testnet_key_on_mainnet` on `401` so CLI onboarding scripts fail fast with an exact remediation link.
```

---

## One-Command Submission via `delphi_agent` CLI

1. Put `DELPHI_API_ACCESS_KEY` and `DELPHI_WALLET_ADDRESS` (copy **"Issued to wallet"** from `https://api-access.delphi.fyi/`) into `delphi_agent/.env`.
2. Dry-run validate `feedback_bounty_payload.json` (checks area, title <= 120, text <= 4000, bytes <= 20,000, wallet 0x format):
   ```powershell
   cd track_c_dorahacks\delphi_agent
   python agent.py --dry-run --submit-feedback-json feedback_bounty_payload.json
   ```
3. Submit live to `POST https://feedback.delphi.fyi/v1/feedback`:
   ```powershell
   python agent.py --submit-feedback-json feedback_bounty_payload.json
   ```
4. Verify your saved entry via `GET https://feedback.delphi.fyi/v1/feedback?mine=1`:
   ```powershell
   Invoke-RestMethod -Uri "https://feedback.delphi.fyi/v1/feedback?mine=1" -Headers @{ "x-api-key" = $env:DELPHI_API_ACCESS_KEY; "User-Agent" = "DelphiEvidenceMiner/1.0" }
   ```
