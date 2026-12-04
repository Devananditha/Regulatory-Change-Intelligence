"""Phase 3 tests for Hybrid RAG (BM25 + Qdrant + RRF k=60 + Cross-Encoder Reranking)."""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.rag.hybrid_retriever import (
    DEFAULT_SOPS_DIR,
    HybridSOPRetriever,
    load_sop_chunks,
    tokenize_identifier_preserving,
)
from mcp_servers import compliance_ro


@pytest.fixture(scope="module")
def retriever() -> HybridSOPRetriever:
    """Shared HybridSOPRetriever indexed once into Qdrant for the test module."""
    instance = HybridSOPRetriever(reranker_mode="lightweight")
    indexed_count = instance.ensure_indexed()
    assert indexed_count == len(instance.chunks)
    return instance


class TestSOPCorpusAndHybridRAG:
    """Verify SOP chunking, Qdrant indexing, RRF fusion, and grounded top-5 retrieval."""

    def test_loads_all_12_sops_with_exact_verbatim_text(self) -> None:
        chunks = load_sop_chunks(DEFAULT_SOPS_DIR)
        sop_ids = {c.sop_id for c in chunks}
        assert len(sop_ids) == 12
        assert "SOP-PAY-001" in sop_ids
        assert "SOP-PRV-001" in sop_ids
        assert "SOP-CAP-002" in sop_ids

        for chunk in chunks:
            source_file = DEFAULT_SOPS_DIR / f"{chunk.sop_id}.md"
            raw_doc = source_file.read_text(encoding="utf-8")
            assert chunk.verbatim_text in raw_doc

    def test_identifier_preserving_tokenization(self) -> None:
        tokens = tokenize_identifier_preserving(
            "SOP-PAY-001 merchant_settlement_window_t_plus T+2"
        )
        assert "sop-pay-001" in tokens
        assert "merchant_settlement_window_t_plus" in tokens
        assert "t+2" in tokens
        assert "settlement" in tokens

    @pytest.mark.parametrize(
        ("query", "domain", "expected_sop", "expected_section"),
        [
            (
                "merchant settlement window T+2 business days merchant_settlement_window_t_plus",
                "payments",
                "SOP-PAY-001",
                "§3.1",
            ),
            (
                "CERT-In cybersecurity incident notification 72 hours",
                "privacy",
                "SOP-PRV-001",
                "§2.1",
            ),
            (
                "digital loan cooling-off window 3 days prepayment penalty",
                "lending",
                "SOP-LND-001",
                "§2.1",
            ),
            (
                "FIU-IND suspicious transaction report 168 hours",
                "kyc",
                "SOP-KYC-002",
                "§2.1",
            ),
            (
                "minimum CRAR capital adequacy ratio 15.0%",
                "capital",
                "SOP-CAP-001",
                "§2.1",
            ),
        ],
    )
    def test_hybrid_rag_retrieves_exact_expected_sop_section(
        self,
        retriever: HybridSOPRetriever,
        query: str,
        domain: str,
        expected_sop: str,
        expected_section: str,
    ) -> None:
        passages = retriever.search(query, domain=domain, top_k=5)
        assert 1 <= len(passages) <= 5
        top = passages[0]
        assert top.doc_id == expected_sop
        assert top.sop_id == expected_sop
        assert top.section_id == expected_section
        assert top.evidence_id == f"{expected_sop}::{expected_section}"

        # Confirm exact verbatim text against source file
        raw_doc = (Path(DEFAULT_SOPS_DIR) / f"{top.doc_id}.md").read_text(encoding="utf-8")
        assert top.verbatim_text in raw_doc

    def test_compliance_ro_search_internal_controls_returns_top_5(self) -> None:
        results = compliance_ro.search_internal_controls(
            query="UPI failed transaction auto-reversal 24 hours",
            domain="payments",
            top_k=5,
        )
        assert 1 <= len(results) <= 5
        assert results[0]["doc_id"] == "SOP-PAY-002"
        assert results[0]["section_id"] == "§2.1"
        assert "upi_auto_reversal_sla_hours" in results[0]["verbatim_text"]
