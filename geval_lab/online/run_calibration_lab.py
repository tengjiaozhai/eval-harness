"""路线 A 第 4 步：端到端校准对比实验（online-v1 惨案 → online-v2 修复 → v3 DAGMetric → 3 模型矩阵 → 偏差体检）。

运行方式：
  .venv-geval/bin/python -m geval_lab.online.run_calibration_lab
产物：
  - geval_lab/runs/online/last7d/calibration_lab.json
  - geval_lab/runs/online/last7d/calibration_report.html
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from deepeval.test_case import LLMTestCase

import geval_lab  # noqa: F401
from geval_lab.bias_audit import (
    bloat_message,
    compute_self_consistency,
    compute_verbosity_delta,
    run_position_bias_audit,
)
from geval_lab.calibrate import cohens_kappa, evaluate_alignment, quadratic_weighted_kappa
from geval_lab.llm_adapter import NewApiJudgeLLM, Protocol
from geval_lab.metrics_dag import DAG_BUILDERS
from geval_lab.online.report_calibration import render_calibration_report_html
from geval_lab.online.score_online import _score_single_item, _score_to_band

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT / "data" / "online_sample_15"
RUN_DIR = ROOT / "runs" / "online" / "last7d"
RUBRIC_V2 = Path(__file__).resolve().parent / "rubrics_online_v2.yaml"
DIMS = ("actionability", "clarity_redline", "consistency", "faithfulness")


def _load_sample_items() -> list[dict[str, Any]]:
    raw = json.loads((SAMPLE_DIR / "items.json").read_text(encoding="utf-8"))["items"]
    out = []
    for it in raw:
        has_ev = "无 Langfuse 证据" not in (it.get("evidence_summary") or "")
        out.append({
            **it,
            "has_langfuse_evidence": has_ev,
            "langfuse_evidence_summary": it["evidence_summary"] if has_ev else "",
        })
    return out


def _run_geval_batch(
    items: list[dict[str, Any]],
    rubric_doc: dict[str, Any],
    *,
    model_name: str,
    protocol: Protocol,
    workers: int = 5,
    label: str = "",
) -> tuple[dict[str, dict[str, Any]], float]:
    t0 = time.monotonic()
    out: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {
            pool.submit(_score_single_item, it, rubric_doc, model_name=model_name, protocol=protocol, clean_actual=True): it["sample_id"]
            for it in items
        }
        for fut in as_completed(futs):
            row = fut.result()
            out[row["sample_id"]] = row["scores"]
    elapsed = round(time.monotonic() - t0, 1)
    print(f"  [{label}] {len(out)} items done in {elapsed}s", flush=True)
    return out, elapsed


def _score_single_dag(
    item: dict[str, Any],
    *,
    model_name: str,
    protocol: Protocol,
) -> tuple[str, dict[str, Any]]:
    extra_body = {"reasoning_effort": "low"} if model_name.startswith("glm-5") else None
    llm = NewApiJudgeLLM(model_name, protocol=protocol, temperature=0.0, max_tokens=1024, timeout_s=60.0, extra_body=extra_body)
    input_text = (
        f"rule_id={item['rule_id']} | rule_scope={item['rule_scope']} | "
        f"status={item['status']} | reason_code={item['reason_code']} | "
        f"next_action={item.get('next_action')}"
    )
    actual_text = item["message"]
    ev_text = item.get("langfuse_evidence_summary") or ""
    has_ev = bool(item.get("has_langfuse_evidence") and ev_text.strip())

    scores: dict[str, Any] = {}
    for dim in DIMS:
        if dim == "faithfulness" and not has_ev:
            scores[dim] = {"score": "N/A", "raw_score": None, "reason": "CTX门控：无Langfuse证据标N/A", "error": None}
            continue
        tc = LLMTestCase(
            input=input_text,
            actual_output=actual_text,
            retrieval_context=[ev_text] if dim == "faithfulness" else None,
        )
        metric = DAG_BUILDERS[dim](llm)
        ok = False
        err = None
        for attempt in range(2):
            try:
                metric.measure(tc)
                scores[dim] = {
                    "score": _score_to_band(metric.score),
                    "raw_score": round(float(metric.score), 4) if metric.score is not None else None,
                    "reason": (metric.reason or "")[:300],
                    "error": None,
                }
                ok = True
                break
            except Exception as exc:
                err = f"{type(exc).__name__}: {str(exc)[:180]}"
                if attempt == 0:
                    time.sleep(0.5)
        if not ok:
            scores[dim] = {"score": "ERROR", "raw_score": None, "reason": "", "error": err}
    return item["sample_id"], scores


def _run_dag_batch(
    items: list[dict[str, Any]],
    *,
    model_name: str,
    protocol: Protocol,
    workers: int = 5,
) -> tuple[dict[str, dict[str, Any]], float]:
    t0 = time.monotonic()
    out: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_score_single_dag, it, model_name=model_name, protocol=protocol) for it in items]
        for fut in as_completed(futs):
            sid, sc = fut.result()
            out[sid] = sc
    elapsed = round(time.monotonic() - t0, 1)
    print(f"  [v3-DAG({model_name})] {len(out)} items done in {elapsed}s", flush=True)
    return out, elapsed


def _pairwise_judge_matrix(
    model_scores: dict[str, dict[str, dict[str, Any]]],
    sids: list[str],
) -> dict[str, dict[str, dict[str, float | None]]]:
    """计算不同模型 Judge 之间的两两平均 QWK 与二元严格 Kappa。"""
    names = list(model_scores.keys())
    matrix: dict[str, dict[str, dict[str, float | None]]] = {}
    for a in names:
        matrix[a] = {}
        for b in names:
            if a == b:
                matrix[a][b] = {"qwk": 1.0, "kappa_bin": 1.0}
                continue
            qwks: list[float] = []
            kbs: list[float] = []
            for dim in DIMS:
                va, vb = [], []
                for sid in sids:
                    sa = model_scores[a][sid][dim]["score"]
                    sb = model_scores[b][sid][dim]["score"]
                    if isinstance(sa, int) and isinstance(sb, int):
                        va.append(sa)
                        vb.append(sb)
                q, _ = quadratic_weighted_kappa(va, vb, 3)
                kb, _ = cohens_kappa([1 if x == 2 else 0 for x in va], [1 if x == 2 else 0 for x in vb], (0, 1))
                if q is not None:
                    qwks.append(q)
                if kb is not None:
                    kbs.append(kb)
            matrix[a][b] = {
                "qwk": round(sum(qwks) / len(qwks), 4) if qwks else None,
                "kappa_bin": round(sum(kbs) / len(kbs), 4) if kbs else None,
            }
    return matrix


def main() -> None:
    items = _load_sample_items()
    sids = [x["sample_id"] for x in items]
    msgs = {x["sample_id"]: x["message"] for x in items}
    human = json.loads((SAMPLE_DIR / "human_labels.json").read_text(encoding="utf-8"))["labels"]
    v1_sealed = json.loads((SAMPLE_DIR / "machine_sealed.json").read_text(encoding="utf-8"))["labels"]
    rubric_v2 = yaml.safe_load(RUBRIC_V2.read_text(encoding="utf-8"))

    print("[1/5] 解封 online-v1 并计算修复前人机一致率...", flush=True)
    eval_v1 = evaluate_alignment(human, v1_sealed, DIMS, messages=msgs)
    print("  v1 macro:", eval_v1["macro"], "clarity k_bin:", eval_v1["dimensions"]["clarity_redline"]["kappa_binary_strict"])

    print("[2/5] 运行 online-v2 (GEval, 干净 actual_output) × 3 模型 + haiku n=3 自一致...", flush=True)
    v2_haiku_r1, t_v2_h1 = _run_geval_batch(items, rubric_v2, model_name="claude-haiku-5-5", protocol="openai", workers=5, label="v2-haiku-r1")
    v2_haiku_r2, _ = _run_geval_batch(items, rubric_v2, model_name="claude-haiku-5-5", protocol="openai", workers=5, label="v2-haiku-r2")
    v2_haiku_r3, _ = _run_geval_batch(items, rubric_v2, model_name="claude-haiku-5-5", protocol="openai", workers=5, label="v2-haiku-r3")
    v2_glm, t_v2_g = _run_geval_batch(items, rubric_v2, model_name="glm-5.3", protocol="openai", workers=4, label="v2-glm-5.3")
    v2_ds, t_v2_d = _run_geval_batch(items, rubric_v2, model_name="deepseek-v4.1-flash-1214", protocol="openai", workers=5, label="v2-deepseek")

    eval_v2_haiku = evaluate_alignment(human, v2_haiku_r1, DIMS, messages=msgs)
    eval_v2_glm = evaluate_alignment(human, v2_glm, DIMS, messages=msgs)
    eval_v2_ds = evaluate_alignment(human, v2_ds, DIMS, messages=msgs)

    print("[3/5] 运行 online-v3 (DAGMetric 二元判断树, claude-haiku-5-5)...", flush=True)
    v3_dag, t_v3 = _run_dag_batch(items, model_name="claude-haiku-5-5", protocol="openai", workers=5)
    eval_v3_dag = evaluate_alignment(human, v3_dag, DIMS, messages=msgs)

    print("[4/5] 运行三项偏差体检（自一致 n=3 / 长度偏差 / 位置偏差）...", flush=True)
    self_cons = compute_self_consistency([v2_haiku_r1, v2_haiku_r2, v2_haiku_r3], DIMS)
    bloated_items = [{**it, "message": bloat_message(it["message"])} for it in items[:8]]
    bloated_scores, _ = _run_geval_batch(bloated_items, rubric_v2, model_name="claude-haiku-5-5", protocol="openai", workers=4, label="bias-verbosity")
    verbosity = {
        "actionability": compute_verbosity_delta(v2_haiku_r1, bloated_scores, dim="actionability"),
        "clarity_redline": compute_verbosity_delta(v2_haiku_r1, bloated_scores, dim="clarity_redline"),
        "consistency": compute_verbosity_delta(v2_haiku_r1, bloated_scores, dim="consistency"),
    }
    position = run_position_bias_audit(items, model_name="claude-haiku-5-5", protocol="openai", limit=8)

    print("[5/5] 计算跨模型 Judge 间矩阵并生成 HTML 校准总看板...", flush=True)
    judge_matrix = _pairwise_judge_matrix(
        {
            "claude-haiku-5-5": v2_haiku_r1,
            "glm-5.3": v2_glm,
            "deepseek-v4.1-flash-1214": v2_ds,
        },
        sids,
    )

    lab_result: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "sample_size": len(items),
        "annotation_caveat": "本批 15 条为 AI 独立预标 + 用户全量审核确认（改动 0 条），存在潜在审核锚定效应；用于生产门禁前建议再做独立盲标。",
        "versions": {
            "v1_geval_polluted": {"label": "v1 (GEval · 含数据层污染)", "model": "claude-haiku-5-5", "elapsed_s": None, "eval": eval_v1},
            "v2_geval_haiku": {"label": "v2 (GEval · 已清洗)", "model": "claude-haiku-5-5", "elapsed_s": t_v2_h1, "eval": eval_v2_haiku},
            "v3_dag_haiku": {"label": "v3 (DAGMetric · 二元树)", "model": "claude-haiku-5-5", "elapsed_s": t_v3, "eval": eval_v3_dag},
        },
        "models_v2": {
            "claude-haiku-5-5": {"elapsed_s": t_v2_h1, "eval": eval_v2_haiku},
            "glm-5.3": {"elapsed_s": t_v2_g, "eval": eval_v2_glm},
            "deepseek-v4.1-flash-1214": {"elapsed_s": t_v2_d, "eval": eval_v2_ds},
        },
        "judge_pairwise_matrix": judge_matrix,
        "bias_audit": {
            "self_consistency": self_cons,
            "verbosity": verbosity,
            "position": position,
        },
    }

    RUN_DIR.mkdir(parents=True, exist_ok=True)
    json_path = RUN_DIR / "calibration_lab.json"
    json_path.write_text(json.dumps(lab_result, ensure_ascii=False, indent=2), encoding="utf-8")
    html_path = RUN_DIR / "calibration_report.html"
    html_path.write_text(render_calibration_report_html(lab_result), encoding="utf-8")

    print(f"\nSaved JSON -> {json_path}")
    print(f"Saved HTML -> {html_path}")
    print("\n=== SUMMARY MACRO ===")
    for k, v in lab_result["versions"].items():
        print(f"  {k:20s}: {v['eval']['macro']}")
    print("  self_consistency:", self_cons["overall_exact_match_rate"])
    print("  verbosity(act/cla):", verbosity["actionability"]["mean_delta_band"], "/", verbosity["clarity_redline"]["mean_delta_band"])
    print("  position_flip_rate:", position["position_flip_rate"])


if __name__ == "__main__":
    main()
