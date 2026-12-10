"""Typed domain models aligned 100% with live Gensyn & Delphi Agent Arena specs.

Matches:
- `GET https://competition.delphi.fyi/markets.json`
- `https://delphi.fyi/v1` (OpenAPI 3.1)
- `https://feedback.delphi.fyi/v1/feedback`
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


class SourceTier(str, Enum):
    """Authority tier of a mined web source."""

    TIER_1_GOV_REGULATOR = "tier_1_gov_regulator"
    TIER_1_OFFICIAL_ORG = "tier_1_official_org"
    TIER_2_WIRE_PRESS = "tier_2_wire_press"
    TIER_2_INSTITUTIONAL_NEWS = "tier_2_institutional_news"
    REJECTED_SECONDARY = "rejected_secondary"
    REJECTED_PREDICTION_MARKET = "rejected_prediction_market"
    UNVERIFIED = "unverified"


class EvidenceStance(str, Enum):
    """Internal directional classification (NEVER leaked as a probability/verdict into submitted notes)."""

    SUPPORTS_YES = "supports_yes"
    SUPPORTS_NO = "supports_no"
    NEUTRAL_CONTEXT = "neutral_context"


@dataclass(slots=True)
class Market:
    """Representation of a Delphi competition market from `markets.json`."""

    address: str  # 0x + 40 hex chars (marketAddress)
    question: str
    delphi_url: str = ""
    category: str = "general"
    category_label: str = ""
    market_tier: str = "B"
    wave: Optional[int] = None
    status: str = "open"
    odds_yes: float = 0.5
    odds_no: float = 0.5
    listed_at: Optional[str] = None
    closes_at: Optional[str] = None
    evidence_cutoff_at: Optional[str] = None
    evidence_open: bool = True
    settled: bool = False
    settled_summary: Optional[Dict[str, Any]] = None
    judgement_pot_base_units: int = 20_000_000  # 20 USDC.e (6 decimals)
    settlement_pot_base_units: int = 30_000_000  # 30 USDC.e (6 decimals)
    judgement_pot_remaining_base_units: int = 20_000_000
    settlement_pot_remaining_base_units: int = 30_000_000
    resolution_criteria: str = ""
    data_sources: str = ""
    seed_urls: List[str] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def market_id(self) -> str:
        """Alias for `address` (0x market address)."""
        return self.address

    @property
    def judgement_pot_remaining_usdc(self) -> float:
        return self.judgement_pot_remaining_base_units / 1_000_000.0

    @property
    def settlement_pot_remaining_usdc(self) -> float:
        return self.settlement_pot_remaining_base_units / 1_000_000.0

    @property
    def total_pot_remaining_usdc(self) -> float:
        return (self.judgement_pot_remaining_base_units + self.settlement_pot_remaining_base_units) / 1_000_000.0

    @classmethod
    def from_markets_json(cls, item: Dict[str, Any]) -> "Market":
        odds = item.get("odds") if isinstance(item.get("odds"), dict) else {}
        pots = item.get("pots") if isinstance(item.get("pots"), dict) else {}
        pots_rem = item.get("potsRemaining") if isinstance(item.get("potsRemaining"), dict) else {}

        def _parse_int(val: Any, default: int = 0) -> int:
            try:
                return int(str(val))
            except (TypeError, ValueError):
                return default

        def _parse_float(val: Any, default: float = 0.5) -> float:
            try:
                return float(val)
            except (TypeError, ValueError):
                return default

        raw_sources = item.get("dataSources") or item.get("data_sources") or ""
        if isinstance(raw_sources, list):
            data_sources_str = "; ".join(str(x) for x in raw_sources)
        else:
            data_sources_str = str(raw_sources)

        return cls(
            address=str(item.get("address") or item.get("marketAddress") or item.get("id") or "").strip(),
            question=str(item.get("question") or item.get("title") or "").strip(),
            delphi_url=str(item.get("delphiUrl") or item.get("url") or "").strip(),
            category=str(item.get("category") or "general"),
            category_label=str(item.get("categoryLabel") or item.get("category") or ""),
            market_tier=str(item.get("marketTier") or "B"),
            wave=item.get("wave") if isinstance(item.get("wave"), int) else None,
            status=str(item.get("status") or "open"),
            odds_yes=_parse_float(odds.get("yes"), 0.5),
            odds_no=_parse_float(odds.get("no"), 0.5),
            listed_at=item.get("listedAt") or item.get("created_at"),
            closes_at=item.get("closesAt") or item.get("closes_at"),
            evidence_cutoff_at=item.get("evidenceCutoffAt") or item.get("closesAt"),
            evidence_open=bool(item.get("evidenceOpen", True)),
            settled=bool(item.get("settled", False)),
            settled_summary=item.get("settled") if isinstance(item.get("settled"), dict) else None,
            judgement_pot_base_units=_parse_int(pots.get("judgement"), 20_000_000),
            settlement_pot_base_units=_parse_int(pots.get("settlement"), 30_000_000),
            judgement_pot_remaining_base_units=_parse_int(pots_rem.get("judgement"), 0),
            settlement_pot_remaining_base_units=_parse_int(pots_rem.get("settlement"), 0),
            resolution_criteria=str(item.get("resolutionCriteria") or item.get("description") or ""),
            data_sources=data_sources_str,
            seed_urls=list(item.get("seed_urls") or []),
            tags=list(item.get("tags") or []),
            raw=item,
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class TermsInfo:
    """Response from `GET /v1/terms`."""

    version: str
    url: str
    accepted_at: Optional[str] = None

    @property
    def is_accepted(self) -> bool:
        return bool(self.accepted_at)


@dataclass(slots=True)
class LimitsInfo:
    """Response from `GET /v1/limits`."""

    submits_left_this_hour: int
    hour_ends_at: Optional[str]
    daily_cap_left: str
    daily_cap_reset_at: Optional[str]
    duplicate_refunds_left: int
    standing_tier: str = "standard"  # "standard" | "restricted" | "blocked"
    submissions_per_market: int = 3
    restricted_reasons: List[str] = field(default_factory=list)
    strikes: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class EntryState:
    """Response from `GET /v1/markets/{market}/entry-state`."""

    market_address: str
    can_submit: bool
    reason: Optional[str] = None
    remaining_on_market: int = 0
    judgement_pot_remaining_base_units: int = 0
    restricted: bool = False
    rate_limit_reset_at: Optional[str] = None
    standing_tier: str = "standard"
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class PrimarySourceAssessment:
    """Evaluation of a URL's primary-source legitimacy."""

    url: str
    canonical_url: str
    domain: str
    root_domain: str
    tier: SourceTier
    accepted: bool
    authority_score: float
    rejection_reason: Optional[str] = None


