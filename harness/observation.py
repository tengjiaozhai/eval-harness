"""EvalRecord：把 letter-auto 产出的 RuleObservation 包成可落盘的评测记录（D14、D65、D69a）。

这里只做序列化和组装，不做任何评分；评分在 score.py。
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from letter_auto.v2.inspection import RuleObservation
from letter_auto.v2.probe_observation import ProbeCall


def serialize_evidence(evidence: Any) -> dict[str, Any] | None:
    if evidence is None:
        return None
    dump = getattr(evidence, "model_dump", None)
    data = dump(mode="json") if callable(dump) else repr(evidence)
    return {"type": type(evidence).__name__, "data": data}


def serialize_observation(obs: RuleObservation) -> dict[str, Any]:
    return {
        "rule_id": obs.rule_id,
        "exit": obs.exit.value,
        "reason": obs.reason,
        "message": obs.message,
        "result": obs.result.model_dump(mode="json") if obs.result is not None else None,
        "evidence": serialize_evidence(obs.evidence),
    }


def build_track(
    *,
    track: str,
    expected_rule_ids: list[str],
    observations: list[RuleObservation],
    probe_calls: list[ProbeCall],
    report: Any,
    error: dict[str, Any] | None,
    elapsed_s: float,
) -> dict[str, Any]:
    """一条运行轨（production / gate_off）的记录。

    expected_rule_ids 是计划内应有观测的规则。每条恰好一条观测，比对结果记在 coverage，
    不一致说明接缝或运行有问题。崩溃、超时作为文档级事件记在 error（D43、D65）。
    """
    seen = [o.rule_id for o in observations]
    return {
        "track": track,
        "expected_rule_ids": expected_rule_ids,
        "observations": [serialize_observation(o) for o in observations],
        "probe_calls": [asdict(call) for call in probe_calls],
        "coverage": {
            "missing": sorted(set(expected_rule_ids) - set(seen)),
            "unexpected": sorted(set(seen) - set(expected_rule_ids)),
            "duplicated": sorted({r for r in seen if seen.count(r) > 1}),
        },
        "report": report.model_dump(mode="json") if report is not None else None,
        "error": error,
        "elapsed_s": round(elapsed_s, 1),
    }
