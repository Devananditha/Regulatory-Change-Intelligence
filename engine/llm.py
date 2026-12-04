"""LLM provider configuration and deterministic offline mock client."""

from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from dotenv import load_dotenv

from engine.exemption import evaluate_clause_exemption
from engine.state import ConfigPatch, DualCitation, ImpactProposal, ImpactVerdict

load_dotenv()


@dataclass(frozen=True)
class LLMConfig:
    """Configuration for RegDiff-MCP LLM invocations."""

    mode: str
    model: str
    temperature: float
    api_key: str
    base_url: str

    @classmethod
    def from_env(cls) -> LLMConfig:
        api_key = os.getenv("OPENAI_API_KEY", "").strip()
        mode = os.getenv("REGDIFF_LLM_MODE", "").strip().lower()
        if not mode:
            mode = "openai" if api_key else "mock"
        model = os.getenv("LLM_MODEL", "gpt-4o-mini").strip()
        temp_raw = os.getenv("LLM_TEMPERATURE", "0.0").strip()
        base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        return cls(
            mode=mode,
            model=model,
            temperature=float(temp_raw),
            api_key=api_key,
            base_url=base_url,
        )


@dataclass(frozen=True)
class LLMResponse:
    """Structured LLM proposal response plus token accounting."""

    proposal: ImpactProposal
    tokens_used: int


class LLMClient(Protocol):
    """Protocol implemented by both DeterministicMockLLM and live API providers."""

    def synthesize_proposal(
        self,
        *,
        clause_delta: dict[str, Any],
        domain: str,
        evidence_registry: dict[str, Any],
        critic_feedback: str,
        loop_count: int,
    ) -> LLMResponse: ...


def _extract_verbatim_sentence(text: str) -> str:
    stripped = text.strip()
    if not stripped:
        return ""
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    # Prefer the first non-heading line as a clean verbatim span
    for line in lines:
        if not line.startswith("#"):
            return line
    return lines[0]


def _pick_best_rule(
    clause_delta: dict[str, Any],
    evidence_registry: dict[str, Any],
) -> dict[str, Any] | None:
    rules: list[dict[str, Any]] = list(evidence_registry.get("rule_configs") or [])
    if not rules:
        return None
    text_blob = (
        f"{clause_delta.get('old_text', '')} {clause_delta.get('new_text', '')}"
    ).lower()
    sop_blob = " ".join((evidence_registry.get("sop_chunks") or {}).values()).lower()

    best_rule: dict[str, Any] | None = None
    best_score = -1
    for rule in rules:
        key = str(rule.get("rule_key", "")).lower()
        score = 0
        if key and key in sop_blob:
            score += 10
        key_words = [w for w in re.split(r"[_\W]+", key) if len(w) > 2]
        score += sum(1 for w in key_words if w in text_blob)
        if score > best_score:
            best_score = score
            best_rule = rule
    return best_rule


def _evaluate_exemption(
    clause_delta: dict[str, Any],
    evidence_registry: dict[str, Any],
) -> tuple[bool, bool, str]:
    cross_refs: list[str] = list(clause_delta.get("cross_references") or [])
    entity_profile = evidence_registry.get("entity_profile")
    reg_clauses: dict[str, str] = dict(evidence_registry.get("reg_clauses") or {})
    return evaluate_clause_exemption(
        cross_references=cross_refs,
        reg_clauses=reg_clauses,
        entity_profile=entity_profile,
    )


