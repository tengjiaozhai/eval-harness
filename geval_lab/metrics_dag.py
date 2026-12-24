"""online-v3 对照：基于 DeepEval DAGMetric 的四维二元判断树裁判。

把每维的主观评分拆成 2–3 个极窄的 BinaryJudgementNode（是/否），
最后用确定性 VerdictNode 汇聚为 0 / 5 / 10 分（DeepEval 归一化为 0.0 / 0.5 / 1.0 → 0 / 1 / 2 档）。
正好验证 [[wiki/concepts/评测标准对齐]] 中的「下钻 + 二元化」思路。
"""

from __future__ import annotations

from deepeval.metrics import DAGMetric
from deepeval.metrics.dag import BinaryJudgementNode, DeepAcyclicGraph, VerdictNode
from deepeval.test_case import SingleTurnParams

from geval_lab.llm_adapter import NewApiJudgeLLM


def build_actionability_dag(llm: NewApiJudgeLLM) -> DAGMetric:
    has_action = BinaryJudgementNode(
        criteria=(
            "结合 input 中的 next_action 和 actual_output，供应商是否清楚下一步该做什么？"
            "注意：如果 actual_output 说“清晰可见/布局完整”却要求重新提供清晰扫描件，回答 false。"
        ),
        evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT],
        children=[
            VerdictNode(verdict=True, score=10),
            VerdictNode(verdict=False, score=5),
        ],
        label="has_clear_action",
    )
    has_locator = BinaryJudgementNode(
        criteria=(
            "判断定位是否完整：如果 input 中 rule_scope=doc_level，不要求页码（视为 true）；"
            "如果 rule_scope=page_level，actual_output 是否明确给出出错的页码（如“第 X 页”）？"
        ),
        evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT],
        children=[
            VerdictNode(verdict=True, child=has_action),
            VerdictNode(verdict=False, score=5),
        ],
        label="has_page_or_doc_level",
    )
    has_object = BinaryJudgementNode(
        criteria=(
            "actual_output 是否指出了具体缺陷对象（如具体尺寸、行号、字段名、章节名、物料名称或报告项）？"
            "如果只复述通用规则（如“有效报告行需要至少 5 个数字”）而没指具体哪一项，回答 false。"
        ),
        evaluation_params=[SingleTurnParams.ACTUAL_OUTPUT],
        children=[
            VerdictNode(verdict=True, child=has_locator),
            VerdictNode(verdict=False, score=0),
        ],
        label="has_specific_object",
    )
    return DAGMetric(
        name="dag_actionability",
        dag=DeepAcyclicGraph(root_nodes=[has_object]),
        model=llm,
        async_mode=False,
        threshold=0.75,
        include_reason=True,
        _include_dag_suffix=False,
    )


def build_clarity_redline_dag(llm: NewApiJudgeLLM) -> DAGMetric:
    is_concise = BinaryJudgementNode(
        criteria=(
            "actual_output 正文是否简洁直述且无明显语义自相矛盾？"
            "如果机械重复同一句式 4 次以上/超过 200 字，或前半句说无法确认后半句说均清晰可见，回答 false。"
            "末尾双句号等极小标点微瑕不算问题，回答 true。"
        ),
        evaluation_params=[SingleTurnParams.ACTUAL_OUTPUT],
        children=[
            VerdictNode(verdict=True, score=10),
            VerdictNode(verdict=False, score=5),
        ],
        label="concise_and_coherent",
    )
    is_clean = BinaryJudgementNode(
        criteria=(
            "仅检查 actual_output 正文（绝不要看 input 元数据）：正文是否干净且未泄漏内部字段/枚举/报错栈/本机路径"
            "（如 RULE_STATUS_FAIL、evidence_ids、next_action=、Traceback、/Users/）？"
            "正常工业与脱敏术语（CPK、OCR、BOM、FAI、DVT1、PART_01、PROJ_01、CLIENT_A、VENDOR_01）不算泄漏。"
            "没有内部泄漏且无严重乱码回答 true；出现内部泄漏或严重乱码回答 false。"
        ),
        evaluation_params=[SingleTurnParams.ACTUAL_OUTPUT],
        children=[
            VerdictNode(verdict=True, child=is_concise),
            VerdictNode(verdict=False, score=0),
        ],
        label="is_clean_no_internal_leak",
    )
    return DAGMetric(
        name="dag_clarity_redline",
        dag=DeepAcyclicGraph(root_nodes=[is_clean]),
        model=llm,
        async_mode=False,
        threshold=0.75,
        include_reason=True,
        _include_dag_suffix=False,
    )


