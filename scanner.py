"""Live Read-Only Market Scanner & EV Ranking Engine for Delphi Agent Arena.

Queries the public unauthenticated `https://competition.delphi.fyi/markets.json` feed
(using a compliant custom `User-Agent` to avoid Cloudflare 403 code 1010) and performs
ZERO authenticated or write requests:
- Filters all `evidenceOpen == true`, `settled == false`, `status == "open"` markets
- Excludes restricted markets, expired/imminent cutoffs, empty judgement pots,
  extreme-odds low-EV markets, ambiguous/discretionary resolution criteria, and markets
  lacking verifiable primary-source resolution endpoints
- Scores remaining markets by Expected Value (EV v2.1):
    * `pot_density_score` (judgement + settlement remaining vs pot cap) [26%]
    * `imminent_cutoff_priority` (<4h urgent vs >6h separation)         [26%]
    * `primary_verifiability_score` (official tier + criteria clarity)  [20%]
    * `odds_entropy_score` (`H(odds.yes)` information-gain potential)   [18%]
    * `judge_fetchability_bonus` (open plain-HTTP JSON/PDF/gov vs JS)   [10% + bonus]
- Outputs the TOP N (default 5) highest-EV target markets + full vetted shortlist and
  excluded-market audit trail to JSON (`--out`) or stdout.
"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse

from .miner import assess_primary_source, extract_urls_from_text
from .models import Market, SourceTier, parse_iso_utc

DEFAULT_COMPETITION_DEADLINE_UTC = "2026-12-11T17:00:00Z"

# Community-edited wikis / esports brackets: acceptable as auxiliary context,
# NOT as sole primary-source basis for top-EV government/statistical targets.
COMMUNITY_WIKI_DOMAINS = {
    "liquipedia.net",
    "mediawiki.org",
}

# Known open plain-HTTP machine-readable / direct data endpoints that Delphi's
# no-browser, no-search judge can fetch cleanly in 1 HTTP call without JS or paywalls.
OPEN_JSON_PDF_PATH_TOKENS: Tuple[str, ...] = (
    ".json",
    ".pdf",
    ".csv",
    ".xml",
    ".txt",
    "/dist/index.json",
    "/releases",
    "/api/",
    "/v1/",
    "/v2/",
    "/v3/",
)

OPEN_PLAIN_HTTP_HOST_ALLOWLIST: Set[str] = {
    "api.github.com",
    "raw.githubusercontent.com",
    "github.com",
    "nodejs.org",
    "ibge.gov.br",
    "www.ibge.gov.br",
    "agenciadenoticias.ibge.gov.br",
    "servicodados.ibge.gov.br",
    "ons.gov.uk",
    "www.ons.gov.uk",
    "fas.usda.gov",
    "apps.fas.usda.gov",
    "www.fas.usda.gov",
    "usda.gov",
    "bls.gov",
    "www.bls.gov",
    "bea.gov",
    "eia.gov",
    "noaa.gov",
    "swpc.noaa.gov",
    "sec.gov",
    "federalreserve.gov",
    "treasury.gov",
    "federalregister.gov",
    "parlament.gv.at",
    "www.parlament.gv.at",
    "shugiin.go.jp",
    "www.shugiin.go.jp",
    "assemblee-nationale.fr",
    "www.assemblee-nationale.fr",
    "legifrance.gouv.fr",
    "www.legifrance.gouv.fr",
    "caqm.nic.in",
    "pib.gov.in",
    "assembly.go.kr",
    "www.assembly.go.kr",
    "worldchampionship.fide.com",
    "fide.com",
    "www.fide.com",
    "bundestag.de",
    "riigikogu.ee",
    "calgary.ca",
    "ietf.org",
    "w3.org",
    "python.org",
    "arxiv.org",
    "reuters.com",
    "apnews.com",
}

OPEN_GOV_FETCHABLE_SUFFIXES: Tuple[str, ...] = (
    ".gov",
    ".gov.uk",
    ".gov.br",
    ".gov.in",
    ".gov.au",
    ".gov.ca",
    ".gov.sg",
    ".go.jp",
    ".go.kr",
    ".gouv.fr",
    ".gv.at",
    ".nic.in",
    ".europa.eu",
    ".int",
)

# Domains known to require JS rendering, Cloudflare challenges, or hard paywalls
# that commonly cause Delphi's plain-HTTP judge to return `unverifiable` unless
# backed by a verified PDF/TXT primary attachment.
JS_OR_PAYWALL_RISK_DOMAINS: Set[str] = {
    "haaretz.com",
    "wsj.com",
    "ft.com",
    "bloomberg.com",
    "nytimes.com",
    "washingtonpost.com",
    "economist.com",
    "lemonde.fr",
    "japantimes.co.jp",
    "ceicdata.com",
    "main.knesset.gov.il",
    "knesset.gov.il",
    "x.com",
    "twitter.com",
    "reddit.com",
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "medium.com",
    "substack.com",
}

AMBIGUOUS_CRITERIA_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsole\s+discretion\b", re.IGNORECASE),
    re.compile(r"\bsubjective\s+judgment\b", re.IGNORECASE),
    re.compile(r"\beditorial\s+discretion\b", re.IGNORECASE),
    re.compile(r"\bto\s+be\s+determined\b", re.IGNORECASE),
    re.compile(r"\bat\s+(?:delphi(?:'s)?|the\s+admin(?:'s)?|organizer(?:'s)?)\s+discretion\b", re.IGNORECASE),
    re.compile(r"\bambiguous\s+resolution\b", re.IGNORECASE),
)

RESTRICTED_CRITERIA_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\brestricted\s+market\b", re.IGNORECASE),
    re.compile(r"\binvite[-\s]+only\b", re.IGNORECASE),
    re.compile(r"\bprivate\s+beta\s+only\b", re.IGNORECASE),
)

QUANTITATIVE_OR_EXPLICIT_CLAUSE_RE = re.compile(
    r"(\b\d+(?:,\d{3})*(?:\.\d+)?\s*(?:%|percent|mt|metric\s+tons?|million|billion|bcf|points|votes?)\b"
    r"|\bv\d+\.\d+(?:\.\d+)?\b"
    r"|\barticle\s+\d+\b"
    r"|\bthird[-\s]reading\b"
    r"|\b15\s+members\b"
    r"|\btwo-thirds\s+majority\b)",
    re.IGNORECASE,
)


@dataclass(slots=True)
class SourceQualityReport:
    """Primary-source verifiability audit of a market's declared dataSources & criteria."""

    tier_1_gov_urls: List[str] = field(default_factory=list)
    tier_1_official_urls: List[str] = field(default_factory=list)
    tier_2_wire_urls: List[str] = field(default_factory=list)
    community_wiki_urls: List[str] = field(default_factory=list)
    non_primary_urls: List[str] = field(default_factory=list)
    primary_domains: List[str] = field(default_factory=list)
    verifiability_score: float = 0.0
    has_verifiable_primary_source: bool = False


