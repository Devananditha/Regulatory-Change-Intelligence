"""Read-only MCP server (mcp-compliance-ro) for diagnostic compliance tools."""

from __future__ import annotations

import os
import re
from decimal import Decimal, InvalidOperation
from typing import Any

import psycopg
from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer

from engine.parser.numeric_extractor import ExtractedThreshold, normalize_threshold
from engine.parser.structural_diff import diff_documents
from engine.rag.hybrid_retriever import HybridSOPRetriever

load_dotenv()

DEFAULT_RO_DSN = "postgresql://regdiff_ro:regdiff_ro_dev_pass@localhost:5433/regdiff"
_BARE_NUMBER_RE = re.compile(r"^\s*\d+(?:,\d{3})*(?:\.\d+)?\s*$")

mcp = MCPServer("mcp-compliance-ro")

_RETRIEVER: HybridSOPRetriever | None = None


def get_retriever() -> HybridSOPRetriever:
    """Return a lazily initialized HybridSOPRetriever singleton."""
    global _RETRIEVER
    if _RETRIEVER is None:
        _RETRIEVER = HybridSOPRetriever()
    return _RETRIEVER


def _get_ro_dsn() -> str:
    return os.getenv("REGDIFF_RO_DSN", DEFAULT_RO_DSN)


def _format_decimal(value: Decimal) -> str:
    normalized = value.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _parse_with_shared_unit(
    raw_val: str,
    ref_old: ExtractedThreshold,
    ref_new: ExtractedThreshold,
) -> ExtractedThreshold:
    """Parse ``internal_val``, inheriting shared unit only when ``raw_val`` is bare numeric."""
    if _BARE_NUMBER_RE.match(raw_val) and ref_old.canonical_unit == ref_new.canonical_unit:
        if ref_old.raw_unit == ref_new.raw_unit:
            if ref_old.raw_unit == "t_plus_days":
                return normalize_threshold(f"T+{raw_val.strip()}")
            if ref_old.raw_unit == "%":
                return normalize_threshold(f"{raw_val.strip()}%")
            if ref_old.raw_unit == "business_days":
                return normalize_threshold(f"{raw_val.strip()} business days")
            if ref_old.raw_unit == ref_old.canonical_unit:
                return normalize_threshold(f"{raw_val.strip()} {ref_old.raw_unit}")
            return normalize_threshold(f"{raw_val.strip()} {ref_old.raw_unit}")
    return normalize_threshold(raw_val)


@mcp.tool()
def get_clause_diff(old_text: str, new_text: str) -> dict[str, Any]:
    """Deterministically diff Old vs. New regulatory text into ClauseDelta items."""
    result = diff_documents(old_text, new_text, source_type="text")
    return result.model_dump(mode="json")


