"""LangGraph StateGraph assembly and AsyncPostgresSaver checkpointing for RegDiff-MCP."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from dotenv import load_dotenv
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph

from engine.nodes.critic import adversarial_critic
from engine.nodes.drafter import redline_drafter
from engine.nodes.executor import hitl_executor
from engine.nodes.mapper import control_mapper
from engine.nodes.router import impact_router
from engine.state import ClauseDelta, ComplianceState

load_dotenv()

DEFAULT_RW_DSN = "postgresql://regdiff_rw:regdiff_rw_dev_pass@localhost:5433/regdiff"


def configure_async_event_loop_policy() -> None:
    """Ensure Windows uses SelectorEventLoop required by async psycopg/AsyncPostgresSaver."""
    if sys.platform == "win32":
        policy = asyncio.get_event_loop_policy()
        if not isinstance(policy, asyncio.WindowsSelectorEventLoopPolicy):
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def _route_after_router(state: ComplianceState) -> str:
    return "control_mapper" if state.get("is_substantive", False) else END


def _route_after_critic(state: ComplianceState) -> str:
    verdict = state.get("critic_verdict", "FAIL")
    if verdict == "FAIL":
        return "control_mapper"
    return "hitl_executor"


def build_compliance_graph(
    *,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> Any:
    """Compile the RegDiff-MCP LangGraph StateGraph with optional PostgreSQL checkpointer."""
    builder = StateGraph(ComplianceState)

    builder.add_node("impact_router", impact_router)
    builder.add_node("control_mapper", control_mapper)
    builder.add_node("redline_drafter", redline_drafter)
    builder.add_node("adversarial_critic", adversarial_critic)
    builder.add_node("hitl_executor", hitl_executor)

    builder.add_edge(START, "impact_router")
    builder.add_conditional_edges(
        "impact_router",
        _route_after_router,
        {
            "control_mapper": "control_mapper",
            END: END,
        },
    )
    builder.add_edge("control_mapper", "redline_drafter")
    builder.add_edge("redline_drafter", "adversarial_critic")
    builder.add_conditional_edges(
        "adversarial_critic",
        _route_after_critic,
        {
            "control_mapper": "control_mapper",
            "hitl_executor": "hitl_executor",
        },
    )
    builder.add_edge("hitl_executor", END)

    return builder.compile(checkpointer=checkpointer)


def build_initial_state(
    *,
    assessment_id: str,
    clause_delta: ClauseDelta | dict[str, Any],
    source_clauses: dict[str, str] | None = None,
    entity_id: str = "default_fintech",
) -> ComplianceState:
    """Create a clean, JSON-serializable initial ComplianceState for a ClauseDelta."""
    delta_dict = (
        clause_delta.model_dump(mode="json")
        if isinstance(clause_delta, ClauseDelta)
        else dict(clause_delta)
    )
    return ComplianceState(
        assessment_id=assessment_id,
        clause_delta=delta_dict,
        domain="",
        is_substantive=True,
        evidence_registry={
            "reg_clauses": {},
            "sop_chunks": {},
            "rule_configs": [],
            "entity_profile": None,
            "math_verdicts": [],
            "source_clauses": dict(source_clauses or {}),
            "entity_id": entity_id,
        },
        draft_proposal=None,
        critic_verdict="FAIL",
        critic_feedback="",
        proof_hash="",
        loop_count=0,
        tokens_used=0,
        hitl_decision=None,
        execution_result=None,
    )


@asynccontextmanager
async def async_postgres_checkpointer(
    dsn: str | None = None,
) -> AsyncIterator[AsyncPostgresSaver]:
    """Open an AsyncPostgresSaver backed by PostgreSQL (port 5433) and run setup()."""
    configure_async_event_loop_policy()
    conn_string = dsn or os.getenv("REGDIFF_RW_DSN", DEFAULT_RW_DSN)
    async with AsyncPostgresSaver.from_conn_string(conn_string) as saver:
        await saver.setup()
        yield saver
