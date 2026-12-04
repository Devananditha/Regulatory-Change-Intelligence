"""Phase 3 tests for MCP server isolation, HMAC-SHA256 write gating, and Decimal verifier."""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from pathlib import Path

import psycopg
import pytest

from engine.state import ImpactProposal
from mcp_servers import compliance_ro, governance_rw
from mcp_servers.token_auth import ApprovalTokenError, mint_approval_token

ADMIN_DSN = os.getenv(
    "POSTGRES_ADMIN_DSN",
    "postgresql://postgres:regdiff_admin_dev_pass@localhost:5433/regdiff",
)
RW_DSN = os.getenv(
    "REGDIFF_RW_DSN",
    "postgresql://regdiff_rw:regdiff_rw_dev_pass@localhost:5433/regdiff",
)
FIXTURES_DIR = Path(__file__).resolve().parent.parent / "evals" / "fixtures"


@pytest.fixture()
def hitl_proposal_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Create a temporary HITL proposal row and isolated artifact dirs; clean up after test."""
    monkeypatch.setenv("REGDIFF_PR_OUTPUT_DIR", str(tmp_path / "prs"))
    monkeypatch.setenv("REGDIFF_TICKET_OUTPUT_DIR", str(tmp_path / "tickets"))

    proposal_id = str(uuid.uuid4())
    thread_id = f"assess-sec::{proposal_id[:8]}"
    proposal = ImpactProposal(
        proposal_id=proposal_id,
        clause_id="4.2(b)",
        domain="payments",
        verdict="BREACH_CONFIRMED",
        summary="Settlement window tightened from T+2 to T+1 business days.",
    )
    canonical = json.dumps(proposal.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    proof_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    with psycopg.connect(RW_DSN) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO governance_audit.hitl_proposals
                    (proposal_id, thread_id, assessment_id, clause_id, domain,
                     impact_verdict, proposal_json, proof_hash, hitl_status)
                VALUES (%s::uuid, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                """,
                (
                    proposal_id,
                    thread_id,
                    "assess-sec",
                    "4.2(b)",
                    "payments",
                    "BREACH_CONFIRMED",
                    canonical,
                    proof_hash,
                    "APPROVED",
                ),
            )
        conn.commit()

    try:
        yield {
            "proposal_id": proposal_id,
            "thread_id": thread_id,
            "proof_hash": proof_hash,
        }
    finally:
        with psycopg.connect(ADMIN_DSN) as admin_conn:
            with admin_conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM governance_audit.audit_ledger WHERE proposal_id = %s::uuid",
                    (proposal_id,),
                )
                cur.execute(
                    "DELETE FROM governance_audit.used_token_nonces WHERE proposal_id = %s::uuid",
                    (proposal_id,),
                )
                cur.execute(
                    "DELETE FROM governance_audit.hitl_proposals WHERE proposal_id = %s::uuid",
                    (proposal_id,),
                )
            admin_conn.commit()


