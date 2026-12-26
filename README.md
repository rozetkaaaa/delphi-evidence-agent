# Delphi Evidence Agent (`delphi_agent`)

**Autonomous Primary-Source Evidence Mining, Multi-Format Document Extraction & Cross-Verification Engine (Python · MIT Licensed)**

> **Author & Engineering Portfolio**: [Aslan Gomma — Portfolio](https://rozetkaaaa.github.io/studio-previews/portfolio/?lang=en)  
> **Related Systems**: [ScreenQR](https://github.com/rozetkaaaa/ScreenQR) ([Live Offline PWA](https://rozetkaaaa.github.io/ScreenQR/)) · [AevumPayFlow](https://github.com/rozetkaaaa/aevum-payflow) ([Live Checkout dApp](https://rozetkaaaa.github.io/aevum-payflow/)) · [Solizardking/Crust PR #639](https://github.com/Solizardking/Crust/pull/639) (`MPL-02: inert agent directory fixtures and cross-implementation replay`)  
> **Verification Status**: `36/36` offline `pytest` suite PASS · Zero hardcoded secrets · Zero-hallucination verbatim quote verification

`delphi_agent` is a deterministic Python evidence-mining and document cross-verification pipeline built for live prediction-market evidence APIs (`https://delphi.fyi/v1` and `https://competition.delphi.fyi/markets.json`). It extracts verifiable primary facts from official government, parliamentary, statistical, and release sources (HTML, PDF, JSON APIs, CSV), detects sources that fail plain-HTTP non-JS automated judges, builds compliant primary-document snapshots (`<= 20 pages`, `<= 10 MB`), enforces anti-manipulation rules, and submits audited multipart payloads with remote deduplication.

---

## Architecture

```mermaid
flowchart TD
    FEED["Live Markets Feed<br/>competition.delphi.fyi/markets.json"] --> SCAN["Market Scanner v2.1 (scanner.py)<br/>Pot density · Imminent cutoff · Entropy · Primary verifiability"]
    SCAN --> PRE["Pre-Flight Guards (client.py + agent.py)<br/>/v1/terms · /v1/limits · /entry-state · Remote Dedup Sync"]
    PRE --> MINE["Primary-Source Miner & Extractors (miner.py + primary_extractors.py)<br/>PyMuPDF/pypdf PDF · Official JSON APIs · CSV · Tier-1 Allowlist"]
    MINE --> JUDGE["Plain-HTTP Judge Fetch Simulator<br/>Flags JS SPAs, Cloudflare 403, Paywalls, >20p PDFs"]
    JUDGE --> VERIFY["Cross-Verifier & Information-Gain Scorer (verifier.py)<br/>Novelty vs Remote · Contradiction Guard · Anti-Manipulation Linter"]
    VERIFY --> ATT["Primary Snapshot Builder (attachments.py)<br/>Verified PDF/TXT (<=20p, <=10MB) · Hard <=3-Item Budget"]
    ATT --> EGRESS["Multipart Submission & Verdict Poller (client.py)<br/>POST /v1/submissions · Idempotency-Key · JSONL Audit Trail"]
```

### Why Plain-HTTP Judge Verification Matters
Automated evidence judges read only the submitted text note (`<= 8,000` chars), attached files (`<= 10 MB`, `<= 20` pages per PDF), and **one plain non-JS HTTP GET** per link — with no browser runtime and no web search.

In a live December 10 audit of all 8 `evidenceOpen=true` markets on `competition.delphi.fyi/markets.json`, **4 of 8 markets listed default sources that failed plain-HTTP judge retrieval** (Salesforce SPA returning 34 chars on `worldchampionship.fide.com`, Angular SPA returning 208 chars on `caqm.nic.in`, Cloudflare 403 on `agenciadenoticias.ibge.gov.br`, broken redirect on `assembly.go.kr/en/main.do`, and a 28-page PDF exceeding the 20-page cap on `knesset.gov.il`). `delphi_agent` detects those failure modes deterministically via `simulate_judge_basic_fetch` and rescues them with audited primary PDF/TXT snapshots while staying strictly within the 3-item budget (`1 note + 1 canonical URL + 1 verified snapshot`).

---

## Verification Proof

| Verification Layer | Scope & Evidence | Result |
| :--- | :--- | :---: |
| **Offline Unit & Integration Suite** | `pytest test_delphi_agent.py -v` covering PDF (`PyMuPDF` + `pypdf`), JSON APIs (Node.js dist, GitHub pulls, IBGE SIDRA), CSV datasets, judge-fetch JS/403/paywall detection, 20-page / 10 MB caps, 3-item budget, `InformationValueScorer`, anti-manipulation linting, remote dedup, and live pre-flight mocking | **`36/36` PASS** |
| **Zero-Hallucination Quote Guard** | Every mined candidate verifies verbatim substring match against the fetched primary document body (`quote_verified_in_body=True`) and blocks redirects to rumor, social, or bookmaker/prediction-market domains | **Enforced** |
| **Anti-Manipulation Linting** | Both outgoing notes AND generated PDF/TXT attachments are linted before disk write and HTTP egress (zero probabilities, zero odds/price comparisons, zero trading calls, zero prompt-injection phrases) | **Enforced** |
| **Queue & Telemetry Audit** | Dry-run verification of `runs/ready_evidence_queue.json` with 6 primary snapshots under `runs/attachments/` and structured JSONL logging to `runs/evidence_log.jsonl` | **Verified** |

---

## Core Modules

| File | Responsibility |
| :--- | :--- |
| `models.py` | Typed dataclasses matching live `markets.json` (including polymorphic `settled: null \| object`), `/v1/terms`, `/v1/limits`, `/v1/markets/{m}/entry-state`, `/v1/submissions`, `/v1/feedback`, and `ReadyQueueItem`. |
| `scanner.py` | Read-only Live Market Scanner v2.1 (`--scan-live-markets`): computes `pot_density_score`, `imminent_cutoff_priority`, `judge_fetchability_bonus`, `classify_cutoff_urgency_tier`, and remaining cutoff time. |
| `primary_extractors.py` | Multi-format primary extractors (`extract_pdf_text` via PyMuPDF/`pypdf`, `extract_json_api_facts`, `extract_csv_facts`) plus `simulate_judge_basic_fetch`. |
| `miner.py` | Primary-source collector with multilingual Tier-1 government/parliament/official allowlist (`usda.gov`, `ibge.gov.br`, `bcb.gov.br`, `knesset.gov.il`, `assembly.go.kr`, `shugiin.go.jp`, `caqm.nic.in`, `assemblee-nationale.fr`, `fide.com`, etc.), rumor/bookmaker blocklist, and redirect domain guard. |
| `attachments.py` | PyMuPDF verified PDF (`<= 20` pages, `<= 10 MB`) and UTF-8 TXT snapshot builders, pre/post anti-manipulation linter, disk auditor (`validate_attachment_file`), and hard `enforce_three_item_budget`. |
| `verifier.py` | `InformationValueScorer` (novelty vs remote submissions, criteria specificity, recency decay, judge readability), multi-domain corroboration, stance/numeric contradiction checks, persistent + remote dedup, and anti-manipulation linters. |
| `client.py` | Mainnet HTTP client with binary multipart `files` upload (`<= 10 MB`), `<= 3` items enforcement, custom `User-Agent`, UUID4 `Idempotency-Key`, `Retry-After` backoff, verdict poller (`poll_submission_verdict`), and full `--dry-run` simulator. |
| `agent.py` | CLI orchestrator supporting `--scan-live-markets`, `--submit-queue`, `--dry-run`, `--check-terms`, `--submit-feedback-json`, `--poll-verdict`, and autonomous multi-market mining. |
| `test_delphi_agent.py` | 36-test offline `pytest` suite requiring zero network calls and zero API keys. |

---

## Quickstart

### 1. Install Dependencies
```bash
git clone https://github.com/rozetkaaaa/delphi-evidence-agent.git
cd delphi-evidence-agent
pip install -r requirements.txt
```

### 2. Run Offline Verification (Zero API Keys Required)
```bash
# Run the full 36-test offline verification suite
pytest test_delphi_agent.py -v

# Dry-run the pre-vetted queue with verified primary PDF/TXT snapshots
python agent.py --dry-run --submit-queue runs/ready_evidence_queue.json

# Run read-only live market scanner (zero auth, zero submissions)
python agent.py --scan-live-markets --out runs/live_candidates_preview.json
```

### 3. Live Mainnet Configuration (Optional)
1. Copy `.env.example` to `.env` (`.env` is gitignored; no keys or secrets are stored in the repository).
2. Populate `DELPHI_API_ACCESS_KEY` and `DELPHI_WALLET_ADDRESS` issued via `https://api-access.delphi.fyi/`.
3. Inspect terms (`python agent.py --check-terms`) and set `DELPHI_TERMS_ACCEPT_CONFIRMED=true` before running non-dry-run submissions.

```bash
# Submit queue with live pre-flight (/v1/terms, /v1/limits, /entry-state), remote dedup, and verdict polling
python agent.py --submit-queue runs/ready_evidence_queue.json
```

---

## Honest Scope & Design Boundaries

- **What this repository is**: A deterministic, auditable Python evidence-mining and cross-verification engine originally engineered for the Gensyn & Delphi Agent Arena competition, structured cleanly for commercial inspection and reuse in automated research, regulatory monitoring, and primary-source verification pipelines.
- **What it does not claim**: It is an independent engineering implementation (MIT-licensed, single-author), not an official Gensyn/Delphi product. Live submission commands require user-supplied Delphi API credentials; all default tests and dry-run commands execute 100% offline with zero live egress.
- **Competition Archive**: Original hackathon submission notes and feedback-bounty payloads are preserved cleanly under [`docs/hackathon/`](docs/hackathon/) rather than cluttering the repository root.

---

## Author & Related Engineering Work

Built by **Aslan Gomma** — [Engineering Portfolio](https://rozetkaaaa.github.io/studio-previews/portfolio/?lang=en)

- **[ScreenQR](https://github.com/rozetkaaaa/ScreenQR)** ([Live Offline PWA](https://rozetkaaaa.github.io/ScreenQR/)) — Cross-OS on-screen QR scanner (Windows, macOS, Linux, Android, iOS, Offline PWA) with `<50 ms` decoding, Quiet Glass design system, and SHA-256 OTA updates.
- **[AevumPayFlow](https://github.com/rozetkaaaa/aevum-payflow)** ([Live Checkout dApp](https://rozetkaaaa.github.io/aevum-payflow/)) — Non-custodial `tUSD8` instant invoice checkout and multi-milestone escrow protocol (Shanghai EVM, EIP-3009 gasless checkout, EIP-2612 permit, 120-run stateful fuzzing).
- **[Solizardking/Crust PR #639](https://github.com/Solizardking/Crust/pull/639)** — Accepted scoped research & implementation PR (`MPL-02: inert agent directory fixtures and cross-implementation replay`).

## License
Released under the [MIT License](LICENSE).
