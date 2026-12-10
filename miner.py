"""Primary-source web evidence collector for the Delphi Evidence Mining Agent.

Aligned with live Delphi Agent Arena rules (`track_c_dorahacks/SPECS.md`):
- Classifies URLs into strict primary-source authority tiers, including verified
  multilingual parliaments, central banks, statistical bureaus, and regulators.
- Strictly rejects secondary blogs, rumor aggregators, social media posts, AND
  prediction markets / bookmaker odds sites (explicitly prohibited by the
  2026-12-07 Delphi Anti-Manipulation rule).
- Extracts seed URLs & official domains from `market.data_sources` and
  `market.resolution_criteria` automatically.
- Uses a custom `User-Agent` on every HTTP call (never default urllib).
- Routes fetched responses by content-type/extension through `primary_extractors`
  (PDF via PyMuPDF/pypdf, official JSON APIs, statistical CSVs, or HTML).
- Runs Delphi Judge Basic-Fetch readability analysis and attaches
  `judge_fetch_report` / `needs_attachment` metadata to every candidate.
- Extracts canonical URLs, exact UTC publication timestamps, and strictly
  verbatim quotes verified to exist verbatim in the fetched document text.
"""

from __future__ import annotations

import email.utils
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import timezone
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup

from .models import (
    EvidenceCandidate,
    EvidenceStance,
    Market,
    PrimarySourceAssessment,
    SourceTier,
    parse_iso_utc,
    utc_now_iso,
)
from .primary_extractors import (
    ExtractedDocument,
    JudgeFetchReport,
    analyze_judge_fetch_response,
    extract_csv_facts,
    extract_json_api_facts,
    extract_pdf_text,
    simulate_judge_basic_fetch,
)

# ---------------------------------------------------------------------------
# Primary Source Authority Registry, Rumor Blocklist & Odds/Bookmaker Blocklist
# ---------------------------------------------------------------------------

GOV_REGULATOR_SUFFIXES: Tuple[str, ...] = (
    ".gov",
    ".gov.uk",
    ".gov.au",
    ".gov.ca",
    ".gov.sg",
    ".gov.jp",
    ".gov.br",
    ".gov.il",
    ".gov.in",
    ".go.jp",
    ".go.kr",
    ".gouv.fr",
    ".gv.at",
    ".nic.in",
    ".europa.eu",
    ".int",
)

GOV_REGULATOR_DOMAINS: Set[str] = {
    "sec.gov",
    "federalreserve.gov",
    "cftc.gov",
    "treasury.gov",
    "bls.gov",
    "bea.gov",
    "congress.gov",
    "whitehouse.gov",
    "supremecourt.gov",
    "federalregister.gov",
    "fda.gov",
    "ftc.gov",
    "justice.gov",
    "usda.gov",
    "fas.usda.gov",
    "eia.gov",
    "noaa.gov",
    "drought.gov",
    "droughtmonitor.unl.edu",
    "ecb.europa.eu",
    "europarl.europa.eu",
    "bankofengland.co.uk",
    "ons.gov.uk",
    "gov.uk",
    "parliament.uk",
    "bills.parliament.uk",
    "ibge.gov.br",
    "servicodados.ibge.gov.br",
    "apisidra.ibge.gov.br",
    "bcb.gov.br",
    "boj.or.jp",
    "shugiin.go.jp",
    "sangiin.go.jp",
    "assembly.go.kr",
    "likms.assembly.go.kr",
    "customs.go.kr",
    "kostat.go.kr",
    "knesset.gov.il",
    "caqm.nic.in",
    "cpcb.nic.in",
    "bis.org",
    "imf.org",
    "worldbank.org",
    "who.int",
    "un.org",
    "press.un.org",
    "securitycouncilreport.org",
    "wto.org",
    "brighton-hove.gov.uk",
    "bundestag.de",
    "riigikogu.ee",
    "riksdagen.se",
    "assemblee-nationale.fr",
    "senat.fr",
    "vie-publique.fr",
    "legifrance.gouv.fr",
    "gouvernement.fr",
    "parlament.gv.at",
    "calgary.ca",
}

OFFICIAL_ORG_DOMAINS: Set[str] = {
    "github.com",
    "api.github.com",
    "raw.githubusercontent.com",
    "gensyn.ai",
    "ethereum.org",
    "bitcoin.org",
    "solana.com",
    "arbitrum.io",
    "optimism.io",
    "base.org",
    "openai.com",
    "anthropic.com",
    "deepmind.google",
    "blog.google",
    "ai.meta.com",
    "apple.com",
    "microsoft.com",
    "nvidia.com",
    "binance.com",
    "coinbase.com",
    "kraken.com",
    "okx.com",
    "cme.com",
    "cmegroup.com",
    "nasdaq.com",
    "nyse.com",
    "arxiv.org",
    "ietf.org",
    "w3.org",
    "iso.org",
    "python.org",
    "drupal.org",
    "nodejs.org",
    "fide.com",
    "ratings.fide.com",
    "chess-results.com",
    "hltv.org",
    "pglesports.com",
    "liquipedia.net",
}

