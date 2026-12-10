"""CLI Orchestrator for the Delphi Autonomous Evidence Mining & Cross-Verification Agent.

100% aligned with Gensyn & Delphi Agent Arena live rules (`track_c_dorahacks/SPECS.md`):
- Pre-flight Terms check (`GET /v1/terms` + gated `POST /v1/terms/acceptance`)
- Pre-flight Quota & Standing check (`GET /v1/limits`: respects `submitsLeftThisHour`
  and `standing.submissionsPerMarket` -> 3 Standard / 1 Restricted / 0 Blocked)
- Live Market Discovery (`GET https://competition.delphi.fyi/markets.json`) filtered to
  `evidenceOpen == true`, `0.20 <= odds.yes <= 0.80`, `potsRemaining.judgement > 0`
- Per-market `GET /v1/markets/{market}/entry-state` & remote dedup via
  `GET /v1/submissions?market=<addr>`
- Primary-source mining + multi-source cross-verification + 2026-12-07 Anti-Manipulation
  linting + 4-part judge-safe note composition
- Multipart submission (`POST /v1/submissions`, max 3 items total: 1 note + <=2 links[])
  targeting `>= 10` high-confidence submissions across `>= 3` distinct markets
- Structured telemetry written to `runs/evidence_log.jsonl`
- Built-in `--check-terms` and `--submit-feedback-json` sub-commands for one-command
  Terms verification & `$250` Feedback Bounty submission!
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import urlparse

# Support both `python agent.py ...` and `python -m delphi_agent.agent ...` (even inside hyphenated git clones like `delphi-evidence-agent`)
if __package__ in (None, ""):
    import types as _types

    _pkg_dir = Path(__file__).resolve().parent
    _pkg_parent = str(_pkg_dir.parent)
    if _pkg_dir.name == "delphi_agent":
        if _pkg_parent not in sys.path:
            sys.path.insert(0, _pkg_parent)
        __package__ = "delphi_agent"
    else:
        if "delphi_agent" not in sys.modules:
            _alias = _types.ModuleType("delphi_agent")
            _alias.__path__ = [str(_pkg_dir)]  # type: ignore[attr-defined]
            _alias.__file__ = str(_pkg_dir / "__init__.py")
            sys.modules["delphi_agent"] = _alias
        __package__ = "delphi_agent"

from .attachments import (
    AttachmentValidationError,
    build_primary_pdf_snapshot,
    build_primary_txt_extract,
    enforce_three_item_budget,
    validate_attachment_file,
)
from .client import DelphiClient, DelphiConfig
from .miner import FetchFn, PrimarySourceMiner, extract_root_domain, normalize_url
from .mock_fixtures import make_mock_fetcher
from .models import (
    EvidenceCandidate,
    EvidenceStance,
    Market,
    ReadyQueueItem,
    SourceTier,
    SubmissionReceipt,
    VerifiedEvidence,
    parse_iso_utc,
    utc_now_iso,
)
from .scanner import format_scan_summary_table, scan_markets_raw
from .verifier import (
    DeduplicationStore,
    EvidenceVerifier,
    compute_evidence_fingerprint,
    lint_note_anti_manipulation,
)


@dataclass(slots=True)
class RunSummary:
    """Structured telemetry summary for an end-to-end evidence mining run."""

    run_id: str
    dry_run: bool
    started_at: str
    finished_at: str
    standing_tier: str
    per_market_cap: int
    markets_scanned: int
    distinct_markets_submitted: int
    candidates_mined: int
    urls_rejected_by_miner: int
    verified_approved: int
    verified_rejected: int
    submissions_succeeded: int
    submissions_failed: int
    target_submissions: int
    min_markets_required: int
    arena_eligibility_met: bool
    log_path: str
    per_market_counts: Dict[str, int] = field(default_factory=dict)
    receipts: List[SubmissionReceipt] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "dry_run": self.dry_run,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "standing_tier": self.standing_tier,
            "per_market_cap": self.per_market_cap,
            "markets_scanned": self.markets_scanned,
            "distinct_markets_submitted": self.distinct_markets_submitted,
            "candidates_mined": self.candidates_mined,
            "urls_rejected_by_miner": self.urls_rejected_by_miner,
            "verified_approved": self.verified_approved,
            "verified_rejected": self.verified_rejected,
            "submissions_succeeded": self.submissions_succeeded,
            "submissions_failed": self.submissions_failed,
            "target_submissions": self.target_submissions,
            "min_markets_required": self.min_markets_required,
            "arena_eligibility_met": self.arena_eligibility_met,
            "log_path": self.log_path,
            "per_market_counts": dict(self.per_market_counts),
        }


@dataclass(slots=True)
class QueueSubmitSummary:
    """Structured telemetry summary for a `--submit-queue` batch execution."""

    run_id: str
    queue_path: str
    dry_run: bool
    started_at: str
    finished_at: str
    standing_tier: str
    per_market_cap: int
    queue_items_loaded: int
    items_submitted: int
    items_failed: int
    items_skipped: int
    distinct_markets_submitted: int
    attachments_uploaded: int
    verdicts_polled: int
    arena_eligibility_met: bool
    log_path: str
    per_market_counts: Dict[str, int] = field(default_factory=dict)
    skipped_details: List[Dict[str, Any]] = field(default_factory=list)
    receipts: List[SubmissionReceipt] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "queue_path": self.queue_path,
            "dry_run": self.dry_run,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "standing_tier": self.standing_tier,
            "per_market_cap": self.per_market_cap,
            "queue_items_loaded": self.queue_items_loaded,
            "items_submitted": self.items_submitted,
            "items_failed": self.items_failed,
            "items_skipped": self.items_skipped,
            "distinct_markets_submitted": self.distinct_markets_submitted,
            "attachments_uploaded": self.attachments_uploaded,
            "verdicts_polled": self.verdicts_polled,
            "arena_eligibility_met": self.arena_eligibility_met,
            "log_path": self.log_path,
            "per_market_counts": dict(self.per_market_counts),
            "skipped_details": list(self.skipped_details),
            "receipts": [r.to_dict() for r in self.receipts],
        }


def _append_jsonl(log_path: Path, event: Dict[str, Any]) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")


def _load_extra_urls_map(urls_file: Optional[Path]) -> Dict[str, List[str]]:
    if not urls_file or not urls_file.exists():
        return {}
    raw = json.loads(urls_file.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        return {str(k).lower(): [str(u) for u in v] for k, v in raw.items() if isinstance(v, list)}
    return {}


class DelphiEvidenceAgent:
    """End-to-end orchestrator aligned with live Delphi Agent Arena rules."""

    def __init__(
        self,
        client: DelphiClient,
        miner: PrimarySourceMiner,
        verifier: EvidenceVerifier,
        log_path: Path,
        target_submissions: int = 10,
        min_markets: int = 3,
        max_per_market: int = 3,  # Matches Delphi Standard standing cap (3/market)
        min_odds_yes: float = 0.20,
        max_odds_yes: float = 0.80,
        now_utc: Optional[datetime] = None,
        attachments_dir: Optional[Path] = None,
        poll_verdict: bool = False,
    ) -> None:
        self.client = client
        self.miner = miner
        self.verifier = verifier
        self.log_path = log_path
        self.target_submissions = target_submissions
        self.min_markets = min_markets
        self.max_per_market = max_per_market
        self.min_odds_yes = min_odds_yes
        self.max_odds_yes = max_odds_yes
        self._now_utc = now_utc
        self.attachments_dir = attachments_dir
        self.poll_verdict = poll_verdict

    def _enrich_and_attach_primary_snapshot(self, item: VerifiedEvidence, market: Market) -> None:
        """Wire InformationValueScorer metadata, judge-fetch signals & auto-PDF/TXT attachments."""
        cand = item.candidate
        meta = cand.raw_metadata if isinstance(cand.raw_metadata, dict) else {}

        info_bd = self.verifier.last_info_scores.get(item.fingerprint)
        if info_bd is None:
            info_bd = self.verifier.score_information_value(cand, market)
        item.information_value_score = info_bd.composite_information_value
        item.information_value_breakdown = info_bd.to_dict()

        if "judge_can_read" in meta:
            item.judge_can_read = bool(meta["judge_can_read"])
        item.needs_attachment = bool(meta.get("needs_attachment", False))

        # Auto-build verified primary PDF/TXT snapshot when judge plain-HTTP fetch fails or needs help
        if item.approved_for_submission and item.needs_attachment and self.attachments_dir is not None and not item.attached_files:
            self.attachments_dir.mkdir(parents=True, exist_ok=True)
            doc_type = str(meta.get("doc_type") or "html").lower()
            safe_slug = f"{market.address[:10]}_{item.fingerprint[:10]}"
            excerpts = [cand.verbatim_quote] + list(cand.supporting_quotes[:2])
            structured_facts = list(meta.get("structured_facts") or [])
            if not structured_facts and cand.numeric_claims:
                structured_facts = [(f"Metric {idx}", val) for idx, val in enumerate(cand.numeric_claims[:8], start=1)]
            try:
                if doc_type in {"json", "csv"}:
                    out_path = self.attachments_dir / f"{safe_slug}.txt"
                    artifact = build_primary_txt_extract(
                        title=cand.title,
                        canonical_url=cand.canonical_url,
                        published_utc=cand.published_at,
                        source_domain=cand.root_domain,
                        verbatim_excerpts=excerpts,
                        structured_facts=structured_facts,
                        out_path=out_path,
                        market_question=market.question,
                        resolution_criteria=market.resolution_criteria,
                        content_hash_override=str(meta.get("content_sha256") or "") or None,
                    )
                else:
                    out_path = self.attachments_dir / f"{safe_slug}.pdf"
                    artifact = build_primary_pdf_snapshot(
                        title=cand.title,
                        canonical_url=cand.canonical_url,
                        published_utc=cand.published_at,
                        source_domain=cand.root_domain,
                        verbatim_excerpts=excerpts,
                        structured_facts=structured_facts,
                        out_path=out_path,
                        market_question=market.question,
                        resolution_criteria=market.resolution_criteria,
                        content_hash_override=str(meta.get("content_sha256") or "") or None,
                    )
                sel_links, sel_files = enforce_three_item_budget(
                    has_note=bool(item.compliant_note.strip()),
                    links=item.attached_links,
                    files=[artifact],
                )
                item.attached_links = sel_links
                item.attached_files = [str(p) for p in sel_files]
                re_bd = self.verifier.score_information_value(
                    cand,
                    market,
                    has_attachment=bool(sel_files),
                    attachment_paths=sel_files,
                )
                item.information_value_score = re_bd.composite_information_value
                item.information_value_breakdown = re_bd.to_dict()
            except AttachmentValidationError:
                pass

    @staticmethod
    def _resolve_attachment_path(raw_path: str, queue_path: Path) -> Path:
        p = Path(raw_path)
        if p.exists():
            return p
        pkg_dir = Path(__file__).resolve().parent
        for base in (queue_path.parent, queue_path.parent.parent, pkg_dir):
            cand = base / p
            if cand.exists():
                return cand
        return p

    def _load_queue_items(self, queue_path: Path) -> List[ReadyQueueItem]:
        raw = json.loads(queue_path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            entries = raw
        elif isinstance(raw, dict):
            entries = raw.get("submissions") or raw.get("queue") or raw.get("items") or []
        else:
            entries = []
        items = [
            ReadyQueueItem.from_dict(entry, index=idx)
            for idx, entry in enumerate(entries, start=1)
            if isinstance(entry, dict)
        ]
        # Respect explicit priority_rank first, then earliest evidenceCutoffAt, then highest market EV
        items.sort(
            key=lambda it: (
                it.priority_rank,
                it.evidence_cutoff_at or "9999-12-31T23:59:59Z",
                -it.market_ev_score,
            )
        )
        return items

    def submit_queue(
        self,
        queue_path: Path,
        *,
        max_submissions: Optional[int] = None,
        poll_verdict: bool = True,
        allow_expired: bool = False,
    ) -> QueueSubmitSummary:
        """Submit a pre-vetted `runs/ready_evidence_queue.json` with full live Delphi pre-flight guards.

        Before EVERY live POST:
          1. `GET /v1/terms` (+ gated `POST /v1/terms/acceptance`)
          2. `GET /v1/limits` (respects hourly quota & standing tier per-market cap)
          3. Per-market `GET /v1/markets/{addr}/entry-state` (`canSubmit`, `remainingOnMarket`)
          4. Per-market `GET /v1/submissions?market={addr}` remote deduplication sync
          5. Re-validates 2026-12-07 anti-manipulation lint, `<=10MB`/`<=20p` attachments, and `<=3` items cap
          6. Submits multipart `POST /v1/submissions`, optionally polls `GET /v1/submissions/{id}`, logs receipts!
        """
        started_at = utc_now_iso()
        run_id = f"queue-{started_at.replace(':', '').replace('-', '')}"
        now_dt = self._now_utc or parse_iso_utc(started_at)

        items = self._load_queue_items(queue_path)
        terms_state = self.ensure_terms_accepted()
        limits = self.client.get_limits()

        effective_per_market_cap = min(self.max_per_market, limits.submissions_per_market)
        requested_limit = max_submissions if max_submissions is not None else len(items)
        effective_budget = min(requested_limit, limits.submits_left_this_hour)

        _append_jsonl(
            self.log_path,
            {
                "event": "queue_run_started",
                "run_id": run_id,
                "timestamp": started_at,
                "dry_run": self.client.config.dry_run,
                "queue_path": str(queue_path),
                "queue_items_loaded": len(items),
                "terms": terms_state,
                "standing_tier": limits.standing_tier,
                "submits_left_this_hour": limits.submits_left_this_hour,
                "effective_per_market_cap": effective_per_market_cap,
                "effective_budget": effective_budget,
            },
        )

        receipts: List[SubmissionReceipt] = []
        skipped_details: List[Dict[str, Any]] = []
        per_market_counts: Dict[str, int] = {}
        market_entry_cache: Dict[str, Any] = {}
        succeeded = 0
        failed = 0
        attachments_uploaded = 0
        verdicts_polled = 0

        if limits.standing_tier == "blocked" or effective_budget <= 0:
            skipped_details.append({"queue_id": "*", "reason": f"standing={limits.standing_tier}, budget={effective_budget}"})
        else:
            for item in items:
                if succeeded >= effective_budget:
                    skipped_details.append({"queue_id": item.queue_id, "reason": "hourly_or_run_submission_cap_reached"})
                    continue

                m_addr = item.market_address
                m_low = m_addr.lower()

                # 1. Cutoff expiry guard
                if not allow_expired and now_dt is not None and item.evidence_cutoff_at:
                    cutoff_dt = parse_iso_utc(item.evidence_cutoff_at)
                    if cutoff_dt is not None and cutoff_dt <= now_dt:
                        reason = f"evidenceCutoffAt expired ({item.evidence_cutoff_at})"
                        skipped_details.append({"queue_id": item.queue_id, "market_address": m_addr, "reason": reason})
                        _append_jsonl(self.log_path, {"event": "queue_item_skipped", "run_id": run_id, "queue_id": item.queue_id, "market_address": m_addr, "reason": reason})
                        continue

                # 2. Live per-market entry-state & remote dedup sync (once per distinct market)
                if m_low not in market_entry_cache:
                    entry = self.client.get_entry_state(m_addr)
                    market_entry_cache[m_low] = entry
                    if entry.can_submit and entry.remaining_on_market > 0:
                        remote_subs = self.client.list_submissions(market_address=m_addr)
                        self.verifier.dedup_store.ingest_remote_submissions(m_addr, remote_subs)
                entry = market_entry_cache[m_low]

                if not entry.can_submit or entry.remaining_on_market <= 0:
                    reason = f"entry_state blocked ({entry.reason or 'cannot_submit'}, remaining={entry.remaining_on_market})"
                    skipped_details.append({"queue_id": item.queue_id, "market_address": m_addr, "reason": reason})
                    _append_jsonl(self.log_path, {"event": "queue_item_skipped", "run_id": run_id, "queue_id": item.queue_id, "market_address": m_addr, "reason": reason})
                    continue

                sent_here = per_market_counts.get(m_addr, 0)
                allowed_here = min(effective_per_market_cap, entry.remaining_on_market)
                if sent_here >= allowed_here:
                    reason = f"per_market_cap_reached ({sent_here}/{allowed_here})"
                    skipped_details.append({"queue_id": item.queue_id, "market_address": m_addr, "reason": reason})
                    _append_jsonl(self.log_path, {"event": "queue_item_skipped", "run_id": run_id, "queue_id": item.queue_id, "market_address": m_addr, "reason": reason})
                    continue

                # 3. Hardened 2026-12-07 Anti-Manipulation re-check
                note_violations = lint_note_anti_manipulation(item.note)
                if note_violations:
                    reason = "; ".join(note_violations)
                    skipped_details.append({"queue_id": item.queue_id, "market_address": m_addr, "reason": reason})
                    _append_jsonl(self.log_path, {"event": "queue_item_skipped", "run_id": run_id, "queue_id": item.queue_id, "market_address": m_addr, "reason": reason})
                    continue

                # 4. Remote + local deduplication check BEFORE live POST
                canon_url = normalize_url(item.canonical_url or (item.links[0] if item.links else ""))
                quote_text = item.verbatim_quote or item.note[:260]
                fp = item.fingerprint or compute_evidence_fingerprint(m_addr, canon_url, quote_text)
                dom = item.source_domain or extract_root_domain(urlparse(canon_url).netloc)
                dedup_cand = EvidenceCandidate(
                    market_address=m_addr,
                    source_url=canon_url,
                    canonical_url=canon_url,
                    domain=dom,
                    root_domain=dom,
                    source_tier=SourceTier.TIER_1_GOV_REGULATOR,
                    authority_score=1.0,
                    title=item.queue_id,
                    published_at=item.published_at,
                    fetched_at=utc_now_iso(),
                    verbatim_quote=quote_text,
                    quote_verified_in_body=True,
                )
                dup_reason = self.verifier.dedup_store.check_duplicate(dedup_cand, fp)
                if dup_reason:
                    skipped_details.append({"queue_id": item.queue_id, "market_address": m_addr, "reason": dup_reason})
                    _append_jsonl(self.log_path, {"event": "queue_item_skipped", "run_id": run_id, "queue_id": item.queue_id, "market_address": m_addr, "reason": dup_reason})
                    continue

                # 5. Resolve & audit attachments on disk + enforce strict <=3 items budget
                resolved_files: List[Path] = []
                attachment_err: Optional[str] = None
                for f_str in item.files:
                    f_path = self._resolve_attachment_path(f_str, queue_path)
                    try:
                        validate_attachment_file(f_path)
                        resolved_files.append(f_path)
                    except AttachmentValidationError as exc:
                        attachment_err = str(exc)
                        break
                if attachment_err:
                    skipped_details.append({"queue_id": item.queue_id, "market_address": m_addr, "reason": attachment_err})
                    _append_jsonl(self.log_path, {"event": "queue_item_skipped", "run_id": run_id, "queue_id": item.queue_id, "market_address": m_addr, "reason": attachment_err})
                    continue

                sel_links, sel_files = enforce_three_item_budget(
                    has_note=bool(item.note.strip()),
                    links=item.links,
                    files=resolved_files,
                )

                # 6. Live / Dry-Run multipart POST /v1/submissions
                receipt = self.client.submit_raw_evidence(
                    market_address=m_addr,
                    note=item.note,
                    links=sel_links,
                    attachments=sel_files,
                    source_url=canon_url,
                    fingerprint=fp,
                    confidence_score=item.confidence_score,
                    stance=item.stance,
                    base_dir=queue_path.parent,
                )
                receipts.append(receipt)

                if receipt.status in {"queued", "judging", "judged", "dry_run_queued"} and receipt.http_status in {201, 202}:
                    succeeded += 1
                    per_market_counts[m_addr] = sent_here + 1
                    attachments_uploaded += len(receipt.files_sent)
                    self.verifier.dedup_store.record(dedup_cand, fp)

                    # 7. Poll verdict & log receipt
                    if poll_verdict and receipt.submission_id:
                        verdict = self.client.poll_submission_verdict(
                            receipt.submission_id,
                            max_polls=1 if self.client.config.dry_run else 4,
                            poll_interval_seconds=0.0 if self.client.config.dry_run else 10.0,
                        )
                        receipt.verdict_poll = verdict
                        verdicts_polled += 1
                        _append_jsonl(
                            self.log_path,
                            {
                                "event": "verdict_polled",
                                "run_id": run_id,
                                "timestamp": utc_now_iso(),
                                "queue_id": item.queue_id,
                                "submission_id": receipt.submission_id,
                                "market_address": m_addr,
                                "verdict": verdict,
                            },
                        )
                else:
                    failed += 1

                _append_jsonl(
                    self.log_path,
                    {
                        "event": "evidence_submission",
                        "run_id": run_id,
                        "queue_id": item.queue_id,
                        "timestamp": receipt.submitted_at,
                        "submission_id": receipt.submission_id,
                        "market_address": receipt.market_address,
                        "source_url": receipt.source_url,
                        "links_sent": receipt.links_sent,
                        "files_sent": receipt.files_sent,
                        "item_count": receipt.item_count,
                        "idempotency_key": receipt.idempotency_key,
                        "internal_confidence_score": round(receipt.confidence_score, 4),
                        "information_value_score": round(item.information_value_score, 4),
                        "anti_manipulation_clean": True,
                        "fingerprint": receipt.fingerprint,
                        "status": receipt.status,
                        "http_status": receipt.http_status,
                        "location": receipt.location,
                        "retry_after_seconds": receipt.retry_after_seconds,
                        "dry_run": receipt.dry_run,
                        "error_message": receipt.error_message,
                    },
                )

        finished_at = utc_now_iso()
        distinct_markets = len(per_market_counts)
        eligibility_met = succeeded >= self.target_submissions and distinct_markets >= self.min_markets

        summary = QueueSubmitSummary(
            run_id=run_id,
            queue_path=str(queue_path),
            dry_run=self.client.config.dry_run,
            started_at=started_at,
            finished_at=finished_at,
            standing_tier=limits.standing_tier,
            per_market_cap=effective_per_market_cap,
            queue_items_loaded=len(items),
            items_submitted=succeeded,
            items_failed=failed,
            items_skipped=len(skipped_details),
            distinct_markets_submitted=distinct_markets,
            attachments_uploaded=attachments_uploaded,
            verdicts_polled=verdicts_polled,
            arena_eligibility_met=eligibility_met,
            log_path=str(self.log_path),
            per_market_counts=per_market_counts,
            skipped_details=skipped_details,
            receipts=receipts,
        )
        _append_jsonl(
            self.log_path,
            {
                "event": "queue_run_completed",
                **{k: v for k, v in summary.to_dict().items() if k != "receipts"},
            },
        )
        return summary

    def ensure_terms_accepted(self) -> Dict[str, Any]:
        """Check `GET /v1/terms`; accept only if user set `DELPHI_TERMS_ACCEPT_CONFIRMED=true`."""
        terms = self.client.get_terms()
        if not terms.is_accepted:
            if self.client.config.terms_accept_confirmed or self.client.config.dry_run:
                terms = self.client.accept_terms(terms.version)
            else:
                raise RuntimeError(
                    f"Delphi Terms version '{terms.version}' ({terms.url}) have not been accepted yet. "
                    "Review the Terms URL and set DELPHI_TERMS_ACCEPT_CONFIRMED=true in .env."
                )
        return {"version": terms.version, "url": terms.url, "acceptedAt": terms.accepted_at}

    def run(
        self,
        extra_urls_by_market: Optional[Dict[str, List[str]]] = None,
        markets_override: Optional[Sequence[Market]] = None,
    ) -> RunSummary:
        started_at = utc_now_iso()
        run_id = f"run-{started_at.replace(':', '').replace('-', '')}"
        extra_map = {k.lower(): v for k, v in (extra_urls_by_market or {}).items()}

        # Pre-flight 1: Terms acceptance check
        terms_state = self.ensure_terms_accepted()

        # Pre-flight 2: Limits & standing tier check (`GET /v1/limits`)
        limits = self.client.get_limits()
        effective_per_market_cap = min(self.max_per_market, limits.submissions_per_market)
        effective_target = min(self.target_submissions, limits.submits_left_this_hour)

        # Pre-flight 3: Fetch & strategy-filter eligible markets (`markets.json`)
        markets = (
            list(markets_override)
            if markets_override is not None
            else self.client.list_markets(
                only_evidence_open=True,
                min_odds_yes=self.min_odds_yes,
                max_odds_yes=self.max_odds_yes,
                require_positive_judgement_pot=True,
                now_utc=self._now_utc,
            )
        )

        _append_jsonl(
            self.log_path,
            {
                "event": "run_started",
                "run_id": run_id,
                "timestamp": started_at,
                "dry_run": self.client.config.dry_run,
                "terms": terms_state,
                "standing_tier": limits.standing_tier,
                "submits_left_this_hour": limits.submits_left_this_hour,
                "effective_per_market_cap": effective_per_market_cap,
                "markets_discovered": len(markets),
                "target_submissions": self.target_submissions,
                "min_markets": self.min_markets,
            },
        )

        all_candidates_count = 0
        verified_approved_count = 0
        verified_rejected_count = 0
        per_market_approved: Dict[str, List[VerifiedEvidence]] = {}
        per_market_remaining_cap: Dict[str, int] = {}

        # Phase 1: Per-market entry-state check -> remote dedup sync -> primary mining -> cross-verification
        if limits.standing_tier != "blocked" and effective_target > 0:
            for market in markets:
                entry = self.client.get_entry_state(market.address)
                if not entry.can_submit or entry.remaining_on_market <= 0:
                    _append_jsonl(
                        self.log_path,
                        {
                            "event": "market_skipped",
                            "run_id": run_id,
                            "timestamp": utc_now_iso(),
                            "market_address": market.address,
                            "reason": entry.reason or "cannot_submit",
                            "remaining_on_market": entry.remaining_on_market,
                        },
                    )
                    continue

                # Sync prior remote submissions on this market into local DeduplicationStore
                remote_subs = self.client.list_submissions(market_address=market.address)
                self.verifier.dedup_store.ingest_remote_submissions(market.address, remote_subs)

                extra_urls = extra_map.get(market.address.lower(), [])
                candidates = self.miner.collect_for_market(market, candidate_urls=extra_urls)
                all_candidates_count += len(candidates)

                verified_list = self.verifier.verify_batch(
                    market,
                    candidates,
                    record_approved=False,
                    enforce_single_direction=True,
                )
                for verified_item in verified_list:
                    self._enrich_and_attach_primary_snapshot(verified_item, market)

                approved = [v for v in verified_list if v.approved_for_submission]
                approved.sort(
                    key=lambda v: (
                        round(0.55 * v.confidence_score + 0.45 * v.information_value_score, 4),
                        v.confidence_score,
                    ),
                    reverse=True,
                )
                rejected = [v for v in verified_list if not v.approved_for_submission]
                verified_approved_count += len(approved)
                verified_rejected_count += len(rejected)

                cap_for_market = min(effective_per_market_cap, entry.remaining_on_market)
                per_market_remaining_cap[market.address] = cap_for_market
                per_market_approved[market.address] = approved[:cap_for_market]

                _append_jsonl(
                    self.log_path,
                    {
                        "event": "market_verified",
                        "run_id": run_id,
                        "timestamp": utc_now_iso(),
                        "market_address": market.address,
                        "question": market.question,
                        "odds_yes": market.odds_yes,
                        "judgement_pot_remaining_usdc": round(market.judgement_pot_remaining_usdc, 4),
                        "remaining_slots": cap_for_market,
                        "candidates_mined": len(candidates),
                        "approved_count": len(approved),
                        "rejected_count": len(rejected),
                        "rejected_reasons": [
                            {"url": r.candidate.canonical_url, "reasons": r.rejection_reasons}
                            for r in rejected
                        ],
                    },
                )

        # Phase 2: Round-robin selection across distinct markets to guarantee >=3 markets coverage
        selected_queue: List[VerifiedEvidence] = []
        market_queues: Dict[str, List[VerifiedEvidence]] = {
            addr: list(items) for addr, items in per_market_approved.items() if items
        }

        while len(selected_queue) < effective_target and any(market_queues.values()):
            progressed = False
            for addr in list(market_queues.keys()):
                if len(selected_queue) >= effective_target:
                    break
                if market_queues[addr]:
                    selected_queue.append(market_queues[addr].pop(0))
                    progressed = True
            if not progressed:
                break

        # Phase 3: Submit via multipart/form-data and record fingerprints upon acceptance/queueing
        receipts: List[SubmissionReceipt] = []
        per_market_counts: Dict[str, int] = {}
        succeeded = 0
        failed = 0

        for item in selected_queue:
            receipt = self.client.submit_evidence(item)
            receipts.append(receipt)
            if receipt.status in {"queued", "judging", "judged", "dry_run_queued"} and receipt.http_status in {201, 202}:
                succeeded += 1
                per_market_counts[item.candidate.market_address] = (
                    per_market_counts.get(item.candidate.market_address, 0) + 1
                )
                self.verifier.dedup_store.record(item.candidate, item.fingerprint)
                if self.poll_verdict and receipt.submission_id:
                    receipt.verdict_poll = self.client.poll_submission_verdict(
                        receipt.submission_id,
                        max_polls=1 if self.client.config.dry_run else 4,
                        poll_interval_seconds=0.0 if self.client.config.dry_run else 10.0,
                    )
            else:
                failed += 1

            _append_jsonl(
                self.log_path,
                {
                    "event": "evidence_submission",
                    "run_id": run_id,
                    "timestamp": receipt.submitted_at,
                    "submission_id": receipt.submission_id,
                    "market_address": receipt.market_address,
                    "source_url": receipt.source_url,
                    "source_tier": item.candidate.source_tier.value,
                    "published_at": item.candidate.published_at,
                    "verbatim_quote": item.candidate.verbatim_quote,
                    "links_sent": receipt.links_sent,
                    "files_sent": receipt.files_sent,
                    "item_count": receipt.item_count,
                    "idempotency_key": receipt.idempotency_key,
                    "internal_stance": receipt.stance,
                    "internal_confidence_score": round(receipt.confidence_score, 4),
                    "information_value_score": round(item.information_value_score, 4),
                    "judge_can_read": item.judge_can_read,
                    "needs_attachment": item.needs_attachment,
                    "reliability_score": round(item.reliability_score, 4),
                    "freshness_score": round(item.freshness_score, 4),
                    "corroboration_score": round(item.corroboration_score, 4),
                    "corroborating_domains": item.corroborating_domains,
                    "contradictions": len(item.contradictions),
                    "anti_manipulation_clean": len(item.anti_manipulation_violations) == 0,
                    "fingerprint": receipt.fingerprint,
                    "status": receipt.status,
                    "http_status": receipt.http_status,
                    "location": receipt.location,
                    "retry_after_seconds": receipt.retry_after_seconds,
                    "verdict_poll": receipt.verdict_poll,
                    "dry_run": receipt.dry_run,
                    "error_message": receipt.error_message,
                },
            )

        finished_at = utc_now_iso()
        distinct_markets = len(per_market_counts)
        eligibility_met = succeeded >= self.target_submissions and distinct_markets >= self.min_markets

        summary = RunSummary(
            run_id=run_id,
            dry_run=self.client.config.dry_run,
            started_at=started_at,
            finished_at=finished_at,
            standing_tier=limits.standing_tier,
            per_market_cap=effective_per_market_cap,
            markets_scanned=len(markets),
            distinct_markets_submitted=distinct_markets,
            candidates_mined=all_candidates_count,
            urls_rejected_by_miner=len(self.miner.rejected_urls),
            verified_approved=verified_approved_count,
            verified_rejected=verified_rejected_count,
            submissions_succeeded=succeeded,
            submissions_failed=failed,
            target_submissions=self.target_submissions,
            min_markets_required=self.min_markets,
            arena_eligibility_met=eligibility_met,
            log_path=str(self.log_path),
            per_market_counts=per_market_counts,
            receipts=receipts,
        )

        _append_jsonl(
            self.log_path,
            {
                "event": "run_completed",
                **summary.to_dict(),
                "miner_rejected_samples": [
                    {"url": u, "reason": r} for u, r in self.miner.rejected_urls[:20]
                ],
            },
        )
        return summary


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="delphi-agent",
        description="Autonomous Evidence Mining & Cross-Verification Agent for Gensyn & Delphi Agent Arena",
    )
    parser.add_argument(
        "--scan-live-markets",
        action="store_true",
        help="Read-only scan of public competition.delphi.fyi/markets.json (ZERO auth/submissions): ranks TOP N highest-EV open markets",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional JSON output path (e.g. runs/live_candidates_preview.json for --scan-live-markets)",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=5,
        help="Number of top highest-EV markets to highlight in --scan-live-markets (default: 5)",
    )
    parser.add_argument(
        "--min-hours-remaining",
        type=float,
        default=0.5,
        help="Minimum remaining hours before evidenceCutoffAt for --scan-live-markets (default: 0.5)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run end-to-end against deterministic offline live-schema mock markets & primary-source web fixtures",
    )
    parser.add_argument(
        "--check-terms",
        action="store_true",
        help="Fetch GET /v1/terms and print current Terms version, URL, and acceptance status without submitting",
    )
    parser.add_argument(
        "--submit-queue",
        type=Path,
        default=None,
        help="Path to a pre-vetted queue JSON (e.g. runs/ready_evidence_queue.json) to submit with live pre-flight, remote dedup, multipart files[] & verdict polling",
    )
    parser.add_argument(
        "--max-submissions",
        type=int,
        default=None,
        help="Optional cap on number of queue entries submitted in --submit-queue mode",
    )
    parser.add_argument(
        "--poll-verdict",
        action="store_true",
        default=True,
        help="Poll GET /v1/submissions/{id} after queueing submissions (default: enabled in --submit-queue)",
    )
    parser.add_argument(
        "--no-poll-verdict",
        action="store_true",
        help="Disable post-submission GET /v1/submissions/{id} verdict polling",
    )
    parser.add_argument(
        "--allow-expired",
        action="store_true",
        help="Allow submitting queue entries whose evidenceCutoffAt is in the past (for offline --dry-run testing)",
    )
    parser.add_argument(
        "--attachments-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "runs" / "attachments",
        help="Directory for generated verified PDF/TXT primary snapshots (default: runs/attachments)",
    )
    parser.add_argument(
        "--submit-feedback-json",
        type=Path,
        default=None,
        help="Path to a JSON file ({area, title, text, marketId?, submissionId?}) to submit to Feedback Bounty API",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=Path(__file__).resolve().parent / ".env",
        help="Path to .env file with DELPHI_API_ACCESS_KEY & DELPHI_WALLET_ADDRESS",
    )
    parser.add_argument(
        "--urls-file",
        type=Path,
        default=None,
        help="Optional JSON mapping of {marketAddress: [primary_source_url, ...]} to augment market dataSources",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=Path(__file__).resolve().parent / "runs" / "evidence_log.jsonl",
        help="Structured JSONL telemetry log path (default: runs/evidence_log.jsonl)",
    )
    parser.add_argument(
        "--dedup-file",
        type=Path,
        default=Path(__file__).resolve().parent / "runs" / "dedup_state.jsonl",
        help="Persistent deduplication state file (kept in-memory during --dry-run unless overridden)",
    )
    parser.add_argument(
        "--target-submissions",
        type=int,
        default=10,
        help="Target count of verified evidence submissions (Delphi Arena minimum: 10)",
    )
    parser.add_argument(
        "--min-markets",
        type=int,
        default=3,
        help="Minimum distinct markets required for Arena eligibility (default: 3)",
    )
    parser.add_argument(
        "--max-per-market",
        type=int,
        default=3,
        help="Maximum evidence items submitted per market (Standard cap: 3, Restricted cap: 1)",
    )
    parser.add_argument(
        "--min-confidence",
        type=float,
        default=0.72,
        help="Minimum internal composite confidence score [0.0-1.0] required before submitting (default: 0.72)",
    )
    parser.add_argument(
        "--as-of",
        type=str,
        default=None,
        help="Optional ISO-8601 UTC timestamp for deterministic freshness & cutoff checks",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print machine-readable JSON output to stdout",
    )
    return parser


def _configure_console_utf8() -> None:
    """Prevent UnicodeEncodeError on Windows legacy codepages (e.g. `≥` in live market questions)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            enc = (getattr(stream, "encoding", None) or "").lower()
            if enc != "utf-8" and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_console_utf8()
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    config = DelphiConfig.from_env(env_path=args.env_file, dry_run=args.dry_run)

    # Utility mode 0: `--scan-live-markets` (strictly read-only, ZERO auth/submissions)
    if args.scan_live_markets:
        as_of_dt: Optional[datetime] = parse_iso_utc(args.as_of) if args.as_of else None
        if config.dry_run and as_of_dt is None:
            as_of_dt = parse_iso_utc("2026-12-09T12:00:00Z")
        with DelphiClient(config=config) as client:
            raw_items = client.fetch_raw_markets_json()
        report = scan_markets_raw(
            raw_items,
            source_url=config.markets_json_url,
            mode="dry_run_read_only" if config.dry_run else "live_read_only",
            top_n=max(1, args.top),
            min_hours_remaining=args.min_hours_remaining,
            now_utc=as_of_dt,
        )
        payload = report.to_dict()
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(format_scan_summary_table(report))
            if args.out is not None:
                print(f"Saved preview JSON:  {args.out}")
        return 0 if report.feed_summary["total_markets_in_feed"] > 0 else 1

    # Utility mode 1: `--check-terms`
    if args.check_terms:
        with DelphiClient(config=config) as client:
            terms = client.get_terms()
            out = {"version": terms.version, "url": terms.url, "acceptedAt": terms.accepted_at}
            print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    # Utility mode 2: `--submit-feedback-json`
    if args.submit_feedback_json:
        fb_data = json.loads(args.submit_feedback_json.read_text(encoding="utf-8"))
        with DelphiClient(config=config) as client:
            receipt = client.submit_feedback(
                area=str(fb_data["area"]),
                text=str(fb_data["text"]),
                title=fb_data.get("title"),
                market_id=fb_data.get("marketId"),
                submission_id=fb_data.get("submissionId"),
                topic=str(fb_data.get("topic") or "agent-competition-evidence-mining"),
            )
            print(json.dumps(receipt.to_dict(), indent=2, ensure_ascii=False))
        return 0 if receipt.status in {"created", "dry_run_created"} else 1

    # Utility mode 3: `--submit-queue <path>` (pre-vetted queue with live pre-flight, dedup, multipart files[] & verdict polling)
    if args.submit_queue:
        as_of_dt_q: Optional[datetime] = parse_iso_utc(args.as_of) if args.as_of else None
        default_dedup = Path(__file__).resolve().parent / "runs" / "dedup_state.jsonl"
        dedup_path = None if (config.dry_run and args.dedup_file == default_dedup) else args.dedup_file
        dedup_store = DeduplicationStore(state_path=dedup_path)
        miner = PrimarySourceMiner(fetcher=make_mock_fetcher() if config.dry_run else None)
        verifier = EvidenceVerifier(
            dedup_store=dedup_store,
            min_confidence=args.min_confidence,
            now_utc=as_of_dt_q,
        )
        should_poll = not args.no_poll_verdict
        with DelphiClient(config=config) as client:
            agent = DelphiEvidenceAgent(
                client=client,
                miner=miner,
                verifier=verifier,
                log_path=args.log_file,
                target_submissions=args.target_submissions,
                min_markets=args.min_markets,
                max_per_market=args.max_per_market,
                now_utc=as_of_dt_q,
                attachments_dir=args.attachments_dir,
                poll_verdict=should_poll,
            )
            q_summary = agent.submit_queue(
                args.submit_queue,
                max_submissions=args.max_submissions,
                poll_verdict=should_poll,
                allow_expired=bool(args.allow_expired or (config.dry_run and as_of_dt_q is None)),
            )
        if args.json:
            print(json.dumps(q_summary.to_dict(), indent=2, ensure_ascii=False))
        else:
            status_label = "PASS (ARENA ELIGIBILITY MET)" if q_summary.arena_eligibility_met else "PARTIAL / COMPLETED"
            print(f"=== Delphi Queue Submitter [{status_label}] ===")
            print(f"Mode:                {'DRY-RUN (offline simulation)' if q_summary.dry_run else 'LIVE MAINNET API'}")
            print(f"Queue file:          {q_summary.queue_path}")
            print(f"Standing tier:       {q_summary.standing_tier} (cap: {q_summary.per_market_cap}/market)")
            print(f"Loaded / Submitted:  {q_summary.items_submitted}/{q_summary.queue_items_loaded} (skipped: {q_summary.items_skipped}, failed: {q_summary.items_failed})")
            print(f"Distinct markets:    {q_summary.distinct_markets_submitted} (attachments uploaded: {q_summary.attachments_uploaded}, verdicts polled: {q_summary.verdicts_polled})")
            print(f"Telemetry log:       {q_summary.log_path}")
            for addr, cnt in q_summary.per_market_counts.items():
                print(f"  - {addr}: {cnt} submissions")
        return 0 if q_summary.items_submitted > 0 else 1

    fetcher: Optional[FetchFn] = make_mock_fetcher() if config.dry_run else None
    as_of_dt: Optional[datetime] = parse_iso_utc(args.as_of) if args.as_of else None
    if config.dry_run and as_of_dt is None:
        as_of_dt = parse_iso_utc("2026-12-09T12:00:00Z")

    default_dedup = Path(__file__).resolve().parent / "runs" / "dedup_state.jsonl"
    dedup_path = None if (config.dry_run and args.dedup_file == default_dedup) else args.dedup_file

    dedup_store = DeduplicationStore(state_path=dedup_path)
    miner = PrimarySourceMiner(fetcher=fetcher)
    verifier = EvidenceVerifier(
        dedup_store=dedup_store,
        min_confidence=args.min_confidence,
        now_utc=as_of_dt,
    )

    extra_urls = _load_extra_urls_map(args.urls_file)
    with DelphiClient(config=config) as client:
        agent = DelphiEvidenceAgent(
            client=client,
            miner=miner,
            verifier=verifier,
            log_path=args.log_file,
            target_submissions=args.target_submissions,
            min_markets=args.min_markets,
            max_per_market=args.max_per_market,
            now_utc=as_of_dt,
            attachments_dir=None if config.dry_run else args.attachments_dir,
            poll_verdict=False if args.no_poll_verdict else False,
        )
        summary = agent.run(extra_urls_by_market=extra_urls)

    if args.json:
        print(json.dumps(summary.to_dict(), indent=2, ensure_ascii=False))
    else:
        status_label = "PASS (ARENA ELIGIBILITY MET)" if summary.arena_eligibility_met else "PARTIAL (BELOW TARGET)"
        print(f"=== Delphi Evidence Mining Agent [{status_label}] ===")
        print(f"Mode:                {'DRY-RUN (offline live-schema mock)' if summary.dry_run else 'LIVE MAINNET API'}")
        print(f"Standing tier:       {summary.standing_tier} (cap: {summary.per_market_cap}/market)")
        print(f"Eligible markets:    {summary.markets_scanned}")
        print(f"Distinct submitted:  {summary.distinct_markets_submitted} (min required: {summary.min_markets_required})")
        print(f"Submissions queued:  {summary.submissions_succeeded}/{summary.target_submissions} (failed: {summary.submissions_failed})")
        print(f"Miner rejected URLs: {summary.urls_rejected_by_miner}")
        print(f"Verifier rejected:   {summary.verified_rejected}")
        print(f"Telemetry log:       {summary.log_path}")
        print("Per-market breakdown:")
        for addr, cnt in summary.per_market_counts.items():
            print(f"  - {addr}: {cnt} verified submissions")

    return 0 if summary.submissions_succeeded > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
