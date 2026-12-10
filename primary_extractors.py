"""Primary-source document extractors and Delphi Judge plain-HTTP fetch simulator.

Provides structured, verbatim primary-source ingestion beyond basic HTML scraping:
- `extract_pdf_text`: Extracts page-numbered text, PDF creation/modification UTC
  metadata, and numeric tables using PyMuPDF (`pymupdf`/`fitz`) with `pypdf` fallback.
- `extract_json_api_facts`: Structured extractor tailored to official JSON endpoints
  (Node.js `dist/index.json`, GitHub `/releases` & `/pulls`, IBGE SIDRA / Agregados v3,
  and parliamentary/government OData APIs) with generic JSON fallback.
- `extract_csv_facts`: Delimiter-aware statistical CSV parser supporting preamble
  metadata (e.g., ONS, IBGE, CPCB) and latest/keyword-matched time-series rows.
- `simulate_judge_basic_fetch`: Simulates the official Delphi judge constraint
  ("no browser, no search — one plain HTTP GET") to detect HTTP 401/403/429/5xx,
  Cloudflare/CAPTCHA challenges, JS-only SPA shells (<250 readable chars), login
  walls, and paywalls, setting `judge_can_read` and `needs_attachment`.
"""

from __future__ import annotations

import csv
import email.utils
import hashlib
import io
import json
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from .models import parse_iso_utc

try:
    import pymupdf as _pymupdf  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    try:
        import fitz as _pymupdf  # type: ignore[import-not-found]
    except ImportError:
        _pymupdf = None

try:
    import pypdf as _pypdf  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    _pypdf = None


DEFAULT_JUDGE_USER_AGENT = (
    "DelphiEvidenceMiner/1.0 (+https://competition.delphi.fyi; judge-fetch-simulator)"
)
JUDGE_MAX_PDF_PAGES = 20
JUDGE_MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB official Delphi limit
MIN_READABLE_HTML_CHARS = 250
MIN_READABLE_PDF_CHARS = 80
MIN_READABLE_DATA_CHARS = 20

_STOPWORDS: Set[str] = {
    "a", "an", "and", "are", "as", "at", "be", "before", "between", "by",
    "can", "did", "do", "does", "for", "from", "had", "has", "have", "in",
    "into", "is", "it", "its", "may", "might", "more", "of", "on", "or",
    "over", "that", "the", "their", "them", "there", "these", "this", "to",
    "under", "was", "were", "what", "when", "where", "which", "who", "will",
    "with", "would", "yes", "no", "than", "any", "all", "about", "after",
}

_PDF_DATE_RE = re.compile(
    r"^(?:D:)?(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?"
    r"(?:([Zz])|([+-])(\d{2})'?(\d{2})?'?)?$"
)

_ISO_DATE_IN_TEXT_RE = re.compile(
    r"\b(202[0-9]-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?)\b"
)

_DMY_DATE_RE = re.compile(r"\b(\d{1,2})[-/](\d{1,2})[-/](202[0-9])\b")

_DATELINE_RE = re.compile(
    r"\b((?:January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan\.?|Feb\.?|Mar\.?|Apr\.?|Jun\.?|Jul\.?|Aug\.?|Sep\.?|Sept\.?|Oct\.?|Nov\.?|Dec\.?)"
    r"\s+\d{1,2},?\s+202[0-9])\b"
)

_VERSION_TAG_RE = re.compile(
    r"\b(?:v(\d+\.\d+(?:\.\d+)?(?:-[a-zA-Z0-9._-]+)?)|(\d+\.\d+\.\d+(?:-[a-zA-Z0-9._-]+)?))\b",
    re.IGNORECASE,
)


def _extract_version_tags(text: str) -> List[str]:
    """Extract explicit version tags like `v26.14.0`, `v1.4`, or `26.14.0` without matching plain decimals."""
    found: List[str] = []
    seen: Set[str] = set()
    for match in _VERSION_TAG_RE.finditer(text or ""):
        ver = (match.group(1) or match.group(2) or "").strip()
        if ver and ver.lower() not in seen:
            seen.add(ver.lower())
            found.append(ver)
    return found


def _clean_inline_str(val: Any, limit: int = 140) -> str:
    return re.sub(r"\s+", " ", str(val)).strip()[:limit]

_NUMERIC_CELL_RE = re.compile(
    r"(?:^|\s)[+-]?\d+(?:[.,]\d+)*(?:\s*(?:%|bps|pp|mt|kt|mmt|gbp|usd|brl|inr|µg/m3|ug/m3|mg/m3|aqi))?(?:$|\s)",
    re.IGNORECASE,
)

_CLOUDFLARE_CHALLENGE_MARKERS: Tuple[str, ...] = (
    "just a moment...",
    "checking your browser before accessing",
    "cf-browser-verification",
    "cf-challenge-running",
    "cdn-cgi/challenge-platform",
    "challenges.cloudflare.com/turnstile",
    "attention required! | cloudflare",
    "enable javascript and cookies to continue",
    "ray id:",
    "error 1010",
    "error 1020",
    "g-recaptcha",
    "hcaptcha.com",
    "verify you are human",
    "are you a robot",
    "bot protection",
    "ddos-guard",
    "incapsula incident id",
    "_incapsula_resource",
    "access denied - sucuri",
    "akamai ghost",
)

_LOGIN_WALL_MARKERS: Tuple[str, ...] = (
    "sign in to continue",
    "log in to continue",
    "login to continue",
    "please log in",
    "please sign in",
    "sign in to view",
    "log in to view",
    "login required",
    "authentication required",
    "you must be logged in",
    "access restricted to registered users",
)

_PAYWALL_MARKERS: Tuple[str, ...] = (
    "subscribe to read",
    "subscribe to continue",
    "subscription required",
    "this content is for subscribers",
    "already a subscriber",
    "unlock this article",
    "you have reached your article limit",
    "you have reached your limit of free articles",
    "create a free account to continue reading",
    "register to continue reading",
    "members-only content",
    "become a member to read",
    "paywall-container",
    "piano-paywall",
)

_HARD_PAYWALL_DOMAINS: Set[str] = {
    "wsj.com",
    "ft.com",
    "bloomberg.com",
    "economist.com",
    "ceicdata.com",
    "statista.com",
}

_SPA_ROOT_ATTR_RE = re.compile(
    r"""(?:id=["'](?:root|app|__next|__nuxt|svelte|gatsby-focus-wrapper)["']|data-reactroot|ng-app\b)""",
    re.IGNORECASE,
)

_JS_REQUIRED_MARKERS: Tuple[str, ...] = (
    "you need to enable javascript",
    "please enable javascript",
    "javascript is required",
    "requires javascript to run",
    "enable javascript to view",
    "this app works best with javascript enabled",
    "your browser does not support javascript",
)


@dataclass(slots=True)
class ExtractedDocument:
    """Normalized factual extraction returned by PDF, JSON API, or CSV extractors."""

    doc_type: str  # "pdf" | "json" | "csv" | "html" | "text"
    title: str
    body_text: str
    published_at: Optional[str] = None
    canonical_url: str = ""
    page_count: int = 1
    total_pages: int = 1
    pages: List[str] = field(default_factory=list)
    tables: List[List[List[str]]] = field(default_factory=list)
    structured_facts: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    extractor: str = ""
    content_sha256: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class JudgeFetchReport:
    """Result of simulating the Delphi judge's single plain-HTTP GET fetch."""

    url: str
    final_url: str
    judge_can_read: bool
    needs_attachment: bool
    http_status: int
    content_type: str
    readable_chars: int
    reason: str
    title: str = ""
    detected_barriers: List[str] = field(default_factory=list)
    elapsed_ms: float = 0.0
    is_pdf: bool = False
    is_json: bool = False
    is_csv: bool = False
    content_bytes: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Timestamp, Text & Keyword Utilities
# ---------------------------------------------------------------------------


def parse_pdf_date(raw_date: Optional[str]) -> Optional[str]:
    """Parse PDF ISO-32000 date strings (`D:YYYYMMDDHHmmSSOHH'mm'`) into ISO-8601 UTC."""
    if not raw_date or not isinstance(raw_date, str):
        return None
    cleaned = raw_date.strip()
    if not cleaned:
        return None

    m = _PDF_DATE_RE.match(cleaned)
    if m:
        year = int(m.group(1))
        month = int(m.group(2) or 1)
        day = int(m.group(3) or 1)
        hour = int(m.group(4) or 0)
        minute = int(m.group(5) or 0)
        second = int(m.group(6) or 0)
        sign = m.group(8)
        off_h = int(m.group(9) or 0)
        off_m = int(m.group(10) or 0)
        try:
            if sign in {"+", "-"}:
                delta = timedelta(hours=off_h, minutes=off_m)
                tz = timezone(delta if sign == "+" else -delta)
            else:
                tz = timezone.utc
            dt = datetime(year, month, day, hour, minute, second, tzinfo=tz).astimezone(timezone.utc)
            return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        except ValueError:
            return None

    return _normalize_timestamp_utc(cleaned)


