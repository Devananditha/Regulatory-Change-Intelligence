"""Hybrid RAG retriever combining BM25, Qdrant dense search, RRF (k=60), and reranking."""

from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)
from rank_bm25 import BM25Okapi

from engine.state import StrictContractModel

DEFAULT_SOPS_DIR = Path(__file__).resolve().parent.parent.parent / "evals" / "corpus" / "sops"
DEFAULT_COLLECTION_NAME = "internal_sops"
DEFAULT_EMBEDDING_MODEL = "all-MiniLM-L6-v2"
DEFAULT_RERANKER_MODEL = "BAAI/bge-reranker-base"

_SOP_META_ID_RE = re.compile(r"\*\*SOP ID:\*\*\s*`([^`]+)`")
_SOP_META_DOMAIN_RE = re.compile(r"\*\*Domain:\*\*\s*`([^`]+)`")
_SECTION_HEADING_RE = re.compile(
    r"^##\s+(?:(?P<sop>[A-Z]+-[A-Z]+-\d+)\s+)?(?P<sec>§?\d+(?:\.\d+)*)\s+(?P<title>.+?)\s*$"
)
_COMPOUND_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[+_-][a-z0-9]+)*")
_SIMPLE_TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class SOPChunk:
    """Single heading-scoped section chunk from an internal SOP Markdown file."""

    evidence_id: str
    doc_id: str
    sop_id: str
    section_id: str
    section_title: str
    domain: str
    verbatim_text: str


class RetrievedPassage(StrictContractModel):
    """Grounded SOP passage returned by HybridSOPRetriever."""

    evidence_id: str
    doc_id: str
    sop_id: str
    section_id: str
    section_title: str
    domain: str
    verbatim_text: str
    rerank_score: float


def tokenize_identifier_preserving(text: str) -> list[str]:
    """Tokenize text while preserving compound identifiers and emitting sub-tokens."""
    lowered = text.lower()
    tokens: list[str] = []
    for compound in _COMPOUND_TOKEN_RE.findall(lowered):
        tokens.append(compound)
        if any(sep in compound for sep in ("-", "_", "+")):
            tokens.extend(_SIMPLE_TOKEN_RE.findall(compound))
    return tokens


def _build_sop_chunk(
    *,
    sop_id: str,
    domain: str,
    heading: str,
    section_id: str,
    section_title: str,
    body_lines: list[str],
) -> SOPChunk:
    trimmed = list(body_lines)
    while trimmed and not trimmed[-1].strip():
        trimmed.pop()
    body = "\n".join(trimmed).strip()
    verbatim = f"{heading}\n{body}" if body else heading
    return SOPChunk(
        evidence_id=f"{sop_id}::{section_id}",
        doc_id=sop_id,
        sop_id=sop_id,
        section_id=section_id,
        section_title=section_title,
        domain=domain,
        verbatim_text=verbatim,
    )


def load_sop_chunks(sops_dir: Path | str = DEFAULT_SOPS_DIR) -> list[SOPChunk]:
    """Parse internal SOP Markdown files by heading hierarchy without mid-section splits."""
    root = Path(sops_dir)
    if not root.exists():
        raise FileNotFoundError(f"SOP corpus directory not found: {root}")

    chunks: list[SOPChunk] = []
    for md_path in sorted(root.glob("*.md")):
        raw = md_path.read_text(encoding="utf-8")
        sop_id_match = _SOP_META_ID_RE.search(raw)
        domain_match = _SOP_META_DOMAIN_RE.search(raw)
        sop_id = sop_id_match.group(1).strip() if sop_id_match else md_path.stem
        domain = domain_match.group(1).strip().lower() if domain_match else "general"

        lines = raw.splitlines()
        current_heading: str | None = None
        current_sec_id: str | None = None
        current_title: str | None = None
        body_lines: list[str] = []

        for line in lines:
            sec_match = _SECTION_HEADING_RE.match(line.strip())
            if sec_match:
                if (
                    current_heading is not None
                    and current_sec_id is not None
                    and current_title is not None
                ):
                    chunks.append(
                        _build_sop_chunk(
                            sop_id=sop_id,
                            domain=domain,
                            heading=current_heading,
                            section_id=current_sec_id,
                            section_title=current_title,
                            body_lines=body_lines,
                        )
                    )
                current_heading = line.strip()
                current_sec_id = sec_match.group("sec").strip()
                current_title = sec_match.group("title").strip()
                body_lines = []
            elif current_heading is not None:
                body_lines.append(line)

        if (
            current_heading is not None
            and current_sec_id is not None
            and current_title is not None
        ):
            chunks.append(
                _build_sop_chunk(
                    sop_id=sop_id,
                    domain=domain,
                    heading=current_heading,
                    section_id=current_sec_id,
                    section_title=current_title,
                    body_lines=body_lines,
                )
            )

    return chunks


