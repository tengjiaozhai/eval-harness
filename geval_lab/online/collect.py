"""在线评测第 1 步：只读采集生产 letter_inspections 与 Langfuse trace，执行四层清洗与脱敏。

运行环境：使用主 .venv（复用已锁定的 pymysql 与 langfuse，不修改主环境，不写生产库）。
  .venv/bin/python -m geval_lab.online.collect --since 2026-12-16 --tag last7d

四层清洗（对应 [[wiki/concepts/在线评测]]）：
  1. 格式修复：解析 report_json、统一时间锚点（UTC 日期）、拆解规则列表；
  2. 语义对齐：补齐 gate 拦截标记、rule_scope（doc_level / page_level）、Langfuse 可用性；
  3. 屏蔽干扰与脱敏：共享 Sanitizer 脱敏料号/供应商/文件名，剔除原始 filename 与 base64/bbox；
  4. 入口过滤：标出被 gate 拦截未执行的文档与仅统计非 PASS 说明的可评准入率。

产物（全部写入 geval_lab/runs/online/<tag>/，已在 .gitignore 中）：
  - records_clean.jsonl  文档级脱敏记录
  - rules_clean.jsonl    规则级脱敏记录（含关联到的 Langfuse 精简证据摘要）
  - summary.json         确定性在线质量聚合指标、证据缺口清单与版本对比
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from geval_lab.sanitize import Sanitizer, find_pii_leaks, rule_scope

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_OUT_ROOT = Path(__file__).resolve().parent.parent / "runs" / "online"
GATE_RULE = "COVER_TEMPLATE_IDENTITY"

# 按 probe 名或 span 名推断其归属的常见证据来源（不硬猜，仅标注 Langfuse 是否真实产生过模型/Agent 输出）。
LLM_PROBE_RULES = frozenset({
    "COVER_TEMPLATE_IDENTITY",
    "COVER_SIGNATURES",
    "DOCUMENT_QUALITY",
    "REQUIRED_SEALS",
    "FULL_DIMENSION_REPORT",
    "RELIABILITY_REPORT",
    "MATERIAL_DECLARATION_REQUIRED_FIELDS",
    "ROHS_VALIDITY",
    "DRAWING_COLOR_DESCRIPTION",
    "DRAWING_CRITICAL_MARKS",
})

# 纯 Python 规则在 Langfuse inspection.rule 上通常无 output（F2）。
_OBS_TO_RULE = {
    "drawing_page_quality": "DOCUMENT_QUALITY",
    "seal_region": "REQUIRED_SEALS",
    "vision_dimension_extract": "FULL_DIMENSION_REPORT",
    "report_table": "FULL_DIMENSION_REPORT",
    "material_table": "MATERIAL_DECLARATION_REQUIRED_FIELDS",
    "signature_region": "COVER_SIGNATURES",
    "cover_identity": "COVER_TEMPLATE_IDENTITY",
    "reliability_report": "RELIABILITY_REPORT",
    "color_drawing": "DRAWING_COLOR_DESCRIPTION",
    "cpk_validation": "DRAWING_CRITICAL_MARKS",
}


def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:10]


def _parse_iso_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    s = str(value).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(pct * (len(ordered) - 1)))))
    return round(ordered[idx], 1)


def _attr_map(obs: Any) -> dict[str, Any]:
    meta = getattr(obs, "metadata", None)
    if isinstance(meta, dict):
        attrs = meta.get("attributes")
        if isinstance(attrs, dict):
            return attrs
    return {}


def _compact_json_preview(obj: Any, limit: int = 380) -> str:
    if obj is None:
        return ""
    if isinstance(obj, str):
        text = obj.strip()
    else:
        try:
            text = json.dumps(obj, ensure_ascii=False)
        except TypeError:
            text = str(obj)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + " ...[truncated]"


def _obs_rule_hint(obs_name: str) -> str | None:
    low = obs_name.lower()
    for token, rule_id in _OBS_TO_RULE.items():
        if token in low:
            return rule_id
    return None


def extract_run_subtrees(trace_detail: Any) -> list[dict[str, Any]]:
    """把一条 Langfuse trace（可能是并发批量共享）按 inspection.run 拆分成独立子树。"""
    trace_id = str(getattr(trace_detail, "id", ""))
    observations = list(getattr(trace_detail, "observations", None) or [])
    if not observations:
        return []

    by_id = {str(o.id): o for o in observations}
    runs = [o for o in observations if getattr(o, "name", "") == "inspection.run"]
    if not runs:
        return []

    run_ids = {str(r.id) for r in runs}

    def _find_run_root(obs: Any) -> str | None:
        cur = obs
        seen: set[str] = set()
        while cur is not None:
            cid = str(getattr(cur, "id", ""))
            if cid in seen:
                return None
            seen.add(cid)
            if cid in run_ids:
                return cid
            pid = getattr(cur, "parent_observation_id", None)
            cur = by_id.get(str(pid)) if pid else None
        return None

    # 将每个 observation 归属到最近的 inspection.run 祖先。
    children: dict[str, list[Any]] = defaultdict(list)
    for o in observations:
        root_id = _find_run_root(o)
        if root_id:
            children[root_id].append(o)

    subtrees: list[dict[str, Any]] = []
    for run_obs in runs:
        rid = str(run_obs.id)
        attrs = _attr_map(run_obs)
        members = children.get(rid, [])
        rule_fp: set[tuple[str, str, str]] = set()
        ev_snippets: dict[str, list[str]] = defaultdict(list)
        input_tokens = 0
        output_tokens = 0
        cached_tokens = 0
        llm_calls = 0
        http_errors = 0
        json_parse_fail = 0
        schema_mismatch_fail = 0

        for m in members:
            name = str(getattr(m, "name", "") or "")
            mattrs = _attr_map(m)
            # 1. 规则状态指纹（用于匹配 DB 行）。
            if name == "inspection.rule":
                r_id = str(mattrs.get("rule.id") or "")
                r_st = str(mattrs.get("rule.status") or "")
                r_rc = str(mattrs.get("rule.reason_code") or "")
                if r_id and r_st:
                    rule_fp.add((r_id, r_st, r_rc))
                continue

            # 2. 效率与契约指标。
            usage = getattr(m, "usage_details", None) or {}
            if isinstance(usage, dict) and usage:
                input_tokens += int(usage.get("input") or 0)
                output_tokens += int(usage.get("output") or 0)
                cached_tokens += int(usage.get("input_cached_tokens") or 0)
            if name.startswith("VisionClient: http_post"):
                llm_calls += 1
                out_obj = getattr(m, "output", None)
                if isinstance(out_obj, dict):
                    input_tokens += int(out_obj.get("input_tokens") or 0)
                    output_tokens += int(out_obj.get("output_tokens") or 0)
                    if out_obj.get("status") != "success" or (out_obj.get("http_status") or 200) != 200:
                        http_errors += 1
            elif name.startswith(("ExtractProbe: query", "AgentProbe:")):
                llm_calls += 1

            json_parse_fail += int(mattrs.get("extract.sdk_json_parse_failures") or 0)
            schema_mismatch_fail += int(mattrs.get("extract.sdk_schema_mismatch_failures") or 0)

            # 3. 抽取可用作 Evidence 的结构化输出片段。
            parent = by_id.get(str(getattr(m, "parent_observation_id", "") or ""))
            parent_name = str(getattr(parent, "name", "") or "") if parent else ""
            hint_rule = _obs_rule_hint(name) or (_obs_rule_hint(parent_name) if name == "StructuredOutput" else None)
            if not hint_rule:
                continue
            # StructuredOutput 把真实 JSON 放在 input；其余通常在 output。
            payload = getattr(m, "input", None) if name == "StructuredOutput" else getattr(m, "output", None)
            if payload is None or payload == "":
                continue
            if name.startswith("VisionClient: http_post") or name == "ExtractProbe: query":
                continue
            preview = _compact_json_preview(payload)
            if preview and len(ev_snippets[hint_rule]) < 3:
                ev_snippets[hint_rule].append(f"{name}: {preview}")

        subtrees.append({
            "trace_id": trace_id,
            "run_obs_id": rid,
            "is_single_run_trace": len(runs) == 1,
            "template_id": str(attrs.get("template_id") or ""),
            "git_sha": str(attrs.get("git.sha") or getattr(trace_detail, "release", "") or ""),
            "git_dirty": str(attrs.get("git.dirty") or ""),
            "started_at": _parse_iso_dt(getattr(run_obs, "start_time", None)),
            "rule_fp": rule_fp,
            "evidence_snippets": dict(ev_snippets),
            "telemetry": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cached_tokens": cached_tokens,
                "llm_calls": llm_calls,
                "http_errors": http_errors,
                "sdk_json_parse_failures": json_parse_fail,
                "sdk_schema_mismatch_failures": schema_mismatch_fail,
            },
        })
    return subtrees


def match_db_rows_to_subtrees(
    db_rows: list[dict[str, Any]],
    subtrees: list[dict[str, Any]],
) -> dict[int, tuple[dict[str, Any] | None, str, float]]:
    """把 DB 记录与 Langfuse inspection.run 子树做保守一对一匹配（宁缺毋滥）。"""
    # 计算候选得分：同模板、时间差、规则指纹重合率（Jaccard）。
    candidates: list[tuple[float, float, int, int]] = []
    for r_idx, row in enumerate(db_rows):
        report = row.get("report") or {}
        db_fp = {
            (str(it.get("rule_id") or ""), str(it.get("status") or ""), str(it.get("reason_code") or ""))
            for it in (report.get("results") or [])
            if it.get("rule_id") and it.get("status")
        }
        db_ts = _parse_iso_dt(row.get("started_at"))
        for s_idx, st in enumerate(subtrees):
            if st["template_id"] and row["template_id"] and st["template_id"] != row["template_id"]:
                continue
            dt_s = abs((db_ts - st["started_at"]).total_seconds()) if (db_ts and st["started_at"]) else 999999.0
            if dt_s > 600:  # 超过 10 分钟不强凑
                continue
            lf_fp = st["rule_fp"]
            union = db_fp | lf_fp
            jaccard = (len(db_fp & lf_fp) / len(union)) if union else 0.0
            # 单条 trace 放宽到 >= 0.70 且时间差 <= 60s；并发批量 trace 要求指纹重合 >= 0.80。
            min_j = 0.70 if (st["is_single_run_trace"] and dt_s <= 60) else 0.80
            if jaccard >= min_j:
                candidates.append((jaccard, -dt_s, r_idx, s_idx))

    candidates.sort(reverse=True)
    used_rows: set[int] = set()
    used_subs: set[int] = set()
    result: dict[int, tuple[dict[str, Any] | None, str, float]] = {}

    for jaccard, neg_dt, r_idx, s_idx in candidates:
        if r_idx in used_rows or s_idx in used_subs:
            continue
        used_rows.add(r_idx)
        used_subs.add(s_idx)
        st = subtrees[s_idx]
        dt_s = -neg_dt
        quality = (
            "exact_single_trace"
            if (st["is_single_run_trace"] and dt_s <= 60 and jaccard >= 0.85)
            else "matched_batch_subtree"
        )
        result[db_rows[r_idx]["id"]] = (st, quality, round(jaccard, 3))

    for row in db_rows:
        result.setdefault(row["id"], (None, "unmatched", 0.0))
    return result


def clean_and_aggregate(
    db_rows: list[dict[str, Any]],
    subtrees: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """执行四层数据清洗、脱敏与确定性在线指标聚合（纯函数，便于离线单测）。"""
    matches = match_db_rows_to_subtrees(db_rows, subtrees)
    records_clean: list[dict[str, Any]] = []
    rules_clean: list[dict[str, Any]] = []

    daily_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"docs": 0, "gate_stopped": 0, "elapsed_ms": [], "rules": 0, "pass": 0, "fail": 0, "inconclusive": 0, "not_checked": 0, "shas": Counter()}
    )
    sha_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"docs": 0, "gate_stopped": 0, "elapsed_ms": [], "rules": 0, "pass": 0, "fail": 0, "inconclusive": 0, "not_checked": 0}
    )
    rule_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"total": 0, "pass": 0, "fail": 0, "inconclusive": 0, "not_checked": 0, "non_pass_with_lf": 0, "non_pass_total": 0}
    )
    match_quality_counts: Counter[str] = Counter()
    doc_status_counts: Counter[str] = Counter()
    all_elapsed: list[float] = []
    total_telemetry = Counter()
    matched_docs_with_tel = 0
    leaks_blocked = 0

    for row in db_rows:
        san = Sanitizer()
        report = row.get("report") or {}
        results = list(report.get("results") or [])
        dt = _parse_iso_dt(row.get("started_at"))
        day_str = dt.strftime("%Y-%m-%d") if dt else "unknown"
        git_sha = str(row.get("git_sha") or "").strip()
        sha_short = git_sha[:8] if git_sha else "<none>"

        st, match_quality, match_score = matches[row["id"]]
        match_quality_counts[match_quality] += 1
        gate_stopped = any(
            r.get("rule_id") == GATE_RULE and r.get("status") == "FAIL" for r in results
        )
        doc_key = f"doc-{_short_hash(str(row['id']) + ':' + str(row.get('filename') or ''))}"
        batch_key = f"batch-{_short_hash(str(row.get('batch_id') or ''))}" if row.get("batch_id") else None
        elapsed_ms = float(row.get("elapsed_ms") or 0)
        all_elapsed.append(elapsed_ms)
        doc_status_counts[str(row.get("status") or "UNKNOWN")] += 1

        ds = daily_stats[day_str]
        ds["docs"] += 1
        ds["gate_stopped"] += int(gate_stopped)
        ds["elapsed_ms"].append(elapsed_ms)
        ds["shas"][sha_short] += 1

        ss = sha_stats[sha_short]
        ss["docs"] += 1
        ss["gate_stopped"] += int(gate_stopped)
        ss["elapsed_ms"].append(elapsed_ms)

        tel = st["telemetry"] if st else None
        if tel:
            matched_docs_with_tel += 1
            for k, v in tel.items():
                total_telemetry[k] += int(v or 0)

        doc_counts = Counter()
        for r in results:
            rid = str(r.get("rule_id") or "")
            status = str(r.get("status") or "UNKNOWN")
            rc = str(r.get("reason_code") or "")
            next_action = r.get("next_action")
            msg_raw = str(r.get("message") or "")
            clean_msg = san.sanitize_text(msg_raw)

            lf_snips = (st["evidence_snippets"].get(rid) or []) if st else []
            clean_lf = san.sanitize_text(" | ".join(lf_snips)) if lf_snips else ""
            if len(clean_lf) > 1000:
                clean_lf = clean_lf[:990].rstrip() + " ...[trunc]"

            # 静态脱敏复核：若极端 OCR 文本仍命中疑似敏感模式，记录并掩蔽。
            leaks = find_pii_leaks(clean_msg + "\n" + clean_lf)
            if leaks:
                leaks_blocked += len(leaks)
                for lk in leaks:
                    _, val = lk.split(":", 1)
                    if val and len(val) >= 3:
                        clean_msg = clean_msg.replace(val, "[REDACTED]")
                        clean_lf = clean_lf.replace(val, "[REDACTED]")

            doc_counts[status] += 1
            rs = rule_stats[rid]
            rs["total"] += 1
            st_key = status.lower()
            if st_key in ("pass", "fail", "inconclusive", "not_checked"):
                rs[st_key] += 1
                ds[st_key] += 1
                ss[st_key] += 1
            ds["rules"] += 1
            ss["rules"] += 1

            is_non_pass = status in ("FAIL", "INCONCLUSIVE")
            has_lf_ev = bool(clean_lf)
            if is_non_pass:
                rs["non_pass_total"] += 1
                if has_lf_ev:
                    rs["non_pass_with_lf"] += 1

            rules_clean.append({
                "sample_id": f"on-{row['id']}-{rid}",
                "doc_key": doc_key,
                "db_id": row["id"],
                "batch_key": batch_key,
                "day": day_str,
                "inspected_at": str(row.get("started_at") or ""),
                "template_id": str(row.get("template_id") or ""),
                "git_sha": sha_short,
                "rule_id": rid,
                "rule_scope": rule_scope(rid),
                "status": status,
                "reason_code": rc,
                "next_action": next_action,
                "message": clean_msg,
                "gate_stopped_doc": gate_stopped,
                "langfuse_match": match_quality,
                "has_langfuse_evidence": has_lf_ev,
                "langfuse_evidence_summary": clean_lf,
                "expected_ev_source": "llm_or_vision" if rid in LLM_PROBE_RULES else "python_local",
            })

        records_clean.append({
            "doc_key": doc_key,
            "db_id": row["id"],
            "batch_key": batch_key,
            "day": day_str,
            "inspected_at": str(row.get("started_at") or ""),
            "template_id": str(row.get("template_id") or ""),
            "git_sha": sha_short,
            "ruleset_version": str(report.get("ruleset_version") or ""),
            "status": str(row.get("status") or ""),
            "gate_stopped": gate_stopped,
            "elapsed_ms": elapsed_ms,
            "rule_total": len(results),
            "rule_counts": dict(doc_counts),
            "langfuse_match": match_quality,
            "langfuse_jaccard": match_score,
            "langfuse_trace_id": st["trace_id"] if st else None,
            "telemetry": tel,
        })

    total_rules = sum(rs["total"] for rs in rule_stats.values())
    total_inc = sum(rs["inconclusive"] for rs in rule_stats.values())
    total_nc = sum(rs["not_checked"] for rs in rule_stats.values())
    total_fail = sum(rs["fail"] for rs in rule_stats.values())
    total_pass = sum(rs["pass"] for rs in rule_stats.values())
    non_pass_items = [x for x in rules_clean if x["status"] in ("FAIL", "INCONCLUSIVE")]
    non_pass_with_lf = sum(1 for x in non_pass_items if x["has_langfuse_evidence"])
    non_pass_llm_expected = sum(1 for x in non_pass_items if x["expected_ev_source"] == "llm_or_vision")
    non_pass_py_expected = sum(1 for x in non_pass_items if x["expected_ev_source"] == "python_local")

    def _finalize_bucket(bucket: dict[str, Any]) -> dict[str, Any]:
        el = bucket["elapsed_ms"]
        n_rules = bucket["rules"] or 1
        out = {
            "docs": bucket["docs"],
            "gate_stopped": bucket["gate_stopped"],
            "rules": bucket["rules"],
            "pass": bucket["pass"],
            "fail": bucket["fail"],
            "inconclusive": bucket["inconclusive"],
            "not_checked": bucket["not_checked"],
            "inc_rate": round(bucket["inconclusive"] / n_rules, 4),
            "fail_rate": round(bucket["fail"] / n_rules, 4),
            "nc_rate": round(bucket["not_checked"] / n_rules, 4),
            "p50_ms": _percentile(el, 0.50),
            "p95_ms": _percentile(el, 0.95),
        }
        if "shas" in bucket:
            out["shas"] = dict(bucket["shas"])
        return out

    evidence_gaps = []
    for rid, rs in sorted(rule_stats.items(), key=lambda kv: (-kv[1]["non_pass_total"], kv[0])):
        src = "llm_or_vision" if rid in LLM_PROBE_RULES else "python_local"
        gap_reason = (
            "ok_partial_langfuse"
            if (src == "llm_or_vision" and rs["non_pass_with_lf"] > 0)
            else ("langfuse_missing_or_unmatched" if src == "llm_or_vision" else "local_probe_no_langfuse_output")
        )
        evidence_gaps.append({
            "rule_id": rid,
            "source": src,
            **rs,
            "gap_reason": gap_reason,
        })

    summary = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "docs_total": len(records_clean),
        "doc_status_counts": dict(doc_status_counts),
        "gate_stopped_docs": sum(1 for r in records_clean if r["gate_stopped"]),
        "elapsed_p50_ms": _percentile(all_elapsed, 0.50),
        "elapsed_p95_ms": _percentile(all_elapsed, 0.95),
        "rules_total": total_rules,
        "rule_status_counts": {"PASS": total_pass, "FAIL": total_fail, "INCONCLUSIVE": total_inc, "NOT_CHECKED": total_nc},
        "inc_rate": round(total_inc / max(1, total_rules), 4),
        "nc_rate": round(total_nc / max(1, total_rules), 4),
        "fail_rate": round(total_fail / max(1, total_rules), 4),
        "langfuse_match_counts": dict(match_quality_counts),
        "admission": {
            "non_pass_evaluable_for_actionability_clarity": len(non_pass_items),
            "non_pass_with_langfuse_evidence": non_pass_with_lf,
            "non_pass_without_evidence_na": len(non_pass_items) - non_pass_with_lf,
            "faithfulness_admission_rate": round(non_pass_with_lf / max(1, len(non_pass_items)), 4),
            "non_pass_llm_expected": non_pass_llm_expected,
            "non_pass_python_expected": non_pass_py_expected,
        },
        "pii_patterns_redacted": leaks_blocked,
        "telemetry": {
            "matched_docs": matched_docs_with_tel,
            **dict(total_telemetry),
            "avg_input_tokens_per_doc": round(total_telemetry["input_tokens"] / max(1, matched_docs_with_tel), 1),
            "avg_output_tokens_per_doc": round(total_telemetry["output_tokens"] / max(1, matched_docs_with_tel), 1),
        },
        "by_day": {k: _finalize_bucket(v) for k, v in sorted(daily_stats.items())},
        "by_git_sha": {k: _finalize_bucket(v) for k, v in sorted(sha_stats.items())},
        "evidence_gaps": evidence_gaps,
    }
    return records_clean, rules_clean, summary


def fetch_db_rows_readonly(since: str) -> list[dict[str, Any]]:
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
            cur.execute(
                f"SELECT id, filename, template_id, status, started_at, finished_at, elapsed_ms, batch_id, git_sha, report_json "
                f"FROM `{cfg['table']}` WHERE started_at >= %s ORDER BY started_at ASC, id ASC",
                (since,),
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    return [
        {
            "id": int(r[0]),
            "filename": str(r[1] or ""),
            "template_id": str(r[2] or ""),
            "status": str(r[3] or ""),
            "started_at": str(r[4] or ""),
            "finished_at": str(r[5] or ""),
            "elapsed_ms": int(r[6] or 0),
            "batch_id": str(r[7] or "") if r[7] else "",
            "git_sha": str(r[8] or "") if r[8] else "",
            "report": json.loads(r[9]) if isinstance(r[9], str) else (r[9] or {}),
        }
        for r in rows
    ]


def fetch_langfuse_subtrees_readonly(since: str) -> tuple[list[dict[str, Any]], int]:
    import httpx
    from langfuse import Langfuse
    from letter_auto.providers.ocr import dotenv_value

    lf_url = dotenv_value("LANGFUSE_BASE_URL")
    lf_pk = dotenv_value("LANGFUSE_PUBLIC_KEY")
    lf_sk = dotenv_value("LANGFUSE_SECRET_KEY")
    if not (lf_url and lf_pk and lf_sk):
        print("Langfuse 未配置，跳过 trace 采集。", flush=True)
        return [], 0

    from_dt = _parse_iso_dt(since) or datetime(2026, 12, 16, tzinfo=timezone.utc)
    lf = Langfuse(
        base_url=lf_url,
        public_key=lf_pk,
        secret_key=lf_sk,
        httpx_client=httpx.Client(trust_env=False, timeout=30.0),
    )
    res = lf.api.trace.list(limit=100, from_timestamp=from_dt)
    traces = [t for t in res.data if str(getattr(t, "name", "")).startswith("Inspection:")]
    all_subtrees: list[dict[str, Any]] = []
    for idx, t in enumerate(traces, 1):
        detail = lf.api.trace.get(t.id)
        all_subtrees.extend(extract_run_subtrees(detail))
        if idx % 10 == 0 or idx == len(traces):
            print(f"Langfuse trace fetched: {idx}/{len(traces)}", flush=True)
    return all_subtrees, len(traces)


def main() -> None:
    parser = argparse.ArgumentParser(description="只读采集生产历史记录与 Langfuse trace，执行四层清洗")
    parser.add_argument("--since", default="2026-12-16", help="起始日期（YYYY-MM-DD）")
    parser.add_argument("--tag", default="last7d", help="输出子目录标签")
    parser.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT)
    args = parser.parse_args()

    print(f"[1/3] 只读查询生产库 letter_inspections (since={args.since})...", flush=True)
    db_rows = fetch_db_rows_readonly(args.since)
    print(f"  DB 记录数: {len(db_rows)}", flush=True)

    print(f"[2/3] 只读拉取自托管 Langfuse traces (since={args.since})...", flush=True)
    subtrees, trace_count = fetch_langfuse_subtrees_readonly(args.since)
    print(f"  Langfuse traces: {trace_count}, 拆出 inspection.run 子树: {len(subtrees)}", flush=True)

    print("[3/3] 执行四层清洗、保守对齐与脱敏聚合...", flush=True)
    records_clean, rules_clean, summary = clean_and_aggregate(db_rows, subtrees)
    summary["since"] = args.since
    summary["tag"] = args.tag
    summary["langfuse_traces_fetched"] = trace_count
    summary["langfuse_subtrees_extracted"] = len(subtrees)

    out_dir = args.out_root / args.tag
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "records_clean.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records_clean) + ("\n" if records_clean else ""),
        encoding="utf-8",
    )
    (out_dir / "rules_clean.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rules_clean) + ("\n" if rules_clean else ""),
        encoding="utf-8",
    )
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved clean online eval dataset -> {out_dir}")
    print(json.dumps({
        "docs": summary["docs_total"],
        "rules": summary["rules_total"],
        "inc_rate": summary["inc_rate"],
        "nc_rate": summary["nc_rate"],
        "langfuse_match": summary["langfuse_match_counts"],
        "admission": summary["admission"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