WIRE_PRESS_DOMAINS: Set[str] = {
    "reuters.com",
    "apnews.com",
    "prnewswire.com",
    "businesswire.com",
    "globenewswire.com",
    "accesswire.com",
    "afp.com",
}

INSTITUTIONAL_NEWS_DOMAINS: Set[str] = {
    "bloomberg.com",
    "ft.com",
    "wsj.com",
    "economist.com",
    "cnbc.com",
    "bbc.com",
    "bbc.co.uk",
    "nytimes.com",
    "washingtonpost.com",
    "theblock.co",
    "coindesk.com",
    "defillama.com",
}

# Explicitly prohibited by Delphi 2026-12-07 rule: NEVER cite prediction markets or bookmaker odds!
PROHIBITED_PREDICTION_MARKET_DOMAINS: Set[str] = {
    "polymarket.com",
    "kalshi.com",
    "metaculus.com",
    "manifold.markets",
    "predictit.org",
    "delphi.fyi",
    "competition.delphi.fyi",
    "betfair.com",
    "draftkings.com",
    "fanduel.com",
    "pinnacle.com",
    "oddschecker.com",
    "oddsportal.com",
    "bet365.com",
    "bovada.lv",
    "betmgm.com",
    "williamhill.com",
    "skybet.com",
    "myriad.markets",
    "limitless.exchange",
}

# Secondary rumor mills, social feeds, UGC blogs, and clickbait aggregators.
REJECTED_SECONDARY_DOMAINS: Set[str] = {
    "medium.com",
    "substack.com",
    "blogspot.com",
    "wordpress.com",
    "tumblr.com",
    "reddit.com",
    "redd.it",
    "x.com",
    "twitter.com",
    "t.me",
    "telegram.me",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "youtube.com",
    "youtu.be",
    "quora.com",
    "discord.com",
    "discord.gg",
    "4chan.org",
    "wikipedia.org",
    "fandom.com",
    "cryptopotato.com",
    "cryptoslate.com",
    "ambcrypto.com",
    "coingape.com",
    "u.today",
    "newsbtc.com",
    "beincrypto.com",
    "thecryptobasic.com",
    "dailyhodl.com",
    "zycrypto.com",
    "bitcoinist.com",
    "watcher.guru",
    "fxstreet.com",
    "investingcube.com",
    "seekingalpha.com",
    "fool.com",
    "benzinga.com",
    "yahoo.com",
    "msn.com",
}

TRACKING_QUERY_PARAMS: Set[str] = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "ref",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "s",
}

STOPWORDS: Set[str] = {
    "a", "an", "and", "are", "as", "at", "be", "before", "between", "by",
    "can", "did", "do", "does", "for", "from", "had", "has", "have", "in",
    "into", "is", "it", "its", "may", "might", "more", "of", "on", "or",
    "over", "that", "the", "their", "them", "there", "these", "this", "to",
    "under", "was", "were", "what", "when", "where", "which", "who", "will",
    "with", "would", "yes", "no", "than", "any", "all", "about", "after",
}

AFFIRMATIVE_SIGNALS: Tuple[str, ...] = (
    "approved",
    "approves",
    "enacted",
    "passed",
    "confirmed",
    "officially launched",
    "launched on mainnet",
    "mainnet is live",
    "is now live",
    "released version",
    "signed into law",
    "voted to cut",
    "lowered the target range",
    "cut interest rates",
    "rate cut",
    "completed",
    "finalized",
    "granted approval",
    "entered into force",
    "reached an agreement",
    "exceeded",
    "surpassed",
    "published release",
    "published weekly export sales",
    "released weekly export sales",
    "adopted resolution",
    "renewed the sanctions",
    "decided to proceed",
    "proceed with",
    "deployed to mainnet",
)

NEGATIVE_SIGNALS: Tuple[str, ...] = (
    "rejected",
    "rejects",
    "denied",
    "denies",
    "disapproved",
    "blocked",
    "vetoed",
    "failed to pass",
    "voted against",
    "held rates steady",
    "maintained the target range",
    "left rates unchanged",
    "unchanged at",
    "delayed until",
    "postponed",
    "suspended",
    "withdrew",
    "withdrawn",
    "cancelled",
    "canceled",
    "halted",
    "did not approve",
    "will not proceed",
    "will not launch",
    "fell short",
    "remains below",
    "no rate cut",
)

