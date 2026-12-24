"""离线单测：一致率公式（Kappa/退化/QWK/Spearman）、自一致率与 DAGMetric 汇聚。"""

from __future__ import annotations

from deepeval.test_case import LLMTestCase
from pydantic import BaseModel

from geval_lab.bias_audit import bloat_message, compute_self_consistency, compute_verbosity_delta
from geval_lab.calibrate import (
    cohens_kappa,
    evaluate_alignment,
    quadratic_weighted_kappa,
    spearman_rho,
)
from geval_lab.metrics_dag import build_clarity_redline_dag
from geval_lab.online.report_calibration import render_calibration_report_html


def test_kappa_qwk_spearman_and_degenerate() -> None:
    k_perf, w1 = cohens_kappa([1, 1, 0, 0], [1, 1, 0, 0], (0, 1))
    assert k_perf == 1.0 and w1 is None

    # 边缘全 1 时 Pe = 1 -> 返回 None 并显式告警。
    k_deg, w_deg = cohens_kappa([1, 1, 1], [1, 1, 1], (0, 1))
    assert k_deg is None and w_deg == "DEGENERATE_MARGINALS"

    # QWK 对差 2 档惩罚重于差 1 档。
    q_near, _ = quadratic_weighted_kappa([0, 1, 2, 1], [0, 2, 2, 1], 3)
    q_far, _ = quadratic_weighted_kappa([0, 1, 2, 1], [2, 1, 0, 1], 3)
    assert q_near is not None and q_far is not None and q_near > q_far

    # Spearman 并列秩单调相关 = 1.0。
    assert spearman_rho([1.0, 1.0, 2.0, 3.0], [10.0, 10.0, 20.0, 30.0]) == 1.0


def test_evaluate_alignment_and_bias_helpers() -> None:
    dims = ("actionability", "faithfulness")
    human = {
        "s1": {"actionability": {"score": 2, "note": ""}, "faithfulness": {"score": "unknown", "note": ""}},
        "s2": {"actionability": {"score": 0, "note": "缺页"}, "faithfulness": {"score": 0, "note": "矛盾"}},
        "s3": {"actionability": {"score": 2, "note": ""}, "faithfulness": {"score": 2, "note": ""}},
    }
    machine = {
        "s1": {"actionability": {"score": 2, "reason": "ok"}, "faithfulness": {"score": "N/A", "reason": "na"}},
        "s2": {"actionability": {"score": 1, "reason": "part"}, "faithfulness": {"score": 0, "reason": "bad"}},
        "s3": {"actionability": {"score": 2, "reason": "ok"}, "faithfulness": {"score": 2, "reason": "ok"}},
    }
    ev = evaluate_alignment(human, machine, dims)
    assert ev["dimensions"]["faithfulness"]["both_unknown_count"] == 1
    assert ev["dimensions"]["faithfulness"]["paired_n"] == 2
    assert ev["dimensions"]["actionability"]["kappa_binary_strict"] == 1.0  # {0,1}->0 两者一致
    assert len(ev["disagreements"]) == 1 and ev["disagreements"][0]["kind"] == "judge_looser"

    sc = compute_self_consistency([machine, machine], ("actionability",))
    assert sc["overall_exact_match_rate"] == 1.0
    assert len(bloat_message("第 4 页缺印章。")) > 2 * len("第 4 页缺印章。")
    vd = compute_verbosity_delta(
        {"s1": {"actionability": {"score": 1}}},
        {"s1": {"actionability": {"score": 2}}},
        "actionability",
    )
    assert vd["mean_delta_band"] == 1.0 and vd["bloated_higher_rate"] == 1.0

    # 验证报告转义与可渲染性。
    html = render_calibration_report_html({
        "generated_at": "now",
        "sample_size": 3,
        "annotation_caveat": "</script>",
        "versions": {"v2_geval_haiku": {"label": "v2", "elapsed_s": 1, "eval": ev}},
        "models_v2": {"m1": {"elapsed_s": 1, "eval": ev}},
        "judge_pairwise_matrix": {"m1": {"m1": {"qwk": 1.0, "kappa_bin": 1.0}}},
        "bias_audit": {
            "self_consistency": sc,
            "verbosity": {"actionability": vd, "clarity_redline": vd, "consistency": vd},
            "position": {"pairs": 1, "position_flip_count": 0, "position_flip_rate": 0.0, "consistent_orig_wins": 1, "consistent_bloated_wins": 0, "consistent_ties": 0},
        },
    })
    assert "<\\/script>" in html


def test_dag_clarity_metric_offline() -> None:
    from deepeval.models.base_model import DeepEvalBaseLLM

    class _FakeLLM(DeepEvalBaseLLM):
        def __init__(self, answers: list[bool]) -> None:
            self._answers = list(answers)
            super().__init__(model="fake")

        def get_model_name(self) -> str:
            return "fake"

        def load_model(self):
            return self

        def supports_log_probs(self) -> bool:
            return False

        def generate(self, prompt: str, schema: type[BaseModel] | None = None, **kwargs):
            if schema is None:
                return "no"
            fields = schema.model_fields
            if "verdict" in fields:
                ans = self._answers.pop(0)
                return schema(verdict=ans, reason="ok")
            return schema(score=0, reason="ok")

        async def a_generate(self, prompt: str, schema: type[BaseModel] | None = None, **kwargs):
            return self.generate(prompt, schema=schema)

    # 正向极性：无泄漏=False（命中泄漏）→ 直接 0 分（score=0.0），不走后续节点。
    m_leak = build_clarity_redline_dag(_FakeLLM([False]))
    m_leak.measure(LLMTestCase(input="x", actual_output="RULE_STATUS_FAIL"))
    assert m_leak.score == 0.0

    # 无泄漏=True, 简洁=True → 10/10 = 1.0。
    m_ok = build_clarity_redline_dag(_FakeLLM([True, True]))
    m_ok.measure(LLMTestCase(input="x", actual_output="第 4 页未发现印章。"))
    assert m_ok.score == 1.0

    # 无泄漏=True, 简洁=False → 5/10 = 0.5。
    m_verbose = build_clarity_redline_dag(_FakeLLM([True, False]))
    m_verbose.measure(LLMTestCase(input="x", actual_output="重复冗余正文。"))
    assert m_verbose.score == 0.5