def _normalize_timestamp_utc(raw_ts: Optional[str]) -> Optional[str]:
    """Normalize ISO-8601, RFC-2822, DD-MM-YYYY, or common text dates into UTC ISO-8601."""
    if not raw_ts or not isinstance(raw_ts, str):
        return None
    cleaned = raw_ts.strip()
    if not cleaned:
        return None

    dt = parse_iso_utc(cleaned)
    if dt is not None:
        return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")

    try:
        parsed_rfc = email.utils.parsedate_to_datetime(cleaned)
        if parsed_rfc is not None:
            if parsed_rfc.tzinfo is None:
                parsed_rfc = parsed_rfc.replace(tzinfo=timezone.utc)
            return parsed_rfc.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError):
        pass

    # Handle abbreviated months with dots (e.g. "Dec. 10, 2026")
    no_dot = re.sub(r"\b(Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.", r"\1", cleaned)
    no_dot = no_dot.replace("Sept.", "Sep").replace("Sept ", "Sep ")
    dt = parse_iso_utc(no_dot)
    if dt is not None:
        return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")

    # Handle DD-MM-YYYY or DD/MM/YYYY (common in ONS / IBGE / Indian gov reports)
    dmy = _DMY_DATE_RE.fullmatch(cleaned)
    if dmy:
        d_val, m_val, y_val = int(dmy.group(1)), int(dmy.group(2)), int(dmy.group(3))
        if 1 <= m_val <= 12 and 1 <= d_val <= 31:
            try:
                return datetime(y_val, m_val, d_val, tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
            except ValueError:
                pass

    return None


def _extract_date_from_text(text: str) -> Optional[str]:
    """Find the first plausible date/timestamp inside document preamble text."""
    snippet = text[:2500]
    m_iso = _ISO_DATE_IN_TEXT_RE.search(snippet)
    if m_iso:
        ts = _normalize_timestamp_utc(m_iso.group(1))
        if ts:
            return ts
    m_dl = _DATELINE_RE.search(snippet)
    if m_dl:
        ts = _normalize_timestamp_utc(m_dl.group(1))
        if ts:
            return ts
    m_dmy = _DMY_DATE_RE.search(snippet)
    if m_dmy:
        ts = _normalize_timestamp_utc(m_dmy.group(0))
        if ts:
            return ts
    return None


def _decode_bytes(raw: bytes) -> str:
    """Decode raw bytes cleanly, trying UTF-8 (with BOM) before Latin-1/CP1252."""
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_question_keywords(question: str) -> List[str]:
    if not question:
        return []
    tokens = re.findall(r"[a-zA-Z0-9][a-zA-Z0-9._%-]{1,}", question.lower())
    out: List[str] = []
    seen: Set[str] = set()
    for tok in tokens:
        cleaned = tok.strip(".,;:!?()[]{}\"'")
        if len(cleaned) < 2 or cleaned in _STOPWORDS:
            continue
        if cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def _score_text_relevance(text: str, keywords: Sequence[str]) -> float:
    if not keywords or not text:
        return 0.0
    lowered = text.lower()
    hits = sum(1 for kw in keywords if kw in lowered)
    return hits / max(1, min(len(keywords), 8))


def _url_basename(url: str, fallback: str) -> str:
    if not url:
        return fallback
    path = urlparse(url).path.rstrip("/")
    name = path.rsplit("/", 1)[-1] if "/" in path else path
    return name or fallback


def _extract_text_table_rows(page_text: str) -> List[List[str]]:
    """Detect structured multi-column numeric rows from plain extracted PDF text."""
    rows: List[List[str]] = []
    for raw_line in page_text.splitlines():
        line = raw_line.strip()
        if len(line) < 6 or len(line) > 260:
            continue

        cells: List[str] = []
        if "|" in line:
            cells = [c.strip() for c in line.split("|") if c.strip()]
        elif "\t" in line:
            cells = [c.strip() for c in line.split("\t") if c.strip()]
        elif re.search(r"\s{2,}", line):
            cells = [c.strip() for c in re.split(r"\s{2,}", line) if c.strip()]

        if len(cells) >= 2 and any(_NUMERIC_CELL_RE.search(c) for c in cells):
            rows.append(cells)
    return rows


# ---------------------------------------------------------------------------
# 1. PDF Primary-Source Extractor (`pymupdf`/`fitz` + `pypdf` fallback)
# ---------------------------------------------------------------------------


def extract_pdf_text(
    pdf_bytes: bytes,
    max_pages: int = JUDGE_MAX_PDF_PAGES,
    *,
    url: str = "",
    prefer_pypdf: bool = False,
    extract_tables: bool = True,
) -> ExtractedDocument:
    """Extract page-numbered text, UTC metadata dates, and numeric tables from a PDF.

    Uses PyMuPDF (`pymupdf`/`fitz`) as primary backend with automatic fallback to `pypdf`.
    Strictly caps extraction at `max_pages` (default 20, matching Delphi's judge limit).
    """
    if not pdf_bytes:
        raise ValueError("Empty PDF bytes provided")
    if max_pages < 1:
        raise ValueError("max_pages must be >= 1")

    content_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
    pages_text: List[str] = []
    tables: List[List[List[str]]] = []
    meta_dict: Dict[str, Any] = {}
    total_pages = 0
    extractor_used = ""
    last_error: Optional[Exception] = None

    use_pymupdf_first = (_pymupdf is not None) and (not prefer_pypdf)

    if use_pymupdf_first:
        try:
            doc = _pymupdf.open(stream=pdf_bytes, filetype="pdf")
            try:
                total_pages = len(doc)
                pages_to_read = min(total_pages, max_pages)
                raw_meta = doc.metadata or {}
                meta_dict = {
                    "title": str(raw_meta.get("title") or "").strip(),
                    "author": str(raw_meta.get("author") or "").strip(),
                    "subject": str(raw_meta.get("subject") or "").strip(),
                    "creator": str(raw_meta.get("creator") or "").strip(),
                    "producer": str(raw_meta.get("producer") or "").strip(),
                    "creation_date_raw": str(raw_meta.get("creationDate") or "").strip(),
                    "mod_date_raw": str(raw_meta.get("modDate") or "").strip(),
                }
                for idx in range(pages_to_read):
                    page = doc[idx]
                    raw_text = page.get_text("text") or ""
                    clean_lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw_text.splitlines()]
                    clean_page = "\n".join(ln for ln in clean_lines if ln).strip()
                    pages_text.append(clean_page)

                    seen_table_rows: Set[Tuple[str, ...]] = set()
                    if extract_tables:
                        has_vector_lines = False
                        if hasattr(page, "get_drawings"):
                            try:
                                has_vector_lines = len(page.get_drawings()) > 0
                            except Exception:
                                has_vector_lines = False

                        if has_vector_lines and hasattr(page, "find_tables"):
                            try:
                                found = page.find_tables()
                                for tbl in getattr(found, "tables", []) or []:
                                    extracted = tbl.extract() or []
                                    cleaned_tbl: List[List[str]] = []
                                    for row in extracted:
                                        cleaned_row = [
                                            re.sub(r"\s+", " ", str(cell or "")).strip()
                                            for cell in row
                                        ]
                                        if sum(1 for c in cleaned_row if c) >= 2:
                                            cleaned_tbl.append(cleaned_row)
                                            seen_table_rows.add(tuple(cleaned_row))
                                    if cleaned_tbl and any(
                                        _NUMERIC_CELL_RE.search(cell)
                                        for row in cleaned_tbl
                                        for cell in row
                                    ):
                                        tables.append(cleaned_tbl)
                            except Exception:
                                pass

                        text_rows = [
                            r for r in _extract_text_table_rows(raw_text) if tuple(r) not in seen_table_rows
                        ]
                        if text_rows:
                            tables.append(text_rows)

                extractor_used = "pymupdf"
            finally:
                doc.close()
        except Exception as exc:
            last_error = exc
            pages_text = []
            tables = []
            meta_dict = {}

    if not extractor_used and _pypdf is not None:
        try:
            reader = _pypdf.PdfReader(io.BytesIO(pdf_bytes))
            total_pages = len(reader.pages)
            pages_to_read = min(total_pages, max_pages)
            raw_meta = reader.metadata or {}
            meta_dict = {
                "title": str(raw_meta.get("/Title") or "").strip(),
                "author": str(raw_meta.get("/Author") or "").strip(),
                "subject": str(raw_meta.get("/Subject") or "").strip(),
                "creator": str(raw_meta.get("/Creator") or "").strip(),
                "producer": str(raw_meta.get("/Producer") or "").strip(),
                "creation_date_raw": str(raw_meta.get("/CreationDate") or "").strip(),
                "mod_date_raw": str(raw_meta.get("/ModDate") or "").strip(),
            }
            for idx in range(pages_to_read):
                raw_text = reader.pages[idx].extract_text() or ""
                clean_lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw_text.splitlines()]
                clean_page = "\n".join(ln for ln in clean_lines if ln).strip()
                pages_text.append(clean_page)

                if extract_tables:
                    text_rows = _extract_text_table_rows(raw_text)
                    if text_rows:
                        tables.append(text_rows)

            extractor_used = "pypdf"
        except Exception as exc:
            last_error = exc

    if not extractor_used:
        raise ValueError(f"Failed to parse PDF document with PyMuPDF/pypdf: {last_error}")

    creation_utc = parse_pdf_date(meta_dict.get("creation_date_raw"))
    mod_utc = parse_pdf_date(meta_dict.get("mod_date_raw"))
    meta_dict["creation_date_utc"] = creation_utc
    meta_dict["mod_date_utc"] = mod_utc
    meta_dict["byte_size"] = len(pdf_bytes)
    meta_dict["exceeds_judge_20_page_limit"] = total_pages > JUDGE_MAX_PDF_PAGES
    meta_dict["exceeds_judge_10mb_limit"] = len(pdf_bytes) > JUDGE_MAX_FILE_BYTES
    meta_dict["table_count"] = len(tables)

    numbered_blocks: List[str] = []
    for i, p_text in enumerate(pages_text, start=1):
        if p_text:
            numbered_blocks.append(f"[Page {i}]\n{p_text}")
        else:
            numbered_blocks.append(f"[Page {i}]\n(no extractable text on page {i})")

    if total_pages > len(pages_text):
        numbered_blocks.append(
            f"[Truncated: extracted {len(pages_text)} of {total_pages} pages (max_pages={max_pages})]"
        )

    body_text = "\n\n".join(numbered_blocks).strip()

    # Determine best UTC publication date
    published_at = mod_utc or creation_utc
    if not published_at and pages_text:
        published_at = _extract_date_from_text("\n".join(pages_text[:2]))

    # Determine best document title
    title = meta_dict.get("title") or ""
    if not title and pages_text:
        for line in pages_text[0].splitlines():
            cand = line.strip()
            if 8 <= len(cand) <= 180 and not cand.startswith("[Page "):
                title = cand
                break
    title = title or _url_basename(url, "Official PDF Document")

    structured_facts: List[str] = [
        f"PDF Document: {title} ({total_pages} pages total, {len(pages_text)} extracted via {extractor_used})."
    ]
    if creation_utc:
        structured_facts.append(f"PDF Creation Date (UTC): {creation_utc}")
    if mod_utc and mod_utc != creation_utc:
        structured_facts.append(f"PDF Modification Date (UTC): {mod_utc}")
    if meta_dict.get("author"):
        structured_facts.append(f"PDF Author/Issuer: {meta_dict['author']}")

    rows_added = 0
    for tbl in tables:
        for row in tbl:
            if rows_added >= 25:
                break
            non_empty = [c for c in row if c]
            if len(non_empty) >= 2:
                structured_facts.append("Table row: " + " | ".join(non_empty))
                rows_added += 1
        if rows_added >= 25:
            break

    return ExtractedDocument(
        doc_type="pdf",
        title=title,
        body_text=body_text,
        published_at=published_at,
        canonical_url=url,
        page_count=len(pages_text),
        total_pages=total_pages,
        pages=pages_text,
        tables=tables,
        structured_facts=structured_facts,
        metadata=meta_dict,
        extractor=extractor_used,
        content_sha256=content_sha256,
    )


