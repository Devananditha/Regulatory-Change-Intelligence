"""Phase 1 database role isolation, audit ledger, and Pydantic contract tests."""

from __future__ import annotations

import hashlib
import json
import os
import uuid

import psycopg
import pytest
from pydantic import ValidationError

from engine.state import (
    ClauseDelta,
    ComplianceState,
    ConfigPatch,
    DualCitation,
    EvidenceRegistry,
    HITLDecisionRequest,
    ImpactProposal,
)

ADMIN_DSN = os.getenv(
    "POSTGRES_ADMIN_DSN",
    "postgresql://postgres:regdiff_admin_dev_pass@localhost:5433/regdiff",
)
RO_DSN = os.getenv(
    "REGDIFF_RO_DSN",
    "postgresql://regdiff_ro:regdiff_ro_dev_pass@localhost:5433/regdiff",
)
RW_DSN = os.getenv(
    "REGDIFF_RW_DSN",
    "postgresql://regdiff_rw:regdiff_rw_dev_pass@localhost:5433/regdiff",
)


class TestDatabaseRoleIsolation:
    """Verify PostgreSQL least-privilege roles and tamper-evident audit ledger."""

    def test_regdiff_ro_reads_seeded_policy_rules(self) -> None:
        with psycopg.connect(RO_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM compliance_app.policy_rules")
                total = cur.fetchone()[0]
                assert total == 30

                # Verify search_path also resolves unqualified policy_rules
                cur.execute(
                    "SELECT rule_key, current_value, value_unit, comparison_op "
                    "FROM policy_rules WHERE rule_key = %s",
                    ("merchant_settlement_window_t_plus",),
                )
                row = cur.fetchone()
                assert row == ("merchant_settlement_window_t_plus", "T+2", "business_days", "<=")

    def test_regdiff_ro_rejects_update_delete_insert(self) -> None:
        with psycopg.connect(RO_DSN) as conn:
            with conn.cursor() as cur:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    cur.execute(
                        "UPDATE compliance_app.policy_rules "
                        "SET current_value = %s WHERE rule_key = %s",
                        ("T+1", "merchant_settlement_window_t_plus"),
                    )
                conn.rollback()

                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    cur.execute(
                        "DELETE FROM compliance_app.policy_rules WHERE rule_key = %s",
                        ("merchant_settlement_window_t_plus",),
                    )
                conn.rollback()

                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    cur.execute(
                        "INSERT INTO compliance_app.policy_rules "
                        "(rule_id, domain, rule_key, current_value, value_unit, "
                        "comparison_op, owning_service, linked_sop_id) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                        (
                            "RULE-INJ-999",
                            "payments",
                            "injected_rule",
                            "0",
                            "hours",
                            "<=",
                            "x",
                            "SOP-PAY-001",
                        ),
                    )
                conn.rollback()

    def test_regdiff_ro_cannot_access_governance_audit(self) -> None:
        with psycopg.connect(RO_DSN) as conn:
            with conn.cursor() as cur:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    cur.execute("SELECT COUNT(*) FROM governance_audit.audit_ledger")
                conn.rollback()

                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    cur.execute("SELECT COUNT(*) FROM governance_audit.hitl_proposals")
                conn.rollback()

    def test_audit_ledger_hash_chaining_and_append_only(self) -> None:
        test_actor = f"test-officer-{uuid.uuid4().hex[:8]}"
        inserted_seq_ids: list[int] = []
        try:
            with psycopg.connect(RW_DSN) as conn:
                with conn.cursor() as cur:
                    cur.execute("LOCK TABLE governance_audit.audit_ledger IN EXCLUSIVE MODE")
                    cur.execute(
                        "SELECT entry_hash FROM governance_audit.audit_ledger "
                        "ORDER BY seq_id DESC LIMIT 1"
                    )
                    last_row = cur.fetchone()
                    prev_hash = last_row[0] if last_row else ("0" * 64)

                    payload_1 = {"event": "phase1_contract_check", "step": 1}
                    canonical_1 = json.dumps(payload_1, sort_keys=True, separators=(",", ":"))
                    hash_1 = hashlib.sha256(
                        f"{prev_hash}|{canonical_1}".encode()
                    ).hexdigest()

                    cur.execute(
                        "INSERT INTO governance_audit.audit_ledger "
                        "(actor_id, action_type, payload_json, prev_hash, entry_hash) "
                        "VALUES (%s, %s, %s::jsonb, %s, %s) RETURNING seq_id",
                        (test_actor, "TEST_INIT", canonical_1, prev_hash, hash_1),
                    )
                    seq_1 = cur.fetchone()[0]
                    inserted_seq_ids.append(seq_1)

                    payload_2 = {"event": "phase1_contract_check", "step": 2}
                    canonical_2 = json.dumps(payload_2, sort_keys=True, separators=(",", ":"))
                    hash_2 = hashlib.sha256(f"{hash_1}|{canonical_2}".encode()).hexdigest()

                    cur.execute(
                        "INSERT INTO governance_audit.audit_ledger "
                        "(actor_id, action_type, payload_json, prev_hash, entry_hash) "
                        "VALUES (%s, %s, %s::jsonb, %s, %s) RETURNING seq_id",
                        (test_actor, "TEST_CHAIN", canonical_2, hash_1, hash_2),
                    )
                    seq_2 = cur.fetchone()[0]
                    inserted_seq_ids.append(seq_2)
                conn.commit()

                # Verify audit_log view exposes chained entries identically
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT seq_id, prev_hash, entry_hash FROM governance_audit.audit_log "
                        "WHERE seq_id = ANY(%s) ORDER BY seq_id ASC",
                        (inserted_seq_ids,),
                    )
                    rows = cur.fetchall()
                    assert len(rows) == 2
                    assert rows[0] == (seq_1, prev_hash, hash_1)
                    assert rows[1] == (seq_2, hash_1, hash_2)

                    # Verify regdiff_rw is append-only on audit_ledger (no UPDATE/DELETE)
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        cur.execute(
                            "UPDATE governance_audit.audit_ledger "
                            "SET actor_id = %s WHERE seq_id = %s",
                            ("tampered", seq_1),
                        )
                    conn.rollback()

                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        cur.execute(
                            "DELETE FROM governance_audit.audit_ledger WHERE seq_id = %s",
                            (seq_1,),
                        )
                    conn.rollback()
        finally:
            if inserted_seq_ids:
                with psycopg.connect(ADMIN_DSN) as admin_conn:
                    with admin_conn.cursor() as cur:
                        cur.execute(
                            "DELETE FROM governance_audit.audit_ledger WHERE seq_id = ANY(%s)",
                            (inserted_seq_ids,),
                        )
                    admin_conn.commit()