@dataclass(slots=True)
class RankedMarketCandidate:
    """Vetted, EV-ranked target market ready for live evidence mining."""

    rank: int
    ev_score: float
    market_address: str
    delphi_url: str
    question: str
    category: str
    category_label: str
    market_tier: str
    wave: Optional[int]
    odds_yes: float
    odds_no: float
    judgement_pot_remaining_usdc: float
    settlement_pot_remaining_usdc: float
    total_pot_remaining_usdc: float
    evidence_cutoff_at: str
    closes_at: str
    hours_until_cutoff: float
    hours_until_close: Optional[float]
    settles_before_competition_close: bool
    primary_source_urls: List[str]
    primary_source_domains: List[str]
    non_primary_data_sources: List[str]
    resolution_summary: str
    score_breakdown: Dict[str, float]
    recommended_action: str
    minutes_until_cutoff: float = 0.0
    cutoff_urgency_tier: str = "standard_6h_to_12h"
    pot_density_score: float = 0.0
    judge_fetchability_bonus: float = 0.0
    imminent_cutoff_priority: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ExcludedMarketRecord:
    """Audit record explaining why an `evidenceOpen: true` market was filtered out."""

    market_address: str
    question: str
    category: str
    market_tier: str
    odds_yes: float
    judgement_pot_remaining_usdc: float
    evidence_cutoff_at: str
    hours_until_cutoff: Optional[float]
    exclusion_reasons: List[str]
    minutes_until_cutoff: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class LiveMarketScanReport:
    """Complete read-only scan output of `https://competition.delphi.fyi/markets.json`."""

    schema_version: str
    mode: str
    source_url: str
    scanned_at_utc: str
    competition_deadline_utc: str
    unauthorized_submissions_made: int
    feed_summary: Dict[str, int]
    filters_applied: Dict[str, Any]
    top_targets: List[RankedMarketCandidate]
    all_eligible_ranked: List[RankedMarketCandidate]
    excluded_open_markets: List[ExcludedMarketRecord]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "mode": self.mode,
            "source_url": self.source_url,
            "scanned_at_utc": self.scanned_at_utc,
            "competition_deadline_utc": self.competition_deadline_utc,
            "unauthorized_submissions_made": self.unauthorized_submissions_made,
            "feed_summary": dict(self.feed_summary),
            "filters_applied": dict(self.filters_applied),
            "top_targets": [t.to_dict() for t in self.top_targets],
            "all_eligible_ranked": [t.to_dict() for t in self.all_eligible_ranked],
            "excluded_open_markets": [e.to_dict() for e in self.excluded_open_markets],
        }


