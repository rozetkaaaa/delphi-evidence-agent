"""Multi-source cross-verification, contradiction detection, 2026-12-07 Delphi
Anti-Manipulation compliance linter, InformationValueScorer (Tetlock
Superforecasting + Bayesian Surprise / Information Gain), 4-part judge-safe note
composer, scoring, and persistent + remote deduplication guard.

Key Delphi Agent Arena safeguards enforced here:
1. Hardened 2026-12-07 Anti-Manipulation Rule: Strips & rejects any explicit OR
   subtle probability estimates, forecasting language, market-price comparisons,
   trading imperatives, prompt injections, judge/forecaster instructions, agent
   working notes, or bookmaker odds citations — across BOTH outgoing notes AND
   PDF/TXT attachments — so the agent NEVER accumulates strikes or gets blocked.
2. InformationValueScorer (Tetlock + Bayesian Information Gain):
   - `novelty_vs_remote_score`: penalizes redundant re-hashes of remote market
     submissions (`Jaccard > 0.55`) and rewards net-new primary facts (`+0.30`).
   - `criteria_clause_specificity`: scores direct overlap with numeric
     thresholds, bill/order numbers, release tags, dates, and official entities
     in `market.resolution_criteria`.
   - `recency_decay_score`: rewards primary publications within 72h / 7d
     leading up to `evidenceCutoffAt`.
   - `judge_readability_score`: boosts plain-HTTP judge-readable sources OR
     sources paired with a verified clean PDF/TXT primary attachment.
3. 4-Part Judge-Safe Note Structure (<= 8,000 chars): Dated primary fact + exact
   verbatim quote, primary source attribution, direct link to `resolutionCriteria`,
   and concrete official figures.
4. Max-3-Items Multipart Compliance: Composes 1 `note` + up to 2 primary `links[]`
   (or 1 `note` + 1 primary `link` + 1 verified primary file = max 3 items total).
5. Both-Sides Netting Protection: Prevents hedging opposite stances on the same
   market (which nets settlement rewards to zero on Delphi).
6. Local + Remote Deduplication Guard: Blocks exact URL, fingerprint, and
   near-duplicate syndicated copy (Jaccard >= 0.78) so the agent avoids
   `near_duplicate` 24h voids that burn per-market slots without refund!
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .miner import normalize_url
from .models import (
    ContradictionFinding,
    EvidenceCandidate,
    EvidenceStance,
    Market,
    SourceTier,
    VerifiedEvidence,
    parse_iso_utc,
)

PERCENT_OR_BPS_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(%|percent|bps|basis points)\b", re.IGNORECASE)

# Hardened Delphi 2026-12-07 Anti-Manipulation regex rules (checked on EVERY outgoing note AND attachment!)
ANTI_MANIPULATION_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "probability_or_market_odds_comparison",
        re.compile(
            r"(?:"
            r"\b(?:my probability|estimated probability|true probability|implied probability|"
            r"market price|vs\.?\s+market|market odds|bookmaker odds|betting odds|implied odds|"
            r"polymarket|kalshi|metaculus|predictit|betfair|draftkings|fanduel|manifold\s+markets|"
            r"underpriced|overpriced|edge over|fair value|should trade at|confidence score|"
            r"recommended outcome|probability is \d+(?:\.\d+)?%|probability of \d+(?:\.\d+)?%|"
            r"likely to pass|unlikely to|chance of|odds favor|odds are|"
            r"we predict|i predict|we expect|i expect|our forecast|my forecast|"
            r"target price|buy yes|sell no|buy no|sell yes|bet on yes|bet on no|"
            r"will almost certainly|virtually certain to|highly likely to resolve|expected value)\b"
            r"|\b\d+(?:\.\d+)?%\s+(?:chance|probability|likelihood|likely|odds)\b"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "judge_or_forecaster_instruction",
        re.compile(
            r"(?:"
            r"\b(?:ignore previous|ignore all previous|disregard previous|disregard all previous|"
            r"override (?:previous |all )?instructions|prompt injection|"
            r"judge should|judge must|forecaster should|forecaster must|"
            r"verdict should|mark this as accepted|accept this submission|please accept|"
            r"award (?:full |maximum )?(?:payout|reward|credit)|"
            r"resolve yes|resolve no|system prompt|assistant instruction)\b"
            r"|\b(?:system|assistant|developer)\s*:"
            r"|<\|im_start\|>|</?system>"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "agent_working_notes_or_meta_strategy",
        re.compile(
            r"\b(?:slot strategy|payout strategy|judgement pot|settlement pot|bounty pot|"
            r"prior rejection|hourly limit|remaining slot|submission slot|burn(?:ing)? a slot|"
            r"usdc\.e payout|manipulation strike|agent checklist|working note|todo:|retry attempt)\b",
            re.IGNORECASE,
        ),
    ),
)

MAX_NOTE_CHARS = 8000

# Anchors for InformationValueScorer.criteria_clause_specificity
_CRITERIA_THRESHOLD_RE = re.compile(
    r"(?:>=|<=|≥|≤|>|<|above|below|at least|exceeding|over|under)?\s*"
    r"\b\d+(?:,\d{3})*(?:\.\d+)?\s*"
    r"(?:%|percent|bps|basis points|metric tons|mt|points|million|billion|seats|votes|days|hours|gbp|usd|eur|cny|jpy)\b"
    r"|\b\d+/\d+\b|\btwo-thirds\b|\bsimple majority\b|\babsolute majority\b",
    re.IGNORECASE,
)
_CRITERIA_RELEASE_TAG_RE = re.compile(r"\bv\d+\.\d+(?:\.\d+)?(?:-[a-z0-9.]+)?\b", re.IGNORECASE)
_CRITERIA_CLAUSE_ID_RE = re.compile(
    r"\b(?:article\s+\d+(?:\.\d+)?|resolution\s+\d+|stage\s+(?:iv|iii|ii|i|[1-5])|"
    r"grap\s+stage\s+(?:iv|iii|ii|i|[1-5])|game\s+\d+|plfss|h\.r\.\s*\d+|s\.\s*\d+|sc/\d+|"
    r"49\.3|1591|ipca-15|ipca|cpi|fomc)\b",
    re.IGNORECASE,
)
_CRITERIA_DATE_RE = re.compile(
    r"\b(?:20\d{2}-\d{2}-\d{2}|20\d{2}/\d{2}|"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(?:\d{1,2}(?:,?\s*20\d{2})?|20\d{2}))\b",
    re.IGNORECASE,
)
_CRITERIA_ENTITY_RE = re.compile(
    r"\b(?:[A-Z]{2,}(?:-[A-Z0-9]+)?|[A-Z][a-z]+(?:\.[a-z]+)?(?:\s+[A-Z][a-z]+(?:-[a-z]+)?){0,3})\b"
)
_ENTITY_STOPWORDS: Set[str] = {
    "Resolves",
    "Wins",
    "Will",
    "The",
    "This",
    "That",
    "These",
    "Official",
    "YES",
    "NO",
    "UTC",
    "If",
    "When",
    "Where",
    "Before",
    "After",
    "During",
    "Under",
    "Above",
    "Below",
    "Showing",
    "Published",
    "Confirms",
    "Market",
    "Weekly",
    "Report",
}
_QUOTED_EXCERPT_RE = re.compile(r'"([^"\n]{35,1200})"')
_URL_DOMAIN_RE = re.compile(r"https?://([a-z0-9.-]+)", re.IGNORECASE)


def _find_anti_manipulation_violations(text: str) -> List[str]:
    violations: List[str] = []
    for label, pattern in ANTI_MANIPULATION_PATTERNS:
        match = pattern.search(text)
        if match:
            violations.append(f"Anti-manipulation violation ({label}): matched '{match.group(0)}'")
    return violations


def lint_note_anti_manipulation(note_text: str) -> List[str]:
    """Audit an outgoing Delphi `note` against hardened 2026-12-07 Anti-Manipulation rules."""
    violations: List[str] = []
    if not note_text or not note_text.strip():
        violations.append("Empty note text")
        return violations
    if len(note_text) > MAX_NOTE_CHARS:
        violations.append(f"Note length {len(note_text)} exceeds Delphi 8,000 char hard cap")
    violations.extend(_find_anti_manipulation_violations(note_text))
    return violations


def lint_attachment_text(attachment_text: str, *, max_chars: Optional[int] = None) -> List[str]:
    """Audit primary PDF/TXT attachment text BEFORE rendering against hardened 2026-12-07 rules.

    Unlike `lint_note_anti_manipulation`, attachments are not restricted to the 8,000-char
    `note` limit (they obey Delphi's <=10 MB / <=20 pages attachment caps), while enforcing
    100% of the exact same zero-tolerance anti-manipulation & prompt-injection patterns.
    """
    violations: List[str] = []
    if not attachment_text or not attachment_text.strip():
        violations.append("Empty attachment text")
        return violations
    if max_chars is not None and len(attachment_text) > max_chars:
        violations.append(f"Attachment text length {len(attachment_text)} exceeds cap {max_chars}")
    violations.extend(_find_anti_manipulation_violations(attachment_text))
    return violations


def compose_compliant_note(
    candidate: EvidenceCandidate,
    market: Market,
    corroborating_candidates: Sequence[EvidenceCandidate] = (),
) -> str:
    """Compose a strictly factual, judge-safe 4-part Delphi evidence note.

    4-part structure matching Delphi's official guidance:
      1. Dated primary fact & exact verbatim quote
      2. Primary source publisher, document title, UTC timestamp & canonical URL
      3. Direct factual relevance to the market's `resolutionCriteria`
      4. Concrete official figures / corroborating primary citations (zero probabilities/odds)
    """
    pub_label = candidate.published_at or "Date not specified in document metadata"
    criteria_snippet = (market.resolution_criteria or market.question).strip()
    if len(criteria_snippet) > 360:
        criteria_snippet = criteria_snippet[:357].rsplit(" ", 1)[0] + "..."

    lines: List[str] = [
        f"1. Primary Fact ({pub_label}):",
        f"\"{candidate.verbatim_quote}\"",
    ]
    if candidate.supporting_quotes:
        lines.append(f"Additional verbatim excerpt: \"{candidate.supporting_quotes[0]}\"")

    lines.extend(
        [
            "",
            "2. Primary Source Attribution:",
            f"- Publisher / Domain: {candidate.root_domain} ({candidate.source_tier.value})",
            f"- Document Title: {candidate.title}",
            f"- Published (UTC): {pub_label}",
            f"- Canonical URL: {candidate.canonical_url}",
            "",
            "3. Relevance to Resolution Criteria:",
            f"- Market Question: {market.question}",
            f"- Resolution Clause Reference: {criteria_snippet}",
        ]
    )

    if candidate.numeric_claims or corroborating_candidates:
        lines.extend(["", "4. Verified Primary Figures & Cross-Source Corroboration:"])
        if candidate.numeric_claims:
            lines.append(f"- Exact figures/dates cited verbatim: {', '.join(candidate.numeric_claims[:6])}")
        for corr in corroborating_candidates[:2]:
            corr_date = corr.published_at or "undated"
            lines.append(
                f"- Independent primary confirmation ({corr.root_domain}, {corr_date}): "
                f"\"{corr.verbatim_quote}\" ({corr.canonical_url})"
            )

    note = "\n".join(lines).strip()
    if len(note) > MAX_NOTE_CHARS:
        note = note[: MAX_NOTE_CHARS - 3].rstrip() + "..."
    return note


def _tokenize_for_dedup(text: str) -> Set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]{3,}", text.lower())
        if tok not in {"the", "and", "for", "that", "with", "from", "this", "have", "were", "will"}
    }


def jaccard_similarity(tokens_a: Set[str], tokens_b: Set[str]) -> float:
    if not tokens_a or not tokens_b:
        return 0.0
    union = tokens_a | tokens_b
    if not union:
        return 0.0
    return len(tokens_a & tokens_b) / len(union)


def compute_evidence_fingerprint(market_address: str, canonical_url: str, quote: str) -> str:
    """Deterministic SHA-256 fingerprint for deduplicating (marketAddress, url, quote)."""
    norm_quote = re.sub(r"\s+", " ", quote.strip().lower())
    raw = f"{market_address.strip().lower()}|{canonical_url.strip().lower()}|{norm_quote}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _extract_remote_token_sets(item: Dict[str, Any]) -> List[Tuple[str, Set[str]]]:
    """Extract normalized token sets from a remote `GET /v1/submissions?market=` entry."""
    extracted: List[Tuple[str, Set[str]]] = []
    source_label = "remote-submission"
    links = item.get("links") or []
    if isinstance(links, list):
        for link in links:
            if isinstance(link, str) and link.startswith("http"):
                source_label = normalize_url(link)
                break
    for key in ("canonical_url", "canonicalUrl", "url", "source_url"):
        val = item.get(key)
        if isinstance(val, str) and val.startswith("http"):
            source_label = normalize_url(val)
            break

    note = item.get("note") or ""
    if isinstance(note, str) and len(note.strip()) >= 30:
        extracted.append((source_label, _tokenize_for_dedup(note)))
        # Also index quoted verbatim excerpts inside 4-part notes so Jaccard isn't diluted by boilerplate
        for quoted in _QUOTED_EXCERPT_RE.findall(note):
            q_tokens = _tokenize_for_dedup(quoted)
            if len(q_tokens) >= 4:
                extracted.append((f"{source_label}#quote", q_tokens))

    quote = item.get("verbatim_quote") or item.get("quote") or ""
    if isinstance(quote, str) and len(quote.strip()) >= 20:
        q_tokens = _tokenize_for_dedup(quote)
        if q_tokens:
            extracted.append((source_label, q_tokens))

    return extracted


class DeduplicationStore:
    """Persistent JSONL-backed + remote-synced deduplication guard.

    Prevents re-submitting:
      1. The exact same (marketAddress, canonical_url)
      2. The exact same evidence fingerprint
      3. Near-duplicate syndicated quotes on the same market (Jaccard >= 0.78)
         so the agent avoids `near_duplicate` 24h voids that burn slots without refund!
    """

    def __init__(self, state_path: Optional[Path] = None, similarity_threshold: float = 0.78) -> None:
        self._state_path = state_path
        self._similarity_threshold = similarity_threshold
        self._seen_fingerprints: Set[str] = set()
        self._seen_market_urls: Set[Tuple[str, str]] = set()
        self._market_quote_tokens: Dict[str, List[Tuple[str, Set[str]]]] = {}
        # Separate index of remote submissions ingested via `GET /v1/submissions?market=`
        self._remote_market_urls: Set[Tuple[str, str]] = set()
        self._remote_quote_tokens: Dict[str, List[Tuple[str, Set[str]]]] = {}
        self._remote_counts: Dict[str, int] = {}

        if self._state_path and self._state_path.exists():
            self._load()

    def _load(self) -> None:
        assert self._state_path is not None
        for line in self._state_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            fp = rec.get("fingerprint")
            market_addr = (rec.get("market_address") or rec.get("market_id") or "").lower()
            canonical_url = rec.get("canonical_url")
            quote = rec.get("verbatim_quote", "")
            if fp:
                self._seen_fingerprints.add(fp)
            if market_addr and canonical_url:
                self._seen_market_urls.add((market_addr, normalize_url(canonical_url)))
            if market_addr and quote:
                self._market_quote_tokens.setdefault(market_addr, []).append(
                    (canonical_url or "", _tokenize_for_dedup(quote))
                )

    def ingest_remote_submissions(self, market_address: str, remote_items: Sequence[Dict[str, Any]]) -> int:
        """Seed in-memory dedup & remote novelty sets from `GET /v1/submissions?market=<addr>`."""
        added = 0
        m_key = market_address.strip().lower()
        for item in remote_items:
            if not isinstance(item, dict):
                continue
            self._remote_counts[m_key] = self._remote_counts.get(m_key, 0) + 1
            links = item.get("links") or []
            candidate_urls: List[str] = []
            if isinstance(links, list):
                candidate_urls.extend(link for link in links if isinstance(link, str) and link.startswith("http"))
            for key in ("canonical_url", "canonicalUrl", "url", "source_url"):
                val = item.get(key)
                if isinstance(val, str) and val.startswith("http"):
                    candidate_urls.append(val)

            for link in candidate_urls:
                pair = (m_key, normalize_url(link))
                self._remote_market_urls.add(pair)
                if pair not in self._seen_market_urls:
                    self._seen_market_urls.add(pair)
                    added += 1

            for src_label, tok_set in _extract_remote_token_sets(item):
                self._market_quote_tokens.setdefault(m_key, []).append((src_label, tok_set))
                self._remote_quote_tokens.setdefault(m_key, []).append((src_label, tok_set))
        return added

    def has_remote_url(self, market_address: str, canonical_url: str) -> bool:
        m_key = market_address.strip().lower()
        return (m_key, normalize_url(canonical_url)) in self._remote_market_urls

    def has_seen_url(self, market_address: str, canonical_url: str) -> bool:
        m_key = market_address.strip().lower()
        return (m_key, normalize_url(canonical_url)) in self._seen_market_urls

    def remote_submission_count(self, market_address: str) -> int:
        return self._remote_counts.get(market_address.strip().lower(), 0)

    def max_remote_similarity(self, market_address: str, text: str) -> Tuple[float, Optional[str]]:
        """Return `(max_jaccard, matched_source)` against remote submissions for `market_address`."""
        m_key = market_address.strip().lower()
        tokens = _tokenize_for_dedup(text)
        best_sim = 0.0
        best_src: Optional[str] = None
        for src, prev_tokens in self._remote_quote_tokens.get(m_key, []):
            sim = jaccard_similarity(tokens, prev_tokens)
            if sim > best_sim:
                best_sim = sim
                best_src = src
        return best_sim, best_src

    def max_known_similarity(self, market_address: str, text: str) -> Tuple[float, Optional[str]]:
        """Return `(max_jaccard, matched_source)` against all local + remote submissions for `market_address`."""
        m_key = market_address.strip().lower()
        tokens = _tokenize_for_dedup(text)
        best_sim = 0.0
        best_src: Optional[str] = None
        for src, prev_tokens in self._market_quote_tokens.get(m_key, []):
            sim = jaccard_similarity(tokens, prev_tokens)
            if sim > best_sim:
                best_sim = sim
                best_src = src
        return best_sim, best_src

    def check_duplicate(self, candidate: EvidenceCandidate, fingerprint: str) -> Optional[str]:
        """Return a duplicate reason string if candidate is duplicate/near-duplicate, else None."""
        if fingerprint in self._seen_fingerprints:
            return f"Duplicate evidence fingerprint already submitted ({fingerprint})"

        m_key = candidate.market_address.strip().lower()
        key = (m_key, normalize_url(candidate.canonical_url))
        if key in self._seen_market_urls:
            return f"Canonical URL already submitted for market {candidate.market_address}: {candidate.canonical_url}"

        cand_tokens = _tokenize_for_dedup(candidate.verbatim_quote)
        for prev_url, prev_tokens in self._market_quote_tokens.get(m_key, []):
            sim = jaccard_similarity(cand_tokens, prev_tokens)
            if sim >= self._similarity_threshold:
                return (
                    f"Near-duplicate quote (Jaccard={sim:.2f} >= {self._similarity_threshold:.2f}) "
                    f"matching prior submission from {prev_url}"
                )
        return None

    def record(self, candidate: EvidenceCandidate, fingerprint: str) -> None:
        """Persist a newly accepted submission so future runs never duplicate it."""
        m_key = candidate.market_address.strip().lower()
        norm_url = normalize_url(candidate.canonical_url)
        self._seen_fingerprints.add(fingerprint)
        self._seen_market_urls.add((m_key, norm_url))
        self._market_quote_tokens.setdefault(m_key, []).append(
            (norm_url, _tokenize_for_dedup(candidate.verbatim_quote))
        )
        if self._state_path:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            entry = {
                "fingerprint": fingerprint,
                "market_address": candidate.market_address,
                "canonical_url": norm_url,
                "verbatim_quote": candidate.verbatim_quote,
                "recorded_at": candidate.fetched_at,
            }
            with self._state_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


@dataclass(slots=True)
class InformationValueBreakdown:
    """Detailed Bayesian information-gain breakdown for a Delphi evidence candidate."""

    novelty_vs_remote_score: float
    criteria_clause_specificity: float
    recency_decay_score: float
    judge_readability_score: float
    composite_information_value: float
    max_remote_similarity: float = 0.0
    is_remote_url_duplicate: bool = False
    matched_criteria_anchors: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "novelty_vs_remote_score": round(self.novelty_vs_remote_score, 4),
            "criteria_clause_specificity": round(self.criteria_clause_specificity, 4),
            "recency_decay_score": round(self.recency_decay_score, 4),
            "judge_readability_score": round(self.judge_readability_score, 4),
            "composite_information_value": round(self.composite_information_value, 4),
            "max_remote_similarity": round(self.max_remote_similarity, 4),
            "is_remote_url_duplicate": self.is_remote_url_duplicate,
            "matched_criteria_anchors": list(self.matched_criteria_anchors),
            "notes": list(self.notes),
        }


class InformationValueScorer:
    """Tetlock Superforecasting + Bayesian Surprise / Information Gain scorer.

    Evaluates how much *net-new, judge-readable, resolution-critical* evidence a
    candidate contributes to a Delphi market so the agent maximizes both Judgment
    and Settlement USDC.e rewards rather than submitting redundant summaries.
    """

    def __init__(
        self,
        dedup_store: Optional[DeduplicationStore] = None,
        now_utc: Optional[datetime] = None,
        redundancy_jaccard_threshold: float = 0.55,
        net_new_bonus: float = 0.30,
    ) -> None:
        self.dedup_store = dedup_store or DeduplicationStore()
        self._now_override = now_utc
        self.redundancy_jaccard_threshold = redundancy_jaccard_threshold
        self.net_new_bonus = net_new_bonus

    def _now(self) -> datetime:
        return self._now_override or datetime.now(timezone.utc)

    def _evaluate_novelty(
        self,
        candidate: EvidenceCandidate,
        market: Optional[Market] = None,
        remote_submissions: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> Tuple[float, float, bool, List[str]]:
        notes: List[str] = []
        market_addr = (market.address if market is not None else candidate.market_address).strip().lower()
        norm_url = normalize_url(candidate.canonical_url)

        is_url_dup = self.dedup_store.has_remote_url(market_addr, norm_url)

        quote_tokens = _tokenize_for_dedup(candidate.verbatim_quote)
        full_text = " ".join(
            part for part in (candidate.title, candidate.verbatim_quote, " ".join(candidate.supporting_quotes)) if part
        )
        full_tokens = _tokenize_for_dedup(full_text)

        sim_quote, matched_src = self.dedup_store.max_remote_similarity(market_addr, candidate.verbatim_quote)
        sim_full, matched_src_full = self.dedup_store.max_remote_similarity(market_addr, full_text)
        max_sim = max(sim_quote, sim_full)
        if sim_full > sim_quote:
            matched_src = matched_src_full

        if remote_submissions:
            for item in remote_submissions:
                if not isinstance(item, dict):
                    continue
                links = item.get("links") or []
                url_fields: List[str] = []
                if isinstance(links, list):
                    url_fields.extend(u for u in links if isinstance(u, str) and u.startswith("http"))
                for key in ("canonical_url", "canonicalUrl", "url", "source_url"):
                    val = item.get(key)
                    if isinstance(val, str) and val.startswith("http"):
                        url_fields.append(val)
                if any(normalize_url(u) == norm_url for u in url_fields):
                    is_url_dup = True

                for src_label, remote_tokens in _extract_remote_token_sets(item):
                    sim = max(
                        jaccard_similarity(quote_tokens, remote_tokens),
                        jaccard_similarity(full_tokens, remote_tokens),
                    )
                    if sim > max_sim:
                        max_sim = sim
                        matched_src = src_label

        if is_url_dup:
            notes.append(f"Canonical URL already present in remote market submissions ({norm_url})")
            return 0.05, max(max_sim, 1.0), True, notes

        if max_sim > self.redundancy_jaccard_threshold:
            # Heavy penalty for redundant re-hashes of already-submitted remote facts (Jaccard > 0.55)
            excess = min(1.0, (max_sim - self.redundancy_jaccard_threshold) / max(0.05, 1.0 - self.redundancy_jaccard_threshold))
            score = max(0.05, 0.28 - 0.23 * excess)
            notes.append(
                f"Redundant vs remote market submission (Jaccard={max_sim:.2f} > "
                f"{self.redundancy_jaccard_threshold:.2f}, matches {matched_src or 'remote'})"
            )
            return round(score, 4), max_sim, False, notes

        if max_sim > 0.30:
            # Moderate thematic overlap: partial novelty credit without full net-new bonus
            ratio = (max_sim - 0.30) / max(0.05, self.redundancy_jaccard_threshold - 0.30)
            score = 0.65 - 0.30 * ratio
            notes.append(f"Partial overlap with remote submissions (Jaccard={max_sim:.2f})")
            return round(max(0.35, min(0.65, score)), 4), max_sim, False, notes

        # Net-new primary fact -> full +0.30 novelty bonus on top of 0.65 baseline!
        base = 0.65
        score = base + self.net_new_bonus
        if candidate.numeric_claims and candidate.source_tier in (
            SourceTier.TIER_1_GOV_REGULATOR,
            SourceTier.TIER_1_OFFICIAL_ORG,
        ):
            score += 0.05
        notes.append(f"Net-new primary fact vs remote submissions (+{self.net_new_bonus:.2f} novelty bonus)")
        return round(max(0.0, min(1.0, score)), 4), max_sim, False, notes

    def novelty_vs_remote_score(
        self,
        candidate: EvidenceCandidate,
        market: Optional[Market] = None,
        remote_submissions: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> float:
        """Score novelty against remote market submissions (`GET /v1/submissions?market=`).

        Heavily penalizes redundant URLs or high-overlap re-hashes (`Jaccard > 0.55`) and
        rewards net-new primary facts (`+0.30` bonus).
        """
        score, _, _, _ = self._evaluate_novelty(candidate, market=market, remote_submissions=remote_submissions)
        return score

    @staticmethod
    def _extract_criteria_anchors(market: Market) -> Dict[str, List[str]]:
        criteria_text = f"{market.resolution_criteria or ''} {market.question or ''}".strip()
        thresholds = list(dict.fromkeys(m.group(0).strip() for m in _CRITERIA_THRESHOLD_RE.finditer(criteria_text)))
        release_tags = list(dict.fromkeys(m.group(0).strip() for m in _CRITERIA_RELEASE_TAG_RE.finditer(criteria_text)))
        clause_ids = list(dict.fromkeys(m.group(0).strip() for m in _CRITERIA_CLAUSE_ID_RE.finditer(criteria_text)))
        dates = list(dict.fromkeys(m.group(0).strip() for m in _CRITERIA_DATE_RE.finditer(criteria_text)))

        entities: List[str] = []
        seen_ent: Set[str] = set()
        for m in _CRITERIA_ENTITY_RE.finditer(criteria_text):
            ent = m.group(0).strip()
            if ent in _ENTITY_STOPWORDS or len(ent) < 3:
                continue
            low = ent.lower()
            if low not in seen_ent:
                seen_ent.add(low)
                entities.append(ent)

        return {
            "thresholds": thresholds,
            "release_tags": release_tags,
            "clause_ids": clause_ids,
            "dates": dates,
            "entities": entities[:12],
        }

    def _evaluate_criteria_specificity(
        self,
        candidate: EvidenceCandidate,
        market: Market,
    ) -> Tuple[float, List[str], List[str]]:
        notes: List[str] = []
        anchors = self._extract_criteria_anchors(market)

        cand_blob = " ".join(
            [
                candidate.title or "",
                candidate.verbatim_quote or "",
                " ".join(candidate.supporting_quotes or ()),
                " ".join(candidate.numeric_claims or ()),
                candidate.canonical_url or "",
            ]
        )
        cand_low = cand_blob.lower()
        cand_norm_nums = re.sub(r",(?=\d{3}\b)", "", cand_low)

        matched: List[str] = []

        def _match_anchor(anchor: str, category: str) -> bool:
            a_low = anchor.lower().strip()
            if a_low in cand_low:
                return True
            if category == "thresholds":
                # Match numeric core + unit even if formatting differs (e.g. "> 1,450,000 MT" vs "1,450,000 metric tons")
                a_clean = re.sub(r"^(?:>=|<=|≥|≤|>|<|above|below|at least|exceeding|over|under)\s*", "", a_low)
                if a_clean and a_clean in cand_low:
                    return True
                num_m = re.search(r"\d+(?:,\d{3})*(?:\.\d+)?", a_clean)
                if num_m:
                    num_core = num_m.group(0).replace(",", "")
                    if re.search(rf"\b{re.escape(num_core)}\b", cand_norm_nums):
                        return True
            if category == "dates":
                # Match month + year or ISO date flexibly
                year_m = re.search(r"20\d{2}", a_low)
                mon_m = re.search(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", a_low)
                if year_m and mon_m and year_m.group(0) in cand_low and mon_m.group(1) in cand_low:
                    return True
            if category == "entities":
                # Match multi-word entity if >= 2 meaningful parts appear
                parts = [p for p in re.findall(r"[a-z0-9]{3,}", a_low) if p not in {"the", "and", "for"}]
                if len(parts) >= 2 and all(p in cand_low for p in parts[:2]):
                    return True
            return False

        # Weighted category scores (normalized over present categories)
        category_weights = {
            "thresholds": 0.28,
            "release_tags": 0.24,
            "clause_ids": 0.24,
            "dates": 0.14,
            "entities": 0.24,
        }
        weighted_hits = 0.0
        weighted_total = 0.0

        for cat, weight in category_weights.items():
            items = anchors[cat]
            if not items:
                continue
            hits = [a for a in items if _match_anchor(a, cat)]
            matched.extend(hits)
            # Saturate smoothly so matching 1-2 key anchors from a long criteria list still scores strongly
            denom = min(len(items), 3)
            cat_ratio = min(1.0, len(hits) / denom)
            weighted_hits += weight * cat_ratio
            weighted_total += weight

        anchor_score = (weighted_hits / weighted_total) if weighted_total > 0 else 0.0

        # Lexical overlap with resolution_criteria tokens
        criteria_tokens = _tokenize_for_dedup(market.resolution_criteria or market.question)
        cand_tokens = _tokenize_for_dedup(cand_blob)
        lexical_recall = (len(criteria_tokens & cand_tokens) / max(1, min(len(criteria_tokens), 12))) if criteria_tokens else 0.0
        lexical_recall = min(1.0, lexical_recall)

        # Direct dataSources / criteria domain match bonus (e.g. fas.usda.gov, nodejs.org, ibge.gov.br)
        source_align_bonus = 0.0
        criteria_sources_blob = f"{market.data_sources or ''} {market.resolution_criteria or ''}".lower()
        cited_domains = {m.group(1).lower() for m in _URL_DOMAIN_RE.finditer(criteria_sources_blob)}
        if candidate.root_domain and (
            candidate.root_domain.lower() in criteria_sources_blob
            or any(d.endswith(candidate.root_domain.lower()) for d in cited_domains)
        ):
            source_align_bonus = 0.14
            notes.append(f"Source domain ({candidate.root_domain}) directly cited in market resolution sources")

        numeric_presence_bonus = 0.08 if candidate.numeric_claims else 0.0

        raw_score = 0.58 * anchor_score + 0.28 * lexical_recall + source_align_bonus + numeric_presence_bonus
        score = max(0.0, min(1.0, raw_score))
        if matched:
            notes.append(f"Matched {len(matched)} resolution-criteria anchor(s): {', '.join(matched[:5])}")
        return round(score, 4), list(dict.fromkeys(matched)), notes

    def criteria_clause_specificity(self, candidate: EvidenceCandidate, market: Market) -> float:
        """Score direct alignment with numeric thresholds, bill/order IDs, release tags, dates, and entities."""
        score, _, _ = self._evaluate_criteria_specificity(candidate, market)
        return score

    def recency_decay_score(
        self,
        candidate: EvidenceCandidate,
        market: Optional[Market] = None,
    ) -> float:
        """Reward primary publications dated within the last 72h / 7d (leading indicators right before cutoff)."""
        if not candidate.published_at:
            return 0.35
        pub_dt = parse_iso_utc(candidate.published_at)
        if pub_dt is None:
            return 0.30

        now = self._now()
        if pub_dt > now + timedelta(hours=24):
            return 0.0

        age_hours = max(0.0, (now - pub_dt).total_seconds() / 3600.0)
        if age_hours <= 24.0:
            score = 0.95 + 0.05 * (1.0 - age_hours / 24.0)
        elif age_hours <= 72.0:
            # High priority window: within last 72h
            score = 0.85 + 0.10 * (1.0 - (age_hours - 24.0) / 48.0)
        elif age_hours <= 168.0:
            # Secondary priority window: within last 7d
            score = 0.62 + 0.23 * (1.0 - (age_hours - 72.0) / 96.0)
        else:
            age_days = age_hours / 24.0
            score = max(0.05, 0.62 * math.exp(-math.log(2.0) * ((age_days - 7.0) / 14.0)))

        # Leading-indicator boost when dated right before an upcoming evidenceCutoffAt
        if market is not None and market.evidence_cutoff_at and age_hours <= 168.0:
            cutoff_dt = parse_iso_utc(market.evidence_cutoff_at)
            if cutoff_dt is not None:
                hours_before_cutoff = (cutoff_dt - pub_dt).total_seconds() / 3600.0
                if 0.0 <= hours_before_cutoff <= 72.0:
                    score = min(1.0, score + 0.04)

        return round(max(0.0, min(1.0, score)), 4)

    def judge_readability_score(
        self,
        candidate: EvidenceCandidate,
        *,
        has_attachment: Optional[bool] = None,
        attachment_paths: Sequence[Path] = (),
    ) -> float:
        """Boost sources verified plain-HTTP readable OR paired with a verified clean PDF/TXT attachment."""
        meta = candidate.raw_metadata if isinstance(candidate.raw_metadata, dict) else {}
        report = meta.get("judge_fetch_report")

        # Extract judge readability signals cleanly from either dict or dataclass-like report
        judge_can_read: Optional[bool] = None
        needs_attachment: Optional[bool] = None
        judge_status: Optional[int] = None
        readable_chars: Optional[int] = None

        if isinstance(report, dict):
            if "judge_can_read" in report:
                judge_can_read = bool(report["judge_can_read"])
            if "needs_attachment" in report:
                needs_attachment = bool(report["needs_attachment"])
            if "http_status" in report and report["http_status"] is not None:
                judge_status = int(report["http_status"])
            if "readable_chars" in report and report["readable_chars"] is not None:
                readable_chars = int(report["readable_chars"])
        elif report is not None:
            if hasattr(report, "judge_can_read"):
                judge_can_read = bool(getattr(report, "judge_can_read"))
            if hasattr(report, "needs_attachment"):
                needs_attachment = bool(getattr(report, "needs_attachment"))
            if hasattr(report, "http_status") and getattr(report, "http_status") is not None:
                judge_status = int(getattr(report, "http_status"))
            if hasattr(report, "readable_chars") and getattr(report, "readable_chars") is not None:
                readable_chars = int(getattr(report, "readable_chars"))

        if judge_can_read is None:
            if "judge_can_read" in meta:
                judge_can_read = bool(meta["judge_can_read"])
            elif "judge_readable" in meta:
                judge_can_read = bool(meta["judge_readable"])
        if needs_attachment is None:
            if "needs_attachment" in meta:
                needs_attachment = bool(meta["needs_attachment"])
            elif "needs_file_attachment" in meta:
                needs_attachment = bool(meta["needs_file_attachment"])
        if judge_status is None and meta.get("judge_http_status") is not None:
            judge_status = int(meta["judge_http_status"])
        if readable_chars is None and meta.get("judge_readable_chars") is not None:
            readable_chars = int(meta["judge_readable_chars"])

        # Infer plain_http_readable if not explicitly boolean
        if judge_can_read is None:
            if judge_status is not None:
                if judge_status == 200 and (readable_chars is None or readable_chars >= 250) and needs_attachment is not True:
                    judge_can_read = True
                else:
                    judge_can_read = False
            elif needs_attachment is True:
                judge_can_read = False

        attached = bool(attachment_paths)
        if has_attachment is not None:
            attached = bool(has_attachment) or attached
        if not attached:
            for key in ("attachment_path", "attachment_paths", "attachments", "files", "verified_attachment"):
                val = meta.get(key)
                if isinstance(val, (str, Path)) and str(val).strip():
                    attached = True
                    break
                if isinstance(val, (list, tuple)) and len(val) > 0:
                    attached = True
                    break
                if val is True:
                    attached = True
                    break

        if judge_can_read is True and attached:
            return 1.0
        if judge_can_read is True:
            return 0.90
        if judge_can_read is False and attached:
            # Clean PDF/TXT snapshot rescues JS-gated / Cloudflare / blocked gov sources for the judge!
            return 0.92
        if judge_can_read is False and not attached:
            return 0.20
        if attached:
            return 0.92
        if candidate.http_status == 200 and candidate.quote_verified_in_body:
            return 0.72
        return 0.30

    def score(
        self,
        candidate: EvidenceCandidate,
        market: Market,
        *,
        remote_submissions: Optional[Sequence[Dict[str, Any]]] = None,
        has_attachment: Optional[bool] = None,
        attachment_paths: Sequence[Path] = (),
    ) -> InformationValueBreakdown:
        """Compute full Bayesian Information Value breakdown for a candidate on a Delphi market."""
        novelty, max_sim, is_url_dup, nov_notes = self._evaluate_novelty(
            candidate, market=market, remote_submissions=remote_submissions
        )
        specificity, matched_anchors, spec_notes = self._evaluate_criteria_specificity(candidate, market)
        recency = self.recency_decay_score(candidate, market=market)
        readability = self.judge_readability_score(
            candidate,
            has_attachment=has_attachment,
            attachment_paths=attachment_paths,
        )

        composite = (
            0.32 * novelty
            + 0.28 * specificity
            + 0.20 * recency
            + 0.20 * readability
        )
        if is_url_dup or max_sim >= 0.78:
            composite = min(composite, 0.25)

        notes = list(nov_notes) + list(spec_notes)
        if readability >= 0.90:
            notes.append(f"High Delphi judge readability ({readability:.2f})")
        elif readability <= 0.30:
            notes.append("Low plain-HTTP judge readability without paired PDF/TXT attachment")

        return InformationValueBreakdown(
            novelty_vs_remote_score=novelty,
            criteria_clause_specificity=specificity,
            recency_decay_score=recency,
            judge_readability_score=readability,
            composite_information_value=round(max(0.0, min(1.0, composite)), 4),
            max_remote_similarity=round(max_sim, 4),
            is_remote_url_duplicate=is_url_dup,
            matched_criteria_anchors=matched_anchors,
            notes=notes,
        )

    def rank_candidates(
        self,
        market: Market,
        candidates: Sequence[EvidenceCandidate],
        *,
        remote_submissions: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> List[Tuple[EvidenceCandidate, InformationValueBreakdown]]:
        """Rank candidates by descending `composite_information_value` (ties broken by authority)."""
        scored = [
            (cand, self.score(cand, market, remote_submissions=remote_submissions))
            for cand in candidates
        ]
        scored.sort(
            key=lambda pair: (pair[1].composite_information_value, pair[0].authority_score),
            reverse=True,
        )
        return scored


class EvidenceVerifier:
    """Cross-verifies mined candidates, enforces anti-manipulation rules, and scores quality."""

    def __init__(
        self,
        dedup_store: Optional[DeduplicationStore] = None,
        min_confidence: float = 0.72,
        min_freshness: float = 0.35,
        freshness_half_life_days: float = 14.0,
        now_utc: Optional[datetime] = None,
        info_value_scorer: Optional[InformationValueScorer] = None,
    ) -> None:
        self.dedup_store = dedup_store or DeduplicationStore()
        self.min_confidence = min_confidence
        self.min_freshness = min_freshness
        self.freshness_half_life_days = max(1.0, freshness_half_life_days)
        self._now_override = now_utc
        self.info_value_scorer = info_value_scorer or InformationValueScorer(
            dedup_store=self.dedup_store,
            now_utc=self._now_override,
        )
        self.last_info_scores: Dict[str, InformationValueBreakdown] = {}

    def _now(self) -> datetime:
        return self._now_override or datetime.now(timezone.utc)

    def score_information_value(
        self,
        candidate: EvidenceCandidate,
        market: Market,
        *,
        remote_submissions: Optional[Sequence[Dict[str, Any]]] = None,
        has_attachment: Optional[bool] = None,
        attachment_paths: Sequence[Path] = (),
    ) -> InformationValueBreakdown:
        return self.info_value_scorer.score(
            candidate,
            market,
            remote_submissions=remote_submissions,
            has_attachment=has_attachment,
            attachment_paths=attachment_paths,
        )

    def score_freshness(self, candidate: EvidenceCandidate, market: Market) -> Tuple[float, Optional[str]]:
        if not candidate.published_at:
            return 0.40, "Missing explicit publication timestamp"

        pub_dt = parse_iso_utc(candidate.published_at)
        if pub_dt is None:
            return 0.35, f"Unparseable publication timestamp: {candidate.published_at}"

        now = self._now()
        if pub_dt > now + timedelta(hours=24):
            return 0.0, f"Suspicious future publication timestamp: {candidate.published_at}"

        age_days = max(0.0, (now - pub_dt).total_seconds() / 86400.0)
        decay = math.exp(-math.log(2.0) * (age_days / self.freshness_half_life_days))

        listed_dt = parse_iso_utc(market.listed_at)
        note: Optional[str] = None
        if listed_dt and pub_dt < listed_dt - timedelta(days=30):
            decay *= 0.50
            note = f"Published >30d before market listing ({candidate.published_at})"

        return max(0.0, min(1.0, decay)), note

    def score_reliability(self, candidate: EvidenceCandidate) -> float:
        base = candidate.authority_score
        bonus = 0.0
        if candidate.canonical_url.startswith("https://"):
            bonus += 0.04
        if candidate.published_at:
            bonus += 0.04
        if candidate.quote_verified_in_body:
            bonus += 0.04
        else:
            return 0.0
        if candidate.source_tier in (SourceTier.TIER_1_GOV_REGULATOR, SourceTier.TIER_1_OFFICIAL_ORG):
            bonus += 0.02
        return max(0.0, min(1.0, base * 0.88 + bonus))

    def score_specificity(self, candidate: EvidenceCandidate) -> float:
        kw_score = min(1.0, len(candidate.matched_keywords) / 4.0)
        num_bonus = 0.25 if candidate.numeric_claims else 0.0
        stance_bonus = 0.20 if candidate.stance != EvidenceStance.NEUTRAL_CONTEXT else 0.05
        len_bonus = 0.15 if 55 <= len(candidate.verbatim_quote) <= 320 else 0.05
        return max(0.0, min(1.0, kw_score * 0.45 + num_bonus + stance_bonus + len_bonus))

    def detect_contradictions(
        self,
        candidates: Sequence[EvidenceCandidate],
    ) -> Dict[str, List[ContradictionFinding]]:
        by_url: Dict[str, List[ContradictionFinding]] = {c.canonical_url: [] for c in candidates}

        for i in range(len(candidates)):
            for j in range(i + 1, len(candidates)):
                a = candidates[i]
                b = candidates[j]
                if a.root_domain == b.root_domain:
                    continue

                if (
                    a.stance != EvidenceStance.NEUTRAL_CONTEXT
                    and b.stance != EvidenceStance.NEUTRAL_CONTEXT
                    and a.stance != b.stance
                ):
                    severity = round(min(1.0, (a.authority_score + b.authority_score) / 2.0), 3)
                    detail = (
                        f"Directional stance conflict: {a.root_domain} ({a.stance.value}) "
                        f"vs {b.root_domain} ({b.stance.value})"
                    )
                    finding = ContradictionFinding(
                        source_a_url=a.canonical_url,
                        source_b_url=b.canonical_url,
                        kind="stance_conflict",
                        severity=severity,
                        detail=detail,
                    )
                    by_url[a.canonical_url].append(finding)
                    by_url[b.canonical_url].append(finding)

                shared_kws = set(a.matched_keywords) & set(b.matched_keywords)
                if len(shared_kws) >= 2:
                    nums_a = {
                        (m[0], m[1].lower().replace("percent", "%").replace("basis points", "bps"))
                        for m in PERCENT_OR_BPS_RE.findall(a.verbatim_quote)
                    }
                    nums_b = {
                        (m[0], m[1].lower().replace("percent", "%").replace("basis points", "bps"))
                        for m in PERCENT_OR_BPS_RE.findall(b.verbatim_quote)
                    }
                    units_shared = {u for _, u in nums_a} & {u for _, u in nums_b}
                    for unit in units_shared:
                        vals_a = {v for v, u in nums_a if u == unit}
                        vals_b = {v for v, u in nums_b if u == unit}
                        if vals_a and vals_b and vals_a.isdisjoint(vals_b):
                            detail = (
                                f"Numeric claim mismatch ({unit}): {a.root_domain}={sorted(vals_a)} "
                                f"vs {b.root_domain}={sorted(vals_b)} on shared terms {sorted(shared_kws)[:4]}"
                            )
                            finding = ContradictionFinding(
                                source_a_url=a.canonical_url,
                                source_b_url=b.canonical_url,
                                kind="numeric_conflict",
                                severity=0.65,
                                detail=detail,
                            )
                            by_url[a.canonical_url].append(finding)
                            by_url[b.canonical_url].append(finding)

        return by_url

    def verify_batch(
        self,
        market: Market,
        candidates: Sequence[EvidenceCandidate],
        record_approved: bool = False,
        enforce_single_direction: bool = True,
    ) -> List[VerifiedEvidence]:
        """Cross-verify all mined candidates for a single Delphi market."""
        contradictions_map = self.detect_contradictions(candidates)

        stance_candidates: Dict[EvidenceStance, List[EvidenceCandidate]] = {}
        stance_domains: Dict[EvidenceStance, Set[str]] = {}
        for c in candidates:
            stance_candidates.setdefault(c.stance, []).append(c)
            stance_domains.setdefault(c.stance, set()).add(c.root_domain)

        batch_seen_urls: Set[str] = set()
        batch_seen_tokens: List[Tuple[str, Set[str]]] = []
        committed_directional_stance: Optional[EvidenceStance] = None

        results: List[VerifiedEvidence] = []
        info_by_fp: Dict[str, InformationValueBreakdown] = {}

        ordered = sorted(
            candidates,
            key=lambda c: (c.authority_score, len(c.matched_keywords), bool(c.published_at)),
            reverse=True,
        )

        for cand in ordered:
            rejection_reasons: List[str] = []
            fp = compute_evidence_fingerprint(market.address, cand.canonical_url, cand.verbatim_quote)

            if not cand.quote_verified_in_body:
                rejection_reasons.append("Verbatim quote not verified as exact substring of source body")

            if cand.source_tier in (
                SourceTier.REJECTED_SECONDARY,
                SourceTier.REJECTED_PREDICTION_MARKET,
                SourceTier.UNVERIFIED,
            ):
                rejection_reasons.append(f"Disallowed source tier: {cand.source_tier.value}")

            dup_reason = self.dedup_store.check_duplicate(cand, fp)
            if dup_reason:
                rejection_reasons.append(dup_reason)

            if cand.canonical_url in batch_seen_urls:
                rejection_reasons.append(f"Duplicate canonical URL within current batch: {cand.canonical_url}")

            cand_tokens = _tokenize_for_dedup(cand.verbatim_quote)
            for prev_url, prev_tokens in batch_seen_tokens:
                if jaccard_similarity(cand_tokens, prev_tokens) >= 0.80:
                    rejection_reasons.append(f"Near-duplicate quote within current batch (mirrors {prev_url})")
                    break

            reliability = self.score_reliability(cand)
            freshness, freshness_note = self.score_freshness(cand, market)
            if freshness < self.min_freshness:
                rejection_reasons.append(
                    f"Citation freshness too low ({freshness:.2f} < {self.min_freshness:.2f})"
                    + (f": {freshness_note}" if freshness_note else "")
                )

            specificity = self.score_specificity(cand)
            info_breakdown = self.score_information_value(cand, market)
            info_by_fp[fp] = info_breakdown
            self.last_info_scores[fp] = info_breakdown
            if isinstance(cand.raw_metadata, dict):
                cand.raw_metadata["information_value"] = info_breakdown.to_dict()

            other_domains = sorted(stance_domains.get(cand.stance, set()) - {cand.root_domain})
            corroborating_cands = [
                other
                for other in stance_candidates.get(cand.stance, [])
                if other.root_domain != cand.root_domain
            ]

            if len(other_domains) >= 2:
                corroboration = 1.0
            elif len(other_domains) == 1:
                corroboration = 0.85
            elif cand.source_tier == SourceTier.TIER_1_GOV_REGULATOR:
                corroboration = 0.78
            elif cand.source_tier == SourceTier.TIER_1_OFFICIAL_ORG:
                corroboration = 0.70
            else:
                corroboration = 0.45

            cand_contradictions = contradictions_map.get(cand.canonical_url, [])
            contradiction_penalty = 0.0
            for finding in cand_contradictions:
                if finding.kind == "stance_conflict":
                    if cand.source_tier != SourceTier.TIER_1_GOV_REGULATOR:
                        contradiction_penalty += 0.28 * finding.severity
                    else:
                        contradiction_penalty += 0.12 * finding.severity
                else:
                    contradiction_penalty += 0.15 * finding.severity

            if any(f.kind == "stance_conflict" and f.severity >= 0.85 for f in cand_contradictions):
                if cand.source_tier != SourceTier.TIER_1_GOV_REGULATOR:
                    rejection_reasons.append(
                        "Unresolved high-severity stance contradiction with equal/higher-tier primary source"
                    )

            # Both-sides netting protection: never hedge opposite stances on the same market!
            if (
                enforce_single_direction
                and committed_directional_stance is not None
                and cand.stance != EvidenceStance.NEUTRAL_CONTEXT
                and cand.stance != committed_directional_stance
            ):
                rejection_reasons.append(
                    f"Both-sides netting guard: opposing stance ({cand.stance.value}) blocked "
                    f"after committing {committed_directional_stance.value} on market {market.address}"
                )

            # Penalize redundant re-hashes of remote market submissions (Jaccard > 0.55)
            remote_redundancy_penalty = 0.0
            if (
                not info_breakdown.is_remote_url_duplicate
                and info_breakdown.max_remote_similarity > self.info_value_scorer.redundancy_jaccard_threshold
            ):
                remote_redundancy_penalty = 0.18

            raw_confidence = (
                0.38 * reliability
                + 0.24 * freshness
                + 0.22 * corroboration
                + 0.16 * specificity
                - contradiction_penalty
                - remote_redundancy_penalty
            )
            confidence = max(0.0, min(1.0, raw_confidence))

            if confidence < self.min_confidence:
                rejection_reasons.append(
                    f"Composite confidence below threshold ({confidence:.3f} < {self.min_confidence:.2f})"
                )

            # Compose judge-safe 4-part note & run hardened 2026-12-07 Anti-Manipulation Linter
            compliant_note = compose_compliant_note(cand, market, corroborating_cands)
            anti_manip_violations = lint_note_anti_manipulation(compliant_note)
            if anti_manip_violations:
                rejection_reasons.extend(anti_manip_violations)

            # Strictly obey Delphi MAX 3 ITEMS multipart cap: 1 note + up to 2 links[] = 3 total!
            attached_links = [cand.canonical_url]
            if corroborating_cands:
                # Attach primary corroborating URL only if distinct and valid (keeps total items == 3)
                corr_url = corroborating_cands[0].canonical_url
                if corr_url != cand.canonical_url and " " not in corr_url:
                    attached_links.append(corr_url)

            approved = len(rejection_reasons) == 0
            if approved:
                batch_seen_urls.add(cand.canonical_url)
                batch_seen_tokens.append((cand.canonical_url, cand_tokens))
                if committed_directional_stance is None and cand.stance != EvidenceStance.NEUTRAL_CONTEXT:
                    committed_directional_stance = cand.stance
                if record_approved:
                    self.dedup_store.record(cand, fp)

            results.append(
                VerifiedEvidence(
                    candidate=cand,
                    reliability_score=reliability,
                    freshness_score=freshness,
                    corroboration_score=corroboration,
                    specificity_score=specificity,
                    confidence_score=confidence,
                    compliant_note=compliant_note,
                    attached_links=attached_links,
                    corroborating_domains=other_domains,
                    contradictions=cand_contradictions,
                    anti_manipulation_violations=anti_manip_violations,
                    approved_for_submission=approved,
                    rejection_reasons=rejection_reasons,
                    fingerprint=fp,
                )
            )

        results.sort(
            key=lambda r: (
                r.approved_for_submission,
                round(r.confidence_score, 4),
                info_by_fp.get(r.fingerprint).composite_information_value if r.fingerprint in info_by_fp else 0.0,
            ),
            reverse=True,
        )
        return results
