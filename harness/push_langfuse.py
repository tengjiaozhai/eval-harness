"""将本地评测记录的聚合分数与用例级指标推送到自托管 Langfuse（D1、D13、F6）。

硬性边界：
  - 本地 records/ 是唯一权威来源；推送失败不修改本地记录。
  - 严禁上传 PDF 原件或任何 Evidence 内容；只推送脱敏元数据和标量分数。

用法：
  .venv/bin/python -B -m harness.push_langfuse records/<run_id> [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from harness.golden import load_goldens
from harness.p1_first_pass import resolve_channel
from harness.score import _load_run

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATASET = "eval-harness-cases"
_FORBIDDEN_KEYS = frozenset({"evidence", "pdf_bytes", "observations", "report", "report_json"})


def _ratio(sample: dict[str, int]) -> float | None:
    n = sample.get("n", 0)
    return round(sample["count"] / n, 6) if n else None


def _rates_for(prefix: str, calls: list[dict[str, Any]]) -> dict[str, float]:
    counts = Counter(c["first_pass"] for c in calls)
    d, w, local, invalid = (counts[k] for k in "DWLI")
    denom = d + w + local + invalid
    if denom == 0:
        return {}
    return {
        f"{prefix}_first_pass_rate": round(d / denom, 6),
        f"{prefix}_no_reopen_rate": round((d + w + local) / denom, 6),
    }


def _collect_f16_rates(run_dir: Path) -> dict[str, float]:
    calls: list[dict[str, Any]] = []
    for path in sorted(run_dir.glob("case-*.json")):
        rec = json.loads(path.read_text(encoding="utf-8"))
        for track in rec.get("tracks") or []:
            if "probe_calls" in track:
                calls.extend(track["probe_calls"])
    if not calls:
        return {}
    rates = _rates_for("f16", calls)
    sdk_calls = [c for c in calls if resolve_channel(c) in {"sdk_extract", "sdk_agent"}]
    direct_calls = [c for c in calls if resolve_channel(c) == "direct_http"]
    rates.update(_rates_for("f16_sdk", sdk_calls))
    rates.update(_rates_for("f16_direct_http", direct_calls))
    return rates


def assert_privacy_safe(obj: Any, path: str = "root") -> None:
    """递归断言待推送载荷中不含 PDF 或 Evidence 等敏感键。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in _FORBIDDEN_KEYS:
                raise ValueError(f"隐私拦截：禁止推送字段 {path}.{k}")
            assert_privacy_safe(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            assert_privacy_safe(item, f"{path}[{idx}]")
    elif isinstance(obj, (bytes, bytearray)):
        raise TypeError(f"隐私拦截：禁止推送二进制内容 {path}")


def build_push_payload(run_dir: Path, goldens_dir: Path) -> dict[str, Any]:
    """构建只含元数据与确定性指标的 Langfuse 推送载荷（不触网）。"""
    meta = json.loads((run_dir / "_run.json").read_text(encoding="utf-8"))
    goldens = load_goldens(goldens_dir)
    scored = _load_run(run_dir, goldens)

    cfg = meta.get("config") or {}
    git_sha = str(cfg.get("letter_auto_sha") or "")
    dirty = bool(cfg.get("letter_auto_dirty"))
    run_id = str(meta["run_id"])
    run_name = f"{run_id}@{git_sha[:7]}" + ("-dirty" if dirty else "")

    prod = scored["production"]["metrics"]
    gate_off = scored["gate_off"]["metrics"]
    scores: dict[str, float] = {}
    for name, sample in (
        ("production_accuracy", prod["accuracy"]),
        ("production_decision_coverage", prod["decision_coverage"]),
        ("production_required_completion", prod["required_completion"]),
        ("gate_off_accuracy", gate_off["accuracy"]),
    ):
        val = _ratio(sample)
        if val is not None:
            scores[name] = val
    for count_field in (
        "misses",
        "false_alarms",
        "unreasonable_abstentions",
        "document_failures",
    ):
        scores[f"production_{count_field}"] = float(prod[count_field])
    scores.update(_collect_f16_rates(run_dir))

    case_meta_by_id: dict[str, dict[str, Any]] = {}
    for path in sorted(run_dir.glob("case-*.json")):
        rec = json.loads(path.read_text(encoding="utf-8"))
        c = rec["case"]
        case_meta_by_id[c["case_id"]] = {
            "case_id": c["case_id"],
            "label": c["label"],
            "template_id": c["template_id"],
            "material_family": c.get("material_family"),
            "set": c.get("set", "regression"),
            "file_sha256": c["file_sha256"],
            "accepted_at": c.get("accepted_at"),
        }

    items: list[dict[str, Any]] = []
    by_case_rules: dict[str, list[dict[str, Any]]] = {}
    for row in scored["production"]["rules"]:
        by_case_rules.setdefault(row["case_id"], []).append(row)

    for cid, rules in sorted(by_case_rules.items()):
        cmeta = case_meta_by_id.get(cid, {"case_id": cid})
        correct = sum(1 for r in rules if r["correct"])
        items.append(
            {
                "case_id": cid,
                "input": {
                    "case_id": cid,
                    "label": cmeta.get("label"),
                    "template_id": cmeta.get("template_id"),
                    "material_family": cmeta.get("material_family"),
                    "set": cmeta.get("set"),
                },
                "metadata": {
                    "file_sha256": cmeta.get("file_sha256"),
                    "accepted_at": cmeta.get("accepted_at"),
                },
                "scores": {
                    "case_accuracy": round(correct / len(rules), 6),
                    "case_misses": float(sum(1 for r in rules if r["miss"])),
                    "case_false_alarms": float(sum(1 for r in rules if r["false_alarm"])),
                },
            }
        )

    payload = {
        "run_id": run_id,
        "run_name": run_name,
        "git_sha": git_sha,
        "git_dirty": dirty,
        "ruleset_version": cfg.get("ruleset_version"),
        "evidence_level": scored["evidence_level"],
        "scores": scores,
        "items": items,
    }
    assert_privacy_safe(payload)
    return payload


def push_to_langfuse(
    payload: dict[str, Any],
    *,
    dataset_name: str = DEFAULT_DATASET,
    client: Any | None = None,
) -> dict[str, Any]:
    """通过 Langfuse SDK 写入数据集条目元数据与分数（兼容服务端 v3.222.0）。"""
    assert_privacy_safe(payload)
    if client is None:
        from langfuse import Langfuse
        from letter_auto.providers.ocr import dotenv_value

        host = dotenv_value("LANGFUSE_HOST") or dotenv_value("LANGFUSE_BASE_URL")
        pk = dotenv_value("LANGFUSE_PUBLIC_KEY")
        sk = dotenv_value("LANGFUSE_SECRET_KEY")
        if not (host and pk and sk):
            raise RuntimeError("缺少 LANGFUSE_HOST / LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY 配置")
        client = Langfuse(
            public_key=pk,
            secret_key=sk,
            host=host,
            release=payload.get("git_sha") or None,
        )

    client.create_dataset(
        name=dataset_name,
        description="eval-harness confirmed cases (metadata only; no PDF/Evidence uploaded)",
    )
    for item in payload["items"]:
        client.create_dataset_item(
            dataset_name=dataset_name,
            id=item["case_id"],
            input=item["input"],
            metadata=item["metadata"],
        )

    run_id = payload["run_id"]
    trace_id = client.create_trace_id(seed=f"eval-harness:{run_id}")
    pushed_scores = 0
    for name, value in sorted(payload["scores"].items()):
        client.create_score(
            trace_id=trace_id,
            name=name,
            value=value,
            score_id=f"{run_id}:{name}",
            data_type="NUMERIC",
            comment=payload["run_name"],
            metadata={
                "run_id": run_id,
                "git_sha": payload["git_sha"],
                "git_dirty": payload["git_dirty"],
                "ruleset_version": payload["ruleset_version"],
            },
        )
        pushed_scores += 1

    for item in payload["items"]:
        cid = item["case_id"]
        c_trace = client.create_trace_id(seed=f"eval-harness:{run_id}:{cid}")
        for name, value in sorted(item["scores"].items()):
            client.create_score(
                trace_id=c_trace,
                name=name,
                value=value,
                score_id=f"{run_id}:{cid}:{name}",
                data_type="NUMERIC",
                comment=f"{payload['run_name']} {item['input'].get('label')}",
                metadata={"run_id": run_id, "case_id": cid, "git_sha": payload["git_sha"]},
            )
            pushed_scores += 1

    client.flush()
    return {
        "dataset": dataset_name,
        "run_trace_id": trace_id,
        "items_upserted": len(payload["items"]),
        "scores_pushed": pushed_scores,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="包含 _run.json 的运行记录目录")
    parser.add_argument("--goldens", type=Path, default=ROOT / "goldens")
    parser.add_argument("--dataset", default=DEFAULT_DATASET)
    parser.add_argument("--dry-run", action="store_true", help="仅打印待推送载荷，不连接 Langfuse")
    args = parser.parse_args(argv)

    try:
        payload = build_push_payload(args.run, args.goldens)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        print(f"构建推分载荷失败：{exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    try:
        summary = push_to_langfuse(payload, dataset_name=args.dataset)
    except Exception as exc:  # noqa: BLE001 — D13：推送失败不破坏本地记录
        print(f"Langfuse 推送失败（本地记录不受影响）：{exc}", file=sys.stderr)
        return 1

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