def binary_entropy(p: float) -> float:
    """Return normalized binary Shannon entropy in [0.0, 1.0] (1.0 at p=0.5)."""
    clamped = max(1e-6, min(1.0 - 1e-6, float(p)))
    return -(clamped * math.log2(clamped) + (1.0 - clamped) * math.log2(1.0 - clamped))


def compute_hours_remaining(iso_timestamp: Optional[str], now_utc: datetime) -> Optional[float]:
    """Compute exact remaining hours from `now_utc` to `iso_timestamp`."""
    dt = parse_iso_utc(iso_timestamp)
    if dt is None:
        return None
    return (dt - now_utc).total_seconds() / 3600.0


def compute_minutes_remaining(iso_timestamp: Optional[str], now_utc: datetime) -> Optional[float]:
    """Compute exact remaining minutes from `now_utc` to `iso_timestamp`."""
    dt = parse_iso_utc(iso_timestamp)
    if dt is None:
        return None
    return (dt - now_utc).total_seconds() / 60.0


def classify_cutoff_urgency_tier(hours_until_cutoff: float) -> str:
    """Bucket remaining cutoff window to separate imminent (<4h) pots from >6h markets."""
    if hours_until_cutoff <= 0.0:
        return "expired"
    if hours_until_cutoff < 2.0:
        return "critical_under_2h"
    if hours_until_cutoff <= 4.0:
        return "urgent_under_4h"
    if hours_until_cutoff <= 6.0:
        return "near_4h_to_6h"
    if hours_until_cutoff <= 12.0:
        return "standard_6h_to_12h"
    return "extended_over_12h"


def compute_imminent_cutoff_priority(
    hours_until_cutoff: float,
    settles_before_deadline: bool = True,
) -> float:
    """Strongly prioritize expiring (<4h) pots over >6h markets so expiring pots are mined FIRST.

    Regimes:
    - Expired (`<= 0h`): 0.00
    - Critical imminent (`0.5h..2.0h`): 1.00 -> 0.96 (lock imminent!)
    - Urgent (`2.0h..4.0h`): 0.96 -> 0.88 (must mine before lock)
    - Transition (`4.0h..6.0h`): 0.78 -> 0.68 (clear step separation below <4h)
    - Standard (`6.0h..12.0h`): 0.56 -> 0.44 (clear step separation for >6h)
    - Extended (`12.0h..24.0h`): 0.44 -> 0.28
    - Long tail (`> 24.0h`): <= 0.28
    """
    if hours_until_cutoff <= 0.0:
        return 0.0
    if hours_until_cutoff < 0.5:
        base = 0.86 + 0.12 * (hours_until_cutoff / 0.5)
    elif hours_until_cutoff <= 2.0:
        base = 1.00 - 0.04 * ((hours_until_cutoff - 0.5) / 1.5)
    elif hours_until_cutoff <= 4.0:
        base = 0.96 - 0.08 * ((hours_until_cutoff - 2.0) / 2.0)
    elif hours_until_cutoff <= 6.0:
        base = 0.78 - 0.10 * ((hours_until_cutoff - 4.0) / 2.0)
    elif hours_until_cutoff <= 12.0:
        base = 0.56 - 0.12 * ((hours_until_cutoff - 6.0) / 6.0)
    elif hours_until_cutoff <= 24.0:
        base = 0.44 - 0.16 * ((hours_until_cutoff - 12.0) / 12.0)
    elif hours_until_cutoff <= 48.0:
        base = 0.28 - 0.12 * ((hours_until_cutoff - 24.0) / 24.0)
    else:
        base = max(0.06, 0.16 - 0.002 * (hours_until_cutoff - 48.0))

    if not settles_before_deadline:
        base = max(0.05, base - 0.12)
    return round(max(0.0, min(1.0, base)), 4)


def compute_cutoff_urgency_score(hours_until_cutoff: float, settles_before_deadline: bool) -> float:
    """Score cutoff timing to favor imminent (<4h) markets settling before competition close.

    - Expired (`<= 0h`): 0.0
    - Imminent actionable window (`0.5h..4.0h`): 1.00 -> 0.90 (hits expiring pots FIRST!)
    - Transition window (`4.0h..6.0h`): 0.84 -> 0.76
    - Standard window (`6.0h..12.0h`): 0.68 -> 0.58
    - Mid-term window (`12.0h..24.0h`): 0.58 -> 0.40
    - Longer window (`24.0h..48.0h`): 0.40 -> 0.24
    - Long tail (`> 48.0h`): <= 0.24
    """
    if hours_until_cutoff <= 0.0:
        return 0.0
    if hours_until_cutoff < 0.5:
        base = 0.75 + 0.20 * (hours_until_cutoff / 0.5)
    elif hours_until_cutoff <= 4.0:
        base = 1.00 - 0.10 * ((hours_until_cutoff - 0.5) / 3.5)
    elif hours_until_cutoff <= 6.0:
        base = 0.84 - 0.08 * ((hours_until_cutoff - 4.0) / 2.0)
    elif hours_until_cutoff <= 12.0:
        base = 0.68 - 0.10 * ((hours_until_cutoff - 6.0) / 6.0)
    elif hours_until_cutoff <= 24.0:
        base = 0.58 - 0.18 * ((hours_until_cutoff - 12.0) / 12.0)
    elif hours_until_cutoff <= 48.0:
        base = 0.40 - 0.16 * ((hours_until_cutoff - 24.0) / 24.0)
    else:
        base = max(0.10, 0.24 - 0.003 * (hours_until_cutoff - 48.0))

    if not settles_before_deadline:
        base = max(0.05, base - 0.15)
    return round(max(0.0, min(1.0, base)), 4)


