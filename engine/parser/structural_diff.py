"""Deterministic structural diff engine for Old vs. New regulatory clause ASTs."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from engine.parser.clause_parser import ClauseNode, parse_document
from engine.state import ClauseDelta, StrictContractModel

_TOKEN_RE = re.compile(r"[a-z0-9]+")


class DiffResult(StrictContractModel):
    """Output of diffing two ClauseNode ASTs, including boilerplate reduction metrics."""

    deltas: list[ClauseDelta]
    total_clauses_old: int
    total_clauses_new: int
    unchanged_count: int
    boilerplate_stripped_ratio: float
    char_reduction_ratio: float


def _clause_sort_key(clause_id: str) -> tuple[tuple[int, int | str], ...]:
    """Natural sort key for hierarchical IDs like 4.2(b) and 11.4."""
    parts = re.findall(r"\d+|[a-z]+", clause_id.lower())
    key: list[tuple[int, int | str]] = []
    for part in parts:
        if part.isdigit():
            key.append((0, int(part)))
        else:
            key.append((1, part))
    return tuple(key)


def _jaccard_similarity(text_a: str, text_b: str) -> float:
    tokens_a = set(_TOKEN_RE.findall(text_a.lower()))
    tokens_b = set(_TOKEN_RE.findall(text_b.lower()))
    if not tokens_a and not tokens_b:
        return 1.0
    if not tokens_a or not tokens_b:
        return 0.0
    return len(tokens_a & tokens_b) / len(tokens_a | tokens_b)


def _merge_unique(first: tuple[str, ...], second: tuple[str, ...]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for item in (*first, *second):
        if item not in seen:
            seen.add(item)
            merged.append(item)
    return merged


def _node_verbatim_body(node: ClauseNode) -> str:
    return node.text if node.text else node.title


def diff_clause_trees(
    old_tree: dict[str, ClauseNode],
    new_tree: dict[str, ClauseNode],
    *,
    renumber_threshold: float = 0.85,
) -> DiffResult:
    """Compare ``old_tree`` and ``new_tree`` and emit only substantive AST deltas."""
    all_ids = sorted(set(old_tree) | set(new_tree), key=_clause_sort_key)

    deltas: list[ClauseDelta] = []
    unchanged_count = 0
    total_chars = 0
    delta_chars = 0

    for clause_id in all_ids:
        old_node = old_tree.get(clause_id)
        new_node = new_tree.get(clause_id)

        if old_node is None and new_node is not None:
            new_body = _node_verbatim_body(new_node)
            total_chars += len(new_body)
            delta_chars += len(new_body)
            deltas.append(
                ClauseDelta(
                    clause_id=clause_id,
                    change_type="ADDED",
                    old_text="",
                    new_text=new_body,
                    old_thresholds=[],
                    new_thresholds=list(new_node.extracted_thresholds),
                    possible_renumber=False,
                    cross_references=list(new_node.cross_references),
                )
            )
            continue

        if old_node is not None and new_node is None:
            old_body = _node_verbatim_body(old_node)
            total_chars += len(old_body)
            delta_chars += len(old_body)
            deltas.append(
                ClauseDelta(
                    clause_id=clause_id,
                    change_type="DELETED",
                    old_text=old_body,
                    new_text="",
                    old_thresholds=list(old_node.extracted_thresholds),
                    new_thresholds=[],
                    possible_renumber=False,
                    cross_references=list(old_node.cross_references),
                )
            )
            continue

        assert old_node is not None and new_node is not None
        new_body = _node_verbatim_body(new_node)
        total_chars += len(new_body)

        if old_node.content_hash == new_node.content_hash:
            unchanged_count += 1
            continue

        old_body = _node_verbatim_body(old_node)
        delta_chars += len(new_body)
        deltas.append(
            ClauseDelta(
                clause_id=clause_id,
                change_type="MODIFIED",
                old_text=old_body,
                new_text=new_body,
                old_thresholds=list(old_node.extracted_thresholds),
                new_thresholds=list(new_node.extracted_thresholds),
                possible_renumber=False,
                cross_references=_merge_unique(
                    old_node.cross_references, new_node.cross_references
                ),
            )
        )

    # Detect possible renumbered clauses (Jaccard > 0.85 between DELETED and ADDED)
    deleted_indices = [i for i, d in enumerate(deltas) if d.change_type == "DELETED"]
    added_indices = [i for i, d in enumerate(deltas) if d.change_type == "ADDED"]
    renumber_indices: set[int] = set()
    for del_idx in deleted_indices:
        for add_idx in added_indices:
            sim = _jaccard_similarity(deltas[del_idx].old_text, deltas[add_idx].new_text)
            if sim > renumber_threshold:
                renumber_indices.add(del_idx)
                renumber_indices.add(add_idx)

    if renumber_indices:
        deltas = [
            d.model_copy(update={"possible_renumber": True}) if i in renumber_indices else d
            for i, d in enumerate(deltas)
        ]

    total_compared = len(all_ids)
    boilerplate_ratio = (unchanged_count / total_compared) if total_compared else 0.0
    char_reduction = (1.0 - (delta_chars / total_chars)) if total_chars else 0.0

    return DiffResult(
        deltas=deltas,
        total_clauses_old=len(old_tree),
        total_clauses_new=len(new_tree),
        unchanged_count=unchanged_count,
        boilerplate_stripped_ratio=round(boilerplate_ratio, 4),
        char_reduction_ratio=round(max(0.0, char_reduction), 4),
    )


def diff_documents(
    old_source: str | Path | bytes,
    new_source: str | Path | bytes,
    *,
    source_type: Literal["pdf", "text", "markdown"] | None = None,
) -> DiffResult:
    """Parse Old and New regulatory documents and return their structural DiffResult."""
    old_tree = parse_document(old_source, source_type=source_type)
    new_tree = parse_document(new_source, source_type=source_type)
    return diff_clause_trees(old_tree, new_tree)
