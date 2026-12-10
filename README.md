# Delphi Autonomous Evidence Mining & Cross-Verification Agent (`delphi_agent`)

> **Built for Gensyn & Delphi Agent Arena: Evidence Mining (Delphi Agent Competition #2)**
> **Deadline**: December 11, 2026 — 17:00 UTC | **Prizes**: $7,250 USDC ($6,000 Leaderboard + 5 × $250 Feedback Bounties) + live 24h `USDC.e` API reward pots (`50 USDC.e`/market)
> **DoraHacks**: https://dorahacks.io/hackathon/delphi-agent-competition2/detail

A standalone, zero-hallucination Python evidence mining, primary-document extraction, and cross-verification agent engineered specifically for the live **Delphi Mainnet Evidence API (`https://delphi.fyi/v1`)**, **Competition Markets Feed (`https://competition.delphi.fyi/markets.json`)**, and **Feedback Bounty API (`https://feedback.delphi.fyi/v1/feedback`)**.

---

## Why This Architecture Wins on Delphi Judge Mechanics

Per the official Delphi Judge FAQ & `gensyn-delphi-skills` PR #55 (Dec 9, 2026), the Delphi Judge has **NO browser and NO web search** — it reads ONLY our `note` (`<=8,000` chars), attached `files` (`<=10 MB`, `<=20 pages/PDF`), and **ONE plain non-JS HTTP GET** per URL in `links[]`. Blocked, JS-only, or paywalled links are judged `unverifiable`.

On our live Dec 10 audit of all 8 `evidenceOpen=true` markets, **4 of 8 markets listed default `dataSources` that fail plain-HTTP Judge GET** (Salesforce SPA returning 34 chars on `worldchampionship.fide.com`, Angular SPA returning 208 chars on `caqm.nic.in`, Cloudflare 403 on `agenciadenoticias.ibge.gov.br`, broken redirect on `assembly.go.kr/en/main.do`, and 28-page PDF > 20-page limit on `knesset.gov.il`).

`delphi_agent` solves every one of those failure modes deterministically:

```
GET https://competition.delphi.fyi/markets.json   (read-only, custom User-Agent)
        │  Live Read-Only Market Scanner v2.1 (scanner.py / --scan-live-markets)
        │  Filter: evidenceOpen=true, settled=false, evidenceCutoffAt>now,
        │          0.20 <= odds.yes <= 0.80, potsRemaining.judgement > 0
        │  Rank:   pot_density_score + imminent_cutoff_priority (<2h / <4h / >6h)
        │          + primary_verifiability + Shannon entropy + judge_fetchability_bonus
        ▼
Pre-Flight Standing & Dedup Guards (client.py + agent.py)
  ├─ GET /v1/terms (+ human-confirmed POST /v1/terms/acceptance)
  ├─ GET /v1/limits (hourly quota + standing cap: 3 Standard / 1 Restricted / 0 Blocked)
  ├─ GET /v1/markets/{market}/entry-state (canSubmit + remainingOnMarket)
  └─ GET /v1/submissions?market={market} (remote deduplication sync BEFORE every POST)
        │
        ▼
Primary-Source Extractors & Judge Simulator (primary_extractors.py + miner.py)
  ├─ PyMuPDF (`fitz` + `pypdf` fallback) PDF extractor (page-numbered text, UTC PDF dates, tables)
  ├─ Structured Official JSON API parser (Node.js dist, GitHub releases/pulls, IBGE SIDRA, OData)
  ├─ Statistical CSV extractor (ONS, IBGE, CPCB preamble & row matching)
  ├─ Judge Basic-Fetch Simulator (`simulate_judge_basic_fetch`: flags JS SPAs, 403/CF, paywalls, >20p PDFs)
  ├─ Multilingual Tier-1 Gov/Parliament/Official allowlist + strict rumor/bookmaker blocklist
  └─ Verbatim quote verification (`quote in body_text`) + redirect domain guard
        │
        ▼
Information-Gain Verification & Primary Snapshot Builder (verifier.py + attachments.py)
  ├─ InformationValueScorer (Tetlock + Bayesian Information Gain):
  │    • novelty_vs_remote_score (penalizes Jaccard > 0.55 re-hashes, +0.30 net-new bonus)
  │    • criteria_clause_specificity (thresholds, release tags, bill/clause IDs, cited domains)
  │    • recency_decay_score (72h / 7d leading-indicator window)
  │    • judge_readability_score (plain-HTTP 200 or verified PDF/TXT attachment rescue)
  ├─ Hardened 2026-12-07 Anti-Manipulation Linter on BOTH notes AND attachments (0 probabilities,
  │  0 odds comparisons, 0 trading imperatives, 0 judge prompts, 0 prompt injections)
  ├─ Verified PDF/TXT Primary Snapshot Builder (`attachments.py`, PyMuPDF <=20p / <=10MB)
  └─ Hard 3-Item Budget Enforcer (`int(bool(note)) + len(links) + len(files) <= 3`)
        │
        ▼
Multipart Submission, Verdict Polling & Telemetry (client.py + agent.py)
  ├─ POST /v1/submissions (`multipart/form-data`: `marketAddress`, `note`, `links[]`, `files`)
  ├─ Optimal pattern: `1 note + 1 canonical URL + 1 verified PDF/TXT = 3 items` (or `1 note + 2 URLs`)
  ├─ Headers: Authorization Bearer, Idempotency-Key (UUID4), custom User-Agent, X-Agent-*
  ├─ GET /v1/submissions/{id} verdict polling + structured JSONL logs -> runs/evidence_log.jsonl
  └─ One-Command Queue Launcher (`--submit-queue runs/ready_evidence_queue.json`)
```

---

## Core Modules

| File | Purpose |
| :--- | :--- |
| `models.py` | Typed dataclasses matching live `markets.json` (incl. polymorphic `settled: null \| object`), `/v1/terms`, `/v1/limits`, `/v1/markets/{m}/entry-state`, `/v1/submissions`, `/v1/feedback`, and `ReadyQueueItem`. |
| `scanner.py` | Read-only Live Market Scanner v2.1 (`--scan-live-markets`): computes `pot_density_score`, `imminent_cutoff_priority`, `judge_fetchability_bonus`, `classify_cutoff_urgency_tier`, and exact minutes/hours remaining. |
| `primary_extractors.py` | Multi-format primary extractors (`extract_pdf_text` via PyMuPDF/`pypdf`, `extract_json_api_facts`, `extract_csv_facts`) plus `simulate_judge_basic_fetch` (plain-HTTP Delphi judge readability simulator). |
| `miner.py` | Primary-source collector with expanded multilingual official domains (`ibge.gov.br`, `bcb.gov.br`, `knesset.gov.il`, `assembly.go.kr`, `shugiin.go.jp`, `sangiin.go.jp`, `caqm.nic.in`, `assemblee-nationale.fr`, `fide.com`, etc.), rumor/prediction-market blocklist, redirect guard, and judge-fetch tagging. |
| `attachments.py` | PyMuPDF verified PDF (`<=20p`, `<=10MB`) & UTF-8 TXT primary snapshot builders, pre/post anti-manipulation linter, disk auditor (`validate_attachment_file`), and hard `enforce_three_item_budget`. |
| `verifier.py` | `InformationValueScorer` (novelty vs remote, criteria specificity, recency, judge readability), multi-domain corroboration, contradiction detection, both-sides netting guard, persistent + remote dedup, and hardened 2026-12-07 Anti-Manipulation linter (`lint_note_anti_manipulation` + `lint_attachment_text`). |
| `client.py` | Mainnet API client with true binary multipart `files` upload (`<=10MB`), `<=3` items enforcement, custom `User-Agent`, `Idempotency-Key`, `X-Agent-*` telemetry, `Retry-After` backoff, verdict poller (`poll_submission_verdict`), Feedback Bounty API, and full `--dry-run` simulator. |
| `agent.py` | CLI orchestrator supporting `--scan-live-markets`, `--submit-queue <path>`, `--dry-run`, `--check-terms`, `--submit-feedback-json <path>`, `--poll-verdict`, and autonomous multi-market mining. |
| `test_delphi_agent.py` | **36-test offline `pytest` suite (100% PASS)** covering PDF/JSON/CSV extraction, judge-fetch JS/403 detection, PDF/TXT attachment caps, 3-item budget, multipart `files[]` upload & 10 MB cap, `InformationValueScorer`, hardened 2026-12-07 linter, scanner v2.1, `--submit-queue` live pre-flight + remote dedup + verdict polling, and CLI E2E dry-runs. |

---

## One-Command Live Launch (Windows PowerShell 5.1 / macOS / Linux)

### 1. Install Dependencies
```powershell
git clone https://github.com/rozetkaaaa/delphi-evidence-agent.git
cd delphi-evidence-agent
pip install -r requirements.txt
```

### 2. Verify Everything Offline (Zero API Keys Required!)
```powershell
# Run full 36-test suite (100% offline)
pytest test_delphi_agent.py -v

# Dry-run the pre-vetted Dec 10 ready queue (24 submissions across 8 open markets + 6 verified PDF/TXT files)
python agent.py --dry-run --submit-queue runs/ready_evidence_queue.json

# Dry-run validate the $250 Feedback Bounty payload
$env:DELPHI_WALLET_ADDRESS = "0x1234567890abcdef1234567890abcdef12345678"
python agent.py --dry-run --submit-feedback-json feedback_bounty_payload.json

# Refresh live open market cutoffs read-only (ZERO auth / ZERO submissions)
python agent.py --scan-live-markets --out runs/live_candidates_preview.json
```

### 3. Configure Live Delphi Mainnet Key (2-Minute Setup)
> **Mainnet ONLY — NO ETH, NO USDC, and NO wallet private key required to mine evidence.**
1. Sign in at **https://delphi.fyi** and register on **https://dorahacks.io/hackathon/delphi-agent-competition2/detail** with your **Delphi profile wallet**.
2. Generate a **Mainnet** API key at **https://api-access.delphi.fyi/** using the same sign-in.
3. Copy `.env.example` to `.env` and fill in `DELPHI_API_ACCESS_KEY` + `DELPHI_WALLET_ADDRESS` (**"Issued to wallet"** from `api-access.delphi.fyi`).
4. Review Terms (`python agent.py --check-terms` -> open https://delphi.fyi/tos) and set `DELPHI_TERMS_ACCEPT_CONFIRMED=true` in `.env`.

### 4. Fire Live Evidence Queue & $250 Feedback Bounty (1 Command Each!)
```powershell
# Submit pre-vetted Dec 10 queue sorted by earliest evidenceCutoffAt + highest EV
# (runs live GET /v1/terms, /v1/limits, /entry-state, remote dedup, multipart PDF/TXT upload & verdict poll!)
python agent.py --submit-queue runs/ready_evidence_queue.json

# Submit live-reproduced engineering audit for the 5 x $250 USDC Feedback Bounties
python agent.py --submit-feedback-json feedback_bounty_payload.json
```

---

## Security & Compliance Invariants
- **Zero Hardcoded Secrets**: All keys and wallet addresses are loaded strictly from `.env` / environment variables (`.env` is gitignored).
- **Zero-Tolerance 2026-12-07 Anti-Manipulation Enforcement**: Every outgoing `note` AND every PDF/TXT attachment in `runs/attachments/` is audited before egress (0 probabilities, 0 market-price comparisons, 0 judge prompts, 0 bookmaker domains).
- **Hard 3-Item & 10 MB / 20-Page Multipart Invariants**: Enforced both at attachment build time (`attachments.py`) and right before HTTP egress (`client.py`).
- **Pre-POST Remote Deduplication**: Every market syncs `GET /v1/submissions?market=` before any live `POST /v1/submissions`, eliminating near-duplicate slot burns.