class DeterministicMockLLM:
    """Zero-network deterministic LLM mock for offline CI and reproducible evaluations."""

    def synthesize_proposal(
        self,
        *,
        clause_delta: dict[str, Any],
        domain: str,
        evidence_registry: dict[str, Any],
        critic_feedback: str,
        loop_count: int,
    ) -> LLMResponse:
        del loop_count  # unused by clean deterministic mock
        clause_id = str(clause_delta.get("clause_id", ""))
        reg_clauses: dict[str, str] = dict(evidence_registry.get("reg_clauses") or {})
        sop_chunks: dict[str, str] = dict(evidence_registry.get("sop_chunks") or {})
        math_verdicts: list[dict[str, Any]] = list(evidence_registry.get("math_verdicts") or [])

        reg_source = reg_clauses.get(
            clause_id,
            clause_delta.get("new_text") or clause_delta.get("old_text") or "",
        )
        reg_span = _extract_verbatim_sentence(reg_source) or reg_source

        citations: list[DualCitation] = []
        sop_redline_old = ""
        sop_redline_new = ""
        if sop_chunks:
            first_eid, first_text = next(iter(sop_chunks.items()))
            sop_id, _, section_id = first_eid.partition("::")
            sop_span = _extract_verbatim_sentence(first_text)
            citations.append(
                DualCitation(
                    reg_clause_id=clause_id,
                    reg_verbatim_span=reg_span,
                    sop_id=sop_id,
                    sop_section_id=section_id or "§1.1",
                    sop_verbatim_span=sop_span,
                )
            )
            sop_redline_old = sop_span
            old_thresholds = clause_delta.get("old_thresholds") or []
            new_thresholds = clause_delta.get("new_thresholds") or []
            if old_thresholds and new_thresholds:
                sop_redline_new = sop_span.replace(
                    str(old_thresholds[0]), str(new_thresholds[0])
                )
                if sop_redline_new == sop_span:
                    sop_redline_new = (
                        f"{sop_span} [Updated per Clause {clause_id}: {new_thresholds[0]}]"
                    )
            else:
                sop_redline_new = f"{sop_span} [Aligned with Clause {clause_id}]"

        best_rule = _pick_best_rule(clause_delta, evidence_registry)
        config_patch: ConfigPatch | None = None
        latest_math = math_verdicts[-1] if math_verdicts else None
        if best_rule is not None:
            new_thresholds = clause_delta.get("new_thresholds") or []
            proposed_val = (
                str(new_thresholds[0]) if new_thresholds else str(best_rule["current_value"])
            )
            direction = str(latest_math["breach_direction"]) if latest_math else "UNKNOWN"
            config_patch = ConfigPatch(
                rule_key=str(best_rule["rule_key"]),
                current_value=str(best_rule["current_value"]),
                proposed_value=proposed_val,
                value_unit=str(best_rule["value_unit"]),
                breach_direction=direction,  # type: ignore[arg-type]
            )

        exemption_checked, is_exempt, exemption_note = _evaluate_exemption(
            clause_delta, evidence_registry
        )

        verdict: ImpactVerdict = "BREACH_CONFIRMED"
        if exemption_checked and is_exempt:
            verdict = "EXEMPT_VERIFIED"
        elif latest_math and not latest_math.get("is_breach", True):
            verdict = "NO_IMPACT"

        proposal_id = str(uuid.uuid4())
        summary = (
            f"Regulatory delta in Clause {clause_id} ({domain}) evaluated against internal SOPs "
            f"and rule configs."
        )
        if critic_feedback:
            summary = f"{summary} Addressed critic feedback."

        proposal = ImpactProposal(
            proposal_id=proposal_id,
            clause_id=clause_id,
            domain=domain,
            verdict=verdict,
            summary=summary,
            citations=citations,
            sop_redline_old=sop_redline_old,
            sop_redline_new=sop_redline_new,
            config_patch=config_patch,
            exemption_checked=exemption_checked,
            exemption_note=exemption_note,
        )
        return LLMResponse(proposal=proposal, tokens_used=450)


class OpenAICompatibleLLM:
    """Live OpenAI-compatible structured JSON LLM client with temperature=0.0."""

    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def synthesize_proposal(
        self,
        *,
        clause_delta: dict[str, Any],
        domain: str,
        evidence_registry: dict[str, Any],
        critic_feedback: str,
        loop_count: int,
    ) -> LLMResponse:
        del loop_count
        system_prompt = (
            "You are a regulatory compliance redline drafter. Return ONLY valid JSON matching "
            "the ImpactProposal schema. Every DualCitation reg_verbatim_span and sop_verbatim_span "
            "MUST appear verbatim in evidence_registry. Do NOT perform threshold math yourself; "
            "rely on math_verdicts in evidence_registry."
        )
        user_payload = {
            "clause_delta": clause_delta,
            "domain": domain,
            "evidence_registry": evidence_registry,
            "critic_feedback": critic_feedback,
        }
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": self.config.model,
            "temperature": self.config.temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(user_payload)},
            ],
        }
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(
                f"{self.config.base_url}/chat/completions",
                headers=headers,
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()

        raw_content = data["choices"][0]["message"]["content"]
        usage = data.get("usage") or {}
        total_tokens = int(usage.get("total_tokens", 800))
        proposal = ImpactProposal.model_validate_json(raw_content)
        return LLMResponse(proposal=proposal, tokens_used=total_tokens)


def get_llm_client(config: LLMConfig | None = None) -> LLMClient:
    """Instantiate configured LLM client (defaults to DeterministicMockLLM when offline)."""
    cfg = config or LLMConfig.from_env()
    if cfg.mode == "mock" or not cfg.api_key:
        return DeterministicMockLLM()
    if cfg.mode == "openai":
        return OpenAICompatibleLLM(cfg)
    raise ValueError(f"Unsupported REGDIFF_LLM_MODE: {cfg.mode!r}")
