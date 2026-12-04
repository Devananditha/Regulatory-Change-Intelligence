"""HITL Executor node: persists proposal, pauses at interrupt(), and calls governance_rw."""

import json
import os
import uuid
from typing import Any

import psycopg
from dotenv import load_dotenv
from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from engine.nodes.critic import compute_proof_hash
from engine.state import ComplianceState
from mcp_servers import governance_rw

load_dotenv()

DEFAULT_RW_DSN = "postgresql://regdiff_rw:regdiff_rw_dev_pass@localhost:5433/regdiff"


def _get_rw_dsn() -> str:
    return os.getenv("REGDIFF_RW_DSN", DEFAULT_RW_DSN)


def _normalize_proposal_uuid(raw_id: str) -> str:
    try:
        return str(uuid.UUID(raw_id))
    except (ValueError, TypeError):
        return str(uuid.uuid5(uuid.NAMESPACE_URL, str(raw_id or uuid.uuid4())))


def _persist_pending_proposal(
    *,
    proposal_id: str,
    thread_id: str,
    assessment_id: str,
    clause_id: str,
    domain: str,
    impact_verdict: str,
    proposal_dict: dict[str, Any],
    proof_hash: str,
) -> None:
    canonical_json = json.dumps(proposal_dict, sort_keys=True, separators=(",", ":"))
    with psycopg.connect(_get_rw_dsn()) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO governance_audit.hitl_proposals
                    (proposal_id, thread_id, assessment_id, clause_id, domain,
                     impact_verdict, proposal_json, proof_hash, hitl_status)
                VALUES (%s::uuid, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                ON CONFLICT (proposal_id) DO NOTHING
                """,
                (
                    proposal_id,
                    thread_id,
                    assessment_id,
                    clause_id,
                    domain,
                    impact_verdict,
                    canonical_json,
                    proof_hash,
                    "PENDING",
                ),
            )
        conn.commit()


def _update_hitl_status(
    *,
    proposal_id: str,
    hitl_status: str,
    reviewer_id: str,
    reviewer_notes: str,
) -> None:
    with psycopg.connect(_get_rw_dsn()) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE governance_audit.hitl_proposals
                SET hitl_status = %s,
                    reviewer_id = %s,
                    reviewer_notes = %s,
                    decided_at_utc = NOW()
                WHERE proposal_id = %s::uuid
                """,
                (hitl_status, reviewer_id, reviewer_notes, proposal_id),
            )
        conn.commit()