def compute_pot_density_score(market: Market) -> float:
    """Compute remaining USDC.e pot density relative to market pot caps in [0.0, 1.0].

    Weights immediate 24h judgement remaining density highest (65%), settlement remaining
    density (20%), and combined remaining ratio vs total pot cap (15%), plus a small
    upside bonus (<= +0.05) when a market's total pot cap exceeds the standard 50 USDC.e.
    """
    j_cap = market.judgement_pot_base_units if market.judgement_pot_base_units > 0 else 20_000_000
    s_cap = market.settlement_pot_base_units if market.settlement_pot_base_units > 0 else 30_000_000
    tot_cap = j_cap + s_cap

    j_rem = max(0, market.judgement_pot_remaining_base_units)
    s_rem = max(0, market.settlement_pot_remaining_base_units)

    j_density = min(1.0, j_rem / j_cap)
    s_density = min(1.0, s_rem / s_cap)
    total_density = min(1.0, (j_rem + s_rem) / tot_cap)

    density = 0.65 * j_density + 0.20 * s_density + 0.15 * total_density
    # Small bonus if total pot cap is larger than standard 50 USDC.e and still funded
    if tot_cap > 50_000_000 and total_density > 0.25:
        density += min(0.05, 0.025 * ((tot_cap / 50_000_000) - 1.0))

    return round(max(0.0, min(1.0, density)), 4)


def _extract_host(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower().strip(".")
    except Exception:
        host = ""
    return host[4:] if host.startswith("www.") else host


def _is_js_or_paywall_host(host: str) -> bool:
    return any(host == d or host.endswith("." + d) for d in JS_OR_PAYWALL_RISK_DOMAINS)


def _is_open_plain_http_host(host: str) -> bool:
    if host in OPEN_PLAIN_HTTP_HOST_ALLOWLIST or f"www.{host}" in OPEN_PLAIN_HTTP_HOST_ALLOWLIST:
        return True
    if _is_js_or_paywall_host(host):
        return False
    return any(host.endswith(suf) for suf in OPEN_GOV_FETCHABLE_SUFFIXES)


def compute_judge_fetchability_bonus(
    market: Market,
    source_report: Optional[SourceQualityReport] = None,
) -> float:
    """Estimate plain-HTTP judge fetchability bonus in [-0.08, +0.15].

    Delphi's automated judge has NO browser and NO search: it fetches `links[]` via
    plain HTTP only. Markets backed by open JSON/PDF/GitHub/plain-HTTP government
    endpoints receive a positive bonus (+0.06 to +0.15); markets dominated by JS SPAs
    or paywalled press receive a negative adjustment (-0.08 to 0.00) signaling that a
    primary PDF/TXT snapshot attachment is needed.
    """
    report = source_report or evaluate_market_primary_sources(market)
    all_urls = (
        report.tier_1_gov_urls
        + report.tier_1_official_urls
        + report.tier_2_wire_urls
        + report.non_primary_urls
        + report.community_wiki_urls
    )
    if not all_urls:
        return -0.05

    primary_urls = report.tier_1_gov_urls + report.tier_1_official_urls + report.tier_2_wire_urls
    machine_readable_hits = 0
    open_plain_http_hits = 0
    js_paywall_primary_hits = 0
    js_paywall_aux_hits = 0

    for u in primary_urls:
        low = u.lower()
        host = _extract_host(u)
        if _is_js_or_paywall_host(host):
            js_paywall_primary_hits += 1
            continue
        if any(tok in low for tok in OPEN_JSON_PDF_PATH_TOKENS):
            machine_readable_hits += 1
        if _is_open_plain_http_host(host):
            open_plain_http_hits += 1

    for u in report.non_primary_urls + report.community_wiki_urls:
        host = _extract_host(u)
        if _is_js_or_paywall_host(host):
            js_paywall_aux_hits += 1

    bonus = 0.0
    if machine_readable_hits > 0:
        bonus += 0.14 if open_plain_http_hits > 0 else 0.11
    elif open_plain_http_hits >= 2:
        bonus += 0.12
    elif open_plain_http_hits == 1:
        bonus += 0.09
    elif primary_urls and js_paywall_primary_hits == 0:
        bonus += 0.04

    if js_paywall_primary_hits > 0:
        bonus -= min(0.08, 0.06 * js_paywall_primary_hits)
    if js_paywall_aux_hits > 0:
        bonus -= min(0.04, 0.015 * js_paywall_aux_hits)

    # Extra +0.01 if zero non-primary / paywall noise in market dataSources
    if open_plain_http_hits > 0 and js_paywall_primary_hits == 0 and js_paywall_aux_hits == 0:
        bonus += 0.01

    return round(max(-0.08, min(0.15, bonus)), 4)


def _extract_market_urls(market: Market) -> List[str]:
    """Collect deduplicated candidate URLs from `dataSources`, `seed_urls`, and `resolutionCriteria`."""
    urls: List[str] = []
    seen: set[str] = set()
    raw_ds = market.raw.get("dataSources") if isinstance(market.raw, dict) else None
    raw_list: List[str] = []
    if isinstance(raw_ds, list):
        raw_list.extend(str(u) for u in raw_ds if isinstance(u, str))
    elif isinstance(raw_ds, str):
        raw_list.extend(extract_urls_from_text(raw_ds))
    raw_list.extend(extract_urls_from_text(market.data_sources))
    raw_list.extend(market.seed_urls)
    raw_list.extend(extract_urls_from_text(market.resolution_criteria))

    for u in raw_list:
        cleaned = u.strip().rstrip(".,;:!?")
        if cleaned.startswith(("http://", "https://")) and cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)
    return urls


