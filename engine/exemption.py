"""Deterministic exemption and carve-out evaluation shared by Drafter and Critic."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from engine.parser.numeric_extractor import extract_thresholds

_TPV_CEILING_RE = re.compile(
    r"(?:annual\s+tpv|tpv|turnover)\s+(?:below|under|less\s+than)\s+"
    r"(?P<amt>(?:INR|Rs\.?|₹)\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:crores?|cr|lakhs?|lacs?))?)",
    re.IGNORECASE,
)


def evaluate_clause_exemption(
    *,
    cross_references: list[str],
    reg_clauses: dict[str, str],
    entity_profile: dict[str, Any] | None,
) -> tuple[bool, bool, str]:
    """Evaluate cross-referenced carve-outs against ``entity_profile``.

    Returns ``(exemption_checked, is_exempt, note)``.
    """
    if not cross_references:
        return True, False, "No cross-referenced exemption clauses present."

    if entity_profile is None:
        return False, False, "Missing entity_profile for cross-referenced exemption audit."

    tier = str(entity_profile.get("regulator_tier", "")).upper()
    tpv_str = str(entity_profile.get("annual_tpv_inr_cr", "0"))
    try:
        entity_tpv_inr = Decimal(tpv_str) * Decimal("10000000")
    except InvalidOperation:
        entity_tpv_inr = Decimal("0")

    for ref_id in cross_references:
        ref_text = reg_clauses.get(ref_id, "")
        ref_lower = ref_text.lower()
        if "exempt" not in ref_lower and "carve-out" not in ref_lower:
            continue

        if tier == "TIER_1" and ("tier-1" in ref_lower or "tier 1" in ref_lower):
            return (
                True,
                True,
                f"Entity tier {tier} qualifies for exemption under Clause {ref_id}.",
            )
        if tier == "TIER_2" and ("tier-2" in ref_lower or "tier 2" in ref_lower):
            return (
                True,
                True,
                f"Entity tier {tier} qualifies for exemption under Clause {ref_id}.",
            )
        if tier == "NBFC_MIDDLE" and (
            "nbfc_middle" in ref_lower
            or "middle-layer nbfc" in ref_lower
            or "middle layer nbfc" in ref_lower
        ):
            return (
                True,
                True,
                f"Entity tier {tier} qualifies for exemption under Clause {ref_id}.",
            )

        tpv_match = _TPV_CEILING_RE.search(ref_text)
        if tpv_match:
            thresholds = extract_thresholds(tpv_match.group("amt"))
            if thresholds and thresholds[0].canonical_unit == "INR":
                ceiling_inr = thresholds[0].canonical_value
                if entity_tpv_inr < ceiling_inr:
                    return (
                        True,
                        True,
                        f"Entity annual TPV (INR {tpv_str} Cr) is below carve-out ceiling "
                        f"under Clause {ref_id}; exempt.",
                    )

    return (
        True,
        False,
        f"Evaluated cross-referenced clauses {cross_references} against entity tier {tier} "
        f"(TPV INR {tpv_str} Cr): no exemption applies.",
    )
