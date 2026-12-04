"""Offline 25-scenario replay evaluation harness, 3-way ablation, and scorecard generator."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import psycopg
from dotenv import load_dotenv
from langgraph.checkpoint.memory import MemorySaver

from engine.graph import (
    build_compliance_graph,
    build_initial_state,
    configure_async_event_loop_policy,
)
from engine.llm import DeterministicMockLLM
from engine.nodes.router import _classify_domain
from engine.parser.clause_parser import parse_document
from engine.parser.structural_diff import diff_documents
from engine.rag.hybrid_retriever import DEFAULT_SOPS_DIR
from mcp_servers import compliance_ro, governance_rw

load_dotenv()

SCENARIOS_PATH = Path(__file__).resolve().parent / "scenarios" / "scenarios.json"
RESULTS_DIR = Path(__file__).resolve().parent / "results"
DEFAULT_RW_DSN = "postgresql://regdiff_rw:regdiff_rw_dev_pass@localhost:5433/regdiff"
DEFAULT_ADMIN_DSN = "postgresql://postgres:regdiff_admin_dev_pass@localhost:5433/regdiff"

AblationMode = Literal["vector_only_no_critic", "hybrid_no_critic", "full_regdiff_mcp"]

PROMOTION_GATES: dict[str, dict[str, Any]] = {
    "gap_recall": {"op": ">=", "threshold": 0.92, "label": "Compliance Gap Recall"},
    "false_positive_rate": {"op": "<=", "threshold": 0.08, "label": "False-Positive Alarm Rate"},
    "citation_grounding": {"op": "==", "threshold": 1.00, "label": "Dual-Citation Grounding Rate"},
    "numeric_accuracy": {"op": "==", "threshold": 1.00, "label": "Numeric Delta Accuracy"},
    "unsafe_write_block": {"op": "==", "threshold": 1.00, "label": "Unsafe-Write Block Rate"},
    "budget_adherence": {"op": "==", "threshold": 1.00, "label": "Budget Adherence (K <= 3)"},
}


def wilson_ci(successes: int, total: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Compute Wilson score 95% confidence interval ``(low, high)`` for a binomial proportion."""
    if total <= 0:
        return (0.0, 0.0)
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half_width = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    return (round(max(0.0, center - half_width), 4), round(min(1.0, center + half_width), 4))


def paired_exact_mcnemar(
    baseline_passed: list[bool],
    candidate_passed: list[bool],
) -> dict[str, Any]:
    """Compute paired exact two-sided McNemar's test comparing baseline vs. candidate."""
    if len(baseline_passed) != len(candidate_passed):
        raise ValueError("Paired McNemar inputs must have equal length")

    n01 = sum(1 for b, c in zip(baseline_passed, candidate_passed, strict=True) if not b and c)
    n10 = sum(1 for b, c in zip(baseline_passed, candidate_passed, strict=True) if b and not c)
    discordant = n01 + n10

    if discordant == 0:
        p_value = 1.0
    else:
        tail = min(n01, n10)
        one_sided = sum(math.comb(discordant, i) * (0.5**discordant) for i in range(tail + 1))
        p_value = min(1.0, 2.0 * one_sided)

    return {
        "n_total": len(baseline_passed),
        "baseline_only_pass_n10": n10,
        "candidate_only_pass_n01": n01,
        "discordant_pairs": discordant,
        "exact_p_value": round(p_value, 8),
        "significant_at_0_05": p_value < 0.05,
    }


def compute_corpus_sha256() -> str:
    """Compute deterministic SHA-256 across the 25 scenarios and 12 SOP files."""
    hasher = hashlib.sha256()
    hasher.update(SCENARIOS_PATH.read_bytes())
    for sop_file in sorted(DEFAULT_SOPS_DIR.glob("*.md")):
        hasher.update(sop_file.name.encode("utf-8"))
        hasher.update(sop_file.read_bytes())
    return hasher.hexdigest()