FACTUAL_ANCHOR_RE = re.compile(
    r"(\b\d+(?:,\d{3})*(?:\.\d+)?\s*(?:%|percent|bps|basis points|pp|percentage points|metric tons|mt|billion|million|trillion|usd|usdc|gbp|eur|brl|inr|jpy|krw|ils|eth|btc|ug/m3|µg/m3|aqi|votes?|seats?)\b"
    r"|\bv\d+\.\d+(?:\.\d+)?\b"
    r"|\bresolution\s+\d{3,5}\b"
    r"|\b202[4-9]-\d{2}-\d{2}\b"
    r"|\b(?:january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{1,2},?\s+202[4-9]\b)",
    re.IGNORECASE,
)

DATELINE_RE = re.compile(
    r"\b((?:January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan\.?|Feb\.?|Mar\.?|Apr\.?|Jun\.?|Jul\.?|Aug\.?|Sep\.?|Sept\.?|Oct\.?|Nov\.?|Dec\.?)"
    r"\s+\d{1,2},\s+202[0-9])\b"
)

ISO_DATE_RE = re.compile(
    r"\b(202[0-9]-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?)\b"
)

URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)


@dataclass(slots=True)
class FetchedDocument:
    """Raw HTTP response returned by a fetch backend (supports HTML, JSON, CSV, and binary PDFs)."""

    url: str
    final_url: str
    status_code: int
    content_type: str
    body: str
    headers: Dict[str, str]
    raw_bytes: Optional[bytes] = None

    @property
    def content_bytes(self) -> bytes:
        if self.raw_bytes is not None:
            return self.raw_bytes
        return self.body.encode("utf-8", errors="replace")


FetchFn = Callable[[str, float], FetchedDocument]
JudgeFetchFn = Callable[[str, float], JudgeFetchReport]


def extract_root_domain(host: str) -> str:
    """Extract normalized registrable root domain (handles common two-part TLDs)."""
    clean = host.lower().strip().rstrip(".")
    if clean.startswith("www."):
        clean = clean[4:]
    parts = clean.split(".")
    if len(parts) <= 2:
        return clean
    two_part_tlds = {
        "co.uk",
        "gov.uk",
        "or.jp",
        "gov.au",
        "gov.ca",
        "gov.sg",
        "gov.jp",
        "gov.br",
        "gov.il",
        "gov.in",
        "go.jp",
        "go.kr",
        "gouv.fr",
        "gv.at",
        "nic.in",
        "com.au",
    }
    last_two = ".".join(parts[-2:])
    if last_two in two_part_tlds and len(parts) >= 3:
        return ".".join(parts[-3:])
    return last_two


def normalize_url(url: str) -> str:
    """Normalize a URL by stripping fragments, spaces, and tracking query parameters."""
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    if netloc.endswith(":80") and scheme == "http":
        netloc = netloc[:-3]
    elif netloc.endswith(":443") and scheme == "https":
        netloc = netloc[:-4]
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    filtered_qs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_QUERY_PARAMS
    ]
    query = urlencode(sorted(filtered_qs))
    return urlunparse((scheme, netloc, path, "", query, ""))


def extract_urls_from_text(text: str) -> List[str]:
    """Extract clean HTTP(S) URLs embedded inside market `dataSources` or `resolutionCriteria`."""
    if not text:
        return []
    found: List[str] = []
    seen: Set[str] = set()
    for match in URL_IN_TEXT_RE.findall(text):
        cleaned = match.rstrip(".,;:!?")
        norm = normalize_url(cleaned)
        if norm not in seen:
            seen.add(norm)
            found.append(cleaned)
    return found


