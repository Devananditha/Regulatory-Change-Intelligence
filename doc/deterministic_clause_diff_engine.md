# 03 — Deterministic PDF Clause-Tree Parser and Structural Diff Engine

## 1. Objective
Eliminate context-window dilution and boilerplate token waste by parsing Old and New regulatory PDFs into hierarchical clause trees in pure Python (`src/regdiff/parser/`), computing exact deltas before LangGraph starts.

## 2. Module Responsibilities
### `clause_parser.py`
- Use `PyMuPDF` (`fitz`) or `Docling` to extract ordered text lines page by page.
- Detect hierarchical clause headers via regex matching patterns such as `4.2(b)`, `Section 7.1(a)`, `Clause 11.4`, `Regulation 9.3`.
- For each clause, build a frozen `ClauseNode`:
  - `clause_id`: Canonical normalized ID (e.g., `4.2(b)`).
  - `title`: Header text.
  - `text`: Full normalized clause body.
  - `content_hash`: SHA-256 of whitespace-normalized body text.
  - `extracted_thresholds`: Tuple of matched numeric/temporal tokens (`T+2 business days`, `72 hours`, `15%`, `INR 500 crore`).
- Raise a typed `PDFParseError(page_num, reason)` on corrupt or empty PDFs; never pass raw garbage to an LLM.

### `diff_engine.py`
- Input: `old_tree: dict[str, ClauseNode]`, `new_tree: dict[str, ClauseNode]`.
- Compare keys across `sorted(set(old_tree) | set(new_tree))`:
  - Present only in `new_tree` -> `change_type = "ADDED"`.
  - Present only in `old_tree` -> `change_type = "REMOVED"`.
  - Present in both with `old.content_hash != new.content_hash` -> `change_type = "MODIFIED"`.
  - Identical `content_hash` -> **discarded** (logged in boilerplate-stripped count).
- Output: `list[ClauseDelta]` containing `clause_id`, `change_type`, `old_text`, `new_text`, `old_thresholds`, `new_thresholds`.

## 3. Edge-Case Handling
- **Renumbered Clauses:** If a clause ID disappears and a new ID appears with $> 0.85$ Jaccard token similarity, flag `possible_renumber = True` so the Router treats it carefully rather than as a brand-new obligation.
- **Cross-Reference Extraction:** Extract explicit references (e.g., `subject to Clause 11.4`, `as defined in Section 2.1`) into `cross_references: tuple[str, ...]` so the Control Mapper and Critic can fetch linked exemption clauses directly from `new_tree`.