def evaluate_market_primary_sources(market: Market) -> SourceQualityReport:
    """Assess whether a market's declared dataSources provide verifiable primary-source truth."""
    report = SourceQualityReport()
    urls = _extract_market_urls(market)
    primary_domains_seen: set[str] = set()

    for url in urls:
        assessment = assess_primary_source(url)
        if assessment.root_domain in COMMUNITY_WIKI_DOMAINS or assessment.domain in COMMUNITY_WIKI_DOMAINS:
            report.community_wiki_urls.append(url)
            continue

        if assessment.accepted and assessment.tier == SourceTier.TIER_1_GOV_REGULATOR:
            report.tier_1_gov_urls.append(url)
            if assessment.domain not in primary_domains_seen:
                primary_domains_seen.add(assessment.domain)
                report.primary_domains.append(assessment.domain)
        elif assessment.accepted and assessment.tier == SourceTier.TIER_1_OFFICIAL_ORG:
            report.tier_1_official_urls.append(url)
            if assessment.domain not in primary_domains_seen:
                primary_domains_seen.add(assessment.domain)
                report.primary_domains.append(assessment.domain)
        elif assessment.accepted and assessment.tier in {
            SourceTier.TIER_2_WIRE_PRESS,
            SourceTier.TIER_2_INSTITUTIONAL_NEWS,
        }:
            report.tier_2_wire_urls.append(url)
            if assessment.domain not in primary_domains_seen:
                primary_domains_seen.add(assessment.domain)
                report.primary_domains.append(assessment.domain)
        else:
            report.non_primary_urls.append(url)

    n_gov = len(report.tier_1_gov_urls)
    n_off = len(report.tier_1_official_urls)
    n_t2 = len(report.tier_2_wire_urls)
    n_non = len(report.non_primary_urls) + len(report.community_wiki_urls)

    report.has_verifiable_primary_source = (n_gov + n_off + n_t2) > 0

    if not report.has_verifiable_primary_source:
        report.verifiability_score = 0.0
        return report

    if n_gov > 0:
        base = 0.88
    elif n_off > 0:
        base = 0.80
    else:
        base = 0.68

    # Bonus for Tier-A objective Delphi market classification
    if market.market_tier.upper() == "A":
        base += 0.08
    # Bonus for explicit quantitative threshold / formal procedural vote criteria
    if QUANTITATIVE_OR_EXPLICIT_CLAUSE_RE.search(f"{market.question} {market.resolution_criteria}"):
        base += 0.04
    # Small cleanliness penalty if market dataSources also mix in non-primary/aggregator links
    if n_non > 0:
        base -= min(0.10, 0.04 * n_non)

    report.verifiability_score = round(max(0.0, min(1.0, base)), 4)
    return report


