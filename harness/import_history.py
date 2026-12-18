"""从生产历史库只读导入测试方 2026-12-10 运行作参考基线（D55、F28、§8.7）。

用法：
  .venv/bin/python -B -m harness.import_history
"""

from __future__ import annotations

import os

# 顺序敏感：必须在导入 letter_auto 之前固定停用规则（与生产一致）。
PROD_DISABLED_RULES = "PAGE_SEQUENCE,ALL_CAVITIES_COVERED"
os.environ["LETTER_AUTO_DISABLED_RULES"] = PROD_DISABLED_RULES

import argparse
import json
import re
from pathlib import Path
from typing import Any

from letter_auto.v2.inspection import template_rule_ids

from harness.field_reports import compute_case_id

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = ROOT / "manifest.jsonl"
DEFAULT_OUT = ROOT / "records/run-tester-20261210"
DEFAULT_REPEAT_OUT = ROOT / "records/run-tester-20261210-repeat"

PRIMARY_PREFIXES = ("batch_1c7f0f%", "batch_92b9e9%", "batch_f7b859%", "batch_990c88%")
CORRECTION_PREFIX = "batch_31b58b%"
REPEAT_PREFIX = "batch_05ed0a%"
TESTER_ACCEPTED_AT = "2026-12-10"
GATE_RULE = "COVER_TEMPLATE_IDENTITY"


def _normalize_name(name: str) -> str:
    return re.sub(r"\s+", " ", name.replace("\xa0", " ")).strip()


