"""FastAPI routes for verifying the SHA-256 hash-chained audit ledger."""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any

import psycopg
from dotenv import load_dotenv
from fastapi import APIRouter

from apps.api.auth import AnalystOrOfficerDep
from apps.api.schemas import (
    AuditChainEntry,
    AuditChainResponse,
    DomainMetricsSummary,
    MetricsSummaryResponse,
)

load_dotenv()

DEFAULT_RW_DSN = "postgresql://regdiff_rw:regdiff_rw_dev_pass@localhost:5433/regdiff"

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])
metrics_router = APIRouter(prefix="/api/v1/metrics", tags=["metrics"])


def _get_rw_dsn() -> str:
    return os.getenv("REGDIFF_RW_DSN", DEFAULT_RW_DSN)


def verify_audit_hash_chain(dsn: str | None = None) -> AuditChainResponse:
    """Recompute and verify SHA-256 hash chaining across governance_audit.audit_ledger."""
    target_dsn = dsn or _get_rw_dsn()
    with psycopg.connect(target_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT seq_id, event_ts_utc, actor_id, action_type,
                       proposal_id::text, payload_json, prev_hash, entry_hash
                FROM governance_audit.audit_ledger
                ORDER BY seq_id ASC
                """
            )
            rows = cur.fetchall()

    expected_prev = "0" * 64
    entries: list[AuditChainEntry] = []

    for idx, row in enumerate(rows):
        (
            seq_id,
            event_ts,
            actor_id,
            action_type,
            proposal_id,
            payload_json,
            prev_hash,
            entry_hash,
        ) = row
        payload_dict: dict[str, Any] = dict(payload_json or {})
        canonical = json.dumps(payload_dict, sort_keys=True, separators=(",", ":"))
        expected_entry = hashlib.sha256(f"{prev_hash}|{canonical}".encode()).hexdigest()

        if prev_hash != expected_prev:
            return AuditChainResponse(
                valid=False,
                rows_checked=idx + 1,
                tampered_seq_id=seq_id,
                reason=f"prev_hash mismatch at seq_id={seq_id}",
                latest_hash=expected_prev,
                entries=entries,
            )

        if entry_hash != expected_entry:
            return AuditChainResponse(
                valid=False,
                rows_checked=idx + 1,
                tampered_seq_id=seq_id,
                reason=f"entry_hash mismatch at seq_id={seq_id}",
                latest_hash=expected_prev,
                entries=entries,
            )

        expected_prev = entry_hash
        entries.append(
            AuditChainEntry(
                seq_id=seq_id,
                event_ts_utc=event_ts.isoformat() if event_ts else "",
                actor_id=actor_id,
                action_type=action_type,
                proposal_id=proposal_id,
                payload_json=payload_dict,
                prev_hash=prev_hash,
                entry_hash=entry_hash,
            )
        )

    return AuditChainResponse(
        valid=True,
        rows_checked=len(rows),
        tampered_seq_id=None,
        reason=None,
        latest_hash=expected_prev,
        entries=entries,
    )


@router.get("/chain", response_model=AuditChainResponse)
async def get_audit_chain(principal: AnalystOrOfficerDep) -> AuditChainResponse:
    """Verify SHA-256 hash-chain integrity across governance_audit.audit_ledger."""
    del principal
    return verify_audit_hash_chain()


def query_domain_review_metrics(dsn: str | None = None) -> MetricsSummaryResponse:
    """Compute per-domain review latency (PERCENT_RANK p50/p95) and approval rates."""
    target_dsn = dsn or _get_rw_dsn()
    with psycopg.connect(target_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                WITH decided AS (
                    SELECT
                        domain,
                        hitl_status,
                        EXTRACT(EPOCH FROM (decided_at_utc - created_at_utc))::double precision
                            AS wait_sec,
                        PERCENT_RANK() OVER (
                            PARTITION BY domain
                            ORDER BY EXTRACT(EPOCH FROM (decided_at_utc - created_at_utc))
                        ) AS pct_rank
                    FROM governance_audit.hitl_proposals
                    WHERE decided_at_utc IS NOT NULL
                      AND hitl_status IN ('APPROVED', 'EDITED_APPROVED', 'REJECTED', 'EXECUTED')
                )
                SELECT
                    domain,
                    COUNT(*)::integer AS total_reviewed,
                    ROUND(
                        AVG(
                            CASE
                                WHEN hitl_status IN ('APPROVED', 'EDITED_APPROVED', 'EXECUTED')
                                    THEN 1.0
                                ELSE 0.0
                            END
                        ),
                        4
                    )::double precision AS officer_approval_rate,
                    ROUND(
                        COALESCE(
                            MIN(wait_sec) FILTER (WHERE pct_rank >= 0.50),
                            MAX(wait_sec),
                            0.0
                        )::numeric,
                        4
                    )::double precision AS p50_wait_sec,
                    ROUND(
                        COALESCE(
                            MIN(wait_sec) FILTER (WHERE pct_rank >= 0.95),
                            MAX(wait_sec),
                            0.0
                        )::numeric,
                        4
                    )::double precision AS p95_wait_sec
                FROM decided
                GROUP BY domain
                ORDER BY domain ASC
                """
            )
            rows = cur.fetchall()

    domains = [
        DomainMetricsSummary(
            domain=str(row[0]),
            total_reviewed=int(row[1]),
            officer_approval_rate=float(row[2]),
            p50_wait_sec=float(row[3]),
            p95_wait_sec=float(row[4]),
        )
        for row in rows
    ]
    return MetricsSummaryResponse(
        total_reviewed=sum(d.total_reviewed for d in domains),
        domains=domains,
    )


@metrics_router.get("/summary", response_model=MetricsSummaryResponse)
async def get_metrics_summary(principal: AnalystOrOfficerDep) -> MetricsSummaryResponse:
    """Return PostgreSQL PERCENT_RANK() telemetry grouped by domain."""
    del principal
    return query_domain_review_metrics()