def _deterministic_point_id(evidence_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, evidence_id))


class HybridSOPRetriever:
    """Two-stage Hybrid RAG retriever (BM25 + Qdrant + RRF k=60 + Cross-Encoder Reranker)."""

    def __init__(
        self,
        *,
        sops_dir: Path | str = DEFAULT_SOPS_DIR,
        qdrant_url: str | None = None,
        qdrant_client: QdrantClient | None = None,
        collection_name: str = DEFAULT_COLLECTION_NAME,
        embedding_model: str | None = None,
        reranker_model: str | None = None,
        reranker_mode: Literal["auto", "cross_encoder", "lightweight"] | None = None,
        rrf_k: int = 60,
    ) -> None:
        self.sops_dir = Path(sops_dir)
        self.collection_name = collection_name
        self.rrf_k = rrf_k
        self.qdrant_url = qdrant_url or os.getenv("QDRANT_URL", "http://127.0.0.1:6333")
        self._client = qdrant_client
        self._embedding_model_name = embedding_model or os.getenv(
            "REGDIFF_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL
        )
        self._reranker_model_name = reranker_model or os.getenv(
            "REGDIFF_RERANKER_MODEL", DEFAULT_RERANKER_MODEL
        )
        env_mode = os.getenv("REGDIFF_RERANKER_MODE", "auto").lower()
        self._reranker_mode: str = reranker_mode or env_mode

        self._embedder: Any = None
        self._cross_encoder: Any = None
        self._cross_encoder_checked = False

        self.chunks: list[SOPChunk] = load_sop_chunks(self.sops_dir)
        self._chunk_by_id: dict[str, SOPChunk] = {c.evidence_id: c for c in self.chunks}
        self._tokenized_corpus: list[list[str]] = [
            tokenize_identifier_preserving(f"{c.sop_id} {c.section_id} {c.verbatim_text}")
            for c in self.chunks
        ]
        self._bm25 = BM25Okapi(self._tokenized_corpus) if self._tokenized_corpus else None
        self._indexed_in_qdrant = False

    @property
    def client(self) -> QdrantClient:
        if self._client is None:
            self._client = QdrantClient(url=self.qdrant_url)
        return self._client

    def _get_embedder(self) -> Any:
        if self._embedder is None:
            from sentence_transformers import SentenceTransformer

            try:
                self._embedder = SentenceTransformer(
                    self._embedding_model_name, local_files_only=True
                )
            except Exception:
                self._embedder = SentenceTransformer(self._embedding_model_name)
        return self._embedder

    def _get_cross_encoder(self) -> Any:
        if self._reranker_mode == "lightweight":
            return None
        if self._cross_encoder_checked:
            return self._cross_encoder

        self._cross_encoder_checked = True
        from sentence_transformers import CrossEncoder

        if self._reranker_mode == "cross_encoder":
            self._cross_encoder = CrossEncoder(self._reranker_model_name)
            return self._cross_encoder

        # "auto" mode: use local cached CrossEncoder if available, else deterministic fallback
        try:
            self._cross_encoder = CrossEncoder(self._reranker_model_name, local_files_only=True)
        except Exception:
            self._cross_encoder = None
        return self._cross_encoder

    def ensure_indexed(self, *, force_reindex: bool = False) -> int:
        """Index all SOP chunks into Qdrant collection ``internal_sops`` idempotently."""
        if not self.chunks:
            return 0
        if self._indexed_in_qdrant and not force_reindex:
            return len(self.chunks)

        embedder = self._get_embedder()
        vectors = embedder.encode(
            [c.verbatim_text for c in self.chunks],
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        vector_size = len(vectors[0])

        collections = {c.name for c in self.client.get_collections().collections}
        if self.collection_name not in collections:
            self.client.create_collection(
                collection_name=self.collection_name,
                vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
            )

        points = [
            PointStruct(
                id=_deterministic_point_id(chunk.evidence_id),
                vector=vec.tolist() if hasattr(vec, "tolist") else list(vec),
                payload={
                    "evidence_id": chunk.evidence_id,
                    "doc_id": chunk.doc_id,
                    "sop_id": chunk.sop_id,
                    "section_id": chunk.section_id,
                    "section_title": chunk.section_title,
                    "domain": chunk.domain,
                    "verbatim_text": chunk.verbatim_text,
                },
            )
            for chunk, vec in zip(self.chunks, vectors, strict=True)
        ]
        self.client.upsert(collection_name=self.collection_name, points=points, wait=True)
        self._indexed_in_qdrant = True
        return len(points)

    def _bm25_search(
        self, query: str, *, domain: str | None, limit: int = 20
    ) -> list[tuple[str, float]]:
        if self._bm25 is None or not self.chunks:
            return []
        query_tokens = tokenize_identifier_preserving(query)
        if not query_tokens:
            return []
        scores = self._bm25.get_scores(query_tokens)
        ranked_indices = sorted(
            range(len(self.chunks)),
            key=lambda idx: float(scores[idx]),
            reverse=True,
        )

        results: list[tuple[str, float]] = []
        domain_norm = domain.strip().lower() if domain else None
        for idx in ranked_indices:
            chunk = self.chunks[idx]
            if domain_norm and chunk.domain != domain_norm:
                continue
            score = float(scores[idx])
            if score > 0.0:
                results.append((chunk.evidence_id, score))
            if len(results) >= limit:
                break

        # Global fallback if domain filter yielded too few lexical hits
        if len(results) < limit:
            seen = {eid for eid, _ in results}
            for idx in ranked_indices:
                chunk = self.chunks[idx]
                if chunk.evidence_id in seen:
                    continue
                score = float(scores[idx])
                if score > 0.0:
                    results.append((chunk.evidence_id, score))
                    seen.add(chunk.evidence_id)
                if len(results) >= limit:
                    break
        return results

    def _dense_search(
        self, query: str, *, domain: str | None, limit: int = 20
    ) -> list[tuple[str, float]]:
        self.ensure_indexed()
        embedder = self._get_embedder()
        qvec = embedder.encode(query, normalize_embeddings=True, show_progress_bar=False)
        query_vector = qvec.tolist() if hasattr(qvec, "tolist") else list(qvec)

        results: list[tuple[str, float]] = []
        seen: set[str] = set()
        domain_norm = domain.strip().lower() if domain else None

        if domain_norm:
            domain_filter = Filter(
                must=[FieldCondition(key="domain", match=MatchValue(value=domain_norm))]
            )
            hits = self.client.query_points(
                collection_name=self.collection_name,
                query=query_vector,
                query_filter=domain_filter,
                limit=limit,
                with_payload=True,
            ).points
            for pt in hits:
                payload = pt.payload or {}
                eid = str(payload.get("evidence_id", ""))
                if eid and eid not in seen:
                    results.append((eid, float(pt.score)))
                    seen.add(eid)

        if len(results) < limit:
            global_hits = self.client.query_points(
                collection_name=self.collection_name,
                query=query_vector,
                limit=limit,
                with_payload=True,
            ).points
            for pt in global_hits:
                payload = pt.payload or {}
                eid = str(payload.get("evidence_id", ""))
                if eid and eid not in seen:
                    results.append((eid, float(pt.score)))
                    seen.add(eid)
                if len(results) >= limit:
                    break

        return results

    def _rrf_fuse(
        self,
        lexical_hits: list[tuple[str, float]],
        dense_hits: list[tuple[str, float]],
        *,
        candidate_limit: int = 20,
    ) -> list[tuple[str, float]]:
        lex_ranks = {eid: rank for rank, (eid, _) in enumerate(lexical_hits, start=1)}
        dense_ranks = {eid: rank for rank, (eid, _) in enumerate(dense_hits, start=1)}

        all_ids = set(lex_ranks) | set(dense_ranks)
        fused: list[tuple[str, float]] = []
        for eid in all_ids:
            score = 0.0
            if eid in lex_ranks:
                score += 1.0 / (self.rrf_k + lex_ranks[eid])
            if eid in dense_ranks:
                score += 1.0 / (self.rrf_k + dense_ranks[eid])
            fused.append((eid, score))

        fused.sort(key=lambda item: item[1], reverse=True)
        return fused[:candidate_limit]

    def _rerank(
        self,
        query: str,
        candidates: list[tuple[str, float]],
        *,
        domain: str | None,
        top_k: int,
    ) -> list[RetrievedPassage]:
        if not candidates:
            return []

        chunks = [self._chunk_by_id[eid] for eid, _ in candidates if eid in self._chunk_by_id]
        rrf_scores = {eid: score for eid, score in candidates}
        cross_encoder = self._get_cross_encoder()

        scored_passages: list[RetrievedPassage] = []
        if cross_encoder is not None:
            pairs = [(query, chunk.verbatim_text) for chunk in chunks]
            raw_scores = cross_encoder.predict(pairs)
            for chunk, score in zip(chunks, raw_scores, strict=True):
                scored_passages.append(
                    RetrievedPassage(
                        evidence_id=chunk.evidence_id,
                        doc_id=chunk.doc_id,
                        sop_id=chunk.sop_id,
                        section_id=chunk.section_id,
                        section_title=chunk.section_title,
                        domain=chunk.domain,
                        verbatim_text=chunk.verbatim_text,
                        rerank_score=round(float(score), 6),
                    )
                )
        else:
            # Lightweight deterministic fallback scorer for fast local CI without 1GB model pull
            query_tokens = set(tokenize_identifier_preserving(query))
            domain_norm = domain.strip().lower() if domain else None
            for chunk in chunks:
                doc_tokens = set(
                    tokenize_identifier_preserving(
                        f"{chunk.sop_id} {chunk.section_id} {chunk.verbatim_text}"
                    )
                )
                overlap = (
                    len(query_tokens & doc_tokens) / max(len(query_tokens), 1)
                    if query_tokens
                    else 0.0
                )
                domain_bonus = 0.15 if (domain_norm and chunk.domain == domain_norm) else 0.0
                rrf_norm = rrf_scores.get(chunk.evidence_id, 0.0) * 30.0
                score = round(0.55 * overlap + 0.45 * rrf_norm + domain_bonus, 6)
                scored_passages.append(
                    RetrievedPassage(
                        evidence_id=chunk.evidence_id,
                        doc_id=chunk.doc_id,
                        sop_id=chunk.sop_id,
                        section_id=chunk.section_id,
                        section_title=chunk.section_title,
                        domain=chunk.domain,
                        verbatim_text=chunk.verbatim_text,
                        rerank_score=score,
                    )
                )

        scored_passages.sort(key=lambda item: item.rerank_score, reverse=True)
        return scored_passages[:top_k]

    def search(
        self,
        query: str,
        *,
        domain: str | None = None,
        top_k: int = 5,
    ) -> list[RetrievedPassage]:
        """Run BM25 + Qdrant dense search -> RRF(k=60) -> Cross-Encoder reranking."""
        lexical_hits = self._bm25_search(query, domain=domain, limit=20)
        dense_hits = self._dense_search(query, domain=domain, limit=20)
        fused = self._rrf_fuse(lexical_hits, dense_hits, candidate_limit=20)
        return self._rerank(query, fused, domain=domain, top_k=top_k)
