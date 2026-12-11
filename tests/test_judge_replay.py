"""S6 Judge 离线回放和 Evidence 层注入（D7、D67）。"""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest
from letter_auto.v2 import evidence
from letter_auto.v2 import rules as _rules  # noqa: F401 — 注册生产 Judge
from letter_auto.v2.rule import TemplateParams, get_rule
from letter_auto.v2.template_loader import load_template

from harness.golden import load_goldens
from harness.score import score

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "records" / "s3-slice-03"
CPK = "DRAWING_CRITICAL_MARKS"
ROHS = "ROHS_VALIDITY"
SEALS = "REQUIRED_SEALS"


def _restore(observation):
    saved = observation["evidence"]
    model = getattr(evidence, saved["type"])
    assert issubclass(model, evidence.Evidence)
    return model.model_validate(saved["data"])


def _evaluate(case, rule_id, facts):
    template = load_template(case["template_id"])
    params = TemplateParams(
        template_id=case["template_id"],
        form_id=template.form_id,
        form_version=template.form_version,
        accepted_at=date.fromisoformat(case["accepted_at"]),
    )
    return get_rule(rule_id).evaluate(facts, params)


def _observation(record, track_name, rule_id):
    track = next(track for track in record["tracks"] if track["track"] == track_name)
    return next(obs for obs in track["observations"] if obs["rule_id"] == rule_id)


@pytest.fixture(scope="module")
def replayed_cases():
    if not RUN.is_dir():
        pytest.skip("需要本地保存的 records/s3-slice-03")
    meta = json.loads((RUN / "_run.json").read_text(encoding="utf-8"))
    records = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(RUN.glob("case-*.json"))
    ]
    assert sorted(record["case"]["label"] for record in records) == sorted(
        meta["cases"]
    )

    judged = skipped = 0
    for record in records:
        case = record["case"]
        for track in record["tracks"]:
            assert track["error"] is None
            for observation in track["observations"]:
                if observation["exit"] == "SKIPPED":
                    assert observation["evidence"] is None
                    skipped += 1
                    continue
                assert observation["exit"] == "JUDGED"
                rule_id = observation["rule_id"]
                verdict = _evaluate(case, rule_id, _restore(observation))
                saved = observation["result"]
                assert (verdict.status, verdict.reason_code) == (
                    saved["status"],
                    saved["reason_code"],
                ), (case["label"], track["track"], rule_id)
                judged += 1
    assert (judged, skipped) == (90, 20)
    return {record["case"]["label"]: record for record in records}


@pytest.fixture(scope="module")
def goldens():
    return load_goldens(ROOT / "goldens")


def _score_replay(record, goldens, track, rule_id, facts):
    candidate = deepcopy(record)
    verdict = _evaluate(candidate["case"], rule_id, facts)
    observation = _observation(candidate, track, rule_id)
    observation["evidence"]["data"] = facts.model_dump(mode="json")
    observation["result"] = verdict.model_dump(mode="json")
    (point,) = score([candidate], goldens, rules=[rule_id])[track]["rules"]
    assert (point["actual"], point["reason"]) == (verdict.status, verdict.reason_code)
    return point


def _assert_score(point, status, reason, *, correct, false_alarm=False):
    assert (point["actual"], point["reason"]) == (status, reason)
    assert point["expected"] == "PASS"
    assert point["correct"] is correct
    assert point["false_alarm"] is false_alarm


def test_replay_saved_judges(replayed_cases):
    assert set(replayed_cases) == {"m109-1", "m109-2", "m715", "m715-1", "n706"}


def test_cpk_boundary_and_unverified_controls(replayed_cases, goldens):
    track = "production"
    record = replayed_cases["n706"]
    facts = _restore(_observation(record, track, CPK))
    _assert_score(
        _score_replay(record, goldens, track, CPK, facts),
        "PASS",
        "DRAWING_CRITICAL_MARKS_VALID",
        correct=True,
    )

    # N706 第 15 页尺寸 1 的数值跨过 1.33。刚高于阈值是同侧对照。
    dimension = next(
        fact for fact in facts.matched_dimensions if fact.dimension_id == "1"
    )
    assert dimension.values == [5.8]
    for value, status, reason in (
        (1.34, "PASS", "DRAWING_CRITICAL_MARKS_VALID"),
        (1.33, "FAIL", "CPK_VALUE_BELOW_THRESHOLD"),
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

    # M109(2) 的生产轨被 gate 拦下。诊断轨已有数值，能从 FAIL 翻回 PASS。
    record = replayed_cases["m109-2"]
    track = "gate_off"
    facts = _restore(_observation(record, track, CPK))
    _assert_score(
        _score_replay(record, goldens, track, CPK, facts),
        "FAIL",
        "CPK_VALUE_BELOW_THRESHOLD",
        correct=False,
        false_alarm=True,
    )
    dimension = next(
        fact for fact in facts.matched_dimensions if fact.dimension_id == "3"
    )
    assert dimension.values == [1.33]
    dimension.values = [1.34]
    dimension.min_value = 1.34
    _assert_score(
        _score_replay(record, goldens, track, CPK, facts),
        "PASS",
        "DRAWING_CRITICAL_MARKS_VALID",
        correct=True,
    )

    for label in ("m109-1", "m715", "m715-1"):
        record = replayed_cases[label]
        facts = _restore(_observation(record, "production", CPK))
        assert (
            not facts.marks_found
            and not facts.cpk_report_found
            and not facts.matched_dimensions
        )
        point = _score_replay(record, goldens, "production", CPK, facts)
        _assert_score(point, "INCONCLUSIVE", "DRAWING_MARKS_UNVERIFIED", correct=False)
        assert point["abstained"] and not point["reasonable_abstention"]


def test_rohs_cutoff_and_valid_control(replayed_cases, goldens):
    record = replayed_cases["m109-1"]
    assert record["case"]["accepted_at"] == "2026-10-24"
    facts = _restore(_observation(record, "production", ROHS))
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
    facts = _restore(_observation(record, "production", SEALS))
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