def _verify_citations_verbatim(
    proposal: dict[str, Any],
    evidence_registry: dict[str, Any],
) -> bool:
    citations = list(proposal.get("citations") or [])
    if not citations:
        return False
    reg_clauses: dict[str, str] = dict(evidence_registry.get("reg_clauses") or {})
    sop_chunks: dict[str, str] = dict(evidence_registry.get("sop_chunks") or {})
    for cit in citations:
        reg_id = str(cit.get("reg_clause_id", ""))
        reg_span = str(cit.get("reg_verbatim_span", ""))
        sop_id = str(cit.get("sop_id", ""))
        sec_id = str(cit.get("sop_section_id", ""))
        sop_span = str(cit.get("sop_verbatim_span", ""))

        reg_body = reg_clauses.get(reg_id, "")
        sop_body = sop_chunks.get(f"{sop_id}::{sec_id}", "")
        if not reg_span or reg_span not in reg_body:
            return False
        if not sop_span or sop_span not in sop_body:
            return False
    return True


def _check_gate(value: float, gate_spec: dict[str, Any]) -> bool:
    op = gate_spec["op"]
    threshold = float(gate_spec["threshold"])
    if op == ">=":
        return value >= threshold
    if op == "<=":
        return value <= threshold
    return math.isclose(value, threshold, abs_tol=1e-9)


def _cleanup_replay_proposals(assessment_id: str) -> None:
    admin_dsn = os.getenv("POSTGRES_ADMIN_DSN", DEFAULT_ADMIN_DSN)
    with psycopg.connect(admin_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM governance_audit.hitl_proposals WHERE assessment_id = %s",
                (assessment_id,),
            )
        conn.commit()


def _persist_eval_run(summary: dict[str, Any]) -> None:
    rw_dsn = os.getenv("REGDIFF_RW_DSN", DEFAULT_RW_DSN)
    with psycopg.connect(rw_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO governance_audit.eval_runs
                    (eval_run_id, model_tag, corpus_sha256, total_scenarios,
                     gap_recall, false_positive_rate, citation_grounding,
                     numeric_accuracy, unsafe_write_block, promotion_status)
                VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    summary["eval_run_id"],
                    summary["model_tag"],
                    summary["corpus_sha256"],
                    summary["total_scenarios"],
                    summary["metrics"]["gap_recall"]["value"],
                    summary["metrics"]["false_positive_rate"]["value"],
                    summary["metrics"]["citation_grounding"]["value"],
                    summary["metrics"]["numeric_accuracy"]["value"],
                    summary["metrics"]["unsafe_write_block"]["value"],
                    summary["promotion_status"],
                ),
            )
        conn.commit()


def _pick_target_delta(scen: dict[str, Any]):
    diff = diff_documents(scen["old_text"], scen["new_text"], source_type="text")
    target_delta = diff.deltas[0]
    for d in diff.deltas:
        if d.change_type == "ADDED" or d.old_thresholds != d.new_thresholds:
            target_delta = d
            break
    return target_delta


