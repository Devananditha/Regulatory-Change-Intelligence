# 05 — Hybrid RAG, RRF Fusion, and Cross-Encoder Reranking

## 1. Objective
Retrieve exact internal SOP sections with high recall for both conceptual legal language and exact identifiers (`SOP-PAY-014`, `KYC_TIER_2`, `settlement_window_days`), while preserving exact verbatim spans for the Adversarial Critic.

## 2. Indexing Pipeline (`src/regdiff/rag/hybrid_retriever.py`)
- **Chunking Strategy:** Parse internal Markdown SOPs by heading hierarchy (`sop_id`, `section_id`, `section_title`). Never split mid-sentence across section boundaries.
- **Dense Index (Qdrant):** Embed each chunk with a local sentence-transformer (e.g., `BAAI/bge-small-en-v1.5` or `all-MiniLM-L6-v2`) and store payload metadata (`sop_id`, `section_id`, `domain`, `verbatim_text`).
- **Sparse Index (BM25):** Build a `rank_bm25` (`BM25Okapi`) index over lowercased, identifier-preserving tokens (retaining underscores and hyphens like `SOP-PAY-014`).

## 3. Two-Stage Retrieval & Fusion Formula
1. **Parallel Retrieval:** Query BM25 for top-20 lexical hits and Qdrant (filtered by `domain` when confident, plus global fallback) for top-20 dense hits.
2. **Reciprocal Rank Fusion (RRF):** Merge candidates with $k_{\text{rrf}} = 60$:
   $$\text{RRF}(q, d) = \frac{1}{60 + \text{rank}_{\text{lex}}(d)} + \frac{1}{60 + \text{rank}_{\text{dense}}(d)}$$
3. **Cross-Encoder Reranking:** Pass the top 20 RRF candidates as `(query, chunk.verbatim_text)` pairs through `BAAI/bge-reranker-base`.
4. **Output Contract:** Return the top 5 chunks sorted by cross-encoder score, each tagged with:
   - `evidence_id`: `f"{sop_id}::{section_id}"`
   - `sop_id`, `section_id`, `verbatim_text`, `rerank_score`

## 4. Evidence Registry Grounding
Every chunk returned by `search_internal_controls` is automatically registered into `ComplianceState["evidence_registry"]["sop_chunks"][evidence_id] = verbatim_text`. The Adversarial Critic uses this exact dictionary to verify that drafted citations are 100% verbatim.