def assess_primary_source(
    url: str,
    allowed_extra_domains: Optional[Iterable[str]] = None,
) -> PrimarySourceAssessment:
    """Classify whether a URL qualifies as a Delphi-compliant primary source."""
    canonical = normalize_url(url)
    parsed = urlparse(canonical)
    domain = parsed.netloc.lower()
    if domain.startswith("www."):
        domain = domain[4:]
    root = extract_root_domain(domain)

    if parsed.scheme not in {"http", "https"} or not domain or " " in canonical:
        return PrimarySourceAssessment(
            url=url,
            canonical_url=canonical,
            domain=domain,
            root_domain=root,
            tier=SourceTier.REJECTED_SECONDARY,
            accepted=False,
            authority_score=0.0,
            rejection_reason="Invalid URL scheme or contains disallowed whitespace",
        )

    # Hard Delphi 2026-12-07 rule: NEVER cite prediction markets or bookmaker odds!
    if domain in PROHIBITED_PREDICTION_MARKET_DOMAINS or root in PROHIBITED_PREDICTION_MARKET_DOMAINS:
        return PrimarySourceAssessment(
            url=url,
            canonical_url=canonical,
            domain=domain,
            root_domain=root,
            tier=SourceTier.REJECTED_PREDICTION_MARKET,
            accepted=False,
            authority_score=0.0,
            rejection_reason=f"Prohibited prediction-market/bookmaker odds domain (Delphi anti-manipulation rule): {root}",
        )

    # Secondary rumor / social / UGC blocklist
    if domain in REJECTED_SECONDARY_DOMAINS or root in REJECTED_SECONDARY_DOMAINS:
        return PrimarySourceAssessment(
            url=url,
            canonical_url=canonical,
            domain=domain,
            root_domain=root,
            tier=SourceTier.REJECTED_SECONDARY,
            accepted=False,
            authority_score=0.10,
            rejection_reason=f"Secondary blog/social/rumor domain blocked: {root}",
        )

    lower_path = parsed.path.lower()
    if any(seg in lower_path for seg in ("/rumor", "/rumors", "/opinion/", "/forum/", "/comments/")):
        return PrimarySourceAssessment(
            url=url,
            canonical_url=canonical,
            domain=domain,
            root_domain=root,
            tier=SourceTier.REJECTED_SECONDARY,
            accepted=False,
            authority_score=0.15,
            rejection_reason=f"Non-primary editorial/forum URL path rejected: {parsed.path}",
        )

    extra_roots = {extract_root_domain(d) for d in (allowed_extra_domains or []) if d}

    # Tier 1a: Official government, UN, central bank, municipal council, courts, regulators.
    if (
        domain in GOV_REGULATOR_DOMAINS
        or root in GOV_REGULATOR_DOMAINS
        or any(domain.endswith(sfx) for sfx in GOV_REGULATOR_SUFFIXES)
    ):
        return PrimarySourceAssessment(
            url=url,
            canonical_url=canonical,
            domain=domain,
            root_domain=root,
            tier=SourceTier.TIER_1_GOV_REGULATOR,
            accepted=True,
            authority_score=1.0,
        )

    # Tier 1b: Official protocol/org/exchange/GitHub primary announcements or market-specified dataSource domain.
    if (
        domain in OFFICIAL_ORG_DOMAINS
        or root in OFFICIAL_ORG_DOMAINS
        or domain.startswith(("status.", "docs.", "ir.", "investor.", "press.", "newsroom.", "democracy."))
        or root in extra_roots
    ):
        score = 0.94 if root in extra_roots else 0.92
        if root == "github.com" and any(k in lower_path for k in ("/releases", "/commit/", "/pull/", "/blob/")):
            score = 0.95
        return PrimarySourceAssessment(
            url=url,
            canonical_url=canonical,
            domain=domain,
            root_domain=root,
            tier=SourceTier.TIER_1_OFFICIAL_ORG,
            accepted=True,
            authority_score=score,
        )

    # Tier 2a: Primary wire & official press release distributors.
    if domain in WIRE_PRESS_DOMAINS or root in WIRE_PRESS_DOMAINS:
        return PrimarySourceAssessment(
            url=url,
            canonical_url=canonical,
            domain=domain,
            root_domain=root,
            tier=SourceTier.TIER_2_WIRE_PRESS,
            accepted=True,
            authority_score=0.86,
        )

    # Tier 2b: Institutional news / market-data publishers.
    if domain in INSTITUTIONAL_NEWS_DOMAINS or root in INSTITUTIONAL_NEWS_DOMAINS:
        return PrimarySourceAssessment(
            url=url,
            canonical_url=canonical,
            domain=domain,
            root_domain=root,
            tier=SourceTier.TIER_2_INSTITUTIONAL_NEWS,
            accepted=True,
            authority_score=0.78,
        )

    return PrimarySourceAssessment(
        url=url,
        canonical_url=canonical,
        domain=domain,
        root_domain=root,
        tier=SourceTier.UNVERIFIED,
        accepted=False,
        authority_score=0.25,
        rejection_reason=f"Domain not in verified primary-source allowlist: {root}",
    )


