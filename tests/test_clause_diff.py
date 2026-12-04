"""Phase 2 tests for deterministic clause AST parsing, numeric normalization, and diffing."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import fitz
import pytest

from engine.parser.clause_parser import (
    PDFParseError,
    parse_document,
    parse_pdf,
    parse_text,
)
from engine.parser.numeric_extractor import extract_thresholds, normalize_threshold
from engine.parser.structural_diff import diff_clause_trees, diff_documents

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "evals" / "fixtures"


def _markdown_to_pdf_bytes(text: str) -> bytes:
    """Render plain/markdown text across multiple pages of an in-memory PDF via PyMuPDF."""
    doc = fitz.open()
    lines = text.splitlines()
    chunk_size = 24
    for idx in range(0, len(lines), chunk_size):
        page = doc.new_page()
        page_text = "\n".join(lines[idx : idx + chunk_size])
        page.insert_text((72, 72), page_text, fontsize=10)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


class TestNumericExtractor:
    """Verify deterministic extraction and Decimal normalization of thresholds."""

    def test_settlement_t_plus_normalization(self) -> None:
        thresh = normalize_threshold("T+2 business days")
        assert thresh.raw_text == "T+2 business days"
        assert thresh.raw_value == Decimal("2")
        assert thresh.raw_unit == "business_days"
        assert thresh.canonical_value == Decimal("48")
        assert thresh.canonical_unit == "hours"
        assert thresh.kind == "temporal"

    def test_temporal_units_normalize_to_hours_or_months(self) -> None:
        t_hours = normalize_threshold("72 hours")
        t_short = normalize_threshold("24h")
        t_mins = normalize_threshold("15 minutes")
        t_years = normalize_threshold("5 years")

        assert t_hours.canonical_value == Decimal("72")
        assert t_hours.canonical_unit == "hours"
        assert t_short.canonical_value == Decimal("24")
        assert t_short.canonical_unit == "hours"
        assert t_mins.canonical_value == Decimal("0.25")
        assert t_mins.canonical_unit == "hours"
        assert t_years.canonical_value == Decimal("60")
        assert t_years.canonical_unit == "months"

    def test_percentage_and_bps_normalize_to_ratio(self) -> None:
        pct = normalize_threshold("15%")
        bps = normalize_threshold("50 bps")
        assert pct.canonical_value == Decimal("0.15")
        assert pct.canonical_unit == "ratio"
        assert bps.canonical_value == Decimal("0.005")
        assert bps.canonical_unit == "ratio"

    def test_currency_normalization_inr_and_scales(self) -> None:
        amt = normalize_threshold("INR 50,000")
        crore = normalize_threshold("INR 500 crore")
        lakh = normalize_threshold("Rs. 10.5 lakh")

        assert amt.canonical_value == Decimal("50000")
        assert amt.canonical_unit == "INR"
        assert crore.canonical_value == Decimal("5000000000")
        assert crore.canonical_unit == "INR"
        assert lakh.canonical_value == Decimal("1050000")
        assert lakh.canonical_unit == "INR"

    def test_non_overlapping_extraction_in_clause_sentence(self) -> None:
        sentence = (
            "Settlement within T+2 business days and reserve of INR 50,000 "
            "or CRAR >= 15% with 72 hours breach notice."
        )
        items = extract_thresholds(sentence)
        assert [item.raw_text for item in items] == [
            "T+2 business days",
            "INR 50,000",
            "15%",
            "72 hours",
        ]
        for item in items:
            assert sentence[item.start_char : item.end_char] == item.raw_text

    def test_unrecognized_threshold_raises_value_error(self) -> None:
        with pytest.raises(ValueError):
            normalize_threshold("no numeric limit specified")


class TestClauseParser:
    """Verify hierarchical Section -> Clause -> Sub-clause AST and PDF parsing."""

    def test_hierarchy_and_verbatim_spans_on_fixture(self) -> None:
        old_path = FIXTURES_DIR / "circular_01_settlement_tightening_old.md"
        old_raw = old_path.read_text(encoding="utf-8")
        tree = parse_document(old_path)

        assert "4" in tree
        assert "4.2" in tree
        assert "4.2(a)" in tree
        assert "4.2(b)" in tree
        assert "11.4" in tree

        assert tree["4"].level == "SECTION"
        assert tree["4.2"].level == "CLAUSE"
        assert tree["4.2"].parent_id == "4"
        assert tree["4.2"].children_ids == ("4.2(a)", "4.2(b)")

        clause_42b = tree["4.2(b)"]
        assert clause_42b.level == "SUBCLAUSE"
        assert clause_42b.parent_id == "4.2"
        assert clause_42b.text in old_raw
        assert clause_42b.extracted_thresholds == ("T+2 business days",)
        assert clause_42b.cross_references == ("11.4",)

    def test_keyword_prefixed_headers_normalize_ids(self) -> None:
        doc = """
Section 7.1(a): Customer Consent
All Regulated Entities shall obtain explicit consent before data sharing.

