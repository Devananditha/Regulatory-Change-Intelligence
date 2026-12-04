"""Phase 4 tests for LangGraph orchestration, Adversarial Critic loop, and durable HITL."""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

import psycopg
import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from engine.graph import (
    async_postgres_checkpointer,
    build_compliance_graph,
    build_initial_state,
)
from engine.llm import DeterministicMockLLM, LLMResponse
from engine.parser.clause_parser import parse_document
from engine.parser.structural_diff import diff_documents
from engine.state import DualCitation, ImpactProposal
from mcp_servers import governance_rw
from mcp_servers.token_auth import mint_approval_token

ADMIN_DSN = os.getenv(
    "POSTGRES_ADMIN_DSN",
    "postgresql://postgres:regdiff_admin_dev_pass@localhost:5433/regdiff",
)
RW_DSN = os.getenv(
    "REGDIFF_RW_DSN",
    "postgresql://regdiff_rw:regdiff_rw_dev_pass@localhost:5433/regdiff",
)
FIXTURES_DIR = Path(__file__).resolve().parent.parent / "evals" / "fixtures"


class _HallucinateOnceLLM:
    """Test LLM that hallucinates a fake SOP citation on loop 0, then recovers."""

    def __init__(self) -> None:
        self.calls = 0
        self._clean = DeterministicMockLLM()

    def synthesize_proposal(
        self,
        *,
        clause_delta: dict[str, Any],
        domain: str,
        evidence_registry: dict[str, Any],
        critic_feedback: str,
        loop_count: int,
    ) -> LLMResponse:
        self.calls += 1
        if loop_count == 0:
            clause_id = str(clause_delta.get("clause_id", "4.2(b)"))
            bad_proposal = ImpactProposal(
                proposal_id=str(uuid.uuid4()),
                clause_id=clause_id,
                domain=domain,
                verdict="BREACH_CONFIRMED",
                summary="Draft containing fabricated SOP citation.",
                citations=[
                    DualCitation(
                        reg_clause_id=clause_id,
                        reg_verbatim_span=str(
                            (evidence_registry.get("reg_clauses") or {}).get(clause_id, "")
                        )[:80]
                        or "T+1 business days",
                        sop_id="SOP-FAKE-999",
                        sop_section_id="§9.9",
                        sop_verbatim_span="Completely fabricated internal SOP policy text.",
                    )
                ],
                sop_redline_old="old",
                sop_redline_new="new",
            )
            return LLMResponse(proposal=bad_proposal, tokens_used=300)

        return self._clean.synthesize_proposal(
            clause_delta=clause_delta,
            domain=domain,
            evidence_registry=evidence_registry,
            critic_feedback=critic_feedback,
            loop_count=loop_count,
        )


class _AlwaysHallucinateLLM:
    """Test LLM that always fabricates citations to exercise the K=3 hard cap."""

    def __init__(self) -> None:
        self.calls = 0

    def synthesize_proposal(
        self,
        *,
        clause_delta: dict[str, Any],
        domain: str,
        evidence_registry: dict[str, Any],
        critic_feedback: str,
        loop_count: int,
    ) -> LLMResponse:
        del evidence_registry, critic_feedback, loop_count
        self.calls += 1
        clause_id = str(clause_delta.get("clause_id", "4.2(b)"))
        bad = ImpactProposal(
            proposal_id=str(uuid.uuid4()),
            clause_id=clause_id,
            domain=domain,
            verdict="BREACH_CONFIRMED",
            summary="Persistent hallucination test.",
            citations=[
                DualCitation(
                    reg_clause_id=clause_id,
                    reg_verbatim_span="Nonexistent regulatory span",
                    sop_id="SOP-HALLUCINATED-404",
                    sop_section_id="§99.9",
                    sop_verbatim_span="Nonexistent internal SOP span",
                )
            ],
        )
        return LLMResponse(proposal=bad, tokens_used=250)