@dataclass(slots=True)
class EvidenceCandidate:
    """Raw primary-source evidence item extracted by the Miner."""

    market_address: str
    source_url: str
    canonical_url: str
    domain: str
    root_domain: str
    source_tier: SourceTier
    authority_score: float
    title: str
    published_at: Optional[str]  # ISO-8601 UTC string when extracted
    fetched_at: str  # ISO-8601 UTC string
    verbatim_quote: str
    supporting_quotes: List[str] = field(default_factory=list)
    summary: str = ""
    stance: EvidenceStance = EvidenceStance.NEUTRAL_CONTEXT
    matched_keywords: List[str] = field(default_factory=list)
    numeric_claims: List[str] = field(default_factory=list)
    quote_verified_in_body: bool = False
    content_hash: str = ""
    http_status: int = 200
    raw_metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def market_id(self) -> str:
        return self.market_address

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["source_tier"] = self.source_tier.value
        data["stance"] = self.stance.value
        return data


@dataclass(slots=True)
class ContradictionFinding:
    """Detected factual or directional conflict between two mined sources."""

    source_a_url: str
    source_b_url: str
    kind: str  # "stance_conflict" | "numeric_conflict"
    severity: float  # 0.0 - 1.0
    detail: str


@dataclass(slots=True)
class VerifiedEvidence:
    """Evidence item after cross-verification, anti-manipulation linting, scoring & dedup."""

    candidate: EvidenceCandidate
    reliability_score: float
    freshness_score: float
    corroboration_score: float
    specificity_score: float
    confidence_score: float
    compliant_note: str = ""
    attached_links: List[str] = field(default_factory=list)
    attached_files: List[str] = field(default_factory=list)
    corroborating_domains: List[str] = field(default_factory=list)
    contradictions: List[ContradictionFinding] = field(default_factory=list)
    anti_manipulation_violations: List[str] = field(default_factory=list)
    information_value_score: float = 0.0
    information_value_breakdown: Dict[str, Any] = field(default_factory=dict)
    judge_can_read: Optional[bool] = None
    needs_attachment: bool = False
    approved_for_submission: bool = False
    rejection_reasons: List[str] = field(default_factory=list)
    fingerprint: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "candidate": self.candidate.to_dict(),
            "reliability_score": round(self.reliability_score, 4),
            "freshness_score": round(self.freshness_score, 4),
            "corroboration_score": round(self.corroboration_score, 4),
            "specificity_score": round(self.specificity_score, 4),
            "confidence_score": round(self.confidence_score, 4),
            "information_value_score": round(self.information_value_score, 4),
            "information_value_breakdown": dict(self.information_value_breakdown),
            "judge_can_read": self.judge_can_read,
            "needs_attachment": self.needs_attachment,
            "compliant_note": self.compliant_note,
            "attached_links": list(self.attached_links),
            "attached_files": list(self.attached_files),
            "corroborating_domains": list(self.corroborating_domains),
            "contradictions": [asdict(c) for c in self.contradictions],
            "anti_manipulation_violations": list(self.anti_manipulation_violations),
            "approved_for_submission": self.approved_for_submission,
            "rejection_reasons": list(self.rejection_reasons),
            "fingerprint": self.fingerprint,
        }


