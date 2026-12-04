"""FastAPI routes for listing pending HITL reviews and resuming interrupted threads."""

from __future__ import annotations

import os
from typing import Any

import psycopg
from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException, Request, status
from langgraph.types import Command

from apps.api.auth import AnalystOrOfficerDep, OfficerOnlyDep
from apps.api.schemas import (
    PausedReviewSummary,
    PendingReviewsResponse,
    ReviewDecisionRequest,
    ReviewDecisionResponse,
)
from mcp_servers.token_auth import mint_approval_token

load_dotenv()

DEFAULT_RW_DSN = "postgresql://regdiff_rw:regdiff_rw_dev_pass@localhost:5433/regdiff"

router = APIRouter(prefix="/api/v1/reviews", tags=["reviews"])


def _get_rw_dsn() -> str:
    return os.getenv("REGDIFF_RW_DSN", DEFAULT_RW_DSN)


def _normalize_decision(raw_decision: str) -> str:
    lowered = raw_decision.strip().lower()
    if lowered == "approve":
        return "APPROVE"
    if lowered in ("edit_and_approve", "edit_approve"):
        return "EDIT_APPROVE"
    if lowered == "reject":
        return "REJECT"
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=f"Unsupported decision value: {raw_decision!r}",
    )


@router.get("/pending", response_model=PendingReviewsResponse)
async def list_pending_reviews(
    request: Request,
    principal: AnalystOrOfficerDep,
) -> PendingReviewsResponse:
    """List all paused HITL proposals awaiting Compliance Officer review."""
    del principal
    with psycopg.connect(_get_rw_dsn()) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT proposal_id::text, thread_id, assessment_id, clause_id, domain,
                       impact_verdict, proposal_json, proof_hash, hitl_status, created_at_utc
                FROM governance_audit.hitl_proposals
                WHERE hitl_status = 'PENDING'
                ORDER BY created_at_utc DESC
                """
            )
            rows = cur.fetchall()

    graph = request.app.state.graph
    reviews: list[PausedReviewSummary] = []
    for row in rows:
        (
            proposal_id,
            thread_id,
            assessment_id,
            clause_id,
            domain,
            impact_verdict,
            proposal_json,
            proof_hash,
            hitl_status,
            created_at_utc,
        ) = row

        clause_delta: dict[str, Any] = {}
        critic_verdict = "PASS"
        loop_count = 0
        try:
            snapshot = await graph.aget_state(config={"configurable": {"thread_id": thread_id}})
            if snapshot and snapshot.values:
                clause_delta = dict(snapshot.values.get("clause_delta") or {})
                critic_verdict = str(snapshot.values.get("critic_verdict") or "PASS")
                loop_count = int(snapshot.values.get("loop_count") or 0)
        except Exception:
            pass

        reviews.append(
            PausedReviewSummary(
                thread_id=thread_id,
                proposal_id=proposal_id,
                assessment_id=assessment_id,
                clause_id=clause_id,
                domain=domain,
                impact_verdict=impact_verdict,
                proof_hash=proof_hash,
                hitl_status=hitl_status,
                proposal=dict(proposal_json or {}),
                clause_delta=clause_delta,
                critic_verdict=critic_verdict,
                loop_count=loop_count,
                created_at_utc=created_at_utc.isoformat() if created_at_utc else None,
            )
        )

    return PendingReviewsResponse(count=len(reviews), reviews=reviews)


@router.post("/{thread_id}/decision", response_model=ReviewDecisionResponse)
async def submit_review_decision(
    thread_id: str,
    payload: ReviewDecisionRequest,
    request: Request,
    principal: OfficerOnlyDep,
) -> ReviewDecisionResponse:
    """Approve, edit-and-approve, or reject a paused HITL thread (COMPLIANCE_OFFICER only)."""
    with psycopg.connect(_get_rw_dsn()) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT proposal_id::text, proof_hash, hitl_status
                FROM governance_audit.hitl_proposals
                WHERE thread_id = %s
                ORDER BY created_at_utc DESC
                LIMIT 1
                """,
                (thread_id,),
            )
            row = cur.fetchone()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No HITL proposal found for thread_id={thread_id!r}",
        )

    proposal_id, proof_hash, hitl_status = row
    if hitl_status != "PENDING":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Proposal {proposal_id} is already in status {hitl_status}",
        )

    decision = _normalize_decision(payload.decision)
    resume_payload: dict[str, Any] = {
        "decision": decision,
        "reviewer_id": principal.actor_id,
        "reviewer_notes": payload.reviewer_notes,
        "edited_sop_redline_new": payload.edited_sop_redline_new,
        "edited_config_value": payload.edited_config_value,
    }

    if decision == "REJECT":
        resume_payload["approval_token"] = mint_approval_token(
            thread_id=thread_id,
            proposal_id=proposal_id,
            proof_hash=proof_hash,
        )
    else:
        resume_payload["approval_tokens"] = {
            "open_redline_pr": mint_approval_token(
                thread_id=thread_id,
                proposal_id=proposal_id,
                proof_hash=proof_hash,
            ),
            "create_compliance_ticket": mint_approval_token(
                thread_id=thread_id,
                proposal_id=proposal_id,
                proof_hash=proof_hash,
            ),
            "append_audit_entry": mint_approval_token(
                thread_id=thread_id,
                proposal_id=proposal_id,
                proof_hash=proof_hash,
            ),
        }

    graph = request.app.state.graph
    resumed_state = await graph.ainvoke(
        Command(resume=resume_payload),
        config={"configurable": {"thread_id": thread_id}},
    )
    execution_result = dict(resumed_state.get("execution_result") or {})

    return ReviewDecisionResponse(
        status=str(execution_result.get("status", decision)),
        thread_id=thread_id,
        proposal_id=proposal_id,
        proof_hash=proof_hash,
        reviewer_id=principal.actor_id,
        execution_result=execution_result,
    )
