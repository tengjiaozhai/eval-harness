"""export_goldens 与 golden schema：有效输入能导出，无效输入显式失败且不写文件。"""

from __future__ import annotations

import copy
import json

import pytest
from pydantic import ValidationError

from harness.export_goldens import ExportError, build_goldens, main, write_goldens
from harness.golden import RuleGolden, load_goldens

CASE = "case-aaaaaaaaaaaa"


def _manifest(confirmed: bool = True) -> list[dict]:
    return [
        {
            "case_id": CASE,
            "label": "x",
            "file_sha256": "0" * 64,
            "content_family_id": "fam-x",
            "pdf_filename": "X.pdf",
            "filename_synthetic": False,
            "template_id": "FM-821",
            "accepted_at": "2026-10-24",
            "accepted_at_source": "cover_date",
            "set": "regression",
            "confirmed": {"template_id": confirmed, "accepted_at": confirmed, "content_family": confirmed},
        }
    ]


def _golden(**over) -> dict:
    base = {
        "annotation_status": "confirmed",
        "mode": "prefill",
        "spec_basis": "v",
        "applicable": True,
        "verdict": "PASS",
        "acceptable": None,
        "readability": "readable",
        "evidence_conflict": False,
        "abstain_reason": None,
        "defects": [],
        "evidence": None,
        "sources": [],
        "notes": "",
        "confirmed_at": "2026-12-11T00:00:00Z",
    }
    base.update(over)
    return base


def _export(*rules: tuple[str, dict]) -> tuple[dict, list[dict]]:
    annotations, items = [], []
    for rule_id, golden in rules:
        item_id = f"{CASE}__{rule_id}"
        mode = golden["mode"]
        annotations.append({"item_id": item_id, "rule_id": rule_id, "mode": mode, "status": "confirmed", "golden": golden})
        items.append({"item_id": item_id, "mode": mode})
    return {"annotations": annotations}, items


def test_valid_export_builds_case_golden():
    export, items = _export(("A", _golden()), ("B", _golden(verdict="FAIL", defects=[{"object": "第1页", "reason_code": None, "detail": ""}])))
    goldens = build_goldens(export, _manifest(), items)
    g = goldens[CASE]
    assert g.template_id == "FM-821" and g.accepted_at == "2026-10-24"
    assert list(g.rules) == ["A", "B"] and g.rules["B"].defects[0].object == "第1页"


def test_hold_marks_needs_review_and_keeps_user_values():
    export, items = _export(("A", _golden(verdict="FAIL", defects=[{"object": "测定日期", "reason_code": None, "detail": ""}])))
    g = build_goldens(export, _manifest(), items, {f"{CASE}__A": "按送检日期应为 PASS"})[CASE].rules["A"]
    assert g.annotation_status == "needs_review" and g.verdict == "FAIL" and g.review_reason


def test_missing_item_extra_item_and_unconfirmed_manifest_are_all_reported():
    export, items = _export(("A", _golden()))
    items.append({"item_id": f"{CASE}__B", "mode": "prefill"})
    export["annotations"].append({"item_id": f"{CASE}__Z", "rule_id": "Z", "mode": "blind", "status": "confirmed", "golden": _golden()})
    with pytest.raises(ExportError) as exc:
        build_goldens(export, _manifest(confirmed=False), items)
    text = str(exc.value)
    assert "__B: 应标注但导出中没有" in text and "__Z: 导出中有" in text and "尚未确认" in text


def test_draft_status_rejected():
    export, items = _export(("A", _golden()))
    export["annotations"][0]["status"] = "draft"
    with pytest.raises(ExportError, match="不是 confirmed"):
        build_goldens(export, _manifest(), items)


def test_hold_for_unknown_item_rejected():
    export, items = _export(("A", _golden()))
    with pytest.raises(ExportError, match="不在 items.json"):
        build_goldens(export, _manifest(), items, {f"{CASE}__NOPE": "x"})


@pytest.mark.parametrize(
    "over, message",
    [
        ({"verdict": "FAIL"}, "至少要有一条缺陷"),
        ({"defects": [{"object": "x", "reason_code": None, "detail": ""}]}, "只有 FAIL 才有缺陷"),
        ({"verdict": "INCONCLUSIVE"}, "证据冲突"),
        ({"verdict": "INCONCLUSIVE", "evidence_conflict": True}, "同时出现"),
        ({"readability": None}, "必须有结论和可读性"),
        ({"applicable": False}, "不适用的规则"),
        ({"confirmed_at": None}, "confirmed_at"),
        ({"acceptable": {"values": ["PASS", "FAIL"], "preferred": "PASS"}}, "partial"),
        ({"verdict": "FAIL", "defects": [{"object": " ", "reason_code": None, "detail": ""}]}, "缺陷对象"),
    ],
)
def test_invalid_rule_golden_rejected(over, message):
    with pytest.raises(ValidationError, match=message):
        RuleGolden.model_validate(_golden(**over))


def test_valid_edge_cases():
    RuleGolden.model_validate(_golden(applicable=False, verdict=None, readability=None))
    RuleGolden.model_validate(_golden(verdict="INCONCLUSIVE", readability="unreadable"))
    RuleGolden.model_validate(_golden(verdict="INCONCLUSIVE", evidence_conflict=True, abstain_reason="两页日期相互矛盾"))
    RuleGolden.model_validate(
        _golden(readability="partial", acceptable={"values": ["PASS", "INCONCLUSIVE"], "preferred": "PASS"})
    )


def test_write_refuses_to_overwrite_and_round_trips(tmp_path):
    export, items = _export(("A", _golden()))
    goldens = build_goldens(export, _manifest(), items)
    write_goldens(goldens, tmp_path)
    assert load_goldens(tmp_path) == goldens
    before = (tmp_path / f"{CASE}.json").read_bytes()
    with pytest.raises(ExportError, match="已存在"):
        write_goldens(goldens, tmp_path)
    write_goldens(goldens, tmp_path, force=True)
    assert (tmp_path / f"{CASE}.json").read_bytes() == before  # 写出字节级稳定


def test_cli_writes_nothing_when_any_item_invalid(tmp_path, capsys):
    export, items = _export(("A", _golden()), ("B", _golden(verdict="FAIL")))
    paths = {
        "export": tmp_path / "export.json",
        "manifest": tmp_path / "manifest.jsonl",
        "items": tmp_path / "items.json",
    }
    paths["export"].write_text(json.dumps(export))
    paths["manifest"].write_text(json.dumps(_manifest()[0]) + "\n")
    paths["items"].write_text(json.dumps({"items": items}))
    out = tmp_path / "goldens"
    code = main([str(paths["export"]), "--manifest", str(paths["manifest"]), "--items", str(paths["items"]), "--out", str(out)])
    assert code == 1 and not out.exists()
    assert "至少要有一条缺陷" in capsys.readouterr().err


def test_build_does_not_mutate_input():
    export, items = _export(("A", _golden()))
    snapshot = copy.deepcopy(export)
    build_goldens(export, _manifest(), items)
    assert export == snapshot
