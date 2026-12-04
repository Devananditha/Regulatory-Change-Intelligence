"""Strict Pydantic v2 request/response schemas for the FastAPI HITL service."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from engine.state import StrictContractModel

ReviewDecisionInput = Literal[
    "approve",
    "edit_and_approve",
    "reject",
    "APPROVE",
    "EDIT_APPROVE",
    "REJECT",
]


class AnalyzeDiffRequest(StrictContractModel):
    """Payload to diff Old vs. New regulatory circulars and run LangGraph threads."""

    old_text: str = Field(..., min_length=1)
    new_text: str = Field(..., min_length=1)
    assessment_id: str | None = None
    entity_id: str = "default_fintech"


class PausedReviewSummary(StrictContractModel):
    """Paused HITL review summary returned by /diffs/analyze and /reviews/pending."""

    thread_id: str
    proposal_id: str
    assessment_id: str
    clause_id: str
    domain: str
    impact_verdict: str
    proof_hash: str
    hitl_status: str
    proposal: dict[str, Any]
    clause_delta: dict[str, Any] = Field(default_factory=dict)
    critic_verdict: str = "PASS"
    loop_count: int = 0
    created_at_utc: str | None = None


class AnalyzeDiffResponse(StrictContractModel):
    """Response returned after running deterministic diff + LangGraph up to HITL interrupt."""

    assessment_id: str
    thread_id: str | None
    thread_ids: list[str]
    total_deltas: int
    boilerplate_stripped_ratio: float
    paused_proposals: list[PausedReviewSummary]
    skipped_clauses: list[str]


class PendingReviewsResponse(StrictContractModel):
    """List of pending HITL reviews awaiting compliance officer sign-off."""

    count: int
    reviews: list[PausedReviewSummary]


class ReviewDecisionRequest(StrictContractModel):
    """Compliance Officer decision payload for POST /api/v1/reviews/{thread_id}/decision."""

    decision: ReviewDecisionInput
    reviewer_notes: str = ""
    edited_sop_redline_new: str | None = None
    edited_config_value: str | None = None


class ReviewDecisionResponse(StrictContractModel):
    """Response returned after resuming a paused HITL graph thread."""

    status: str
    thread_id: str
    proposal_id: str
    proof_hash: str
    reviewer_id: str
    execution_result: dict[str, Any]


class AuditChainEntry(StrictContractModel):
    """Single verified row from governance_audit.audit_ledger."""

    seq_id: int
    event_ts_utc: str
    actor_id: str
    action_type: str
    proposal_id: str | None
    payload_json: dict[str, Any]
    prev_hash: str
    entry_hash: str


class AuditChainResponse(StrictContractModel):
    """Verification report for GET /api/v1/audit/chain."""

    valid: bool
    rows_checked: int
    tampered_seq_id: int | None = None
    reason: str | None = None
    latest_hash: str
    entries: list[AuditChainEntry] = Field(default_factory=list)


class HealthResponse(StrictContractModel):
    """Service readiness report for GET /health."""

    status: Literal["ok", "degraded"]
    postgres_rw: bool
    postgres_ro: bool
    qdrant: bool
    mcp_compliance_ro_tools: int
    mcp_governance_rw_tools: int
    details: dict[str, str] = Field(default_factory=dict)


class DomainMetricsSummary(StrictContractModel):
    """Per-domain officer review latency and approval rate telemetry."""

    domain: str
    total_reviewed: int
    officer_approval_rate: float
    p50_wait_sec: float
    p95_wait_sec: float


class MetricsSummaryResponse(StrictContractModel):
    """Response payload for GET /api/v1/metrics/summary."""

    total_reviewed: int
    domains: list[DomainMetricsSummary] = Field(default_factory=list)


class SampleScenarioItem(StrictContractModel):
    """Curated demo scenario returned by GET /api/v1/fixtures/samples."""

    id: str
    title: str
    description: str
    tag: str
    entity_id: str
    old_text: str
    new_text: str


class SampleScenariosResponse(StrictContractModel):
    """Response payload for GET /api/v1/fixtures/samples."""

    scenarios: list[SampleScenarioItem]
