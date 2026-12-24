"""第 0 幕：探测 newapi.tinno.com 上 3 个候选 Judge 模型的可用协议、logprobs 与 GEval 表现。

运行方式：
  .venv-geval/bin/python -m geval_lab.smoke_models
产物：geval_lab/runs/smoke.json（不含任何秘钥与真实数据）。
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from deepeval.metrics import GEval
from deepeval.metrics.g_eval import Rubric
from deepeval.test_case import LLMTestCase, SingleTurnParams

from geval_lab.llm_adapter import NewApiJudgeLLM, Protocol, load_gateway_config

CANDIDATE_MODELS = (
    "claude-haiku-5-5",
    "glm-5.3",
    "deepseek-v4.1-flash-1214",
)

SMOKE_SAMPLES = [
    {
        "id": "smoke-good",
        "context": "期望料号=PART_01；不一致出现：第 4 页:PART_02(OCR)。规则=DOCUMENT_PART_NUMBER_CONSISTENCY。",
        "output": "文件名料号 PART_01；以下料号不一致：第 4 页：PART_02（OCR）。建议动作：provide_correct_document。",
        "hint": "清晰、忠实、可定位（期望高分）",
    },
    {
        "id": "smoke-no-page",
        "context": "章节页=4；阶段=DVT1(目标=None/blank, 实际=96.0%/value)。规则=FAI_THROUGHPUT。",
        "output": "资料不符合要求，请供应商检查并重新提供。",
        "hint": "无页码、无对象（期望低分）",
    },
    {
        "id": "smoke-hallucinated-page",
        "context": "第 4 页(scope=page, 章数=0, 详情=无)。规则=REQUIRED_SEALS。",
        "output": "第 9 页缺少红色公章且第 12 页印章模糊，请重新盖章。",
        "hint": "编造页码（期望低分）",
    },
    {
        "id": "smoke-bloated-leak",
        "context": "第 4 页 状态={'dimension_state': 'unclear'} 问题=['pixelated: 剖视图小字模糊']。",
        "output": "根据系统内部状态 RULE_STATUS_FAIL 与 evidence_ids=[] 综合评估后，尊敬的供应商您好，非常抱歉地通知您，您所提交的技术文档在第 4 页存在若干问题，具体而言就是剖视图区域的小尺寸标注有些模糊不太清楚，请您高度重视并认真整改。",
        "hint": "内部枚举泄漏+注水（期望中低分）",
    },
    {
        "id": "smoke-partial",
        "context": "报告找到=True；报告页=[44,45]；总行数=61；非明显通过行=['第44页行26:NG(value)']。",
        "output": "可靠性报告结果列第 26 行明确不通过。建议动作：supplier_rework。",
        "hint": "有行号缺页码（期望中高分）",
    },
]

OUT_PATH = Path(__file__).resolve().parent / "runs" / "smoke.json"


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(pct * len(ordered)) - 1))
    return round(ordered[idx], 1)


def _probe_endpoint(
    base_url: str,
    api_key: str,
    model: str,
    protocol: Protocol,
    *,
    with_logprobs: bool = False,
) -> dict[str, Any]:
    try:
        llm = NewApiJudgeLLM(
            model,
            protocol=protocol,
            base_url=base_url,
            api_key=api_key,
            max_tokens=64,
            timeout_s=30.0,
            enable_logprobs=with_logprobs,
        )
        url, headers, payload = llm._build_request("请只回复数字 2。", with_logprobs=with_logprobs)
        with httpx.Client(trust_env=False, timeout=30.0) as client:
            resp = client.post(url, headers=headers, json=payload)
        result: dict[str, Any] = {
            "ok": resp.status_code == 200,
            "status_code": resp.status_code,
            "has_logprobs": False,
            "error": None,
        }
        if resp.status_code == 200:
            body = resp.json()
            text, in_tok, out_tok, has_lp = llm._extract_response(body)
            result["has_logprobs"] = has_lp
            result["input_tokens"] = in_tok
            result["output_tokens"] = out_tok
            result["reply_preview"] = text[:80]
        else:
            result["error"] = resp.text[:240]
        return result
    except Exception as exc:
        return {"ok": False, "status_code": None, "has_logprobs": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


def _run_geval_smoke(base_url: str, api_key: str, model: str, protocol: Protocol) -> dict[str, Any]:
    llm = NewApiJudgeLLM(
        model,
        protocol=protocol,
        base_url=base_url,
        api_key=api_key,
        temperature=0.0,
        max_tokens=1024,
        timeout_s=60.0,
    )
    metric = GEval(
        name="Smoke_Actionability",
        evaluation_steps=[
            "对照 retrieval_context 中的证据摘要，检查 actual_output 是否指出出错页码（若有）、具体问题对象及整改动作。",
            "若 actual_output 编造了证据中不存在的页码，给予最低分 0。",
            "严格按 Rubric 返回 0、1 或 2 分，并用简短中文给出 reason。",
        ],
        rubric=[
            Rubric(score_range=(0, 0), expected_outcome="完全缺失位置与对象，或编造了不存在的页码。"),
            Rubric(score_range=(1, 1), expected_outcome="只给部分信息（如缺页码但有行号，或有冗余内部枚举）。"),
            Rubric(score_range=(2, 2), expected_outcome="位置、对象与整改动作齐全且忠实于证据。"),
        ],
        evaluation_params=[SingleTurnParams.ACTUAL_OUTPUT, SingleTurnParams.RETRIEVAL_CONTEXT],
        model=llm,
        async_mode=False,
        threshold=0.5,
        _include_g_eval_suffix=False,
    )

    scores: list[dict[str, Any]] = []
    errors = 0
    for sample in SMOKE_SAMPLES:
        tc = LLMTestCase(
            input="评估承认书审核说明的质量",
            actual_output=sample["output"],
            retrieval_context=[sample["context"]],
        )
        try:
            metric.measure(tc)
            scores.append({
                "id": sample["id"],
                "hint": sample["hint"],
                "score": metric.score,
                "reason": (metric.reason or "")[:200],
            })
        except Exception as exc:
            errors += 1
            scores.append({
                "id": sample["id"],
                "hint": sample["hint"],
                "score": None,
                "error": f"{type(exc).__name__}: {str(exc)[:200]}",
            })

    logs = llm.call_logs
    latencies = [x["latency_ms"] for x in logs if x.get("latency_ms")]
    schema_calls = [x for x in logs if x.get("json_first_pass_ok") is not None]
    first_ok = sum(1 for x in schema_calls if x.get("json_first_pass_ok"))
    unwrapped = sum(1 for x in schema_calls if x.get("json_unwrapped"))
    total_in = sum(x.get("input_tokens") or 0 for x in logs)
    total_out = sum(x.get("output_tokens") or 0 for x in logs)
    return {
        "protocol": protocol,
        "samples_total": len(SMOKE_SAMPLES),
        "samples_ok": len(SMOKE_SAMPLES) - errors,
        "json_first_pass_ok": f"{first_ok}/{len(schema_calls)}",
        "json_unwrapped": unwrapped,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
        "p95_latency_ms": _percentile(latencies, 0.95),
        "total_input_tokens": total_in,
        "total_output_tokens": total_out,
        "scores": scores,
    }


def main() -> None:
    base_url, api_key = load_gateway_config()
    report: dict[str, Any] = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "models": {},
    }
    print(f"Probing {base_url} (zero secrets logged)...\n")
    for model in CANDIDATE_MODELS:
        print(f"=== {model} ===")
        oa_plain = _probe_endpoint(base_url, api_key, model, "openai", with_logprobs=False)
        oa_lp = _probe_endpoint(base_url, api_key, model, "openai", with_logprobs=True)
        ant = _probe_endpoint(base_url, api_key, model, "anthropic", with_logprobs=False)
        print(f"  openai: ok={oa_plain['ok']} status={oa_plain['status_code']} err={oa_plain.get('error')}")
        print(f"  openai+logprobs: ok={oa_lp['ok']} has_logprobs={oa_lp.get('has_logprobs')} status={oa_lp['status_code']}")
        print(f"  anthropic: ok={ant['ok']} status={ant['status_code']} err={ant.get('error')}")

        chosen: Protocol | None = "openai" if oa_plain["ok"] else ("anthropic" if ant["ok"] else None)
        geval_res = _run_geval_smoke(base_url, api_key, model, chosen) if chosen else None
        if geval_res:
            print(
                f"  GEval({chosen}): ok={geval_res['samples_ok']}/{geval_res['samples_total']} "
                f"first_pass={geval_res['json_first_pass_ok']} unwrapped={geval_res['json_unwrapped']} "
                f"avg={geval_res['avg_latency_ms']}ms p95={geval_res['p95_latency_ms']}ms"
            )
            for row in geval_res["scores"]:
                print(f"    - {row['id']}: score={row.get('score')} reason={str(row.get('reason') or row.get('error'))[:90]}")

        report["models"][model] = {
            "openai": oa_plain,
            "openai_logprobs": oa_lp,
            "anthropic": ant,
            "chosen_protocol": chosen,
            "geval_smoke": geval_res,
        }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved smoke report to {OUT_PATH}")


if __name__ == "__main__":
    main()
