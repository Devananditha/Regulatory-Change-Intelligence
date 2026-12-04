"""Constant-time SHA-256 API-key RBAC authentication for FastAPI."""

from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass
from typing import Annotated, Literal

from dotenv import load_dotenv
from fastapi import Depends, HTTPException, Request, status

load_dotenv()

RoleName = Literal["ANALYST", "COMPLIANCE_OFFICER"]

DEFAULT_DEV_ANALYST_KEY = "regdiff-analyst-dev-key"
DEFAULT_DEV_OFFICER_KEY = "regdiff-officer-dev-key"


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    """Authenticated caller identity and RBAC role."""

    role: RoleName
    actor_id: str


def hash_api_key(raw_key: str) -> str:
    """Return lowercase SHA-256 hex digest of a raw API key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _configured_key_hashes() -> tuple[str, str]:
    analyst_hash = os.getenv("REGDIFF_ANALYST_KEY_HASH", "").strip().lower()
    if not analyst_hash:
        analyst_raw = os.getenv("REGDIFF_ANALYST_API_KEY", DEFAULT_DEV_ANALYST_KEY).strip()
        analyst_hash = hash_api_key(analyst_raw) if analyst_raw else ""

    officer_hash = os.getenv("REGDIFF_OFFICER_KEY_HASH", "").strip().lower()
    if not officer_hash:
        officer_raw = os.getenv("REGDIFF_OFFICER_API_KEY", DEFAULT_DEV_OFFICER_KEY).strip()
        officer_hash = hash_api_key(officer_raw) if officer_raw else ""

    return analyst_hash, officer_hash


def _extract_api_key(request: Request) -> str | None:
    header_key = request.headers.get("X-API-Key")
    if header_key:
        return header_key.strip()
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return None


def get_current_principal(request: Request) -> AuthenticatedPrincipal:
    """Authenticate X-API-Key or Bearer token via constant-time SHA-256 comparison."""
    raw_key = _extract_api_key(request)
    if not raw_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API key",
        )

    presented_hash = hash_api_key(raw_key)
    analyst_hash, officer_hash = _configured_key_hashes()

    if officer_hash and hmac.compare_digest(presented_hash, officer_hash):
        return AuthenticatedPrincipal(
            role="COMPLIANCE_OFFICER",
            actor_id=f"officer:{officer_hash[:10]}",
        )

    if analyst_hash and hmac.compare_digest(presented_hash, analyst_hash):
        return AuthenticatedPrincipal(
            role="ANALYST",
            actor_id=f"analyst:{analyst_hash[:10]}",
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid API key",
    )


def require_roles(*allowed_roles: RoleName):
    """Return a FastAPI dependency enforcing membership in ``allowed_roles``."""

    def _dependency(
        principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    ) -> AuthenticatedPrincipal:
        if principal.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role {principal.role} is not authorized; requires {list(allowed_roles)}",
            )
        return principal

    return _dependency


AnalystOrOfficerDep = Annotated[
    AuthenticatedPrincipal, Depends(require_roles("ANALYST", "COMPLIANCE_OFFICER"))
]
OfficerOnlyDep = Annotated[
    AuthenticatedPrincipal, Depends(require_roles("COMPLIANCE_OFFICER"))
]