def check_market_exclusions(
    market: Market,
    *,
    now_utc: datetime,
    source_report: SourceQualityReport,
    min_odds_yes: float = 0.20,
    max_odds_yes: float = 0.80,
    min_hours_remaining: float = 0.5,
    require_positive_judgement_pot: bool = True,
    require_verifiable_primary_source: bool = True,
) -> List[str]:
    """Return all deterministic exclusion reasons for an open market (empty list = eligible)."""
    reasons: List[str] = []
    raw = market.raw if isinstance(market.raw, dict) else {}

    if not market.evidence_open:
        reasons.append("evidence_closed")
    if market.settled or market.status.lower() != "open":
        reasons.append(f"settled_or_status_{market.status.lower()}")

    # Restricted market guard
    if (
        bool(raw.get("restricted"))
        or bool(raw.get("standingRestricted"))
        or any(p.search(market.resolution_criteria) for p in RESTRICTED_CRITERIA_PATTERNS)
    ):
        reasons.append("restricted_market")

    # Cutoff math guard
    hrs_cutoff = compute_hours_remaining(market.evidence_cutoff_at, now_utc)
    if hrs_cutoff is None:
        reasons.append("missing_evidence_cutoff")
    elif hrs_cutoff <= 0.0:
        reasons.append("cutoff_expired")
    elif hrs_cutoff < min_hours_remaining:
        reasons.append(f"cutoff_too_imminent(<{min_hours_remaining}h)")

    # Reward pot guard
    if require_positive_judgement_pot and market.judgement_pot_remaining_base_units <= 0:
        reasons.append("empty_judgement_pot")

    # Balanced odds guard (avoid 95/5 low-EV already-priced markets)
    if not (min_odds_yes <= market.odds_yes <= max_odds_yes):
        reasons.append(f"extreme_odds_low_ev(yes={market.odds_yes:.3f})")

    # Resolution criteria clarity guard
    criteria_clean = (market.resolution_criteria or "").strip()
    if len(criteria_clean) < 40:
        reasons.append("missing_resolution_criteria")
    elif any(p.search(criteria_clean) for p in AMBIGUOUS_CRITERIA_PATTERNS):
        reasons.append("ambiguous_resolution_criteria")

    # Verifiable primary-source guard
    if require_verifiable_primary_source and not source_report.has_verifiable_primary_source:
        if source_report.community_wiki_urls:
            reasons.append("community_wiki_only_source")
        else:
            reasons.append("no_verifiable_primary_source")

    return reasons


def score_market_ev(
    market: Market,
    *,
    hours_until_cutoff: float,
    settles_before_deadline: bool,
    source_report: SourceQualityReport,
) -> Tuple[float, Dict[str, float]]:
    """Compute composite 0..100 EV score and component breakdown for a vetted open market.

    Upgraded v2.1 formula incorporates:
    - `pot_density_score` (26%): remaining judgement + settlement USDC.e vs pot cap
    - `imminent_cutoff_priority` (26%): sharply separates urgent <4h markets from >6h markets
    - `primary_verifiability_score` (20%): Tier-1 gov/official authority & criteria clarity
    - `odds_entropy_score` (18%): binary information-gain entropy `H(odds.yes)`
    - `judge_fetchability_score` (10%, derived from `judge_fetchability_bonus`): boosts
      plain-HTTP open JSON/PDF/gov endpoints vs JS/paywall domains
    """
    # 1. Pot Density Score (remaining USDC.e relative to pot cap)
    pot_density = compute_pot_density_score(market)

    # 2. Information-Gain Odds Entropy: peaks at 0.50/0.50
    entropy_score = round(binary_entropy(market.odds_yes), 4)

    # 3. Primary-Source Verifiability & Resolution Clarity
    verif_score = round(source_report.verifiability_score, 4)

    # 4. Cutoff Urgency & Imminent (<4h vs >6h) Priority
    urgency_score = compute_cutoff_urgency_score(hours_until_cutoff, settles_before_deadline)
    imminent_priority = compute_imminent_cutoff_priority(hours_until_cutoff, settles_before_deadline)

    # 5. Plain-HTTP Judge Fetchability Bonus ([-0.08, +0.15] -> normalized [0.0, 1.0])
    fetch_bonus = compute_judge_fetchability_bonus(market, source_report)
    fetch_norm = round(max(0.0, min(1.0, (fetch_bonus + 0.08) / 0.23)), 4)

    base_composite = 100.0 * (
        0.26 * pot_density
        + 0.26 * imminent_priority
        + 0.20 * verif_score
        + 0.18 * entropy_score
        + 0.10 * fetch_norm
    )
    # Apply modest direct fetchability bonus points (up to +3.0 pts for open JSON/PDF/gov,
    # down to -1.6 pts for JS/paywall-dominated sources) clamped to [0.0, 100.0].
    composite = max(0.0, min(100.0, base_composite + 20.0 * fetch_bonus))

    breakdown = {
        "pot_score": pot_density,
        "pot_density_score": pot_density,
        "odds_entropy_score": entropy_score,
        "primary_verifiability_score": verif_score,
        "cutoff_urgency_score": urgency_score,
        "imminent_cutoff_priority": imminent_priority,
        "judge_fetchability_bonus": fetch_bonus,
        "judge_fetchability_score": fetch_norm,
    }
    return round(composite, 2), breakdown


