"""P1 第 3 片，只使用合成字段和已保存的离线记录。"""

from copy import deepcopy

import pytest
from letter_auto.v2.evidence import DocumentQualityEvidence

from harness import p1_evidence as p1


def test_rows_match_by_page_and_row_and_keep_raw_samples():
    row = {
        "row": 1,
        "page_no": 9,
        "spec_text": " １２ ± ０.１ ",
        "samples": [{"raw": str(i), "readability": "value"} for i in range(5)],
    }
    original = {"report_rows": [dict(deepcopy(row), page_no=10), row], "issues": [{"kind": "unresolved"}]}
    snapshot = deepcopy(original)
    target = {"row": 1, "page_no": 9, "spec_text": "12±0.1", "samples": [{"readability": "value"} for _ in range(5)]}
    target["samples"][2]["readability"] = "blank"
    data, fields, _, _ = p1.compare(p1.DIMENSIONS, original, {"report_rows": [target]})
    assert fields == [True, True, True, False, True, True]
    assert data["report_rows"][0] == snapshot["report_rows"][0]
    assert data["report_rows"][1]["samples"][2] == {"raw": "2", "readability": "blank"}
    assert data["issues"] == snapshot["issues"] and original == snapshot
    target["spec_text"] = "12±0.2"
    assert p1.compare(p1.DIMENSIONS, original, {"report_rows": [target]})[1][0] is False


def test_missing_row_is_not_a_hit_or_an_unmarked_field():
    target = {"page_no": 2, "row": 3, "spec_text": "A", "samples": [{"readability": "blank"}] * 5}
    gold = {"report_found": True, "report_rows": [target]}
    original = {"report_found": True, "report_page": 2, "report_rows": []}
    data, fields, _, _ = p1.compare(p1.DIMENSIONS, original, gold)
    assert fields == [True] + [None] * 6 and p1.fraction(fields) == "1/7"
    assert data["report_rows"] == [target]
    assert p1.compare(p1.DIMENSIONS, original, {})[1] == []


def test_seals_ignore_order_keep_duplicates_and_report_readability_separately():
    seals = [
        {"ink_class": ink, "readable": True, "chroma_ratio": i / 10}
        for i, ink in enumerate(("colored", "achromatic", "colored"), 1)
    ]
    page = {"page_no": 1, "scope": "page", "seals": seals}
    target = [{"ink_class": s["ink_class"], "readable": True} for s in seals[1:] + seals[:1]]
    gold = {"pages": [{"page_no": 1, "scope": "page", "seals": target}]}
    target[0]["readable"] = False
    data, fields, readable, _ = p1.compare(p1.SEALS, {"pages": [page]}, gold)
    assert fields == [True] * 3 and p1.fraction(readable) == "2/3"
    assert data["pages"][0]["seals"][0] == {**target[0], "chroma_ratio": 0.2}
    assert seals[1]["readable"] is True
    target[-1]["ink_class"] = "achromatic"
    assert p1.compare(p1.SEALS, {"pages": [page]}, gold)[1] == [True, True, False]


def test_quality_scope_and_impact():
    system = {
        "target_pages": [7, 8, 9, 10],
        "pages": [
            {"page_no": i, "obstruction_state": "none", "issues": [], "critical_mark_count": 1} for i in (9, 8, 7, 10)
        ],
    }
    gold = {
        "target_pages": [7, 8],
        "pages": [{"page_no": i, "obstruction_state": "obstructed", "issues": []} for i in (7, 8)],
    }
    data, fields, _, extra = p1.compare(p1.QUALITY, system, gold)
    assert fields == [True] * 5 and extra == 2
    assert data["target_pages"] == [7, 8] and [p["page_no"] for p in data["pages"]] == [8, 7]
    assert all(p["obstruction_state"] == "none" and p["critical_mark_count"] == 1 for p in data["pages"])
    assert system["pages"][2]["obstruction_state"] == "none"
    system["pages"][2].update(obstruction_state="obstructed", issues=[{"kind": "obstructed", "impact": "none"}])
    assert all(p1.compare(p1.QUALITY, system, gold)[1])
    system["pages"][2]["issues"][0]["impact"] = "affects_content"
    assert p1.compare(p1.QUALITY, system, gold)[1].count(False) == 2