# ---------------------------------------------------------------------------
# 2. Official JSON API Facts Extractor
# ---------------------------------------------------------------------------


def _extract_nodejs_dist_facts(
    data: List[Dict[str, Any]],
    url: str,
    market_question: str,
    content_sha256: str,
) -> ExtractedDocument:
    """Extract exact version tags, dates, LTS flags, and query-version checks from Node.js dist index."""
    valid_items = [item for item in data if isinstance(item, dict) and item.get("version")]
    total_count = len(valid_items)
    latest = valid_items[0] if valid_items else {}

    latest_ver = str(latest.get("version") or "unknown")
    latest_date = str(latest.get("date") or "")
    latest_lts = latest.get("lts", False)
    published_at = _normalize_timestamp_utc(latest_date)

    # Track latest release per major branch (e.g. v26, v24, v22)
    latest_by_major: Dict[str, Dict[str, Any]] = {}
    version_index: Dict[str, Dict[str, Any]] = {}
    for item in valid_items:
        ver = str(item.get("version", "")).strip()
        norm_ver = ver.lower()
        version_index[norm_ver] = item
        version_index[norm_ver.lstrip("v")] = item
        major_match = re.match(r"^(v?\d+)\.", norm_ver)
        if major_match:
            major_key = major_match.group(1)
            if not major_key.startswith("v"):
                major_key = "v" + major_key
            if major_key not in latest_by_major:
                latest_by_major[major_key] = item

    facts: List[str] = [
        f"Official Node.js release index ({url}) lists {total_count} releases; "
        f"latest published release is {latest_ver} dated {latest_date or 'unknown'} (lts={latest_lts})."
    ]

    # Check every version mentioned in the market question
    for raw_v in _extract_version_tags(market_question):
        canon_v = f"v{raw_v}"
        hit = version_index.get(canon_v.lower())
        if hit:
            facts.append(
                f"Release {hit.get('version')} is PRESENT in nodejs.org/dist/index.json "
                f"with date={hit.get('date')}, lts={hit.get('lts', False)}, "
                f"npm={hit.get('npm', 'n/a')}, v8={hit.get('v8', 'n/a')}."
            )
        else:
            major_key = "v" + raw_v.split(".", 1)[0]
            major_latest = latest_by_major.get(major_key)
            if major_latest:
                facts.append(
                    f"Release {canon_v} is NOT listed in nodejs.org/dist/index.json; "
                    f"latest release in the {major_key}.x line is {major_latest.get('version')} "
                    f"dated {major_latest.get('date')} (lts={major_latest.get('lts', False)})."
                )
            else:
                facts.append(
                    f"Release {canon_v} is NOT listed in nodejs.org/dist/index.json "
                    f"(latest overall release is {latest_ver} dated {latest_date})."
                )

    for major_key in list(latest_by_major.keys())[:4]:
        m_item = latest_by_major[major_key]
        facts.append(
            f"Latest {major_key}.x release: version={m_item.get('version')}, "
            f"date={m_item.get('date')}, lts={m_item.get('lts', False)}, npm={m_item.get('npm', 'n/a')}."
        )

    recent_lines: List[str] = []
    for item in valid_items[:6]:
        recent_lines.append(
            f"- version={item.get('version')} | date={item.get('date')} | lts={item.get('lts', False)} | "
            f"npm={item.get('npm', 'n/a')} | openssl={item.get('openssl', 'n/a')}"
        )

    body_text = "\n".join(facts + ["Recent Node.js releases:"] + recent_lines)
    return ExtractedDocument(
        doc_type="json",
        title=f"Node.js Official Distribution Index (latest {latest_ver}, {latest_date})",
        body_text=body_text,
        published_at=published_at,
        canonical_url=url,
        structured_facts=facts,
        metadata={
            "endpoint_kind": "nodejs_dist_index",
            "total_releases": total_count,
            "latest_version": latest_ver,
            "latest_date": latest_date,
            "latest_lts": latest_lts,
        },
        extractor="json_api:nodejs_dist_index",
        content_sha256=content_sha256,
    )