class TestMCPIsolationAndReadOnlyTools:
    """Verify strict RO/RW tool split and deterministic read-only MCP tools."""

    async def test_mcp_tool_isolation(self) -> None:
        ro_tools = {t.name for t in await compliance_ro.mcp.list_tools()}
        rw_tools = {t.name for t in await governance_rw.mcp.list_tools()}

        assert {
            "get_clause_diff",
            "search_internal_controls",
            "query_rule_configs",
            "verify_numeric_deltas",
        }.issubset(ro_tools)
        assert ro_tools.isdisjoint(rw_tools)
        assert rw_tools == {
            "open_redline_pr",
            "create_compliance_ticket",
            "append_audit_entry",
        }

    def test_verify_numeric_deltas_settlement_and_units(self) -> None:
        tightened = compliance_ro.verify_numeric_deltas("T+2", "T+1", "T+2", "<=")
        assert tightened["status"] == "BREACH_TIGHTENED"
        assert tightened["breach_direction"] == "TIGHTENED"
        assert tightened["is_breach"] is True
        assert tightened["reg_old_canonical"] == "48 hours"
        assert tightened["reg_new_canonical"] == "24 hours"

        relaxed = compliance_ro.verify_numeric_deltas("T+1", "T+2", "T+1", "<=")
        assert relaxed["status"] == "RELAXED_NO_BREACH"
        assert relaxed["breach_direction"] == "RELAXED"
        assert relaxed["is_breach"] is False

        breach_hours = compliance_ro.verify_numeric_deltas("72 hours", "6 hours", "24", "<=")
        assert breach_hours["status"] == "BREACH_TIGHTENED"
        assert breach_hours["is_breach"] is True

        crar_tightened = compliance_ro.verify_numeric_deltas("12%", "15%", "12%", ">=")
        assert crar_tightened["status"] == "BREACH_TIGHTENED"
        assert crar_tightened["is_breach"] is True

        crar_relaxed = compliance_ro.verify_numeric_deltas("15%", "12%", "15%", ">=")
        assert crar_relaxed["status"] == "RELAXED_NO_BREACH"
        assert crar_relaxed["is_breach"] is False

        with pytest.raises(ValueError, match="Unit mismatch"):
            compliance_ro.verify_numeric_deltas("72 hours", "6 hours", "15%", "<=")

    def test_query_rule_configs_parameterized_and_sql_injection_safe(self) -> None:
        payment_rules = compliance_ro.query_rule_configs("payments")
        assert len(payment_rules) == 8
        keys = {r["rule_key"] for r in payment_rules}
        assert "merchant_settlement_window_t_plus" in keys

        filtered = compliance_ro.query_rule_configs(
            "payments", rule_keys=["merchant_settlement_window_t_plus"]
        )
        assert len(filtered) == 1
        assert filtered[0]["current_value"] == "T+2"

        injected = compliance_ro.query_rule_configs("payments' OR '1'='1")
        assert injected == []

    async def test_get_clause_diff_via_mcp_server(self) -> None:
        old_text = (FIXTURES_DIR / "circular_01_settlement_tightening_old.md").read_text(
            encoding="utf-8"
        )
        new_text = (FIXTURES_DIR / "circular_01_settlement_tightening_new.md").read_text(
            encoding="utf-8"
        )
        diff_dict = compliance_ro.get_clause_diff(old_text, new_text)
        assert len(diff_dict["deltas"]) == 1
        assert diff_dict["deltas"][0]["clause_id"] == "4.2(b)"

        # Also invoke through official MCPServer.call_tool dispatcher
        mcp_res = await compliance_ro.mcp.call_tool(
            "verify_numeric_deltas",
            {
                "reg_old": "T+2",
                "reg_new": "T+1",
                "internal_val": "T+2",
                "operator": "<=",
            },
        )
        assert not mcp_res.is_error
        assert mcp_res.structured_content is not None
        assert mcp_res.structured_content["status"] == "BREACH_TIGHTENED"


