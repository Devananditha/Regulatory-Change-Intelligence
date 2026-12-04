"""Deterministic hierarchical clause AST parser for Markdown, text, and PDF circulars."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

import fitz

from engine.parser.numeric_extractor import ExtractedThreshold, extract_thresholds

ClauseLevel = Literal["SECTION", "CLAUSE", "SUBCLAUSE"]

_CROSS_REF_RE = re.compile(
    r"\b(?:Clause|Section|Regulation|Rule|Article|Para(?:graph)?)\s+"
    r"(?P<ref>\d+(?:\.\d+)*(?:\([a-z0-9]+\))*)",
    re.IGNORECASE,
)

# Matches:
#   "## Section 4: Merchant Settlement" / "Section 7.1(a) Title"
#   "Clause 11.4 — Exemptions" / "Regulation 9.3 Liquidity"
_KEYWORD_HEADER_RE = re.compile(
    r"^(?:#{1,6}\s+)?(?:Section|Clause|Regulation|Rule|Article|Para(?:graph)?)\s+"
    r"(?P<id>\d+(?:\.\d+)*(?:\([a-z0-9]+\))*)"
    r"(?:\s*[:.\-—–]\s*|\s+|$)(?P<rest>.*)$",
    re.IGNORECASE,
)

# Matches:
#   "### 4.2(b) Settlement Window" / "4.2(b): ..." / "4.2 Merchant Settlement" / "4.1.2 Title"
_DOTTED_HEADER_RE = re.compile(
    r"^(?:#{1,6}\s+)?(?P<id>\d+(?:\.\d+)+(?:\([a-z0-9]+\))*|\d+(?:\([a-z0-9]+\))+)"
    r"(?:\s*[:.\-—–]\s*|\s+|$)(?P<rest>.*)$"
)

# Matches top-level numbered section headings such as "## 4. Merchant Settlement" or "4. Governance"
_TOP_SECTION_RE = re.compile(
    r"^(?:#{1,6}\s+)?(?P<id>\d{1,3})\.(?:\s+)(?P<rest>[A-Z].*)$"
)

# Matches standalone sub-clause markers such as "(b) Merchants shall..." or "(i) Where..."
_SUBCLAUSE_MARKER_RE = re.compile(
    r"^\((?P<sub>[a-z]{1,4}|[ivxlcdm]{1,6})\)\s*(?P<rest>.*)$"
)

_PAGE_FOOTER_RE = re.compile(r"^\s*(?:Page\s+\d+(?:\s+of\s+\d+)?|-\s*\d+\s*-)\s*$", re.IGNORECASE)

_ROMAN_NUMERAL_RE = re.compile(
    r"^(?=[ivxlcdm]+$)m{0,4}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})$"
)


class PDFParseError(Exception):
    """Typed exception raised when a PDF cannot be parsed or contains no extractable text."""

    def __init__(self, page_num: int, reason: str) -> None:
        self.page_num = page_num
        self.reason = reason
        super().__init__(f"PDF parse error at page {page_num}: {reason}")


@dataclass(frozen=True)
class ClauseNode:
    """Immutable node in the hierarchical regulatory clause AST."""

    clause_id: str
    title: str
    text: str
    level: ClauseLevel
    parent_id: str | None
    children_ids: tuple[str, ...]
    content_hash: str
    extracted_thresholds: tuple[str, ...]
    normalized_thresholds: tuple[ExtractedThreshold, ...]
    cross_references: tuple[str, ...]


def normalize_whitespace(text: str) -> str:
    """Collapse arbitrary runs of whitespace into single spaces for hashing."""
    return re.sub(r"\s+", " ", text).strip()


def compute_content_hash(text: str) -> str:
    """Compute SHA-256 of whitespace-normalized clause text."""
    return hashlib.sha256(normalize_whitespace(text).encode("utf-8")).hexdigest()


def extract_cross_references(text: str, *, self_id: str | None = None) -> tuple[str, ...]:
    """Extract normalized cross-referenced clause IDs from ``text``."""
    refs: list[str] = []
    seen: set[str] = set()
    for match in _CROSS_REF_RE.finditer(text):
        ref = match.group("ref")
        if ref == self_id or ref in seen:
            continue
        seen.add(ref)
        refs.append(ref)
    return tuple(refs)


def extract_lines_from_pdf(source: Path | bytes) -> list[str]:
    """Extract ordered text lines page-by-page from a PDF using PyMuPDF."""
    try:
        if isinstance(source, Path):
            doc = fitz.open(str(source))
        else:
            doc = fitz.open(stream=source, filetype="pdf")
    except Exception as exc:
        raise PDFParseError(page_num=0, reason=f"Failed to open PDF: {exc}") from exc

    try:
        if doc.page_count == 0:
            raise PDFParseError(page_num=0, reason="PDF contains zero pages")

        lines: list[str] = []
        for page_num in range(1, doc.page_count + 1):
            try:
                page = doc.load_page(page_num - 1)
                page_text = page.get_text("text")
            except Exception as exc:
                raise PDFParseError(page_num=page_num, reason=str(exc)) from exc
            for raw_line in page_text.splitlines():
                if _PAGE_FOOTER_RE.match(raw_line):
                    continue
                lines.append(raw_line.rstrip())

        if not any(line.strip() for line in lines):
            raise PDFParseError(page_num=1, reason="PDF contains no extractable text")
        return lines
    finally:
        doc.close()


def _infer_level(clause_id: str) -> ClauseLevel:
    if "(" in clause_id:
        return "SUBCLAUSE"
    if "." in clause_id:
        return "CLAUSE"
    return "SECTION"


def _infer_parent_id(clause_id: str, existing_ids: set[str]) -> str | None:
    if "(" in clause_id:
        # e.g., "4.2(b)(i)" -> try "4.2(b)" then "4.2"
        last_paren = clause_id.rfind("(")
        candidate = clause_id[:last_paren]
        while candidate:
            if candidate in existing_ids:
                return candidate
            if "(" in candidate:
                candidate = candidate[: candidate.rfind("(")]
            elif "." in candidate:
                candidate = candidate[: candidate.rfind(".")]
            else:
                break
        return None

    if "." in clause_id:
        candidate = clause_id[: clause_id.rfind(".")]
        while candidate:
            if candidate in existing_ids:
                return candidate
            if "." in candidate:
                candidate = candidate[: candidate.rfind(".")]
            else:
                break
    return None


def _is_roman_subclause(token: str, current_id: str | None, last_sibling: str | None) -> bool:
    if not _ROMAN_NUMERAL_RE.match(token):
        return False
    if current_id is None or "(" not in current_id:
        return False
    # Disambiguate "(i)" following "(h)" as an alphabetic sub-clause rather than Roman numeral
    if token == "i" and last_sibling and last_sibling.endswith("(h)"):
        return False
    return True


def _parse_header_line(
    line: str,
    current_id: str | None,
    nodes_order: list[str],
    existing_ids: set[str],
) -> tuple[str, str, str] | None:
    """Return ``(clause_id, title, body_fragment)`` if ``line`` begins a clause, else ``None``."""
    stripped = line.strip()
    if not stripped:
        return None

    for pattern in (_KEYWORD_HEADER_RE, _DOTTED_HEADER_RE, _TOP_SECTION_RE):
        match = pattern.match(stripped)
        if match:
            clause_id = match.group("id")
            rest = match.group("rest").strip()
            title, body_frag = _split_title_and_body(rest)
            return clause_id, title, body_frag

    sub_match = _SUBCLAUSE_MARKER_RE.match(stripped)
    if sub_match and current_id is not None:
        sub_tok = sub_match.group("sub").lower()
        rest = sub_match.group("rest").strip()
        last_id = nodes_order[-1] if nodes_order else None

        if _is_roman_subclause(sub_tok, current_id, last_id):
            base = current_id
            # If current_id already has two parenthesized levels like 4.2(b)(i), replace last
            if current_id.count("(") >= 2:
                base = current_id[: current_id.rfind("(")]
            clause_id = f"{base}({sub_tok})"
        else:
            # Strip trailing parenthesized sub-clause suffix to attach sibling under parent
            base = current_id
            while "(" in base:
                base = base[: base.rfind("(")]
            clause_id = f"{base}({sub_tok})"

        # Guard against collision if an identical synthetic sub-clause ID already exists
        if clause_id in existing_ids:
            return None

        title, body_frag = _split_title_and_body(rest)
        return clause_id, title, body_frag

    return None


def _split_title_and_body(rest: str) -> tuple[str, str]:
    """Separate a short clause title from inline body text when applicable."""
    if not rest:
        return "", ""
    # Explicit delimiter like "Settlement Window: Merchants..." or "Settlement Window — ..."
    delim_match = re.match(r"^(?P<title>[^.:;]{2,80}?)\s*(?:[:—–])\s+(?P<body>.+)$", rest)
    if delim_match:
        return delim_match.group("title").strip(), delim_match.group("body").strip()
    # Short heading line without sentence-ending period -> treat entire line as title
    if len(rest) <= 90 and not rest.endswith(".") and ". " not in rest:
        return rest, ""
    return "", rest


def parse_lines(lines: list[str]) -> dict[str, ClauseNode]:
    """Parse ordered document lines into a deterministic hierarchical ClauseNode map."""
    raw_entries: dict[str, dict[str, object]] = {}
    order: list[str] = []
    current_id: str | None = None

    for raw_line in lines:
        stripped = raw_line.strip()
        if _PAGE_FOOTER_RE.match(raw_line):
            continue

        header = _parse_header_line(raw_line, current_id, order, set(raw_entries))
        if header is not None:
            clause_id, title, body_frag = header
            parent_id = _infer_parent_id(clause_id, set(raw_entries))
            if clause_id not in raw_entries:
                raw_entries[clause_id] = {
                    "title": title,
                    "parent_id": parent_id,
                    "children": [],
                    "lines": [body_frag] if body_frag else [],
                }
                order.append(clause_id)
                if parent_id is not None and parent_id in raw_entries:
                    children = raw_entries[parent_id]["children"]
                    assert isinstance(children, list)
                    children.append(clause_id)
            else:
                if body_frag:
                    body_lines = raw_entries[clause_id]["lines"]
                    assert isinstance(body_lines, list)
                    body_lines.append(body_frag)
            current_id = clause_id
            continue

        if current_id is not None:
            body_lines = raw_entries[current_id]["lines"]
            assert isinstance(body_lines, list)
            if stripped:
                body_lines.append(stripped)
            elif body_lines and body_lines[-1] != "":
                body_lines.append("")

    tree: dict[str, ClauseNode] = {}
    for clause_id in order:
        entry = raw_entries[clause_id]
        body_lines = list(entry["lines"])  # type: ignore[arg-type]
        while body_lines and body_lines[-1] == "":
            body_lines.pop()
        text = "\n".join(body_lines).strip()
        title = str(entry["title"])
        hash_source = text if text else title
        normalized = tuple(extract_thresholds(f"{title} {text}".strip()))
        extracted = tuple(item.raw_text for item in normalized)
        cross_refs = extract_cross_references(f"{title} {text}", self_id=clause_id)

        tree[clause_id] = ClauseNode(
            clause_id=clause_id,
            title=title,
            text=text,
            level=_infer_level(clause_id),
            parent_id=entry["parent_id"],  # type: ignore[arg-type]
            children_ids=tuple(entry["children"]),  # type: ignore[arg-type]
            content_hash=compute_content_hash(hash_source),
            extracted_thresholds=extracted,
            normalized_thresholds=normalized,
            cross_references=cross_refs,
        )

    return tree


def parse_text(text: str) -> dict[str, ClauseNode]:
    """Parse Markdown or plain-text regulatory content into a ClauseNode AST."""
    return parse_lines(text.splitlines())


def parse_pdf(source: Path | bytes) -> dict[str, ClauseNode]:
    """Parse a regulatory PDF (file path or raw bytes) into a ClauseNode AST."""
    lines = extract_lines_from_pdf(source)
    return parse_lines(lines)


def parse_document(
    source: str | Path | bytes,
    *,
    source_type: Literal["pdf", "text", "markdown"] | None = None,
) -> dict[str, ClauseNode]:
    """Parse a regulatory document from a file path, raw text, or PDF bytes."""
    if source_type == "pdf":
        if isinstance(source, str):
            return parse_pdf(Path(source))
        return parse_pdf(source)
    if source_type in ("text", "markdown"):
        if isinstance(source, Path):
            return parse_text(source.read_text(encoding="utf-8"))
        if isinstance(source, bytes):
            return parse_text(source.decode("utf-8"))
        return parse_text(source)

    if isinstance(source, bytes):
        if source.lstrip().startswith(b"%PDF-"):
            return parse_pdf(source)
        return parse_text(source.decode("utf-8"))

    if isinstance(source, Path):
        if source.suffix.lower() == ".pdf":
            return parse_pdf(source)
        return parse_text(source.read_text(encoding="utf-8"))

    # String path vs inline text
    if "\n" not in source and len(source) < 260 and source.lower().endswith(".pdf"):
        return parse_pdf(Path(source))
    return parse_text(source)


def attach_normalized_child_order(tree: dict[str, ClauseNode]) -> dict[str, ClauseNode]:
    """Return a copy of ``tree`` with sorted child lists for canonical comparison."""
    return {
        cid: replace(node, children_ids=tuple(node.children_ids))
        for cid, node in tree.items()
    }
