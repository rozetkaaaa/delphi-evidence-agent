"""Live-spec-aligned Delphi Agent Arena API & Feedback Bounty API client.

100% aligned with `track_c_dorahacks/SPECS.md` & `https://delphi.fyi/v1/openapi.json`:
- Evidence API Base URL: `https://delphi.fyi/v1` (Delphi Mainnet ONLY)
- Public Markets JSON:   `https://competition.delphi.fyi/markets.json` (no auth)
- Feedback API Base URL: `https://feedback.delphi.fyi` (`POST /v1/feedback`, `GET /v1/feedback?mine=1`)
- Custom `User-Agent` header sent on EVERY call (prevents Cloudflare 403 code 1010)
- `Authorization: Bearer <DELPHI_API_ACCESS_KEY>` on Evidence API; `x-api-key` on Feedback API
- Agent telemetry headers (`X-Agent-Id`, `X-Agent-Harness`, `X-Agent-Model`, 1-64 printable ASCII)
- `Idempotency-Key` (UUID4) on `POST /v1/submissions`
- Strict `multipart/form-data` on `POST /v1/submissions` enforcing:
    * `marketAddress` (`0x` + 40 hex chars)
    * MAX 3 TOTAL ITEMS across `note` (<=8,000 chars), `links[]` (no spaces), and `files` (<=10 MB)
    * Handles `202 Accepted` (queued), `200 OK` (`status: "rejected"`), and `4xx/5xx` cleanly
- Exponential backoff with jitter respecting `Retry-After` on 429/5xx
- Complete `--dry-run` simulation covering every API endpoint with ZERO live keys needed.
"""

from __future__ import annotations

import json
import mimetypes
import os
import random
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

import httpx
from dotenv import load_dotenv

from .attachments import (
    MAX_ATTACHMENT_BYTES,
    AttachmentArtifact,
    AttachmentValidationError,
    enforce_three_item_budget,
    validate_attachment_file,
)
from .mock_fixtures import build_mock_markets_json
from .models import (
    EntryState,
    FeedbackReceipt,
    LimitsInfo,
    Market,
    SubmissionReceipt,
    TermsInfo,
    VerifiedEvidence,
    parse_iso_utc,
    utc_now_iso,
)
from .verifier import lint_note_anti_manipulation

AttachmentInput = Union[Tuple[str, bytes, str], Path, str, AttachmentArtifact]

ETH_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
VALID_FEEDBACK_AREAS = {"api", "keys", "markets", "judging", "rewards", "docs", "site", "other"}
MAX_SUBMISSION_ITEMS = 3
MAX_NOTE_LENGTH = 8000
MAX_FEEDBACK_TEXT = 4000
MAX_FEEDBACK_TITLE = 120
MAX_FEEDBACK_BYTES = 20_000


class DelphiAPIError(RuntimeError):
    """Raised when Delphi API returns a non-recoverable HTTP or validation error."""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        error_code: Optional[str] = None,
        request_id: Optional[str] = None,
        response_body: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.request_id = request_id
        self.response_body = response_body


def _sanitize_ascii_header(value: str, default: str, max_len: int = 64) -> str:
    cleaned = "".join(ch for ch in (value or "").strip() if 32 <= ord(ch) <= 126)
    return (cleaned or default)[:max_len]