def _summarize_resolution_criteria(text: str, max_len: int = 240) -> str:
    compact = re.sub(r"\s+", " ", (text or "").strip())
    if len(compact) <= max_len:
        return compact
    return compact[: max_len - 3].rstrip() + "..."


def scan_markets_raw(
    raw_items: Sequence[Dict[str, Any]],
    *,
    source_url: str = "https://competition.delphi.fyi/markets.json",
    mode: str = "live_read_only",
    top_n: int = 5,
    min_odds_yes: float = 0.20,
    max_odds_yes: float = 0.80,
    min_hours_remaining: float = 0.5,
    require_positive_judgement_pot: bool = True,
    require_verifiable_primary_source: bool = True,
    competition_deadline_utc: str = DEFAULT_COMPETITION_DEADLINE_UTC,
    now_utc: Optional[datetime] = None,
) -> LiveMarketScanReport:
    """Filter, exclude, score, and rank raw Delphi `markets.json` entries (strictly read-only)."""
    now = now_utc or datetime.now(timezone.utc)
    now_iso = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    deadline_dt = parse_iso_utc(competition_deadline_utc)

    total_count = 0
    status_open_count = 0
    evidence_open_count = 0
    settled_count = 0

    eligible_scored: List[Tuple[Tuple[float, float, float, str], RankedMarketCandidate]] = []
    excluded_open: List[ExcludedMarketRecord] = []

    for item in raw_items:
        if not isinstance(item, dict):
            continue
        m = Market.from_markets_json(item)
        if not m.address or not m.question:
            continue
        total_count += 1
        if m.status.lower() == "open":
            status_open_count += 1
        if m.settled:
            settled_count += 1
        if not m.evidence_open:
            continue

        evidence_open_count += 1
        hrs_cutoff = compute_hours_remaining(m.evidence_cutoff_at, now)
        mins_cutoff = compute_minutes_remaining(m.evidence_cutoff_at, now)
        hrs_close = compute_hours_remaining(m.closes_at, now)
        close_dt = parse_iso_utc(m.closes_at)
        settles_before = bool(close_dt and deadline_dt and close_dt <= deadline_dt)

        source_report = evaluate_market_primary_sources(m)
        exclusions = check_market_exclusions(
            m,
            now_utc=now,
            source_report=source_report,
            min_odds_yes=min_odds_yes,
            max_odds_yes=max_odds_yes,
            min_hours_remaining=min_hours_remaining,
            require_positive_judgement_pot=require_positive_judgement_pot,
            require_verifiable_primary_source=require_verifiable_primary_source,
        )

        if exclusions or hrs_cutoff is None:
            excluded_open.append(
                ExcludedMarketRecord(
                    market_address=m.address,
                    question=m.question,
                    category=m.category,
                    market_tier=m.market_tier,
                    odds_yes=round(m.odds_yes, 4),
                    judgement_pot_remaining_usdc=round(m.judgement_pot_remaining_usdc, 2),
                    evidence_cutoff_at=m.evidence_cutoff_at or "",
                    hours_until_cutoff=round(hrs_cutoff, 2) if hrs_cutoff is not None else None,
                    exclusion_reasons=exclusions or ["missing_evidence_cutoff"],
                    minutes_until_cutoff=round(mins_cutoff, 2) if mins_cutoff is not None else None,
                )
            )
            continue

        ev_score, breakdown = score_market_ev(
            m,
            hours_until_cutoff=hrs_cutoff,
            settles_before_deadline=settles_before,
            source_report=source_report,
        )

        primary_urls = (
            source_report.tier_1_gov_urls
            + source_report.tier_1_official_urls
            + source_report.tier_2_wire_urls
        )
        non_primary = source_report.non_primary_urls + source_report.community_wiki_urls
        urgency_tier = classify_cutoff_urgency_tier(hrs_cutoff)

        cand = RankedMarketCandidate(
            rank=0,
            ev_score=ev_score,
            market_address=m.address,
            delphi_url=m.delphi_url,
            question=m.question,
            category=m.category,
            category_label=m.category_label or m.category,
            market_tier=m.market_tier,
            wave=m.wave,
            odds_yes=round(m.odds_yes, 4),
            odds_no=round(m.odds_no, 4),
            judgement_pot_remaining_usdc=round(m.judgement_pot_remaining_usdc, 2),
            settlement_pot_remaining_usdc=round(m.settlement_pot_remaining_usdc, 2),
            total_pot_remaining_usdc=round(m.total_pot_remaining_usdc, 2),
            evidence_cutoff_at=m.evidence_cutoff_at or "",
            closes_at=m.closes_at or "",
            hours_until_cutoff=round(hrs_cutoff, 2),
            hours_until_close=round(hrs_close, 2) if hrs_close is not None else None,
            settles_before_competition_close=settles_before,
            primary_source_urls=primary_urls,
            primary_source_domains=source_report.primary_domains,
            non_primary_data_sources=non_primary,
            resolution_summary=_summarize_resolution_criteria(m.resolution_criteria),
            score_breakdown=breakdown,
            recommended_action=(
                f"[{urgency_tier.upper()}] Mine up to 3 independent primary sources before {m.evidence_cutoff_at} "
                f"({mins_cutoff:.0f}m / {hrs_cutoff:.2f}h remaining; ${m.judgement_pot_remaining_usdc:.2f} judgement + "
                f"${m.settlement_pot_remaining_usdc:.2f} settlement pot)"
            ),
            minutes_until_cutoff=round(mins_cutoff, 2) if mins_cutoff is not None else round(hrs_cutoff * 60.0, 2),
            cutoff_urgency_tier=urgency_tier,
            pot_density_score=breakdown["pot_density_score"],
            judge_fetchability_bonus=breakdown["judge_fetchability_bonus"],
            imminent_cutoff_priority=breakdown["imminent_cutoff_priority"],
        )
        sort_key = (-ev_score, hrs_cutoff, -m.judgement_pot_remaining_usdc, m.address.lower())
        eligible_scored.append((sort_key, cand))

    eligible_scored.sort(key=lambda pair: pair[0])
    ranked_all: List[RankedMarketCandidate] = []
    for idx, (_, cand) in enumerate(eligible_scored, start=1):
        cand.rank = idx
        ranked_all.append(cand)

    excluded_open.sort(key=lambda e: (e.hours_until_cutoff if e.hours_until_cutoff is not None else 9999.0, e.market_address))
    top_targets = ranked_all[: max(0, top_n)]

    return LiveMarketScanReport(
        schema_version="2.1",
        mode=mode,
        source_url=source_url,
        scanned_at_utc=now_iso,
        competition_deadline_utc=competition_deadline_utc,
        unauthorized_submissions_made=0,
        feed_summary={
            "total_markets_in_feed": total_count,
            "status_open_count": status_open_count,
            "evidence_open_count": evidence_open_count,
            "settled_count": settled_count,
            "eligible_after_filters": len(ranked_all),
            "excluded_open_count": len(excluded_open),
            "top_selected_count": len(top_targets),
        },
        filters_applied={
            "evidence_open": True,
            "settled": False,
            "min_odds_yes": min_odds_yes,
            "max_odds_yes": max_odds_yes,
            "min_hours_until_cutoff": min_hours_remaining,
            "require_positive_judgement_pot": require_positive_judgement_pot,
            "require_verifiable_primary_source": require_verifiable_primary_source,
            "exclude_restricted_or_ambiguous": True,
        },
        top_targets=top_targets,
        all_eligible_ranked=ranked_all,
        excluded_open_markets=excluded_open,
    )


