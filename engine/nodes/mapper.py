"""ControlMapper node: gathers grounded SOP chunks, Postgres rules, and entity profiles."""

from __future__ import annotations

from typing import Any

from engine.state import ComplianceState
from mcp_servers import compliance_ro


def _select_rule_for_delta(
    clause_delta: dict[str, Any],
    rule_configs: list[dict[str, Any]],
    sop_chunks: dict[str, str],
) -> dict[str, Any] | None:
    if not rule_configs:
        return None
    clause_text = f"{clause_delta.get('old_text', '')} {clause_delta.get('new_text', '')}".lower()
    sop_text = " ".join(sop_chunks.values()).lower()

    best_rule: dict[str, Any] | None = None
    best_score = 0
    for rule in rule_configs:
        rule_key = str(rule.get("rule_key", "")).lower()
        score = 0
        if rule_key and rule_key in sop_text:
            score += 10
        for part in rule_key.split("_"):
            if len(part) > 2 and part in clause_text:
                score += 1
        if score > best_score:
            best_score = score
            best_rule = rule
    return best_rule


def control_mapper(state: ComplianceState) -> dict[str, Any]:
    """Query exclusively read-only MCP tools (compliance_ro) to populate evidence_registry."""
    clause_delta = dict(state["clause_delta"])
    domain = state.get("domain", "payments")
    critic_feedback = str(state.get("critic_feedback", ""))
    loop_count = int(state.get("loop_count", 0))

    existing = dict(state.get("evidence_registry") or {})
    reg_clauses: dict[str, str] = dict(existing.get("reg_clauses") or {})
    sop_chunks: dict[str, str] = dict(existing.get("sop_chunks") or {})
    source_clauses: dict[str, str] = dict(existing.get("source_clauses") or {})
    math_verdicts: list[dict[str, Any]] = list(existing.get("math_verdicts") or [])

    clause_id = str(clause_delta.get("clause_id", ""))
    clause_body = str(clause_delta.get("new_text") or clause_delta.get("old_text") or "")
    if clause_id and clause_body:
        reg_clauses[clause_id] = clause_body

    # Pull cross-referenced regulatory clauses (e.g., Clause 11.4 exemptions) verbatim
    cross_refs: list[str] = list(clause_delta.get("cross_references") or [])
    for ref_id in cross_refs:
        if ref_id in source_clauses and ref_id not in reg_clauses:
            reg_clauses[ref_id] = source_clauses[ref_id]

    # Query Hybrid RAG via mcp-compliance-ro
    query_parts = [clause_body]
    if critic_feedback:
        query_parts.append(critic_feedback)
    search_query = " ".join(part for part in query_parts if part).strip()
    search_domain = None if loop_count > 0 else domain
    passages = compliance_ro.search_internal_controls(
        query=search_query,
        domain=search_domain,
        top_k=5,
    )
    for passage in passages:
        evidence_id = str(passage["evidence_id"])
        sop_chunks[evidence_id] = str(passage["verbatim_text"])

    # Query live PostgreSQL rule configs via mcp-compliance-ro (regdiff_ro)
    rule_configs = compliance_ro.query_rule_configs(domain=domain)

    # Fetch entity profile if cross-references exist or Critic requests exemption check
    entity_profile = existing.get("entity_profile")
    needs_entity = bool(cross_refs) or (
        "exemption" in critic_feedback.lower()
        or "entity_profile" in critic_feedback.lower()
        or "carve-out" in critic_feedback.lower()
    )
    if needs_entity and entity_profile is None:
        entity_id = str(existing.get("entity_id", "default_fintech"))
        entity_profile = compliance_ro.get_entity_profile(entity_id=entity_id)

    # Pre-compute deterministic Decimal numeric delta verdict if thresholds & rule align
    old_thresh = list(clause_delta.get("old_thresholds") or [])
    new_thresh = list(clause_delta.get("new_thresholds") or [])
    matched_rule = _select_rule_for_delta(clause_delta, rule_configs, sop_chunks)
    if old_thresh and new_thresh and matched_rule is not None:
        try:
            verdict = compliance_ro.verify_numeric_deltas(
                reg_old=str(old_thresh[0]),
                reg_new=str(new_thresh[0]),
                internal_val=str(matched_rule["current_value"]),
                operator=str(matched_rule["comparison_op"]),
            )
            verdict["rule_key"] = matched_rule["rule_key"]
            math_verdicts.append(verdict)
        except ValueError:
            pass

    updated_registry: dict[str, Any] = {
        **existing,
        "reg_clauses": reg_clauses,
        "sop_chunks": sop_chunks,
        "rule_configs": rule_configs,
        "entity_profile": entity_profile,
        "math_verdicts": math_verdicts,
    }
    return {"evidence_registry": updated_registry}