@dataclass(slots=True)
class DelphiConfig:
    """Runtime configuration for DelphiClient, populated from `.env` + environment."""

    evidence_api_base_url: str = "https://delphi.fyi/v1"
    markets_json_url: str = "https://competition.delphi.fyi/markets.json"
    feedback_api_base_url: str = "https://feedback.delphi.fyi"
    api_access_key: str = ""
    wallet_address: str = ""
    terms_accept_confirmed: bool = False
    agent_id: str = "evidence-miner-v1"
    agent_harness: str = "python-cli"
    agent_model: str = "deterministic-primary-miner"
    user_agent: str = "DelphiEvidenceMiner/1.0 (+https://competition.delphi.fyi)"
    timeout_seconds: float = 20.0
    max_retries: int = 4
    base_backoff_seconds: float = 1.0
    max_backoff_seconds: float = 20.0
    min_request_interval_seconds: float = 0.5
    dry_run: bool = False
    extra_headers: Dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_env(cls, env_path: Optional[Path] = None, dry_run: Optional[bool] = None) -> "DelphiConfig":
        """Load configuration from `.env` + process environment variables (ZERO hardcoded keys)."""
        if env_path and env_path.exists():
            load_dotenv(dotenv_path=env_path, override=False)
        else:
            load_dotenv(override=False)

        env_dry_run = os.getenv("DELPHI_DRY_RUN", "false").strip().lower() in {"1", "true", "yes"}
        resolved_dry_run = env_dry_run if dry_run is None else dry_run
        terms_confirmed = os.getenv("DELPHI_TERMS_ACCEPT_CONFIRMED", "false").strip().lower() in {"1", "true", "yes"}

        # Support DELPHI_API_ACCESS_KEY (official) with fallback alias DELPHI_API_KEY
        key = (os.getenv("DELPHI_API_ACCESS_KEY") or os.getenv("DELPHI_API_KEY") or "").strip()

        return cls(
            evidence_api_base_url=os.getenv("DELPHI_EVIDENCE_API_BASE_URL", "https://delphi.fyi/v1").rstrip("/"),
            markets_json_url=os.getenv("DELPHI_MARKETS_JSON_URL", "https://competition.delphi.fyi/markets.json").strip(),
            feedback_api_base_url=os.getenv("DELPHI_FEEDBACK_API_BASE_URL", "https://feedback.delphi.fyi").rstrip("/"),
            api_access_key=key,
            wallet_address=os.getenv("DELPHI_WALLET_ADDRESS", "").strip(),
            terms_accept_confirmed=terms_confirmed,
            agent_id=_sanitize_ascii_header(os.getenv("DELPHI_AGENT_ID", "evidence-miner-v1"), "evidence-miner-v1"),
            agent_harness=_sanitize_ascii_header(os.getenv("DELPHI_AGENT_HARNESS", "python-cli"), "python-cli"),
            agent_model=_sanitize_ascii_header(
                os.getenv("DELPHI_AGENT_MODEL", "deterministic-primary-miner"), "deterministic-primary-miner"
            ),
            user_agent=_sanitize_ascii_header(
                os.getenv("DELPHI_USER_AGENT", "DelphiEvidenceMiner/1.0 (+https://competition.delphi.fyi)"),
                "DelphiEvidenceMiner/1.0 (+https://competition.delphi.fyi)",
                max_len=128,
            ),
            timeout_seconds=float(os.getenv("DELPHI_TIMEOUT_SECONDS", "20.0")),
            max_retries=int(os.getenv("DELPHI_MAX_RETRIES", "4")),
            base_backoff_seconds=float(os.getenv("DELPHI_BASE_BACKOFF_SECONDS", "1.0")),
            max_backoff_seconds=float(os.getenv("DELPHI_MAX_BACKOFF_SECONDS", "20.0")),
            min_request_interval_seconds=float(os.getenv("DELPHI_MIN_REQUEST_INTERVAL", "0.5")),
            dry_run=resolved_dry_run,
        )