@mcp.tool()
def search_internal_controls(
    query: str,
    domain: str | None = None,
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """Query Hybrid RAG (BM25 + Qdrant + RRF + Reranker) over internal SOPs."""
    retriever = get_retriever()
    passages = retriever.search(query, domain=domain, top_k=top_k)
    return [passage.model_dump(mode="json") for passage in passages]


@mcp.tool()
def query_rule_configs(
    domain: str,
    rule_keys: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Execute parameterized SELECT query against compliance_app.policy_rules as regdiff_ro."""
    dsn = _get_ro_dsn()
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            if rule_keys:
                cur.execute(
                    """
                    SELECT rule_id, domain, rule_key, current_value, value_unit,
                           comparison_op, owning_service, linked_sop_id, updated_at_utc
                    FROM compliance_app.policy_rules
                    WHERE domain = %s AND rule_key = ANY(%s)
                    ORDER BY rule_id ASC
                    """,
                    (domain.strip().lower(), rule_keys),
                )
            else:
                cur.execute(
                    """
                    SELECT rule_id, domain, rule_key, current_value, value_unit,
                           comparison_op, owning_service, linked_sop_id, updated_at_utc
                    FROM compliance_app.policy_rules
                    WHERE domain = %s
                    ORDER BY rule_id ASC
                    """,
                    (domain.strip().lower(),),
                )
            rows = cur.fetchall()

    return [
        {
            "rule_id": row[0],
            "domain": row[1],
            "rule_key": row[2],
            "current_value": row[3],
            "value_unit": row[4],
            "comparison_op": row[5],
            "owning_service": row[6],
            "linked_sop_id": row[7],
            "updated_at_utc": row[8].isoformat() if row[8] else None,
        }
        for row in rows
    ]


@mcp.tool()
def get_entity_profile(entity_id: str = "default_fintech") -> dict[str, Any]:
    """Fetch entity regulatory tier, TPV, and active products as regdiff_ro."""
    dsn = _get_ro_dsn()
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT entity_id, legal_name, regulator_tier,
                       annual_tpv_inr_cr, active_products, updated_at_utc
                FROM compliance_app.entity_profiles
                WHERE entity_id = %s
                """,
                (entity_id,),
            )
            row = cur.fetchone()

    if row is None:
        raise ValueError(f"Unknown entity_id: {entity_id!r}")

    return {
        "entity_id": row[0],
        "legal_name": row[1],
        "regulator_tier": row[2],
        "annual_tpv_inr_cr": str(row[3]),
        "active_products": row[4],
        "updated_at_utc": row[5].isoformat() if row[5] else None,
    }


@mcp.tool()
def verify_numeric_deltas(
    reg_old: str,
    reg_new: str,
    internal_val: str,
    operator: str,
) -> dict[str, Any]:
    """Perform exact Python Decimal threshold comparison (zero LLM math)."""
    if operator not in ("<=", ">=", "=="):
        raise ValueError(f"Unsupported comparison operator: {operator!r}")

    try:
        old_t = normalize_threshold(reg_old)
        new_t = normalize_threshold(reg_new)
        int_t = _parse_with_shared_unit(internal_val, old_t, new_t)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid numeric threshold: {exc}") from exc

    units = {old_t.canonical_unit, new_t.canonical_unit, int_t.canonical_unit}
    if len(units) != 1:
        raise ValueError(
            "Unit mismatch across thresholds: "
            f"reg_old={old_t.canonical_unit}, "
            f"reg_new={new_t.canonical_unit}, "
            f"internal_val={int_t.canonical_unit}"
        )

    unit = old_t.canonical_unit
    old_v = old_t.canonical_value
    new_v = new_t.canonical_value
    int_v = int_t.canonical_value

    if operator == "<=":
        is_breach = not (int_v <= new_v)
        if new_v < old_v:
            direction = "TIGHTENED"
        elif new_v > old_v:
            direction = "RELAXED"
        else:
            direction = "UNCHANGED"
    elif operator == ">=":
        is_breach = not (int_v >= new_v)
        if new_v > old_v:
            direction = "TIGHTENED"
        elif new_v < old_v:
            direction = "RELAXED"
        else:
            direction = "UNCHANGED"
    else:  # "=="
        is_breach = int_v != new_v
        direction = "UNCHANGED" if new_v == old_v else "TIGHTENED"

    if direction == "TIGHTENED":
        status = "BREACH_TIGHTENED" if is_breach else "TIGHTENED_COMPLIANT"
    elif direction == "RELAXED":
        status = "RELAXED_BREACH" if is_breach else "RELAXED_NO_BREACH"
    else:
        status = "UNCHANGED_BREACH" if is_breach else "UNCHANGED_NO_BREACH"

    return {
        "status": status,
        "breach_direction": direction,
        "is_breach": is_breach,
        "operator": operator,
        "canonical_unit": unit,
        "reg_old_canonical": f"{_format_decimal(old_v)} {unit}",
        "reg_new_canonical": f"{_format_decimal(new_v)} {unit}",
        "internal_canonical": f"{_format_decimal(int_v)} {unit}",
        "delta": _format_decimal(new_v - old_v),
    }


if __name__ == "__main__":
    mcp.run()