def _extract_github_releases_facts(
    data: Any,
    url: str,
    market_question: str,
    content_sha256: str,
) -> ExtractedDocument:
    """Extract exact tags, timestamps, prerelease flags, and verbatim bodies from GitHub Releases API."""
    keywords = _extract_question_keywords(market_question)
    is_single = isinstance(data, dict)
    releases: List[Dict[str, Any]] = [data] if is_single else [x for x in data if isinstance(x, dict)]

    if is_single and releases:
        rel = releases[0]
        tag = str(rel.get("tag_name") or "").strip()
        name = str(rel.get("name") or tag or url).strip()
        pub_raw = rel.get("published_at") or rel.get("created_at")
        published_at = _normalize_timestamp_utc(str(pub_raw) if pub_raw else None)
        canonical = str(rel.get("html_url") or url).strip()
        prerelease = bool(rel.get("prerelease", False))
        draft = bool(rel.get("draft", False))
        assets = rel.get("assets") if isinstance(rel.get("assets"), list) else []
        raw_body = re.sub(r"\s+", " ", str(rel.get("body") or "")).strip()

        facts = [
            f"GitHub Release {tag or name} (name='{name}', published_at={published_at or pub_raw or 'unknown'}, "
            f"prerelease={prerelease}, draft={draft}, assets={len(assets)}, url={canonical})."
        ]
        if rel.get("target_commitish"):
            facts.append(f"Target commitish: {rel['target_commitish']}")

        body_parts: List[str] = []
        if raw_body:
            body_parts.append(raw_body)
        body_parts.extend(facts)

        return ExtractedDocument(
            doc_type="json",
            title=name,
            body_text="\n".join(body_parts).strip(),
            published_at=published_at,
            canonical_url=canonical,
            structured_facts=facts,
            metadata={
                "endpoint_kind": "github_release_single",
                "tag_name": tag,
                "prerelease": prerelease,
                "draft": draft,
                "assets_count": len(assets),
            },
            extractor="json_api:github_releases",
            content_sha256=content_sha256,
        )

    # List of GitHub releases
    total = len(releases)
    non_draft = [r for r in releases if not r.get("draft")]
    stable = [r for r in non_draft if not r.get("prerelease")]
    latest_any = non_draft[0] if non_draft else (releases[0] if releases else {})
    latest_stable = stable[0] if stable else latest_any

    pub_raw = latest_any.get("published_at") or latest_any.get("created_at")
    published_at = _normalize_timestamp_utc(str(pub_raw) if pub_raw else None)

    facts = [
        f"GitHub Releases endpoint ({url}) returned {total} releases "
        f"({len(stable)} stable, {len(non_draft) - len(stable)} prereleases). "
        f"Latest release tag is {latest_any.get('tag_name', 'none')} "
        f"(published_at={latest_any.get('published_at') or latest_any.get('created_at') or 'unknown'}, "
        f"prerelease={bool(latest_any.get('prerelease', False))})."
    ]
    if latest_stable and latest_stable is not latest_any:
        facts.append(
            f"Latest stable GitHub release is {latest_stable.get('tag_name')} "
            f"(published_at={latest_stable.get('published_at') or latest_stable.get('created_at')})."
        )

    # Check any version tags referenced in market_question
    tag_map = {str(r.get("tag_name") or "").lower().lstrip("v"): r for r in releases if r.get("tag_name")}
    for raw_v in _extract_version_tags(market_question):
        v_clean = raw_v.lower()
        if v_clean in tag_map:
            hit = tag_map[v_clean]
            facts.append(
                f"Tag {hit.get('tag_name')} is PRESENT on GitHub Releases: "
                f"published_at={hit.get('published_at')}, prerelease={bool(hit.get('prerelease', False))}, "
                f"html_url={hit.get('html_url', '')}."
            )
        else:
            facts.append(
                f"Tag v{v_clean} is NOT present in the {total} fetched GitHub releases "
                f"(latest tag is {latest_any.get('tag_name', 'none')})."
            )

    scored = sorted(
        releases,
        key=lambda r: (
            _score_text_relevance(
                f"{r.get('tag_name', '')} {r.get('name', '')} {r.get('body', '')}",
                keywords,
            ),
            str(r.get("published_at") or r.get("created_at") or ""),
        ),
        reverse=True,
    )

    detail_lines: List[str] = []
    for rel in scored[:6]:
        snippet = re.sub(r"\s+", " ", str(rel.get("body") or "")).strip()[:220]
        line = (
            f"Release {rel.get('tag_name')} ({rel.get('name') or rel.get('tag_name')}): "
            f"published_at={rel.get('published_at') or rel.get('created_at')}, "
            f"prerelease={bool(rel.get('prerelease', False))}, url={rel.get('html_url') or url}"
        )
        if snippet:
            line += f" — {snippet}"
        detail_lines.append(line)

    body_text = "\n".join(facts + detail_lines)
    title = f"GitHub Releases ({latest_any.get('tag_name', 'latest')}, {total} listed)"
    return ExtractedDocument(
        doc_type="json",
        title=title,
        body_text=body_text,
        published_at=published_at,
        canonical_url=str(latest_any.get("html_url") or url),
        structured_facts=facts,
        metadata={
            "endpoint_kind": "github_releases_list",
            "total_releases": total,
            "stable_releases": len(stable),
            "latest_tag": latest_any.get("tag_name"),
        },
        extractor="json_api:github_releases",
        content_sha256=content_sha256,
    )


def _extract_github_pulls_facts(
    data: Any,
    url: str,
    market_question: str,
    content_sha256: str,
) -> ExtractedDocument:
    """Extract PR counts, merge states, and ISO timestamps from GitHub Pull Requests API."""
    keywords = _extract_question_keywords(market_question)
    is_single = isinstance(data, dict)
    pulls: List[Dict[str, Any]] = [data] if is_single else [x for x in data if isinstance(x, dict)]

    total = len(pulls)
    open_cnt = sum(1 for p in pulls if str(p.get("state", "")).lower() == "open")
    merged_cnt = sum(1 for p in pulls if p.get("merged_at"))
    closed_unmerged_cnt = total - open_cnt - merged_cnt

    timestamps = [
        _normalize_timestamp_utc(str(p.get("merged_at") or p.get("updated_at") or p.get("created_at") or ""))
        for p in pulls
    ]
    valid_ts = sorted(ts for ts in timestamps if ts)
    published_at = valid_ts[-1] if valid_ts else None

    if is_single and pulls:
        pr = pulls[0]
        pr_num = pr.get("number")
        pr_title = str(pr.get("title") or f"Pull Request #{pr_num}").strip()
        state = str(pr.get("state") or "unknown")
        merged_at = pr.get("merged_at")
        base_ref = (pr.get("base") or {}).get("ref") if isinstance(pr.get("base"), dict) else None
        canonical = str(pr.get("html_url") or url)
        raw_body = re.sub(r"\s+", " ", str(pr.get("body") or "")).strip()[:500]
        status_label = f"merged at {merged_at}" if merged_at else f"state={state} (not merged)"
        facts = [
            f"GitHub PR #{pr_num} ('{pr_title}'): {status_label}, draft={bool(pr.get('draft', False))}, "
            f"base={base_ref or 'unknown'}, updated_at={pr.get('updated_at')}, url={canonical}."
        ]
        body_text = "\n".join(facts + ([raw_body] if raw_body else []))
        return ExtractedDocument(
            doc_type="json",
            title=f"GitHub PR #{pr_num}: {pr_title}",
            body_text=body_text,
            published_at=published_at,
            canonical_url=canonical,
            structured_facts=facts,
            metadata={
                "endpoint_kind": "github_pull_single",
                "number": pr_num,
                "state": state,
                "merged": bool(merged_at),
                "merged_at": merged_at,
            },
            extractor="json_api:github_pulls",
            content_sha256=content_sha256,
        )

    facts = [
        f"GitHub Pull Requests endpoint ({url}) returned {total} pull requests: "
        f"{merged_cnt} merged, {open_cnt} open, {closed_unmerged_cnt} closed-unmerged."
    ]

    # Check if market_question references specific PR number (#12345)
    mentioned_nums = set(re.findall(r"#(\d{1,7})\b", market_question or ""))
    scored = sorted(
        pulls,
        key=lambda p: (
            1 if str(p.get("number", "")) in mentioned_nums else 0,
            _score_text_relevance(f"{p.get('title', '')} {p.get('body', '')}", keywords),
            str(p.get("merged_at") or p.get("updated_at") or ""),
        ),
        reverse=True,
    )

    lines: List[str] = []
    for pr in scored[:8]:
        status = f"merged_at={pr['merged_at']}" if pr.get("merged_at") else f"state={pr.get('state')}"
        lines.append(
            f"PR #{pr.get('number')}: {pr.get('title')} [{status}, draft={bool(pr.get('draft', False))}, "
            f"updated_at={pr.get('updated_at')}, url={pr.get('html_url') or url}]."
        )

    return ExtractedDocument(
        doc_type="json",
        title=f"GitHub Pull Requests ({total} PRs: {merged_cnt} merged, {open_cnt} open)",
        body_text="\n".join(facts + lines),
        published_at=published_at,
        canonical_url=url,
        structured_facts=facts + lines[:5],
        metadata={
            "endpoint_kind": "github_pulls_list",
            "total_pulls": total,
            "merged_count": merged_cnt,
            "open_count": open_cnt,
            "closed_unmerged_count": closed_unmerged_cnt,
        },
        extractor="json_api:github_pulls",
        content_sha256=content_sha256,
    )