def default_http_fetch(url: str, timeout: float = 15.0) -> FetchedDocument:
    """Fetch a public URL over HTTP/HTTPS with a custom compliant User-Agent (HTML/PDF/JSON/CSV)."""
    headers = {
        "User-Agent": "DelphiEvidenceMiner/1.0 (+https://competition.delphi.fyi; primary-source-collector)",
        "Accept": "text/html,application/xhtml+xml,application/pdf,application/json,text/csv,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
        resp = client.get(url)
        ct = resp.headers.get("content-type", "")
        raw_content = resp.content
        is_binary_pdf = (
            "application/pdf" in ct.lower()
            or urlparse(str(resp.url)).path.lower().endswith(".pdf")
            or raw_content[:8].lstrip().startswith(b"%PDF-")
        )
        return FetchedDocument(
            url=url,
            final_url=str(resp.url),
            status_code=resp.status_code,
            content_type=ct,
            body="" if is_binary_pdf else resp.text,
            headers={k.lower(): v for k, v in resp.headers.items()},
            raw_bytes=raw_content,
        )


def _extract_keywords(text: str) -> List[str]:
    tokens = re.findall(r"[a-zA-Z0-9][a-zA-Z0-9._%-]{1,}", text.lower())
    seen: Set[str] = set()
    keywords: List[str] = []
    for tok in tokens:
        cleaned = tok.strip(".,;:!?()[]{}\"'")
        if len(cleaned) < 2 or cleaned in STOPWORDS:
            continue
        if cleaned not in seen:
            seen.add(cleaned)
            keywords.append(cleaned)
    return keywords


def _extract_json_ld_metadata(soup: BeautifulSoup) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    title: Optional[str] = None
    published: Optional[str] = None
    canonical: Optional[str] = None

    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = (script.string or script.get_text() or "").strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        items = payload if isinstance(payload, list) else [payload]
        expanded: List[Dict] = []
        for item in items:
            if isinstance(item, dict):
                if "@graph" in item and isinstance(item["@graph"], list):
                    expanded.extend(x for x in item["@graph"] if isinstance(x, dict))
                else:
                    expanded.append(item)
        for obj in expanded:
            if not title:
                t = obj.get("headline") or obj.get("name")
                if isinstance(t, str) and t.strip():
                    title = t.strip()
            if not published:
                p = obj.get("datePublished") or obj.get("dateCreated") or obj.get("dateModified")
                if isinstance(p, str) and p.strip():
                    published = p.strip()
            if not canonical:
                main_entity = obj.get("mainEntityOfPage")
                if isinstance(main_entity, str) and main_entity.startswith("http"):
                    canonical = main_entity
                elif isinstance(main_entity, dict) and isinstance(main_entity.get("@id"), str):
                    canonical = main_entity["@id"]
    return title, published, canonical


def _normalize_timestamp(raw_ts: Optional[str]) -> Optional[str]:
    if not raw_ts:
        return None
    dt = parse_iso_utc(raw_ts)
    if dt is not None:
        return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    try:
        parsed_rfc = email.utils.parsedate_to_datetime(raw_ts)
        if parsed_rfc is not None:
            if parsed_rfc.tzinfo is None:
                parsed_rfc = parsed_rfc.replace(tzinfo=timezone.utc)
            return parsed_rfc.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError):
        pass
    cleaned = re.sub(r"\b(Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.", r"\1", raw_ts.strip())
    cleaned = cleaned.replace("Sept.", "Sep").replace("Sept ", "Sep ")
    dt = parse_iso_utc(cleaned)
    if dt is not None:
        return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return None


