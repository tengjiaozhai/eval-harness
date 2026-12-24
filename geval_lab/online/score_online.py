"""路线 A 第 2 步：对真实线上脱敏规则记录运行 DeepEval GEval（严格执行 CTX 门控）。

特性：
  - actionability / clarity_redline / consistency 评全部非 PASS（FAIL + INCONCLUSIVE）记录；
  - faithfulness 仅对 has_langfuse_evidence == True 的记录打分，其余显式记 "N/A"（绝不硬编）；
  - 支持断点续跑（逐条追加 jsonl）与有限并发；
  - 完成后输出聚合摘要 JSON、挑出 15 条精选线上抽检样本（写入 geval_lab/data/online_sample_15/），
    供第 3 步通过本地网页标注台 3 分钟人工复核并算人机一致率（Cohen's Kappa）。

运行环境：.venv-geval（强制禁遥测、httpx trust_env=False）：
  .venv-geval/bin/python -m geval_lab.online.score_online geval_lab/runs/online/last7d
"""

from __future__ import annotations

import argparse
import json
import random
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from deepeval.metrics import GEval
from deepeval.metrics.g_eval import Rubric
from deepeval.test_case import LLMTestCase, SingleTurnParams

import geval_lab  # noqa: F401
from geval_lab.llm_adapter import NewApiJudgeLLM, Protocol

DEFAULT_RUBRIC = Path(__file__).resolve().parent / "rubrics_online.yaml"
DEFAULT_SAMPLE_OUT = Path(__file__).resolve().parent.parent / "data" / "online_sample_15"
DIMENSIONS = ("actionability", "clarity_redline", "consistency", "faithfulness")


