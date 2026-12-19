"""生成完整评测清单 manifest.jsonl 与扩展盘点报告 mining/expansion_inventory.md（D29–D31、D54、D61、D66、D68）。

保留 P0 切片 5 份与现场/退役样本 7 份（共 12 份已确认用例）的精确 case_id，
并对本地 Regression/Holdout 目录中其余全部 PDF 执行内容族聚类、37 份附录与历史库提示补全及防泄漏检查。

用法：
  .venv/bin/python -B -m harness.build_manifest             # 联网只读查生产历史库补全提示
  .venv/bin/python -B -m harness.build_manifest --offline   # 离线模式（不连数据库）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf

from harness.field_reports import (
    FIELD_REPORT_CASE_SPECS,
    RETIRED_HOLDOUT_SPECS,
    collect_field_report_cases,
    compute_case_id,
)
from harness.identity import (
    cached_fingerprints,
    check_holdout_leakage,
    cluster_families,
)
from harness.sync_prod import (
    extract_cover_hints,
    load_exposed_part_numbers,
    query_prod_history_readonly,
)

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT.parent / "承认书智能检测-资料"
MANIFEST = ROOT / "manifest.jsonl"
INVENTORY_OUT = ROOT / "mining/expansion_inventory.md"

_PART_NO_RE = re.compile(r"[A-Z]\d{3}-[A-Z0-9]{4,8}-[A-Z0-9]{3}")
_PRINTED_FORM_RE = re.compile(r"FM-\d{3}(?:\s*V\d+(?:\.\d+)?)?", re.IGNORECASE)

SLICE: list[dict[str, Any]] = [
    {
        "label": "m109-1",
        "path": "Regression Set/M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf",
        "family": "fam-m109-cnq403-010",
        "revision_role": "revised",
        "template_id": "FM-821",
        "accepted_at": "2026-10-24",
        "cover_category": "结构外观类",
        "material_family": "前壳",
        "hints": {
            "printed_form": "FM-821 V2.3",
            "history_templates": {"FM-821": 4},
            "history_range": ["2026-12-10", "2026-12-10"],
        },
    },
    {
        "label": "m109-2",
        "path": "Regression Set/M109-CNQ403-010 AE804A 光辉版前壳承认书(2).pdf",
        "family": "fam-m109-cnq403-010",
        "revision_role": "original",
        "template_id": "FM-821",
        "accepted_at": "2026-10-24",
        "cover_category": "结构外观类",
        "material_family": "前壳",
        "hints": {
            "printed_form": "FM-822 V2.4",
            "history_templates": {"FM-821": 26, "FM-822": 1},
            "history_range": ["2026-11-06", "2026-12-10"],
            "note": "封面印 FM-822（包材表单）用在结构外观类前壳上；黄金 COVER_TEMPLATE_IDENTITY 应为 FAIL（D51）",
        },
    },
    {
        "label": "m715",
        "path": "Regression Set/M715-CQZ000-012.pdf",
        "family": "fam-m715-cqz000-012",
        "revision_role": "original",
        "template_id": "FM-821",
        "accepted_at": "2026-11-28",
        "cover_category": "辅料类",
        "material_family": "辅料",
        "hints": {
            "printed_form": "FM-821 V2.3",
            "history_templates": {"FM-821": 3, "FM-819": 1},
            "history_range": ["2026-12-01", "2026-12-10"],
        },
    },
    {
        "label": "m715-1",
        "path": "Holdout Set/M715-CQZ000-012(1).pdf",
        "family": "fam-m715-cqz000-012",
        "revision_role": "rotated_page_variant",
        "template_id": "FM-821",
        "accepted_at": "2026-11-28",
        "cover_category": "辅料类",
        "material_family": "辅料",
        "hints": {
            "printed_form": "FM-821 V2.3",
            "note": "与 m715 只差第 17 页旋转 90°（F10）；文件仍在 Holdout Set 目录，按 D6、D66 归 regression",
        },
    },
    {
        "label": "n706",
        "path": "Regression Set/N706-CRJ000-000 U502BF  V1.0 当代.pdf",
        "family": "fam-n706-crj000-000",
        "revision_role": "standalone",
        "template_id": "FM-820",
        "accepted_at": "2026-07-20",
        "cover_category": "摄像头类",
        "material_family": "TP",
        "hints": {
            "printed_form": "FM-820 V1.2",
            "history_templates": {"FM-820": 57, "FM-819": 2, "FM-818": 1, "FM-823": 1},
            "history_range": ["2026-09-02", "2026-12-10"],
            "note": "封面 DATE 2026/7/20，批准栏手写日期 7/21；第一次生产检测为 2026-09-02",
        },
    },
]

# 来自《泛化能力评测报告.pdf》第 9 页附录的 37 份样本物料族类与模板参考映射（D56）。
TESTER_APPENDIX_HINTS: dict[str, tuple[str, str]] = {
    "M110-CQ3102-010+V557A中框组件青金石蓝黑素喷涂哑光金属漆三涂CD纹无NFC+誉鑫+V1.0.pdf": ("ID外观", "FM-819"),
    "P123-CS8100-000静寂蓝-泰科盛-V1.0.pdf": ("ID外观", "FM-819"),
    "M206-CQ7100-000-ID样标准承认书.pdf": ("ID样", "FM-819"),
    "N102-CQ6A00-000承认书  (1).pdf": ("PCB", "FM-821"),
    "N706-CRJ000-000 U502BF  V1.0 当代.pdf": ("TP", "FM-820"),
    "M110-CNQ040-001 AE804A 中框组件V1.1.pdf": ("中框", "FM-821"),
    "M110-CNQ400-000 AE804A 中框组件(1).pdf": ("中框", "FM-821"),
    "M110-CNQ400-000 AE804A 中框组件.pdf": ("中框", "FM-821"),
    "M501-CQ6020-000美晨V1.0.pdf": ("五金", "FM-821"),
    "长讯 N205-CQJ000-001 U205AA_charge屏蔽罩_绝缘漆_洋白铜_长讯 承认书.pdf": ("五金", "FM-821"),
    "P101-CRY020-000 .pdf": ("充电器", "FM-872"),
    "M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf": ("前壳", "FM-821"),
    "M109-CNQ403-010 AE804A 光辉版前壳承认书(2).pdf": ("前壳", "FM-822"),
    "P237-CQM010-000.pdf": ("包材", "FM-822"),
    "M111-CNQ403-010 AE804A 光辉版后壳承认书(2).pdf": ("后壳", "FM-821"),
    "M111-CNQ403-010 AE804A 光辉版后壳承认书(4).pdf": ("后壳", "FM-821"),
    "20260806015518489.pdf": ("图纸", "FM-821"),
    "M109-CS9040-000.pdf": ("壳料", "FM-821"),
    "M411-CPH021-001 桌边支架充电宝仓组件 承认书资料2026512.pdf": ("壳料", "FM-821"),
    "壳料标准承认书.pdf": ("壳料", "FM-821"),
    "M302-CNQ400-000\xa0\xa0AE804A光辉版功能键组件.pdf": ("按键", "FM-821"),
    "M323-CNQ030-000\xa0AE804A光辉版电池盖解锁键\xa0丝绸白.pdf": ("按键", "FM-821"),
    "N402-CRP000-020承认书(已盖章)4(4).pdf": ("机电", "FM-823"),
    "M112-CNQ400-000 AE804A 光辉版电池盖承认书(1).pdf": ("电池盖", "FM-821"),
    "M716-CL7050-001.pdf": ("硅胶", "FM-821"),
    "M716-CL7050-002.pdf": ("硅胶", "FM-821"),
    "M109-CNQ400-000.pdf": ("结构件", "FM-819"),
    "M601-CQ3100-003.pdf": ("结构件", "FM-818"),
    "M725-CNM000-002华熠V1.0.pdf": ("结构件", "FM-821"),
    "M411-CS7030-001.pdf": ("辅料", "FM-821"),
    "M709-CL7001-018.pdf": ("辅料", "FM-821"),
    "M709-CNQ000-002.pdf": ("辅料", "FM-821"),
    "M709-CNZ000-108.pdf": ("辅料", "FM-821"),
    "M715-CQZ000-012.pdf": ("辅料", "FM-821"),
    "M721-CQ5000-003.pdf": ("辅料", "FM-821"),
    "辅料标准承认书.pdf": ("辅料", "FM-821"),
    "P104-CQZ000-000.pdf": ("锂电池", "FM-920"),
}

_RENAMED_M109_COPY = "Regression Set/泛化能力评测报告.pdf"

# 2026-12-19 用户确认的 14 份扩展基准（第 1 档全 8 模板哨兵 7 份 + 第 2 档 FM-821 历史故障 7 份）。
# 单独固化覆盖值，重跑 build_manifest 时不会丢失人工核验的封面日期与确认标记。
CONFIRMED_OVERRIDES: dict[str, dict[str, Any]] = {
    "Regression Set/M109-CNQ400-000.pdf": {
        "template_id": "FM-819",
        "accepted_at": "2026-11-10",
        "accepted_at_source": "cover_date",
        "cover_category": "ID外观效果确认类",
        "material_family": "ID外观",
        "printed_form": "FM-819 V2.4",
        "note": "扫描封面目测 FM-819 V2.4、DATE 2026年11月10日；封面印 ID外观效果确认类（原附录标 结构件）",
    },
    "Regression Set/M110-CQ3102-010+V557A中框组件青金石蓝黑素喷涂哑光金属漆三涂CD纹无NFC+誉鑫+V1.0.pdf": {
        "template_id": "FM-819",
        "accepted_at": "2026-03-12",
        "accepted_at_source": "cover_date",
        "cover_category": "ID外观效果类",
        "material_family": "ID外观",
        "printed_form": "FM-819 V2.4",
        "note": "表单蓝框 DATE 2026年3月12日（原纯文本提取漏读）",
    },
    "Regression Set/M601-CQ3100-003.pdf": {
        "template_id": "FM-818",
        "accepted_at": "2026-08-03",
        "accepted_at_source": "cover_date",
        "cover_category": "机模类",
        "material_family": "机模",
        "printed_form": "FM-818 V2.0",
        "note": "扫描封面目测 FM-818 V2.0、DATE 2026年8月3日；封面印 机模类（原附录标 结构件）",
    },
    "Regression Set/P237-CQM010-000.pdf": {
        "template_id": "FM-822",
        "accepted_at": "2026-05-27",
        "accepted_at_source": "cover_date",
        "cover_category": "包材类",
        "material_family": "包材",
        "printed_form": "FM-822 V2.3",
        "note": "表单蓝框 DATE 2026年5月27日（原纯文本提取漏读）",
    },
    "Regression Set/N402-CRP000-020承认书(已盖章)4(4).pdf": {
        "template_id": "FM-823",
        "accepted_at": "2026-07-01",
        "accepted_at_source": "cover_date",
        "cover_category": "机电类",
        "material_family": "机电",
        "printed_form": "FM-823 V2.3",
        "note": "表单蓝框 DATE 20260701（原纯文本提取截断为 202607）",
    },
    "Regression Set/P101-CRY020-000 .pdf": {
        "template_id": "FM-872",
        "accepted_at": "2026-07-28",
        "accepted_at_source": "cover_date",
        "cover_category": "旅行充电器类",
        "material_family": "充电器",
        "printed_form": "FM-872 V1.0",
    },
    "Regression Set/P104-CQZ000-000.pdf": {
        "template_id": "FM-920",
        "accepted_at": "2025-05-18",
        "accepted_at_source": "cover_date",
        "cover_category": "锂电池类",
        "material_family": "锂电池",
        "printed_form": "FM-920 V1.0",
        "note": "用户确认按封面正文 DATE 2025-05-18 与 FM-920 判定（同页页脚版权与 PDF creationDate 为 2026-05-18）",
    },
    "Regression Set/M109-CS9040-000.pdf": {
        "template_id": "FM-821",
        "accepted_at": "2026-08-31",
        "accepted_at_source": "cover_date",
        "cover_category": "壳料类",
        "material_family": "壳料",
        "printed_form": "FM-821 V2.3",
    },
    "Regression Set/M110-CNQ400-000 AE804A 中框组件(1).pdf": {
        "template_id": "FM-821",
        "accepted_at": "2026-10-22",
        "accepted_at_source": "cover_date",
        "cover_category": "塑胶类",
        "material_family": "中框",
        "printed_form": "FM-821 V2.3",
    },
    "Regression Set/M411-CPH021-001 桌边支架充电宝仓组件 承认书资料2026512.pdf": {
        "template_id": "FM-821",
        "accepted_at": "2026-05-09",
        "accepted_at_source": "cover_date",
        "cover_category": "壳料类",
        "material_family": "壳料",
        "printed_form": "FM-821 V2.3",
    },
    "Regression Set/M411-CS7030-001.pdf": {
        "template_id": "FM-821",
        "accepted_at": "2026-12-01",
        "accepted_at_source": "cover_date",
        "cover_category": "壳料类",
        "material_family": "壳料",
        "printed_form": "FM-821 V2.3",
        "note": "扫描封面目测 FM-821 V2.3、DATE 2026/12/1；封面印 壳料类（原附录标 辅料）",
    },
    "Regression Set/M721-CQ5000-003.pdf": {
        "template_id": "FM-821",
        "accepted_at": "2026-08-24",
        "accepted_at_source": "cover_date",
        "cover_category": "辅料类",
        "material_family": "辅料",
        "printed_form": "FM-821 V2.3",
        "note": "扫描歪斜封面目测 FM-821 V2.3、DATE 2026/8/24",
    },
    "Regression Set/M725-CNM000-002华熠V1.0.pdf": {
        "template_id": "FM-821",
        "accepted_at": "2026-07-13",
        "accepted_at_source": "cover_date",
        "cover_category": "结构类",
        "material_family": "结构件",
        "printed_form": "FM-821 V2.3",
    },
    "Regression Set/N102-CQ6A00-000承认书  (1).pdf": {
        "template_id": "FM-821",
        "accepted_at": "2026-07-13",
        "accepted_at_source": "cover_date",
        "cover_category": "PCB类",
        "material_family": "PCB",
        "printed_form": "FM-821 V2.3",
    },
}


def apply_confirmed_override(row: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """按用户确认值更新 manifest 行，并依 D61 重算 case_id。"""
    updated = dict(row)
    updated["template_id"] = override["template_id"]
    updated["accepted_at"] = override["accepted_at"]
    updated["accepted_at_source"] = override["accepted_at_source"]
    updated["cover_category"] = override["cover_category"]
    updated["material_family"] = override["material_family"]
    updated["case_id"] = compute_case_id(
        updated["file_sha256"],
        updated["pdf_filename"],
        updated["template_id"],
        updated["accepted_at"] or "",
    )
    hints = dict(updated.get("hints") or {})
    if override.get("printed_form"):
        hints["printed_form"] = override["printed_form"]
    if override.get("note"):
        hints["note"] = override["note"]
    updated["hints"] = hints
    updated["confirmed"] = {"template_id": True, "accepted_at": True, "content_family": True}
    return updated


def _normalize_name(name: str) -> str:
    return re.sub(r"\s+", " ", name.replace("\xa0", " ")).strip()


def _build_slice_rows(data_dir: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in SLICE:
        pdf = data_dir / item["path"]
        raw = pdf.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            pages = len(doc)
        filename = pdf.name
        rows.append(
            {
                "case_id": compute_case_id(sha, filename, item["template_id"], item["accepted_at"]),
                "label": item["label"],
                "file_sha256": sha,
                "content_family_id": item["family"],
                "revision_role": item["revision_role"],
                "pdf_filename": filename,
                "pdf_path": f"承认书智能检测-资料/{item['path']}",
                "pages": pages,
                "template_id": item["template_id"],
                "accepted_at": item["accepted_at"],
                "accepted_at_source": "cover_date",
                "cover_category": item["cover_category"],
                "material_family": item["material_family"],
                "set": "regression",
                "source": "local",
                "filename_synthetic": False,
                "retired_from_holdout": False,
                "hints": item["hints"],
                "confirmed": {"template_id": True, "accepted_at": True, "content_family": True},
            }
        )
    return rows


def _make_label(filename: str, sha256: str, used: set[str]) -> str:
    part = _PART_NO_RE.search(filename)
    base = part.group(0).lower() if part else re.sub(r"[^a-z0-9]+", "-", Path(filename).stem.lower()).strip("-")
    if not base:
        base = f"doc-{sha256[:8]}"
    cand = base
    if cand in used:
        cand = f"{base}-{sha256[:6]}"
    suffix = 2
    while cand in used:
        cand = f"{base}-{sha256[:6]}-{suffix}"
        suffix += 1
    used.add(cand)
    return cand


def _printed_form_from_cover(pdf_bytes: bytes) -> str | None:
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        p1 = doc[0].get_text() if len(doc) else ""
    m = _PRINTED_FORM_RE.search(p1)
    return re.sub(r"\s+", " ", m.group(0).upper()) if m else None


def _prod_sync_metadata(report_path: Path | None) -> dict[str, dict[str, Any]]:
    if not report_path or not report_path.is_file():
        return {}
    report = json.loads(report_path.read_text(encoding="utf-8"))
    by_sha: dict[str, dict[str, Any]] = {}
    for item in report.get("kept") or []:
        by_sha[item["sha256"]] = item
    return by_sha


def build_all(
    *,
    data_dir: Path | None = None,
    reports_dir: Path | None = None,
    mining_path: Path | None = None,
    sync_report_path: Path | None = None,
    cache_path: Path | None = None,
    db_rows: list[dict[str, Any]] | None = None,
    use_db: bool = True,
) -> list[dict[str, Any]]:
    """构建完整 manifest 行：12 份已确认用例 + 其余全部本地与生产同步 PDF。"""
    d_dir = data_dir or DATA
    appendix_norm = {_normalize_name(k): v for k, v in TESTER_APPENDIX_HINTS.items()}

    slice_rows = _build_slice_rows(d_dir)
    fr_rows, _ = collect_field_report_cases(
        reports_dir=reports_dir,
        data_dir=d_dir,
        specs=FIELD_REPORT_CASE_SPECS,
        retired_specs=RETIRED_HOLDOUT_SPECS,
    )
    confirmed_rows = slice_rows + fr_rows
    confirmed_by_rel = {r["pdf_path"].removeprefix("承认书智能检测-资料/"): r for r in confirmed_rows}
    used_labels = {r["label"] for r in confirmed_rows}

    all_pdfs = sorted(
        list((d_dir / "Regression Set").glob("*.pdf"))
        + list((d_dir / "Holdout Set").glob("*.pdf"))
    )
    paths_by_sha: dict[str, Path] = {}
    rels_all: list[tuple[str, Path, str]] = []
    for p in all_pdfs:
        rel = str(p.relative_to(d_dir))
        sha = hashlib.sha256(p.read_bytes()).hexdigest()
        rels_all.append((rel, p, sha))
        paths_by_sha.setdefault(sha, p)

    known_families: dict[str, str] = {r["file_sha256"]: r["content_family_id"] for r in confirmed_rows}
    for rel, _, sha in rels_all:
        if rel == _RENAMED_M109_COPY:
            known_families[sha] = "fam-m109-cn5040-010"

    fps = cached_fingerprints(paths_by_sha, cache_path)
    filenames_by_sha = {sha: p.name for sha, p in paths_by_sha.items()}
    clustered_by_sha = cluster_families(
        fps, known_families=known_families, filenames=filenames_by_sha
    )

    history = db_rows if db_rows is not None else (query_prod_history_readonly() if use_db else [])
    db_by_name: dict[str, list[dict[str, Any]]] = {}
    for row in history:
        db_by_name.setdefault(row["filename"], []).append(row)

    exposed_parts = load_exposed_part_numbers(mining_path=mining_path, reports_dir=reports_dir)
    sync_meta = _prod_sync_metadata(sync_report_path)

    members_by_family: dict[str, list[tuple[str, Path, str]]] = {}
    for rel, p, sha in rels_all:
        fam = clustered_by_sha[sha]
        members_by_family.setdefault(fam, []).append((rel, p, sha))

    exposed_families: set[str] = {r["content_family_id"] for r in confirmed_rows}
    for fam, members in members_by_family.items():
        for rel, p, _sha in members:
            if rel.startswith("Regression Set/"):
                exposed_families.add(fam)
                break
            parts = set(_PART_NO_RE.findall(p.name))
            if parts & exposed_parts:
                exposed_families.add(fam)
                break
            if len(db_by_name.get(p.name, [])) > 3:
                exposed_families.add(fam)
                break

    extra_rows: list[dict[str, Any]] = []
    for rel, p, sha in rels_all:
        if rel in confirmed_by_rel:
            continue
        raw = p.read_bytes()
        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            pages = len(doc)
        fam = clustered_by_sha[sha]
        target_set = "regression" if fam in exposed_families else "holdout"
        retired_holdout = rel.startswith("Holdout Set/") and target_set == "regression"

        sync_info = sync_meta.get(sha)
        is_prod = sync_info is not None or "_prod_" in p.name or p.name.startswith("prod_")
        filename_synthetic = bool(
            (sync_info and sync_info.get("filename_synthetic"))
            or rel == _RENAMED_M109_COPY
            or "_prod_" in p.name
            or p.name.startswith("prod_")
        )

        printed_form = _printed_form_from_cover(raw)
        _, cover_date = extract_cover_hints(raw)
        hist_rows = db_by_name.get(p.name, [])
        hist_templates = dict(Counter(r["template_id"] for r in hist_rows))
        hist_dates = sorted(str(r["started_at"])[:10] for r in hist_rows if r.get("started_at"))
        first_prod = hist_dates[0] if hist_dates else None

        app_hint = appendix_norm.get(_normalize_name(p.name))
        if app_hint:
            mat_family, default_tpl = app_hint
        else:
            mat_family = None
            if hist_templates:
                default_tpl = Counter(r["template_id"] for r in hist_rows).most_common(1)[0][0]
            elif printed_form:
                form_code = printed_form.split()[0]
                default_tpl = "FM-821" if form_code == "FM-848" else form_code
            else:
                default_tpl = "FM-821"

        accepted_at = cover_date or first_prod
        accepted_at_source = (
            "cover_date" if cover_date else ("first_prod_inspection" if first_prod else "missing")
        )
        case_id = compute_case_id(sha, p.name, default_tpl, accepted_at or "")

        hints: dict[str, Any] = {}
        if printed_form:
            hints["printed_form"] = printed_form
        if hist_templates:
            hints["history_templates"] = hist_templates
            hints["history_range"] = [hist_dates[0], hist_dates[-1]]
        hints["prod_inspection_count"] = len(hist_rows)
        if first_prod:
            hints["first_prod_inspection"] = first_prod
        if rel == _RENAMED_M109_COPY:
            hints["note"] = "名为泛化能力评测报告.pdf，实为 M109-CN5040-010 的改名副本（与 21 页 FM-821 视觉一致）；真实 10 页报告位于资料目录顶层"
        elif retired_holdout:
            hints["note"] = f"文件在 Holdout Set 目录但同族生产检测 {len(hist_rows)} 次或已暴露，按 D29/D66 归入 regression（已退役）"

        row = {
            "case_id": case_id,
            "label": _make_label(p.name, sha, used_labels),
            "file_sha256": sha,
            "content_family_id": fam,
            "revision_role": "standalone",
            "pdf_filename": p.name,
            "pdf_path": f"承认书智能检测-资料/{rel}",
            "pages": pages,
            "template_id": default_tpl,
            "accepted_at": accepted_at,
            "accepted_at_source": accepted_at_source,
            "cover_category": None,
            "material_family": mat_family,
            "set": target_set,
            "source": "prod" if is_prod else "local",
            "filename_synthetic": filename_synthetic,
            "retired_from_holdout": retired_holdout,
            "hints": hints,
            "confirmed": {"template_id": False, "accepted_at": False, "content_family": False},
        }
        if rel in CONFIRMED_OVERRIDES:
            row = apply_confirmed_override(row, CONFIRMED_OVERRIDES[rel])
        extra_rows.append(row)

    extra_rows.sort(key=lambda r: (r["set"], r["label"]))
    all_rows = confirmed_rows + extra_rows
    leaks = check_holdout_leakage(all_rows)
    if leaks:
        raise ValueError("检测到 Holdout 跨集泄漏：\n" + "\n".join(leaks))
    return all_rows


def render_inventory(rows: list[dict[str, Any]]) -> str:
    """生成扩样盘点摘要 mining/expansion_inventory.md。"""
    confirmed = [r for r in rows if all(r["confirmed"].values())]
    reg_unconf = [r for r in rows if not all(r["confirmed"].values()) and r["set"] == "regression"]
    hold_unconf = [r for r in rows if not all(r["confirmed"].values()) and r["set"] == "holdout"]
    hold_families = sorted({r["content_family_id"] for r in hold_unconf})

    lines = [
        "# 扩展阶段全量样本盘点（自动生成）",
        "",
        f"- 总用例数：**{len(rows)}**（已确认 **{len(confirmed)}** / 待确认 **{len(rows) - len(confirmed)}**）",
        f"- Regression 集：**{sum(r['set'] == 'regression' for r in rows)}**（已确认 {len(confirmed)} + 待确认 {len(reg_unconf)}）",
        f"- Holdout 集：**{len(hold_unconf)}** 份文档、**{len(hold_families)}** 个内容族（全部待确认）",
        "",
    ]
    if len(hold_unconf) < 10:
        lines.append("> D48/D66 提示：Holdout 样本不足 10 份，发布评审仅作定性预警。")
        lines.append("")

    lines.extend([f"## 已确认用例（{len(confirmed)} 份，可执行 `--confirmed-only`）", "", "| label | case_id | 模板 | 日期 | 内容族 | 来源 |", "| --- | --- | --- | --- | --- | --- |"])
    for r in confirmed:
        lines.append(
            f"| {r['label']} | `{r['case_id']}` | {r['template_id']} | {r['accepted_at']} | `{r['content_family_id']}` | {r['source']} |"
        )

    lines.extend(["", f"## 待确认 Regression 候选（{len(reg_unconf)} 份）", "", "| label | 文件名 | 模板提示 | 日期提示 | 内容族 | 生产次数 |", "| --- | --- | --- | --- | --- | ---: |"])
    for r in reg_unconf:
        lines.append(
            f"| {r['label']} | {r['pdf_filename']} | {r['template_id']} | {r['accepted_at'] or 'MISSING'} | `{r['content_family_id']}` | {r['hints'].get('prod_inspection_count', 0)} |"
        )

    lines.extend(["", f"## 待确认 Holdout 候选（{len(hold_unconf)} 份 / {len(hold_families)} 族）", "", "| label | 文件名 | 模板提示 | 日期提示 | 内容族 | 生产次数 |", "| --- | --- | --- | --- | --- | ---: |"])
    for r in hold_unconf:
        lines.append(
            f"| {r['label']} | {r['pdf_filename']} | {r['template_id']} | {r['accepted_at'] or 'MISSING'} | `{r['content_family_id']}` | {r['hints'].get('prod_inspection_count', 0)} |"
        )

    lines.extend([
        "",
        "## 人工复核提示",
        "",
        "- `fam-12e1a1e0`（`prod_3dc9566c.pdf`、`prod_7cdb70de.pdf`、`prod_f910bf0d.pdf`）：来自 2026-11-13 / 11-17 扫描封面同批上传，请人工核对是否含已出现在挖掘记录里的 `M109-CNQ402-000`（若确认包含，须按 D66 将整族转入 Regression）。",
        "- `泛化能力评测报告.pdf`（Regression Set 目录内）：实为 `M109-CN5040-010` 改名副本，已标 `filename_synthetic=true` 并归入 `fam-m109-cn5040-010`。",
        "- `M111-CNQ400-000.pdf`（原 Holdout Set 目录）：生产库检测 6 次（> 3），已按 D29/D66 归入 `regression` 并标 `retired_from_holdout=true`。",
    ])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="不查询生产历史库")
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--inventory", type=Path, default=INVENTORY_OUT)
    args = parser.parse_args(argv)

    rows = build_all(
        sync_report_path=ROOT / "mining/prod_sync_report.json",
        cache_path=ROOT / "mining/fp_cache.json",
        use_db=not args.offline,
    )
    args.manifest.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    args.inventory.parent.mkdir(parents=True, exist_ok=True)
    args.inventory.write_text(render_inventory(rows), encoding="utf-8")

    confirmed = sum(all(r["confirmed"].values()) for r in rows)
    reg = sum(r["set"] == "regression" for r in rows)
    hold = sum(r["set"] == "holdout" for r in rows)
    print(f"写入 {args.manifest}: 共 {len(rows)} 份用例（已确认 {confirmed}，Regression {reg} / Holdout {hold}）")
    print(f"写入 {args.inventory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