def _extract_ibge_sidra_facts(
    data: List[Dict[str, Any]],
    url: str,
    market_question: str,
    content_sha256: str,
) -> ExtractedDocument:
    """Extract official Brazilian statistical series from IBGE SIDRA or Agregados v3 JSON APIs."""
    keywords = _extract_question_keywords(market_question)
    facts: List[str] = []
    table_rows: List[List[str]] = []
    latest_period_iso: Optional[str] = None
    var_title = "IBGE SIDRA Official Statistical Series"

    # Format A: IBGE servicodados Agregados v3 (`[{"id": ..., "variavel": ..., "resultados": [...]}]`)
    if data and isinstance(data[0], dict) and "variavel" in data[0] and "resultados" in data[0]:
        first_var = str(data[0].get("variavel") or var_title).strip()
        var_title = f"IBGE {first_var}"
        table_rows.append(["Variable", "Unit", "Classification", "Locality", "Period", "Value"])
        all_obs: List[Tuple[str, str, str, str, str, str]] = []

        for item in data:
            v_name = str(item.get("variavel") or "")
            unit = str(item.get("unidade") or "")
            for res in item.get("resultados") or []:
                cats: List[str] = []
                for cls_obj in res.get("classificacoes") or []:
                    cat_map = cls_obj.get("categoria") or {}
                    if isinstance(cat_map, dict):
                        cats.extend(str(val) for val in cat_map.values())
                cat_label = "; ".join(cats) or "Geral"
                for ser in res.get("series") or []:
                    loc = str((ser.get("localidade") or {}).get("nome") or "Brasil")
                    serie_map = ser.get("serie") or {}
                    if isinstance(serie_map, dict):
                        for period_code, val in serie_map.items():
                            all_obs.append((v_name, unit, cat_label, loc, str(period_code), str(val)))

        all_obs.sort(
            key=lambda obs: (
                obs[4],  # latest period code (e.g. 202611)
                _score_text_relevance(" ".join(obs), keywords),
            ),
            reverse=True,
        )
        facts.append(
            f"IBGE Agregados v3 API ({url}) returned {len(all_obs)} official statistical observations "
            f"for '{first_var}'."
        )
        for obs in all_obs[:15]:
            v_name, unit, cat_label, loc, period_code, val = obs
            table_rows.append(list(obs))
            facts.append(
                f"IBGE {v_name} ({cat_label}, {loc}) period={period_code}: {val} {unit}.".strip()
            )
            if latest_period_iso is None and re.fullmatch(r"202\d(0[1-9]|1[0-2])", period_code):
                latest_period_iso = f"{period_code[:4]}-{period_code[4:6]}-01T00:00:00Z"

        return ExtractedDocument(
            doc_type="json",
            title=var_title,
            body_text="\n".join(facts),
            published_at=latest_period_iso,
            canonical_url=url,
            tables=[table_rows] if len(table_rows) > 1 else [],
            structured_facts=facts,
            metadata={
                "endpoint_kind": "ibge_agregados_v3",
                "observation_count": len(all_obs),
                "variable": first_var,
            },
            extractor="json_api:ibge_sidra",
            content_sha256=content_sha256,
        )

    # Format B: Classic SIDRA flat array (row 0 = metadata labels, rows 1..N = observations)
    header_row = data[0] if data and isinstance(data[0], dict) else {}
    obs_rows = [r for r in data[1:] if isinstance(r, dict)] if len(data) > 1 else data
    dim_keys = sorted(k for k in header_row.keys() if re.fullmatch(r"D\d+N", k))
    headers = ["Locality", "Variable", "Unit"] + [str(header_row.get(k, k)) for k in dim_keys] + ["Value"]
    table_rows.append(headers)

    scored_rows = sorted(
        obs_rows,
        key=lambda r: (
            str(r.get("D2C") or r.get("D3C") or ""),
            _score_text_relevance(json.dumps(r, ensure_ascii=False), keywords),
        ),
        reverse=True,
    )

    first_var_label = str(obs_rows[0].get("D2N") or obs_rows[0].get("NN") or "IBGE SIDRA") if obs_rows else "IBGE SIDRA"
    facts.append(
        f"IBGE SIDRA API ({url}) returned {len(obs_rows)} official observations."
    )
    for row in scored_rows[:15]:
        loc = str(row.get("D1N") or row.get("NN") or "")
        unit = str(row.get("MN") or "")
        val = str(row.get("V") or "")
        dims = [f"{header_row.get(k, k)}={row.get(k, '')}" for k in dim_keys if row.get(k)]
        table_rows.append([loc, first_var_label, unit] + [str(row.get(k, "")) for k in dim_keys] + [val])
        facts.append(f"IBGE SIDRA: {' | '.join(dims)} | Value={val} {unit}.".strip())
        for code_key in ("D2C", "D3C", "D1C"):
            code_val = str(row.get(code_key) or "")
            if latest_period_iso is None and re.fullmatch(r"202\d(0[1-9]|1[0-2])", code_val):
                latest_period_iso = f"{code_val[:4]}-{code_val[4:6]}-01T00:00:00Z"

    return ExtractedDocument(
        doc_type="json",
        title=f"IBGE SIDRA Statistical Extract ({len(obs_rows)} observations)",
        body_text="\n".join(facts),
        published_at=latest_period_iso,
        canonical_url=url,
        tables=[table_rows] if len(table_rows) > 1 else [],
        structured_facts=facts,
        metadata={
            "endpoint_kind": "ibge_sidra_flat",
            "observation_count": len(obs_rows),
        },
        extractor="json_api:ibge_sidra",
        content_sha256=content_sha256,
    )


def _extract_parliament_odata_facts(
    data: Any,
    url: str,
    market_question: str,
    content_sha256: str,
) -> ExtractedDocument:
    """Extract bills, votes, statuses, and timestamps from Parliamentary / Gov OData JSON APIs."""
    keywords = _extract_question_keywords(market_question)
    records: List[Dict[str, Any]] = []
    odata_count: Optional[int] = None
    odata_context: str = ""

    if isinstance(data, dict):
        odata_context = str(data.get("@odata.context") or data.get("odata.metadata") or "")
        raw_cnt = data.get("@odata.count") or data.get("odata.count") or data.get("totalResults") or data.get("total")
        if isinstance(raw_cnt, int):
            odata_count = raw_cnt
        for container_key in ("value", "items", "results", "records", "data"):
            val = data.get(container_key)
            if isinstance(val, list):
                records = [x for x in val if isinstance(x, dict)]
                break
        if not records and isinstance(data.get("d"), dict):
            d_res = data["d"].get("results")
            if isinstance(d_res, list):
                records = [x for x in d_res if isinstance(x, dict)]
    elif isinstance(data, list):
        records = [x for x in data if isinstance(x, dict)]

    total = odata_count if odata_count is not None else len(records)

    def _find_record_ts(rec: Dict[str, Any]) -> Optional[str]:
        for k, v in rec.items():
            if not isinstance(v, str):
                continue
            lk = k.lower()
            if any(tok in lk for tok in ("date", "updated", "published", "created", "time", "stamp")):
                ts = _normalize_timestamp_utc(v)
                if ts:
                    return ts
        return None

    all_ts = sorted(ts for ts in (_find_record_ts(r) for r in records) if ts)
    published_at = all_ts[-1] if all_ts else None

    scored = sorted(
        records,
        key=lambda r: (
            _score_text_relevance(json.dumps(r, ensure_ascii=False), keywords),
            _find_record_ts(r) or "",
        ),
        reverse=True,
    )

    facts: List[str] = [
        f"Parliamentary/Gov OData API ({url}) returned {len(records)} records (reported total={total})."
    ]
    if odata_context:
        facts.append(f"OData schema context: {odata_context}")

    priority_key_tokens = (
        "id", "bill", "number", "no", "name", "title", "subject", "status", "stage",
        "vote", "decision", "result", "passed", "date", "updated", "published", "url", "link",
    )
    for rec in scored[:10]:
        pairs: List[str] = []
        for k, v in rec.items():
            if v is None or v == "" or isinstance(v, (dict, list)):
                continue
            lk = k.lower()
            if any(tok in lk for tok in priority_key_tokens) or len(pairs) < 6:
                val_str = re.sub(r"\s+", " ", str(v)).strip()[:140]
                pairs.append(f"{k}={val_str}")
            if len(pairs) >= 8:
                break
        if pairs:
            facts.append("OData record: " + " | ".join(pairs) + ".")

    host = urlparse(url).netloc or "official-odata"
    title = f"Parliamentary OData Extract ({host}, {total} records)"
    return ExtractedDocument(
        doc_type="json",
        title=title,
        body_text="\n".join(facts),
        published_at=published_at,
        canonical_url=url,
        structured_facts=facts,
        metadata={
            "endpoint_kind": "parliament_odata",
            "records_returned": len(records),
            "reported_total": total,
            "odata_context": odata_context,
        },
        extractor="json_api:parliament_odata",
        content_sha256=content_sha256,
    )