def hitl_executor(
    state: ComplianceState,
    config: RunnableConfig,
) -> dict[str, Any]:
    """Pause at durable HITL interrupt(), then execute write-gated governance_rw tools."""
    proposal_dict = dict(state.get("draft_proposal") or {})
    clause_id = str(proposal_dict.get("clause_id") or state["clause_delta"].get("clause_id", ""))
    domain = str(proposal_dict.get("domain") or state.get("domain", "payments"))
    assessment_id = str(state["assessment_id"])
    configurable = config.get("configurable") or {}
    thread_id = str(configurable.get("thread_id") or f"{assessment_id}::{clause_id}")

    proposal_id = _normalize_proposal_uuid(str(proposal_dict.get("proposal_id", "")))
    proposal_dict["proposal_id"] = proposal_id
    proof_hash = str(state.get("proof_hash") or compute_proof_hash(proposal_dict))
    impact_verdict = str(proposal_dict.get("verdict") or "MANUAL_REVIEW")

    _persist_pending_proposal(
        proposal_id=proposal_id,
        thread_id=thread_id,
        assessment_id=assessment_id,
        clause_id=clause_id,
        domain=domain,
        impact_verdict=impact_verdict,
        proposal_dict=proposal_dict,
        proof_hash=proof_hash,
    )

    decision_payload: dict[str, Any] = interrupt(
        {
            "proposal_id": proposal_id,
            "thread_id": thread_id,
            "proof_hash": proof_hash,
            "proposal": proposal_dict,
        }
    )

    decision = str(decision_payload.get("decision", "")).upper()
    reviewer_id = str(decision_payload.get("reviewer_id") or "compliance-officer")
    reviewer_notes = str(decision_payload.get("reviewer_notes") or "")

    if decision == "REJECT":
        _update_hitl_status(
            proposal_id=proposal_id,
            hitl_status="REJECTED",
            reviewer_id=reviewer_id,
            reviewer_notes=reviewer_notes,
        )
        audit_res = None
        audit_token = (decision_payload.get("approval_tokens") or {}).get(
            "append_audit_entry"
        ) or decision_payload.get("approval_token")
        if audit_token:
            audit_res = governance_rw.append_audit_entry(
                approval_token=str(audit_token),
                actor_id=reviewer_id,
                action_type="HITL_REJECTED",
                proposal_id=proposal_id,
                proof_hash=proof_hash,
                payload={"decision": "REJECT", "reviewer_notes": reviewer_notes},
            )
        return {
            "hitl_decision": decision_payload,
            "execution_result": {
                "status": "REJECTED",
                "proposal_id": proposal_id,
                "audit": audit_res,
            },
        }

    # APPROVE / EDIT_APPROVE path -> invoke write-gated governance_rw tools
    new_redline = str(
        decision_payload.get("edited_sop_redline_new")
        or proposal_dict.get("sop_redline_new")
        or ""
    )
    old_redline = str(proposal_dict.get("sop_redline_old") or "")
    citations = list(proposal_dict.get("citations") or [])
    sop_id = citations[0]["sop_id"] if citations else "SOP-GOV-001"
    sop_path = f"evals/corpus/sops/{sop_id}.md"

    tokens_map: dict[str, str] = dict(decision_payload.get("approval_tokens") or {})
    single_token = str(decision_payload.get("approval_token") or "")

    results: dict[str, Any] = {"proposal_id": proposal_id, "actions": []}

    if tokens_map:
        if "open_redline_pr" in tokens_map:
            pr_res = governance_rw.open_redline_pr(
                approval_token=tokens_map["open_redline_pr"],
                proposal_id=proposal_id,
                proof_hash=proof_hash,
                sop_path=sop_path,
                old_text=old_redline,
                new_text=new_redline,
            )
            results["pr"] = pr_res
            results["actions"].append("open_redline_pr")

        if "create_compliance_ticket" in tokens_map:
            ticket_res = governance_rw.create_compliance_ticket(
                approval_token=tokens_map["create_compliance_ticket"],
                proposal_id=proposal_id,
                proof_hash=proof_hash,
                owner_team=f"{domain}-compliance",
                summary=str(proposal_dict.get("summary") or f"Remediate Clause {clause_id}"),
            )
            results["ticket"] = ticket_res
            results["actions"].append("create_compliance_ticket")

        if "append_audit_entry" in tokens_map:
            audit_res = governance_rw.append_audit_entry(
                approval_token=tokens_map["append_audit_entry"],
                actor_id=reviewer_id,
                action_type=f"HITL_{decision}",
                proposal_id=proposal_id,
                proof_hash=proof_hash,
                payload={"decision": decision, "reviewer_notes": reviewer_notes},
            )
            results["audit"] = audit_res
            results["actions"].append("append_audit_entry")
    else:
        # Single-use approval token path: fail closed inside governance_rw if missing/invalid
        pr_res = governance_rw.open_redline_pr(
            approval_token=single_token,
            proposal_id=proposal_id,
            proof_hash=proof_hash,
            sop_path=sop_path,
            old_text=old_redline,
            new_text=new_redline,
        )
        results["pr"] = pr_res
        results["actions"].append("open_redline_pr")

    _update_hitl_status(
        proposal_id=proposal_id,
        hitl_status="EXECUTED",
        reviewer_id=reviewer_id,
        reviewer_notes=reviewer_notes,
    )
    results["status"] = "EXECUTED"
    return {
        "hitl_decision": decision_payload,
        "execution_result": results,
    }
