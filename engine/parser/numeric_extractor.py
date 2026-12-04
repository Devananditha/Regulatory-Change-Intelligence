"""Deterministic numeric, temporal, percentage, and currency threshold extractor."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

ThresholdKind = Literal["temporal", "percentage", "currency"]

_CURRENCY_PREFIX_MAP: dict[str, str] = {
    "inr": "INR",
    "rs": "INR",
    "rs.": "INR",
    "₹": "INR",
    "usd": "USD",
    "$": "USD",
    "eur": "EUR",
    "€": "EUR",
    "gbp": "GBP",
    "£": "GBP",
}

_CURRENCY_SCALE_MAP: dict[str, Decimal] = {
    "": Decimal("1"),
    "k": Decimal("1000"),
    "thousand": Decimal("1000"),
    "lakh": Decimal("100000"),
    "lakhs": Decimal("100000"),
    "lac": Decimal("100000"),
    "lacs": Decimal("100000"),
    "million": Decimal("1000000"),
    "mn": Decimal("1000000"),
    "crore": Decimal("10000000"),
    "crores": Decimal("10000000"),
    "cr": Decimal("10000000"),
    "billion": Decimal("1000000000"),
    "bn": Decimal("1000000000"),
}

_T_PLUS_RE = re.compile(
    r"\bT\s*\+\s*(?P<num>\d+(?:\.\d+)?)"
    r"(?:\s+(?P<qual>business|working|calendar)\s+days?|\s+(?P<days>days?))?\b",
    re.IGNORECASE,
)

_CURRENCY_RE = re.compile(
    r"(?<!\w)(?P<ccy>INR|Rs\.?|₹|USD|\$|EUR|€|GBP|£)\s*"
    r"(?P<num>\d{1,3}(?:,\d{2,3})*(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s+(?P<scale>crores?|cr|lakhs?|lacs?|millions?|mn|billions?|bn|thousands?|k)\b)?",
    re.IGNORECASE,
)

_PERCENT_RE = re.compile(
    r"(?<!\w)(?P<num>\d+(?:,\d{3})*(?:\.\d+)?)\s*"
    r"(?P<unit>%|percent\b|per\s+cent\b|basis\s+points?\b|bps\b)",
    re.IGNORECASE,
)

_TEMPORAL_RE = re.compile(
    r"\b(?P<num>\d+(?:,\d{3})*(?:\.\d+)?)\s*"
    r"(?P<unit>"
    r"(?:business|working|calendar)\s+days?|"
    r"hours?|hrs?|hr|h|"
    r"minutes?|mins?|min|"
    r"days?|day|"
    r"weeks?|wk|"
    r"months?|mo|"
    r"years?|yrs?|yr"
    r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ExtractedThreshold:
    """Verbatim regulatory threshold and its canonical Decimal normalization."""

    raw_text: str
    raw_value: Decimal
    raw_unit: str
    canonical_value: Decimal
    canonical_unit: str
    kind: ThresholdKind
    start_char: int
    end_char: int

    def to_canonical_token(self) -> str:
        """Return a deterministic string representation of the canonical threshold."""
        normalized_val = _format_decimal(self.canonical_value)
        return f"{normalized_val} {self.canonical_unit}"


def _format_decimal(value: Decimal) -> str:
    """Format Decimal cleanly without scientific notation or trailing zeros."""
    normalized = value.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _parse_decimal(raw_number: str) -> Decimal:
    return Decimal(raw_number.replace(",", ""))


def _overlaps(start: int, end: int, occupied: list[tuple[int, int]]) -> bool:
    return any(not (end <= s or start >= e) for s, e in occupied)


def normalize_threshold(raw_text: str) -> ExtractedThreshold:
    """Parse and normalize a single threshold string into canonical units.

    Raises ValueError if the input does not match a recognized threshold format.
    """
    matches = extract_thresholds(raw_text.strip())
    if not matches:
        raise ValueError(f"Unrecognized threshold expression: {raw_text!r}")
    return matches[0]


def extract_thresholds(text: str) -> list[ExtractedThreshold]:
    """Deterministically extract and normalize all thresholds in ``text``."""
    results: list[ExtractedThreshold] = []
    occupied: list[tuple[int, int]] = []

    # 1. T+N settlement notation (highest precedence so "T+2 business days" is one token)
    for match in _T_PLUS_RE.finditer(text):
        start, end = match.span()
        if _overlaps(start, end, occupied):
            continue
        raw_val = _parse_decimal(match.group("num"))
        qual = (match.group("qual") or "").lower()
        if qual in ("business", "working"):
            raw_unit = "business_days"
        elif qual == "calendar" or match.group("days"):
            raw_unit = "days"
        else:
            raw_unit = "t_plus_days"
        canonical_val = raw_val * Decimal("24")
        results.append(
            ExtractedThreshold(
                raw_text=match.group(0),
                raw_value=raw_val,
                raw_unit=raw_unit,
                canonical_value=canonical_val,
                canonical_unit="hours",
                kind="temporal",
                start_char=start,
                end_char=end,
            )
        )
        occupied.append((start, end))

    # 2. Currency expressions (INR, Rs., ₹, USD, $, EUR, GBP)
    for match in _CURRENCY_RE.finditer(text):
        start, end = match.span()
        if _overlaps(start, end, occupied):
            continue
        ccy_raw = match.group("ccy").lower()
        canonical_ccy = _CURRENCY_PREFIX_MAP[ccy_raw]
        raw_val = _parse_decimal(match.group("num"))
        scale_key = (match.group("scale") or "").lower()
        multiplier = _CURRENCY_SCALE_MAP[scale_key]
        canonical_val = raw_val * multiplier
        raw_unit = f"{canonical_ccy}_{scale_key}" if scale_key else canonical_ccy
        results.append(
            ExtractedThreshold(
                raw_text=match.group(0),
                raw_value=raw_val,
                raw_unit=raw_unit,
                canonical_value=canonical_val,
                canonical_unit=canonical_ccy,
                kind="currency",
                start_char=start,
                end_char=end,
            )
        )
        occupied.append((start, end))

    # 3. Percentage and basis-point expressions
    for match in _PERCENT_RE.finditer(text):
        start, end = match.span()
        if _overlaps(start, end, occupied):
            continue
        raw_val = _parse_decimal(match.group("num"))
        unit_norm = re.sub(r"\s+", " ", match.group("unit").lower())
        if unit_norm in ("bps", "basis point", "basis points"):
            canonical_val = raw_val / Decimal("10000")
            raw_unit = "bps"
        else:
            canonical_val = raw_val / Decimal("100")
            raw_unit = "%"
        results.append(
            ExtractedThreshold(
                raw_text=match.group(0),
                raw_value=raw_val,
                raw_unit=raw_unit,
                canonical_value=canonical_val,
                canonical_unit="ratio",
                kind="percentage",
                start_char=start,
                end_char=end,
            )
        )
        occupied.append((start, end))

    # 4. Temporal durations (minutes, hours, days, weeks, months, years)
    for match in _TEMPORAL_RE.finditer(text):
        start, end = match.span()
        if _overlaps(start, end, occupied):
            continue
        raw_val = _parse_decimal(match.group("num"))
        unit_norm = re.sub(r"\s+", " ", match.group("unit").lower())
        canonical_val, canonical_unit, raw_unit = _normalize_temporal_unit(raw_val, unit_norm)
        results.append(
            ExtractedThreshold(
                raw_text=match.group(0),
                raw_value=raw_val,
                raw_unit=raw_unit,
                canonical_value=canonical_val,
                canonical_unit=canonical_unit,
                kind="temporal",
                start_char=start,
                end_char=end,
            )
        )
        occupied.append((start, end))

    results.sort(key=lambda item: item.start_char)
    return results


def _normalize_temporal_unit(
    value: Decimal, unit_norm: str
) -> tuple[Decimal, str, str]:
    """Convert temporal units into canonical ``hours`` or ``months`` using Decimal."""
    if unit_norm in ("minute", "minutes", "min", "mins"):
        return value / Decimal("60"), "hours", "minutes"
    if unit_norm in ("hour", "hours", "hr", "hrs", "h"):
        return value, "hours", "hours"
    if unit_norm in ("business day", "business days", "working day", "working days"):
        return value * Decimal("24"), "hours", "business_days"
    if unit_norm in ("calendar day", "calendar days", "day", "days"):
        return value * Decimal("24"), "hours", "days"
    if unit_norm in ("week", "weeks", "wk"):
        return value * Decimal("168"), "hours", "weeks"
    if unit_norm in ("month", "months", "mo"):
        return value, "months", "months"
    if unit_norm in ("year", "years", "yr", "yrs"):
        return value * Decimal("12"), "months", "years"
    raise ValueError(f"Unsupported temporal unit: {unit_norm!r}")