def _extract_document_with_metadata(
    doc: FetchedDocument,
    market_question: str = "",
) -> Tuple[str, str, Optional[str], str, Optional[ExtractedDocument]]:
    """Route fetched document by content-type/extension through PDF, JSON API, CSV, or HTML extractors."""
    ct = (doc.content_type or doc.headers.get("content-type", "")).lower()
    lower_path = urlparse(doc.final_url or doc.url).path.lower()
    raw_bytes = doc.content_bytes

    # 1. PDF primary source (PyMuPDF / pypdf)
    if (
        "application/pdf" in ct
        or lower_path.endswith(".pdf")
        or raw_bytes[:8].lstrip().startswith(b"%PDF-")
    ):
        extracted = extract_pdf_text(raw_bytes, max_pages=20, url=doc.final_url)
        return (
            extracted.title,
            extracted.body_text,
            extracted.published_at,
            normalize_url(extracted.canonical_url or doc.final_url),
            extracted,
        )

    # 2. Structured official JSON API (Node.js dist, GitHub releases/pulls, IBGE SIDRA, Parliamentary OData, generic)
    if (
        "application/json" in ct
        or "+json" in ct
        or lower_path.endswith(".json")
        or doc.body.lstrip().startswith(("{", "["))
    ):
        try:
            extracted = extract_json_api_facts(raw_bytes, doc.final_url, market_question=market_question)
            return (
                extracted.title,
                extracted.body_text,
                extracted.published_at,
                normalize_url(extracted.canonical_url or doc.final_url),
                extracted,
            )
        except ValueError:
            pass

    # 3. Statistical CSV dataset (ONS, IBGE, CPCB, etc.)
    if (
        "text/csv" in ct
        or "application/csv" in ct
        or lower_path.endswith(".csv")
    ):
        try:
            extracted = extract_csv_facts(raw_bytes, doc.final_url, market_question=market_question)
            return (
                extracted.title,
                extracted.body_text,
                extracted.published_at,
                normalize_url(extracted.canonical_url or doc.final_url),
                extracted,
            )
        except ValueError:
            pass

    # 4. HTML / text fallback using BeautifulSoup + JSON-LD
    soup = BeautifulSoup(doc.body, "html.parser")
    ld_title, ld_pub, ld_canon = _extract_json_ld_metadata(soup)

    canonical_url = ld_canon
    link_canon = soup.find("link", rel=lambda v: v and "canonical" in (v if isinstance(v, list) else [v]))
    if link_canon and link_canon.get("href"):
        canonical_url = urljoin(doc.final_url, str(link_canon["href"]))
    if not canonical_url:
        og_url = soup.find("meta", attrs={"property": "og:url"})
        if og_url and og_url.get("content"):
            canonical_url = urljoin(doc.final_url, str(og_url["content"]))
    canonical_url = normalize_url(canonical_url or doc.final_url)

    title = ld_title
    if not title:
        og_title = soup.find("meta", attrs={"property": "og:title"})
        if og_title and og_title.get("content"):
            title = str(og_title["content"]).strip()
    if not title and soup.title and soup.title.string:
        title = soup.title.string.strip()
    if not title:
        h1 = soup.find("h1")
        if h1:
            title = h1.get_text(" ", strip=True)
    title = title or doc.final_url

    published_candidates: List[Optional[str]] = [ld_pub]
    for attr_name, attr_val in (
        ("property", "article:published_time"),
        ("property", "og:published_time"),
        ("name", "pubdate"),
        ("name", "publish-date"),
        ("name", "date"),
        ("name", "DC.date.issued"),
        ("itemprop", "datePublished"),
    ):
        tag = soup.find("meta", attrs={attr_name: attr_val})
        if tag and tag.get("content"):
            published_candidates.append(str(tag["content"]))
    time_tag = soup.find("time")
    if time_tag:
        published_candidates.append(time_tag.get("datetime") or time_tag.get_text(" ", strip=True))
    if "last-modified" in doc.headers:
        published_candidates.append(doc.headers["last-modified"])

    for bad in soup(["script", "style", "noscript", "svg", "nav", "footer", "aside"]):
        bad.decompose()

    main_container = soup.find("article") or soup.find("main") or soup.body or soup
    raw_paragraphs = [
        re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
        for el in main_container.find_all(["h1", "h2", "p", "li"])
    ]
    raw_paragraphs = [p for p in raw_paragraphs if len(p) >= 20]
    if raw_paragraphs:
        body_text = "\n".join(raw_paragraphs)
    else:
        body_text = re.sub(r"\s+", " ", main_container.get_text(" ", strip=True)).strip()

    if not any(_normalize_timestamp(c) for c in published_candidates):
        iso_match = ISO_DATE_RE.search(body_text[:1500])
        if iso_match:
            published_candidates.append(iso_match.group(1))
        else:
            date_match = DATELINE_RE.search(body_text[:1500])
            if date_match:
                published_candidates.append(date_match.group(1))

    published_iso: Optional[str] = None
    for cand in published_candidates:
        norm = _normalize_timestamp(cand)
        if norm:
            published_iso = norm
            break

    return title, body_text, published_iso, canonical_url, None


def _extract_document_parts(doc: FetchedDocument) -> Tuple[str, str, Optional[str], str]:
    title, body_text, published_iso, canonical_url, _ = _extract_document_with_metadata(doc)
    return title, body_text, published_iso, canonical_url


def _split_sentences(text: str) -> List[str]:
    sentences: List[str] = []
    for block in text.splitlines():
        block = block.strip()
        if not block:
            continue
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", block)
        for part in parts:
            s = part.strip()
            if 30 <= len(s) <= 420:
                sentences.append(s)
            elif len(s) > 420:
                sentences.append(s[:400].rsplit(" ", 1)[0].strip())
    return sentences


def detect_stance(text: str) -> EvidenceStance:
    """Internal directional classification (used for cross-verification & netting guard only)."""
    lowered = text.lower()
    pos_hits = sum(1 for phrase in AFFIRMATIVE_SIGNALS if phrase in lowered)
    neg_hits = sum(1 for phrase in NEGATIVE_SIGNALS if phrase in lowered)

    if re.search(
        r"\b(?:not|never|no|without|failed to|declined to)\s+"
        r"(?:approve|approved|cut|launch|launched|enact|enacted|pass|passed|confirm|proceed|renew|renewed)\b",
        lowered,
    ):
        neg_hits += 2

    if neg_hits > pos_hits and neg_hits > 0:
        return EvidenceStance.SUPPORTS_NO
    if pos_hits > neg_hits and pos_hits > 0:
        return EvidenceStance.SUPPORTS_YES
    return EvidenceStance.NEUTRAL_CONTEXT