def _extract_generic_json_facts(
    data: Any,
    url: str,
    market_question: str,
    content_sha256: str,
) -> ExtractedDocument:
    """Clean factual summarizer for any structured official JSON API response."""
    keywords = _extract_question_keywords(market_question)
    facts: List[str] = []
    published_at: Optional[str] = None
    canonical = url
    title = _url_basename(url, "Official JSON API Document")

    if isinstance(data, dict):
        title = str(data.get("title") or data.get("name") or data.get("headline") or title).strip()
        canonical = str(data.get("html_url") or data.get("canonical_url") or data.get("url") or url).strip()
        for ts_key in ("published_at", "publishedAt", "updated_at", "updatedAt", "created_at", "date", "timestamp"):
            if data.get(ts_key):
                published_at = _normalize_timestamp_utc(str(data[ts_key]))
                if published_at:
                    break

        text_parts: List[str] = []
        for k in ("title", "name", "headline", "summary", "body", "description", "announcement", "text"):
            if isinstance(data.get(k), str) and data[k].strip():
                text_parts.append(re.sub(r"\s+", " ", data[k]).strip())

        scalar_pairs: List[str] = []
        for k, v in data.items():
            if isinstance(v, (str, int, float, bool)) and str(v).strip():
                scalar_pairs.append(f"{k}={str(v).strip()[:160]}")
            elif isinstance(v, list):
                scalar_pairs.append(f"{k}_count={len(v)}")
        if scalar_pairs:
            facts.append(f"JSON API ({url}) fields: " + " | ".join(scalar_pairs[:16]) + ".")

        body_parts = text_parts + facts
        body_text = "\n".join(body_parts).strip() or json.dumps(data, ensure_ascii=False)[:4000]
    elif isinstance(data, list):
        facts.append(f"JSON API ({url}) returned list with {len(data)} entries.")
        dict_items = [x for x in data if isinstance(x, dict)]
        if dict_items:
            scored = sorted(
                dict_items,
                key=lambda item: _score_text_relevance(json.dumps(item, ensure_ascii=False), keywords),
                reverse=True,
            )
            for item in scored[:10]:
                pairs = [
                    f"{k}={_clean_inline_str(v, 120)}"
                    for k, v in item.items()
                    if isinstance(v, (str, int, float, bool)) and str(v).strip()
                ][:8]
                if pairs:
                    facts.append("Entry: " + " | ".join(pairs) + ".")
                if not published_at:
                    for ts_key in ("published_at", "updated_at", "created_at", "date", "timestamp"):
                        if item.get(ts_key):
                            published_at = _normalize_timestamp_utc(str(item[ts_key]))
                            if published_at:
                                break
        else:
            facts.append("Sample values: " + ", ".join(str(x) for x in data[:20]))
        body_text = "\n".join(facts)
    else:
        body_text = f"JSON API ({url}) scalar value: {data}"
        facts.append(body_text)

    if not published_at:
        published_at = _extract_date_from_text(body_text)

    return ExtractedDocument(
        doc_type="json",
        title=title,
        body_text=body_text,
        published_at=published_at,
        canonical_url=canonical,
        structured_facts=facts,
        metadata={
            "endpoint_kind": "generic_json",
            "root_type": type(data).__name__,
            "item_count": len(data) if isinstance(data, (list, dict)) else 1,
        },
        extractor="json_api:generic",
        content_sha256=content_sha256,
    )


def extract_json_api_facts(
    json_bytes: bytes,
    url: str,
    market_question: str = "",
) -> ExtractedDocument:
    """Parse official JSON APIs into verbatim factual summaries with exact keys, tags, dates & counts."""
    if not json_bytes or not json_bytes.strip():
        raise ValueError("Empty JSON bytes provided")

    content_sha256 = hashlib.sha256(json_bytes).hexdigest()
    raw_text = _decode_bytes(json_bytes).strip()
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON payload from {url}: {exc}") from exc

    lower_url = (url or "").lower()

    # 1. Node.js dist index.json
    if (
        isinstance(data, list)
        and data
        and isinstance(data[0], dict)
        and (
            "nodejs.org/dist/index.json" in lower_url
            or (
                str(data[0].get("version", "")).startswith("v")
                and "date" in data[0]
                and ("lts" in data[0] or "files" in data[0])
            )
        )
    ):
        return _extract_nodejs_dist_facts(data, url, market_question, content_sha256)

    # 2. GitHub Releases API (single or list)
    sample_obj = data if isinstance(data, dict) else (data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else None)
    if sample_obj is not None and (
        ("github.com" in lower_url and "/releases" in lower_url)
        or (
            "tag_name" in sample_obj
            and any(k in sample_obj for k in ("published_at", "prerelease", "assets", "html_url", "target_commitish"))
        )
    ):
        return _extract_github_releases_facts(data, url, market_question, content_sha256)

    # 3. GitHub Pull Requests API (single or list)
    if sample_obj is not None and (
        ("github.com" in lower_url and "/pulls" in lower_url)
        or (
            "number" in sample_obj
            and "state" in sample_obj
            and any(k in sample_obj for k in ("merged_at", "merge_commit_sha", "head", "base", "pull_request"))
        )
    ):
        return _extract_github_pulls_facts(data, url, market_question, content_sha256)

    # 4. IBGE SIDRA / Agregados v3 API
    if (
        isinstance(data, list)
        and data
        and isinstance(data[0], dict)
        and (
            "ibge.gov.br" in lower_url
            or ("variavel" in data[0] and "resultados" in data[0])
            or ("V" in data[0] and any(k in data[0] for k in ("NC", "NN", "D1C", "D1N")))
        )
    ):
        return _extract_ibge_sidra_facts(data, url, market_question, content_sha256)

    # 5. Parliamentary / Government OData APIs
    if isinstance(data, dict) and (
        "@odata.context" in data
        or "odata.metadata" in data
        or (isinstance(data.get("d"), dict) and isinstance(data["d"].get("results"), list))
        or (isinstance(data.get("value"), list) and ("/odata" in lower_url or "knesset.gov.il" in lower_url))
        or (
            any(h in lower_url for h in ("knesset.gov.il", "parliament.uk", "parlament.gv.at", "senat.fr", "assembly.go.kr"))
            and any(isinstance(data.get(k), list) for k in ("value", "items", "results", "records"))
        )
    ):
        return _extract_parliament_odata_facts(data, url, market_question, content_sha256)

    # 6. Generic structured JSON fallback
    return _extract_generic_json_facts(data, url, market_question, content_sha256)


# ---------------------------------------------------------------------------
# 3. Official Statistical CSV Facts Extractor (ONS, IBGE, CPCB, etc.)
# ---------------------------------------------------------------------------


def _sniff_csv_delimiter(sample_text: str) -> str:
    """Reliably choose between comma, semicolon, tab, and pipe delimiters."""
    sample = "\n".join(sample_text.splitlines()[:25])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        if dialect.delimiter in {",", ";", "\t", "|"}:
            return dialect.delimiter
    except csv.Error:
        pass

    counts = {sep: sample.count(sep) for sep in (",", ";", "\t", "|")}
    best = max(counts.items(), key=lambda kv: kv[1])
    return best[0] if best[1] > 0 else ","


def extract_csv_facts(
    csv_bytes: bytes,
    url: str,
    market_question: str = "",
) -> ExtractedDocument:
    """Parse official statistical CSV datasets (ONS, IBGE, CPCB) into structured facts & rows."""
    if not csv_bytes or not csv_bytes.strip():
        raise ValueError("Empty CSV bytes provided")

    content_sha256 = hashlib.sha256(csv_bytes).hexdigest()
    text = _decode_bytes(csv_bytes)
    delimiter = _sniff_csv_delimiter(text)

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    raw_rows: List[List[str]] = []
    for row in reader:
        cleaned = [cell.strip() for cell in row]
        if any(cleaned):
            raw_rows.append(cleaned)

    if not raw_rows:
        raise ValueError(f"CSV from {url} contains no non-empty rows")

    # Detect ONS-style key/value metadata preamble (e.g. Title, CDID, Release date, Next release)
    preamble_meta: Dict[str, str] = {}
    preamble_keys = {
        "title", "cdid", "source dataset id", "preunit", "unit", "release date",
        "next release", "important notes", "source", "indicator", "updated",
    }
    data_start_idx = 0
    while data_start_idx < min(len(raw_rows), 12):
        row = raw_rows[data_start_idx]
        first_cell_low = row[0].lower().strip(": ")
        if len(row) == 2 and first_cell_low in preamble_keys:
            preamble_meta[row[0].strip(": ")] = row[1]
            data_start_idx += 1
        elif len(row) == 1 and ":" in row[0]:
            k, v = row[0].split(":", 1)
            preamble_meta[k.strip()] = v.strip()
            data_start_idx += 1
        else:
            break

    remaining = raw_rows[data_start_idx:]
    if not remaining:
        remaining = raw_rows

    # Determine whether first remaining row is a column header or direct 2-col ONS time-series
    first_row = remaining[0]
    looks_like_data_row = (
        len(first_row) == 2
        and bool(re.match(r"^(?:19|20)\d{2}\b", first_row[0]))
        and bool(_NUMERIC_CELL_RE.search(first_row[1]))
    )
    if looks_like_data_row:
        headers = ["Period", preamble_meta.get("Unit") or "Value"]
        data_rows = remaining
    else:
        headers = [h or f"col_{i + 1}" for i, h in enumerate(first_row)]
        data_rows = remaining[1:]

    keywords = _extract_question_keywords(market_question)
    total_rows = len(data_rows)

    # Pick most relevant rows (keyword matches) + latest/tail rows + head rows
    selected_indices: List[int] = []
    seen_idx: Set[int] = set()

    if keywords and data_rows:
        scored_idx = sorted(
            range(total_rows),
            key=lambda i: _score_text_relevance(" ".join(data_rows[i]), keywords),
            reverse=True,
        )
        for i in scored_idx[:8]:
            if _score_text_relevance(" ".join(data_rows[i]), keywords) > 0:
                if i not in seen_idx:
                    seen_idx.add(i)
                    selected_indices.append(i)

    # Always include latest rows (tail, since statistical CSVs like ONS append chronologically) and head
    for i in list(range(max(0, total_rows - 5), total_rows)) + list(range(min(3, total_rows))):
        if i not in seen_idx:
            seen_idx.add(i)
            selected_indices.append(i)

    selected_rows = [data_rows[i] for i in selected_indices[:15]]

    # Extract publication timestamp from preamble or selected rows
    published_at: Optional[str] = None
    for k, v in preamble_meta.items():
        if any(tok in k.lower() for tok in ("release date", "updated", "date", "published")):
            published_at = _normalize_timestamp_utc(v)
            if published_at:
                break
    if not published_at:
        for row in reversed(data_rows[-10:]):
            for cell in row[:3]:
                ts = _normalize_timestamp_utc(cell)
                if ts:
                    published_at = ts
                    break
            if published_at:
                break

    title = preamble_meta.get("Title") or preamble_meta.get("title") or _url_basename(url, "Official CSV Dataset")

    facts: List[str] = [
        f"Official CSV dataset '{title}' ({url}) contains {total_rows} data rows "
        f"with columns: {', '.join(headers)}."
    ]
    for k, v in preamble_meta.items():
        if v:
            facts.append(f"CSV Metadata — {k}: {v}")

    for row in selected_rows:
        padded = row + [""] * max(0, len(headers) - len(row))
        pairs = [f"{headers[i]}={padded[i]}" for i in range(len(headers)) if padded[i] != ""]
        if pairs:
            facts.append("Row: " + " | ".join(pairs) + ".")

    body_text = "\n".join(facts)
    return ExtractedDocument(
        doc_type="csv",
        title=title,
        body_text=body_text,
        published_at=published_at,
        canonical_url=url,
        tables=[[headers, *selected_rows]] if selected_rows else [[headers]],
        structured_facts=facts,
        metadata={
            "endpoint_kind": "official_csv",
            "delimiter": delimiter,
            "headers": headers,
            "row_count": total_rows,
            "preamble_metadata": preamble_meta,
        },
        extractor="csv_table",
        content_sha256=content_sha256,
    )


