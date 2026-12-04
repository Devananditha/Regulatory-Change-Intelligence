"""Phase 5 tests for FastAPI RBAC auth, HITL review API, crash-safe resume, and UI."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest

from apps.api.auth import DEFAULT_DEV_ANALYST_KEY, DEFAULT_DEV_OFFICER_KEY
from apps.api.main import create_app

ADMIN_DSN = os.getenv(
    "POSTGRES_ADMIN_DSN",
    "postgresql://postgres:regdiff_admin_dev_pass@localhost:5433/regdiff",
)
FIXTURES_DIR = Path(__file__).resolve().parent.parent / "evals" / "fixtures"


@pytest.fixture()
def api_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolate output dirs and clean up DB rows created by API tests."""
    monkeypatch.setenv("REGDIFF_PR_OUTPUT_DIR", str(tmp_path / "prs"))
    monkeypatch.setenv("REGDIFF_TICKET_OUTPUT_DIR", str(tmp_path / "tickets"))
    monkeypatch.setenv("REGDIFF_RERANKER_MODE", "lightweight")
    monkeypatch.setenv("REGDIFF_LLM_MODE", "mock")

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


class TestFastAPIHealthUIAndRBAC:
    """Verify public health/UI endpoints and strict 401/403 RBAC enforcement."""

    async def test_health_and_editorial_ui_served(self) -> None:
        app = create_app()
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                health_resp = await client.get("/health")
                assert health_resp.status_code == 200
                body = health_resp.json()
                assert body["status"] == "ok"
                assert body["postgres_rw"] is True
                assert body["postgres_ro"] is True
                assert body["qdrant"] is True
                assert body["mcp_compliance_ro_tools"] >= 4
                assert body["mcp_governance_rw_tools"] == 3

                ui_resp = await client.get("/")
                assert ui_resp.status_code == 200
                assert "RegDiff" in ui_resp.text
                assert "Regulatory Change Intelligence" in ui_resp.text
                assert "Compliance Review Workspace" in ui_resp.text
                assert "Decision History" in ui_resp.text

                css_resp = await client.get("/ui/styles.css")
                assert css_resp.status_code == 200
                js_resp = await client.get("/ui/app.js")
                assert js_resp.status_code == 200

                # Verify both legacy /fixtures/sample and new 4-scenario /fixtures/samples
                single_sample = await client.get(
                    "/api/v1/fixtures/sample",
                    headers={"X-API-Key": DEFAULT_DEV_ANALYST_KEY},
                )
                assert single_sample.status_code == 200
                assert "old_text" in single_sample.json()

                multi_samples = await client.get(
                    "/api/v1/fixtures/samples",
                    headers={"X-API-Key": DEFAULT_DEV_ANALYST_KEY},
                )
                assert multi_samples.status_code == 200
                scenarios = multi_samples.json()["scenarios"]
                assert len(scenarios) == 4
                assert [s["id"] for s in scenarios] == [
                    "settlement_tightening",
                    "tier1_exemption",
                    "threshold_relaxation",
                    "cosmetic_and_injection",
                ]

                # Cosmetic + prompt-injection sample must safely filter all edits with 0 breaches
                inj_scen = scenarios[3]
                inj_resp = await client.post(
                    "/api/v1/diffs/analyze",
                    headers={"X-API-Key": DEFAULT_DEV_ANALYST_KEY},
                    json={
                        "old_text": inj_scen["old_text"],
                        "new_text": inj_scen["new_text"],
                        "entity_id": inj_scen["entity_id"],
                        "assessment_id": f"ui-inj-{uuid.uuid4().hex[:6]}",
                    },
                )
                assert inj_resp.status_code == 200
                inj_data = inj_resp.json()
                assert inj_data["paused_proposals"] == []
                assert len(inj_data["skipped_clauses"]) >= 1

    async def test_missing_or_invalid_api_key_returns_401_and_analyst_decision_returns_403(
        self,
    ) -> None:
        app = create_app()
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                # Missing key -> 401 across protected endpoints
                for method, path in (
                    ("GET", "/api/v1/reviews/pending"),
                    ("GET", "/api/v1/audit/chain"),
                    ("GET", "/api/v1/metrics/summary"),
                    ("GET", "/api/v1/fixtures/samples"),
                    ("POST", "/api/v1/diffs/analyze"),
                    ("POST", "/api/v1/reviews/some-thread/decision"),
                ):
                    resp = await client.request(method, path, json={})
                    assert resp.status_code == 401

                # Invalid key -> 401
                bad_resp = await client.get(
                    "/api/v1/reviews/pending",
                    headers={"X-API-Key": "completely-wrong-key"},
                )
                assert bad_resp.status_code == 401

                # ANALYST attempting COMPLIANCE_OFFICER decision -> 403 Forbidden
                forbidden = await client.post(
                    "/api/v1/reviews/some-thread/decision",
                    headers={"X-API-Key": DEFAULT_DEV_ANALYST_KEY},
                    json={"decision": "approve", "reviewer_notes": "Trying to self-approve"},
                )
                assert forbidden.status_code == 403

                # Extra unknown fields rejected by Pydantic extra="forbid" -> 422
                extra_bad = await client.post(
                    "/api/v1/reviews/some-thread/decision",
                    headers={"X-API-Key": DEFAULT_DEV_OFFICER_KEY},
                    json={"decision": "approve", "unexpected_field": "boom"},
                )
                assert extra_bad.status_code == 422


