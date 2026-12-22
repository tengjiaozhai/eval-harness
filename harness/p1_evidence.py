"""P1 第 3 片。运行 .venv/bin/python -B -m harness.p1_evidence，仅向标准输出报告。"""

from __future__ import annotations

import hashlib
import json
import subprocess
import unicodedata
from collections import Counter
from copy import deepcopy
from pathlib import Path

from letter_auto.v2 import rules

from harness.golden import load_goldens
from harness.p1_annotation import DIMENSIONS, QUALITY, SEALS
from harness.p1_replay import ROOT, TOP3, evaluate, replay, restore

RUNS = ("s3-slice-05", "s3-slice-06")
INCOMPLETE = "残缺/不能定责"


def normalized(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def quality_fields(page, *, human):
    # 人工 issues 只列影响使用的问题。字段对照与回放共用归一后的遮挡状态。
    fields = {k: v for k, v in page.items() if k.endswith("_state")}
    if "issues" in page:
        issues = [
            (i["kind"], normalized(i.get("description", "")))
            for i in page["issues"]
            if i["kind"] != "obstructed" or human or i.get("impact") == "affects_content"
        ]
        fields["issues"] = Counter(issues)
        if fields.get("obstruction_state") == "obstructed" and not any(k == "obstructed" for k, _ in issues):
            fields["obstruction_state"] = "none"
    return fields


def compare(rule, original, gold):
    """仅覆盖黄金已标字段。逐项 True/False/None 表示命中、不同、系统缺失。"""
    data = deepcopy(original)
    fields, readable = [], []
    extra = 0

    def check(actual, expected, keys, results=fields):
        for key in keys:
            if key in expected:
                results.append(actual[key] == expected[key] if key in actual else None)

    if rule == DIMENSIONS:
        header = ("report_found", "report_page")
        check(data, gold, header)
        data.update({k: gold[k] for k in header if k in gold})
        rows = {(r["page_no"], r["row"]): r for r in data.get("report_rows", [])}
        for target in gold.get("report_rows", []):
            key = target["page_no"], target["row"]
            if key not in rows:
                rows[key] = {"page_no": key[0], "row": key[1]}
                data.setdefault("report_rows", []).append(rows[key])
            row = rows[key]
            if "spec_text" in target:
                spec = normalized(target["spec_text"])
                fields.append(normalized(row["spec_text"]) == spec if "spec_text" in row else None)
            row.update({k: target[k] for k in ("spec_text", "spec_readability") if k in target})
            for i, expected in enumerate(target.get("samples", [])):
                samples = row.setdefault("samples", [])
                if i == len(samples):
                    samples.append({})
                check(samples[i], expected, ("readability",))
                if "readability" in expected:
                    samples[i]["readability"] = expected["readability"]
        # 仅有抽样行，不能从中重建全量尺寸映射和 issues。
        return data, fields, readable, extra

    pages = {p["page_no"]: p for p in data.get("pages", [])}
    if rule == QUALITY and "target_pages" in gold:
        scope = set(gold["target_pages"])
        fields.append(scope <= set(data["target_pages"]) if "target_pages" in data else None)
        extra = len((set(pages) | set(data.get("target_pages", []))) - scope)
        data["target_pages"] = list(gold["target_pages"])
        data["pages"] = [p for n, p in pages.items() if n in scope]

    for target in gold.get("pages", []):
        page = pages.get(target["page_no"])
        if page is None:
            page = {"page_no": target["page_no"]}
            data.setdefault("pages", []).append(page)
        if rule == QUALITY:
            expected = quality_fields(target, human=True)
            check(quality_fields(page, human=False), expected, expected)
            page.update({k: deepcopy(target[k]) if k == "issues" else v for k, v in expected.items()})
        else:
            check(page, target, ("scope",))
            if "scope" in target:
                page["scope"] = target["scope"]
            if "seals" not in target:
                continue
            actual, expected = page.get("seals", []), target["seals"]
            fields.append(len(actual) == len(expected) if "seals" in page else None)
            if all("ink_class" in s for s in expected):
                inks = Counter(s["ink_class"] for s in expected)
                known = "seals" in page and all("ink_class" in s for s in actual)
                fields.append(Counter(s["ink_class"] for s in actual) == inks if known else None)
            # 优先配对同墨色、同可读性的章，保留系统每枚章的色度与位置。
            pending = list(actual)
            page["seals"] = []
            for seal in expected:

                def distance(s, goal=seal):
                    return (s.get("ink_class") != goal.get("ink_class"), s.get("readable") != goal.get("readable"))

                match = min(pending, key=distance, default={})
                if pending:
                    pending.remove(match)
                check(match, seal, ("readable",), readable)
                page["seals"].append({**match, **seal})
    return data, fields, readable, extra


def sufficient(rule, gold, facts):
    if rule == DIMENSIONS:  # 抽样不覆盖推导 issues 所需的全部字段
        return False
    pages = gold.get("pages", [])
    if not pages or {p["page_no"] for p in pages} != {p.page_no for p in facts.pages}:
        return False
    if rule == QUALITY:
        return (
            not facts.unresolved_pages
            and not facts.provider_failed_pages
            and set(gold.get("target_pages", [])) == {p["page_no"] for p in pages}
            and all(len(quality_fields(p, human=True)) == 8 for p in pages)  # 7 个状态及 issues
        )
    return all(
        "scope" in p and "seals" in p and all("ink_class" in s and "readable" in s for s in p["seals"]) for p in pages
    )


def attribution(original, expected, after, changed, sufficient):
    if original == expected:
        return "原判一致" if after == expected else "替换后偏离"
    if changed and after == expected:
        return "取证层"
    return "Judge 层" if sufficient and after != expected else INCOMPLETE


def fraction(results):
    return f"{results.count(True)}/{len(results)}" if results else "—"


def report(name, records, judged, goldens):
    for (track, label, rule), obs in sorted(judged.items()):
        if rule not in TOP3:
            continue
        case = records[label]["case"]
        gold = goldens[case["case_id"]].rules.get(rule)
        prefix = f"{name} {track} {label} {rule}"
        if not gold or gold.annotation_status != "confirmed" or not gold.evidence:
            print(prefix, "未标排除", INCOMPLETE)
            continue
        original = obs["evidence"]["data"]
        data, fields, readable, extra = compare(rule, original, gold.evidence)
        facts = type(restore(obs)).model_validate(data)
        after = evaluate(case, rule, facts)
        before = obs["result"]
        comparable = any(v is not None for v in fields)
        complete = comparable and None not in fields and sufficient(rule, gold.evidence, facts)
        cause = attribution(before["status"], gold.verdict, after.status, comparable and data != original, complete)
        metrics = f"命中 {fraction(fields)} 缺失 {fields.count(None)}"
        if rule == QUALITY:
            metrics += f" 范围外页 {extra}"
        if rule == SEALS:
            metrics += f" readable(不计分) {fraction(readable)} 缺失 {readable.count(None)}"
        print(
            prefix,
            metrics,
            f"原判 {before['status']}/{before['reason_code']} 黄金 {gold.verdict}",
            f"替换 {after.status}/{after.reason_code}",
            cause,
        )


def main():
    source = Path(rules.__file__).resolve().parents[3]

    def git(*args):
        return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=source, text=True)

    diff = git("diff", "HEAD", "--", "src")
    fingerprint = hashlib.sha256(diff.encode()).hexdigest() if diff else None
    print("当前 letter-auto HEAD", git("rev-parse", "HEAD").strip(), "src diff SHA-256", fingerprint)
    verified = {}
    for name in RUNS:
        directory = ROOT / "records" / name
        config = json.loads((directory / "_run.json").read_text())["config"]
        print(name, "记录 HEAD", config["letter_auto_sha"], "src diff SHA-256", config["letter_auto_src_diff_sha256"])
        records, judged, mismatches, _ = replay(directory)
        expected_diffs = {
            ("gate_off", "m109-2", "DRAWING_CRITICAL_MARKS"): (
                ("FAIL", "CPK_VALUE_BELOW_THRESHOLD"),
                ("PASS", "DRAWING_CRITICAL_MARKS_VALID"),
            ),
            **(
                {
                    ("production", "n706", "DOCUMENT_QUALITY"): (
                        ("FAIL", "DOCUMENT_QUALITY_DEFECT"),
                        ("PASS", "DOCUMENT_QUALITY_ACCEPTABLE"),
                    )
                }
                if name == "s3-slice-05"
                else {}
            ),
            **(
                {
                    ("production", "m715-1", "DOCUMENT_QUALITY"): (
                        ("FAIL", "DOCUMENT_QUALITY_DEFECT"),
                        ("INCONCLUSIVE", "DOCUMENT_QUALITY_UNVERIFIABLE"),
                    )
                }
                if name == "s3-slice-06"
                else {}
            ),
        }
        unexpected = {
            k: v
            for k, v in mismatches.items()
            if not (
                k in expected_diffs
                and isinstance(v, tuple)
                and len(v) == 2
                and (v[0], (v[1][0].value, v[1][1])) == expected_diffs[k]
            )
        }
        if unexpected:
            raise SystemExit(f"{name} 原判或原因码不符：{unexpected}")
        if mismatches:
            print(name, f"已知规则口径变更（CPK ≥ 1.33 / 印章豁免）：{mismatches}")
        for track, n in (("production", 4), ("gate_off", 1)):
            counts = Counter(r for t, _, r in judged if t == track and r in TOP3)
            if counts != dict.fromkeys(TOP3, n):
                raise SystemExit(f"{name} {track} Top 3 不完整：{counts}")
            print(name, track, f"原判与原因码一致 {sum(counts.values())}/{n * len(TOP3)}")
        verified[name] = records, judged

    goldens = load_goldens(ROOT / "goldens")
    print("命中/已标字段，未标排除，系统缺失计入分母并单列。按 drawing_overview.md:14，对照与回放副本均将不影响使用的物理遮挡映射为 none，黄金原件未改。")
    for name, (records, judged) in verified.items():
        report(name, records, judged, goldens)


if __name__ == "__main__":
    main()