# ---------------------------------------------------------------------------
# 4. Delphi Judge Basic-Fetch Readability Simulator (Plain HTTP GET, NO JS)
# ---------------------------------------------------------------------------


def _extract_visible_html_text(html: str) -> Tuple[str, str]:
    """Return `(page_title, visible_body_text)` with scripts/styles/noscript/svg stripped."""
    soup = BeautifulSoup(html, "html.parser")
    title = ""
    if soup.title and soup.title.string:
        title = re.sub(r"\s+", " ", soup.title.string).strip()

    for tag in soup(["script", "style", "noscript", "svg", "template"]):
        tag.decompose()

    container = soup.body or soup
    visible = re.sub(r"\s+", " ", container.get_text(" ", strip=True)).strip()
    return title, visible


def analyze_judge_fetch_response(
    *,
    url: str,
    final_url: str,
    status_code: int,
    content_type: str,
    body_bytes: bytes,
    headers: Optional[Dict[str, str]] = None,
    elapsed_ms: float = 0.0,
) -> JudgeFetchReport:
    """Classify whether the Delphi judge (single plain HTTP GET, no JS) can read a response."""
    norm_headers = {k.lower(): v for k, v in (headers or {}).items()}
    ct_lower = (content_type or norm_headers.get("content-type", "")).lower()
    lower_final = (final_url or url).lower()
    barriers: List[str] = []
    byte_len = len(body_bytes or b"")

    # 1. HTTP status errors (401/403/429/4xx/5xx)
    if status_code <= 0:
        return JudgeFetchReport(
            url=url,
            final_url=final_url or url,
            judge_can_read=False,
            needs_attachment=True,
            http_status=status_code,
            content_type=content_type,
            readable_chars=0,
            reason="Plain HTTP GET failed before receiving an HTTP response",
            detected_barriers=["network_or_tls_error"],
            elapsed_ms=round(elapsed_ms, 2),
            content_bytes=byte_len,
        )

    raw_text_preview = _decode_bytes(body_bytes[:16384]).lower() if body_bytes else ""
    cf_header_hit = (
        norm_headers.get("cf-mitigated", "").lower() == "challenge"
        or (
            "cloudflare" in norm_headers.get("server", "").lower()
            and any(m in raw_text_preview for m in ("just a moment", "cf-challenge", "attention required", "error 1010", "turnstile"))
        )
    )

    if status_code >= 400:
        if status_code == 401:
            barriers.append("http_401_unauthorized")
        elif status_code == 403:
            barriers.append("cloudflare_waf_403" if cf_header_hit or "cloudflare" in raw_text_preview else "http_403_forbidden")
        elif status_code == 429:
            barriers.append("http_429_rate_limited")
        elif status_code >= 500:
            barriers.append(f"http_{status_code}_server_error")
        else:
            barriers.append(f"http_{status_code}_client_error")

        return JudgeFetchReport(
            url=url,
            final_url=final_url or url,
            judge_can_read=False,
            needs_attachment=True,
            http_status=status_code,
            content_type=content_type,
            readable_chars=0,
            reason=f"Plain HTTP GET returned HTTP {status_code} ({', '.join(barriers)})",
            detected_barriers=barriers,
            elapsed_ms=round(elapsed_ms, 2),
            content_bytes=byte_len,
        )

    # 2. Direct PDF detection
    is_pdf = (
        "application/pdf" in ct_lower
        or urlparse(lower_final).path.endswith(".pdf")
        or (body_bytes[:8].lstrip().startswith(b"%PDF-"))
    )
    if is_pdf:
        if byte_len > JUDGE_MAX_FILE_BYTES:
            barriers.append("pdf_exceeds_10mb_limit")
        try:
            extracted = extract_pdf_text(
                body_bytes,
                max_pages=JUDGE_MAX_PDF_PAGES,
                url=final_url or url,
                extract_tables=False,
            )
            readable_chars = sum(len(p) for p in extracted.pages)
            if extracted.total_pages > JUDGE_MAX_PDF_PAGES:
                barriers.append(f"pdf_exceeds_20_pages({extracted.total_pages})")
            if readable_chars < MIN_READABLE_PDF_CHARS:
                barriers.append("scanned_or_low_text_pdf")
            if barriers:
                return JudgeFetchReport(
                    url=url,
                    final_url=final_url or url,
                    judge_can_read=False,
                    needs_attachment=True,
                    http_status=status_code,
                    content_type=content_type or "application/pdf",
                    readable_chars=readable_chars,
                    reason=f"PDF requires curated primary snapshot attachment ({', '.join(barriers)})",
                    title=extracted.title,
                    detected_barriers=barriers,
                    elapsed_ms=round(elapsed_ms, 2),
                    is_pdf=True,
                    content_bytes=byte_len,
                )
            return JudgeFetchReport(
                url=url,
                final_url=final_url or url,
                judge_can_read=True,
                needs_attachment=False,
                http_status=status_code,
                content_type=content_type or "application/pdf",
                readable_chars=readable_chars,
                reason=(
                    f"Plain HTTP GET returned judge-readable PDF ({extracted.total_pages} pages, "
                    f"{readable_chars} extractable chars)"
                ),
                title=extracted.title,
                detected_barriers=[],
                elapsed_ms=round(elapsed_ms, 2),
                is_pdf=True,
                content_bytes=byte_len,
            )
        except Exception as exc:
            return JudgeFetchReport(
                url=url,
                final_url=final_url or url,
                judge_can_read=False,
                needs_attachment=True,
                http_status=status_code,
                content_type=content_type or "application/pdf",
                readable_chars=0,
                reason=f"PDF parsing failed during judge readability check: {exc}",
                detected_barriers=["pdf_parse_error"],
                elapsed_ms=round(elapsed_ms, 2),
                is_pdf=True,
                content_bytes=byte_len,
            )

    decoded = _decode_bytes(body_bytes)
    stripped = decoded.strip()

    # 3. JSON API response
    is_json = (
        "application/json" in ct_lower
        or "+json" in ct_lower
        or urlparse(lower_final).path.endswith(".json")
        or stripped.startswith(("{", "["))
    )
    if is_json:
        try:
            parsed_json = json.loads(stripped)
            readable_chars = len(stripped)
            if isinstance(parsed_json, dict) and set(parsed_json.keys()) <= {"error", "errors", "message", "status", "code"}:
                err_msg = str(parsed_json.get("error") or parsed_json.get("message") or "").lower()
                if any(tok in err_msg for tok in ("unauthorized", "forbidden", "rate limit", "denied", "invalid key")):
                    return JudgeFetchReport(
                        url=url,
                        final_url=final_url or url,
                        judge_can_read=False,
                        needs_attachment=True,
                        http_status=status_code,
                        content_type=content_type or "application/json",
                        readable_chars=readable_chars,
                        reason=f"JSON endpoint returned access/rate-limit error envelope: {err_msg[:120]}",
                        detected_barriers=["json_api_error_envelope"],
                        elapsed_ms=round(elapsed_ms, 2),
                        is_json=True,
                        content_bytes=byte_len,
                    )
            if readable_chars < MIN_READABLE_DATA_CHARS:
                return JudgeFetchReport(
                    url=url,
                    final_url=final_url or url,
                    judge_can_read=False,
                    needs_attachment=True,
                    http_status=status_code,
                    content_type=content_type or "application/json",
                    readable_chars=readable_chars,
                    reason="JSON payload too short or empty",
                    detected_barriers=["empty_json"],
                    elapsed_ms=round(elapsed_ms, 2),
                    is_json=True,
                    content_bytes=byte_len,
                )
            return JudgeFetchReport(
                url=url,
                final_url=final_url or url,
                judge_can_read=True,
                needs_attachment=False,
                http_status=status_code,
                content_type=content_type or "application/json",
                readable_chars=readable_chars,
                reason=f"Plain HTTP GET returned readable JSON API payload ({readable_chars} chars)",
                detected_barriers=[],
                elapsed_ms=round(elapsed_ms, 2),
                is_json=True,
                content_bytes=byte_len,
            )
        except json.JSONDecodeError:
            pass

    # 4. CSV / Plain Text / XML response
    is_csv = "text/csv" in ct_lower or "application/csv" in ct_lower or urlparse(lower_final).path.endswith(".csv")
    is_plain_or_xml = is_csv or "text/plain" in ct_lower or "application/xml" in ct_lower or "text/xml" in ct_lower
    if is_plain_or_xml and "<html" not in raw_text_preview:
        readable_chars = len(stripped)
        if readable_chars < MIN_READABLE_DATA_CHARS:
            return JudgeFetchReport(
                url=url,
                final_url=final_url or url,
                judge_can_read=False,
                needs_attachment=True,
                http_status=status_code,
                content_type=content_type,
                readable_chars=readable_chars,
                reason="Plain-text/CSV payload too short or empty",
                detected_barriers=["empty_text_or_csv"],
                elapsed_ms=round(elapsed_ms, 2),
                is_csv=is_csv,
                content_bytes=byte_len,
            )
        return JudgeFetchReport(
            url=url,
            final_url=final_url or url,
            judge_can_read=True,
            needs_attachment=False,
            http_status=status_code,
            content_type=content_type,
            readable_chars=readable_chars,
            reason=f"Plain HTTP GET returned readable {'CSV' if is_csv else 'text/XML'} payload ({readable_chars} chars)",
            detected_barriers=[],
            elapsed_ms=round(elapsed_ms, 2),
            is_csv=is_csv,
            content_bytes=byte_len,
        )

    # 5. HTML Analysis: Cloudflare/CAPTCHA -> Login Wall -> Paywall -> JS-only SPA Shell
    html_lower = decoded.lower()
    title, visible_text = _extract_visible_html_text(decoded)
    readable_chars = len(visible_text)
    visible_lower = visible_text.lower()

    if cf_header_hit or any(marker in html_lower for marker in _CLOUDFLARE_CHALLENGE_MARKERS):
        # Avoid false positives on long legitimate articles that merely mention "recaptcha" in footer
        if cf_header_hit or readable_chars < 1200 or any(
            m in html_lower
            for m in ("just a moment...", "cf-browser-verification", "cf-challenge-running", "cdn-cgi/challenge-platform", "verify you are human")
        ):
            barriers.append("cloudflare_or_captcha_wall")
            return JudgeFetchReport(
                url=url,
                final_url=final_url or url,
                judge_can_read=False,
                needs_attachment=True,
                http_status=status_code,
                content_type=content_type,
                readable_chars=readable_chars,
                reason="Cloudflare/CAPTCHA/anti-bot challenge wall blocks plain HTTP GET",
                title=title,
                detected_barriers=barriers,
                elapsed_ms=round(elapsed_ms, 2),
                content_bytes=byte_len,
            )

    # Login wall detection
    final_path = urlparse(lower_final).path
    redirected_to_login = any(seg in final_path for seg in ("/login", "/signin", "/sign-in", "/auth/login", "/accounts/login"))
    has_password_input = bool(re.search(r'<input[^>]+type=["\']password["\']', html_lower))
    login_marker_hit = any(m in visible_lower for m in _LOGIN_WALL_MARKERS)
    if redirected_to_login or (has_password_input and readable_chars < 1200) or (login_marker_hit and readable_chars < 1500):
        barriers.append("login_wall")
        return JudgeFetchReport(
            url=url,
            final_url=final_url or url,
            judge_can_read=False,
            needs_attachment=True,
            http_status=status_code,
            content_type=content_type,
            readable_chars=readable_chars,
            reason="Login wall prevents plain HTTP GET from reading primary content",
            title=title,
            detected_barriers=barriers,
            elapsed_ms=round(elapsed_ms, 2),
            content_bytes=byte_len,
        )

    # Paywall detection
    final_host = urlparse(lower_final).netloc.lstrip("www.")
    is_hard_paywall_host = any(final_host == d or final_host.endswith("." + d) for d in _HARD_PAYWALL_DOMAINS)
    paywall_marker_hit = any(m in html_lower for m in _PAYWALL_MARKERS)
    if (paywall_marker_hit and readable_chars < 2200) or (is_hard_paywall_host and readable_chars < 700):
        barriers.append("paywall")
        return JudgeFetchReport(
            url=url,
            final_url=final_url or url,
            judge_can_read=False,
            needs_attachment=True,
            http_status=status_code,
            content_type=content_type,
            readable_chars=readable_chars,
            reason="Paywall/subscriber gate truncates or hides content on plain HTTP GET",
            title=title,
            detected_barriers=barriers,
            elapsed_ms=round(elapsed_ms, 2),
            content_bytes=byte_len,
        )

    # JS-only SPA shell detection (< 250 readable chars)
    has_spa_shell = bool(_SPA_ROOT_ATTR_RE.search(decoded)) or any(m in html_lower for m in _JS_REQUIRED_MARKERS)
    if readable_chars < MIN_READABLE_HTML_CHARS:
        if has_spa_shell:
            barriers.append("js_spa_shell")
            reason = (
                f"JS-only SPA shell detected ({readable_chars} readable chars < {MIN_READABLE_HTML_CHARS} "
                f"in plain HTTP GET; requires primary PDF/TXT attachment)"
            )
        else:
            barriers.append("insufficient_readable_text")
            reason = (
                f"Insufficient readable text in plain HTTP GET ({readable_chars} chars < {MIN_READABLE_HTML_CHARS})"
            )
        return JudgeFetchReport(
            url=url,
            final_url=final_url or url,
            judge_can_read=False,
            needs_attachment=True,
            http_status=status_code,
            content_type=content_type,
            readable_chars=readable_chars,
            reason=reason,
            title=title,
            detected_barriers=barriers,
            elapsed_ms=round(elapsed_ms, 2),
            content_bytes=byte_len,
        )

    return JudgeFetchReport(
        url=url,
        final_url=final_url or url,
        judge_can_read=True,
        needs_attachment=False,
        http_status=status_code,
        content_type=content_type,
        readable_chars=readable_chars,
        reason=f"Plain HTTP GET returned readable HTML content ({readable_chars} readable chars)",
        title=title,
        detected_barriers=[],
        elapsed_ms=round(elapsed_ms, 2),
        content_bytes=byte_len,
    )


