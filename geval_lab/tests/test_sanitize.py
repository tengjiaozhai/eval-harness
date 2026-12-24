"""离线单测：确定性脱敏器、16 种 evidence.type 摘要提取与 PII 拦截。"""

from __future__ import annotations

import json
from pathlib import Path

from geval_lab.sanitize import (
    MAX_SUMMARY_LEN,
    find_pii_leaks,
    rule_scope,
    sanitize_record,
    summarize_evidence,
)

ALL_16_EVIDENCE_TYPES = [
    ("BomEvidence", {"found": True, "pages": [7], "items": [{"page": 7, "material_name": "后壳", "manufacturer": "和鸣威"}]}),
    ("ColorDrawingEvidence", {"page_no": 3, "expected_colors": [{"color": "白"}], "drawing_title": "TN-FR-AE804-白", "title_color": "白"}),
    ("CoverIdentityEvidence", {"cover_page": 1, "observed_form_id": "FM-848", "observed_version": "V1.4"}),
    ("CpkIntegrityEvidence", {"report_pages": [11], "checked_column_count": 3, "issues": [{"page_no": 11, "cavity": "M1", "dimension_id": "9", "row_label": "MAX.", "issue_kind": "missing", "raw_value": ""}]}),
    ("CpkValidationEvidence", {"marks_found": False, "cpk_report_found": False, "threshold": 1.33}),
    ("CtqParameterEvidence", {"section_page": 5, "native_table_present": True, "block_count": 3, "rows": [{"page_number": 5, "block_title": "注塑", "label": "温度", "groups": [{"group_index": 1, "setting_text": "310", "actual_text": "305"}, {"group_index": 2, "setting_text": "305", "actual_text": "298"}]}]}),
    ("DocumentPartNumberEvidence", {"expected_part_number": "M109-CNQ400-000", "occurrences": [{"page_no": 4, "normalized_value": "M109-CNQ401-000", "source": "ocr"}]}),
    ("DocumentQualityEvidence", {"target_pages": [4], "pages": [{"page_no": 4, "dimension_state": "unclear", "issues": [{"kind": "pixelated", "severity": "minor", "description": "模糊"}]}]}),
    ("FaiThroughputEvidence", {"section_page": 4, "aligned": True, "fai_rate": "100%", "throughput_stages": [{"stage_name": "DVT1", "target": None, "target_readability": "blank", "actual": "96%", "actual_readability": "value"}]}),
    ("FilenameEvidence", {"original_filename": "N205-CSA000-N280B_长讯承认书.pdf", "checked_filename": "N205-CSA000-N280B_长讯承认书.pdf", "part_number": None}),
    ("FullDimensionReportEvidence", {"drawing_pages": [6], "report_found": True, "report_page": 8, "coverage_complete": False, "issues": [{"message": "尺寸冲突"}]}),
    ("MaterialTableEvidence", {"page": 20, "table_recovered": True, "part_number": None, "part_number_readability": "absent", "rows": [{"row": 1, "material_name": "电阻", "test_date": "2025-07-25"}]}),
    ("ReliabilityReportEvidence", {"report_found": True, "report_pages": [44], "result_column_found": True, "result_rows": [{"row": 26, "page_no": 44, "result_text": "NG", "readability": "value"}]}),
    ("RevisionHistoryVersionEvidence", {"section_page": 3, "table_found": True, "rows": [{"row_no": 1, "version": "V0.1", "has_other_content": True}]}),
    ("SealRegionEvidence", {"pages": [{"page_no": 40, "scope": "page", "seals": [], "reason": ""}]}),
    ("SectionIndexEvidence", {"section_name": "必备章节", "toc_page": 3, "missing_sections": ["电池规格"]}),
]


def test_consistent_part_number_and_vendor_redaction() -> None:
    msg = "文件名料号 M109-CNQ400-000；第 4 页：M109-CNQ401-000（OCR）；天珑料号空白；厂商和鸣威。"
    ev = {
        "type": "DocumentPartNumberEvidence",
        "data": {
            "expected_part_number": "M109-CNQ400-000",
            "occurrences": [{"page_no": 4, "normalized_value": "M109-CNQ401-000", "source": "ocr"}],
            "exempt_pages": [],
        },
    }
    clean_msg, clean_ev = sanitize_record("DOCUMENT_PART_NUMBER_CONSISTENCY", msg, ev)
    assert "PART_01" in clean_msg and "PART_01" in clean_ev
    assert "PART_02" in clean_msg and "PART_02" in clean_ev
    assert "CLIENT_A" in clean_msg
    assert "VENDOR_01" in clean_msg
    assert find_pii_leaks(clean_msg + "\n" + clean_ev) == []


def test_filename_and_truncation() -> None:
    ev = {
        "type": "FilenameEvidence",
        "data": {
            "original_filename": "N205-CSA000-N280B_BB屏蔽框长讯承认书.pdf",
            "checked_filename": "N205-CSA000-N280B_BB屏蔽框长讯承认书.pdf",
            "part_number": None,
        },
    }
    msg = "原文件名未包含符合 Tinno 格式的料号：N205-CSA000-N280B_BB屏蔽框长讯承认书.pdf"
    clean_msg, clean_ev = sanitize_record("FILE_PART_NUMBER", msg, ev)
    assert "INVALID_FILE_01.pdf" in clean_msg
    assert "INVALID_FILE_01.pdf" in clean_ev
    assert find_pii_leaks(clean_msg + "\n" + clean_ev) == []

    long_ev = {"type": "FullDimensionReportEvidence", "data": {"issues": [{"message": f"问题{i}:" + "A" * 500} for i in range(6)]}}
    summary = summarize_evidence(long_ev)
    assert len(summary) <= MAX_SUMMARY_LEN
    assert summary.endswith("...[truncated]")


def test_all_16_evidence_types_and_rule_scope() -> None:
    for ev_type, payload in ALL_16_EVIDENCE_TYPES:
        summary = summarize_evidence({"type": ev_type, "data": payload})
        assert summary.startswith(f"[{ev_type}]")
        assert len(summary) <= MAX_SUMMARY_LEN
    assert rule_scope("FILE_PART_NUMBER") == "doc_level"
    assert rule_scope("REQUIRED_SEALS") == "page_level"


def test_find_pii_leaks_catches_raw_values() -> None:
    leaks = find_pii_leaks("M109-CNQ400-000 天珑 某测试有限公司 /Users/a/b.pdf foo.pdf N280A")
    tags = {x.split(":", 1)[0] for x in leaks}
    assert {"part", "literal", "company", "path", "pdf", "project"}.issubset(tags)


def test_generated_items_have_zero_pii_leaks() -> None:
    items_path = Path(__file__).resolve().parent.parent / "data" / "items.json"
    if not items_path.is_file():
        return
    doc = json.loads(items_path.read_text(encoding="utf-8"))
    for item in doc["items"]:
        blob = f"{item['message']}\n{item['evidence_summary']}"
        assert find_pii_leaks(blob) == [], f"{item['sample_id']} leaked: {find_pii_leaks(blob)}"
