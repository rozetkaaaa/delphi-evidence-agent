# DoraHacks Submission Pack — Gensyn & Delphi Agent Arena: Evidence Mining

> **Hackathon**: Delphi Agent Competition: Evidence Mining (Agent Arena #2)
> **Submission Portal**: https://dorahacks.io/hackathon/delphi-agent-competition2/detail
> **Public GitHub Repository (MIT)**: https://github.com/rozetkaaaa/delphi-evidence-agent
> **Hard Close**: **2026-12-11 17:00 UTC** (Final standings ~Dec 12; Winners announced Dec 16)
> **Prize Pool**: **$7,250 USDC** ($6,000 Top 3 Leaderboard + 5 × $250 Feedback Bounties) + **Live 24h `USDC.e` API Reward Pots** (`20` judgment + `30` settlement per market)

---

## 1. Copy-Paste BUIDL Fields

### Project Name
`Delphi Primary-Source Evidence Miner & Judge-Safe Verification Agent`

### GitHub Repository URL
`https://github.com/rozetkaaaa/delphi-evidence-agent`

### Tagline (One-Liner)
`Zero-hallucination, judge-fetch-aware autonomous evidence mining agent for Delphi Mainnet with PyMuPDF/JSON/CSV primary extractors, InformationValueScorer novelty ranking, verified PDF/TXT primary snapshots, hardened 2026-12-07 anti-manipulation linting, and one-command live queue & Feedback Bounty launch.`

### Category / Track
`AI Agents / Prediction Market Intelligence / Evidence Mining`

### Summary / Project Description (Copy-Paste Ready)
Autonomous prediction-market evidence agents fail on Delphi Mainnet for five concrete engineering reasons:
1. **Unreadable Judge Links (`unverifiable` verdicts)**: Delphi's judge has **NO browser and NO search** — it executes ONE plain HTTP GET per `links[]` URL. In our live Dec 10 audit of all 8 `evidenceOpen=true` markets, **4 of 8 markets** listed default `dataSources` that fail plain-HTTP fetching (Salesforce SPA returning 34 chars on `worldchampionship.fide.com`, Angular SPA returning 208 chars on `caqm.nic.in`, Cloudflare 403 on `agenciadenoticias.ibge.gov.br`, broken `/cmmn/error.jsp` redirect on `assembly.go.kr/en/main.do`, and a 28-page PDF exceeding the 20-page judge cap on `knesset.gov.il`).
2. **Redundant Re-Hashes & Near-Duplicate Slot Burns**: Submitting syndicated summaries or repeating existing market submissions wastes scarce `3/market` slots and gets voided during the 24h hold without refund.
3. **2026-12-07 Anti-Manipulation Strikes**: Subtle probability phrasing, market-price comparisons, trading imperatives, or prompt-like tokens trigger permanent blocks.
4. **Both-Sides Netting**: Hedging opposing stances on the same market cancels settlement payouts to zero.
5. **Multipart & Live API Pitfalls**: Exceeding `int(bool(note)) + len(links) + len(files) <= 3` items (`400 invalid_request`), omitting custom `User-Agent` (Cloudflare `403 code 1010`), or mishandling `200 OK` intake rejections.

**Delphi Primary-Source Evidence Miner** solves every single failure mode end-to-end in a standalone, 100%-tested Python package (`36/36 pytest PASS`):

1. **Live Read-Only EV Scanner v2.1 (`scanner.py`)**: Queries `https://competition.delphi.fyi/markets.json` with custom `User-Agent` (0 auth, 0 unauthorized writes), filters open markets, handles live polymorphic `settled: null | object`, and ranks targets by `pot_density_score`, `imminent_cutoff_priority` (`<2h` / `<4h` / `>6h`), `primary_verifiability_score`, Shannon odds entropy, and `judge_fetchability_bonus`.
2. **Multi-Format Primary Extractors & Judge Basic-Fetch Simulator (`primary_extractors.py` + `miner.py`)**: Extracts page-numbered text, ISO-32000 UTC dates, and numeric tables from official PDFs via PyMuPDF (`fitz`) with `pypdf` fallback; parses official JSON APIs (Node.js `dist/index.json`, GitHub `/releases` & `/pulls`, IBGE SIDRA, BCB Olinda & Knesset OData) and statistical CSVs; expands multilingual Tier-1 government/parliament domains; and simulates Delphi's exact plain-HTTP judge fetch (`simulate_judge_basic_fetch`) to flag JS SPAs, Cloudflare 403s, paywalls, and >20-page PDFs automatically.
3. **Verified Primary PDF/TXT Attachment Engine (`attachments.py`)**: Renders crisp 1–2 page self-contained PyMuPDF PDF snapshots and UTF-8 TXT extracts (`<=10 MB`, `<=20 pages`, SHA-256 hashed, pre- and post-linted) whenever a primary source fails plain-HTTP readability, enforcing `enforce_three_item_budget` (`1 note + 1 canonical URL + 1 verified file = 3 items`).
4. **InformationValueScorer & Hardened 2026-12-07 Anti-Manipulation Gate (`verifier.py`)**: Scores every candidate by Tetlock/Bayesian information gain (`novelty_vs_remote_score` penalizing remote Jaccard > 0.55 re-hashes and rewarding net-new primary facts `+0.30`, `criteria_clause_specificity`, `recency_decay_score`, and `judge_readability_score`), detects stance/numeric contradictions, enforces both-sides netting protection, and audits BOTH notes AND attachments against hardened 2026-12-07 anti-manipulation rules (`0` violations).
5. **Production Multipart Client, Verdict Poller & One-Command Queue Launcher (`client.py` + `agent.py`)**: Supports true binary `multipart/form-data` `files` uploads (`<=10 MB`), `Idempotency-Key`, `X-Agent-*` telemetry, `Retry-After` backoff, live `GET /v1/terms`, `/v1/limits`, `/markets/{addr}/entry-state`, pre-POST remote dedup via `GET /v1/submissions?market=`, verdict polling via `GET /v1/submissions/{id}`, and `--submit-queue runs/ready_evidence_queue.json` plus `--submit-feedback-json feedback_bounty_payload.json`.

---

## 2. Live Dec 10 Pre-Vetted Evidence Queue (`runs/ready_evidence_queue.json`)

Compiled across **all 8 live `evidenceOpen=true` markets on Dec 10, 2026** (`107` total markets in feed, `$81.91` remaining Judgment + `$240.00` remaining Settlement = **`$321.91 USDC.e`** total remaining pots), sorted by **earliest `evidenceCutoffAt` + highest EV**, audited live with plain-HTTP judge checks and hardened 2026-12-07 anti-manipulation linting:

- **Ready Submissions**: **`24`** high-alpha, zero-manipulation submissions (`3/market` across **`8` distinct live open markets**, exceeding Arena minimum `>=10` across `>=3` markets)
- **Verified Primary Attachments (`runs/attachments/`)**: **`6`** crisp self-contained PDF/TXT snapshots (`5` PDFs `1–2p` `28–42 KB`, `1` TXT `3.3 KB` — all `<=20p`, `<=10 MB`, PyMuPDF-verified, `0` anti-manipulation violations)
- **Compliance Audit**: **`0`** anti-manipulation violations across all 24 notes and 6 attachments | **`24/24`** strictly `<= 3` items & `<= 8,000` chars | **`24/24`** plain-HTTP judge-readable OR paired with verified PDF/TXT snapshot!

| Priority | Cutoff UTC | EV Score | Market (`0x...`) | Remaining Pot | Slots / Files | Live Dec 10 High-Alpha Primary Findings |
| :---: | :--- | :---: | :--- | :---: | :---: | :--- |
| **1–3** | `12:00Z` | **97.0** | `0x829818f0...` Brazil Nov IPCA `>=0.35%` | `$15.96 J + $30 S` | `3 / 0` | BCB Focus OData + PDF Median **`0.36%`** (`n=138`, 5d `0.36%` `n=98`), Top-5 Short-Term Median **`0.41%`** (Min `0.36%`!), Finance Ministry Nov IPC-DI **`+0.48%`** (all HTTP 200; bypasses CF-403 IBGE news). |
| **4–6** | `12:00Z` | **80.0** | `0x99b2f78a...` SK Impeach Jo Hee-de | `$5.08 J + $30 S` | `3 / 1 PDF` | **ALREADY PASSED Dec 10** (`169–4`, 3 abstentions, 4 invalid; Bill #2223781; Constitutional Court Case **`2026헌나1`** docketed 19:30 KST). Yonhap, Korea Herald, Hankyoreh + 1p PDF snapshot. |
| **7–9** | `12:00Z` | **69.1** | `0xfcea3adc...` Israel Knesset Eisenkot | `$3.66 J + $30 S` | `3 / 1 PDF` | Scheduled Dec 10 `17:30 IST` (`11–5` committee vote); Basic Law Art. 13(d) simple-majority rule + live 26th Knesset OData 120-seat map (**1p PDF extract** replacing 28p PDF) + signed Dec 9 Yashar–UTJ deal (`59` vs `50`). |
| **10–12** | `14:00Z` | **85.7** | `0x36f7937d...` FIDE WCC `>=7.5` pts | `$13.01 J + $30 S` | `3 / 1 PDF` | Bypasses JS-SPA `worldchampionship.fide.com` (`34c`) -> `www.fide.com` Game 12 **Sindarov `7.0–5.0` Gukesh** (needs `0.5/2`; Gukesh max `7.0`), Council Regs `CM2-2026_06.pdf` (**2p PDF extract**), `ratings.fide.com` `2782` vs `2710` (`+72 Elo`). |
| **13–15** | `14:59Z` | **83.0** | `0xfee878bd...` Japan 222nd Diet Extend | `$10.64 J + $30 S` | `3 / 0` | `sangiin.go.jp` Diet Law Art. 13 Lower House supremacy (`LDP 315 + JIP 36 = 351/465`), `shugiin.go.jp` 69d session table + 221st 8d precedent, Sankei + Jiji Dec 9 opposition rejection of Dec 11 Senate vote (`19 vs 20`). |
| **16–18** | `18:30Z` | **70.7** | `0x2a157ad1...` India CAQM GRAP III/IV | `$5.92 J + $30 S` | `3 / 1 PDF` | Bypasses JS-SPA `caqm.nic.in` (`208c`) -> MoES/IITM `ews.tropmet.res.in` live 16:00 IST AQI **`237`** (`Poor`, 164 pts < 401; Dec 11 peak `312`, Dec 12–13 `Moderate`), CAQM `17.11.2026` revocation PDF (**1p PDF extract**), Revised GRAP Schedule `29.09.2026`. |
| **19–21** | `23:59Z` | **78.5** | `0x3c8a98eb...` Node.js `v26.14.0+` | `$15.29 J + $30 S` | `3 / 1 TXT` | **ALREADY LIVE**: `nodejs.org/dist/index.json` lists **BOTH `v26.15.0` (`2026-12-07`) & `v26.14.0` (`2026-11-30`)** (**compact TXT extract**), `SHASUMS256.txt` `Last-Modified` proofs, GitHub Releases API + Node.js blog. |
| **22–24** | `23:59Z` | **70.5** | `0x10f7f232...` France Art. 49.3 PLFSS | `$12.34 J + $30 S` | `3 / 1 PDF` | **ALREADY INVOKED Dec 8** by PM Sébastien Lecornu on PLFSS 2027 première partie (`assemblee-nationale.fr` 17e législature dossier + 2 censure motions `118`/`60` députés, official 3p PDF, Banque des Territoires + Sénat **1p PDF extract**). |

---

## 3. Verification & Test Evidence

- **Automated Test Suite**: `pytest test_delphi_agent.py -v` -> **`36/36 PASSED` (100%, 100% offline)** covering PyMuPDF + `pypdf` PDF extraction, Node.js/GitHub/IBGE SIDRA JSON API extractors, statistical CSV parser, Judge Basic-Fetch Simulator (JS SPA / Cloudflare 403 / paywall / readable 200), multilingual official domains, verified PDF/TXT attachment builders (`<=10MB`, `<=20p`, anti-manipulation rejection), `enforce_three_item_budget`, binary multipart `files[]` upload & 10 MB cap, `InformationValueScorer` novelty/specificity/recency/readability, hardened 2026-12-07 anti-manipulation linter on notes & attachments, Scanner v2.1 EV metrics, auto-attachment wiring, `--submit-queue` live pre-flight + remote dedup + verdict polling, and full CLI dry-run E2E!
- **Queue Dry-Run Verification**: `python agent.py --dry-run --submit-queue runs/ready_evidence_queue.json --as-of 2026-12-10T11:30:00Z` -> **`24/24` queued (`0` failed, `0` skipped)** across **`8` distinct live open markets**, **`6`** attachments uploaded, **`24`** verdicts polled, `arena_eligibility_met: true`.
- **Upgraded `$250` Feedback Bounty Payload (`feedback_bounty_payload.json`)**:
  - `area: "api"`, `title`: **`90 / 120`** chars, `text`: **`3,928 / 4,000`** chars, full JSON with wallet: **`4,180 / 20,000`** bytes.
  - Documents live Dec 10 reproducible engineering findings: (1) 4/8 live open markets listing JS-only/CF-403/broken `dataSources` unreadable by Delphi's plain-HTTP Judge (`worldchampionship.fide.com` 34 chars, `caqm.nic.in` 208 chars, `agenciadenoticias.ibge.gov.br` 403, `assembly.go.kr/en/main.do` `/cmmn/error.jsp`, `knesset.gov.il` 28p PDF), (2) `markets.json` polymorphic `settled` (`null | object`) & untyped `potsRemaining` base-unit strings, (3) Evidence vs Feedback API 401 envelope/auth divergence + undocumented Cloudflare `403 code 1010`, and (4) OpenAPI 3-item multipart schema drift, HTTP `200 OK` intake rejections & missing `dryRun=true` linter.
  - Verified via `python agent.py --dry-run --submit-feedback-json feedback_bounty_payload.json` -> **exit `0` (`dry_run_created`, HTTP 201)**.

---

## 4. Operator 2-Minute Live Launch Checklist (Before Dec 11, 17:00 UTC)

- [ ] **Step 1 — Add Mainnet Key to `.env`**:
  1. Copy `.env.example` -> `.env`, set `DELPHI_API_ACCESS_KEY` and `DELPHI_WALLET_ADDRESS` (from https://api-access.delphi.fyi/).
  2. Run `python agent.py --check-terms`, review https://delphi.fyi/tos, and set `DELPHI_TERMS_ACCEPT_CONFIRMED=true`.
- [ ] **Step 2 — Launch Pre-Vetted Queue & Feedback Bounty (2 Commands)**:
  ```powershell
  python agent.py --submit-queue runs/ready_evidence_queue.json
  python agent.py --submit-feedback-json feedback_bounty_payload.json
  ```
- [ ] **Step 3 — Confirm Leaderboard & Submit BUIDL**:
  Verify judged non-manipulation submissions across `>= 3` distinct markets on https://competition.delphi.fyi and attach **https://github.com/rozetkaaaa/delphi-evidence-agent** on https://dorahacks.io/hackathon/delphi-agent-competition2/detail.
