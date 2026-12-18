"""P1 第 2 片。无参数生成盲标题目，传入主人导出的 JSON 时仅生成合并候选。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from harness.export_goldens import ExportError, write_goldens
from harness.golden import RuleGolden, load_goldens

ROOT = Path(__file__).resolve().parent.parent
SEALS = "REQUIRED_SEALS"
QUALITY = "DOCUMENT_QUALITY"
DIMENSIONS = "FULL_DIMENSION_REPORT"

# 人工查原件的物理页。各元组依次为图纸、材料宣告表首页、报告每页的有效行数。
# 同一编号下有多条实测行时逐条计数，表头和空白模板行不计。
PAGES = {
    "m109-1": ([6], 20, {9: 28, 10: 28, 11: 17}),
    "m109-2": ([6], 20, {9: 28, 10: 28, 11: 17}),
    "m715": ([6], 17, {8: 32}),
    "m715-1": ([6], 17, {8: 32}),
    "n706": ([7, 8, 9, 10], 24, {14: 16}),
}


def sample_rows(counts):
    rows = [(page, row) for page, count in counts.items() for row in range(1, count + 1)]
    return [{"page_no": p, "row": r} for p, r in (rows[0], rows[(len(rows) - 1) // 2], rows[-1])]


def questions(manifest):
    cases, items = [], []
    for case in manifest:
        label = case["label"]
        if label not in PAGES:
            continue
        drawing, declaration, report = PAGES[label]
        quality = [7, 8] if label == "n706" else drawing
        cases.append({k: case[k] for k in ("label", "case_id", "pages", "pdf_filename")})
        for rule, kind, pages in (
            (SEALS, "evidence", [1, *drawing, declaration]),
            (QUALITY, "rule", quality),
            (QUALITY, "evidence", quality),
            (DIMENSIONS, "rule", [*drawing, *report]),
            (DIMENSIONS, "evidence", list(report)),
        ):
            item = {
                "item_id": f"{case['case_id']}__{rule}__{kind}",
                "case_label": label,
                "rule_id": rule,
                "kind": kind,
                "mode": "blind",
                "pages": pages,
            }
            if rule == DIMENSIONS and kind == "evidence":
                item["page_count"] = case["pages"]
                item["rows"] = sample_rows(report)
            if label == "n706" and rule == QUALITY:
                item["note"] = (
                    "本题只看目录第六项第 7–8 页（2D&ID 图纸及原理图）。"
                    "系统检查范围为第 7–10 页，本次有意排除第七项第 9–10 页（关键材料图纸）。"
                )
            items.append(item)
    if sorted(c["label"] for c in cases) != sorted(PAGES):
        raise ValueError("P1 需要指定的五份文档各一份")
    return {"meta": {"batch": "p1"}, "cases": cases, "items": items}


class _Fact(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


_Readability = Literal["value", "blank", "unreadable", "absent"]


class _Sample(_Fact):
    readability: _Readability


class _Row(_Fact):
    page_no: int
    row: int
    spec_text: str
    spec_readability: _Readability
    samples: list[_Sample] = Field(min_length=5, max_length=5)


class _Report(_Fact):
    report_found: bool
    report_page: int | None
    report_rows: list[_Row]


class _Issue(_Fact):
    kind: Literal["blur", "clipped", "obstructed", "other"]
    description: str = Field(min_length=1)


_Clarity = Literal["clear", "unclear", "not_observed", "unknown"]


class _Drawing(_Fact):
    page_no: int
    subject_state: Literal["clear", "unclear", "unknown"]
    dimension_state: _Clarity
    symbol_state: _Clarity
    table_state: _Clarity
    text_description_state: _Clarity
    extent_state: Literal["complete", "clipped", "unknown"]
    obstruction_state: Literal["none", "obstructed", "unknown"]
    issues: list[_Issue]


class _Quality(_Fact):
    pages: list[_Drawing]


class _Seal(_Fact):
    ink_class: Literal["colored", "achromatic", "unknown"]
    readable: bool


class _SealPage(_Fact):
    page_no: int
    seals: list[_Seal]


class _Seals(_Fact):
    pages: list[_SealPage]


def _evidence(item, value):
    model = {DIMENSIONS: _Report, QUALITY: _Quality, SEALS: _Seals}[item["rule_id"]]
    facts = model.model_validate(value)
    result = facts.model_dump()
    if isinstance(facts, _Report):
        if not facts.report_found:
            if facts.report_page is not None or facts.report_rows:
                raise ExportError("无报告时不能填页码和样本行")
            return result
        if facts.report_page is None or not 1 <= facts.report_page <= item["page_count"]:
            raise ExportError("报告首页页码越界")
        if [{"page_no": r.page_no, "row": r.row} for r in facts.report_rows] != item["rows"]:
            raise ExportError("三条抽样行与题目不一致")
        if any((r.spec_readability == "value") != bool(r.spec_text) for r in facts.report_rows):
            raise ExportError("规格文字与可读性不一致")
    elif [p.page_no for p in facts.pages] != item["pages"]:
        raise ExportError("标注页与题目不一致")
    elif isinstance(facts, _Quality):
        result["target_pages"] = item["pages"]
    else:
        for page in result["pages"]:
            page["scope"] = "page"  # 题目要求逐页做整页观察
    return result


def build_p1(export, manifest, items, base):
    """只向副本添加两条新规则和三条证据。已有结论不从页面回传。"""
    if export["meta"]["batch"] != "p1" or items != questions(manifest)["items"]:
        raise ExportError("不是当前 P1 盲标题集")
    entries = export.get("annotations", [])
    if not isinstance(entries, list) or not all(isinstance(a, dict) for a in entries):
        raise ExportError("annotations 必须是标注对象列表")
    got = {a["item_id"]: a for a in entries}
    if len(entries) != len(items) or set(got) != {i["item_id"] for i in items}:
        raise ExportError("P1 的 25 项必须齐全且不能重复")
    out = {}
    for row in manifest:
        if row["label"] not in PAGES:
            continue
        case_id = row["case_id"]
        case = base.get(case_id)
        if not case or not all(row["confirmed"].values()) or any(
            getattr(case, key) != row[key] for key in ("file_sha256", "template_id", "accepted_at")
        ):
            raise ExportError(f"{case_id} 与已确认用例不匹配")
        out[case_id] = case.model_copy(deep=True)

    for item in items:
        key = item["item_id"]
        entry = got[key]
        rule = item["rule_id"]
        rules = out[key.partition("__")[0]].rules
        if any(entry.get(k) != item[k] for k in ("kind", "rule_id", "mode")):
            raise ExportError(f"{key} 题目不匹配")
        confirmed = entry.get("confirmed_at")
        if entry.get("status") != "confirmed" or not isinstance(confirmed, str) or not confirmed.strip():
            raise ExportError(f"{key} 未经确认")
        try:
            if item["kind"] == "rule":
                if rule in rules:
                    raise ExportError("不得覆盖已有规则")
                golden = RuleGolden.model_validate(entry.get("golden"), strict=True)
                if golden.mode != "blind" or golden.annotation_status != "confirmed" or golden.confirmed_at != confirmed:
                    raise ExportError("只接受本人确认的盲标规则")
                if golden.evidence is not None or "evidence" in entry:
                    raise ExportError("规则标注不能夹带证据")
                rules[rule] = golden
            else:
                if "golden" in entry or rule not in rules or rules[rule].evidence is not None:
                    raise ExportError("仅能补空证据，不能覆盖已有标注")
                rules[rule].evidence = _evidence(item, entry.get("evidence"))
        except (ValidationError, ExportError) as exc:
            raise ExportError(f"{key} {exc}") from exc
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, nargs="?", help="已确认的 annotations-p1.json")
    args = parser.parse_args(argv)
    manifest = [json.loads(line) for line in (ROOT / "manifest.jsonl").read_text().splitlines()]
    target = ROOT / "annotation" / "p1"
    items = target / "items.json"
    if args.export is None:
        data = questions(manifest)
        target.mkdir(parents=True, exist_ok=True)
        items.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        (target / "prefill.json").write_text("{}\n", encoding="utf-8")
        print(f"{target}  盲标 {len(data['items'])} 项")
        return 0

    try:
        export = json.loads(args.export.read_text())
        batch = json.loads(items.read_text())
        merged = build_p1(export, manifest, batch["items"], load_goldens(ROOT / "goldens"))
        out = target / "goldens"
        if out.exists():
            raise ExportError(f"{out} 已存在，不覆盖")
        write_goldens(merged, out)
    except (ExportError, KeyError, TypeError, ValueError, OSError) as exc:
        print(f"导出失败：{exc}", file=sys.stderr)
        return 1
    print(f"{out} 已生成候选，新增 10 条规则，补齐 15 项证据")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