Regulation 9.3 — Liquidity Buffer
Maintain 100% liquidity ratio under Clause 11.4.
"""
        tree = parse_text(doc)
        assert "7.1(a)" in tree
        assert "9.3" in tree
        assert tree["9.3"].cross_references == ("11.4",)
        assert tree["9.3"].extracted_thresholds == ("100%",)

    def test_pdf_parsing_matches_markdown_ast(self) -> None:
        old_md = (FIXTURES_DIR / "circular_01_settlement_tightening_old.md").read_text(
            encoding="utf-8"
        )
        new_md = (FIXTURES_DIR / "circular_01_settlement_tightening_new.md").read_text(
            encoding="utf-8"
        )

        old_pdf = _markdown_to_pdf_bytes(old_md)
        new_pdf = _markdown_to_pdf_bytes(new_md)

        pdf_diff = diff_documents(old_pdf, new_pdf)
        md_diff = diff_documents(old_md, new_md)

        assert [d.clause_id for d in pdf_diff.deltas] == [d.clause_id for d in md_diff.deltas]
        assert pdf_diff.deltas[0].clause_id == "4.2(b)"
        assert pdf_diff.deltas[0].change_type == "MODIFIED"
        assert pdf_diff.boilerplate_stripped_ratio == md_diff.boilerplate_stripped_ratio

    def test_pdf_parse_error_on_corrupt_and_empty_pdfs(self) -> None:
        with pytest.raises(PDFParseError) as corrupt_exc:
            parse_pdf(b"not a valid pdf payload")
        assert corrupt_exc.value.page_num == 0

        blank_doc = fitz.open()
        blank_doc.new_page()
        blank_bytes = blank_doc.tobytes()
        blank_doc.close()

        with pytest.raises(PDFParseError) as blank_exc:
            parse_pdf(blank_bytes)
        assert blank_exc.value.page_num == 1


class TestStructuralDiffFixtures:
    """Verify structural diff behavior across all 3 regulatory circular fixtures."""

    def test_fixture_01_settlement_tightening(self) -> None:
        old_path = FIXTURES_DIR / "circular_01_settlement_tightening_old.md"
        new_path = FIXTURES_DIR / "circular_01_settlement_tightening_new.md"

        result = diff_documents(old_path, new_path)
        assert len(result.deltas) == 1

        delta = result.deltas[0]
        assert delta.clause_id == "4.2(b)"
        assert delta.change_type == "MODIFIED"
        assert delta.old_thresholds == ["T+2 business days"]
        assert delta.new_thresholds == ["T+1 business days", "INR 25,000"]
        assert delta.cross_references == ["11.4"]
        assert result.boilerplate_stripped_ratio > 0.80

    def test_fixture_02_threshold_relaxation_and_added_deleted(self) -> None:
        old_path = FIXTURES_DIR / "circular_02_threshold_relaxation_old.md"
        new_path = FIXTURES_DIR / "circular_02_threshold_relaxation_new.md"

        result = diff_documents(old_path, new_path)
        by_id = {d.clause_id: d for d in result.deltas}

        assert set(by_id) == {"3.2", "4.1", "5.2", "6.2"}
        assert by_id["3.2"].change_type == "MODIFIED"
        assert by_id["3.2"].old_thresholds == ["6 hours"]
        assert by_id["3.2"].new_thresholds == ["24 hours"]

        assert by_id["4.1"].change_type == "MODIFIED"
        assert by_id["4.1"].old_thresholds == ["15%"]
        assert by_id["4.1"].new_thresholds == ["12%"]

        assert by_id["5.2"].change_type == "DELETED"
        assert by_id["6.2"].change_type == "ADDED"
        assert result.boilerplate_stripped_ratio > 0.80

    def test_fixture_03_cosmetic_rewording_preserves_thresholds(self) -> None:
        old_path = FIXTURES_DIR / "circular_03_cosmetic_rewording_old.md"
        new_path = FIXTURES_DIR / "circular_03_cosmetic_rewording_new.md"

        result = diff_documents(old_path, new_path)
        by_id = {d.clause_id: d for d in result.deltas}

        assert set(by_id) == {"2.2", "4.2(a)"}
        assert by_id["2.2"].old_thresholds == by_id["2.2"].new_thresholds == [
            "3 days",
            "INR 50,000",
        ]
        assert by_id["4.2(a)"].old_thresholds == by_id["4.2(a)"].new_thresholds == [
            "24 hours",
            "30 days",
        ]
        assert result.boilerplate_stripped_ratio > 0.80

    def test_zero_false_diffs_on_unchanged_and_line_wrapped_sections(self) -> None:
        old_text = (FIXTURES_DIR / "circular_01_settlement_tightening_old.md").read_text(
            encoding="utf-8"
        )
        # Re-wrap lines inside a body paragraph without changing words
        reformatted = old_text.replace(
            "Auto-reversal for failed UPI transactions shall be completed within 24 hours of",
            "Auto-reversal for failed UPI transactions\nshall be completed within 24 hours of",
        )
        result = diff_documents(old_text, reformatted)
        assert result.deltas == []
        assert result.boilerplate_stripped_ratio == 1.0

    def test_renumbered_clause_detection(self) -> None:
        old_doc = (
            "## 7.1 Incident Log\n"
            "All regulated payment aggregators shall preserve immutable transaction audit logs "
            "and security telemetry records for five years."
        )
        new_doc = (
            "## 8.4 Incident Log\n"
            "All regulated payment aggregators shall preserve immutable transaction audit logs "
            "and security telemetry records for five years."
        )
        result = diff_clause_trees(parse_text(old_doc), parse_text(new_doc))
        assert len(result.deltas) == 2
        assert all(d.possible_renumber for d in result.deltas)
