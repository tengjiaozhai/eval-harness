"""propose.py：验证方案 A 选规、停用规则过滤、新增取页、整组切批与盲标不泄漏。"""

from __future__ import annotations

import json
from pathlib import Path

from harness import propose


def test_evidence_pages_covers_scheme_a_rules():
    assert propose.evidence_pages("DOCUMENT_QUALITY", {"target_pages": [6], "pages": [{"page_no": 7}], "unresolved_pages": [8]}) == [6, 7, 8]
    assert propose.evidence_pages(
        "FULL_DIMENSION_REPORT",
        {"report_page": 9, "drawing_pages": [6], "report_rows": [{"page_no": 10}], "dimensions": [{"drawing_page": 6}]},
    ) == [6, 9, 10]
    assert propose.evidence_pages("DRAWING_COLOR_DESCRIPTION", {"page_no": 3}) == [3]
    assert propose.evidence_pages("CTQ_SETTING_ACTUAL_MATCH", {"section_page": 4, "rows": [{"page_number": 5}]}) == [4, 5]
    assert propose.evidence_pages("MATERIAL_DECLARATION_BOM", {"pages": [20], "items": [{"page": 21}]}) == [20, 21]
    assert propose.evidence_pages("RELIABILITY_REPORT", {"report_pages": [16], "result_rows": [{"page_no": 17}]}) == [16, 17]
    assert propose.evidence_pages("COVER_SIGNATURES", {"cover_page": 1}) == [1]
    assert propose.evidence_pages("PROCESS_SECTION_PRESENT", {"found_page": 7, "toc_page": 2}) == [2, 7]


def test_select_rules_scheme_a_filters_disabled_and_includes_history():
    registry = {
        r: object()
        for r in [
            *propose.SCHEME_A_BASE_RULES,
            "FAI_THROUGHPUT",
            "PAGE_SEQUENCE",
            "ALL_CAVITIES_COVERED",
        ]
    }
    history = {
        ("M725-CNM000-002", "FAI_THROUGHPUT"): 2,
        ("M725-CNM000-002", "PAGE_SEQUENCE"): 5,
        ("M725-CNM000-002", "ALL_CAVITIES_COVERED"): 1,
        ("M725-CNM000-002", "UNKNOWN_RULE"): 1,
    }
    selected = propose.select_rules_for_case("scheme-a", None, "M725-CNM000-002", history, registry)
    assert "DOCUMENT_QUALITY" in selected
    assert "FULL_DIMENSION_REPORT" in selected
    assert "DRAWING_COLOR_DESCRIPTION" in selected
    assert "FAI_THROUGHPUT" in selected
    assert "PAGE_SEQUENCE" not in selected
    assert "ALL_CAVITIES_COVERED" not in selected
    assert "UNKNOWN_RULE" not in selected


def _fake_obs(rule_id: str, status: str = "PASS") -> dict:
    return {
        "rule_id": rule_id,
        "exit": "JUDGED",
        "reason": None,
        "message": f"{rule_id} msg",
        "result": {"status": status, "reason_code": None, "message": f"{rule_id} msg"},
        "evidence": {"data": {"cover_page": 1, "target_pages": [6], "page_no": 3}},
    }


def test_main_batches_by_case_skips_goldens_and_hides_blind_prefill(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(propose, "ROOT", tmp_path)
    run_dir = tmp_path / "records" / "r1"
    run_dir.mkdir(parents=True)
    (tmp_path / "mining").mkdir()
    (tmp_path / "mining" / "merged.jsonl").write_text(
        json.dumps({"document": "M725-CNM000-002", "rule_id": "ROHS_VALIDITY"}) + "\n",
        encoding="utf-8",
    )
    (tmp_path / "goldens").mkdir()
    (tmp_path / "goldens" / "case-aaa.json").write_text(
        json.dumps({"case_id": "case-aaa", "rules": {"FILE_PART_NUMBER": {}}}),
        encoding="utf-8",
    )
    for cid, label, fn in (
        ("case-aaa", "c1", "M725-CNM000-002.pdf"),
        ("case-bbb", "c2", "N999-TEST01-000.pdf"),
    ):
        rec = {
            "case": {
                "case_id": cid,
                "label": label,
                "pdf_filename": fn,
                "pdf_path": fn,
                "pages": 6,
                "template_id": "FM-821",
                "accepted_at": "2026-07-13",
                "cover_category": "结构类",
                "hints": {},
                "revision_role": "standalone",
            },
            "tracks": [
                {
                    "track": "production",
                    "observations": [
                        _fake_obs("FILE_PART_NUMBER"),
                        _fake_obs("COVER_TEMPLATE_IDENTITY"),
                        _fake_obs("ROHS_VALIDITY", "FAIL"),
                        _fake_obs("DOCUMENT_QUALITY", "FAIL"),
                    ],
                }
            ],
        }
        (run_dir / f"{cid}.json").write_text(json.dumps(rec), encoding="utf-8")
    (run_dir / "_run.json").write_text(
        json.dumps(
            {
                "run_id": "r1",
                "config": {"ruleset_version": "v", "letter_auto_sha": "abc"},
                "cases": ["c1", "c2"],
            }
        ),
        encoding="utf-8",
    )

    out1 = tmp_path / "b1"
    monkeypatch.setattr(
        "sys.argv",
        ["propose", "--run", "r1", "--profile", "scheme-a", "--skip-goldens", "--batch-size", "4", "--batch", "1", "--no-images", "--out-dir", str(out1)],
    )
    propose.main()
    items_data = json.loads((out1 / "items.json").read_text(encoding="utf-8"))
    prefill = json.loads((out1 / "prefill.json").read_text(encoding="utf-8"))

    # c1 跳过已有 golden FILE_PART_NUMBER 后剩 3 条，整组进第 1 批；c2 整组进第 2 批。
    assert items_data["meta"]["batch_total"] == 2
    assert {i["case_label"] for i in items_data["items"]} == {"c1"}
    ids = {i["item_id"] for i in items_data["items"]}
    assert "case-aaa__FILE_PART_NUMBER" not in ids
    assert ids == {
        "case-aaa__COVER_TEMPLATE_IDENTITY",
        "case-aaa__ROHS_VALIDITY",
        "case-aaa__DOCUMENT_QUALITY",
    }
    # ROHS_VALIDITY 命中历史故障、DOCUMENT_QUALITY 属盲标规则 -> 均不得进入 prefill.json
    assert list(prefill) == ["case-aaa__COVER_TEMPLATE_IDENTITY"]