def build_consistency_dag(llm: NewApiJudgeLLM) -> DAGMetric:
    action_precise = BinaryJudgementNode(
        criteria=(
            "input 中的 next_action 是否精准匹配 actual_output 描述的问题？"
            "例如：只是中文词表未识别却建议 provide_clear_scan 视为 false。"
        ),
        evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT],
        children=[
            VerdictNode(verdict=True, score=10),
            VerdictNode(verdict=False, score=5),
        ],
        label="action_precise",
    )
    direct_contradiction = BinaryJudgementNode(
        criteria=(
            "actual_output 与 input 的 status / next_action 是否存在直接语义矛盾？"
            "例如：正文说“均清晰可见、布局完整”，但 status=INCONCLUSIVE 且 next_action=provide_clear_scan，回答 true。"
        ),
        evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT],
        children=[
            VerdictNode(verdict=True, score=0),
            VerdictNode(verdict=False, child=action_precise),
        ],
        label="direct_contradiction",
    )
    return DAGMetric(
        name="dag_consistency",
        dag=DeepAcyclicGraph(root_nodes=[direct_contradiction]),
        model=llm,
        async_mode=False,
        threshold=0.75,
        include_reason=True,
        _include_dag_suffix=False,
    )


def build_faithfulness_dag(llm: NewApiJudgeLLM) -> DAGMetric:
    is_truncated = BinaryJudgementNode(
        criteria=(
            "retrieval_context 中的相关证据是否包含截断标记（如 ...[truncated] / ...[trunc]）"
            "或混入了明显无关字段（如 fai_throughput），导致无法完整核对 actual_output 里的所有声明项？"
        ),
        evaluation_params=[SingleTurnParams.ACTUAL_OUTPUT, SingleTurnParams.RETRIEVAL_CONTEXT],
        children=[
            VerdictNode(verdict=True, score=5),
            VerdictNode(verdict=False, score=10),
        ],
        label="evidence_truncated_or_partial",
    )
    contradicts = BinaryJudgementNode(
        criteria=(
            "actual_output 是否与 retrieval_context 中明确可见的相关证据直接矛盾？"
            "例如：证据明确第 1 行 readability=value 且有清晰结果“试验后无异常”，却说“不可读或结果未知”；"
            "或证据明确 clear/complete/no_issue/issues=[]，却说“无法确认视觉可用性”。"
        ),
        evaluation_params=[SingleTurnParams.ACTUAL_OUTPUT, SingleTurnParams.RETRIEVAL_CONTEXT],
        children=[
            VerdictNode(verdict=True, score=0),
            VerdictNode(verdict=False, child=is_truncated),
        ],
        label="contradicts_visible_evidence",
    )
    return DAGMetric(
        name="dag_faithfulness",
        dag=DeepAcyclicGraph(root_nodes=[contradicts]),
        model=llm,
        async_mode=False,
        threshold=0.75,
        include_reason=True,
        _include_dag_suffix=False,
    )


DAG_BUILDERS = {
    "actionability": build_actionability_dag,
    "clarity_redline": build_clarity_redline_dag,
    "consistency": build_consistency_dag,
    "faithfulness": build_faithfulness_dag,
}