def query_tester_batches_readonly(prefixes: tuple[str, ...]) -> list[dict[str, Any]]:
    """从 letter_inspections 按 batch_id 前缀只读查询历史记录。"""
    import pymysql
    from letter_auto.v2.history import _db_config

    cfg = _db_config()
    if not cfg:
        raise RuntimeError("未配置生产数据库连接（INSPECTION_DB_HOST 为空）")
    conn = pymysql.connect(
        host=cfg["host"],
        port=cfg["port"],
        user=cfg["user"],
        password=cfg["password"],
        database=cfg["database"],
        connect_timeout=10,
        charset="utf8mb4",
        autocommit=True,
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION TRANSACTION READ ONLY")
            cond = " OR ".join("batch_id LIKE %s" for _ in prefixes)
            cur.execute(
                f"SELECT id, filename, template_id, status, started_at, finished_at, elapsed_ms, batch_id, report_json "
                f"FROM `{cfg['table']}` WHERE {cond} ORDER BY id",
                prefixes,
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    return [
        {
            "id": int(r[0]),
            "filename": str(r[1]),
            "template_id": str(r[2]),
            "status": str(r[3]),
            "started_at": str(r[4]),
            "finished_at": str(r[5]),
            "elapsed_ms": int(r[6] or 0),
            "batch_id": str(r[7]),
            "report": json.loads(r[8]) if isinstance(r[8], str) else r[8],
        }
        for r in rows
    ]


def row_to_eval_record(
    db_row: dict[str, Any],
    manifest_by_norm_name: dict[str, dict[str, Any]],
    *,
    accepted_at: str = TESTER_ACCEPTED_AT,
    expected_rules_fn=template_rule_ids,
) -> dict[str, Any]:
    """把一条历史表行转换成兼容 harness.score 的 EvalRecord（无 Evidence）。"""
    norm_name = _normalize_name(db_row["filename"])
    base = manifest_by_norm_name.get(norm_name)
    tpl = db_row["template_id"]
    if base is not None:
        case = dict(base)
        case["template_id"] = tpl
        case["accepted_at"] = accepted_at
        case["accepted_at_source"] = "tester_run_date"
        if tpl != base["template_id"]:
            case["case_id"] = compute_case_id(
                case["file_sha256"], case["pdf_filename"], tpl, accepted_at
            )
            case["label"] = f"{base['label']}-{tpl.lower()}"
    else:
        sha = "unmatched-" + compute_case_id("0" * 64, db_row["filename"], tpl, accepted_at)[5:]
        case = {
            "case_id": compute_case_id(sha, db_row["filename"], tpl, accepted_at),
            "label": Path(db_row["filename"]).stem.lower(),
            "file_sha256": sha,
            "content_family_id": f"fam-history-{db_row['id']}",
            "pdf_filename": db_row["filename"],
            "template_id": tpl,
            "accepted_at": accepted_at,
            "accepted_at_source": "tester_run_date",
            "material_family": None,
            "set": "regression",
            "source": "prod_history",
            "filename_synthetic": False,
            "confirmed": {"template_id": False, "accepted_at": False, "content_family": False},
        }

    report = db_row["report"] or {}
    results = report.get("results") or []
    by_rule = {r["rule_id"]: r for r in results}
    gate_failed = (by_rule.get(GATE_RULE) or {}).get("status") == "FAIL"
    expected_ids = list(expected_rules_fn(tpl))

    observations: list[dict[str, Any]] = []
    for rule_id in expected_ids:
        item = by_rule.get(rule_id)
        if item is not None:
            status = item.get("status")
            exit_type = "NOT_CHECKED" if status == "NOT_CHECKED" else "JUDGED"
            observations.append(
                {
                    "rule_id": rule_id,
                    "exit": exit_type,
                    "reason": item.get("reason_code"),
                    "message": item.get("message"),
                    "result": {
                        "rule_id": rule_id,
                        "status": status,
                        "reason_code": item.get("reason_code"),
                        "message": item.get("message"),
                        "next_action": item.get("next_action"),
                        "evidence_ids": item.get("evidence_ids") or [],
                        "defects": None,
                    },
                    "evidence": None,
                }
            )
        else:
            observations.append(
                {
                    "rule_id": rule_id,
                    "exit": "SKIPPED" if gate_failed else "NOT_APPLICABLE",
                    "reason": "GATE_STOPPED" if gate_failed else "OMITTED_IN_HISTORY_REPORT",
                    "message": None,
                    "result": None,
                    "evidence": None,
                }
            )

    seen = [o["rule_id"] for o in observations]
    track = {
        "track": "production",
        "expected_rule_ids": expected_ids,
        "observations": observations,
        "coverage": {
            "missing": sorted(set(expected_ids) - set(seen)),
            "unexpected": sorted(set(seen) - set(expected_ids)),
            "duplicated": sorted({r for r in seen if seen.count(r) > 1}),
        },
        "report": report,
        "error": None if db_row["status"] != "FAILED" else {"type": "HISTORY_FAILED", "message": str(report.get("error", ""))},
        "elapsed_s": round(db_row["elapsed_ms"] / 1000.0, 1),
        "history_meta": {
            "db_id": db_row["id"],
            "batch_id": db_row["batch_id"],
            "started_at": db_row["started_at"],
            "finished_at": db_row["finished_at"],
        },
    }
    return {"case": case, "tracks": [track]}


def compute_n2_stability(
    primary_records: list[dict[str, Any]], repeat_records: list[dict[str, Any]]
) -> dict[str, Any]:
    """统计 batch_05ed0a (n=2) 对首轮记录的规则级翻转率（D46、D55、F32）。"""
    first_by_name = {
        _normalize_name(r["case"]["pdf_filename"]): r for r in primary_records
    }
    per_rule: dict[str, dict[str, int]] = {}
    flips: list[dict[str, Any]] = []

    for rep in repeat_records:
        name = _normalize_name(rep["case"]["pdf_filename"])
        first = first_by_name.get(name)
        if not first:
            continue
        obs1 = {o["rule_id"]: o for o in first["tracks"][0]["observations"]}
        obs2 = {o["rule_id"]: o for o in rep["tracks"][0]["observations"]}
        for rid, o2 in obs2.items():
            o1 = obs1.get(rid)
            if not o1 or o1["exit"] != "JUDGED" or o2["exit"] != "JUDGED":
                continue
            s1 = (o1["result"] or {}).get("status")
            s2 = (o2["result"] or {}).get("status")
            if not s1 or not s2:
                continue
            bucket = per_rule.setdefault(rid, {"flips": 0, "n": 0})
            bucket["n"] += 1
            if s1 != s2:
                bucket["flips"] += 1
                flips.append(
                    {
                        "pdf_filename": rep["case"]["pdf_filename"],
                        "template_id": rep["case"]["template_id"],
                        "rule_id": rid,
                        "first": s1,
                        "second": s2,
                    }
                )

    return {
        "n_docs": len(repeat_records),
        "total_pairs": sum(v["n"] for v in per_rule.values()),
        "total_flips": sum(v["flips"] for v in per_rule.values()),
        "per_rule": dict(sorted(per_rule.items())),
        "flips": flips,
    }


def write_imported_run(
    out_dir: Path,
    run_id: str,
    records: list[dict[str, Any]],
    *,
    extra_meta: dict[str, Any] | None = None,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {
        "run_id": run_id,
        "reference_baseline": True,
        "source": "prod_letter_inspections",
        "config": {
            "letter_auto_sha": "04f3ed5",
            "ruleset_version": "v2-foundation-20",
            "env": {"LETTER_AUTO_DISABLED_RULES": PROD_DISABLED_RULES},
        },
        "accepted_at_override": TESTER_ACCEPTED_AT,
        "note": "测试方 2026-12-10 网页端运行参考基线（D55、F28）；RoHS 规则按当天 2026-12-10 口径判定，与逐份送检日期不同（spec §8.7）。",
        "rules": None,
        "cases": [r["case"]["label"] for r in records],
    }
    if extra_meta:
        meta.update(extra_meta)
    (out_dir / "_run.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    for rec in records:
        cid = rec["case"]["case_id"]
        (out_dir / f"{cid}.json").write_text(
            json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def import_tester_baseline(
    *,
    manifest_rows: list[dict[str, Any]],
    primary_rows: list[dict[str, Any]],
    correction_rows: list[dict[str, Any]],
    repeat_rows: list[dict[str, Any]],
    out_dir: Path = DEFAULT_OUT,
    repeat_out_dir: Path = DEFAULT_REPEAT_OUT,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """按批合并主批 + 模板修正批，生成参考基线与 n=2 稳定性记录。"""
    by_norm: dict[str, dict[str, Any]] = {}
    for row in manifest_rows:
        norm = _normalize_name(row["pdf_filename"])
        # 优先保留 Regression 集或已确认条目
        if norm not in by_norm or all(row["confirmed"].values()):
            by_norm[norm] = row

    merged_primary: dict[str, dict[str, Any]] = {}
    for r in primary_rows:
        merged_primary[_normalize_name(r["filename"])] = r
    for r in correction_rows:
        merged_primary[_normalize_name(r["filename"])] = r

    primary_records = [
        row_to_eval_record(r, by_norm) for r in merged_primary.values()
    ]
    repeat_records = [row_to_eval_record(r, by_norm) for r in repeat_rows]
    stability = compute_n2_stability(primary_records, repeat_records)

    write_imported_run(
        out_dir,
        out_dir.name,
        primary_records,
        extra_meta={"batches": ["1c7f0f", "92b9e9", "f7b859", "990c88", "31b58b (overlay)"]},
    )
    write_imported_run(
        repeat_out_dir,
        repeat_out_dir.name,
        repeat_records,
        extra_meta={"batches": ["05ed0a (n=2 repeat)"]},
    )
    (out_dir / "stability_n2.json").write_text(
        json.dumps(stability, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return primary_records, repeat_records, stability


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--repeat-out", type=Path, default=DEFAULT_REPEAT_OUT)
    args = parser.parse_args(argv)

    manifest_rows = [
        json.loads(line)
        for line in args.manifest.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    primary_rows = query_tester_batches_readonly(PRIMARY_PREFIXES)
    correction_rows = query_tester_batches_readonly((CORRECTION_PREFIX,))
    repeat_rows = query_tester_batches_readonly((REPEAT_PREFIX,))

    primary_recs, repeat_recs, stability = import_tester_baseline(
        manifest_rows=manifest_rows,
        primary_rows=primary_rows,
        correction_rows=correction_rows,
        repeat_rows=repeat_rows,
        out_dir=args.out,
        repeat_out_dir=args.repeat_out,
    )
    print(
        f"已导入测试方基线：{len(primary_recs)} 份写入 {args.out}；"
        f"复跑 {len(repeat_recs)} 份写入 {args.repeat_out}；"
        f"n=2 翻转 {stability['total_flips']}/{stability['total_pairs']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