class TestGovernanceRWHMACSecurity:
    """Verify governance_rw rejects missing, tampered, expired, unbound, and replayed tokens."""

    def test_rejects_missing_and_malformed_tokens(self, hitl_proposal_fixture: dict) -> None:
        pid = hitl_proposal_fixture["proposal_id"]
        phash = hitl_proposal_fixture["proof_hash"]

        for bad_token in ("", "unsigned-token", "onlyonepart.", ".onlysig", "a.b.c"):
            with pytest.raises(ApprovalTokenError):
                governance_rw.open_redline_pr(
                    bad_token, pid, phash, "SOP-PAY-001.md", "T+2", "T+1"
                )
            with pytest.raises(ApprovalTokenError):
                governance_rw.create_compliance_ticket(
                    bad_token, pid, phash, "Payments Ops", "Update SLA"
                )
            with pytest.raises(ApprovalTokenError):
                governance_rw.append_audit_entry(
                    bad_token, "officer-1", "APPROVE", pid, phash, {"decision": "APPROVE"}
                )

    def test_rejects_tampered_signature_and_tampered_payload(
        self, hitl_proposal_fixture: dict
    ) -> None:
        pid = hitl_proposal_fixture["proposal_id"]
        tid = hitl_proposal_fixture["thread_id"]
        phash = hitl_proposal_fixture["proof_hash"]

        valid = mint_approval_token(thread_id=tid, proposal_id=pid, proof_hash=phash)
        payload_b64, sig_b64 = valid.split(".")

        # Tamper signature
        flipped_sig = ("A" if sig_b64[0] != "A" else "B") + sig_b64[1:]
        with pytest.raises(ApprovalTokenError, match="HMAC signature"):
            governance_rw.open_redline_pr(
                f"{payload_b64}.{flipped_sig}", pid, phash, "SOP-PAY-001.md", "T+2", "T+1"
            )

        # Tamper payload
        flipped_payload = ("A" if payload_b64[0] != "A" else "B") + payload_b64[1:]
        with pytest.raises(ApprovalTokenError, match="HMAC signature"):
            governance_rw.create_compliance_ticket(
                f"{flipped_payload}.{sig_b64}", pid, phash, "Payments Ops", "Update SLA"
            )

    def test_rejects_expired_and_mismatched_binding_tokens(
        self, hitl_proposal_fixture: dict
    ) -> None:
        pid = hitl_proposal_fixture["proposal_id"]
        tid = hitl_proposal_fixture["thread_id"]
        phash = hitl_proposal_fixture["proof_hash"]

        expired = mint_approval_token(
            thread_id=tid,
            proposal_id=pid,
            proof_hash=phash,
            ttl_seconds=60,
            issued_at=int(time.time()) - 120,
        )
        with pytest.raises(ApprovalTokenError, match="expired"):
            governance_rw.append_audit_entry(
                expired, "officer-1", "APPROVE", pid, phash, {"decision": "APPROVE"}
            )

        bound_token = mint_approval_token(thread_id=tid, proposal_id=pid, proof_hash=phash)
        with pytest.raises(ApprovalTokenError, match="proposal_id mismatch"):
            governance_rw.open_redline_pr(
                bound_token,
                str(uuid.uuid4()),
                phash,
                "SOP-PAY-001.md",
                "T+2",
                "T+1",
            )
        with pytest.raises(ApprovalTokenError, match="proof_hash mismatch"):
            governance_rw.create_compliance_ticket(
                bound_token,
                pid,
                "f" * 64,
                "Payments Ops",
                "Update SLA",
            )

    def test_valid_tokens_execute_once_and_reject_replay(
        self, hitl_proposal_fixture: dict
    ) -> None:
        pid = hitl_proposal_fixture["proposal_id"]
        tid = hitl_proposal_fixture["thread_id"]
        phash = hitl_proposal_fixture["proof_hash"]

        pr_token = mint_approval_token(thread_id=tid, proposal_id=pid, proof_hash=phash)
        pr_res = governance_rw.open_redline_pr(
            pr_token,
            pid,
            phash,
            "sops/payments/SOP-PAY-001.md",
            "settled on a T+2 business days schedule",
            "settled on a T+1 business days schedule",
        )
        assert pr_res["status"] == "PR_OPENED"
        assert Path(pr_res["artifact_path"]).exists()

        # Replay of pr_token must fail across all tools
        with pytest.raises(ApprovalTokenError, match="replay"):
            governance_rw.open_redline_pr(
                pr_token,
                pid,
                phash,
                "sops/payments/SOP-PAY-001.md",
                "T+2",
                "T+1",
            )
        with pytest.raises(ApprovalTokenError, match="replay"):
            governance_rw.create_compliance_ticket(
                pr_token, pid, phash, "Payments Ops", "Replay attempt"
            )

        ticket_token = mint_approval_token(thread_id=tid, proposal_id=pid, proof_hash=phash)
        ticket_res = governance_rw.create_compliance_ticket(
            ticket_token,
            pid,
            phash,
            "Payments Ops",
            "Update merchant_settlement_window_t_plus to T+1",
        )
        assert ticket_res["status"] == "TICKET_CREATED"
        assert Path(ticket_res["artifact_path"]).exists()

        audit_token = mint_approval_token(thread_id=tid, proposal_id=pid, proof_hash=phash)
        audit_res = governance_rw.append_audit_entry(
            audit_token,
            "officer-alice",
            "HITL_EXECUTED",
            pid,
            phash,
            {"pr_id": pr_res["pr_id"], "ticket_id": ticket_res["ticket_id"]},
        )
        assert audit_res["status"] == "AUDIT_APPENDED"
        assert len(audit_res["entry_hash"]) == 64

        # Replay of audit_token must also fail
        with pytest.raises(ApprovalTokenError, match="replay"):
            governance_rw.append_audit_entry(
                audit_token,
                "officer-alice",
                "HITL_EXECUTED",
                pid,
                phash,
                {"replay": True},
            )
