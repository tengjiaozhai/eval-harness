"""按确认过的黄金标注评分，使用本地运行记录，无需重跑检测。

用法：
  .venv/bin/python -m harness.score records/s3-slice-01
  .venv/bin/python -m harness.score records/candidate --baseline records/baseline

输出稳定的 JSON。门禁退化返回 1，输入无效或两次计分范围不同时返回 2。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Mapping
from fractions import Fraction
from pathlib import Path

from harness.golden import CaseGolden, RuleGolden, load_goldens

ROOT = Path(__file__).resolve().parent.parent
GATE = "COVER_TEMPLATE_IDENTITY"
PRE_GATE = ("FILE_PART_NUMBER", "DOCUMENT_PART_NUMBER_CONSISTENCY")
DIAGNOSTIC_RULES = {"FULL_DIMENSION_REPORT", "DRAWING_CRITICAL_MARKS"}
OCR_FAILURE = "OCR_PREPARATION_FAILED"
DECISIONS = {"PASS", "FAIL"}
VERDICTS = DECISIONS | {"INCONCLUSIVE"}
TRACKS = ("production", "gate_off")


def _sample(count: int, n: int) -> dict:
    """保留分子、分母，n 为 0 表示无样本。"""
    return {"count": count, "n": n}


def _defect_score(gold: RuleGolden, result: dict, verdict: str | None) -> dict | None:
    # S3 的 RuleResult 没有结构化缺陷对象，不能从 message 或仅凭 reason_code 判定对象匹配。
    if verdict == "FAIL" and result.get("defects") is None:
        return None
    expected = {item.object.strip(): item.reason_code for item in gold.defects}
    actual = {}
    if verdict == "FAIL":
        actual = {item["object"].strip(): item.get("reason_code") for item in result["defects"]}
    shared = expected.keys() & actual.keys()
    codes = [key for key in shared if expected[key] is not None]
    return {
        "matched": len(shared),
        "expected": len(expected),
        "reported": len(actual),
        "reason_code_agreement": _sample(sum(expected[key] == actual[key] for key in codes), len(codes)),
    }


def _point(
    case_id: str, rule_id: str, gold: RuleGolden, observation: dict, event: dict | None, failed: bool
) -> dict:
    exit_type = observation.get("exit", "MISSING")
    reason = observation.get("reason")
    result = observation.get("result") or {}
    actual = result.get("status")
    if exit_type == "JUDGED" and actual not in VERDICTS:
        raise ValueError(f"{case_id}/{rule_id}: JUDGED 必须有有效结论")

    verdict = actual if exit_type == "JUDGED" and not failed else None
    system_applicable = None
    if not failed:
        if exit_type in {"JUDGED", "NOT_CHECKED", OCR_FAILURE}:
            system_applicable = True
        elif exit_type == "NOT_APPLICABLE" or (
            exit_type == "SKIPPED" and reason in {"SECTION_TRIMMED", "ACTIVATION_FALSE"}
        ):
            system_applicable = False

    acceptable = gold.acceptable.values if gold.acceptable else [gold.verdict]
    if gold.applicable:
        correct = verdict is not None and verdict in acceptable
    else:
        correct = system_applicable is False
    abstained = verdict == "INCONCLUSIVE"
    reasonable = abstained and gold.applicable and (gold.readability != "readable" or gold.evidence_conflict)
    if event and gold.applicable:
        event["affected_rules"].append(rule_id)

    return {
        "case_id": case_id,
        "rule_id": rule_id,
        "applicable": gold.applicable,
        "system_applicable": system_applicable,
        "expected": gold.verdict,
        "actual": actual,
        "exit": exit_type,
        "reason": reason or result.get("reason_code"),
        "correct": correct,
        "completed": verdict is not None,
        "decided": verdict in DECISIONS,
        "miss": gold.verdict == "FAIL" and not correct,
        "false_alarm": verdict == "FAIL" and not correct,
        "abstained": abstained,
        "reasonable_abstention": reasonable,
        "defects": _defect_score(gold, result, verdict),
        "root_event": event["id"] if event and gold.applicable else None,
    }


def _score_track(
    case: dict, golden: CaseGolden, track: dict, selected: list[str] | None, needs_review: set[tuple[str, str]]
) -> dict:
    case_id = golden.case_id
    track_name = track["track"]
    plan = track["expected_rule_ids"]
    observations = track["observations"]
    by_rule = {obs["rule_id"]: obs for obs in observations}
    if len(by_rule) != len(observations) or len(set(plan)) != len(plan) or by_rule.keys() - set(plan):
        raise ValueError(f"{case_id}/{track_name}: 规则计划或观测有重复或计划外条目")

    gate_gold = golden.rules.get(GATE)
    gate_expected = gate_gold.verdict if gate_gold and gate_gold.annotation_status == "confirmed" else None
    gate_actual = (by_rule.get(GATE, {}).get("result") or {}).get("status")
    gate_index = plan.index(GATE) if GATE in plan else len(plan)
    # 黄金 gate 应拦时，以计划顺序隔离下游，保留 gate 前已应执行的规则（D52）。
    if track_name == "production" and gate_expected == "FAIL":
        plan = plan[:gate_index + 1]

    def event(kind: str) -> dict:
        return {"id": f"{case_id}/{track_name}/{kind}", "case_id": case_id, "kind": kind, "affected_rules": []}

    error = track["error"]
    ocr_failure = any(obs["exit"] == OCR_FAILURE for obs in observations)
    execution_event = event(error["type"] if error else OCR_FAILURE) if error or ocr_failure else None
    false_stop = event("GATE_FALSE_STOP") if gate_expected == "PASS" and gate_actual == "FAIL" and not error else None
    date_confirmed = case.get("accepted_at") and case.get("confirmed", {}).get("accepted_at", True)
    rows = []
    for rule_id in sorted(plan):
        annotation = golden.rules.get(rule_id)
        if annotation is None or (selected is not None and rule_id not in selected):
            continue
        if annotation.annotation_status == "needs_review":
            needs_review.add((case_id, rule_id))
            continue
        if rule_id == "FILE_PART_NUMBER" and golden.filename_synthetic:
            continue
        if rule_id == "ROHS_VALIDITY" and not date_confirmed:
            continue
        obs = by_rule.get(rule_id, {})
        root = None
        if error or obs.get("exit") == OCR_FAILURE:
            root = execution_event
        elif obs.get("reason") == "GATE_STOPPED":
            root = false_stop
        rows.append(_point(case_id, rule_id, annotation, obs, root, bool(error)))
    events = [root for root in (execution_event, false_stop) if root is not None]
    for root in events:
        root["affected_rule_count"] = len(root["affected_rules"])
    return {
        "case_id": case_id,
        "template_id": golden.template_id,
        "material_family": case.get("material_family"),
        "rules": rows,
        "document_failed": execution_event is not None,
        "root_events": events,
    }


def _metrics(documents: list[dict]) -> dict:
    rows = [row for doc in documents for row in doc["rules"]]
    required = [row for row in rows if row["applicable"]]
    completed_docs = [row for doc in documents if not doc["document_failed"] for row in doc["rules"]]
    positives = [row for row in rows if row["expected"] == "FAIL"]
    flagged = [row for row in rows if row["completed"] and row["actual"] == "FAIL"]
    true_positives = sum(row["expected"] == "FAIL" for row in flagged)
    abstentions = [row for row in required if row["abstained"]]
    defects = [row["defects"] for row in rows if row["defects"] is not None]
    matched = sum(d["matched"] for d in defects)
    return {
        "documents": len(documents),
        "document_failures": sum(doc["document_failed"] for doc in documents),
        "accuracy": _sample(sum(row["correct"] for row in rows), len(rows)),
        "accuracy_completed_documents": _sample(sum(row["correct"] for row in completed_docs), len(completed_docs)),
        "applicability_accuracy": _sample(sum(row["applicable"] == row["system_applicable"] for row in rows), len(rows)),
        "misses": sum(row["miss"] for row in rows),
        "false_alarms": sum(row["false_alarm"] for row in rows),
        "recall": _sample(true_positives, len(positives)),
        "precision": _sample(true_positives, len(flagged)),
        "decision_coverage": _sample(sum(row["decided"] for row in required), len(required)),
        "required_completion": _sample(sum(row["completed"] for row in required), len(required)),
        "reasonable_abstention": _sample(sum(row["reasonable_abstention"] for row in abstentions), len(abstentions)),
        "unreasonable_abstentions": sum(
            not row["reasonable_abstention"] and row["rule_id"] not in DIAGNOSTIC_RULES for row in abstentions
        ),
        "defect_recall": _sample(matched, sum(d["expected"] for d in defects)),
        "defect_precision": _sample(matched, sum(d["reported"] for d in defects)),
        "defect_objects_unavailable": len(rows) - len(defects),
        "reason_code_agreement": _sample(
            sum(d["reason_code_agreement"]["count"] for d in defects),
            sum(d["reason_code_agreement"]["n"] for d in defects),
        ),
    }


def _track_report(documents: list[dict]) -> dict:
    rows = [row for doc in documents for row in doc["rules"]]
    diagnostics = {}
    for rule_id in sorted(DIAGNOSTIC_RULES):
        points = [row for row in rows if row["rule_id"] == rule_id and row["applicable"]]
        if points:
            judged = [row for row in points if row["decided"]]
            diagnostics[rule_id] = {
                "abstention": _sample(sum(row["abstained"] for row in points), len(points)),
                "decision_accuracy": _sample(sum(row["correct"] for row in judged), len(judged)),
            }

    groups = {}
    for field in ("template_id", "material_family"):
        grouped: dict[str, list[dict]] = {}
        for doc in documents:
            if value := doc[field]:
                grouped.setdefault(value, []).append(doc)
        groups[field] = {value: _metrics(bucket) for value, bucket in grouped.items()}
    return {
        "case_ids": [doc["case_id"] for doc in documents],
        "metrics": _metrics(documents),
        "diagnostics": diagnostics,
        "groups": groups,
        "root_events": [event for doc in documents for event in doc["root_events"]],
        "rules": rows,
    }


def score(
    records: Iterable[dict], goldens: Mapping[str, CaseGolden], *, rules: list[str] | None = None
) -> dict:
    """按运行计划与已确认黄金标注评分。门禁只比较 production 轨。"""
    scored: dict[str, list[dict]] = {name: [] for name in TRACKS}
    excluded = []
    needs_review: set[tuple[str, str]] = set()
    seen = set()
    for record in sorted(records, key=lambda entry: entry["case"]["case_id"]):
        case = record["case"]
        case_id = case["case_id"]
        if case_id in seen:
            raise ValueError(f"{case_id}: 用例记录重复")
        seen.add(case_id)

        golden = goldens.get(case_id)
        if golden is None:
            excluded.append({"case_id": case_id, "reason": "no_golden"})
            continue
        if any(case[key] != getattr(golden, key) for key in ("file_sha256", "pdf_filename", "template_id")):
            raise ValueError(f"{case_id}: 记录的用例身份与黄金标注不一致")
        if case.get("accepted_at") and golden.accepted_at and case["accepted_at"] != golden.accepted_at:
            excluded.append({"case_id": case_id, "reason": "accepted_at_mismatch"})
            continue

        tracks = record["tracks"]
        if not tracks and record.get("skipped"):
            excluded.append({"case_id": case_id, "reason": "no_selected_rules"})
            continue
        if not tracks and record.get("runner_error"):
            # 运行器在生成计划前失败。切片内只有两个前置规则，按黄金中已选的规则计 ITT。
            order = (*PRE_GATE, GATE)
            plan = sorted(golden.rules, key=lambda rule: (order.index(rule) if rule in order else len(order), rule))
            if rules is not None:
                plan = [rule for rule in plan if rule in rules]
            tracks = [{
                "track": "production", "expected_rule_ids": plan, "observations": [], "error": {"type": "RUNNER_ERROR"},
            }]
        track_names = [track["track"] for track in tracks]
        if "production" not in track_names or len(track_names) != len(set(track_names)) or set(track_names) - set(TRACKS):
            raise ValueError(f"{case_id}: 评测运行轨缺失、重复或名称不合法")
        for track in tracks:
            scored[track["track"]].append(_score_track(case, golden, track, rules, needs_review))
    return {
        "evidence_level": "E1",
        "scope": "本次运行与已确认黄金标注重合的用例和规则，诊断轨单列",
        "limit": "单次运行，只描述本批样本",
        "excluded": excluded,
        "needs_review": [{"case_id": case_id, "rule_id": rule_id} for case_id, rule_id in sorted(needs_review)],
        **{name: _track_report(documents) for name, documents in scored.items()},
    }


def compare_scores(baseline: dict, candidate: dict) -> dict:
    """比较同一批用例、同一计分范围下的 D62 门禁与诊断项弃判率。"""
    def row_keys(track: dict) -> list[tuple]:
        return [(row["case_id"], row["rule_id"], row["expected"], row["applicable"]) for row in track["rules"]]

    base, new = baseline["production"], candidate["production"]
    if not base["rules"] or base["case_ids"] != new["case_ids"] or row_keys(base) != row_keys(new):
        raise ValueError("门禁需要相同且非空的 production 计分范围")

    def ratio(sample: dict) -> Fraction:
        return Fraction(sample["count"], sample["n"] or 1)

    before, after = base["metrics"], new["metrics"]
    regressions = [
        field for field in ("misses", "false_alarms", "unreasonable_abstentions", "document_failures")
        if after[field] > before[field]
    ]
    regressions.extend(
        field for field in ("decision_coverage", "required_completion") if ratio(after[field]) < ratio(before[field])
    )
    regressions.extend(
        f"diagnostic_abstention:{rule_id}"
        for rule_id, diagnostic in base["diagnostics"].items()
        if ratio(new["diagnostics"][rule_id]["abstention"]) > ratio(diagnostic["abstention"])
    )
    return {"passed": not regressions, "regressions": regressions}


def dump_score(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _load_run(directory: Path, goldens: Mapping[str, CaseGolden]) -> dict:
    meta = json.loads((directory / "_run.json").read_text(encoding="utf-8"))
    records = []
    for path in sorted(directory.glob("case-*.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        if path.stem != item["case"]["case_id"]:
            raise ValueError(f"{path.name}: 文件名与用例身份不一致")
        records.append(item)
    if sorted(record["case"]["label"] for record in records) != sorted(meta["cases"]):
        raise ValueError(f"{directory}: 运行记录不完整或与 _run.json 的用例列表不一致")
    return score(records, goldens, rules=meta["rules"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="包含 _run.json 的运行记录目录")
    parser.add_argument("--goldens", type=Path, default=ROOT / "goldens")
    parser.add_argument("--baseline", type=Path, help="可选的门禁对照运行目录")
    args = parser.parse_args(argv)

    try:
        goldens = load_goldens(args.goldens)
        report = _load_run(args.run, goldens)
        if args.baseline is not None:
            report["gate"] = compare_scores(_load_run(args.baseline, goldens), report)
    except (KeyError, OSError, ValueError) as exc:
        print(f"评分失败：{exc}", file=sys.stderr)
        return 2
    sys.stdout.write(dump_score(report))
    return 1 if args.baseline is not None and not report["gate"]["passed"] else 0


if __name__ == "__main__":
    sys.exit(main())
