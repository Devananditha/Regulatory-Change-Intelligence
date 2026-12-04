"""Pydantic v2 data contracts and LangGraph ComplianceState definition."""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field

BreachDirection = Literal["TIGHTENED", "RELAXED", "UNCHANGED", "UNKNOWN"]
ImpactVerdict = Literal["BREACH_CONFIRMED", "EXEMPT_VERIFIED", "NO_IMPACT", "MANUAL_REVIEW"]
HITLDecisionType = Literal["APPROVE", "EDIT_APPROVE", "REJECT"]
ClauseChangeType = Literal["ADDED", "REMOVED", "DELETED", "MODIFIED"]
CriticVerdict = Literal["PASS", "FAIL", "ESCALATE"]


class StrictContractModel(BaseModel):
    """Base contract model enforcing strict schema validation (extra fields forbidden)."""

    model_config = ConfigDict(extra="forbid")


class DualCitation(StrictContractModel):
    """Verbatim regulatory clause + internal SOP dual-citation pair."""

    reg_clause_id: str = Field(..., min_length=1)
    reg_verbatim_span: str = Field(..., min_length=1)
    sop_id: str = Field(..., min_length=1)
    sop_section_id: str = Field(..., min_length=1)
    sop_verbatim_span: str = Field(..., min_length=1)


class ConfigPatch(StrictContractModel):
    """Proposed deterministic rule-configuration update for compliance_app.policy_rules."""

    rule_key: str = Field(..., min_length=1)
    current_value: str = Field(..., min_length=1)
    proposed_value: str = Field(..., min_length=1)
    value_unit: str = Field(..., min_length=1)
    breach_direction: BreachDirection


class ImpactProposal(StrictContractModel):
    """Structured compliance gap and redline proposal produced by RedlineDrafter."""

    proposal_id: str = Field(..., min_length=1)
    clause_id: str = Field(..., min_length=1)
    domain: str = Field(..., min_length=1)
    verdict: ImpactVerdict
    summary: str = Field(..., min_length=1)
    citations: list[DualCitation] = Field(default_factory=list)
    sop_redline_old: str = ""
    sop_redline_new: str = ""
    config_patch: ConfigPatch | None = None
    exemption_checked: bool = False
    exemption_note: str = ""


class HITLDecisionRequest(StrictContractModel):
    """Human-in-the-loop officer decision payload submitted via FastAPI."""

    decision: HITLDecisionType
    reviewer_notes: str = ""
    edited_sop_redline_new: str | None = None
    edited_config_value: str | None = None


class ClauseDelta(StrictContractModel):
    """Deterministic structural diff between an Old and New regulatory clause."""

    clause_id: str = Field(..., min_length=1)
    change_type: ClauseChangeType
    old_text: str = ""
    new_text: str = ""
    old_thresholds: list[str] = Field(default_factory=list)
    new_thresholds: list[str] = Field(default_factory=list)
    possible_renumber: bool = False
    cross_references: list[str] = Field(default_factory=list)


class EvidenceRegistry(StrictContractModel):
    """Ground-truth evidence collected from read-only MCP tools for Critic verification."""

    reg_clauses: dict[str, str] = Field(default_factory=dict)
    sop_chunks: dict[str, str] = Field(default_factory=dict)
    rule_configs: list[dict[str, Any]] = Field(default_factory=list)
    entity_profile: dict[str, Any] | None = None
    math_verdicts: list[dict[str, Any]] = Field(default_factory=list)


class ComplianceState(TypedDict):
    """JSON-serializable LangGraph state persisted via AsyncPostgresSaver."""

    assessment_id: str
    clause_delta: dict[str, Any]
    domain: str
    is_substantive: bool
    evidence_registry: dict[str, Any]
    draft_proposal: dict[str, Any] | None
    critic_verdict: CriticVerdict
    critic_feedback: str
    proof_hash: str
    loop_count: int
    tokens_used: int
    hitl_decision: dict[str, Any] | None
    execution_result: dict[str, Any] | None
