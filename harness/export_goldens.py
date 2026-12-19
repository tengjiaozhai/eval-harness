"""把标注页导出的 JSON 校验并转成 goldens/<case_id>.json（spec §6、D61、D63）。

输入三份：标注页导出、manifest.jsonl（用例身份和已确认的模板、送检日期）、annotation/items.json
（应标注的全部条目）。任何一项对不上、缺失、未确认或校验不过，都不写任何文件。

--hold ITEM_ID=原因 把该条写成 needs_review（不计分），原标注值不改。
已有 golden 文件默认不覆盖（事后人工复核改过的结论不能被重新导出冲掉），需要时用 --force。

用法：.venv/bin/python -m harness.export_goldens ~/Downloads/annotations-s3-slice-01.json [--hold ITEM_ID=原因 ...]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from harness.golden import CaseGolden, RuleGolden, dump_golden

ROOT = Path(__file__).resolve().parent.parent


class ExportError(Exception):
    pass


def build_goldens(
    export: dict,
    manifest: list[dict],
    items: list[dict],
    holds: dict[str, str] | None = None,
) -> dict[str, CaseGolden]:
    """返回 case_id -> CaseGolden；有任何问题一次性报出全部。"""
    holds = holds or {}
    problems: list[str] = []

    by_case = {row["case_id"]: row for row in manifest}
    expected = {item["item_id"]: item for item in items}
    for item_id in expected:
        case_id, _, _ = item_id.partition("__")
        if case_id in by_case and not all(by_case[case_id]["confirmed"].values()):
            problems.append(f"manifest {by_case[case_id]['label']}: 模板、送检日期或内容族尚未确认")
    annotations = export.get("annotations", [])
    got: dict[str, dict] = {}
    for anno in annotations:
        item_id = anno["item_id"]
        if item_id in got:
            problems.append(f"{item_id}: 导出中重复")
        got[item_id] = anno

    for item_id in sorted(set(expected) - set(got)):
        problems.append(f"{item_id}: 应标注但导出中没有")
    for item_id in sorted(set(got) - set(expected)):
        problems.append(f"{item_id}: 导出中有，但不在 items.json")
    for item_id in sorted(set(holds) - set(expected)):
        problems.append(f"--hold {item_id}: 不在 items.json")

    rules_by_case: dict[str, dict[str, RuleGolden]] = {}
    for item_id, anno in got.items():
        item = expected.get(item_id)
        if item is None:
            continue
        case_id, _, rule_id = item_id.partition("__")
        if case_id not in by_case:
            problems.append(f"{item_id}: case_id 不在 manifest")
            continue
        if anno.get("status") != "confirmed":
            problems.append(f"{item_id}: 状态是 {anno.get('status')!r}，不是 confirmed")
            continue
        if anno["rule_id"] != rule_id or anno["mode"] != item["mode"]:
            problems.append(f"{item_id}: rule_id 或 mode 与 items.json 不一致")
            continue
        record = dict(anno["golden"])
        record.pop("annotation_status", None)
        status = "needs_review" if item_id in holds else "confirmed"
        try:
            rules_by_case.setdefault(case_id, {})[rule_id] = RuleGolden.model_validate(
                {**record, "annotation_status": status, "review_reason": holds.get(item_id)}
            )
        except ValidationError as exc:
            problems.append(f"{item_id}: {exc.errors()[0]['msg']}")

    if problems:
        raise ExportError("\n".join(problems))

    out: dict[str, CaseGolden] = {}
    for case_id, rules in sorted(rules_by_case.items()):
        row = by_case[case_id]
        out[case_id] = CaseGolden(
            case_id=case_id,
            file_sha256=row["file_sha256"],
            content_family_id=row["content_family_id"],
            pdf_filename=row["pdf_filename"],
            filename_synthetic=row["filename_synthetic"],
            template_id=row["template_id"],
            accepted_at=row["accepted_at"],
            accepted_at_source=row["accepted_at_source"],
            set=row["set"],
            revision_of=None,
            rules=dict(sorted(rules.items())),
        )
    return out


def write_goldens(goldens: dict[str, CaseGolden], out_dir: Path, force: bool = False) -> list[Path]:
    existing = [out_dir / f"{cid}.json" for cid in goldens if (out_dir / f"{cid}.json").exists()]
    if existing and not force:
        names = ", ".join(p.name for p in existing)
        raise ExportError(f"已存在 golden：{names}。不覆盖；确需重写请加 --force")
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for cid, golden in goldens.items():
        path = out_dir / f"{cid}.json"
        path.write_text(dump_golden(golden), encoding="utf-8")
        written.append(path)
    return written


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("export", type=Path, help="标注页导出的 JSON")
    parser.add_argument("--manifest", type=Path, default=ROOT / "manifest.jsonl")
    parser.add_argument("--items", type=Path, default=ROOT / "annotation" / "items.json")
    parser.add_argument("--out", type=Path, default=ROOT / "goldens")
    parser.add_argument("--hold", action="append", default=[], metavar="ITEM_ID=原因")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    holds: dict[str, str] = {}
    for spec in args.hold:
        item_id, sep, reason = spec.partition("=")
        if not sep or not reason.strip():
            parser.error(f"--hold 需要 ITEM_ID=原因：{spec!r}")
        holds[item_id] = reason.strip()

    export = json.loads(args.export.read_text(encoding="utf-8"))
    items = json.loads(args.items.read_text(encoding="utf-8"))["items"]
    try:
        goldens = build_goldens(export, _read_jsonl(args.manifest), items, holds)
        written = write_goldens(goldens, args.out, args.force)
    except ExportError as exc:
        print(f"导出失败，未写任何文件：\n{exc}", file=sys.stderr)
        return 1
    total = sum(len(g.rules) for g in goldens.values())
    held = sum(r.annotation_status == "needs_review" for g in goldens.values() for r in g.rules.values())
    print(f"写入 {len(written)} 个 golden，共 {total} 条规则标注（其中 needs_review {held} 条）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
