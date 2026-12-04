"""Write-gated MCP server (mcp-governance-rw) for post-HITL remediation actions."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer

from mcp_servers.token_auth import consume_nonce_in_tx, verify_approval_token

load_dotenv()

DEFAULT_RW_DSN = "postgresql://regdiff_rw:regdiff_rw_dev_pass@localhost:5433/regdiff"
DEFAULT_ARTIFACTS_ROOT = Path(__file__).resolve().parent.parent / "artifacts"

mcp = MCPServer("mcp-governance-rw")


def _get_rw_dsn() -> str:
    return os.getenv("REGDIFF_RW_DSN", DEFAULT_RW_DSN)


def _get_pr_output_dir() -> Path:
    custom = os.getenv("REGDIFF_PR_OUTPUT_DIR")
    return Path(custom) if custom else DEFAULT_ARTIFACTS_ROOT / "redline_prs"


def _get_ticket_output_dir() -> Path:
    custom = os.getenv("REGDIFF_TICKET_OUTPUT_DIR")
    return Path(custom) if custom else DEFAULT_ARTIFACTS_ROOT / "tickets"


def _sanitize_slug(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "_", raw).strip("_") or "sop_redline"


def _canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


@mcp.tool()
def open_redline_pr(
    approval_token: str,
    proposal_id: str,
    proof_hash: str,
    sop_path: str,
    old_text: str,
    new_text: str,
) -> dict[str, Any]:
    """Write a simulated SOP redline PR/diff artifact after verifying a single-use HMAC token."""
    claims = verify_approval_token(
        approval_token,
        expected_proposal_id=proposal_id,
        expected_proof_hash=proof_hash,
    )

    pr_id = f"PR-{uuid.uuid4().hex[:10].upper()}"
    branch_name = f"regdiff/redline-{proposal_id[:8]}-{claims['nonce'][:6]}"
    safe_name = _sanitize_slug(Path(sop_path).name)
    out_dir = _get_pr_output_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    artifact_path = out_dir / f"{pr_id}_{safe_name}.diff.md"

    diff_lines = list(
        difflib.unified_diff(
            old_text.splitlines(),
            new_text.splitlines(),
            fromfile=f"a/{sop_path}",
            tofile=f"b/{sop_path}",
            lineterm="",
        )
    )
    diff_body = "\n".join(diff_lines)
    content = (
        f"# {pr_id}: Regulatory Redline Proposal `{proposal_id}`\n\n"
        f"- **Branch:** `{branch_name}`\n"
        f"- **Target SOP:** `{sop_path}`\n"
        f"- **Proof Hash:** `{proof_hash}`\n"
        f"- **Created UTC:** `{datetime.now(UTC).isoformat()}`\n\n"
        f"```diff\n{diff_body}\n```\n"
    )

    with psycopg.connect(_get_rw_dsn()) as conn:
        with conn.cursor() as cur:
            consume_nonce_in_tx(cur, nonce=str(claims["nonce"]), proposal_id=proposal_id)
            artifact_path.write_text(content, encoding="utf-8")
        conn.commit()

    return {
        "status": "PR_OPENED",
        "pr_id": pr_id,
        "branch": branch_name,
        "sop_path": sop_path,
        "artifact_path": str(artifact_path),
        "proposal_id": proposal_id,
        "proof_hash": proof_hash,
    }


@mcp.tool()
def create_compliance_ticket(
    approval_token: str,
    proposal_id: str,
    proof_hash: str,
    owner_team: str,
    summary: str,
) -> dict[str, Any]:
    """Create a simulated compliance remediation ticket after HMAC token verification."""
    claims = verify_approval_token(
        approval_token,
        expected_proposal_id=proposal_id,
        expected_proof_hash=proof_hash,
    )

    ticket_id = f"REG-{uuid.uuid4().hex[:8].upper()}"
    out_dir = _get_ticket_output_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    ticket_path = out_dir / f"{ticket_id}.json"

    record = {
        "ticket_id": ticket_id,
        "proposal_id": proposal_id,
        "proof_hash": proof_hash,
        "owner_team": owner_team,
        "summary": summary,
        "created_at_utc": datetime.now(UTC).isoformat(),
    }

    with psycopg.connect(_get_rw_dsn()) as conn:
        with conn.cursor() as cur:
            consume_nonce_in_tx(cur, nonce=str(claims["nonce"]), proposal_id=proposal_id)
            ticket_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
        conn.commit()

    return {
        "status": "TICKET_CREATED",
        "ticket_id": ticket_id,
        "owner_team": owner_team,
        "artifact_path": str(ticket_path),
        "proposal_id": proposal_id,
        "proof_hash": proof_hash,
    }


@mcp.tool()
def append_audit_entry(
    approval_token: str,
    actor_id: str,
    action_type: str,
    proposal_id: str,
    proof_hash: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Append a SHA-256 hash-chained row to governance_audit.audit_ledger as regdiff_rw."""
    claims = verify_approval_token(
        approval_token,
        expected_proposal_id=proposal_id,
        expected_proof_hash=proof_hash,
    )

    canonical_payload = _canonical_json(payload)

    with psycopg.connect(_get_rw_dsn()) as conn:
        with conn.cursor() as cur:
            consume_nonce_in_tx(cur, nonce=str(claims["nonce"]), proposal_id=proposal_id)
            cur.execute("LOCK TABLE governance_audit.audit_ledger IN EXCLUSIVE MODE")
            cur.execute(
                "SELECT entry_hash FROM governance_audit.audit_ledger "
                "ORDER BY seq_id DESC LIMIT 1"
            )
            last_row = cur.fetchone()
            prev_hash = last_row[0] if last_row else ("0" * 64)
            entry_hash = hashlib.sha256(
                f"{prev_hash}|{canonical_payload}".encode()
            ).hexdigest()

            cur.execute(
                """
                INSERT INTO governance_audit.audit_ledger
                    (actor_id, action_type, proposal_id, payload_json, prev_hash, entry_hash)
                VALUES (%s, %s, %s::uuid, %s::jsonb, %s, %s)
                RETURNING seq_id, event_ts_utc
                """,
                (actor_id, action_type, proposal_id, canonical_payload, prev_hash, entry_hash),
            )
            seq_id, event_ts = cur.fetchone()
        conn.commit()

    return {
        "status": "AUDIT_APPENDED",
        "seq_id": seq_id,
        "event_ts_utc": event_ts.isoformat() if event_ts else None,
        "proposal_id": proposal_id,
        "prev_hash": prev_hash,
        "entry_hash": entry_hash,
    }


if __name__ == "__main__":
    mcp.run()