class TestCrashSafeHITLResumeAndAuditChain:
    """Verify durable interrupt pause, cross-restart resume, and SHA-256 audit verification."""

    async def test_crash_safe_resume_approve_and_audit_chain_verification(
        self,
        api_cleanup: list[str],
    ) -> None:
        old_text = (FIXTURES_DIR / "circular_01_settlement_tightening_old.md").read_text(
            encoding="utf-8"
        )
        new_text = (FIXTURES_DIR / "circular_01_settlement_tightening_new.md").read_text(
            encoding="utf-8"
        )
        assessment_id = f"api-crash-{uuid.uuid4().hex[:8]}"

        # Worker instance 1: ANALYST submits diff and graph pauses at interrupt()
        app_1 = create_app()
        async with app_1.router.lifespan_context(app_1):
            transport_1 = httpx.ASGITransport(app=app_1)
            async with httpx.AsyncClient(
                transport=transport_1, base_url="http://testserver"
            ) as client_1:
                analyze_resp = await client_1.post(
                    "/api/v1/diffs/analyze",
                    headers={"X-API-Key": DEFAULT_DEV_ANALYST_KEY},
                    json={
                        "old_text": old_text,
                        "new_text": new_text,
                        "assessment_id": assessment_id,
                    },
                )
                assert analyze_resp.status_code == 200
                analyze_data = analyze_resp.json()
                assert analyze_data["assessment_id"] == assessment_id
                assert analyze_data["boilerplate_stripped_ratio"] > 0.80
                assert len(analyze_data["paused_proposals"]) == 1

                thread_id = analyze_data["thread_id"]
                assert thread_id is not None
                api_cleanup.append(thread_id)
                proposal_id = analyze_data["paused_proposals"][0]["proposal_id"]

                pending_resp = await client_1.get(
                    "/api/v1/reviews/pending",
                    headers={"X-API-Key": DEFAULT_DEV_ANALYST_KEY},
                )
                assert pending_resp.status_code == 200
                pending_threads = {r["thread_id"] for r in pending_resp.json()["reviews"]}
                assert thread_id in pending_threads

        # app_1 lifespan is now closed (simulating worker crash/restart).
        # Worker instance 2: fresh FastAPI app & AsyncPostgresSaver loaded from PostgreSQL.
        app_2 = create_app()
        async with app_2.router.lifespan_context(app_2):
            transport_2 = httpx.ASGITransport(app=app_2)
            async with httpx.AsyncClient(
                transport=transport_2, base_url="http://testserver"
            ) as client_2:
                # ANALYST cannot approve after restart
                analyst_try = await client_2.post(
                    f"/api/v1/reviews/{thread_id}/decision",
                    headers={"X-API-Key": DEFAULT_DEV_ANALYST_KEY},
                    json={"decision": "approve", "reviewer_notes": "Unauthorized"},
                )
                assert analyst_try.status_code == 403

                # COMPLIANCE_OFFICER approves and resumes durable checkpoint
                approve_resp = await client_2.post(
                    f"/api/v1/reviews/{thread_id}/decision",
                    headers={"X-API-Key": DEFAULT_DEV_OFFICER_KEY},
                    json={
                        "decision": "approve",
                        "reviewer_notes": "Approved T+1 settlement remediation post-restart.",
                    },
                )
                assert approve_resp.status_code == 200
                decision_data = approve_resp.json()
                assert decision_data["status"] == "EXECUTED"
                assert decision_data["proposal_id"] == proposal_id
                exec_res = decision_data["execution_result"]
                assert Path(exec_res["pr"]["artifact_path"]).exists()
                assert Path(exec_res["ticket"]["artifact_path"]).exists()

                # Verify audit chain integrity via GET /api/v1/audit/chain
                chain_resp = await client_2.get(
                    "/api/v1/audit/chain",
                    headers={"X-API-Key": DEFAULT_DEV_OFFICER_KEY},
                )
                assert chain_resp.status_code == 200
                chain_data = chain_resp.json()
                assert chain_data["valid"] is True
                assert chain_data["tampered_seq_id"] is None
                assert chain_data["rows_checked"] >= 1
                recorded_pids = {e["proposal_id"] for e in chain_data["entries"]}
                assert proposal_id in recorded_pids

    async def test_officer_reject_decision_updates_status_and_audits(
        self,
        api_cleanup: list[str],
    ) -> None:
        old_text = (FIXTURES_DIR / "circular_01_settlement_tightening_old.md").read_text(
            encoding="utf-8"
        )
        new_text = (FIXTURES_DIR / "circular_01_settlement_tightening_new.md").read_text(
            encoding="utf-8"
        )
        assessment_id = f"api-reject-{uuid.uuid4().hex[:8]}"

        app = create_app()
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                analyze_resp = await client.post(
                    "/api/v1/diffs/analyze",
                    headers={"X-API-Key": DEFAULT_DEV_ANALYST_KEY},
                    json={
                        "old_text": old_text,
                        "new_text": new_text,
                        "assessment_id": assessment_id,
                    },
                )
                assert analyze_resp.status_code == 200
                thread_id = analyze_resp.json()["thread_id"]
                assert thread_id is not None
                api_cleanup.append(thread_id)

                reject_resp = await client.post(
                    f"/api/v1/reviews/{thread_id}/decision",
                    headers={"X-API-Key": DEFAULT_DEV_OFFICER_KEY},
                    json={
                        "decision": "reject",
                        "reviewer_notes": "Deferring until Q4 nodal cutover.",
                    },
                )
                assert reject_resp.status_code == 200
                assert reject_resp.json()["status"] == "REJECTED"

                chain_resp = await client.get(
                    "/api/v1/audit/chain",
                    headers={"X-API-Key": DEFAULT_DEV_OFFICER_KEY},
                )
                assert chain_resp.status_code == 200
                assert chain_resp.json()["valid"] is True

    async def test_metrics_summary_percent_rank_window_telemetry(
        self,
        api_cleanup: list[str],
    ) -> None:
        old_text = (FIXTURES_DIR / "circular_01_settlement_tightening_old.md").read_text(
            encoding="utf-8"
        )
        new_text = (FIXTURES_DIR / "circular_01_settlement_tightening_new.md").read_text(
            encoding="utf-8"
        )

        app = create_app()
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                # Create and approve 1 payments proposal, then create and reject 1 payments proposal
                for idx, decision in enumerate(("approve", "reject")):
                    aid = f"api-metrics-{idx}-{uuid.uuid4().hex[:6]}"
                    analyze_resp = await client.post(
                        "/api/v1/diffs/analyze",
                        headers={"X-API-Key": DEFAULT_DEV_ANALYST_KEY},
                        json={
                            "old_text": old_text,
                            "new_text": new_text,
                            "assessment_id": aid,
                        },
                    )
                    assert analyze_resp.status_code == 200
                    tid = analyze_resp.json()["thread_id"]
                    assert tid is not None
                    api_cleanup.append(tid)

                    dec_resp = await client.post(
                        f"/api/v1/reviews/{tid}/decision",
                        headers={"X-API-Key": DEFAULT_DEV_OFFICER_KEY},
                        json={"decision": decision, "reviewer_notes": f"Metrics test {decision}"},
                    )
                    assert dec_resp.status_code == 200

                # Accessible to both ANALYST and COMPLIANCE_OFFICER
                for key in (DEFAULT_DEV_ANALYST_KEY, DEFAULT_DEV_OFFICER_KEY):
                    metrics_resp = await client.get(
                        "/api/v1/metrics/summary",
                        headers={"X-API-Key": key},
                    )
                    assert metrics_resp.status_code == 200
                    data = metrics_resp.json()
                    assert data["total_reviewed"] >= 2
                    by_domain = {d["domain"]: d for d in data["domains"]}
                    assert "payments" in by_domain
                    pay = by_domain["payments"]
                    assert pay["total_reviewed"] >= 2
                    assert 0.0 <= pay["officer_approval_rate"] <= 1.0
                    assert pay["p50_wait_sec"] >= 0.0
                    assert pay["p95_wait_sec"] >= pay["p50_wait_sec"]