def simulate_judge_basic_fetch(
    url: str,
    timeout_s: float = 12.0,
    client: Optional[httpx.Client] = None,
) -> JudgeFetchReport:
    """Simulate the official Delphi judge: ONE plain HTTP GET with no browser and no search."""
    headers = {
        "User-Agent": DEFAULT_JUDGE_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/pdf,application/json,text/csv;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    t0 = time.perf_counter()
    try:
        if client is not None:
            resp = client.get(url, headers=headers, timeout=timeout_s, follow_redirects=True)
        else:
            with httpx.Client(timeout=timeout_s, follow_redirects=True, headers=headers) as own_client:
                resp = own_client.get(url)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return analyze_judge_fetch_response(
            url=url,
            final_url=str(resp.url),
            status_code=resp.status_code,
            content_type=resp.headers.get("content-type", ""),
            body_bytes=resp.content,
            headers=dict(resp.headers),
            elapsed_ms=elapsed_ms,
        )
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return JudgeFetchReport(
            url=url,
            final_url=url,
            judge_can_read=False,
            needs_attachment=True,
            http_status=0,
            content_type="",
            readable_chars=0,
            reason=f"Plain HTTP GET failed ({type(exc).__name__}: {exc})",
            detected_barriers=["fetch_exception"],
            elapsed_ms=round(elapsed_ms, 2),
            content_bytes=0,
        )
