"""AdversarialCritic node: deterministic dual-citation, Decimal math, and exemption gate."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import ValidationError

from engine.exemption import evaluate_clause_exemption
from engine.state import ComplianceState, ImpactProposal
from mcp_servers import compliance_ro

MAX_CRITIC_LOOPS = 3
MAX_TOKENS_PER_CLAUSE = 12000


def compute_proof_hash(proposal_dict: dict[str, Any]) -> str:
    """Compute canonical SHA-256 proof hash over a verified ImpactProposal dict."""
    canonical = json.dumps(proposal_dict, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def adversarial_critic(state: ComplianceState) -> dict[str, Any]:
    """Verify verbatim citations, deterministic Decimal math, and exemption carve-outs."""
    clause_delta = dict(state["clause_delta"])
    evidence_registry = dict(state.get("evidence_registry") or {})
    reg_clauses: dict[str, str] = dict(evidence_registry.get("reg_clauses") or {})
    sop_chunks: dict[str, str] = dict(evidence_registry.get("sop_chunks") or {})
    rule_configs: list[dict[str, Any]] = list(evidence_registry.get("rule_configs") or [])
    math_verdicts: list[dict[str, Any]] = list(evidence_registry.get("math_verdicts") or [])
    source_clauses: dict[str, str] = dict(evidence_registry.get("source_clauses") or {})

    loop_count = int(state.get("loop_count", 0))
    tokens_used = int(state.get("tokens_used", 0))
    raw_draft = state.get("draft_proposal")

    failures: list[str] = []
    proposal: ImpactProposal | None = None

    if raw_draft is None:
        failures.append("Missing draft_proposal from RedlineDrafter.")
    else:
        try:
            proposal = ImpactProposal.model_validate(raw_draft)
        except ValidationError as exc:
            failures.append(f"ImpactProposal schema validation failed: {exc}")

    # Pass 1: Deterministic Dual-Citation & Verbatim Substring Gate (Invariant I-1)
    if proposal is not None:
        if proposal.verdict != "NO_IMPACT" and not proposal.citations:
            failures.append("Non-NO_IMPACT proposal must include at least one DualCitation.")

        for idx, cit in enumerate(proposal.citations):
            reg_body = reg_clauses.get(cit.reg_clause_id)
            if reg_body is None:
                failures.append(
                    f"Citation[{idx}] regulatory clause {cit.reg_clause_id!r} "
                    "not found in evidence_registry.reg_clauses."
                )
            elif cit.reg_verbatim_span not in reg_body:
                failures.append(
                    f"Citation[{idx}] reg_verbatim_span is not a verbatim substring of "
                    f"Clause {cit.reg_clause_id!r}."
                )

            evidence_id = f"{cit.sop_id}::{cit.sop_section_id}"
            sop_body = sop_chunks.get(evidence_id)
            if sop_body is None:
                failures.append(
                    f"Citation[{idx}] SOP section {evidence_id!r} "
                    "not found in evidence_registry.sop_chunks."
                )
            elif cit.sop_verbatim_span not in sop_body:
                failures.append(
                    f"Citation[{idx}] sop_verbatim_span is not a verbatim substring of "
                    f"{evidence_id!r}."
                )

    # Pass 1b: Deterministic Decimal Math Verification via compliance_ro (Invariant I-2)
    old_thresholds = list(clause_delta.get("old_thresholds") or [])
    new_thresholds = list(clause_delta.get("new_thresholds") or [])
    if proposal is not None and proposal.config_patch is not None:
        rule_by_key = {str(r.get("rule_key")): r for r in rule_configs}
        matched_rule = rule_by_key.get(proposal.config_patch.rule_key)
        if matched_rule is None:
            failures.append(
                f"ConfigPatch rule_key {proposal.config_patch.rule_key!r} "
                "not found in evidence_registry.rule_configs."
            )
        elif old_thresholds and new_thresholds:
            try:
                verdict = compliance_ro.verify_numeric_deltas(
                    reg_old=str(old_thresholds[0]),
                    reg_new=str(new_thresholds[0]),
                    internal_val=str(matched_rule["current_value"]),
                    operator=str(matched_rule["comparison_op"]),
                )
                verdict["rule_key"] = matched_rule["rule_key"]
                math_verdicts.append(verdict)
                if proposal.config_patch.breach_direction != verdict["breach_direction"]:
                    failures.append(
                        f"ConfigPatch breach_direction {proposal.config_patch.breach_direction!r} "
                        f"does not match verify_numeric_deltas {verdict['breach_direction']!r}."
                    )
                if not verdict["is_breach"] and proposal.verdict == "BREACH_CONFIRMED":
                    failures.append(
                        "verify_numeric_deltas reports no breach; cannot mark BREACH_CONFIRMED."
                    )
            except ValueError as exc:
                failures.append(f"verify_numeric_deltas failed: {exc}")

    # Pass 2: Adversarial Cross-Reference Exemption Audit
    cross_refs: list[str] = list(clause_delta.get("cross_references") or [])
    entity_profile = evidence_registry.get("entity_profile")
    if proposal is not None and cross_refs:
        if entity_profile is None:
            failures.append(
                "Cross-referenced clauses exist; fetch entity_profile and evaluate exemptions."
            )
        elif not proposal.exemption_checked:
            failures.append("exemption_checked must be True when cross_references are present.")
        else:
            missing_refs = [
                ref_id
                for ref_id in cross_refs
                if ref_id not in reg_clauses and ref_id in source_clauses
            ]
            if missing_refs:
                failures.append(
                    f"Fetch cross-referenced Clause {missing_refs[0]} into reg_clauses "
                    "for exemption check."
                )
            else:
                _, is_exempt, exempt_reason = evaluate_clause_exemption(
                    cross_references=cross_refs,
                    reg_clauses=reg_clauses,
                    entity_profile=entity_profile,
                )
                if is_exempt and proposal.verdict == "BREACH_CONFIRMED":
                    failures.append(
                        f"{exempt_reason} Downgrade verdict to EXEMPT_VERIFIED."
                    )

    updated_registry = {**evidence_registry, "math_verdicts": math_verdicts}

    if not failures and proposal is not None:
        proposal_dict = proposal.model_dump(mode="json")
        return {
            "evidence_registry": updated_registry,
            "draft_proposal": proposal_dict,
            "critic_verdict": "PASS",
            "critic_feedback": "",
            "proof_hash": compute_proof_hash(proposal_dict),
            "loop_count": loop_count,
        }

    next_loop = loop_count + 1
    feedback_text = " | ".join(failures) if failures else "Critic verification failed."

    if next_loop < MAX_CRITIC_LOOPS and tokens_used < MAX_TOKENS_PER_CLAUSE:
        return {
            "evidence_registry": updated_registry,
            "critic_verdict": "FAIL",
            "critic_feedback": feedback_text,
            "loop_count": next_loop,
            "proof_hash": "",
        }

    # Hard cap reached (Invariant I-5): escalate to MANUAL_REVIEW for human officer
    escalated_dict = dict(raw_draft) if isinstance(raw_draft, dict) else {}
    if proposal is not None:
        escalated_dict = proposal.model_copy(
            update={
                "verdict": "MANUAL_REVIEW",
                "summary": f"[ESCALATED AFTER {next_loop} LOOPS] {proposal.summary}",
                "exemption_note": feedback_text,
            }
        ).model_dump(mode="json")
    else:
        escalated_dict.update(
            {
                "proposal_id": str(escalated_dict.get("proposal_id") or "manual-review"),
                "clause_id": str(clause_delta.get("clause_id", "")),
                "domain": str(state.get("domain", "payments")),
                "verdict": "MANUAL_REVIEW",
                "summary": f"[ESCALATED AFTER {next_loop} LOOPS] {feedback_text}",
                "citations": [],
                "sop_redline_old": "",
                "sop_redline_new": "",
                "config_patch": None,
                "exemption_checked": False,
                "exemption_note": feedback_text,
            }
        )

    return {
        "evidence_registry": updated_registry,
        "draft_proposal": escalated_dict,
        "critic_verdict": "ESCALATE",
        "critic_feedback": feedback_text,
        "loop_count": next_loop,
        "proof_hash": compute_proof_hash(escalated_dict),
    }