class DelphiClient:
    """Resilient Mainnet HTTP client for Delphi Evidence Mining & Feedback Bounty APIs."""

    RETRYABLE_STATUS_CODES = {408, 425, 429, 500, 502, 503, 504}

    def __init__(
        self,
        config: DelphiConfig,
        http_client: Optional[httpx.Client] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        mock_markets_json: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self.config = config
        self._sleep = sleep_fn
        self._last_request_monotonic: float = 0.0
        self._mock_markets_json = mock_markets_json if mock_markets_json is not None else build_mock_markets_json()
        self._dry_run_terms_accepted = False
        self._dry_run_market_counts: Dict[str, int] = {}
        self._dry_run_submissions: Dict[str, Dict[str, Any]] = {}
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=self.config.timeout_seconds)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "DelphiClient":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _base_headers(
        self,
        *,
        auth_mode: str = "none",  # "none" | "bearer" | "feedback"
        content_type: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, str]:
        headers: Dict[str, str] = {
            "Accept": "application/json",
            "User-Agent": self.config.user_agent,
            "X-Agent-Id": self.config.agent_id,
            "X-Agent-Harness": self.config.agent_harness,
            "X-Agent-Model": self.config.agent_model,
        }
        if content_type:
            headers["Content-Type"] = content_type
        if auth_mode == "bearer" and self.config.api_access_key:
            headers["Authorization"] = f"Bearer {self.config.api_access_key}"
        elif auth_mode == "feedback" and self.config.api_access_key:
            headers["x-api-key"] = self.config.api_access_key
        if idempotency_key:
            headers["Idempotency-Key"] = _sanitize_ascii_header(idempotency_key, str(uuid.uuid4()), max_len=128)
        headers.update(self.config.extra_headers)
        return headers

    def _require_api_key(self) -> None:
        if not self.config.api_access_key:
            raise DelphiAPIError(
                "DELPHI_API_ACCESS_KEY is required for live Delphi Mainnet API calls. "
                "Create a Mainnet key at https://api-access.delphi.fyi/ and set it in .env, or run with --dry-run."
            )

    def _throttle(self) -> None:
        if self.config.min_request_interval_seconds <= 0:
            return
        now = time.monotonic()
        elapsed = now - self._last_request_monotonic
        if self._last_request_monotonic > 0 and elapsed < self.config.min_request_interval_seconds:
            self._sleep(self.config.min_request_interval_seconds - elapsed)
        self._last_request_monotonic = time.monotonic()

    def _compute_backoff(self, attempt: int, retry_after_header: Optional[str], body_retry_after: Optional[float] = None) -> float:
        for candidate in (body_retry_after, retry_after_header):
            if candidate is None:
                continue
            try:
                sec = float(str(candidate).strip())
                if sec > 0:
                    return min(sec, self.config.max_backoff_seconds)
            except ValueError:
                pass
        exp_delay = self.config.base_backoff_seconds * (2 ** attempt)
        jitter = random.uniform(0.0, 0.25 * exp_delay)
        return min(exp_delay + jitter, self.config.max_backoff_seconds)

    def _parse_error_payload(self, resp: httpx.Response) -> Tuple[Optional[str], Optional[str], Optional[bool], Optional[float], Any]:
        try:
            body = resp.json()
        except Exception:
            return None, None, None, None, resp.text[:500]
        err = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
        code = err.get("code") or (body.get("code") if isinstance(body, dict) else None)
        req_id = body.get("requestId") if isinstance(body, dict) else None
        retryable = err.get("retryable")
        retry_after = err.get("retryAfterSeconds")
        return code, req_id, retryable, retry_after, body

    def _request_with_retry(
        self,
        method: str,
        url: str,
        *,
        headers: Dict[str, str],
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        files: Optional[List[Tuple[str, Any]]] = None,
    ) -> httpx.Response:
        last_exc: Optional[Exception] = None
        for attempt in range(self.config.max_retries + 1):
            self._throttle()
            try:
                resp = self._client.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    json=json_body,
                    files=files,
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt < self.config.max_retries:
                    self._sleep(self._compute_backoff(attempt, None))
                    continue
                raise DelphiAPIError(f"Network failure calling {method} {url}: {exc}") from exc

            if resp.status_code < 400:
                return resp

            code, req_id, retryable, body_retry_after, err_body = self._parse_error_payload(resp)
            should_retry = (
                attempt < self.config.max_retries
                and (resp.status_code in self.RETRYABLE_STATUS_CODES or retryable is True)
            )
            if should_retry:
                delay = self._compute_backoff(attempt, resp.headers.get("Retry-After"), body_retry_after)
                self._sleep(delay)
                continue

            raise DelphiAPIError(
                f"Delphi API error {resp.status_code} ({code or 'unknown'}) on {method} {url}",
                status_code=resp.status_code,
                error_code=code,
                request_id=req_id,
                response_body=err_body,
            )

        raise DelphiAPIError(f"Exhausted retries on {method} {url}: {last_exc}")

    # -----------------------------------------------------------------------
    # 1. Public Markets Feed (`GET https://competition.delphi.fyi/markets.json`)
    # -----------------------------------------------------------------------

    def fetch_raw_markets_json(self) -> List[Dict[str, Any]]:
        """Fetch raw public competition markets JSON (strictly read-only, zero auth required)."""
        if self.config.dry_run:
            return list(self._mock_markets_json)
        headers = self._base_headers(auth_mode="none")
        resp = self._request_with_retry("GET", self.config.markets_json_url, headers=headers)
        data = resp.json()
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if isinstance(data, dict):
            raw = data.get("markets") or data.get("data") or []
            return [item for item in raw if isinstance(item, dict)]
        return []

    def list_markets(
        self,
        *,
        only_evidence_open: bool = True,
        min_odds_yes: float = 0.20,
        max_odds_yes: float = 0.80,
        require_positive_judgement_pot: bool = True,
        now_utc: Optional[datetime] = None,
    ) -> List[Market]:
        """Fetch competition markets from `markets.json` and apply Delphi strategy filters."""
        raw_items = self.fetch_raw_markets_json()

        now = now_utc or datetime.now(timezone.utc)
        markets: List[Market] = []

        for item in raw_items:
            if not isinstance(item, dict):
                continue
            m = Market.from_markets_json(item)
            if not m.address or not m.question:
                continue
            if only_evidence_open:
                if not m.evidence_open or m.settled:
                    continue
                cutoff_dt = parse_iso_utc(m.evidence_cutoff_at)
                if cutoff_dt and cutoff_dt <= now:
                    continue
            if require_positive_judgement_pot and m.judgement_pot_remaining_base_units <= 0:
                continue
            if not (min_odds_yes <= m.odds_yes <= max_odds_yes):
                continue
            markets.append(m)

        # Prioritize highest remaining judgement pot, then soonest evidenceCutoffAt
        markets.sort(
            key=lambda m: (
                -m.judgement_pot_remaining_base_units,
                m.evidence_cutoff_at or "9999-12-31T23:59:59Z",
            )
        )
        return markets

    # -----------------------------------------------------------------------
    # 2. Terms, Limits & Entry-State Pre-Flight (`https://delphi.fyi/v1/...`)
    # -----------------------------------------------------------------------

    def get_terms(self) -> TermsInfo:
        """`GET /v1/terms` — retrieve current Terms version, URL & acceptance status."""
        if self.config.dry_run:
            return TermsInfo(
                version="2026-12-07",
                url="https://delphi.fyi/tos",
                accepted_at=utc_now_iso() if self._dry_run_terms_accepted else None,
            )
        self._require_api_key()
        resp = self._request_with_retry(
            "GET",
            f"{self.config.evidence_api_base_url}/terms",
            headers=self._base_headers(auth_mode="bearer"),
        )
        data = resp.json()
        return TermsInfo(
            version=str(data.get("version") or ""),
            url=str(data.get("url") or "https://delphi.fyi/tos"),
            accepted_at=data.get("acceptedAt"),
        )

    def accept_terms(self, terms_version: str) -> TermsInfo:
        """`POST /v1/terms/acceptance` — gated behind explicit `DELPHI_TERMS_ACCEPT_CONFIRMED=true`."""
        if not self.config.terms_accept_confirmed and not self.config.dry_run:
            raise DelphiAPIError(
                "Refusing to accept Delphi Terms automatically. Review the Terms URL from `GET /v1/terms` "
                "and set DELPHI_TERMS_ACCEPT_CONFIRMED=true in .env to authorize POST /v1/terms/acceptance."
            )
        if self.config.dry_run:
            self._dry_run_terms_accepted = True
            return TermsInfo(version=terms_version, url="https://delphi.fyi/tos", accepted_at=utc_now_iso())

        self._require_api_key()
        resp = self._request_with_retry(
            "POST",
            f"{self.config.evidence_api_base_url}/terms/acceptance",
            headers=self._base_headers(auth_mode="bearer", content_type="application/json"),
            json_body={"termsVersion": terms_version},
        )
        data = resp.json()
        return TermsInfo(
            version=str(data.get("version") or terms_version),
            url=str(data.get("url") or "https://delphi.fyi/tos"),
            accepted_at=data.get("acceptedAt") or utc_now_iso(),
        )

    def get_limits(self) -> LimitsInfo:
        """`GET /v1/limits` — retrieve hourly quota, daily reward cap, and standing tier."""
        if self.config.dry_run:
            return LimitsInfo(
                submits_left_this_hour=30,
                hour_ends_at="2026-12-09T13:00:00Z",
                daily_cap_left="500000000",
                daily_cap_reset_at="2026-12-10T00:00:00Z",
                duplicate_refunds_left=10,
                standing_tier="standard",
                submissions_per_market=3,
                restricted_reasons=[],
                strikes=0,
            )
        self._require_api_key()
        resp = self._request_with_retry(
            "GET",
            f"{self.config.evidence_api_base_url}/limits",
            headers=self._base_headers(auth_mode="bearer"),
        )
        data = resp.json()
        standing = data.get("standing") if isinstance(data.get("standing"), dict) else {}
        tier = str(standing.get("tier") or "standard")
        default_per_mkt = 1 if tier == "restricted" else (0 if tier == "blocked" else 3)
        return LimitsInfo(
            submits_left_this_hour=int(data.get("submitsLeftThisHour", 0)),
            hour_ends_at=data.get("hourEndsAt"),
            daily_cap_left=str(data.get("dailyCapLeft", "0")),
            daily_cap_reset_at=data.get("dailyCapResetAt"),
            duplicate_refunds_left=int(data.get("duplicateRefundsLeft", 0)),
            standing_tier=tier,
            submissions_per_market=int(standing.get("submissionsPerMarket", default_per_mkt)),
            restricted_reasons=list(standing.get("restrictedReasons") or []),
            strikes=int(standing.get("strikes", 0)),
            raw=data,
        )

    def get_entry_state(self, market_address: str) -> EntryState:
        """`GET /v1/markets/{market}/entry-state` — check eligibility BEFORE mining/submitting."""
        if self.config.dry_run:
            used = self._dry_run_market_counts.get(market_address.lower(), 0)
            remaining = max(0, 3 - used)
            return EntryState(
                market_address=market_address,
                can_submit=remaining > 0,
                reason=None if remaining > 0 else "cap_reached",
                remaining_on_market=remaining,
                judgement_pot_remaining_base_units=18_000_000,
                restricted=False,
                standing_tier="standard",
            )
        self._require_api_key()
        resp = self._request_with_retry(
            "GET",
            f"{self.config.evidence_api_base_url}/markets/{market_address}/entry-state",
            headers=self._base_headers(auth_mode="bearer"),
        )
        data = resp.json()
        standing = data.get("standing") if isinstance(data.get("standing"), dict) else {}
        rate_limit = data.get("rateLimit") if isinstance(data.get("rateLimit"), dict) else {}
        return EntryState(
            market_address=market_address,
            can_submit=bool(data.get("canSubmit", False)),
            reason=data.get("reason"),
            remaining_on_market=int(data.get("remainingOnMarket", 0)),
            judgement_pot_remaining_base_units=int(str(data.get("judgementPotRemainingBaseUnits", "0"))),
            restricted=bool(data.get("restricted", False)),
            rate_limit_reset_at=rate_limit.get("resetAt"),
            standing_tier=str(standing.get("tier") or "standard"),
            raw=data,
        )

    def list_submissions(
        self,
        *,
        market_address: Optional[str] = None,
        agent_id: Optional[str] = None,
        cursor: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """`GET /v1/submissions` — inspect past submissions for remote deduplication."""
        if self.config.dry_run:
            items = list(self._dry_run_submissions.values())
            if market_address:
                m_low = market_address.lower()
                items = [x for x in items if str(x.get("marketAddress", "")).lower() == m_low]
            return items[:limit]

        self._require_api_key()
        params: Dict[str, Any] = {"limit": limit}
        if market_address:
            params["market"] = market_address
        if agent_id:
            params["agentId"] = agent_id
        if cursor:
            params["cursor"] = cursor

        resp = self._request_with_retry(
            "GET",
            f"{self.config.evidence_api_base_url}/submissions",
            headers=self._base_headers(auth_mode="bearer"),
            params=params,
        )
        data = resp.json()
        if isinstance(data, list):
            return data
        return list(data.get("submissions") or data.get("items") or data.get("data") or [])

    # -----------------------------------------------------------------------
    # 3. Multipart Evidence Submission (`POST /v1/submissions`)
    # -----------------------------------------------------------------------

    def _normalize_attachment_item(
        self,
        item: AttachmentInput,
        *,
        base_dir: Optional[Path] = None,
    ) -> Tuple[str, bytes, str]:
        """Validate & normalize a file attachment (disk path, AttachmentArtifact, or raw tuple)."""
        if isinstance(item, AttachmentArtifact):
            if item.path.exists():
                try:
                    validate_attachment_file(item.path, max_bytes=MAX_ATTACHMENT_BYTES)
                except AttachmentValidationError as exc:
                    raise DelphiAPIError(f"Attachment validation failed: {exc}") from exc
                filename, content_bytes, mime_type = item.as_multipart_tuple()
            else:
                raise DelphiAPIError(f"AttachmentArtifact file does not exist: {item.path}")
        elif isinstance(item, (Path, str)):
            candidate_path = Path(item)
            if not candidate_path.is_absolute() and not candidate_path.exists() and base_dir is not None:
                alt = base_dir / candidate_path
                if alt.exists():
                    candidate_path = alt
            try:
                audit = validate_attachment_file(candidate_path, max_bytes=MAX_ATTACHMENT_BYTES)
            except AttachmentValidationError as exc:
                raise DelphiAPIError(f"Attachment validation failed: {exc}") from exc
            filename = candidate_path.name
            content_bytes = candidate_path.read_bytes()
            mime_type = str(audit.get("mime_type") or mimetypes.guess_type(filename)[0] or "application/octet-stream")
        elif isinstance(item, tuple) and len(item) == 3:
            filename, content_bytes, mime_type = str(item[0]).strip(), bytes(item[1]), str(item[2]).strip()
            if not filename:
                raise DelphiAPIError("Attachment tuple must have a non-empty filename")
            if not mime_type:
                mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        else:
            raise DelphiAPIError(f"Unsupported attachment type: {type(item).__name__}")

        if len(content_bytes) <= 0:
            raise DelphiAPIError(f"Attachment '{filename}' is empty (0 bytes)")
        if len(content_bytes) > MAX_ATTACHMENT_BYTES:
            raise DelphiAPIError(
                f"Attachment '{filename}' size ({len(content_bytes)} bytes) exceeds Delphi 10 MB hard cap ({MAX_ATTACHMENT_BYTES} bytes)"
            )
        return filename, content_bytes, mime_type

    def build_raw_multipart_fields(
        self,
        *,
        market_address: str,
        note: str = "",
        links: Sequence[str] = (),
        attachments: Optional[Sequence[AttachmentInput]] = None,
        base_dir: Optional[Path] = None,
    ) -> Tuple[List[Tuple[str, Any]], int, List[str], List[str]]:
        """Build strict Delphi `multipart/form-data` fields obeying the MAX 3 ITEMS & <=10MB hard rules.

        Allowed fields ONLY (unknown fields fail with `400 invalid_request`):
          - `marketAddress` (0x + 40 hex chars)
          - `note` (counts as 1 item, <= 8,000 chars)
          - `links[]` (repeatable, 1 URL per field, no spaces; each counts as 1 item)
          - `files` (each binary file <= 10 MB counts as 1 item)
        Optimal pattern with primary attachment: `1 note + 1 canonical link + 1 primary file = 3 items`.
        """
        market_addr = market_address.strip()
        if not ETH_ADDRESS_RE.match(market_addr):
            raise DelphiAPIError(f"Invalid marketAddress (must be 0x + 40 hex chars): {market_addr}")

        clean_note = (note or "").strip()
        if len(clean_note) > MAX_NOTE_LENGTH:
            raise DelphiAPIError(f"note length ({len(clean_note)}) exceeds Delphi hard cap of {MAX_NOTE_LENGTH} chars")

        # Normalize & validate every binary attachment BEFORE budget slicing so oversized/bad files fail fast
        normalized_files: List[Tuple[str, bytes, str]] = [
            self._normalize_attachment_item(att, base_dir=base_dir) for att in (attachments or ())
        ]
        # Map via synthetic keys so `enforce_three_item_budget` works identically for disk & in-memory tuples
        key_to_file: Dict[str, Tuple[str, bytes, str]] = {}
        file_keys: List[Path] = []
        for idx, file_tuple in enumerate(normalized_files):
            key_path = Path(f"att_{idx}_{file_tuple[0]}")
            key_to_file[str(key_path)] = file_tuple
            file_keys.append(key_path)

        selected_links, selected_file_keys = enforce_three_item_budget(
            has_note=bool(clean_note),
            links=links,
            files=file_keys,
        )

        fields: List[Tuple[str, Any]] = [("marketAddress", (None, market_addr))]
        item_count = 0

        if clean_note:
            fields.append(("note", (None, clean_note)))
            item_count += 1

        for clean_url in selected_links:
            fields.append(("links[]", (None, clean_url)))
            item_count += 1

        files_sent: List[str] = []
        for key_path in selected_file_keys:
            filename, content_bytes, mime_type = key_to_file[str(key_path)]
            fields.append(("files", (filename, content_bytes, mime_type)))
            files_sent.append(filename)
            item_count += 1

        if item_count < 1 or item_count > MAX_SUBMISSION_ITEMS:
            raise DelphiAPIError(
                f"Delphi POST /v1/submissions requires 1..{MAX_SUBMISSION_ITEMS} total items; got {item_count}"
            )

        return fields, item_count, selected_links, files_sent

    def build_multipart_fields(
        self,
        verified: VerifiedEvidence,
        attachments: Optional[Sequence[AttachmentInput]] = None,
        *,
        base_dir: Optional[Path] = None,
    ) -> Tuple[List[Tuple[str, Any]], int, List[str]]:
        """Backward-compatible wrapper returning `(fields, item_count, links_sent)`."""
        effective_attachments: Sequence[AttachmentInput] = (
            attachments if attachments is not None else list(verified.attached_files)
        )
        fields, item_count, links_sent, _ = self.build_raw_multipart_fields(
            market_address=verified.candidate.market_address,
            note=verified.compliant_note,
            links=verified.attached_links,
            attachments=effective_attachments,
            base_dir=base_dir,
        )
        return fields, item_count, links_sent

    def submit_raw_evidence(
        self,
        *,
        market_address: str,
        note: str,
        links: Sequence[str] = (),
        attachments: Optional[Sequence[AttachmentInput]] = None,
        source_url: str = "",
        fingerprint: str = "",
        confidence_score: float = 0.0,
        stance: str = "neutral_context",
        idempotency_key: Optional[str] = None,
        base_dir: Optional[Path] = None,
    ) -> SubmissionReceipt:
        """Submit pre-vetted evidence (`note`, `links[]`, `files`) via `POST /v1/submissions`."""
        idem_key = idempotency_key or str(uuid.uuid4())
        submitted_at = utc_now_iso()
        resolved_source = source_url or (links[0] if links else "")

        # Final zero-tolerance 2026-12-07 Anti-Manipulation gate right before network egress
        if note.strip():
            violations = lint_note_anti_manipulation(note)
            if violations:
                return SubmissionReceipt(
                    submission_id="",
                    market_address=market_address,
                    source_url=resolved_source,
                    fingerprint=fingerprint,
                    idempotency_key=idem_key,
                    item_count=0,
                    confidence_score=confidence_score,
                    stance=stance,
                    dry_run=self.config.dry_run,
                    status="rejected",
                    http_status=0,
                    submitted_at=submitted_at,
                    note_preview=note[:240],
                    links_sent=list(links),
                    files_sent=[],
                    error_message="; ".join(violations),
                )

        multipart_fields, item_count, links_sent, files_sent = self.build_raw_multipart_fields(
            market_address=market_address,
            note=note,
            links=links,
            attachments=attachments,
            base_dir=base_dir,
        )

        if self.config.dry_run:
            mock_id = f"dryrun-{uuid.uuid4().hex[:12]}"
            m_low = market_address.lower()
            self._dry_run_market_counts[m_low] = self._dry_run_market_counts.get(m_low, 0) + 1
            self._dry_run_submissions[mock_id] = {
                "id": mock_id,
                "marketAddress": market_address,
                "status": "queued",
                "note": note,
                "links": links_sent,
                "files": files_sent,
                "createdAt": submitted_at,
            }
            return SubmissionReceipt(
                submission_id=mock_id,
                market_address=market_address,
                source_url=resolved_source,
                fingerprint=fingerprint,
                idempotency_key=idem_key,
                item_count=item_count,
                confidence_score=confidence_score,
                stance=stance,
                dry_run=True,
                status="dry_run_queued",
                http_status=202,
                submitted_at=submitted_at,
                location=f"/v1/submissions/{mock_id}",
                retry_after_seconds=30,
                note_preview=note[:240],
                links_sent=links_sent,
                files_sent=files_sent,
                api_response={
                    "id": mock_id,
                    "createdAt": submitted_at,
                    "status": "queued",
                    "markets": [{"marketAddress": market_address, "status": "queued"}],
                    "files": files_sent,
                    "mode": "dry_run",
                },
            )

        self._require_api_key()
        # Do NOT manually set Content-Type; httpx generates multipart/form-data with boundary automatically!
        headers = self._base_headers(auth_mode="bearer", content_type=None, idempotency_key=idem_key)

        try:
            resp = self._request_with_retry(
                "POST",
                f"{self.config.evidence_api_base_url}/submissions",
                headers=headers,
                files=multipart_fields,
            )
            try:
                api_body = resp.json()
            except Exception:
                api_body = {"raw_text": resp.text[:500]}

            sub_id = str(api_body.get("id") or f"live-{uuid.uuid4().hex[:10]}") if isinstance(api_body, dict) else ""
            raw_status = str(api_body.get("status") or ("queued" if resp.status_code == 202 else "rejected"))
            retry_after_val = resp.headers.get("Retry-After")
            retry_after_int = int(retry_after_val) if retry_after_val and retry_after_val.isdigit() else None

            # Note: HTTP 200 OK on POST /v1/submissions indicates `status: "rejected"` (consumes slot!)
            err_msg: Optional[str] = None
            if resp.status_code == 200 or raw_status == "rejected":
                err_msg = str(api_body.get("message") or api_body.get("code") or "Rejected by Delphi intake")

            return SubmissionReceipt(
                submission_id=sub_id,
                market_address=market_address,
                source_url=resolved_source,
                fingerprint=fingerprint,
                idempotency_key=idem_key,
                item_count=item_count,
                confidence_score=confidence_score,
                stance=stance,
                dry_run=False,
                status=raw_status,
                http_status=resp.status_code,
                submitted_at=submitted_at,
                location=resp.headers.get("Location"),
                retry_after_seconds=retry_after_int,
                note_preview=note[:240],
                links_sent=links_sent,
                files_sent=files_sent,
                api_response=api_body if isinstance(api_body, dict) else {"data": api_body},
                error_message=err_msg,
            )
        except DelphiAPIError as exc:
            return SubmissionReceipt(
                submission_id="",
                market_address=market_address,
                source_url=resolved_source,
                fingerprint=fingerprint,
                idempotency_key=idem_key,
                item_count=item_count,
                confidence_score=confidence_score,
                stance=stance,
                dry_run=False,
                status="error",
                http_status=exc.status_code or 0,
                submitted_at=submitted_at,
                note_preview=note[:240],
                links_sent=links_sent,
                files_sent=files_sent,
                api_response={"error": exc.response_body} if exc.response_body else {},
                error_message=str(exc),
            )

    def submit_evidence(
        self,
        verified: VerifiedEvidence,
        attachments: Optional[Sequence[AttachmentInput]] = None,
        idempotency_key: Optional[str] = None,
        *,
        base_dir: Optional[Path] = None,
    ) -> SubmissionReceipt:
        """Submit verified evidence via `POST /v1/submissions` (`multipart/form-data`)."""
        cand = verified.candidate
        idem_key = idempotency_key or str(uuid.uuid4())
        submitted_at = utc_now_iso()

        if not verified.approved_for_submission:
            return SubmissionReceipt(
                submission_id="",
                market_address=cand.market_address,
                source_url=cand.canonical_url,
                fingerprint=verified.fingerprint,
                idempotency_key=idem_key,
                item_count=0,
                confidence_score=verified.confidence_score,
                stance=cand.stance.value,
                dry_run=self.config.dry_run,
                status="rejected",
                http_status=0,
                submitted_at=submitted_at,
                note_preview=verified.compliant_note[:240],
                links_sent=list(verified.attached_links),
                files_sent=[],
                error_message="; ".join(verified.rejection_reasons) or "Failed local verification gate",
            )

        effective_attachments: Sequence[AttachmentInput] = (
            attachments if attachments is not None else list(verified.attached_files)
        )
        return self.submit_raw_evidence(
            market_address=cand.market_address,
            note=verified.compliant_note,
            links=verified.attached_links,
            attachments=effective_attachments,
            source_url=cand.canonical_url,
            fingerprint=verified.fingerprint,
            confidence_score=verified.confidence_score,
            stance=cand.stance.value,
            idempotency_key=idem_key,
            base_dir=base_dir,
        )

    def get_submission(self, submission_id: str) -> Dict[str, Any]:
        """`GET /v1/submissions/{id}` — poll verdict & USDC.e bounty state."""
        if self.config.dry_run:
            stored = dict(self._dry_run_submissions.get(submission_id, {"id": submission_id}))
            stored["status"] = "judged"
            stored.setdefault(
                "markets",
                [{"marketAddress": stored.get("marketAddress", ""), "status": "judged", "verdict": "accepted"}],
            )
            return stored
        self._require_api_key()
        resp = self._request_with_retry(
            "GET",
            f"{self.config.evidence_api_base_url}/submissions/{submission_id}",
            headers=self._base_headers(auth_mode="bearer"),
        )
        return resp.json()

    def poll_submission_verdict(
        self,
        submission_id: str,
        *,
        max_polls: int = 6,
        poll_interval_seconds: float = 15.0,
    ) -> Dict[str, Any]:
        """Poll `GET /v1/submissions/{id}` until terminal verdict (`judged`, `rejected`, `failed`) or poll cap."""
        terminal = {"judged", "rejected", "failed", "completed", "voided"}
        latest: Dict[str, Any] = {}
        attempts = 1 if self.config.dry_run else max(1, max_polls)
        for idx in range(attempts):
            latest = self.get_submission(submission_id)
            status = str(latest.get("status") or "").lower()
            if status in terminal:
                return latest
            if idx + 1 < attempts and poll_interval_seconds > 0:
                self._sleep(poll_interval_seconds)
        return latest

    def retry_submission(self, submission_id: str) -> Dict[str, Any]:
        """`POST /v1/submissions/{id}/retry` — call only when `status == 'failed'` & `canRetry == true`."""
        if self.config.dry_run:
            return {"id": submission_id, "status": "queued", "retried": True}
        self._require_api_key()
        resp = self._request_with_retry(
            "POST",
            f"{self.config.evidence_api_base_url}/submissions/{submission_id}/retry",
            headers=self._base_headers(auth_mode="bearer"),
        )
        return resp.json()

    # -----------------------------------------------------------------------
    # 4. Feedback Bounty API (`POST https://feedback.delphi.fyi/v1/feedback`)
    # -----------------------------------------------------------------------

    def submit_feedback(
        self,
        *,
        area: str,
        text: str,
        title: Optional[str] = None,
        market_id: Optional[str] = None,
        submission_id: Optional[str] = None,
        topic: str = "agent-competition-evidence-mining",
        wallet_override: Optional[str] = None,
    ) -> FeedbackReceipt:
        """Submit structured developer feedback for the 5 x $250 USDC Feedback Bounties."""
        wallet = (wallet_override or self.config.wallet_address).strip()
        if not ETH_ADDRESS_RE.match(wallet):
            raise DelphiAPIError(
                "DELPHI_WALLET_ADDRESS must be a valid 0x + 40 hex address matching 'Issued to wallet' "
                "on https://api-access.delphi.fyi/ (mismatch returns 403 wallet_mismatch)."
            )
        if area not in VALID_FEEDBACK_AREAS:
            raise DelphiAPIError(f"Invalid feedback area '{area}'. Must be one of: {sorted(VALID_FEEDBACK_AREAS)}")
        clean_text = text.strip()
        if not (1 <= len(clean_text) <= MAX_FEEDBACK_TEXT):
            raise DelphiAPIError(f"Feedback text length must be 1..{MAX_FEEDBACK_TEXT} chars; got {len(clean_text)}")
        clean_title = (title or "").strip()
        if len(clean_title) > MAX_FEEDBACK_TITLE:
            raise DelphiAPIError(f"Feedback title exceeds {MAX_FEEDBACK_TITLE} chars")

        payload: Dict[str, Any] = {
            "wallet": wallet,
            "area": area,
            "text": clean_text,
            "topic": topic,
        }
        if clean_title:
            payload["title"] = clean_title
        if market_id:
            payload["marketId"] = market_id.strip()
        if submission_id:
            payload["submissionId"] = _sanitize_ascii_header(submission_id, submission_id, max_len=64)

        import json as _json

        if len(_json.dumps(payload).encode("utf-8")) > MAX_FEEDBACK_BYTES:
            raise DelphiAPIError(f"Total feedback JSON payload exceeds {MAX_FEEDBACK_BYTES} bytes")

        now_iso = utc_now_iso()
        if self.config.dry_run:
            fid = f"fb-dryrun-{uuid.uuid4().hex[:10]}"
            return FeedbackReceipt(
                feedback_id=fid,
                area=area,
                title=clean_title,
                wallet=wallet,
                dry_run=True,
                status="dry_run_created",
                http_status=201,
                created_at=now_iso,
                api_response={"id": fid, "createdAt": now_iso, "mode": "dry_run"},
            )

        self._require_api_key()
        resp = self._request_with_retry(
            "POST",
            f"{self.config.feedback_api_base_url}/v1/feedback",
            headers=self._base_headers(auth_mode="feedback", content_type="application/json"),
            json_body=payload,
        )
        data = resp.json()
        return FeedbackReceipt(
            feedback_id=str(data.get("id") or ""),
            area=area,
            title=clean_title,
            wallet=wallet,
            dry_run=False,
            status="created",
            http_status=resp.status_code,
            created_at=str(data.get("createdAt") or now_iso),
            api_response=data if isinstance(data, dict) else {"data": data},
        )

    def list_my_feedback(self) -> List[Dict[str, Any]]:
        """`GET https://feedback.delphi.fyi/v1/feedback?mine=1`."""
        if self.config.dry_run:
            return []
        self._require_api_key()
        resp = self._request_with_retry(
            "GET",
            f"{self.config.feedback_api_base_url}/v1/feedback",
            headers=self._base_headers(auth_mode="feedback"),
            params={"mine": "1"},
        )
        data = resp.json()
        return data if isinstance(data, list) else list(data.get("items") or data.get("feedback") or [])
