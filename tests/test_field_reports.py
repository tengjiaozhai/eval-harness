"""field_reports 转换测试：多报告合并、冲突拒批、D50 退役样本与防覆盖保护。"""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf
import pytest

from harness.export_goldens import ExportError, write_goldens
from harness.field_reports import (
    FieldReportCaseSpec,
    collect_field_report_cases,
)
from harness.golden import load_goldens
from harness.p1_annotation import PAGES, questions


def _make_pdf(path: Path, text: str = "Page 1") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    doc.save(path)
    doc.close()
    return path


def _write_report(path: Path, *, pdf_filename: str, accepted_at: str, reported_at: str, rules_yaml: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"""---
pdf_filename: "{pdf_filename}"
pdf_saved_to: "承认书智能检测-资料/Regression Set/"
template_id: "FM-821"
accepted_at: "{accepted_at}"
reported_by: "user"
reported_at: "{reported_at}"
user_words: "test"
rules:
{rules_yaml}
---

## 说明
见 EV-049。
""",
        encoding="utf-8",
    )


def test_merges_multiple_reports_and_builds_retired_holdout(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    reports_dir = tmp_path / "field-reports"
    _make_pdf(data_dir / "Regression Set/A.pdf", "Revised A")
    _make_pdf(data_dir / "Holdout Set/A.pdf", "Old FM-848 A")

    _write_report(
        reports_dir / "2026-12-11-A-CTQ.md",
        pdf_filename="A.pdf",
        accepted_at="2026-12-10",
        reported_at="2026-12-11",
        rules_yaml="""  - rule_id: "CTQ_SETTING_ACTUAL_MATCH"
    expected: "PASS"
    readability: "readable"
    defects: []
    pages: [5]""",
    )
    _write_report(
        reports_dir / "2026-12-17-A-DOC.md",
        pdf_filename="A.pdf",
        accepted_at="2026-12-16",
        reported_at="2026-12-17",
        rules_yaml="""  - rule_id: "DOCUMENT_PART_NUMBER_CONSISTENCY"
    expected: "FAIL"
    readability: "readable"
    defects:
      - reason_code: "DOCUMENT_PART_NUMBER_MISMATCH"
        object: "第2页"
        detail: "test mismatch"
    pages: [2]""",
    )

    spec_main = FieldReportCaseSpec(
        label="a-main",
        rel_path="Regression Set/A.pdf",
        template_id="FM-821",
        accepted_at="2026-12-05",
        accepted_at_source="cover_date",
        content_family_id="fam-a",
        material_family="前壳",
        cover_category="壳料类",
        revision_role="revised",
        retired_from_holdout=True,
        printed_form="FM-821 V2.3",
    )
    spec_old = FieldReportCaseSpec(
        label="a-old",
        rel_path="Holdout Set/A.pdf",
        template_id="FM-821",
        accepted_at="2026-11-25",
        accepted_at_source="cover_date",
        content_family_id="fam-a",
        material_family="前壳",
        cover_category="壳料类",
        revision_role="original",
        retired_from_holdout=True,
        printed_form="FM-848 V1.4",
    )

    rows, goldens = collect_field_report_cases(
        reports_dir=reports_dir,
        data_dir=data_dir,
        specs=(spec_main,),
        retired_specs=((spec_old, "封面印FM-848 V1.4，按D50结构外观类应使用FM-821"),),
    )
    assert len(rows) == 2
    by_label = {r["label"]: r for r in rows}
    g_main = goldens[by_label["a-main"]["case_id"]]
    assert g_main.accepted_at == "2026-12-05"
    assert sorted(g_main.rules) == ["CTQ_SETTING_ACTUAL_MATCH", "DOCUMENT_PART_NUMBER_CONSISTENCY"]
    assert g_main.rules["DOCUMENT_PART_NUMBER_CONSISTENCY"].defects[0].object == "第2页"
    assert g_main.rules["CTQ_SETTING_ACTUAL_MATCH"].spec_basis == "EV-049"

    g_old = goldens[by_label["a-old"]["case_id"]]
    assert g_old.rules["COVER_TEMPLATE_IDENTITY"].verdict == "FAIL"
    assert g_old.rules["COVER_TEMPLATE_IDENTITY"].spec_basis == "D50"

    goldens_dir = tmp_path / "goldens"
    write_goldens(goldens, goldens_dir, force=False)
    assert len(load_goldens(goldens_dir)) == 2
    with pytest.raises(ExportError):
        write_goldens(goldens, goldens_dir, force=False)


def test_conflicting_expected_verdict_raises(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    reports_dir = tmp_path / "field-reports"
    _make_pdf(data_dir / "Regression Set/B.pdf")
    _write_report(
        reports_dir / "2026-12-11-B-1.md",
        pdf_filename="B.pdf",
        accepted_at="2026-12-10",
        reported_at="2026-12-11",
        rules_yaml="""  - rule_id: "REQUIRED_SEALS"
    expected: "PASS"
    readability: "readable"
    defects: []""",
    )
    _write_report(
        reports_dir / "2026-12-12-B-2.md",
        pdf_filename="B.pdf",
        accepted_at="2026-12-10",
        reported_at="2026-12-12",
        rules_yaml="""  - rule_id: "REQUIRED_SEALS"
    expected: "FAIL"
    readability: "readable"
    defects:
      - object: "p1"
        reason_code: "SEAL_MISSING"
        detail: "missing" """,
    )
    spec = FieldReportCaseSpec(
        label="b",
        rel_path="Regression Set/B.pdf",
        template_id="FM-821",
        accepted_at="2026-12-01",
        accepted_at_source="cover_date",
        content_family_id="fam-b",
        material_family="壳料",
        cover_category="壳料类",
        revision_role="standalone",
        retired_from_holdout=False,
        printed_form="FM-821 V2.3",
    )
    with pytest.raises(ValueError, match="结论冲突"):
        collect_field_report_cases(
            reports_dir=reports_dir, data_dir=data_dir, specs=(spec,), retired_specs=()
        )


def test_p1_annotation_ignores_non_slice_manifest_rows() -> None:
    base_rows = [json.loads(line) for line in Path("manifest.jsonl").read_text(encoding="utf-8").splitlines() if line]
    extra = dict(base_rows[0], label="m109-cn5040", case_id="case-extra123456")
    out = questions(base_rows + [extra])
    assert sorted(c["label"] for c in out["cases"]) == sorted(PAGES)
