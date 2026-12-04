"""HMAC-SHA256 approval token minting, verification, and replay-prevention helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from typing import Any

import psycopg
from dotenv import load_dotenv

load_dotenv()

DEFAULT_HMAC_SECRET = "replace-with-32-byte-random-hex-secret"
DEFAULT_TOKEN_TTL_SECONDS = 300


class ApprovalTokenError(PermissionError):
    """Raised when an approval token is missing, malformed, tampered, expired, or replayed."""


def get_hmac_secret() -> bytes:
    """Load the HMAC signing key from environment."""
    secret = os.getenv("REGDIFF_HMAC_SECRET", DEFAULT_HMAC_SECRET)
    if not secret:
        raise ApprovalTokenError("REGDIFF_HMAC_SECRET is not configured")
    return secret.encode("utf-8")


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))


def mint_approval_token(
    *,
    thread_id: str,
    proposal_id: str,
    proof_hash: str,
    ttl_seconds: int = DEFAULT_TOKEN_TTL_SECONDS,
    secret: bytes | None = None,
    issued_at: int | None = None,
) -> str:
    """Mint a short-lived, payload-bound, single-use HMAC-SHA256 approval token."""
    now = int(time.time()) if issued_at is None else int(issued_at)
    payload = {
        "thread_id": thread_id,
        "proposal_id": proposal_id,
        "proof_hash": proof_hash,
        "nonce": secrets.token_hex(16),
        "exp": now + int(ttl_seconds),
    }
    raw_json = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    payload_b64 = _b64url_encode(raw_json)
    key = secret if secret is not None else get_hmac_secret()
    sig = hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def verify_approval_token(
    approval_token: str,
    *,
    expected_proposal_id: str,
    expected_proof_hash: str,
    secret: bytes | None = None,
    now_ts: int | None = None,
) -> dict[str, Any]:
    """Verify HMAC signature, expiration, and proposal/proof binding (fail closed)."""
    if not approval_token or not isinstance(approval_token, str):
        raise ApprovalTokenError("Missing approval token")

    parts = approval_token.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ApprovalTokenError("Malformed approval token format")

    payload_b64, sig_b64 = parts
    key = secret if secret is not None else get_hmac_secret()
    expected_sig = _b64url_encode(
        hmac.new(key, payload_b64.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(expected_sig, sig_b64):
        raise ApprovalTokenError("Invalid approval token HMAC signature")

    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise ApprovalTokenError(f"Unreadable approval token payload: {exc}") from exc

    if not isinstance(payload, dict):
        raise ApprovalTokenError("Approval token payload must be a JSON object")

    required_keys = {"thread_id", "proposal_id", "proof_hash", "nonce", "exp"}
    if not required_keys.issubset(payload):
        raise ApprovalTokenError("Approval token missing required claims")

    now = int(time.time()) if now_ts is None else int(now_ts)
    try:
        exp = int(payload["exp"])
    except (TypeError, ValueError) as exc:
        raise ApprovalTokenError("Invalid expiration claim in approval token") from exc

    if now > exp:
        raise ApprovalTokenError("Approval token has expired")

    if not hmac.compare_digest(str(payload["proposal_id"]), str(expected_proposal_id)):
        raise ApprovalTokenError("Approval token proposal_id mismatch")

    if not hmac.compare_digest(str(payload["proof_hash"]), str(expected_proof_hash)):
        raise ApprovalTokenError("Approval token proof_hash mismatch")

    nonce = str(payload["nonce"])
    if len(nonce) != 32:
        raise ApprovalTokenError("Approval token nonce must be 32 characters")

    try:
        uuid.UUID(str(expected_proposal_id))
    except ValueError as exc:
        raise ApprovalTokenError("proposal_id must be a valid UUID") from exc

    return payload


def consume_nonce_in_tx(
    cur: psycopg.Cursor[Any],
    *,
    nonce: str,
    proposal_id: str,
) -> None:
    """Insert ``nonce`` into ``governance_audit.used_token_nonces`` inside active tx."""
    try:
        cur.execute(
            """
            INSERT INTO governance_audit.used_token_nonces (nonce, proposal_id)
            VALUES (%s, %s::uuid)
            """,
            (nonce, proposal_id),
        )
    except psycopg.errors.UniqueViolation as exc:
        raise ApprovalTokenError("Approval token replay detected: nonce already used") from exc
    except psycopg.errors.ForeignKeyViolation as exc:
        raise ApprovalTokenError(
            "Approval token references unknown proposal_id in hitl_proposals"
        ) from exc
