"""P1 第 1 片。运行 .venv/bin/python -B -m harness.p1_replay，只向标准输出打印报告。"""

from __future__ import annotations

import json
from datetime import date
from itertools import zip_longest
from pathlib import Path

from letter_auto.v2 import evidence
from letter_auto.v2 import rules as _rules  # noqa: F401 — 注册生产 Judge
from letter_auto.v2.rule import TemplateParams, get_rule
from letter_auto.v2.template_loader import load_template

from harness.golden import load_goldens

ROOT = Path(__file__).resolve().parents[1]
TOP3 = {
    "FULL_DIMENSION_REPORT": (
        "drawing_pages、report_found、report_page、dimensions[]（dimension_id、nominal_text、"
        "tolerance_text）、report_rows[]（page_no、row、dimension_id、spec_text、samples[].raw、samples[].readability）"
        "（evidence.py:575–611、650–665）"
    ),
    "DOCUMENT_QUALITY": (
        "target_pages、pages[]（page_no、subject_state、dimension_state、symbol_state、table_state、"
        "text_description_state、extent_state、obstruction_state、issues）（evidence.py:493–525）"
    ),
    "REQUIRED_SEALS": "pages[]（page_no、scope、seals[].ink_class、seals[].readable）（evidence.py:429–460）",
}


def restore(observation):
    saved = observation["evidence"]
    model = getattr(evidence, saved["type"])
    assert issubclass(model, evidence.Evidence)
    return model.model_validate(saved["data"])


def evaluate(case, rule_id, facts):
    template = load_template(case["template_id"])
    params = TemplateParams(
        template_id=case["template_id"],
        form_id=template.form_id,
        form_version=template.form_version,
        accepted_at=date.fromisoformat(case["accepted_at"]),
    )
    return get_rule(rule_id).evaluate(facts, params)


def replay(directory: Path):
    """S6 与 P1 共用同一批记录的还原、参数构造和结论核对逻辑。"""
    meta = json.loads((directory / "_run.json").read_text(encoding="utf-8"))
    config = meta["config"]
    assert config["letter_auto_sha"] == "5b7fc990b3b6a77e404a2fe7b5d32547413586a7"
    assert (
        config["letter_auto_src_diff_sha256"]
        == "6f10887696742fea8de4e3033fefff755d05400b547ba1eed3fb4a0760920898"
    )
    records = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(directory.glob("case-*.json"))
    ]
    assert sorted(record["case"]["label"] for record in records) == sorted(
        meta["cases"]
    )

    judged = {}
    mismatches = {}
    skipped = 0
    for record in records:
        case = record["case"]
        for track in record["tracks"]:
            assert track["error"] is None
            for observation in track["observations"]:
                if observation["exit"] == "SKIPPED":
                    assert observation["evidence"] is None
                    skipped += 1
                    continue
                assert observation["exit"] == "JUDGED"
                rule_id = observation["rule_id"]
                verdict = evaluate(case, rule_id, restore(observation))
                saved = observation["result"]
                key = (track["track"], case["label"], rule_id)
                assert key not in judged, key
                judged[key] = observation
                actual = (verdict.status, verdict.reason_code)
                expected = (saved["status"], saved["reason_code"])
                if actual != expected:
                    mismatches[key] = (expected, actual)
    return {r["case"]["label"]: r for r in records}, judged, mismatches, skipped


_MISSING = object()


def _value(value):
    if value is _MISSING:
        return "（缺失）"
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 120 else text[:119] + "…"


def _changes(old, new, path="evidence"):
    if isinstance(old, dict) and isinstance(new, dict):
        for key in old | new:
            yield from _changes(
                old.get(key, _MISSING), new.get(key, _MISSING), f"{path}.{key}"
            )
    elif isinstance(old, list) and isinstance(new, list):
        for i, (a, b) in enumerate(zip_longest(old, new, fillvalue=_MISSING)):
            yield from _changes(a, b, f"{path}[{i}]")
    elif type(old) is not type(new) or old != new:
        yield f"- `{path}`  `{_value(old)}` → `{_value(new)}`"


def report_flips(before, after):
    assert before.keys() == after.keys()
    for track in ("production", "gate_off"):
        keys = sorted(k for k in before if k[0] == track)
        flips = [
            k
            for k in keys
            if before[k]["result"]["status"] != after[k]["result"]["status"]
        ]
        print(f"\n### {track} 翻转 {len(flips)}/{len(keys)}")
        for key in flips:
            _, label, rule = key
            old, new = before[key], after[key]
            changes = list(_changes(old["evidence"], new["evidence"]))
            layer = "取证层" if changes else "Judge 层（Evidence 完全相同，异常）"
            print(
                f"\n**{label} {rule}**  {old['result']['status']} → {new['result']['status']}，{layer}"
            )
            for change in changes:
                print(change)


def main():
    print("## 1. 回放一致性（结论和原因码均一致的条数 / JUDGED）\n")
    print("| 轮次 | 轨道 | 全部 |", " | ".join(TOP3), "|")
    print("| --- | --- | --- | --- | --- | --- |")
    runs = []
    for name in ("s3-slice-05", "s3-slice-06"):
        records, judged, mismatches, _ = replay(ROOT / "records" / name)
        runs.append((records, judged))
        for track in ("production", "gate_off", None):
            keys = [k for k in judged if track is None or k[0] == track]
            counts = []
            for rule in (None, *TOP3):
                group = [k for k in keys if rule is None or k[2] == rule]
                counts.append(f"{sum(k not in mismatches for k in group)}/{len(group)}")
            print(f"| {name} | {track or '合计'} |", " | ".join(counts), "|")
        for key, (saved, actual) in mismatches.items():
            print(f"不一致 {name} {key}，记录 {saved}，回放 {actual}")

    print("\n## 2. 翻转归因（05 → 06）")
    (first, before), (second, after) = runs
    assert {k: v["case"] for k, v in first.items()} == {
        k: v["case"] for k, v in second.items()
    }
    report_flips(before, after)

    print("\n## 3. Top 3 盲标缺口（仅列标注状态和候选字段）\n")
    goldens = load_goldens(ROOT / "goldens")
    entries = [
        rule
        for record in first.values()
        for rule in goldens[record["case"]["case_id"]].rules.values()
    ]
    print(
        f"这批文档已有 {len(entries)} 条规则标注，其中 {sum(r.evidence is None for r in entries)} 条 evidence 为 null。\n"
    )
    print("| 文档 |", " | ".join(TOP3), "|")
    print("| --- | --- | --- | --- |")
    for label, record in sorted(first.items()):
        rules = goldens[record["case"]["case_id"]].rules
        gaps = []
        for rule in TOP3:
            if rule not in rules:
                gaps.append("缺规则标注")
            else:
                gaps.append(
                    "evidence 为 null" if rules[rule].evidence is None else "已有证据"
                )
        print(f"| {label} |", " | ".join(gaps), "|")
    print()
    for rule, fields in TOP3.items():
        print(f"- {rule} 候选字段为 {fields}")

    print(
        "\n## 4. 本片未做\n\n未对照黄金证据 → Judge（第 3 片），未统计 Probe 首次输出合法率（F16，第 4 片）。"
    )


if __name__ == "__main__":
    main()
