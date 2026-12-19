"""生成单文件交互式 HTML 成绩单（含逐用例/逐规则/F16 首答合法率与可选基线对照）。

严禁将 PDF 原件或原始 Evidence 写入输出 HTML。

用法：
  .venv/bin/python -B -m harness.report records/<run_id>
  .venv/bin/python -B -m harness.report records/<run_id> --baseline records/<base_run_id> --open
"""

from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from harness.golden import CaseGolden, load_goldens
from harness.p1_first_pass import CHANNELS, resolve_channel
from harness.push_langfuse import assert_privacy_safe
from harness.score import compare_scores, score

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = Path(__file__).resolve().parent / "report_template.html"


def _load_records(run_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    meta = json.loads((run_dir / "_run.json").read_text(encoding="utf-8"))
    records: list[dict[str, Any]] = []
    for path in sorted(run_dir.glob("case-*.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        if path.stem != item["case"]["case_id"]:
            raise ValueError(f"{path.name}: 文件名与用例身份不一致")
        records.append(item)
    if sorted(r["case"]["label"] for r in records) != sorted(meta["cases"]):
        raise ValueError(f"{run_dir}: 运行记录不完整或与 _run.json 的用例列表不一致")
    return meta, records


def _bucket_f16(calls: list[dict[str, Any]]) -> dict[str, Any]:
    counts = Counter(c["first_pass"] for c in calls)
    if counts.keys() - {"D", "W", "L", "I", "unknown", "transport"}:
        raise ValueError(f"无法识别的 F16 首答状态：{sorted(counts)}")
    d, w, local, invalid = (counts[k] for k in "DWLI")
    denom = d + w + local + invalid
    reasons = Counter(
        reason
        for c in calls
        for reason in (c.get("first_pass_reasons") or ())
    )
    return {
        "D": d,
        "W": w,
        "L": local,
        "I": invalid,
        "denom": denom,
        "unknown": counts["unknown"],
        "transport": counts["transport"],
        "retries": sum(c.get("retries", 0) for c in calls),
        "sdk_rejected": sum(1 for c in calls if c.get("sdk_rejected")),
        "first_pass_rate": round(d / denom, 4) if denom else None,
        "no_reopen_rate": round((d + w + local) / denom, 4) if denom else None,
        "reasons": dict(sorted(reasons.items())),
    }


def _summarize_f16(records: list[dict[str, Any]]) -> tuple[bool, dict[str, dict[str, Any]]]:
    collected = False
    by_track: dict[str, list[dict[str, Any]]] = {"production": [], "gate_off": []}
    for rec in records:
        for track in rec.get("tracks") or []:
            if "probe_calls" in track:
                collected = True
                by_track.setdefault(track["track"], []).extend(track["probe_calls"])

    if not collected:
        return False, {}

    summary: dict[str, dict[str, Any]] = {}
    for track_name, calls in by_track.items():
        if not calls and track_name != "production":
            continue
        bucket = _bucket_f16(calls)
        channel_groups: dict[str, list[dict[str, Any]]] = {}
        for call in calls:
            ch = resolve_channel(call) or "unclassified"
            channel_groups.setdefault(ch, []).append(call)
        ordered_channels = [ch for ch in CHANNELS if ch in channel_groups] + sorted(
            ch for ch in channel_groups if ch not in CHANNELS
        )
        bucket["by_channel"] = {
            ch: _bucket_f16(channel_groups[ch]) for ch in ordered_channels
        }
        summary[track_name] = bucket
    return True, summary


def _build_rule_rows(
    scored_rows: list[dict[str, Any]],
    obs_by_rule: dict[str, dict[str, Any]],
    golden: CaseGolden,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in scored_rows:
        rule_id = row["rule_id"]
        obs = obs_by_rule.get(rule_id) or {}
        result = obs.get("result") or {}
        g_rule = golden.rules[rule_id]
        rows.append(
            {
                "rule_id": rule_id,
                "expected": row["expected"],
                "actual": row["actual"],
                "reason": row["reason"],
                "message": result.get("message") or obs.get("message") or "",
                "exit": row["exit"],
                "correct": row["correct"],
                "miss": row["miss"],
                "false_alarm": row["false_alarm"],
                "abstained": row["abstained"],
                "reasonable_abstention": row["reasonable_abstention"],
                "readability": g_rule.readability,
                "mode": g_rule.mode,
                "expected_defects": [
                    {"object": d.object, "reason_code": d.reason_code, "detail": d.detail}
                    for d in g_rule.defects
                ],
                "defects_unavailable": row["defects"] is None,
            }
        )
    return rows


def _track_score_summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "correct": sum(1 for r in rows if r["correct"]),
        "n": len(rows),
        "misses": sum(1 for r in rows if r["miss"]),
        "false_alarms": sum(1 for r in rows if r["false_alarm"]),
    }


def _shared_rules(base_rules: list[str] | None, cand_rules: list[str] | None) -> list[str] | None:
    if base_rules is None:
        return cand_rules
    if cand_rules is None:
        return base_rules
    return [r for r in cand_rules if r in set(base_rules)]


def _compare_baseline(
    base_dir: Path,
    cand_records: list[dict[str, Any]],
    goldens: Mapping[str, CaseGolden],
    cand_rules: list[str] | None,
) -> dict[str, Any]:
    base_meta, base_records = _load_records(base_dir)
    rules = _shared_rules(base_meta.get("rules"), cand_rules)
    shared_ids = (
        {r["case"]["case_id"] for r in base_records}
        & {r["case"]["case_id"] for r in cand_records}
        & set(goldens)
    )
    if not shared_ids:
        raise ValueError("基线与候选没有重合的已评分用例")

    base_sub = [r for r in base_records if r["case"]["case_id"] in shared_ids]
    cand_sub = [r for r in cand_records if r["case"]["case_id"] in shared_ids]
    base_scored = score(base_sub, goldens, rules=rules)
    cand_scored = score(cand_sub, goldens, rules=rules)

    scored_ids = set(base_scored["production"]["case_ids"]) & set(cand_scored["production"]["case_ids"])
    if not scored_ids:
        raise ValueError("基线与候选没有重合的已评分用例")
    if scored_ids != shared_ids:
        base_scored = score([r for r in base_sub if r["case"]["case_id"] in scored_ids], goldens, rules=rules)
        cand_scored = score([r for r in cand_sub if r["case"]["case_id"] in scored_ids], goldens, rules=rules)

    gate = compare_scores(base_scored, cand_scored)
    return {
        "baseline_run_id": base_meta["run_id"],
        "shared_cases": len(scored_ids),
        "baseline_metrics": base_scored["production"]["metrics"],
        "candidate_metrics": cand_scored["production"]["metrics"],
        "gate": gate,
    }


def build_report_data(
    run_dir: Path,
    goldens_dir: Path = ROOT / "goldens",
    *,
    baseline_dir: Path | None = None,
) -> dict[str, Any]:
    """汇总评分结果、逐规则明细与 F16 首答统计（脱敏，不含 Evidence/PDF）。"""
    meta, records = _load_records(run_dir)
    goldens = load_goldens(goldens_dir)
    scored = score(records, goldens, rules=meta.get("rules"))
    f16_collected, f16_summary = _summarize_f16(records)

    baseline_compare = (
        _compare_baseline(baseline_dir, records, goldens, meta.get("rules"))
        if baseline_dir is not None
        else None
    )

    prod_by_case: dict[str, list[dict[str, Any]]] = {}
    for row in scored["production"]["rules"]:
        prod_by_case.setdefault(row["case_id"], []).append(row)

    gate_by_case: dict[str, list[dict[str, Any]]] = {}
    for row in scored["gate_off"]["rules"]:
        gate_by_case.setdefault(row["case_id"], []).append(row)

    scored_case_ids = set(scored["production"]["case_ids"])
    cases: list[dict[str, Any]] = []
    for rec in records:
        c = rec["case"]
        cid = c["case_id"]
        if cid not in scored_case_ids:
            continue
        golden = goldens[cid]
        tracks = {t["track"]: t for t in rec.get("tracks") or []}
        prod_obs = {o["rule_id"]: o for o in (tracks.get("production", {}).get("observations") or [])}
        gate_obs = {o["rule_id"]: o for o in (tracks.get("gate_off", {}).get("observations") or [])}

        prod_rules = _build_rule_rows(prod_by_case.get(cid, []), prod_obs, golden)
        gate_rules = _build_rule_rows(gate_by_case.get(cid, []), gate_obs, golden) if "gate_off" in tracks else []

        probe_calls: list[dict[str, Any]] = []
        for t_name in ("production", "gate_off"):
            if t_name in tracks and "probe_calls" in tracks[t_name]:
                for pc in tracks[t_name]["probe_calls"]:
                    probe_calls.append(
                        {
                            **pc,
                            "track": t_name,
                            "channel": resolve_channel(pc),
                            "first_pass_reasons": list(pc.get("first_pass_reasons") or ()),
                        }
                    )

        cases.append(
            {
                "case_id": cid,
                "label": c["label"],
                "pdf_filename": c["pdf_filename"],
                "template_id": c["template_id"],
                "material_family": c.get("material_family"),
                "accepted_at": c.get("accepted_at"),
                "source": c.get("source", "local"),
                "retired_from_holdout": bool(c.get("retired_from_holdout", False)),
                "pages": c.get("pages"),
                "elapsed_s": {
                    t_name: t["elapsed_s"] for t_name, t in tracks.items() if "elapsed_s" in t
                },
                "prod_score": _track_score_summary(prod_rules),
                "gate_off_score": _track_score_summary(gate_rules) if "gate_off" in tracks else None,
                "prod_rules": prod_rules,
                "gate_off_rules": gate_rules,
                "probe_calls": probe_calls,
            }
        )

    safe_meta = {
        k: meta[k]
        for k in ("run_id", "started_at", "config", "rules", "cases", "manifest_sha256", "reference_baseline", "source")
        if k in meta
    }
    data: dict[str, Any] = {
        "meta": safe_meta,
        "production_metrics": scored["production"]["metrics"],
        "production_diagnostics": scored["production"]["diagnostics"],
        "gate_off_metrics": scored["gate_off"]["metrics"],
        "gate_off_diagnostics": scored["gate_off"]["diagnostics"],
        "f16_collected": f16_collected,
        "f16_summary": f16_summary,
        "baseline_compare": baseline_compare,
        "excluded": scored["excluded"],
        "needs_review": scored["needs_review"],
        "cases": cases,
    }
    assert_privacy_safe(data)
    return data


def _safe_script_json(data: dict[str, Any]) -> str:
    raw = json.dumps(data, ensure_ascii=False)
    return raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def render_html(data: dict[str, Any], *, template_path: Path = TEMPLATE_PATH) -> str:
    """将脱敏后的报告数据嵌入 HTML 模板，生成单文件可离线打开的成绩单。"""
    assert_privacy_safe(data)
    tpl = template_path.read_text(encoding="utf-8")
    run_id = str(data["meta"]["run_id"]).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return tpl.replace("{{TITLE}}", f"{run_id} · eval-harness Scorecard").replace(
        "{{DATA_JSON}}", _safe_script_json(data)
    )


def generate_report(
    run_dir: Path,
    *,
    goldens_dir: Path = ROOT / "goldens",
    baseline_dir: Path | None = None,
    out_path: Path | None = None,
) -> Path:
    data = build_report_data(run_dir, goldens_dir, baseline_dir=baseline_dir)
    html = render_html(data)
    target = out_path or (run_dir / "scorecard.html")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="包含 _run.json 的运行记录目录")
    parser.add_argument("--baseline", type=Path, help="可选基线运行目录（计算重合用例门禁对照）")
    parser.add_argument("--goldens", type=Path, default=ROOT / "goldens")
    parser.add_argument("--out", type=Path, help="输出 HTML 路径，默认 <run>/scorecard.html")
    parser.add_argument("--open", action="store_true", help="生成后用默认浏览器打开")
    args = parser.parse_args(argv)

    try:
        out_file = generate_report(
            args.run,
            goldens_dir=args.goldens,
            baseline_dir=args.baseline,
            out_path=args.out,
        )
    except (KeyError, OSError, TypeError, ValueError) as exc:
        print(f"生成成绩单失败：{exc}", file=sys.stderr)
        return 2

    print(f"已生成成绩单：{out_file}")
    if args.open:
        webbrowser.open(out_file.resolve().as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