def _select_verbatim_quotes(
    body_text: str,
    market_keywords: Sequence[str],
    max_quotes: int = 3,
) -> Tuple[List[str], List[str], List[str]]:
    sentences = _split_sentences(body_text)
    if not sentences and body_text:
        fallback = body_text[:320].strip()
        sentences = [fallback] if fallback else []

    kw_set = set(market_keywords)
    scored: List[Tuple[float, str, List[str]]] = []

    for sent in sentences:
        if sent not in body_text:
            continue
        lowered = sent.lower()
        matched = [kw for kw in kw_set if re.search(rf"\b{re.escape(kw)}\b", lowered)]
        overlap_ratio = len(matched) / max(1, min(len(kw_set), 6))

        signal_bonus = 0.0
        if any(p in lowered for p in AFFIRMATIVE_SIGNALS) or any(p in lowered for p in NEGATIVE_SIGNALS):
            signal_bonus += 0.35
        if FACTUAL_ANCHOR_RE.search(sent):
            signal_bonus += 0.25
        if 60 <= len(sent) <= 280:
            signal_bonus += 0.10

        score = overlap_ratio * 0.65 + signal_bonus
        scored.append((score, sent, matched))

    scored.sort(key=lambda item: item[0], reverse=True)

    quotes: List[str] = []
    matched_union: Set[str] = set()
    numeric_claims: List[str] = []

    for score, sent, matched in scored:
        if len(quotes) >= max_quotes:
            break
        if score <= 0.05 and quotes:
            continue
        quotes.append(sent)
        matched_union.update(matched)
        for m in FACTUAL_ANCHOR_RE.findall(sent):
            val = m.strip()
            if val and val not in numeric_claims:
                numeric_claims.append(val)

    return quotes, sorted(matched_union), numeric_claims