class TestPydanticContractsAndState:
    """Verify strict extra='forbid' validation on all Pydantic v2 models and ComplianceState."""

    def test_valid_contracts_instantiate(self) -> None:
        citation = DualCitation(
            reg_clause_id="4.2(b)",
            reg_verbatim_span="Settlement shall be completed within T+1 business days.",
            sop_id="SOP-PAY-001",
            sop_section_id="3.1",
            sop_verbatim_span="Merchants are settled on a T+2 business day schedule.",
        )
        patch = ConfigPatch(
            rule_key="merchant_settlement_window_t_plus",
            current_value="T+2",
            proposed_value="T+1",
            value_unit="business_days",
            breach_direction="TIGHTENED",
        )
        proposal = ImpactProposal(
            proposal_id=str(uuid.uuid4()),
            clause_id="4.2(b)",
            domain="payments",
            verdict="BREACH_CONFIRMED",
            summary="Settlement window tightened from T+2 to T+1 business days.",
            citations=[citation],
            sop_redline_old="settled on a T+2 business day schedule",
            sop_redline_new="settled on a T+1 business day schedule",
            config_patch=patch,
            exemption_checked=True,
            exemption_note="No exemption applies for TIER_2 payment aggregators.",
        )
        decision = HITLDecisionRequest(
            decision="APPROVE",
            reviewer_notes="Verified against RBI circular.",
        )
        delta = ClauseDelta(
            clause_id="4.2(b)",
            change_type="MODIFIED",
            old_text="T+2 business days",
            new_text="T+1 business days",
            old_thresholds=["T+2 business days"],
            new_thresholds=["T+1 business days"],
            cross_references=["Clause 11.4"],
        )
        registry = EvidenceRegistry(
            reg_clauses={"4.2(b)": "Settlement shall be completed within T+1 business days."}
        )
        assert proposal.config_patch is not None
        assert proposal.config_patch.breach_direction == "TIGHTENED"
        assert decision.decision == "APPROVE"
        assert delta.change_type == "MODIFIED"
        assert "4.2(b)" in registry.reg_clauses

    @pytest.mark.parametrize(
        ("model_cls", "valid_payload"),
        [
            (
                DualCitation,
                {
                    "reg_clause_id": "4.2(b)",
                    "reg_verbatim_span": "T+1 settlement",
                    "sop_id": "SOP-PAY-001",
                    "sop_section_id": "3.1",
                    "sop_verbatim_span": "T+2 settlement",
                },
            ),
            (
                ConfigPatch,
                {
                    "rule_key": "merchant_settlement_window_t_plus",
                    "current_value": "T+2",
                    "proposed_value": "T+1",
                    "value_unit": "business_days",
                    "breach_direction": "TIGHTENED",
                },
            ),
            (
                ImpactProposal,
                {
                    "proposal_id": "prop-001",
                    "clause_id": "4.2(b)",
                    "domain": "payments",
                    "verdict": "BREACH_CONFIRMED",
                    "summary": "Tightened settlement SLA.",
                },
            ),
            (
                HITLDecisionRequest,
                {
                    "decision": "APPROVE",
                    "reviewer_notes": "Looks accurate.",
                },
            ),
            (
                ClauseDelta,
                {
                    "clause_id": "4.2(b)",
                    "change_type": "MODIFIED",
                },
            ),
            (
                EvidenceRegistry,
                {},
            ),
        ],
    )
    def test_models_reject_unknown_fields(self, model_cls, valid_payload: dict) -> None:
        with pytest.raises(ValidationError) as exc_info:
            model_cls(**valid_payload, unexpected_extra_field="rejected")
        assert "extra_forbidden" in str(exc_info.value)

    def test_literal_validation_rejects_invalid_enum_values(self) -> None:
        with pytest.raises(ValidationError):
            HITLDecisionRequest(decision="AUTO_APPROVE")  # type: ignore[arg-type]

        with pytest.raises(ValidationError):
            ConfigPatch(
                rule_key="k",
                current_value="1",
                proposed_value="2",
                value_unit="days",
                breach_direction="INVALID_DIR",  # type: ignore[arg-type]
            )

    def test_compliance_state_typed_dict_has_required_keys(self) -> None:
        expected_keys = {
            "assessment_id",
            "clause_delta",
            "domain",
            "is_substantive",
            "evidence_registry",
            "draft_proposal",
            "critic_verdict",
            "critic_feedback",
            "proof_hash",
            "loop_count",
            "tokens_used",
            "hitl_decision",
            "execution_result",
        }
        assert set(ComplianceState.__annotations__.keys()) == expected_keys