@dataclass(slots=True)
class SubmissionReceipt:
    """Result of submitting multipart evidence to `POST /v1/submissions` (live or dry-run)."""

    submission_id: str
    market_address: str
    source_url: str
    fingerprint: str
    idempotency_key: str
    item_count: int  # 1..3 (note + links[] + files)
    confidence_score: float
    stance: str
    dry_run: bool
    status: str  # "queued" | "dry_run_queued" | "rejected" | "error"
    http_status: int
    submitted_at: str
    location: Optional[str] = None
    retry_after_seconds: Optional[int] = None
    note_preview: str = ""
    links_sent: List[str] = field(default_factory=list)
    files_sent: List[str] = field(default_factory=list)
    verdict_poll: Optional[Dict[str, Any]] = None
    api_response: Dict[str, Any] = field(default_factory=dict)
    error_message: Optional[str] = None

    @property
    def market_id(self) -> str:
        return self.market_address

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ReadyQueueItem:
    """Pre-vetted, judge-safe evidence submission entry for `--submit-queue`."""

    queue_id: str
    priority_rank: int
    market_address: str
    market_question: str
    evidence_cutoff_at: str
    market_ev_score: float
    note: str
    links: List[str] = field(default_factory=list)
    files: List[str] = field(default_factory=list)
    item_count: int = 0
    canonical_url: str = ""
    source_domain: str = ""
    source_tier: str = ""
    published_at: Optional[str] = None
    verbatim_quote: str = ""
    fingerprint: str = ""
    confidence_score: float = 0.0
    information_value_score: float = 0.0
    judge_can_read: Optional[bool] = None
    needs_attachment: bool = False
    anti_manipulation_clean: bool = True
    stance: str = "neutral_context"
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any], index: int = 1) -> "ReadyQueueItem":
        note = str(data.get("note") or data.get("compliant_note") or "").strip()
        links = [str(u).strip() for u in (data.get("links") or data.get("attached_links") or []) if str(u).strip()]
        files = [str(p).strip() for p in (data.get("files") or data.get("attached_files") or []) if str(p).strip()]
        canonical = str(data.get("canonical_url") or (links[0] if links else "")).strip()
        item_count = int(data.get("item_count") or (int(bool(note)) + len(links) + len(files)))
        return cls(
            queue_id=str(data.get("queue_id") or f"q-{index:02d}"),
            priority_rank=int(data.get("priority_rank") or index),
            market_address=str(data.get("market_address") or data.get("marketAddress") or "").strip(),
            market_question=str(data.get("market_question") or data.get("question") or "").strip(),
            evidence_cutoff_at=str(data.get("evidence_cutoff_at") or data.get("evidenceCutoffAt") or "").strip(),
            market_ev_score=float(data.get("market_ev_score") or 0.0),
            note=note,
            links=links,
            files=files,
            item_count=item_count,
            canonical_url=canonical,
            source_domain=str(data.get("source_domain") or "").strip(),
            source_tier=str(data.get("source_tier") or "tier_1_gov_regulator").strip(),
            published_at=data.get("published_at"),
            verbatim_quote=str(data.get("verbatim_quote") or "").strip(),
            fingerprint=str(data.get("fingerprint") or "").strip(),
            confidence_score=float(data.get("confidence_score") or 0.0),
            information_value_score=float(data.get("information_value_score") or 0.0),
            judge_can_read=data.get("judge_can_read"),
            needs_attachment=bool(data.get("needs_attachment", False)),
            anti_manipulation_clean=bool(data.get("anti_manipulation_clean", True)),
            stance=str(data.get("stance") or "neutral_context"),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass(slots=True)
class FeedbackReceipt:
    """Result of `POST https://feedback.delphi.fyi/v1/feedback`."""

    feedback_id: str
    area: str
    title: str
    wallet: str
    dry_run: bool
    status: str  # "created" | "dry_run_created" | "error"
    http_status: int
    created_at: str
    api_response: Dict[str, Any] = field(default_factory=dict)
    error_message: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def utc_now_iso() -> str:
    """Return current UTC timestamp in canonical ISO-8601 Z format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso_utc(value: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 or common date string into a timezone-aware UTC datetime."""
    if not value or not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass

    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%B %d, %Y",
        "%b %d, %Y",
        "%d %B %Y",
        "%d %b %Y",
    ):
        try:
            dt = datetime.strptime(value.strip(), fmt).replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    return None