class PrimarySourceMiner:
    """Collects and parses verifiable primary-source evidence for Delphi markets."""

    def __init__(
        self,
        fetcher: Optional[FetchFn] = None,
        timeout_seconds: float = 15.0,
        extra_allowed_domains: Optional[Iterable[str]] = None,
        judge_fetch_fn: Optional[JudgeFetchFn] = None,
        run_live_judge_check: bool = False,
    ) -> None:
        self._fetcher: FetchFn = fetcher or default_http_fetch
        self._timeout = timeout_seconds
        self._extra_allowed_domains: Set[str] = set(extra_allowed_domains or [])
        self._judge_fetch_fn: Optional[JudgeFetchFn] = judge_fetch_fn
        self._run_live_judge_check: bool = run_live_judge_check
        self.rejected_urls: List[Tuple[str, str]] = []
        self.judge_fetch_reports: Dict[str, JudgeFetchReport] = {}

    def check_judge_fetch(
        self,
        url: str,
        timeout_s: Optional[float] = None,
        client: Optional[httpx.Client] = None,
    ) -> JudgeFetchReport:
        """Run the Delphi judge plain-HTTP GET readability simulator on a URL."""
        t = timeout_s if timeout_s is not None else self._timeout
        if self._judge_fetch_fn is not None and client is None:
            report = self._judge_fetch_fn(url, t)
        else:
            report = simulate_judge_basic_fetch(url, timeout_s=t, client=client)
        self.judge_fetch_reports[url] = report
        return report

    def _evaluate_judge_readability(self, url: str, doc: FetchedDocument) -> JudgeFetchReport:
        if self._judge_fetch_fn is not None:
            report = self._judge_fetch_fn(doc.final_url or url, self._timeout)
        elif self._run_live_judge_check:
            report = simulate_judge_basic_fetch(doc.final_url or url, timeout_s=self._timeout)
        else:
            report = analyze_judge_fetch_response(
                url=url,
                final_url=doc.final_url or url,
                status_code=doc.status_code,
                content_type=doc.content_type,
                body_bytes=doc.content_bytes,
                headers=doc.headers,
            )
        self.judge_fetch_reports[url] = report
        return report

    def _market_allowed_domains(self, market: Market) -> Set[str]:
        allowed = set(self._extra_allowed_domains)
        for url in extract_urls_from_text(f"{market.data_sources} {market.resolution_criteria}"):
            parsed = urlparse(url)
            if parsed.netloc:
                root = extract_root_domain(parsed.netloc)
                if root not in PROHIBITED_PREDICTION_MARKET_DOMAINS and root not in REJECTED_SECONDARY_DOMAINS:
                    allowed.add(parsed.netloc)
        return allowed

    def collect_for_market(
        self,
        market: Market,
        candidate_urls: Optional[Sequence[str]] = None,
    ) -> List[EvidenceCandidate]:
        """Mine primary-source URLs for a Delphi market, rejecting rumors & prediction-market odds."""
        urls_to_check: List[str] = []
        seen_urls: Set[str] = set()

        extracted_data_source_urls = extract_urls_from_text(market.data_sources)
        for raw_url in list(candidate_urls or []) + list(market.seed_urls) + extracted_data_source_urls:
            if not raw_url:
                continue
            norm = normalize_url(raw_url)
            if norm not in seen_urls:
                seen_urls.add(norm)
                urls_to_check.append(raw_url)

        allowed_domains = self._market_allowed_domains(market)
        keywords = _extract_keywords(
            f"{market.question} {market.resolution_criteria} {market.data_sources} {' '.join(market.tags)}"
        )
        candidates: List[EvidenceCandidate] = []

        for url in urls_to_check:
            assessment = assess_primary_source(url, allowed_extra_domains=allowed_domains)
            if not assessment.accepted:
                self.rejected_urls.append((url, assessment.rejection_reason or "Rejected source"))
                continue

            try:
                doc = self._fetcher(url, self._timeout)
            except Exception as exc:
                self.rejected_urls.append((url, f"Fetch error: {exc}"))
                continue

            has_payload = bool(doc.body.strip()) or bool(doc.raw_bytes)
            if doc.status_code >= 400 or not has_payload:
                self._evaluate_judge_readability(url, doc)
                self.rejected_urls.append((url, f"HTTP {doc.status_code} or empty body"))
                continue

            final_assessment = assess_primary_source(doc.final_url, allowed_extra_domains=allowed_domains)
            if not final_assessment.accepted:
                self.rejected_urls.append(
                    (url, f"Redirected to rejected domain: {final_assessment.rejection_reason}")
                )
                continue

            judge_report = self._evaluate_judge_readability(url, doc)

            try:
                title, body_text, published_at, canonical_url, extracted = _extract_document_with_metadata(
                    doc,
                    market_question=market.question,
                )
            except Exception as exc:
                self.rejected_urls.append((url, f"Primary extraction error: {exc}"))
                continue

            if not body_text or len(body_text) < 40:
                self.rejected_urls.append((url, "Insufficient extractable text body"))
                continue

            quotes, matched_kws, numeric_claims = _select_verbatim_quotes(body_text, keywords, max_quotes=3)
            if not quotes:
                self.rejected_urls.append((url, "No verifiable verbatim quote extracted"))
                continue

            primary_quote = quotes[0]
            quote_verified = primary_quote in body_text
            stance = detect_stance(f"{title}. {' '.join(quotes)}")
            content_hash = hashlib.sha256(f"{canonical_url}|{primary_quote}".encode("utf-8")).hexdigest()

            summary = f"[{final_assessment.root_domain}] {title} — \"{primary_quote}\""
            raw_sha256 = (
                extracted.content_sha256
                if extracted is not None and extracted.content_sha256
                else hashlib.sha256(doc.content_bytes).hexdigest()
            )

            candidates.append(
                EvidenceCandidate(
                    market_address=market.address,
                    source_url=doc.final_url,
                    canonical_url=canonical_url,
                    domain=final_assessment.domain,
                    root_domain=final_assessment.root_domain,
                    source_tier=final_assessment.tier,
                    authority_score=final_assessment.authority_score,
                    title=title,
                    published_at=published_at,
                    fetched_at=utc_now_iso(),
                    verbatim_quote=primary_quote,
                    supporting_quotes=quotes[1:],
                    summary=summary,
                    stance=stance,
                    matched_keywords=matched_kws,
                    numeric_claims=numeric_claims,
                    quote_verified_in_body=quote_verified,
                    content_hash=content_hash,
                    http_status=doc.status_code,
                    raw_metadata={
                        "content_type": doc.content_type,
                        "original_url": url,
                        "keyword_count": len(matched_kws),
                        "doc_type": extracted.doc_type if extracted is not None else "html",
                        "extractor": extracted.extractor if extracted is not None else "html_bs4",
                        "structured_facts": list(extracted.structured_facts) if extracted is not None else [],
                        "tables_count": len(extracted.tables) if extracted is not None else 0,
                        "page_count": extracted.page_count if extracted is not None else 1,
                        "total_pages": extracted.total_pages if extracted is not None else 1,
                        "content_sha256": raw_sha256,
                        "judge_can_read": judge_report.judge_can_read,
                        "needs_attachment": judge_report.needs_attachment,
                        "judge_fetch_report": judge_report.to_dict(),
                    },
                )
            )

        return candidates
