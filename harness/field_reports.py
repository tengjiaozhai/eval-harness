"""将 field-reports/*.md 转换为 Regression 用例与黄金标注（spec §6、D50、D54、D60、D66）。

用法：
  .venv/bin/python -B -m harness.field_reports           # 干跑，打印将生成的用例与规则数
  .venv/bin/python -B -m harness.field_reports --apply   # 仅写入新增 goldens/<case_id>.json（绝不覆盖已有文件）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymupdf
import yaml

from harness.export_goldens import ExportError, write_goldens
from harness.golden import CaseGolden, Defect, RuleGolden, load_goldens

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT.parent / "承认书智能检测-资料"

_EV_RE = re.compile(r"\bEV-\d+\b")


@dataclass(frozen=True)
class FieldReportCaseSpec:
    """现场问题与退役 Holdout 用例的权威封面元数据（按 pdf_saved_to + pdf_filename 索引）。"""

    label: str
    rel_path: str
    template_id: str
    accepted_at: str
    accepted_at_source: str
    content_family_id: str
    material_family: str
    cover_category: str
    revision_role: str
    retired_from_holdout: bool
    printed_form: str


# 5 份现场问题 PDF 的权威封面口径（封面实际日期与模板，D54/D61/D72）。
FIELD_REPORT_CASE_SPECS: tuple[FieldReportCaseSpec, ...] = (
    FieldReportCaseSpec(
        label="m109-cn5040",
        rel_path="Regression Set/M109-CN5040-010 N280A前壳-灰色承认书.pdf",
        template_id="FM-821",
        accepted_at="2026-12-05",
        accepted_at_source="cover_date",
        content_family_id="fam-m109-cn5040-010",
        material_family="前壳",
        cover_category="壳料类",
        revision_role="revised",
        retired_from_holdout=True,
        printed_form="FM-821 V2.3",
    ),
    FieldReportCaseSpec(
        label="m111-cn5030",
        rel_path="Regression Set/M111-CN5030-010 N280A后壳-白色承认书.pdf",
        template_id="FM-821",
        accepted_at="2026-12-02",
        accepted_at_source="cover_date",
        content_family_id="fam-m111-cn5030-010",
        material_family="后壳",
        cover_category="壳料类",
        revision_role="revised",
        retired_from_holdout=True,
        printed_form="FM-821 V2.3",
    ),
    FieldReportCaseSpec(
        label="m411-cn5027",
        rel_path="Regression Set/M411-CN5027-010 N280A喇叭支架-承认书.pdf",
        template_id="FM-821",
        accepted_at="2026-12-06",
        accepted_at_source="cover_date",
        content_family_id="fam-m411-cn5027-010",
        material_family="壳料",
        cover_category="壳料类",
        revision_role="standalone",
        retired_from_holdout=False,
        printed_form="FM-821 V2.3",
    ),
    FieldReportCaseSpec(
        label="n205-csa000",
        rel_path="Regression Set/N205-CSA000-N280B_BB屏蔽框洋白铜绝缘漆长讯承认书.pdf",
        template_id="FM-821",
        accepted_at="2026-12-07",
        accepted_at_source="cover_date",
        content_family_id="fam-n205-csa000-000",
        material_family="五金",
        cover_category="五金类",
        revision_role="standalone",
        retired_from_holdout=False,
        printed_form="FM-821 V2.3",
    ),
    FieldReportCaseSpec(
        label="n205-csa001",
        rel_path="Regression Set/N205-CSA001-N280B BB屏蔽罩不锈钢绝缘漆长讯承认书.pdf",
        template_id="FM-821",
        accepted_at="2026-12-07",
        accepted_at_source="cover_date",
        content_family_id="fam-n205-csa001-000",
        material_family="五金",
        cover_category="五金类",
        revision_role="standalone",
        retired_from_holdout=False,
        printed_form="FM-821 V2.3",
    ),
    FieldReportCaseSpec(
        label="n205-csa001-000",
        rel_path=(
            "Regression Set/长讯N205-CSA001-000-N280B BB屏蔽罩不锈钢绝缘漆长讯-承认书.pdf"
        ),
        template_id="FM-821",
        accepted_at="2026-12-07",
        accepted_at_source="cover_date",
        content_family_id="fam-n205-csa001-000",
        material_family="五金",
        cover_category="五金类",
        revision_role="standalone",
        retired_from_holdout=False,
        printed_form="FM-821 V2.3",
    ),
)

# Holdout 目录中同内容族旧版 FM-848 文档（按 D50 / D66 退役并归入 Regression）。
RETIRED_HOLDOUT_SPECS: tuple[tuple[FieldReportCaseSpec, str], ...] = (
    (
        FieldReportCaseSpec(
            label="m109-cn5040-fm848",
            rel_path="Holdout Set/M109-CN5040-010 N280A前壳-灰色承认书.pdf",
            template_id="FM-821",
            accepted_at="2026-11-25",
            accepted_at_source="cover_date",
            content_family_id="fam-m109-cn5040-010",
            material_family="前壳",
            cover_category="壳料类",
            revision_role="original",
            retired_from_holdout=True,
            printed_form="FM-848 V1.4",
        ),
        "封面印FM-848 V1.4，按D50结构外观类应使用FM-821",
    ),
    (
        FieldReportCaseSpec(
            label="m111-cn5030-fm848",
            rel_path="Holdout Set/M111-CN5030-010 N280A后壳-白色承认书.pdf",
            template_id="FM-821",
            accepted_at="2026-12-02",
            accepted_at_source="cover_date",
            content_family_id="fam-m111-cn5030-010",
            material_family="后壳",
            cover_category="壳料类",
            revision_role="original",
            retired_from_holdout=True,
            printed_form="FM-848 V1.4",
        ),
        "封面印FM-848 V1.4，按D50结构外观类应使用FM-821",
    ),
)


def compute_case_id(file_sha256: str, pdf_filename: str, template_id: str, accepted_at: str) -> str:
    """按 spec D61 与 build_manifest 统一口径计算 case_id。"""
    key = f"{file_sha256}\x1f{pdf_filename}\x1f{template_id}\x1f{accepted_at}"
    return "case-" + hashlib.sha256(key.encode()).hexdigest()[:12]


def parse_field_report(path: Path) -> tuple[dict[str, Any], str]:
    """读取 field-report 的 YAML 头与 Markdown 正文。"""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise ValueError(f"{path.name}: 缺少 YAML frontmatter")
    _, rest = text.split("---\n", 1)
    if "\n---" not in rest:
        raise ValueError(f"{path.name}: frontmatter 未闭合")
    front, body = rest.split("\n---", 1)
    meta = yaml.safe_load(front)
    if not isinstance(meta, dict):
        raise TypeError(f"{path.name}: frontmatter 必须是映射")
    return meta, body.lstrip("\n")


def _pdf_meta(pdf_path: Path) -> tuple[str, int]:
    raw = pdf_path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        pages = len(doc)
    return sha, pages


def _spec_basis(meta: dict[str, Any], body: str) -> str:
    evs = sorted(set(_EV_RE.findall(json.dumps(meta, ensure_ascii=False) + "\n" + body)))
    return ", ".join(evs) if evs else "D60/field-report"


def _normalize_confirmed_at(reported_at: Any) -> str:
    text = str(reported_at).strip()
    if "T" in text:
        return text
    return f"{text}T00:00:00+08:00"


def _merge_rule_entries(entries: list[dict[str, Any]]) -> RuleGolden:
    verdicts = {e["expected"] for e in entries}
    if len(verdicts) != 1:
        rule_id = entries[0]["rule_id"]
        raise ValueError(f"{rule_id}: 多份现场报告结论冲突 {sorted(verdicts)}")
    verdict = entries[0]["expected"]
    readabilities = {e["readability"] for e in entries}
    if len(readabilities) != 1:
        rule_id = entries[0]["rule_id"]
        raise ValueError(f"{rule_id}: 多份现场报告可读性冲突 {sorted(readabilities)}")
    readability = entries[0]["readability"]

    defects: list[Defect] = []
    if verdict == "FAIL":
        seen_defects: set[tuple[str, str | None, str]] = set()
        for e in entries:
            for d in e.get("defects") or []:
                key = (d["object"].strip(), d.get("reason_code"), d.get("detail", ""))
                if key not in seen_defects:
                    seen_defects.add(key)
                    defects.append(
                        Defect(
                            object=d["object"].strip(),
                            reason_code=d.get("reason_code"),
                            detail=d.get("detail", ""),
                        )
                    )

    sources = sorted({e["source"] for e in entries})
    specs = sorted({s for e in entries for s in e["spec_basis"].split(", ") if s})
    confirmed_at = max(e["confirmed_at"] for e in entries)
    note_parts = []
    for e in entries:
        pages = e.get("pages") or []
        run_dt = e.get("run_date") or ""
        part = f"{e['source']} (pages={pages}" + (f", report_date={run_dt}" if run_dt else "") + ")"
        note_parts.append(part)

    return RuleGolden(
        annotation_status="confirmed",
        mode="blind",
        spec_basis=", ".join(specs),
        applicable=True,
        verdict=verdict,
        readability=readability,
        defects=defects,
        sources=sources,
        notes=" | ".join(note_parts),
        confirmed_at=confirmed_at,
    )


def build_manifest_row(spec: FieldReportCaseSpec, data_dir: Path, *, hints: dict[str, Any] | None = None) -> dict[str, Any]:
    """根据 FieldReportCaseSpec 生成一条已确认的 manifest 记录。"""
    pdf = data_dir / spec.rel_path
    sha, pages = _pdf_meta(pdf)
    filename = pdf.name
    case_id = compute_case_id(sha, filename, spec.template_id, spec.accepted_at)
    row_hints: dict[str, Any] = {"printed_form": spec.printed_form}
    if hints:
        row_hints.update(hints)
    return {
        "case_id": case_id,
        "label": spec.label,
        "file_sha256": sha,
        "content_family_id": spec.content_family_id,
        "revision_role": spec.revision_role,
        "pdf_filename": filename,
        "pdf_path": f"承认书智能检测-资料/{spec.rel_path}",
        "pages": pages,
        "template_id": spec.template_id,
        "accepted_at": spec.accepted_at,
        "accepted_at_source": spec.accepted_at_source,
        "cover_category": spec.cover_category,
        "material_family": spec.material_family,
        "set": "regression",
        "source": "field_report",
        "filename_synthetic": False,
        "retired_from_holdout": spec.retired_from_holdout,
        "hints": row_hints,
        "confirmed": {"template_id": True, "accepted_at": True, "content_family": True},
    }


def collect_field_report_cases(
    *,
    reports_dir: Path | None = None,
    data_dir: Path | None = None,
    specs: tuple[FieldReportCaseSpec, ...] = FIELD_REPORT_CASE_SPECS,
    retired_specs: tuple[tuple[FieldReportCaseSpec, str], ...] = RETIRED_HOLDOUT_SPECS,
) -> tuple[list[dict[str, Any]], dict[str, CaseGolden]]:
    """收集 field-reports 与退役 Holdout 样本，返回 (manifest_rows, goldens_by_case_id)。"""
    r_dir = reports_dir or (ROOT / "field-reports")
    d_dir = data_dir or DATA
    spec_by_key: dict[tuple[str, str], FieldReportCaseSpec] = {
        (Path(s.rel_path).name, s.template_id): s for s in specs
    }

    grouped: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    source_files: dict[tuple[str, str], list[str]] = defaultdict(list)

    for md_path in sorted(r_dir.glob("20*.md")):
        meta, body = parse_field_report(md_path)
        key = (str(meta["pdf_filename"]), str(meta["template_id"]))
        if key not in spec_by_key:
            raise KeyError(f"{md_path.name}: 未配置对应的封面规范 {key}")
        spec_basis = _spec_basis(meta, body)
        confirmed_at = _normalize_confirmed_at(meta["reported_at"])
        rel_source = f"field-reports/{md_path.name}"
        source_files[key].append(rel_source)
        for rule in meta.get("rules") or []:
            grouped[key][rule["rule_id"]].append(
                {
                    "rule_id": rule["rule_id"],
                    "expected": rule["expected"],
                    "readability": rule["readability"],
                    "defects": rule.get("defects") or [],
                    "pages": rule.get("pages") or [],
                    "run_date": meta.get("accepted_at"),
                    "spec_basis": spec_basis,
                    "confirmed_at": confirmed_at,
                    "source": rel_source,
                }
            )

    rows: list[dict[str, Any]] = []
    goldens: dict[str, CaseGolden] = {}

    for key, rule_buckets in grouped.items():
        spec = spec_by_key[key]
        row = build_manifest_row(
            spec,
            d_dir,
            hints={"field_reports": sorted(source_files[key])},
        )
        rules = {rid: _merge_rule_entries(items) for rid, items in sorted(rule_buckets.items())}
        rows.append(row)
        goldens[row["case_id"]] = CaseGolden(
            case_id=row["case_id"],
            file_sha256=row["file_sha256"],
            content_family_id=row["content_family_id"],
            pdf_filename=row["pdf_filename"],
            filename_synthetic=False,
            template_id=row["template_id"],
            accepted_at=row["accepted_at"],
            accepted_at_source=row["accepted_at_source"],
            set="regression",
            revision_of=None,
            rules=rules,
        )

    for spec, defect_detail in retired_specs:
        pdf = d_dir / spec.rel_path
        if not pdf.exists():
            continue
        row = build_manifest_row(
            spec,
            d_dir,
            hints={"note": f"已退役 Holdout；{defect_detail}"},
        )
        rows.append(row)
        goldens[row["case_id"]] = CaseGolden(
            case_id=row["case_id"],
            file_sha256=row["file_sha256"],
            content_family_id=row["content_family_id"],
            pdf_filename=row["pdf_filename"],
            filename_synthetic=False,
            template_id=row["template_id"],
            accepted_at=row["accepted_at"],
            accepted_at_source=row["accepted_at_source"],
            set="regression",
            revision_of=None,
            rules={
                "COVER_TEMPLATE_IDENTITY": RuleGolden(
                    annotation_status="confirmed",
                    mode="blind",
                    spec_basis="D50",
                    applicable=True,
                    verdict="FAIL",
                    readability="readable",
                    defects=[
                        Defect(
                            object=f"第1页表单编号{spec.printed_form.split()[0]}",
                            reason_code="FORM_IDENTITY_MISMATCH",
                            detail=defect_detail,
                        )
                    ],
                    sources=["spec.md#D50"],
                    notes="已退役 Holdout FM-848 样本（D50/D66）",
                    confirmed_at="2026-12-18T10:35:00+08:00",
                )
            },
        )

    rows.sort(key=lambda r: r["label"])
    return rows, goldens


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="写入新增 goldens JSON（不覆盖已有 golden）")
    parser.add_argument("--goldens", type=Path, default=ROOT / "goldens")
    args = parser.parse_args(argv)

    rows, new_goldens = collect_field_report_cases()
    for row in rows:
        golden = new_goldens[row["case_id"]]
        print(
            f"{row['label']:18} {row['case_id']} {row['accepted_at']} "
            f"rules={sorted(golden.rules)} retired={row['retired_from_holdout']}"
        )

    if not args.apply:
        print(f"干跑完成：共 {len(rows)} 个用例，{sum(len(g.rules) for g in new_goldens.values())} 条规则标注。加 --apply 写入。")
        return 0

    try:
        written = write_goldens(new_goldens, args.goldens, force=False)
    except ExportError as exc:
        print(f"拒绝写入：{exc}", file=sys.stderr)
        return 1

    loaded = load_goldens(args.goldens)
    print(f"已写入 {len(written)} 个新 golden；目录校验通过，共 {len(loaded)} 个用例 {sum(len(g.rules) for g in loaded.values())} 条规则。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