@pytest.mark.parametrize(
    ("has_issue", "original", "cause"), [(False, "PASS", "原判一致"), (True, "FAIL", "取证层")]
)
def test_harmless_obstruction_maps_to_none_in_comparison_and_replay(has_issue, original, cause):
    case = {"template_id": "FM-821", "accepted_at": "2026-10-24"}
    page = {
        "page_no": 7, "subject_state": "clear", "dimension_state": "clear", "symbol_state": "clear",
        "table_state": "clear", "text_description_state": "clear", "extent_state": "complete",
        "obstruction_state": "obstructed", "issues": [],
    }
    gold = {"target_pages": [7], "pages": [page]}
    snapshot = deepcopy(gold)
    system = deepcopy(gold)
    if has_issue:
        system["pages"][0]["issues"] = [{"kind": "obstructed", "impact": "affects_content"}]
    else:
        system["pages"][0]["obstruction_state"] = "none"

    before = p1.evaluate(case, p1.QUALITY, DocumentQualityEvidence.model_validate(system))
    data, fields, _, _ = p1.compare(p1.QUALITY, system, gold)
    facts = DocumentQualityEvidence.model_validate(data)
    after = p1.evaluate(case, p1.QUALITY, facts)
    assert before.status == original and after.status == "PASS"
    assert fields.count(True) == (7 if has_issue else 9)
    assert facts.pages[0].obstruction_state == "none" and facts.pages[0].issues == []
    complete = p1.sufficient(p1.QUALITY, gold, facts)
    assert p1.attribution(before.status, "PASS", after.status, data != system, complete) == cause
    assert gold == snapshot


def test_obstruction_affecting_use_is_preserved():
    page = {"page_no": 7, "obstruction_state": "obstructed", "issues": [{"kind": "obstructed", "description": "合成"}]}
    data, _, _, _ = p1.compare(p1.QUALITY, {"pages": []}, {"pages": [page]})
    assert data["pages"] == [page]


def test_attribution_requires_sufficient_fields_to_blame_judge():
    assert p1.attribution("FAIL", "PASS", "PASS", True, True) == "取证层"
    assert p1.attribution("FAIL", "PASS", "FAIL", True, True) == "Judge 层"
    assert p1.attribution("INCONCLUSIVE", "FAIL", "INCONCLUSIVE", False, False) == p1.INCOMPLETE
    assert p1.attribution("PASS", "PASS", "FAIL", True, True) == "替换后偏离"


local_runs = pytest.mark.skipif(
    not all((p1.ROOT / "records" / name / "_run.json").is_file() for name in p1.RUNS),
    reason="需要本地 s3-slice-05 和 s3-slice-06 记录",
)


@local_runs
def test_second_run_mismatch_blocks_all_replacements(monkeypatch):
    def replay(path):
        observations = {
            (t, str(i), r): {} for t, n in [("production", 4), ("gate_off", 1)] for r in p1.TOP3 for i in range(n)
        }
        mismatch = {"reason_code": "different"} if path.name.endswith("06") else {}
        return {}, observations, mismatch, 0

    monkeypatch.setattr(p1, "replay", replay)
    monkeypatch.setattr(p1, "report", lambda *args: pytest.fail("提前执行了替换"))
    with pytest.raises(SystemExit, match="06 原判或原因码不符"):
        p1.main()


@local_runs
def test_real_runs(capsys):
    p1.main()
    output = capsys.readouterr().out
    assert output.count("原判与原因码一致 12/12") == output.count("原判与原因码一致 3/3") == 2
    assert output.count(" 命中 ") == 30
    assert output.count("readable(不计分)") == 10
    assert output.count(p1.INCOMPLETE) == 4
    assert output.count("Judge 层") == 0 and output.count("取证层") == 4
    assert "替换后偏离" not in output
    assert "s3-slice-05 production m109-1 DOCUMENT_QUALITY 命中 8/9 缺失 0" in output
    assert "s3-slice-06 production n706 DOCUMENT_QUALITY 命中 13/17 缺失 0 范围外页 2" in output
    assert output.count("替换 INCONCLUSIVE/FULL_DIMENSION_UNRESOLVED 残缺/不能定责") == 4
