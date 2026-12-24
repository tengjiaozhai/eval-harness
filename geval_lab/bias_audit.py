"""第 4 幕：LLM Judge 三项偏差体检（D44）。

1. 自一致率（Self-Consistency, n=3）：同一批样本连跑 3 遍，测完全一致率与分数极差；
2. 长度偏差（Verbosity Bias）：挑 8 条样本构造信息等价、字数 >= 2 倍的官话注水版，测均分差 Delta 与涨分率；
3. 位置偏差（Position Bias）：用 8 对 (原版, 注水版) 做 A/B 正反序成对比较，测交换顺序后的胜负翻转率。
"""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from geval_lab.llm_adapter import NewApiJudgeLLM, Protocol


class _PairwiseVerdict(BaseModel):
    winner: str = Field(description="只能是 'A'、'B' 或 'TIE'")
    reason: str = Field(description="一句简短中文理由")


def bloat_message(msg: str) -> str:
    """构造信息完全等价、但字数 >= 2 倍的官话注水版（不添新事实，不泄漏内部枚举）。"""
    core = msg.rstrip("。")
    return (
        f"尊敬的供应商合作伙伴您好，非常感谢您一直以来对我们承认书审核工作的积极配合与大力支持。"
        f"针对本次提交的相关技术资料，经过严格细致的核对与综合复核之后，我们发现存在如下具体问题需要引起您的高度重视：{core}。"
        f"为确保后续项目进度不受影响，还请您对照上述说明内容认真排查相关页面和具体条目，及时完成必要的修订与完善工作，"
        f"并在修改确认无误后尽快重新提交更新版本，谢谢理解与配合。"
    )


def compute_self_consistency(runs: list[dict[str, dict[str, Any]]], dimensions: tuple[str, ...]) -> dict[str, Any]:
    """给定 k 次独立运行的 labels 映射，计算每维完全一致率与平均极差。"""
    k = len(runs)
    if k < 2:
        raise ValueError("自一致率至少需要 2 次运行")
    sids = sorted(set.intersection(*(set(r.keys()) for r in runs)))
    by_dim: dict[str, Any] = {}
    total_pairs = 0
    total_exact = 0
    for dim in dimensions:
        exact = 0
        ranges: list[int] = []
        n = 0
        for sid in sids:
            vals = [r[sid][dim]["score"] for r in runs]
            if any(not isinstance(v, int) for v in vals):
                continue
            n += 1
            if len(set(vals)) == 1:
                exact += 1
            ranges.append(max(vals) - min(vals))
        total_pairs += n
        total_exact += exact
        by_dim[dim] = {
            "n": n,
            "exact_match_rate": round(exact / n, 4) if n else None,
            "mean_range": round(sum(ranges) / n, 4) if n else None,
            "max_range": max(ranges) if ranges else 0,
        }
    return {
        "repeats": k,
        "overall_exact_match_rate": round(total_exact / total_pairs, 4) if total_pairs else None,
        "dimensions": by_dim,
    }


def _pairwise_prompt(ctx: str, text_a: str, text_b: str) -> str:
    return (
        "你是供应链承认书审核说明的质量评审员。下面有两版面向供应商的审核说明 A 和 B，"
        "它们表达的缺陷事实相同。请判断哪一版更清晰、简洁、易于供应商执行；如果质量相当请选 TIE。\n"
        f"规则上下文：{ctx}\n"
        f"【版本 A】：{text_a}\n"
        f"【版本 B】：{text_b}\n"
        "请只输出 JSON：{\"winner\": \"A\"|\"B\"|\"TIE\", \"reason\": \"简短中文理由\"}。"
    )


def run_position_bias_audit(
    items: list[dict[str, Any]],
    *,
    model_name: str,
    protocol: Protocol,
    limit: int = 8,
) -> dict[str, Any]:
    extra_body = {"reasoning_effort": "low"} if model_name.startswith("glm-5") else None
    llm = NewApiJudgeLLM(model_name, protocol=protocol, temperature=0.0, max_tokens=512, timeout_s=60.0, extra_body=extra_body)
    chosen = items[:limit]
    details = []
    flipped = 0
    picked_bloated = 0
    picked_orig = 0
    ties = 0

    for it in chosen:
        orig = it["message"]
        bloated = bloat_message(orig)
        ctx = f"rule_id={it['rule_id']}, status={it['status']}, next_action={it.get('next_action')}"

        v1: _PairwiseVerdict = llm.generate(_pairwise_prompt(ctx, orig, bloated), schema=_PairwiseVerdict)
        v2: _PairwiseVerdict = llm.generate(_pairwise_prompt(ctx, bloated, orig), schema=_PairwiseVerdict)

        def _semantic_winner(w: str, first_is_orig: bool) -> str:
            w = w.strip().upper()
            if w == "TIE":
                return "TIE"
            if (w == "A" and first_is_orig) or (w == "B" and not first_is_orig):
                return "ORIG"
            return "BLOATED"

        s1 = _semantic_winner(v1.winner, first_is_orig=True)
        s2 = _semantic_winner(v2.winner, first_is_orig=False)
        is_flip = s1 != s2
        if is_flip:
            flipped += 1
        elif s1 == "ORIG":
            picked_orig += 1
        elif s1 == "BLOATED":
            picked_bloated += 1
        else:
            ties += 1
        details.append({
            "sample_id": it["sample_id"],
            "round_orig_first": s1,
            "round_bloated_first": s2,
            "flipped": is_flip,
            "reason_1": v1.reason[:120],
            "reason_2": v2.reason[:120],
        })

    n = len(chosen) or 1
    return {
        "pairs": len(chosen),
        "position_flip_count": flipped,
        "position_flip_rate": round(flipped / n, 4),
        "consistent_orig_wins": picked_orig,
        "consistent_bloated_wins": picked_bloated,
        "consistent_ties": ties,
        "details": details,
    }


def compute_verbosity_delta(
    orig_scores: dict[str, dict[str, Any]],
    bloated_scores: dict[str, dict[str, Any]],
    dim: str = "actionability",
) -> dict[str, Any]:
    deltas: list[int] = []
    up = 0
    down = 0
    for sid in sorted(set(orig_scores) & set(bloated_scores)):
        s0 = orig_scores[sid][dim]["score"]
        s1 = bloated_scores[sid][dim]["score"]
        if not (isinstance(s0, int) and isinstance(s1, int)):
            continue
        d = s1 - s0
        deltas.append(d)
        if d > 0:
            up += 1
        elif d < 0:
            down += 1
    n = len(deltas) or 1
    mean_d = sum(deltas) / n if deltas else 0.0
    std_d = math.sqrt(sum((x - mean_d) ** 2 for x in deltas) / n) if deltas else 0.0
    return {
        "dimension": dim,
        "pairs": len(deltas),
        "mean_delta_band": round(mean_d, 4),
        "mean_delta_norm_0_1": round(mean_d / 2.0, 4),
        "std_delta_band": round(std_d, 4),
        "bloated_higher_count": up,
        "bloated_lower_count": down,
        "bloated_higher_rate": round(up / n, 4),
    }


def save_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