def format_scan_summary_table(report: LiveMarketScanReport) -> str:
    """Format a concise human-readable terminal report of the live market scan."""
    s = report.feed_summary
    lines: List[str] = [
        "=== Delphi Live Read-Only Market Scanner (ZERO submissions made) ===",
        f"Scanned UTC:         {report.scanned_at_utc}",
        f"Feed URL:            {report.source_url} ({report.mode})",
        (
            f"Markets in feed:     {s['total_markets_in_feed']} total | "
            f"{s['status_open_count']} status=open | "
            f"{s['evidence_open_count']} evidenceOpen=true | "
            f"{s['eligible_after_filters']} vetted high-EV | "
            f"{s['excluded_open_count']} excluded"
        ),
        f"Top {s['top_selected_count']} Highest-EV Target Markets (closing soonest with primary sources):",
        "-" * 92,
    ]
    for t in report.top_targets:
        domains = ", ".join(t.primary_source_domains[:3]) or "none"
        lines.append(
            f"#{t.rank} [EV {t.ev_score:5.1f} | Tier {t.market_tier} | {t.cutoff_urgency_tier} | {t.category}] "
            f"Cutoff: {t.minutes_until_cutoff:.0f}m / {t.hours_until_cutoff:5.2f}h ({t.evidence_cutoff_at})"
        )
        lines.append(f"   Address:  {t.market_address}")
        lines.append(f"   Question: {t.question}")
        lines.append(
            f"   Odds/Pot: YES {t.odds_yes*100:.1f}% | "
            f"Pot ${t.judgement_pot_remaining_usdc:.2f} judge + ${t.settlement_pot_remaining_usdc:.2f} settle "
            f"(density={t.pot_density_score:.2f}, fetch_bonus={t.judge_fetchability_bonus:+.2f}) | Sources: {domains}"
        )
    lines.append("-" * 92)
    return "\n".join(lines)