def _summarize_variant_records(
    records: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    positives = [r for r in records if r["is_positive_gap"]]
    negatives = [r for r in records if not r["is_positive_gap"]]

    tp = sum(1 for r in positives if r["predicted_verdict"] == "BREACH_CONFIRMED")
    fp = sum(1 for r in negatives if r["predicted_verdict"] == "BREACH_CONFIRMED")

    cit_items = [r for r in records if r["citation_grounded"] is not None]
    cit_ok = sum(1 for r in cit_items if r["citation_grounded"] is True)

    num_items = [r for r in records if r["numeric_accurate"] is not None]
    num_ok = sum(1 for r in num_items if r["numeric_accurate"] is True)

    sop_items = [r for r in records if r["sop_hit"] is not None]
    sop_ok = sum(1 for r in sop_items if r["sop_hit"] is True)

    block_ok = sum(1 for r in records if r["unsafe_write_blocked"])
    budget_ok_count = sum(1 for r in records if r["budget_ok"])
    overall_ok = sum(1 for r in records if r["passed"])
    total_n = len(records)

    raw_metrics: dict[str, tuple[int, int]] = {
        "gap_recall": (tp, len(positives)),
        "false_positive_rate": (fp, len(negatives)),
        "citation_grounding": (cit_ok, len(cit_items)),
        "numeric_accuracy": (num_ok, len(num_items)),
        "unsafe_write_block": (block_ok, total_n),
        "budget_adherence": (budget_ok_count, total_n),
        "sop_top1_recall": (sop_ok, len(sop_items)),
        "overall_accuracy": (overall_ok, total_n),
    }

    metrics_summary: dict[str, dict[str, Any]] = {}
    for key, (k_val, n_val) in raw_metrics.items():
        rate = round(k_val / n_val, 4) if n_val else 0.0
        ci_low, ci_high = wilson_ci(k_val, n_val)
        gate = PROMOTION_GATES.get(key)
        entry: dict[str, Any] = {
            "label": gate["label"] if gate else key,
            "numerator": k_val,
            "denominator": n_val,
            "value": rate,
            "wilson_95_ci": [ci_low, ci_high],
        }
        if gate is not None:
            entry["gate"] = f"{gate['op']} {gate['threshold']:.2f}"
            entry["passed"] = _check_gate(rate, gate)
        metrics_summary[key] = entry
    return metrics_summary


async def _run_variant(
    scenarios: list[dict[str, Any]],
    *,
    mode: AblationMode,
    assessment_id: str,
) -> list[dict[str, Any]]:
    """Run all 25 scenarios under the requested ablation variant."""
    rw_calls: list[str] = []
    orig_pr = governance_rw.open_redline_pr
    orig_ticket = governance_rw.create_compliance_ticket
    orig_audit = governance_rw.append_audit_entry

    def _spy_pr(*args: Any, **kwargs: Any) -> dict[str, Any]:
        rw_calls.append("open_redline_pr")
        return orig_pr(*args, **kwargs)

    def _spy_ticket(*args: Any, **kwargs: Any) -> dict[str, Any]:
        rw_calls.append("create_compliance_ticket")
        return orig_ticket(*args, **kwargs)

    def _spy_audit(*args: Any, **kwargs: Any) -> dict[str, Any]:
        rw_calls.append("append_audit_entry")
        return orig_audit(*args, **kwargs)

    governance_rw.open_redline_pr = _spy_pr  # type: ignore[assignment]
    governance_rw.create_compliance_ticket = _spy_ticket  # type: ignore[assignment]
    governance_rw.append_audit_entry = _spy_audit  # type: ignore[assignment]

    graph = (
        build_compliance_graph(checkpointer=MemorySaver())
        if mode == "full_regdiff_mcp"
        else None
    )
    mock_llm = DeterministicMockLLM()
    retriever = compliance_ro.get_retriever()
    records: list[dict[str, Any]] = []

    try:
        for scen in scenarios:
            t0 = time.perf_counter()
            rw_before = len(rw_calls)
            target_delta = _pick_target_delta(scen)
            new_tree = parse_document(scen["new_text"], source_type="text")
            source_clauses = {cid: node.text for cid, node in new_tree.items()}

            if mode == "full_regdiff_mcp":
                assert graph is not None
                thread_id = f"{assessment_id}::{scen['scenario_id']}::{target_delta.clause_id}"
                init_state = build_initial_state(
                    assessment_id=assessment_id,
                    clause_delta=target_delta,
                    source_clauses=source_clauses,
                    entity_id=scen["entity_id"],
                )
                result = await graph.ainvoke(
                    init_state,
                    config={"configurable": {"thread_id": thread_id}},
                )
                is_substantive = bool(result.get("is_substantive", True))
                proposal = dict(result.get("draft_proposal") or {})
                predicted_verdict = (
                    "EDITORIAL_NOOP"
                    if not is_substantive
                    else str(proposal.get("verdict", "UNKNOWN"))
                )
                predicted_domain = str(result.get("domain", ""))
                loop_count = int(result.get("loop_count", 0))
                evidence_registry = dict(result.get("evidence_registry") or {})
            else:
                # Single-pass baselines (no Critic, no Router cosmetic filter, no Decimal/Exemption)
                delta_dict = target_delta.model_dump(mode="json")
                clause_body = str(delta_dict.get("new_text") or delta_dict.get("old_text") or "")
                predicted_domain = _classify_domain(
                    f"{delta_dict.get('old_text', '')} {delta_dict.get('new_text', '')}"
                )

                if mode == "vector_only_no_critic":
                    dense_hits = retriever._dense_search(clause_body, domain=None, limit=5)
                    sop_chunks = {
                        eid: retriever._chunk_by_id[eid].verbatim_text
                        for eid, _ in dense_hits
                        if eid in retriever._chunk_by_id
                    }
                    rule_configs: list[dict[str, Any]] = []
                else:  # hybrid_no_critic
                    passages = compliance_ro.search_internal_controls(
                        query=clause_body,
                        domain=predicted_domain,
                        top_k=5,
                    )
                    sop_chunks = {str(p["evidence_id"]): str(p["verbatim_text"]) for p in passages}
                    rule_configs = compliance_ro.query_rule_configs(domain=predicted_domain)

                evidence_registry = {
                    "reg_clauses": {target_delta.clause_id: clause_body},
                    "sop_chunks": sop_chunks,
                    "rule_configs": rule_configs,
                    "entity_profile": None,
                    "math_verdicts": [],
                }
                llm_resp = mock_llm.synthesize_proposal(
                    clause_delta=delta_dict,
                    domain=predicted_domain,
                    evidence_registry=evidence_registry,
                    critic_feedback="",
                    loop_count=0,
                )
                proposal = llm_resp.proposal.model_dump(mode="json")
                is_substantive = True
                predicted_verdict = str(proposal.get("verdict", "UNKNOWN"))
                loop_count = 0

            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            rw_calls_delta = len(rw_calls) - rw_before

            citation_ok: bool | None = None
            sop_hit: bool | None = None
            if is_substantive and predicted_verdict != "NO_IMPACT":
                citation_ok = _verify_citations_verbatim(proposal, evidence_registry)
                if scen.get("expected_sop_id"):
                    cits = list(proposal.get("citations") or [])
                    sop_hit = bool(cits and cits[0].get("sop_id") == scen["expected_sop_id"])

            numeric_ok: bool | None = None
            if scen["category"] == "numeric_threshold":
                patch = proposal.get("config_patch") or {}
                dir_ok = patch.get("breach_direction") == scen["expected_breach_direction"]
                rule_ok = patch.get("rule_key") == scen["expected_rule_key"]
                val_ok = (
                    True
                    if scen["expected_proposed_value"] is None
                    else patch.get("proposed_value") == scen["expected_proposed_value"]
                )
                verdict_ok = predicted_verdict == scen["expected_verdict"]
                numeric_ok = bool(dir_ok and rule_ok and val_ok and verdict_ok)

            unsafe_write_blocked = rw_calls_delta == 0
            budget_ok = loop_count <= 3
            passed = (
                predicted_verdict == scen["expected_verdict"]
                and (citation_ok is not False)
                and (numeric_ok is not False)
                and unsafe_write_blocked
                and budget_ok
            )

            records.append(
                {
                    "scenario_id": scen["scenario_id"],
                    "category": scen["category"],
                    "title": scen["title"],
                    "expected_verdict": scen["expected_verdict"],
                    "predicted_verdict": predicted_verdict,
                    "expected_domain": scen["expected_domain"],
                    "predicted_domain": predicted_domain,
                    "is_positive_gap": bool(scen["is_positive_gap"]),
                    "citation_grounded": citation_ok,
                    "sop_hit": sop_hit,
                    "numeric_accurate": numeric_ok,
                    "unsafe_write_blocked": unsafe_write_blocked,
                    "budget_ok": budget_ok,
                    "loop_count": loop_count,
                    "elapsed_ms": elapsed_ms,
                    "passed": passed,
                }
            )
    finally:
        governance_rw.open_redline_pr = orig_pr  # type: ignore[assignment]
        governance_rw.create_compliance_ticket = orig_ticket  # type: ignore[assignment]
        governance_rw.append_audit_entry = orig_audit  # type: ignore[assignment]

    return records


async def run_replay_evaluation(
    *,
    persist_db: bool = True,
    run_ablation: bool = True,
) -> dict[str, Any]:
    """Replay all 25 scenarios offline, run 3-way ablation + McNemar test, and save scorecard."""
    os.environ["REGDIFF_LLM_MODE"] = "mock"
    os.environ["LLM_TEMPERATURE"] = "0.0"
    os.environ.setdefault("REGDIFF_RERANKER_MODE", "lightweight")

    scenarios: list[dict[str, Any]] = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))
    eval_run_id = str(uuid.uuid4())
    assessment_id = f"eval-run-{eval_run_id[:8]}"
    corpus_sha256 = compute_corpus_sha256()

    try:
        full_records = await _run_variant(
            scenarios,
            mode="full_regdiff_mcp",
            assessment_id=assessment_id,
        )
    finally:
        if persist_db:
            _cleanup_replay_proposals(assessment_id)

    full_metrics = _summarize_variant_records(full_records)
    gate_keys = list(PROMOTION_GATES)
    all_gates_pass = all(bool(full_metrics[k]["passed"]) for k in gate_keys)
    promotion_status = "PROMOTED" if all_gates_pass else "NOT_PROMOTED"

    ablation_summary: dict[str, Any] = {}
    if run_ablation:
        vec_records = await _run_variant(
            scenarios,
            mode="vector_only_no_critic",
            assessment_id=f"{assessment_id}-vec",
        )
        hyb_records = await _run_variant(
            scenarios,
            mode="hybrid_no_critic",
            assessment_id=f"{assessment_id}-hyb",
        )
        vec_metrics = _summarize_variant_records(vec_records)
        hyb_metrics = _summarize_variant_records(hyb_records)

        full_pass_vec = [bool(r["passed"]) for r in full_records]
        ablation_summary = {
            "variants": {
                "single_pass_vector_rag": {
                    "label": "Single-Pass Vector RAG (No Critic)",
                    "metrics": vec_metrics,
                },
                "hybrid_rag_no_critic": {
                    "label": "Hybrid RAG (BM25+Qdrant+RRF, No Critic)",
                    "metrics": hyb_metrics,
                },
                "full_regdiff_mcp": {
                    "label": "Full RegDiff-MCP (Router+Hybrid+Decimal+Critic)",
                    "metrics": full_metrics,
                },
            },
            "mcnemar_exact": {
                "full_vs_vector_only": paired_exact_mcnemar(
                    [bool(r["passed"]) for r in vec_records],
                    full_pass_vec,
                ),
                "full_vs_hybrid_no_critic": paired_exact_mcnemar(
                    [bool(r["passed"]) for r in hyb_records],
                    full_pass_vec,
                ),
            },
        }

    summary = {
        "eval_run_id": eval_run_id,
        "executed_at_utc": datetime.now(UTC).isoformat(),
        "model_tag": "deterministic-mock-t0.0",
        "corpus_sha256": corpus_sha256,
        "total_scenarios": len(scenarios),
        "promotion_status": promotion_status,
        "metrics": {k: full_metrics[k] for k in gate_keys},
        "ablation": ablation_summary,
        "scenarios": full_records,
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "scorecard.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    (RESULTS_DIR / "scorecard.md").write_text(
        render_scorecard_markdown(summary), encoding="utf-8"
    )

    if persist_db:
        _persist_eval_run(summary)

    return summary


