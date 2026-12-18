"""import_history 测试：覆盖批合成、gate 截断补全、n=2 翻转统计与 score 兼容。"""

from __future__ import annotations

import json
from pathlib import Path

from harness.golden import CaseGolden, RuleGolden
from harness.import_history import import_tester_baseline
from harness.score import _load_run


def _fake_db_row(
    idx: int,
    filename: str,
    template_id: str,
    batch_id: str,
    results: list[dict],
) -> dict:
    return {
        "id": idx,
        "filename": filename,
        "template_id": template_id,
        "status": "CHECK_FAILED",
        "started_at": "2026-12-10T03:00:00+00:00",
        "finished_at": "2026-12-10T03:01:00+00:00",
        "elapsed_ms": 60000,
        "batch_id": batch_id,
        "report": {
            "template_id": template_id,
            "ruleset_version": "v2-foundation-20",
            "status": "CHECK_FAILED",
            "results": results,
        },
    }


def test_import_overlay_gate_stopped_and_n2_stability(tmp_path: Path) -> None:
    manifest = [
        {
            "case_id": "case-aaaaaaaaaaaa",
            "label": "doc-a",
            "file_sha256": "a" * 64,
            "content_family_id": "fam-a",
            "pdf_filename": "A.pdf",
            "template_id": "FM-821",
            "accepted_at": "2026-10-24",
            "accepted_at_source": "cover_date",
            "material_family": "前壳",
            "set": "regression",
            "confirmed": {"template_id": True, "accepted_at": True, "content_family": True},
        },
        {
            "case_id": "case-bbbbbbbbbbbb",
            "label": "doc-b",
            "file_sha256": "b" * 64,
            "content_family_id": "fam-b",
            "pdf_filename": "B.pdf",
            "template_id": "FM-820",
            "accepted_at": "2026-12-10",
            "accepted_at_source": "cover_date",
            "material_family": "TP",
            "set": "regression",
            "confirmed": {"template_id": True, "accepted_at": True, "content_family": True},
        },
    ]

    primary = [
        _fake_db_row(
            1,
            "A.pdf",
            "FM-821",
            "batch_1c7f0f",
            [
                {"rule_id": "FILE_PART_NUMBER", "status": "PASS", "reason_code": "OK", "message": "ok"},
                {"rule_id": "COVER_TEMPLATE_IDENTITY", "status": "FAIL", "reason_code": "FORM_IDENTITY_MISMATCH", "message": "bad"},
            ],
        ),
        _fake_db_row(
            2,
            "B.pdf",
            "FM-820",
            "batch_1c7f0f",
            [
                {"rule_id": "FILE_PART_NUMBER", "status": "PASS", "reason_code": "OK", "message": "ok"},
                {"rule_id": "REQUIRED_SEALS", "status": "FAIL", "reason_code": "SEAL_MISSING", "message": "miss"},
            ],
        ),
    ]
    # 模板修正批将 A.pdf 改为 FM-822
    correction = [
        _fake_db_row(
            3,
            "A.pdf",
            "FM-822",
            "batch_31b58b",
            [
                {"rule_id": "FILE_PART_NUMBER", "status": "PASS", "reason_code": "OK", "message": "ok"},
                {"rule_id": "COVER_TEMPLATE_IDENTITY", "status": "PASS", "reason_code": "OK", "message": "ok"},
            ],
        )
    ]
    # n=2 复跑 B.pdf：REQUIRED_SEALS FAIL -> PASS
    repeat = [
        _fake_db_row(
            4,
            "B.pdf",
            "FM-820",
            "batch_05ed0a",
            [
                {"rule_id": "FILE_PART_NUMBER", "status": "PASS", "reason_code": "OK", "message": "ok"},
                {"rule_id": "REQUIRED_SEALS", "status": "PASS", "reason_code": "REQUIRED_SEALS_PRESENT", "message": "ok"},
            ],
        )
    ]

    out_dir = tmp_path / "run-tester-20261210"
    rep_dir = tmp_path / "run-tester-20261210-repeat"
    primary_recs, _, stability = import_tester_baseline(
        manifest_rows=manifest,
        primary_rows=primary,
        correction_rows=correction,
        repeat_rows=repeat,
        out_dir=out_dir,
        repeat_out_dir=rep_dir,
    )
    assert len(primary_recs) == 2
    by_name = {r["case"]["pdf_filename"]: r for r in primary_recs}
    # 覆盖后 A.pdf 使用 FM-822 且生成与原 golden 不同的 case_id，避免身份冲突报错
    assert by_name["A.pdf"]["case"]["template_id"] == "FM-822"
    assert by_name["A.pdf"]["case"]["case_id"] != "case-aaaaaaaaaaaa"

    assert stability["total_pairs"] == 2
    assert stability["total_flips"] == 1
    assert stability["per_rule"]["REQUIRED_SEALS"] == {"flips": 1, "n": 1}

    # 验证输出可直接喂给 score._load_run
    goldens = {
        "case-bbbbbbbbbbbb": CaseGolden(
            case_id="case-bbbbbbbbbbbb",
            file_sha256="b" * 64,
            content_family_id="fam-b",
            pdf_filename="B.pdf",
            filename_synthetic=False,
            template_id="FM-820",
            accepted_at="2026-12-10",
            accepted_at_source="cover_date",
            set="regression",
            rules={
                "FILE_PART_NUMBER": RuleGolden(
                    annotation_status="confirmed",
                    mode="blind",
                    spec_basis="D55",
                    applicable=True,
                    verdict="PASS",
                    readability="readable",
                    confirmed_at="2026-12-10T00:00:00+08:00",
                )
            },
        )
    }
    scored = _load_run(out_dir, goldens)
    assert scored["production"]["metrics"]["accuracy"] == {"count": 1, "n": 1}
    assert json.loads((out_dir / "_run.json").read_text())["reference_baseline"] is True