def _load_rubric(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _score_to_band(score: float | None) -> int | None:
    """将 DeepEval GEval 归一化分（0.0 / 0.5 / 1.0）稳定映射回 0 / 1 / 2 档。"""
    if score is None:
        return None
    if score < 0.25:
        return 0
    if score < 0.75:
        return 1
    return 2


def _make_geval(dim_name: str, cfg: dict[str, Any], llm: NewApiJudgeLLM) -> GEval:
    params = [SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT]
    if cfg.get("requires_evidence"):
        params.append(SingleTurnParams.RETRIEVAL_CONTEXT)
    rubrics = [
        Rubric(score_range=tuple(r["score_range"]), expected_outcome=r["expected_outcome"])
        for r in cfg["rubric"]
    ]
    return GEval(
        name=f"online_{dim_name}",
        evaluation_steps=list(cfg["evaluation_steps"]),
        rubric=rubrics,
        evaluation_params=params,
        model=llm,
        async_mode=False,
        threshold=0.75,
        _include_g_eval_suffix=False,
    )


def _score_single_item(
    item: dict[str, Any],
    rubric_doc: dict[str, Any],
    *,
    model_name: str,
    protocol: Protocol,
    clean_actual: bool = True,
) -> dict[str, Any]:
    extra_body = {"reasoning_effort": "low"} if model_name.startswith("glm-5") else None
    llm = NewApiJudgeLLM(
        model_name,
        protocol=protocol,
        temperature=0.0,
        max_tokens=1024,
        timeout_s=60.0,
        extra_body=extra_body,
    )
    input_text = (
        f"rule_id={item['rule_id']} | rule_scope={item['rule_scope']} | "
        f"status={item['status']} | reason_code={item['reason_code']} | "
        f"next_action={item.get('next_action')}"
    )
    # 修复 online-v1 数据层污染：clean_actual=True 时绝不把内部元数据 (next_action=...) 拼进 actual_output。
    actual_text = (
        item["message"]
        if clean_actual
        else f"{item['message']} (next_action={item.get('next_action')})"
    )
    ev_text = item.get("langfuse_evidence_summary") or ""
    has_ev = bool(item.get("has_langfuse_evidence") and ev_text.strip())

    dims_cfg = rubric_doc["dimensions"]
    scores: dict[str, Any] = {}
    for dim in DIMENSIONS:
        dcfg = dims_cfg[dim]
        if dcfg.get("requires_evidence") and not has_ev:
            scores[dim] = {
                "score": "N/A",
                "raw_score": None,
                "reason": "CTX 门控：该规则未关联到 Langfuse 证据，按原则标 N/A，不硬编。",
                "error": None,
            }
            continue
        tc = LLMTestCase(
            input=input_text,
            actual_output=actual_text,
            retrieval_context=[ev_text] if dcfg.get("requires_evidence") else None,
        )
        metric = _make_geval(dim, dcfg, llm)
        last_err: str | None = None
        measured = False
        for attempt in range(2):
            try:
                metric.measure(tc)
                band = _score_to_band(metric.score)
                scores[dim] = {
                    "score": band,
                    "raw_score": round(float(metric.score), 4) if metric.score is not None else None,
                    "reason": (metric.reason or "")[:300],
                    "error": None,
                }
                measured = True
                break
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {str(exc)[:200]}"
                if attempt == 0:
                    time.sleep(0.5)
        if not measured:
            scores[dim] = {"score": "ERROR", "raw_score": None, "reason": "", "error": last_err}

    in_tok = sum(x.get("input_tokens") or 0 for x in llm.call_logs)
    out_tok = sum(x.get("output_tokens") or 0 for x in llm.call_logs)
    return {
        "sample_id": item["sample_id"],
        "day": item.get("day", ""),
        "git_sha": item.get("git_sha", ""),
        "template_id": item["template_id"],
        "rule_id": item["rule_id"],
        "rule_scope": item["rule_scope"],
        "status": item["status"],
        "reason_code": item["reason_code"],
        "next_action": item.get("next_action"),
        "message": item["message"],
        "has_langfuse_evidence": has_ev,
        "langfuse_match": item.get("langfuse_match"),
        "langfuse_evidence_summary": ev_text,
        "scores": scores,
        "tokens": {"input": in_tok, "output": out_tok},
    }


def summarize_geval_results(results: list[dict[str, Any]], *, model_name: str, rubric_version: str) -> dict[str, Any]:
    dim_stats: dict[str, dict[str, Any]] = {}
    for dim in DIMENSIONS:
        dist = Counter()
        numeric: list[int] = []
        for r in results:
            sc = r["scores"][dim]["score"]
            dist[str(sc)] += 1
            if isinstance(sc, int):
                numeric.append(sc)
        total = len(results)
        na_cnt = dist["N/A"]
        err_cnt = dist["ERROR"]
        evaluable = len(numeric)
        dim_stats[dim] = {
            "total": total,
            "evaluable": evaluable,
            "na_count": na_cnt,
            "na_rate": round(na_cnt / max(1, total), 4),
            "error_count": err_cnt,
            "dist": dict(dist),
            "mean_score": round(sum(numeric) / evaluable, 3) if evaluable else None,
            "pass_rate_strict": round(dist["2"] / evaluable, 4) if evaluable else None,
        }

    # 按规则统计平均分（定位解释最差的规则 Top 榜）。
    by_rule: dict[str, dict[str, list[int]]] = {}
    for r in results:
        slot = by_rule.setdefault(r["rule_id"], {d: [] for d in DIMENSIONS})
        for d in DIMENSIONS:
            sc = r["scores"][d]["score"]
            if isinstance(sc, int):
                slot[d].append(sc)
    rule_means = []
    for rid, dmap in by_rule.items():
        all_n = sum(len(v) for v in dmap.values())
        avg_map = {d: (round(sum(v) / len(v), 2) if v else None) for d, v in dmap.items()}
        low_cnt = sum(1 for v in dmap.values() for x in v if x <= 1)
        rule_means.append({"rule_id": rid, "evals": all_n, "low_0_or_1": low_cnt, "means": avg_map})
    rule_means.sort(key=lambda x: (-x["low_0_or_1"], x["rule_id"]))

    # 低分样例（任一维度为 0 或 1）。
    lowest = sorted(
        results,
        key=lambda r: (
            sum(0 if s["score"] == 0 else (1 if s["score"] == 1 else (2 if s["score"] == 2 else 2)) for s in r["scores"].values()),
            -len(r["message"]),
        ),
    )[:15]

    total_in = sum(r["tokens"]["input"] for r in results)
    total_out = sum(r["tokens"]["output"] for r in results)
    return {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "model": model_name,
        "rubric_version": rubric_version,
        "items_total": len(results),
        "dimensions": dim_stats,
        "by_rule": rule_means,
        "lowest_samples": [
            {
                "sample_id": x["sample_id"],
                "rule_id": x["rule_id"],
                "status": x["status"],
                "message": x["message"][:160],
                "scores": {d: x["scores"][d]["score"] for d in DIMENSIONS},
            }
            for x in lowest
        ],
        "tokens": {"input": total_in, "output": total_out},
    }


def select_audit_15(results: list[dict[str, Any]], *, seed: int = 42) -> list[dict[str, Any]]:
    """分层挑选 15 条最具校准价值的真实线上抽检样本（低分 + 边界 + 高分，尽量覆盖不同规则）。"""
    rng = random.Random(seed)
    has_zero = [r for r in results if any(r["scores"][d]["score"] == 0 for d in DIMENSIONS)]
    has_one_only = [
        r for r in results
        if r not in has_zero and any(r["scores"][d]["score"] == 1 for d in DIMENSIONS)
    ]
    all_two = [
        r for r in results
        if all(r["scores"][d]["score"] in (2, "N/A") for d in DIMENSIONS)
    ]
    for grp in (has_zero, has_one_only, all_two):
        rng.shuffle(grp)

    picked: list[dict[str, Any]] = []
    seen_rules: Counter[str] = Counter()

    def _take(pool: list[dict[str, Any]], target: int) -> None:
        # 优先拿尚未被选过或出现次数少的规则，提高多样性。
        pool_sorted = sorted(pool, key=lambda r: (seen_rules[r["rule_id"]], 0 if r["has_langfuse_evidence"] else 1))
        for r in pool_sorted:
            if len(picked) >= 15 or target <= 0:
                break
            if any(p["sample_id"] == r["sample_id"] for p in picked):
                continue
            picked.append(r)
            seen_rules[r["rule_id"]] += 1
            target -= 1

    # 比例：低分(含0) 6 条 + 边界(含1) 5 条 + 高分(全2) 4 条 = 15 条。
    _take(has_zero, 6)
    _take(has_one_only, 5)
    _take(all_two, 4)
    if len(picked) < 15:
        _take(results, 15 - len(picked))
    return picked


def main() -> None:
    parser = argparse.ArgumentParser(description="对真实线上非 PASS 记录运行 DeepEval GEval")
    parser.add_argument("run_dir", type=Path, help="collect.py 产出的目录（含 rules_clean.jsonl）")
    parser.add_argument("--rubric", type=Path, default=DEFAULT_RUBRIC)
    parser.add_argument("--model", default="claude-haiku-5-5")
    parser.add_argument("--protocol", choices=("openai", "anthropic"), default="openai")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--limit", type=int, default=0, help="0 表示全量")
    parser.add_argument("--sample-out", type=Path, default=DEFAULT_SAMPLE_OUT)
    args = parser.parse_args()

    rubric_doc = _load_rubric(args.rubric)
    version = str(rubric_doc.get("version") or "online-v1")
    rules_path = args.run_dir / "rules_clean.jsonl"
    all_rules = [json.loads(l) for l in rules_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    targets = [r for r in all_rules if r["status"] in ("FAIL", "INCONCLUSIVE")]
    if args.limit > 0:
        targets = targets[: args.limit]

    out_jsonl = args.run_dir / f"geval_scores_{version}.jsonl"
    done_by_id: dict[str, dict[str, Any]] = {}
    if out_jsonl.is_file():
        for line in out_jsonl.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                done_by_id[row["sample_id"]] = row

    todo = [r for r in targets if r["sample_id"] not in done_by_id]
    print(
        f"Online GEval ({version}, model={args.model}): total={len(targets)}, "
        f"resumed={len(done_by_id)}, todo={len(todo)}, workers={args.workers}",
        flush=True,
    )

    write_lock = threading.Lock()
    t0 = time.monotonic()
    with out_jsonl.open("a", encoding="utf-8") as fh, ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {
            pool.submit(_score_single_item, item, rubric_doc, model_name=args.model, protocol=args.protocol): item["sample_id"]
            for item in todo
        }
        completed = 0
        for fut in as_completed(futures):
            row = fut.result()
            with write_lock:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                fh.flush()
                done_by_id[row["sample_id"]] = row
                completed += 1
                if completed % 25 == 0 or completed == len(todo):
                    elapsed = round(time.monotonic() - t0, 1)
                    print(f"  progress: {completed}/{len(todo)} ({elapsed}s)", flush=True)

    ordered_results = [done_by_id[r["sample_id"]] for r in targets if r["sample_id"] in done_by_id]
    summary = summarize_geval_results(ordered_results, model_name=args.model, rubric_version=version)
    out_summary = args.run_dir / f"geval_summary_{version}.json"
    out_summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # 仅在全量或 >= 15 条时刷新第 3 步 15 条抽检包。
    if len(ordered_results) >= 15:
        picked = select_audit_15(ordered_results)
        args.sample_out.mkdir(parents=True, exist_ok=True)
        items_doc = {
            "meta": {
                "source_run": args.run_dir.name,
                "rubric_version": version,
                "mode": "online_audit_15",
                "counts": {"total": len(picked), "dev": 0, "test": len(picked), "real": len(picked), "synthetic": 0},
            },
            "items": [
                {
                    "sample_id": r["sample_id"],
                    "split": "test",  # 全纯盲标，防止被机器分数锚定！
                    "synthetic_type": None,
                    "template_id": r["template_id"],
                    "rule_id": r["rule_id"],
                    "rule_scope": r["rule_scope"],
                    "status": r["status"],
                    "reason_code": r["reason_code"],
                    "next_action": r.get("next_action"),
                    "message": r["message"],
                    "evidence_summary": (
                        r["langfuse_evidence_summary"]
                        if r["has_langfuse_evidence"]
                        else "【无 Langfuse 证据 · CTX 门控：faithfulness 请标 unknown/N/A】"
                    ),
                }
                for r in picked
            ],
        }
        (args.sample_out / "items.json").write_text(json.dumps(items_doc, ensure_ascii=False, indent=2), encoding="utf-8")
        # 封存机器分供第 3 步盲标完成后计算 Cohen's Kappa，标注页绝不读取。
        (args.sample_out / "machine_sealed.json").write_text(
            json.dumps(
                {
                    "meta": {"model": args.model, "rubric_version": version},
                    "labels": {r["sample_id"]: r["scores"] for r in picked},
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"Wrote 15 blind online audit samples -> {args.sample_out}")

    print(f"Saved GEval summary -> {out_summary}")
    print(json.dumps(summary["dimensions"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