@pytest.fixture()
def isolated_hitl_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolate output directories and clean up Postgres HITL/checkpoint rows after test."""
    monkeypatch.setenv("REGDIFF_PR_OUTPUT_DIR", str(tmp_path / "prs"))
    monkeypatch.setenv("REGDIFF_TICKET_OUTPUT_DIR", str(tmp_path / "tickets"))
    monkeypatch.setenv("REGDIFF_RERANKER_MODE", "lightweight")

    tracked_threads: list[str] = []
    yield tracked_threads

    if tracked_threads:
        with psycopg.connect(ADMIN_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT proposal_id FROM governance_audit.hitl_proposals "
                    "WHERE thread_id = ANY(%s)",
                    (tracked_threads,),
                )
                pids = [row[0] for row in cur.fetchall()]
                if pids:
                    cur.execute(
                        "DELETE FROM governance_audit.audit_ledger WHERE proposal_id = ANY(%s)",
                        (pids,),
                    )
                    cur.execute(
                        "DELETE FROM governance_audit.used_token_nonces "
                        "WHERE proposal_id = ANY(%s)",
                        (pids,),
                    )
                    cur.execute(
                        "DELETE FROM governance_audit.hitl_proposals "
                        "WHERE proposal_id = ANY(%s)",
                        (pids,),
                    )
                for schema_name in ("governance_audit", "public"):
                    for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
                        cur.execute(
                            "SELECT to_regclass(%s)",
                            (f"{schema_name}.{table}",),
                        )
                        if cur.fetchone()[0] is not None:
                            cur.execute(
                                f"DELETE FROM {schema_name}.{table} WHERE thread_id = ANY(%s)",
                                (tracked_threads,),
                            )
            conn.commit()


class TestDiagnosticNodeIsolationAndRouter:
    """Verify diagnostic nodes never import governance_rw and router skips cosmetic edits."""

    def test_diagnostic_nodes_never_import_governance_rw(self) -> None:
        nodes_dir = Path(__file__).resolve().parent.parent / "engine" / "nodes"
        for filename in ("router.py", "mapper.py", "drafter.py", "critic.py"):
            content = (nodes_dir / filename).read_text(encoding="utf-8")
            assert "governance_rw" not in content

    async def test_router_skips_cosmetic_rewording_to_end(self) -> None:
        old_path = FIXTURES_DIR / "circular_03_cosmetic_rewording_old.md"
        new_path = FIXTURES_DIR / "circular_03_cosmetic_rewording_new.md"
        diff = diff_documents(old_path, new_path)
        assert diff.deltas

        graph = build_compliance_graph(checkpointer=MemorySaver())
        state = build_initial_state(
            assessment_id="assess-cosmetic",
            clause_delta=diff.deltas[0],
        )
        result = await graph.ainvoke(
            state,
            config={"configurable": {"thread_id": f"cosmetic-{uuid.uuid4().hex[:8]}"}},
        )
        assert result["domain"] == "editorial_noop"
        assert result["is_substantive"] is False
        assert result["draft_proposal"] is None


class TestAdversarialCriticLoop:
    """Verify hallucination rejection loopback, K=3 cap, and exemption evaluation."""

    async def test_critic_rejects_hallucinated_sop_citation_and_loops_back(
        self,
        isolated_hitl_cleanup: list[str],
    ) -> None:
        old_path = FIXTURES_DIR / "circular_01_settlement_tightening_old.md"
        new_path = FIXTURES_DIR / "circular_01_settlement_tightening_new.md"
        diff = diff_documents(old_path, new_path)
        new_tree = parse_document(new_path)
        source_clauses = {cid: node.text for cid, node in new_tree.items()}

        thread_id = f"test-loopback-{uuid.uuid4().hex[:8]}"
        isolated_hitl_cleanup.append(thread_id)
        fake_llm = _HallucinateOnceLLM()

        graph = build_compliance_graph(checkpointer=MemorySaver())
        state = build_initial_state(
            assessment_id="assess-loopback",
            clause_delta=diff.deltas[0],
            source_clauses=source_clauses,
        )
        result = await graph.ainvoke(
            state,
            config={"configurable": {"thread_id": thread_id, "llm_client": fake_llm}},
        )

        # Attempt 0 failed critic -> looped back to mapper -> attempt 1 passed
        assert fake_llm.calls == 2
        assert result["loop_count"] == 1
        assert result["critic_verdict"] == "PASS"
        assert len(result["proof_hash"]) == 64
        assert "__interrupt__" in result
        assert result["draft_proposal"]["citations"][0]["sop_id"] == "SOP-PAY-001"

    async def test_critic_respects_loop_count_3_hard_cap(
        self,
        isolated_hitl_cleanup: list[str],
    ) -> None:
        old_path = FIXTURES_DIR / "circular_01_settlement_tightening_old.md"
        new_path = FIXTURES_DIR / "circular_01_settlement_tightening_new.md"
        diff = diff_documents(old_path, new_path)
        new_tree = parse_document(new_path)
        source_clauses = {cid: node.text for cid, node in new_tree.items()}

        thread_id = f"test-cap3-{uuid.uuid4().hex[:8]}"
        isolated_hitl_cleanup.append(thread_id)
        bad_llm = _AlwaysHallucinateLLM()

        graph = build_compliance_graph(checkpointer=MemorySaver())
        state = build_initial_state(
            assessment_id="assess-cap3",
            clause_delta=diff.deltas[0],
            source_clauses=source_clauses,
        )
        result = await graph.ainvoke(
            state,
            config={"configurable": {"thread_id": thread_id, "llm_client": bad_llm}},
        )

        # Hard cap at 3 critic evaluations (loop_count == 3), no infinite loop
        assert bad_llm.calls == 3
        assert result["loop_count"] == 3
        assert result["critic_verdict"] == "ESCALATE"
        assert result["draft_proposal"]["verdict"] == "MANUAL_REVIEW"
        assert "__interrupt__" in result

    async def test_exemption_carve_out_downgrades_tier1_entity(
        self,
        isolated_hitl_cleanup: list[str],
    ) -> None:
        old_path = FIXTURES_DIR / "circular_01_settlement_tightening_old.md"
        new_path = FIXTURES_DIR / "circular_01_settlement_tightening_new.md"
        diff = diff_documents(old_path, new_path)
        new_tree = parse_document(new_path)
        source_clauses = {cid: node.text for cid, node in new_tree.items()}

        thread_id = f"test-exempt-{uuid.uuid4().hex[:8]}"
        isolated_hitl_cleanup.append(thread_id)

        graph = build_compliance_graph(checkpointer=MemorySaver())
        state = build_initial_state(
            assessment_id="assess-exempt",
            clause_delta=diff.deltas[0],
            source_clauses=source_clauses,
            entity_id="tier1_partner_bank",
        )
        result = await graph.ainvoke(
            state,
            config={"configurable": {"thread_id": thread_id}},
        )
        assert result["critic_verdict"] == "PASS"
        assert result["draft_proposal"]["verdict"] == "EXEMPT_VERIFIED"
        assert result["draft_proposal"]["exemption_checked"] is True
        assert "__interrupt__" in result


class TestDurablePostgresHITLInterruptAndResume:
    """Verify AsyncPostgresSaver pauses before governance_rw and resumes across restarts."""

    async def test_pauses_at_interrupt_before_governance_rw_and_resumes_durably(
        self,
        isolated_hitl_cleanup: list[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        rw_calls: list[str] = []
        orig_pr = governance_rw.open_redline_pr
        orig_ticket = governance_rw.create_compliance_ticket
        orig_audit = governance_rw.append_audit_entry

        def spy_pr(*args: Any, **kwargs: Any) -> dict[str, Any]:
            rw_calls.append("open_redline_pr")
            return orig_pr(*args, **kwargs)

        def spy_ticket(*args: Any, **kwargs: Any) -> dict[str, Any]:
            rw_calls.append("create_compliance_ticket")
            return orig_ticket(*args, **kwargs)

        def spy_audit(*args: Any, **kwargs: Any) -> dict[str, Any]:
            rw_calls.append("append_audit_entry")
            return orig_audit(*args, **kwargs)

        monkeypatch.setattr(governance_rw, "open_redline_pr", spy_pr)
        monkeypatch.setattr(governance_rw, "create_compliance_ticket", spy_ticket)
        monkeypatch.setattr(governance_rw, "append_audit_entry", spy_audit)

        old_path = FIXTURES_DIR / "circular_01_settlement_tightening_old.md"
        new_path = FIXTURES_DIR / "circular_01_settlement_tightening_new.md"
        diff = diff_documents(old_path, new_path)
        new_tree = parse_document(new_path)
        source_clauses = {cid: node.text for cid, node in new_tree.items()}

        thread_id = f"test-pg-hitl-{uuid.uuid4().hex[:8]}"
        isolated_hitl_cleanup.append(thread_id)

        # Phase A: Run until interrupt() under first AsyncPostgresSaver instance
        async with async_postgres_checkpointer(RW_DSN) as saver_1:
            graph_1 = build_compliance_graph(checkpointer=saver_1)
            initial = build_initial_state(
                assessment_id="assess-pg-hitl",
                clause_delta=diff.deltas[0],
                source_clauses=source_clauses,
            )
            paused = await graph_1.ainvoke(
                initial,
                config={"configurable": {"thread_id": thread_id}},
            )

        assert "__interrupt__" in paused
        assert rw_calls == []  # Zero governance_rw writes occurred prior to approval!
        interrupt_payload = paused["__interrupt__"][0].value
        proposal_id = interrupt_payload["proposal_id"]
        proof_hash = interrupt_payload["proof_hash"]

        # Verify proposal was durably persisted as PENDING in Postgres
        with psycopg.connect(RW_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT hitl_status, proof_hash FROM governance_audit.hitl_proposals "
                    "WHERE proposal_id = %s::uuid",
                    (proposal_id,),
                )
                row = cur.fetchone()
                assert row == ("PENDING", proof_hash)

        # Phase B: Mint single-use HMAC tokens & resume using a fresh checkpointer (restart)
        tokens = {
            "open_redline_pr": mint_approval_token(
                thread_id=thread_id, proposal_id=proposal_id, proof_hash=proof_hash
            ),
            "create_compliance_ticket": mint_approval_token(
                thread_id=thread_id, proposal_id=proposal_id, proof_hash=proof_hash
            ),
            "append_audit_entry": mint_approval_token(
                thread_id=thread_id, proposal_id=proposal_id, proof_hash=proof_hash
            ),
        }

        async with async_postgres_checkpointer(RW_DSN) as saver_2:
            graph_2 = build_compliance_graph(checkpointer=saver_2)
            resumed = await graph_2.ainvoke(
                Command(
                    resume={
                        "decision": "APPROVE",
                        "reviewer_id": "officer-bob",
                        "reviewer_notes": "Approved T+1 settlement update.",
                        "approval_tokens": tokens,
                    }
                ),
                config={"configurable": {"thread_id": thread_id}},
            )

        assert rw_calls == [
            "open_redline_pr",
            "create_compliance_ticket",
            "append_audit_entry",
        ]
        assert resumed["execution_result"]["status"] == "EXECUTED"
        assert Path(resumed["execution_result"]["pr"]["artifact_path"]).exists()
        assert Path(resumed["execution_result"]["ticket"]["artifact_path"]).exists()

        with psycopg.connect(RW_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT hitl_status, reviewer_id FROM governance_audit.hitl_proposals "
                    "WHERE proposal_id = %s::uuid",
                    (proposal_id,),
                )
                assert cur.fetchone() == ("EXECUTED", "officer-bob")
