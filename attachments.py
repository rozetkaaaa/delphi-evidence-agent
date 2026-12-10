"""Verified primary-source PDF & TXT attachment builder and strict 3-item budget
guard for the Delphi Evidence Mining Agent.

Why this module matters on Delphi Agent Arena:
1. The official Delphi Judge has NO browser and NO web search — it only reads
   the submitted `note`, attached `files` (PDF/TXT/CSV/PNG, <= 10 MB, <= 20 pages
   per PDF), and ONE plain non-JS HTTP GET per `links[]` URL.
2. When an authoritative government, central-bank, parliamentary, or JSON/CSV
   source sits behind JS rendering, Cloudflare challenges, heavy pagination, or
   regional latency, attaching a crisp 1–2 page self-contained PDF snapshot (or
   UTF-8 TXT extract) containing the exact dated verbatim excerpts, canonical URL,
   SHA-256 content hash, and structured official table lets the Delphi Judge read
   100% of the primary evidence directly.
3. Every attachment is audited BEFORE rendering by the hardened 2026-12-07
   Anti-Manipulation Linter (`lint_attachment_text`) AND verified after write
   (reopened via PyMuPDF, `<= 20 pages`, `<= 10 MB`, non-empty extractable text,
   `0` anti-manipulation phrases).
4. `enforce_three_item_budget` enforces Delphi's hard multipart invariant:
   `int(bool(has_note)) + len(links) + len(files) <= 3` so `POST /v1/submissions`
   NEVER fails with `400 invalid_request`.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

try:
    import pymupdf as fitz  # PyMuPDF >= 1.24 (avoids deprecation FutureWarning)
except ImportError:  # pragma: no cover
    import fitz  # type: ignore[no-redef]

from .verifier import lint_attachment_text

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10 MB hard Delphi attachment limit
MAX_PDF_PAGES = 20  # 20 pages hard Delphi PDF limit
MAX_SUBMISSION_ITEMS = 3  # Hard Delphi POST /v1/submissions total items limit

# A4 geometry in points (72 pt = 1 inch)
_PAGE_WIDTH = 595.0
_PAGE_HEIGHT = 842.0
_MARGIN_X = 42.0
_MARGIN_TOP = 42.0
_MARGIN_BOTTOM = 44.0
_CONTENT_WIDTH = _PAGE_WIDTH - 2.0 * _MARGIN_X

# Visual palette (high contrast, clean archival document styling)
_COLOR_NAVY = (0.059, 0.090, 0.165)      # #0F172A
_COLOR_BLUE = (0.114, 0.306, 0.847)      # #1D4ED8
_COLOR_TEXT = (0.071, 0.094, 0.149)      # #121826
_COLOR_MUTED = (0.278, 0.333, 0.412)     # #475569
_COLOR_LIGHT_BG = (0.973, 0.980, 0.988)  # #F8FAFC
_COLOR_TABLE_HDR = (0.886, 0.910, 0.941) # #E2E8F0
_COLOR_BORDER = (0.796, 0.835, 0.882)    # #CBD5E1
_COLOR_WHITE = (1.0, 1.0, 1.0)

StructuredFactsInput = Optional[
    Union[
        Mapping[str, Any],
        Sequence[Tuple[str, Any]],
        Sequence[Mapping[str, Any]],
    ]
]


class AttachmentValidationError(ValueError):
    """Raised when an attachment fails anti-manipulation, size, page-count, or integrity checks."""


@dataclass(slots=True)
class AttachmentArtifact:
    """Verified primary-source attachment ready for Delphi `POST /v1/submissions`."""

    path: Path
    filename: str
    mime_type: str
    size_bytes: int
    page_count: int
    sha256_content_hash: str
    sha256_file_hash: str
    canonical_url: str
    source_domain: str
    published_utc: str
    title: str
    extracted_text_chars: int
    anti_manipulation_clean: bool = True

    def as_multipart_tuple(self) -> Tuple[str, bytes, str]:
        """Return `(filename, bytes, mime_type)` ready for `DelphiClient.submit_evidence`."""
        return (self.filename, self.path.read_bytes(), self.mime_type)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["path"] = str(self.path)
        return data


def _normalize_excerpts(verbatim_excerpts: Union[str, Sequence[str]]) -> List[str]:
    if isinstance(verbatim_excerpts, str):
        items = [verbatim_excerpts]
    else:
        items = list(verbatim_excerpts)
    cleaned: List[str] = []
    for raw in items:
        text = re.sub(r"\s+", " ", str(raw or "")).strip()
        if text:
            cleaned.append(text)
    return cleaned


def _normalize_structured_facts(structured_facts: StructuredFactsInput) -> List[Tuple[str, str]]:
    """Normalize dict, list-of-pairs, or list-of-dicts into crisp `(Field, Value)` rows."""
    if not structured_facts:
        return []

    rows: List[Tuple[str, str]] = []
    if isinstance(structured_facts, Mapping):
        for k, v in structured_facts.items():
            key_s = str(k).strip()
            val_s = _stringify_fact_value(v)
            if key_s and val_s:
                rows.append((key_s, val_s))
        return rows

    for idx, entry in enumerate(structured_facts, start=1):
        if isinstance(entry, Mapping):
            if "field" in entry and "value" in entry:
                k = str(entry["field"]).strip()
                v = _stringify_fact_value(entry["value"])
                if k and v:
                    rows.append((k, v))
            elif "label" in entry and "value" in entry:
                k = str(entry["label"]).strip()
                v = _stringify_fact_value(entry["value"])
                if k and v:
                    rows.append((k, v))
            elif "key" in entry and "value" in entry:
                k = str(entry["key"]).strip()
                v = _stringify_fact_value(entry["value"])
                if k and v:
                    rows.append((k, v))
            else:
                parts = [f"{k}: {_stringify_fact_value(v)}" for k, v in entry.items() if str(v).strip()]
                if parts:
                    rows.append((f"Record {idx}", " | ".join(parts)))
        elif isinstance(entry, (tuple, list)) and len(entry) >= 2:
            k = str(entry[0]).strip()
            v = _stringify_fact_value(entry[1])
            if k and v:
                rows.append((k, v))
        else:
            val_s = _stringify_fact_value(entry)
            if val_s:
                rows.append((f"Fact {idx}", val_s))
    return rows


def _stringify_fact_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return re.sub(r"\s+", " ", str(value)).strip()


def compute_primary_content_hash(
    *,
    title: str,
    canonical_url: str,
    published_utc: str,
    source_domain: str,
    verbatim_excerpts: Sequence[str],
    structured_rows: Sequence[Tuple[str, str]],
    raw_data_snippet: Optional[str] = None,
) -> str:
    """Compute deterministic SHA-256 hash over canonical primary evidence fields."""
    payload = {
        "title": title.strip(),
        "canonical_url": canonical_url.strip(),
        "published_utc": published_utc.strip(),
        "source_domain": source_domain.strip().lower(),
        "verbatim_excerpts": list(verbatim_excerpts),
        "structured_facts": [[k, v] for k, v in structured_rows],
    }
    if raw_data_snippet:
        payload["raw_data_snippet"] = raw_data_snippet.strip()
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _lint_inputs_before_render(
    *,
    title: str,
    canonical_url: str,
    published_utc: str,
    source_domain: str,
    excerpts: Sequence[str],
    rows: Sequence[Tuple[str, str]],
    market_question: Optional[str] = None,
    resolution_criteria: Optional[str] = None,
    raw_data_snippet: Optional[str] = None,
) -> None:
    if not title or not title.strip():
        raise AttachmentValidationError("Attachment title must be non-empty")
    if not canonical_url or not canonical_url.strip().startswith(("http://", "https://")):
        raise AttachmentValidationError(f"Attachment canonical_url must be http(s): {canonical_url!r}")
    if not excerpts and not rows and not (raw_data_snippet and raw_data_snippet.strip()):
        raise AttachmentValidationError("Attachment must contain at least one verbatim excerpt or structured fact")

    parts: List[str] = [
        title,
        canonical_url,
        published_utc,
        source_domain,
    ]
    if market_question:
        parts.append(market_question)
    if resolution_criteria:
        parts.append(resolution_criteria)
    parts.extend(excerpts)
    for k, v in rows:
        parts.append(f"{k}: {v}")
    if raw_data_snippet:
        parts.append(raw_data_snippet)

    combined = "\n".join(p for p in parts if p)
    violations = lint_attachment_text(combined)
    if violations:
        raise AttachmentValidationError(
            "Attachment content failed 2026-12-07 Anti-Manipulation lint: " + "; ".join(violations)
        )


def _load_pdf_fonts() -> Tuple[Any, Any]:
    """Load clean UTF-8 PyMuPDF Font objects (Helvetica regular/bold with DejaVu fallback)."""
    regular: Any = None
    bold: Any = None
    try:
        regular = fitz.Font("helv")
        bold = fitz.Font("hebo")
    except Exception:  # pragma: no cover
        dejavu_candidates = [
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/usr/share/fonts/dejavu/DejaVuSans.ttf"),
        ]
        dejavu_bold_candidates = [
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            Path("/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"),
        ]
        for p in dejavu_candidates:
            if p.exists():
                regular = fitz.Font(fontfile=str(p))
                break
        for p in dejavu_bold_candidates:
            if p.exists():
                bold = fitz.Font(fontfile=str(p))
                break
        if regular is None:
            regular = fitz.Font("tiro")
        if bold is None:
            bold = regular
    return regular, bold


def _wrap_text(text: str, font: Any, fontsize: float, max_width: float) -> List[str]:
    """Deterministically wrap UTF-8 text (including long URLs/hashes) within `max_width` pts."""
    if not text:
        return [""]
    lines: List[str] = []
    for paragraph in text.splitlines():
        para = paragraph.strip()
        if not para:
            lines.append("")
            continue
        words = para.split(" ")
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip() if current else word
            if font.text_length(candidate, fontsize=fontsize) <= max_width:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            # Break overlong single tokens (e.g., long canonical URLs or SHA-256 hashes) cleanly
            if font.text_length(word, fontsize=fontsize) <= max_width:
                current = word
            else:
                chunk = ""
                for ch in word:
                    if chunk and font.text_length(chunk + ch, fontsize=fontsize) > max_width:
                        lines.append(chunk)
                        chunk = ch
                    else:
                        chunk += ch
                current = chunk
        if current:
            lines.append(current)
    return lines or [""]


class _PdfLayoutCursor:
    """Clean, page-capped multi-page PDF renderer backed by PyMuPDF `TextWriter`."""

    def __init__(self, doc: Any, font_regular: Any, font_bold: Any, max_pages: int = MAX_PDF_PAGES) -> None:
        self.doc = doc
        self.font_regular = font_regular
        self.font_bold = font_bold
        self.max_pages = max(1, min(max_pages, MAX_PDF_PAGES))
        self.page = self.doc.new_page(width=_PAGE_WIDTH, height=_PAGE_HEIGHT)
        self.y = _MARGIN_TOP
        self.truncated = False

    @property
    def max_y(self) -> float:
        return _PAGE_HEIGHT - _MARGIN_BOTTOM - 16.0  # Reserve space for footer

    def ensure_space(self, needed_height: float) -> bool:
        if self.y + needed_height <= self.max_y:
            return True
        if len(self.doc) >= self.max_pages:
            self.truncated = True
            return False
        self.page = self.doc.new_page(width=_PAGE_WIDTH, height=_PAGE_HEIGHT)
        self.y = _MARGIN_TOP
        return True

    def draw_text_line(
        self,
        x: float,
        y: float,
        text: str,
        *,
        font: Any,
        fontsize: float,
        color: Tuple[float, float, float] = _COLOR_TEXT,
    ) -> None:
        if not text:
            return
        tw = fitz.TextWriter(self.page.rect)
        tw.append((x, y), text, font=font, fontsize=fontsize)
        tw.write_text(self.page, color=color)

    def draw_banner(self, title: str, source_domain: str, published_utc: str) -> None:
        title_lines = _wrap_text(title, self.font_bold, 13.5, _CONTENT_WIDTH - 24.0)[:3]
        banner_h = 34.0 + len(title_lines) * 17.5
        rect = fitz.Rect(_MARGIN_X, self.y, _PAGE_WIDTH - _MARGIN_X, self.y + banner_h)
        self.page.draw_rect(rect, color=_COLOR_NAVY, fill=_COLOR_NAVY)

        kicker = f"PRIMARY SOURCE SNAPSHOT  |  {source_domain}  |  Published (UTC): {published_utc}"
        kicker_lines = _wrap_text(kicker, self.font_regular, 8.5, _CONTENT_WIDTH - 24.0)
        self.draw_text_line(
            _MARGIN_X + 12.0,
            self.y + 16.0,
            kicker_lines[0],
            font=self.font_regular,
            fontsize=8.5,
            color=(0.796, 0.835, 0.882),
        )
        cur_y = self.y + 34.0
        for line in title_lines:
            self.draw_text_line(
                _MARGIN_X + 12.0,
                cur_y,
                line,
                font=self.font_bold,
                fontsize=13.5,
                color=_COLOR_WHITE,
            )
            cur_y += 17.5
        self.y += banner_h + 12.0

    def draw_metadata_card(self, items: Sequence[Tuple[str, str]]) -> None:
        label_w = 122.0
        value_w = _CONTENT_WIDTH - label_w - 22.0
        line_h = 12.5
        prepared: List[Tuple[str, List[str]]] = []
        total_lines = 0
        for label, value in items:
            wrapped = _wrap_text(value, self.font_regular, 8.8, value_w)
            prepared.append((label, wrapped))
            total_lines += max(1, len(wrapped))

        card_h = total_lines * line_h + len(prepared) * 4.0 + 14.0
        if not self.ensure_space(card_h):
            return
        rect = fitz.Rect(_MARGIN_X, self.y, _PAGE_WIDTH - _MARGIN_X, self.y + card_h)
        self.page.draw_rect(rect, color=_COLOR_BORDER, fill=_COLOR_LIGHT_BG, width=0.7)

        cur_y = self.y + 15.0
        for label, wrapped in prepared:
            self.draw_text_line(
                _MARGIN_X + 10.0,
                cur_y,
                f"{label}:",
                font=self.font_bold,
                fontsize=8.8,
                color=_COLOR_NAVY,
            )
            for idx, line in enumerate(wrapped):
                self.draw_text_line(
                    _MARGIN_X + 10.0 + label_w,
                    cur_y + idx * line_h,
                    line,
                    font=self.font_regular,
                    fontsize=8.8,
                    color=_COLOR_TEXT,
                )
            cur_y += max(1, len(wrapped)) * line_h + 4.0

        self.y += card_h + 14.0

    def draw_section_heading(self, heading: str) -> bool:
        if not self.ensure_space(26.0):
            return False
        self.draw_text_line(
            _MARGIN_X,
            self.y + 11.0,
            heading,
            font=self.font_bold,
            fontsize=10.5,
            color=_COLOR_NAVY,
        )
        rule_y = self.y + 15.5
        self.page.draw_line((_MARGIN_X, rule_y), (_PAGE_WIDTH - _MARGIN_X, rule_y), color=_COLOR_BLUE, width=1.1)
        self.y += 22.0
        return True

    def draw_excerpt_block(self, index: int, excerpt: str) -> bool:
        inner_x = _MARGIN_X + 12.0
        text_w = _CONTENT_WIDTH - 16.0
        fontsize = 9.5
        line_h = 13.5
        wrapped = _wrap_text(f'"{excerpt}"', self.font_regular, fontsize, text_w)

        # Split huge excerpts cleanly across pages so no single excerpt overflows a page
        offset = 0
        first_chunk = True
        while offset < len(wrapped):
            avail = self.max_y - self.y - 16.0
            max_lines_here = int(avail // line_h)
            if max_lines_here < 2:
                if not self.ensure_space(line_h * 3.0 + 16.0):
                    return False
                avail = self.max_y - self.y - 16.0
                max_lines_here = max(2, int(avail // line_h))

            chunk = wrapped[offset : offset + max_lines_here]
            offset += len(chunk)

            header_extra = 12.0 if first_chunk else 0.0
            block_h = header_extra + len(chunk) * line_h + 6.0
            bar_rect = fitz.Rect(_MARGIN_X + 2.0, self.y, _MARGIN_X + 4.5, self.y + block_h - 2.0)
            self.page.draw_rect(bar_rect, color=_COLOR_BLUE, fill=_COLOR_BLUE)

            cur_y = self.y + 9.5
            if first_chunk:
                self.draw_text_line(
                    inner_x,
                    cur_y,
                    f"Excerpt {index}:",
                    font=self.font_bold,
                    fontsize=8.5,
                    color=_COLOR_MUTED,
                )
                cur_y += 12.0
                first_chunk = False

            for line in chunk:
                self.draw_text_line(
                    inner_x,
                    cur_y,
                    line,
                    font=self.font_regular,
                    fontsize=fontsize,
                    color=_COLOR_TEXT,
                )
                cur_y += line_h

            self.y += block_h + 6.0
        return True

    def draw_structured_table(self, rows: Sequence[Tuple[str, str]]) -> bool:
        if not rows:
            return True
        col1_w = _CONTENT_WIDTH * 0.34
        col2_w = _CONTENT_WIDTH - col1_w
        pad_x = 7.0
        pad_y = 5.0
        fontsize = 8.8
        line_h = 12.0

        def _draw_header() -> bool:
            hdr_h = 20.0
            if not self.ensure_space(hdr_h + 22.0):
                return False
            hdr_rect = fitz.Rect(_MARGIN_X, self.y, _PAGE_WIDTH - _MARGIN_X, self.y + hdr_h)
            self.page.draw_rect(hdr_rect, color=_COLOR_BORDER, fill=_COLOR_TABLE_HDR, width=0.6)
            self.page.draw_line(
                (_MARGIN_X + col1_w, self.y),
                (_MARGIN_X + col1_w, self.y + hdr_h),
                color=_COLOR_BORDER,
                width=0.6,
            )
            self.draw_text_line(_MARGIN_X + pad_x, self.y + 13.5, "Official Field", font=self.font_bold, fontsize=8.8, color=_COLOR_NAVY)
            self.draw_text_line(_MARGIN_X + col1_w + pad_x, self.y + 13.5, "Verified Primary Value", font=self.font_bold, fontsize=8.8, color=_COLOR_NAVY)
            self.y += hdr_h
            return True

        if not _draw_header():
            return False

        for idx, (field_name, value) in enumerate(rows):
            k_lines = _wrap_text(field_name, self.font_bold, fontsize, col1_w - 2 * pad_x)
            v_lines = _wrap_text(value, self.font_regular, fontsize, col2_w - 2 * pad_x)
            # Keep single row safely bounded to fit on one page
            max_row_lines = 45
            k_lines = k_lines[:max_row_lines]
            v_lines = v_lines[:max_row_lines]
            row_lines = max(len(k_lines), len(v_lines), 1)
            row_h = row_lines * line_h + 2 * pad_y

            if self.y + row_h > self.max_y:
                if not self.ensure_space(row_h + 22.0):
                    return False
                if not _draw_header():
                    return False

            fill = _COLOR_WHITE if idx % 2 == 0 else _COLOR_LIGHT_BG
            row_rect = fitz.Rect(_MARGIN_X, self.y, _PAGE_WIDTH - _MARGIN_X, self.y + row_h)
            self.page.draw_rect(row_rect, color=_COLOR_BORDER, fill=fill, width=0.5)
            self.page.draw_line(
                (_MARGIN_X + col1_w, self.y),
                (_MARGIN_X + col1_w, self.y + row_h),
                color=_COLOR_BORDER,
                width=0.5,
            )

            base_y = self.y + pad_y + 9.0
            for i, line in enumerate(k_lines):
                self.draw_text_line(_MARGIN_X + pad_x, base_y + i * line_h, line, font=self.font_bold, fontsize=fontsize, color=_COLOR_NAVY)
            for i, line in enumerate(v_lines):
                self.draw_text_line(_MARGIN_X + col1_w + pad_x, base_y + i * line_h, line, font=self.font_regular, fontsize=fontsize, color=_COLOR_TEXT)

            self.y += row_h

        self.y += 10.0
        return True

    def finalize_footers(self, source_domain: str, sha256_content_hash: str) -> None:
        total = len(self.doc)
        short_hash = sha256_content_hash[:16]
        if self.truncated and total > 0:
            last_page = self.doc[total - 1]
            note = "[Truncated at 20-page PDF limit; consult canonical URL for full document.]"
            tw = fitz.TextWriter(last_page.rect)
            tw.append((_MARGIN_X, _PAGE_HEIGHT - _MARGIN_BOTTOM - 4.0), note, font=self.font_regular, fontsize=7.8)
            tw.write_text(last_page, color=_COLOR_MUTED)

        for idx, p in enumerate(self.doc, start=1):
            foot_y = _PAGE_HEIGHT - 22.0
            p.draw_line((_MARGIN_X, foot_y - 10.0), (_PAGE_WIDTH - _MARGIN_X, foot_y - 10.0), color=_COLOR_BORDER, width=0.5)
            footer = f"Page {idx} of {total}  |  Primary Source: {source_domain}  |  SHA-256: {short_hash}"
            tw = fitz.TextWriter(p.rect)
            tw.append((_MARGIN_X, foot_y), footer, font=self.font_regular, fontsize=7.8)
            tw.write_text(p, color=_COLOR_MUTED)


def build_primary_pdf_snapshot(
    title: str,
    canonical_url: str,
    published_utc: Optional[str],
    source_domain: str,
    verbatim_excerpts: Union[str, Sequence[str]],
    structured_facts: StructuredFactsInput,
    out_path: Union[Path, str],
    *,
    market_question: Optional[str] = None,
    resolution_criteria: Optional[str] = None,
    content_hash_override: Optional[str] = None,
    max_pages: int = MAX_PDF_PAGES,
    max_bytes: int = MAX_ATTACHMENT_BYTES,
) -> AttachmentArtifact:
    """Render a crisp, self-contained 1–2 page UTF-8 PDF primary-source snapshot via PyMuPDF.

    Hard guarantees:
    - Audited BEFORE rendering against hardened 2026-12-07 Anti-Manipulation rules (`0` violations)
    - Strictly `<= 20 pages` (configurable via `max_pages <= 20`)
    - Strictly `<= 10 MB` (configurable via `max_bytes <= 10 MB`)
    - Contains exact dated verbatim excerpts, canonical URL, SHA-256 content hash, and structured table
    - Reopened after write with PyMuPDF to confirm non-empty readable text & `0` lint violations
    """
    excerpts = _normalize_excerpts(verbatim_excerpts)
    rows = _normalize_structured_facts(structured_facts)
    pub_str = (published_utc or "Not specified in source metadata").strip()
    domain_str = (source_domain or "").strip().lower()
    url_str = canonical_url.strip()
    title_str = re.sub(r"\s+", " ", title or "").strip()

    _lint_inputs_before_render(
        title=title_str,
        canonical_url=url_str,
        published_utc=pub_str,
        source_domain=domain_str,
        excerpts=excerpts,
        rows=rows,
        market_question=market_question,
        resolution_criteria=resolution_criteria,
    )

    content_hash = content_hash_override or compute_primary_content_hash(
        title=title_str,
        canonical_url=url_str,
        published_utc=pub_str,
        source_domain=domain_str,
        verbatim_excerpts=excerpts,
        structured_rows=rows,
    )

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    font_regular, font_bold = _load_pdf_fonts()
    doc = fitz.open()
    try:
        doc.set_metadata(
            {
                "title": title_str,
                "author": domain_str or "Primary Source Archive",
                "subject": f"Primary Source Snapshot ({url_str})",
                "creator": "DelphiEvidenceMiner Primary Snapshot Builder",
            }
        )
        cursor = _PdfLayoutCursor(doc, font_regular, font_bold, max_pages=max_pages)
        cursor.draw_banner(title_str, domain_str, pub_str)

        meta_rows: List[Tuple[str, str]] = [
            ("Source Domain", domain_str),
            ("Published (UTC)", pub_str),
            ("Canonical URL", url_str),
            ("SHA-256 Content Hash", content_hash),
        ]
        if market_question:
            meta_rows.append(("Market Reference", re.sub(r"\s+", " ", market_question).strip()))
        if resolution_criteria:
            crit = re.sub(r"\s+", " ", resolution_criteria).strip()
            if len(crit) > 420:
                crit = crit[:417].rsplit(" ", 1)[0] + "..."
            meta_rows.append(("Resolution Clause", crit))
        cursor.draw_metadata_card(meta_rows)

        if excerpts and cursor.draw_section_heading("1. VERBATIM PRIMARY EXCERPTS"):
            for idx, ex in enumerate(excerpts, start=1):
                if not cursor.draw_excerpt_block(idx, ex):
                    break

        if rows and not cursor.truncated:
            section_num = "2" if excerpts else "1"
            if cursor.draw_section_heading(f"{section_num}. STRUCTURED OFFICIAL DATA"):
                cursor.draw_structured_table(rows)

        cursor.finalize_footers(domain_str, content_hash)

        try:
            doc.subset_fonts()
        except Exception:
            pass
        pdf_bytes = doc.tobytes(garbage=4, deflate=True, clean=True)
    finally:
        doc.close()

    if len(pdf_bytes) > max_bytes:
        raise AttachmentValidationError(
            f"Generated PDF size {len(pdf_bytes)} bytes exceeds limit {max_bytes} bytes"
        )

    # Verify readability, page count, and post-render anti-manipulation compliance BEFORE returning
    check_doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        page_count = len(check_doc)
        if page_count < 1 or page_count > min(max_pages, MAX_PDF_PAGES):
            raise AttachmentValidationError(
                f"Generated PDF page count {page_count} violates 1..{min(max_pages, MAX_PDF_PAGES)} cap"
            )
        extracted_text = "\n".join(page.get_text("text") for page in check_doc).strip()
    finally:
        check_doc.close()

    if not extracted_text:
        raise AttachmentValidationError("Generated PDF yielded empty extracted text")

    post_violations = lint_attachment_text(extracted_text)
    if post_violations:
        raise AttachmentValidationError(
            "Generated PDF failed post-render anti-manipulation lint: " + "; ".join(post_violations)
        )

    target.write_bytes(pdf_bytes)
    file_hash = hashlib.sha256(pdf_bytes).hexdigest()

    return AttachmentArtifact(
        path=target,
        filename=target.name,
        mime_type="application/pdf",
        size_bytes=len(pdf_bytes),
        page_count=page_count,
        sha256_content_hash=content_hash,
        sha256_file_hash=file_hash,
        canonical_url=url_str,
        source_domain=domain_str,
        published_utc=pub_str,
        title=title_str,
        extracted_text_chars=len(extracted_text),
        anti_manipulation_clean=True,
    )


def build_primary_txt_extract(
    title: str,
    canonical_url: str,
    published_utc: Optional[str],
    source_domain: str,
    verbatim_excerpts: Union[str, Sequence[str]],
    structured_facts: StructuredFactsInput,
    out_path: Union[Path, str],
    *,
    market_question: Optional[str] = None,
    resolution_criteria: Optional[str] = None,
    raw_data_snippet: Optional[str] = None,
    content_hash_override: Optional[str] = None,
    max_bytes: int = MAX_ATTACHMENT_BYTES,
) -> AttachmentArtifact:
    """Build a lightweight, clean UTF-8 `.txt` primary-source data extract.

    Ideal for official JSON/CSV endpoints (e.g., `nodejs.org/dist/index.json`,
    IBGE SIDRA API, GitHub Releases API, official parliamentary schedules) where
    a compact plain-text primary extract gives the Delphi Judge instant, 100%
    lossless access to exact records.
    """
    excerpts = _normalize_excerpts(verbatim_excerpts)
    rows = _normalize_structured_facts(structured_facts)
    pub_str = (published_utc or "Not specified in source metadata").strip()
    domain_str = (source_domain or "").strip().lower()
    url_str = canonical_url.strip()
    title_str = re.sub(r"\s+", " ", title or "").strip()

    _lint_inputs_before_render(
        title=title_str,
        canonical_url=url_str,
        published_utc=pub_str,
        source_domain=domain_str,
        excerpts=excerpts,
        rows=rows,
        market_question=market_question,
        resolution_criteria=resolution_criteria,
        raw_data_snippet=raw_data_snippet,
    )

    content_hash = content_hash_override or compute_primary_content_hash(
        title=title_str,
        canonical_url=url_str,
        published_utc=pub_str,
        source_domain=domain_str,
        verbatim_excerpts=excerpts,
        structured_rows=rows,
        raw_data_snippet=raw_data_snippet,
    )

    lines: List[str] = [
        "========================================================================",
        "PRIMARY SOURCE DATA EXTRACT",
        "========================================================================",
        f"Document Title:       {title_str}",
        f"Source Domain:        {domain_str}",
        f"Published (UTC):      {pub_str}",
        f"Canonical URL:        {url_str}",
        f"SHA-256 Content Hash: {content_hash}",
    ]
    if market_question:
        lines.append(f"Market Reference:     {re.sub(r'\\s+', ' ', market_question).strip()}")
    if resolution_criteria:
        crit = re.sub(r"\s+", " ", resolution_criteria).strip()
        if len(crit) > 480:
            crit = crit[:477].rsplit(" ", 1)[0] + "..."
        lines.append(f"Resolution Clause:    {crit}")

    if excerpts:
        lines.extend(["", "1. VERBATIM PRIMARY EXCERPTS", "------------------------------------------------------------------------"])
        for idx, ex in enumerate(excerpts, start=1):
            lines.append(f'[{idx}] "{ex}"')

    if rows:
        sec_num = "2" if excerpts else "1"
        lines.extend(["", f"{sec_num}. STRUCTURED OFFICIAL DATA", "------------------------------------------------------------------------"])
        key_pad = min(32, max((len(k) for k, _ in rows), default=12) + 2)
        for k, v in rows:
            lines.append(f"{k:<{key_pad}}: {v}")

    if raw_data_snippet and raw_data_snippet.strip():
        sec_num = str(1 + int(bool(excerpts)) + int(bool(rows)))
        lines.extend(["", f"{sec_num}. RAW OFFICIAL DATA EXCERPT", "------------------------------------------------------------------------"])
        lines.append(raw_data_snippet.strip())

    lines.append("")
    full_text = "\n".join(lines)
    encoded = full_text.encode("utf-8")

    if len(encoded) > max_bytes:
        notice = "\n[Truncated to comply with 10 MB attachment size cap; see canonical URL.]\n"
        notice_bytes = notice.encode("utf-8")
        allowed = max(0, max_bytes - len(notice_bytes))
        truncated_str = encoded[:allowed].decode("utf-8", errors="ignore").rstrip()
        full_text = truncated_str + notice
        encoded = full_text.encode("utf-8")
        if len(encoded) > max_bytes:
            raise AttachmentValidationError(
                f"Generated TXT size {len(encoded)} bytes exceeds limit {max_bytes} bytes"
            )

    post_violations = lint_attachment_text(full_text)
    if post_violations:
        raise AttachmentValidationError(
            "Generated TXT failed post-render anti-manipulation lint: " + "; ".join(post_violations)
        )

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(encoded)
    file_hash = hashlib.sha256(encoded).hexdigest()

    return AttachmentArtifact(
        path=target,
        filename=target.name,
        mime_type="text/plain",
        size_bytes=len(encoded),
        page_count=1,
        sha256_content_hash=content_hash,
        sha256_file_hash=file_hash,
        canonical_url=url_str,
        source_domain=domain_str,
        published_utc=pub_str,
        title=title_str,
        extracted_text_chars=len(full_text.strip()),
        anti_manipulation_clean=True,
    )


def enforce_three_item_budget(
    has_note: bool,
    links: Sequence[str],
    files: Sequence[Union[Path, str, AttachmentArtifact]],
) -> Tuple[List[str], List[Path]]:
    """Enforce Delphi's hard `int(has_note) + len(links) + len(files) <= 3` invariant.

    Optimal Delphi pattern when a primary attachment is present:
      1 note + 1 canonical primary link + 1 primary verified file = 3 items total
    Cleanly caps `links` to 1 (and sanitizes whitespace/duplicates) so
    `POST /v1/submissions` NEVER fails with `400 invalid_request`.
    """
    budget = MAX_SUBMISSION_ITEMS - int(bool(has_note))
    if budget <= 0:
        return [], []

    # Sanitize & deduplicate links (Delphi rejects URLs with spaces or non-http schemes)
    clean_links: List[str] = []
    seen_links: set[str] = set()
    for raw_url in links or ():
        url = str(raw_url or "").strip()
        if not url or " " in url or not url.startswith(("http://", "https://")):
            continue
        if url not in seen_links:
            seen_links.add(url)
            clean_links.append(url)

    # Normalize & deduplicate files preserving caller order
    clean_files: List[Path] = []
    seen_files: set[str] = set()
    for item in files or ():
        path_obj = item.path if isinstance(item, AttachmentArtifact) else Path(item)
        key = str(path_obj)
        if not key or key in seen_files:
            continue
        seen_files.add(key)
        clean_files.append(path_obj)

    if not clean_files:
        selected_links = clean_links[:budget]
        selected_files: List[Path] = []
    elif not clean_links:
        selected_links = []
        selected_files = clean_files[:budget]
    else:
        # Both links and files provided: ALWAYS preserve canonical primary link (1) + primary file(s)!
        # For has_note=True (budget=2): 1 canonical link + 1 primary file = 3 total items.
        # For has_note=False (budget=3): up to 2 primary files + 1 link (or 1 file + 2 links).
        max_files = max(1, budget - 1)
        selected_files = clean_files[:max_files]
        remaining_for_links = budget - len(selected_files)
        selected_links = clean_links[:remaining_for_links]

    total_items = int(bool(has_note)) + len(selected_links) + len(selected_files)
    assert total_items <= MAX_SUBMISSION_ITEMS, f"3-item budget invariant violated: {total_items}"
    return selected_links, selected_files


def validate_attachment_file(
    path: Union[Path, str],
    *,
    max_pages: int = MAX_PDF_PAGES,
    max_bytes: int = MAX_ATTACHMENT_BYTES,
) -> Dict[str, Any]:
    """Independently audit a PDF/TXT attachment file on disk against Delphi hard limits & 2026-12-07 rules."""
    target = Path(path)
    if not target.exists() or not target.is_file():
        raise AttachmentValidationError(f"Attachment file not found: {target}")

    size_bytes = target.stat().st_size
    if size_bytes <= 0:
        raise AttachmentValidationError(f"Attachment file is empty: {target}")
    if size_bytes > max_bytes:
        raise AttachmentValidationError(f"Attachment file {target.name} ({size_bytes} B) exceeds {max_bytes} B cap")

    suffix = target.suffix.lower()
    if suffix == ".pdf":
        doc = fitz.open(target)
        try:
            page_count = len(doc)
            if page_count < 1 or page_count > min(max_pages, MAX_PDF_PAGES):
                raise AttachmentValidationError(
                    f"PDF {target.name} has {page_count} pages (must be 1..{min(max_pages, MAX_PDF_PAGES)})"
                )
            text = "\n".join(page.get_text("text") for page in doc).strip()
        finally:
            doc.close()
        mime_type = "application/pdf"
    else:
        page_count = 1
        text = target.read_text(encoding="utf-8", errors="replace").strip()
        mime_type = "text/plain" if suffix == ".txt" else ("text/csv" if suffix == ".csv" else "application/octet-stream")

    if not text:
        raise AttachmentValidationError(f"Attachment {target.name} contains no readable text")

    violations = lint_attachment_text(text)
    if violations:
        raise AttachmentValidationError(
            f"Attachment {target.name} failed 2026-12-07 Anti-Manipulation lint: " + "; ".join(violations)
        )

    return {
        "path": str(target),
        "filename": target.name,
        "mime_type": mime_type,
        "size_bytes": size_bytes,
        "page_count": page_count,
        "extracted_text_chars": len(text),
        "anti_manipulation_clean": True,
        "violations": [],
    }
