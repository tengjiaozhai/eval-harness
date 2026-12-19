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


def test_unrelated_unconfirmed_manifest_row_does_not_block_export():
    export, items = _export(("A", _golden()))
    manifest = _manifest(confirmed=True)
    manifest.append(
        dict(manifest[0], case_id="case-bbbbbbbbbbbb", label="unrelated", confirmed={"template_id": False, "accepted_at": False, "content_family": False})
    )
    goldens = build_goldens(export, manifest, items)
    assert list(goldens) == [CASE]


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


@pytest.fixture
def p1(tmp_path, monkeypatch):
    from harness import p1_annotation

    manifest = [
        dict(_manifest()[0], label=label, case_id=f"case-test{n}", pages=36,
             hints={"note": "不应泄露"}, history_count=99, evidence_pages=[35])
        for n, label in enumerate(p1_annotation.PAGES)
    ]
    path = tmp_path / "manifest.jsonl"
    path.write_text("\n".join(map(json.dumps, manifest)))
    monkeypatch.setattr(p1_annotation, "ROOT", tmp_path)
    # 出题只允许读取清单。访问历史标注、运行记录或旧预填数据时立即失败。
    with monkeypatch.context() as guard:
        read = type(path).read_text

        def read_manifest(self, *args, **kwargs):
            assert self == path
            return read(self, *args, **kwargs)

        guard.setattr(type(path), "read_text", read_manifest)
        assert p1_annotation.main([]) == 0
    return json.loads((tmp_path / "annotation/p1/items.json").read_text())


def test_p1_blind_questions_and_document_sampling(p1, tmp_path):
    assert json.loads((tmp_path / "annotation/p1/prefill.json").read_text()) == {}
    assert p1["meta"] == {"batch": "p1"}
    assert all(set(c) == {"case_id", "pdf_filename", "label", "pages"} for c in p1["cases"])
    assert "不应泄露" not in json.dumps(p1, ensure_ascii=False)
    assert len(p1["items"]) == len({item["item_id"] for item in p1["items"]}) == 25
    assert sum(item["kind"] == "evidence" for item in p1["items"]) == 15
    assert sum(item["kind"] == "rule" for item in p1["items"]) == 10
    for item in p1["items"]:
        assert item["mode"] == "blind"
        assert item.keys() <= {"item_id", "case_label", "kind", "rule_id", "mode",
                               "pages", "rows", "page_count", "note"}
        if item["case_label"] == "n706" and item["rule_id"] == "DOCUMENT_QUALITY":
            assert item["pages"] == [7, 8] and "7–10" in item["note"]
    rows = [[(r["page_no"], r["row"]) for r in i["rows"]] for i in p1["items"] if "rows" in i]
    assert rows == [[(9, 1), (10, 9), (11, 17)]] * 2 + [[(8, 1), (8, 16), (8, 32)]] * 2 + [
        [(14, 1), (14, 8), (14, 16)]
    ]


def test_p1_export_only_adds_missing_annotations(p1, tmp_path, capsys):
    from harness import p1_annotation as tool

    original = tmp_path / "goldens"
    annotations = []
    for item in p1["items"]:
        entry = {k: item[k] for k in ("item_id", "rule_id", "kind", "mode")}
        entry.update(status="confirmed", confirmed_at=_golden()["confirmed_at"])
        annotations.append(entry)
        if item["kind"] == "rule":
            entry["golden"] = _golden(mode="blind")
        elif item["rule_id"] == tool.SEALS:
            case_id = item["item_id"].split("__")[0]
            row = dict(_manifest()[0], case_id=case_id)
            export, items = _export((tool.SEALS, _golden(mode="blind", notes="保留复核")),
                                    *((f"OLD{i}", _golden()) for i in range(5)))
            for obj in items + export["annotations"]:
                obj["item_id"] = obj["item_id"].replace(CASE, case_id)
            write_goldens(build_goldens(export, [row], items), original)
            entry["evidence"] = {"pages": [{"page_no": p, "seals": []} for p in item["pages"]]}
        elif item["rule_id"] == tool.QUALITY:
            entry["evidence"] = {"pages": [{
                "page_no": p, "subject_state": "clear", "dimension_state": "clear", "symbol_state": "clear",
                "table_state": "clear", "text_description_state": "clear", "extent_state": "complete",
                "obstruction_state": "none", "issues": []} for p in item["pages"]]}
        else:
            entry["evidence"] = {"report_found": True, "report_page": item["pages"][0],
                                     "report_rows": [dict(r, spec_text="合成", spec_readability="value",
                                                       samples=[{"readability": "value"}] * 5) for r in item["rows"]]}

    before = load_goldens(original)
    path = tmp_path / "export.json"
    out = tmp_path / "annotation/p1/goldens"
    payload = {"meta": p1["meta"], "annotations": annotations}

    def run():
        path.write_text(json.dumps(payload))
        return tool.main([str(path)])

    annotations[-1]["evidence"]["report_rows"][1]["row"] += 1
    assert run() == 1 and not out.exists()
    assert "抽样行" in capsys.readouterr().err
    annotations[-1]["evidence"]["report_rows"][1]["row"] -= 1
    annotations[0]["evidence"]["pages"][0]["seals"] = [{"ink_class": "colored", "readable": 1}]
    assert run() == 1 and not out.exists()
    annotations[0]["evidence"]["pages"][0]["seals"] = []
    annotations[0]["golden"] = _golden()
    assert run() == 1 and not out.exists()
    del annotations[0]["golden"]
    annotations[1]["status"] = "draft"
    assert run() == 1 and not out.exists()
    annotations[1]["status"] = "confirmed"
    prev = annotations.pop()
    assert run() == 1 and not out.exists()
    annotations.append(prev)
    conflict = copy.deepcopy(before)
    manifest = list(map(json.loads, (tmp_path / "manifest.jsonl").read_text().splitlines()))
    rules = conflict[manifest[0]["case_id"]].rules
    rules[tool.SEALS].evidence = {"existing": True}
    with pytest.raises(ExportError, match="覆盖"):
        tool.build_p1(payload, manifest, p1["items"], conflict)
    rules[tool.SEALS].evidence = None
    rules[tool.QUALITY] = rules[tool.SEALS]
    with pytest.raises(ExportError, match="覆盖已有规则"):
        tool.build_p1(payload, manifest, p1["items"], conflict)
    with pytest.raises(SystemExit):
        tool.main([str(path), "--force", "--out", str(original)])
    assert run() == 0
    merged = load_goldens(out)
    assert len(merged) == 5
    for cid, old in before.items():
        new = merged[cid]
        assert new.rules.keys() - old.rules.keys() == {tool.DIMENSIONS, tool.QUALITY}
        assert all(new.rules[r].evidence for r in (tool.SEALS, tool.DIMENSIONS, tool.QUALITY))
        assert all(p["scope"] == "page" for p in new.rules[tool.SEALS].evidence["pages"])
        assert new.rules[tool.QUALITY].evidence["target_pages"] == (
            [7, 8] if cid == "case-test4" else [6]
        )
        new.rules[tool.SEALS].evidence = None
        assert all(new.rules[r] == old.rules[r] for r in old.rules)
    assert run() == 1
    assert load_goldens(original) == before