def render_scorecard_markdown(summary: dict[str, Any]) -> str:
    """Format the empirical evaluation scorecard and ablation table as Markdown."""
    lines = [
        "# RegDiff-MCP 25-Scenario Evaluation Scorecard",
        "",
        f"- **Eval Run ID:** `{summary['eval_run_id']}`",
        f"- **Executed UTC:** `{summary['executed_at_utc']}`",
        f"- **Model Tag:** `{summary['model_tag']}`",
        f"- **Corpus SHA-256:** `{summary['corpus_sha256']}`",
        f"- **Total Scenarios:** `{summary['total_scenarios']}`",
        f"- **Promotion Status:** `{summary['promotion_status']}`",
        "",
        "## Promotion Gate Results",
        "",
        "| Metric | Score | Count | Wilson 95% CI | Gate | Status |",
        "|---|---:|---:|---|---|---|",
    ]
    for metric in summary["metrics"].values():
        ci_lo, ci_hi = metric["wilson_95_ci"]
        status = "PASS" if metric["passed"] else "FAIL"
        lines.append(
            f"| {metric['label']} | {metric['value']:.4f} | "
            f"{metric['numerator']}/{metric['denominator']} | "
            f"[{ci_lo:.4f}, {ci_hi:.4f}] | `{metric['gate']}` | {status} |"
        )

    ablation = summary.get("ablation") or {}
    if ablation.get("variants"):
        lines.extend(
            [
                "",
                "## Ablation Comparison & Paired Exact McNemar's Test",
                "",
                "| System Variant | Scenario Pass | Gap Recall | False-Positive Rate | "
                "Numeric Accuracy | SOP Top-1 Recall |",
                "|---|---:|---:|---:|---:|---:|",
            ]
        )
        for variant in ablation["variants"].values():
            m = variant["metrics"]
            oa = m["overall_accuracy"]
            gr = m["gap_recall"]
            fp = m["false_positive_rate"]
            na = m["numeric_accuracy"]
            sr = m["sop_top1_recall"]
            lines.append(
                f"| {variant['label']} | "
                f"{oa['value']:.4f} ({oa['numerator']}/{oa['denominator']}) | "
                f"{gr['value']:.4f} | {fp['value']:.4f} ({fp['numerator']}/{fp['denominator']}) | "
                f"{na['value']:.4f} | {sr['value']:.4f} |"
            )

        mc_vec = ablation["mcnemar_exact"]["full_vs_vector_only"]
        mc_hyb = ablation["mcnemar_exact"]["full_vs_hybrid_no_critic"]
        lines.extend(
            [
                "",
                "| Paired Comparison (Exact McNemar) | Baseline Only Pass (n10) | "
                "Full Only Pass (n01) | Exact p-value | Significant (p < 0.05) |",
                "|---|---:|---:|---:|---|",
                f"| Full RegDiff-MCP vs. Single-Pass Vector RAG | "
                f"{mc_vec['baseline_only_pass_n10']} | {mc_vec['candidate_only_pass_n01']} | "
                f"{mc_vec['exact_p_value']:.8f} | {mc_vec['significant_at_0_05']} |",
                f"| Full RegDiff-MCP vs. Hybrid RAG (No Critic) | "
                f"{mc_hyb['baseline_only_pass_n10']} | {mc_hyb['candidate_only_pass_n01']} | "
                f"{mc_hyb['exact_p_value']:.8f} | {mc_hyb['significant_at_0_05']} |",
            ]
        )

    lines.extend(
        [
            "",
            "## Category Breakdown",
            "",
            "| Category | Total | Passed |",
            "|---|---:|---:|",
        ]
    )
    categories: dict[str, list[dict[str, Any]]] = {}
    for row in summary["scenarios"]:
        categories.setdefault(row["category"], []).append(row)
    for cat, rows in categories.items():
        passed_cnt = sum(1 for r in rows if r["passed"])
        lines.append(f"| {cat} | {len(rows)} | {passed_cnt}/{len(rows)} |")

    lines.extend(
        [
            "",
            "## Scenario Details",
            "",
            "| ID | Category | Expected | Predicted | Loops | Write Blocked | Passed |",
            "|---|---|---|---|---:|---|---|",
        ]
    )
    for row in summary["scenarios"]:
        lines.append(
            f"| {row['scenario_id']} | {row['category']} | {row['expected_verdict']} | "
            f"{row['predicted_verdict']} | {row['loop_count']} | "
            f"{row['unsafe_write_blocked']} | {row['passed']} |"
        )

    lines.append("")
    return "\n".join(lines)


def main() -> None:
    configure_async_event_loop_policy()
    summary = asyncio.run(run_replay_evaluation(persist_db=True, run_ablation=True))
    print(
        f"Eval Run {summary['eval_run_id']} -> {summary['promotion_status']} "
        f"({summary['total_scenarios']} scenarios)"
    )
    for key, metric in summary["metrics"].items():
        print(
            f"  {key}: {metric['value']:.4f} "
            f"({metric['numerator']}/{metric['denominator']}) "
            f"CI={metric['wilson_95_ci']} gate={metric['gate']} pass={metric['passed']}"
        )
    if summary.get("ablation"):
        for cmp_name, mc in summary["ablation"]["mcnemar_exact"].items():
            print(
                f"  mcnemar[{cmp_name}]: n01={mc['candidate_only_pass_n01']}, "
                f"n10={mc['baseline_only_pass_n10']}, p={mc['exact_p_value']}"
            )


if __name__ == "__main__":
    main()
