"""S6 Judge 离线回放和 Evidence 层注入（D7、D67）。"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

from harness.golden import load_goldens
from harness.p1_replay import evaluate, replay, restore
from harness.score import score

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "records" / "s3-slice-05"
CPK = "DRAWING_CRITICAL_MARKS"
ROHS = "ROHS_VALIDITY"
SEALS = "REQUIRED_SEALS"


def _observation(record, track_name, rule_id):
    track = next(track for track in record["tracks"] if track["track"] == track_name)
    return next(obs for obs in track["observations"] if obs["rule_id"] == rule_id)


@pytest.fixture(scope="module")
def replayed_cases():
    if not RUN.is_dir():
        pytest.skip(f"需要本地保存的 {RUN.relative_to(ROOT)}")
    records, judged, mismatches, skipped = replay(RUN)
    # 2026-12-20 CPK 口径改为 ≥ 1.33，且 DOCUMENT_QUALITY 落实印章豁免；
    # s3-slice-05 中仅此两条预期差异（m109-2 CPK、n706 蓝色受控章）。
    assert {
        k: ((v[0][0], v[0][1]), (v[1][0].value, v[1][1])) for k, v in mismatches.items()
    } == {
        ("gate_off", "m109-2", CPK): (
            ("FAIL", "CPK_VALUE_BELOW_THRESHOLD"),
            ("PASS", "DRAWING_CRITICAL_MARKS_VALID"),
        ),
        ("production", "n706", "DOCUMENT_QUALITY"): (
            ("FAIL", "DOCUMENT_QUALITY_DEFECT"),
            ("PASS", "DOCUMENT_QUALITY_ACCEPTABLE"),
        ),
    }
    assert (len(judged), skipped) == (90, 20)
    return records


@pytest.fixture(scope="module")
def goldens():
    return load_goldens(ROOT / "goldens")


def _score_replay(record, goldens, track, rule_id, facts):
    candidate = deepcopy(record)
    verdict = evaluate(candidate["case"], rule_id, facts)
    observation = _observation(candidate, track, rule_id)
    observation["evidence"]["data"] = facts.model_dump(mode="json")
    observation["result"] = verdict.model_dump(mode="json")
    (point,) = score([candidate], goldens, rules=[rule_id])[track]["rules"]
    assert (point["actual"], point["reason"]) == (verdict.status, verdict.reason_code)
    return point


def _assert_score(
    point, status, reason, *, correct, expected="PASS", false_alarm=False
):
    assert (point["actual"], point["reason"]) == (status, reason)
    assert point["expected"] == expected
    assert point["correct"] is correct
    assert point["false_alarm"] is false_alarm


def test_replay_saved_judges(replayed_cases):
    assert set(replayed_cases) == {"m109-1", "m109-2", "m715", "m715-1", "n706"}


@pytest.mark.parametrize(
    ("label", "dimension_id", "original_cpk"),
    [
        ("n706", "1", 5.8),
        ("m109-1", "1", 1.39),
        ("m715", "160.45", 1.41),
        ("m715-1", "1", 1.41),
    ],
)
def test_cpk_boundary_and_passing_control(
    replayed_cases, goldens, label, dimension_id, original_cpk
):
    track = "production"
    record = replayed_cases[label]
    facts = restore(_observation(record, track, CPK))
    _assert_score(
        _score_replay(record, goldens, track, CPK, facts),
        "PASS",
        "DRAWING_CRITICAL_MARKS_VALID",
        correct=True,
    )

    # 保留其余尺寸，刚高于阈值是同侧对照。
    dimension = next(
        fact for fact in facts.matched_dimensions if fact.dimension_id == dimension_id
    )
    assert dimension.values == [original_cpk]
    for value, status, reason in (
        (1.34, "PASS", "DRAWING_CRITICAL_MARKS_VALID"),
        (1.33, "PASS", "DRAWING_CRITICAL_MARKS_VALID"),
        (1.32, "FAIL", "CPK_VALUE_BELOW_THRESHOLD"),
    ):
        dimension.values = [value]
        dimension.min_value = value
        _assert_score(
            _score_replay(record, goldens, track, CPK, facts),
            status,
            reason,
            correct=status == "PASS",
            false_alarm=status == "FAIL",
        )


def test_cpk_gate_off_flip_and_failing_control(replayed_cases, goldens):
    # M109(2) 的生产轨被 gate 拦下。诊断轨尺寸 3 的 Cpk=1.33，按 2026-12-20 新口径 ≥ 1.33 达标。
    record = replayed_cases["m109-2"]
    track = "gate_off"
    facts = restore(_observation(record, track, CPK))
    _assert_score(
        _score_replay(record, goldens, track, CPK, facts),
        "PASS",
        "DRAWING_CRITICAL_MARKS_VALID",
        correct=True,
        expected="PASS",
    )
    dimension = next(
        fact for fact in facts.matched_dimensions if fact.dimension_id == "3"
    )
    assert dimension.values == [1.33]
    for value, status, reason in (
        (1.32, "FAIL", "CPK_VALUE_BELOW_THRESHOLD"),
        (1.34, "PASS", "DRAWING_CRITICAL_MARKS_VALID"),
    ):
        dimension.values = [value]
        dimension.min_value = value
        point = _score_replay(record, goldens, track, CPK, facts)
        _assert_score(
            point,
            status,
            reason,
            correct=status == "PASS",
            expected="PASS",
            false_alarm=status == "FAIL",
        )
        assert point["miss"] is False


def test_rohs_cutoff_and_valid_control(replayed_cases, goldens):
    record = replayed_cases["m109-1"]
    assert record["case"]["accepted_at"] == "2026-10-24"
    facts = restore(_observation(record, "production", ROHS))
    _assert_score(
        _score_replay(record, goldens, "production", ROHS, facts),
        "PASS",
        "DATES_VALID",
        correct=True,
    )

    # 送检日固定为 2026-10-24。只移材料行的测定日期，有效截止日随之移动。
    (row,) = facts.rows
    assert row.test_date == "2026/10/24"
    for measured, status, reason in (
        ("2025/10/25", "PASS", "DATES_VALID"),
        ("2025/10/24", "FAIL", "DATE_EXPIRED"),
        ("2025/10/23", "FAIL", "DATE_EXPIRED"),
    ):
        row.test_date = measured
        point = _score_replay(record, goldens, "production", ROHS, facts)
        _assert_score(
            point,
            status,
            reason,
            correct=status == "PASS",
            false_alarm=status == "FAIL",
        )


def test_missing_seal_flip_and_already_missing_control(replayed_cases, goldens):
    record = replayed_cases["m715-1"]
    facts = restore(_observation(record, "production", SEALS))
    _assert_score(
        _score_replay(record, goldens, "production", SEALS, facts),
        "PASS",
        "REQUIRED_SEALS_PRESENT",
        correct=True,
    )

    # 保留目标页及其观察范围，只清空该页的印章。已有一页缺章时再删一页，结论不变。
    for page_no in (17, 6):
        page = next(fact for fact in facts.pages if fact.page_no == page_no)
        assert page.scope == "page" and page.seals
        page.seals = []
        point = _score_replay(record, goldens, "production", SEALS, facts)
        _assert_score(point, "FAIL", "SEAL_MISSING", correct=False, false_alarm=True)
