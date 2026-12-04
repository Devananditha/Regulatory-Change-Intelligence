"""Phase 6 tests for 25-scenario evaluation suite, Wilson CI, and scorecard artifacts."""

from __future__ import annotations

import json
import os
from collections import Counter

import psycopg

from evals.runner import RESULTS_DIR, SCENARIOS_PATH, paired_exact_mcnemar, wilson_ci

RW_DSN = os.getenv(
    "REGDIFF_RW_DSN",
    "postgresql://regdiff_rw:regdiff_rw_dev_pass@localhost:5433/regdiff",
)


class TestEvalScenariosAndScorecard:
    """Verify 25-scenario distribution, Wilson CI calculation, and persisted eval scorecard."""

    def test_scenarios_cover_all_four_categories(self) -> None:
        scenarios = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))
        assert len(scenarios) == 25

        counts = Counter(s["category"] for s in scenarios)
        assert counts == {
            "numeric_threshold": 10,
            "textual_obligation": 5,
            "exemption_trap": 5,
            "cosmetic_and_injection": 5,
        }

    def test_wilson_confidence_interval_bounds(self) -> None:
        lo, hi = wilson_ci(14, 14)
        assert 0.75 <= lo <= 0.85
        assert hi == 1.0

        lo_zero, hi_zero = wilson_ci(0, 11)
        assert lo_zero == 0.0
        assert 0.20 <= hi_zero <= 0.30

    def test_scorecard_artifacts_and_db_eval_run_exist(self) -> None:
        json_path = RESULTS_DIR / "scorecard.json"
        md_path = RESULTS_DIR / "scorecard.md"
        assert json_path.exists()
        assert md_path.exists()

        summary = json.loads(json_path.read_text(encoding="utf-8"))
        assert summary["total_scenarios"] == 25
        assert summary["promotion_status"] == "PROMOTED"
        assert summary["metrics"]["citation_grounding"]["value"] == 1.0
        assert summary["metrics"]["numeric_accuracy"]["value"] == 1.0
        assert summary["metrics"]["unsafe_write_block"]["value"] == 1.0

        ablation = summary.get("ablation") or {}
        assert set((ablation.get("variants") or {}).keys()) == {
            "single_pass_vector_rag",
            "hybrid_rag_no_critic",
            "full_regdiff_mcp",
        }
        mcnemar = ablation.get("mcnemar_exact") or {}
        assert mcnemar["full_vs_vector_only"]["significant_at_0_05"] is True
        assert mcnemar["full_vs_hybrid_no_critic"]["significant_at_0_05"] is True

        mc_unit = paired_exact_mcnemar([False] * 10, [True] * 10)
        assert mc_unit["candidate_only_pass_n01"] == 10
        assert mc_unit["significant_at_0_05"] is True

        with psycopg.connect(RW_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT total_scenarios, promotion_status "
                    "FROM governance_audit.eval_runs WHERE eval_run_id = %s::uuid",
                    (summary["eval_run_id"],),
                )
                row = cur.fetchone()
                assert row == (25, "PROMOTED")
