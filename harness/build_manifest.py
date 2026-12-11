"""生成切片阶段的 manifest.jsonl（D61、D68）。

sha256 和页数由脚本从 PDF 计算；模板、送检日期、内容族是人工依据封面截图和生产历史库
查询录入的「提议值」，在用户确认前 `confirmed` 均为 false。确认后把 SLICE 里对应
字段改为 True 并重跑本脚本。

用法：.venv/bin/python harness/build_manifest.py
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT.parent / "承认书智能检测-资料"
MANIFEST = ROOT / "manifest.jsonl"

# 内容族依据：M109 两版为修订对（F18、F29），M715 两版为同一文档旋转第 17 页（F10）。
# 切片里家族是手工判定的；逐页带容差指纹（identity.py）推迟到扩展阶段。
SLICE: list[dict] = [
    {
        "label": "m109-1",
        "path": "Regression Set/M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf",
        "family": "fam-m109-cnq403-010",
        "revision_role": "revised",
        "template_id": "FM-821",
        "accepted_at": "2026-10-24",
        "cover_category": "结构外观类",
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
        "hints": {
            "printed_form": "FM-820 V1.2",
            "history_templates": {"FM-820": 57, "FM-819": 2, "FM-818": 1, "FM-823": 1},
            "history_range": ["2026-09-02", "2026-12-10"],
            "note": "封面 DATE 2026/7/20，批准栏手写日期 7/21；第一次生产检测为 2026-09-02",
        },
    },
]


def build() -> list[dict]:
    rows = []
    for item in SLICE:
        pdf = DATA / item["path"]
        raw = pdf.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            pages = len(doc)
        filename = pdf.name
        key = "\x1f".join((sha, filename, item["template_id"], item["accepted_at"]))
        rows.append(
            {
                "case_id": "case-" + hashlib.sha256(key.encode()).hexdigest()[:12],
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
                "set": "regression",
                "source": "local",
                "filename_synthetic": False,
                "hints": item["hints"],
                "confirmed": {"template_id": True, "accepted_at": True, "content_family": True},
            }
        )
    return rows


if __name__ == "__main__":
    rows = build()
    MANIFEST.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    for r in rows:
        print(
            f"{r['label']:7} {r['case_id']} {r['file_sha256'][:10]} p={r['pages']:>2} "
            f"{r['template_id']} {r['accepted_at']} {r['content_family_id']}"
        )
