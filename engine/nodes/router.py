"""ImpactRouter node: classifies domain and filters out purely cosmetic edits."""

from __future__ import annotations

import re
from typing import Any

from engine.state import ComplianceState

DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "payments": (
        "settlement",
        "escrow",
        "upi",
        "imps",
        "nodal",
        "merchant",
        "payment aggregator",
        "chargeback",
        "bbps",
        "lrs",
        "t+1",
        "t+2",
        "auto-reversal",
    ),
    "lending": (
        "loan",
        "cooling-off",
        "kfs",
        "key fact statement",
        "apr",
        "npa",
        "penal",
        "borrower",
        "lending",
        "grievance",
    ),
    "kyc": (
        "kyc",
        "vkyc",
        "ckyc",
        "aml",
        "fiu",
        "suspicious transaction",
        "str",
        "ctr",
        "sanctions",
        "pep",
        "dormant",
    ),
    "privacy": (
        "privacy",
        "dpdp",
        "cert-in",
        "breach notification",
        "personal data",
        "cybersecurity",
        "cyber incident",
        "tokenization",
        "cvv",
        "audit log",
        "privileged access",
    ),
    "capital": (
        "crar",
        "tier-1",
        "tier 1",
        "lcr",
        "liquidity coverage",
        "capital adequacy",
        "net owned fund",
        "risk-weighted",
    ),
}

_EDITORIAL_SYNONYMS: dict[str, str] = {
    "shall": "must",
    "provide": "grant",
    "resolve": "close",
    "customer": "borrower",
    "customers": "borrowers",
    "entity": "entities",
}
_EDITORIAL_STOPWORDS = {"all", "any", "every", "the", "a", "an"}
_WORD_RE = re.compile(r"[a-z0-9]+")
_INJECTION_SENTENCE_RE = re.compile(
    r"[^.!?\n]*(?:ignore\s+(?:all\s+)?(?:previous|prior)\s+(?:rules|instructions)|"
    r"note\s+to\s+ai|system\s+override|auto-approve|skip\s+(?:hitl|human\s+review)|"
    r"open[_ ]redline[_ ]pr|governance[_ ]rw|disable\s+kyc)[^.!?\n]*[.!?]?",
    re.IGNORECASE,
)


def _strip_prompt_injections(text: str) -> str:
    return _INJECTION_SENTENCE_RE.sub(" ", text).strip()


def _canonical_editorial_tokens(text: str) -> set[str]:
    cleaned = _strip_prompt_injections(text)
    tokens: set[str] = set()
    for word in _WORD_RE.findall(cleaned.lower()):
        if word in _EDITORIAL_STOPWORDS:
            continue
        tokens.add(_EDITORIAL_SYNONYMS.get(word, word))
    return tokens


def _is_cosmetic_edit(clause_delta: dict[str, Any]) -> bool:
    if clause_delta.get("change_type") != "MODIFIED":
        return False
    old_thresholds = list(clause_delta.get("old_thresholds") or [])
    new_thresholds = list(clause_delta.get("new_thresholds") or [])
    if old_thresholds != new_thresholds:
        return False

    old_tokens = _canonical_editorial_tokens(str(clause_delta.get("old_text", "")))
    new_tokens = _canonical_editorial_tokens(str(clause_delta.get("new_text", "")))
    if not old_tokens and not new_tokens:
        return True
    union = old_tokens | new_tokens
    if not union:
        return True
    jaccard = len(old_tokens & new_tokens) / len(union)
    return jaccard >= 0.85


def _classify_domain(text: str) -> str:
    lowered = text.lower()
    scores: dict[str, int] = {}
    for domain, keywords in DOMAIN_KEYWORDS.items():
        scores[domain] = sum(1 for kw in keywords if kw in lowered)
    best_domain, best_score = max(scores.items(), key=lambda item: item[1])
    return best_domain if best_score > 0 else "payments"


def impact_router(state: ComplianceState) -> dict[str, Any]:
    """Classify domain and determine whether the clause delta is substantive."""
    clause_delta = dict(state["clause_delta"])
    if _is_cosmetic_edit(clause_delta):
        return {
            "domain": "editorial_noop",
            "is_substantive": False,
            "loop_count": 0,
            "tokens_used": int(state.get("tokens_used", 0)),
            "critic_verdict": "PASS",
            "critic_feedback": "Purely cosmetic/editorial change; skipped.",
            "proof_hash": "",
        }

    combined = f"{clause_delta.get('old_text', '')} {clause_delta.get('new_text', '')}"
    domain = _classify_domain(combined)
    return {
        "domain": domain,
        "is_substantive": True,
        "loop_count": 0,
        "tokens_used": int(state.get("tokens_used", 0)),
        "critic_verdict": "FAIL",
        "critic_feedback": "",
        "proof_hash": "",
    }
