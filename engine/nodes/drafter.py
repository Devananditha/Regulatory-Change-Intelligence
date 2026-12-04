"""RedlineDrafter node: synthesizes strict Pydantic ImpactProposal drafts."""

import uuid
from typing import Any

from langchain_core.runnables import RunnableConfig

from engine.llm import LLMClient, get_llm_client
from engine.state import ComplianceState, ImpactProposal


def _ensure_uuid(raw_id: str) -> str:
    try:
        return str(uuid.UUID(raw_id))
    except (ValueError, TypeError):
        return str(uuid.uuid5(uuid.NAMESPACE_URL, raw_id))


def redline_drafter(
    state: ComplianceState,
    config: RunnableConfig,
) -> dict[str, Any]:
    """Synthesize an ImpactProposal validated strictly against Pydantic v2 contracts."""
    configurable = config.get("configurable") or {}
    llm_client: LLMClient = configurable.get("llm_client") or get_llm_client()

    response = llm_client.synthesize_proposal(
        clause_delta=dict(state["clause_delta"]),
        domain=state["domain"],
        evidence_registry=dict(state.get("evidence_registry") or {}),
        critic_feedback=str(state.get("critic_feedback", "")),
        loop_count=int(state.get("loop_count", 0)),
    )
    validated = ImpactProposal.model_validate(response.proposal)
    normalized_id = _ensure_uuid(validated.proposal_id)
    if normalized_id != validated.proposal_id:
        validated = validated.model_copy(update={"proposal_id": normalized_id})
    total_tokens = int(state.get("tokens_used", 0)) + int(response.tokens_used)
    return {
        "draft_proposal": validated.model_dump(mode="json"),
        "tokens_used": total_tokens,
    }
