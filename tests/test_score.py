"""S5 门禁与评测记录的计分约定。"""

from __future__ import annotations

import copy
import json

import pytest

from harness.golden import CaseGolden, RuleGolden
from harness.score import compare_scores, dump_score, main, score

GATE = "COVER_TEMPLATE_IDENTITY"
EARLY = "DOCUMENT_PART_NUMBER_CONSISTENCY"
TAIL = "REQUIRED_SEALS"
DIAGNOSTIC = "DRAWING_CRITICAL_MARKS"
CASE = {
    "case_id": "case-example",
    "file_sha256": "0" * 64,
    "content_family_id": "family",
    "pdf_filename": "example.pdf",
    "filename_synthetic": False,
    "template_id": "FM-821",
    "accepted_at": "2026-11-12",
    "accepted_at_source": "cover_date",
    "set": "regression",
}


def _gold(verdict="PASS", **fields):
    return RuleGolden.model_validate({
        "annotation_status": "confirmed",
        "confirmed_at": "2026-12-11",
        "mode": "blind",
        "spec_basis": "v1",
        "applicable": verdict is not None,
        "verdict": verdict,
        "readability": "readable" if verdict else None,
        "defects": [{"object": "x", "reason_code": "MISSING"}] if verdict == "FAIL" else [],
        **fields,
    })


def _goldens(**rules):
    golden = CaseGolden(**CASE, rules=rules)
    return {golden.case_id: golden}


def _obs(rule_id, status="PASS", *, exit="JUDGED", reason=None, **result_fields):
    return {
        "rule_id": rule_id,
        "exit": exit,
        "reason": reason,
        "result": {"rule_id": rule_id, "status": status, **result_fields} if status else None,
    }


def _track(track, observations, plan=None, error=None):
    return {
        "track": track,
        "expected_rule_ids": plan if plan is not None else [o["rule_id"] for o in observations],
        "observations": observations,
        "error": error,
    }


def _record(*observations, plan=None, error=None, gate_off=None):
    tracks = [_track("production", observations, plan, error)]
    if gate_off is not None:
        tracks.append(_track("gate_off", gate_off))
    return {"case": dict(CASE), "tracks": tracks}


def _summary(record, goldens):
    return score([record], goldens)["production"]["metrics"]


def test_all_inconclusive_cannot_pass_gate():
    goldens = _goldens(**{EARLY: _gold("FAIL"), TAIL: _gold(), DIAGNOSTIC: _gold()})
    baseline = score([_record(_obs(EARLY, "FAIL"), _obs(TAIL), _obs(DIAGNOSTIC))], goldens)
    candidate = score([_record(*(_obs(r, "INCONCLUSIVE") for r in goldens[CASE["case_id"]].rules))], goldens)

    gate = compare_scores(baseline, candidate)
    assert not gate["passed"]
    assert set(gate["regressions"]) == {
        "misses", "unreasonable_abstentions", "decision_coverage", f"diagnostic_abstention:{DIAGNOSTIC}",
    }
    assert compare_scores(baseline, baseline)["passed"]


def test_lower_false_alarms_do_not_offset_lost_decision_coverage():
    goldens = _goldens(**{EARLY: _gold(readability="partial"), TAIL: _gold(readability="partial")})
    baseline = score([_record(_obs(EARLY, "FAIL"), _obs(TAIL))], goldens)
    candidate = score([_record(_obs(EARLY, "INCONCLUSIVE"), _obs(TAIL, "INCONCLUSIVE"))], goldens)

    assert baseline["production"]["metrics"]["false_alarms"] == 1
    assert candidate["production"]["metrics"]["false_alarms"] == 0
    assert compare_scores(baseline, candidate)["regressions"] == ["decision_coverage"]


@pytest.mark.parametrize(
    "gold_gate,actual_gate,main_rules,misses,false_alarms,complete,root_count",
    [
        ("FAIL", "FAIL", {EARLY, GATE}, 0, 0, 2, 0),
        ("PASS", "FAIL", {EARLY, GATE, TAIL}, 1, 1, 2, 1),
        ("FAIL", "PASS", {EARLY, GATE}, 1, 0, 2, 0),
    ],
)
def test_gate_cases(gold_gate, actual_gate, main_rules, misses, false_alarms, complete, root_count):
    goldens = _goldens(**{EARLY: _gold(), GATE: _gold(gold_gate), TAIL: _gold("FAIL")})
    blocked = actual_gate == "FAIL"
    result = score([_record(
        _obs(EARLY),
        _obs(GATE, actual_gate),
        _obs(TAIL, None, exit="SKIPPED", reason="GATE_STOPPED") if blocked else _obs(TAIL, "FAIL"),
        gate_off=[_obs(EARLY), _obs(TAIL, "FAIL")] if blocked else None,
    )], goldens)
    production = result["production"]

    assert {r["rule_id"] for r in production["rules"]} == main_rules
    assert production["metrics"]["misses"] == misses
    assert production["metrics"]["false_alarms"] == false_alarms
    assert production["metrics"]["required_completion"]["count"] == complete
    assert len(production["root_events"]) == root_count
    if root_count:
        event = production["root_events"][0]
        assert event["kind"] == "GATE_FALSE_STOP"
        assert event["affected_rule_count"] == 1 and event["affected_rules"] == [TAIL]
        assert next(row for row in production["rules"] if row["rule_id"] == TAIL)["root_event"] == event["id"]
    assert len(result["gate_off"]["rules"]) == (2 if blocked else 0)
    assert production["metrics"]["document_failures"] == 0


@pytest.mark.parametrize("exit,reason", [("NOT_APPLICABLE", None), ("SKIPPED", "SECTION_TRIMMED")])
def test_applicable_rule_marked_inapplicable_is_wrong(exit, reason):
    goldens = _goldens(**{TAIL: _gold(), EARLY: _gold(None)})
    metrics = _summary(_record(
        _obs(TAIL, None, exit=exit, reason=reason),
        _obs(EARLY, None, exit="NOT_APPLICABLE"),
    ), goldens)

    assert metrics["accuracy"] == {"count": 1, "n": 2}
    assert metrics["applicability_accuracy"] == {"count": 1, "n": 2}
    assert metrics["required_completion"] == {"count": 0, "n": 1}
    assert metrics["decision_coverage"] == {"count": 0, "n": 1}


@pytest.mark.parametrize("failure", ["TIMEOUT", "RUNNER_ERROR", "OCR_PREPARATION_FAILED"])
def test_one_root_event_can_affect_multiple_rules(failure):
    goldens = _goldens(**{EARLY: _gold(), TAIL: _gold("FAIL")})
    if failure == "TIMEOUT":
        record = _record(_obs(EARLY), plan=[EARLY, TAIL], error={"type": failure})
    elif failure == "RUNNER_ERROR":
        record = {"case": dict(CASE), "tracks": [], "runner_error": "failure"}
    else:
        record = _record(*(_obs(r, "NOT_CHECKED", exit=failure) for r in (EARLY, TAIL)))
    production = score([record], goldens)["production"]
    metrics = production["metrics"]

    assert metrics["accuracy"] == {"count": 0, "n": 2}
    assert metrics["accuracy_completed_documents"] == {"count": 0, "n": 0}
    assert metrics["document_failures"] == 1 and metrics["misses"] == 1
    event, = production["root_events"]
    assert event["kind"] == failure and event["affected_rules"] == sorted([EARLY, TAIL])
    assert event["affected_rule_count"] == 2
    assert {r["root_event"] for r in production["rules"]} == {event["id"]}


def test_gate_checks_missed_observations_and_document_failures():
    goldens = _goldens(**{EARLY: _gold(), TAIL: _gold()})
    baseline = score([_record(_obs(EARLY), _obs(TAIL))], goldens)
    candidate = score([_record(plan=[EARLY, TAIL], error={"type": "TIMEOUT"})], goldens)
    assert set(compare_scores(baseline, candidate)["regressions"]) == {
        "document_failures", "decision_coverage", "required_completion",
    }


def test_abstention_reason_and_acceptable_verdict_are_independent():
    goldens = _goldens(**{
        EARLY: _gold(readability="partial", acceptable={"values": ["PASS", "INCONCLUSIVE"], "preferred": "PASS"}),
        TAIL: _gold("INCONCLUSIVE", evidence_conflict=True, abstain_reason="两页印章冲突"),
    })
    metrics = _summary(_record(_obs(EARLY, "INCONCLUSIVE"), _obs(TAIL, "INCONCLUSIVE")), goldens)

    assert metrics["accuracy"] == {"count": 2, "n": 2}
    assert metrics["reasonable_abstention"] == {"count": 2, "n": 2}
    assert metrics["required_completion"] == {"count": 2, "n": 2}
    assert metrics["decision_coverage"] == {"count": 0, "n": 2}


def test_acceptable_pass_does_not_count_as_positive_detection():
    goldens = _goldens(**{
        EARLY: _gold("FAIL", readability="partial", acceptable={"values": ["FAIL", "PASS"], "preferred": "FAIL"}),
    })
    metrics = _summary(_record(_obs(EARLY)), goldens)

    assert metrics["accuracy"] == {"count": 1, "n": 1}
    assert metrics["misses"] == 0
    assert metrics["recall"] == {"count": 0, "n": 1}
    assert metrics["precision"] == {"count": 0, "n": 0}


def test_defects_use_object_keys_and_reason_codes_are_separate():
    goldens = _goldens(**{EARLY: _gold("FAIL"), TAIL: _gold("FAIL")})
    metrics = _summary(_record(
        _obs(EARLY, "FAIL", defects=[{"object": "x", "reason_code": "DIFFERENT"}, {"object": "y"}]),
        _obs(TAIL, "FAIL"),
    ), goldens)

    assert metrics["accuracy"] == {"count": 2, "n": 2}
    assert metrics["defect_recall"] == {"count": 1, "n": 1}
    assert metrics["defect_precision"] == {"count": 1, "n": 2}
    assert metrics["defect_objects_unavailable"] == 1
    assert metrics["reason_code_agreement"] == {"count": 0, "n": 1}


def test_gate_off_cannot_change_gate_result():
    goldens = _goldens(**{GATE: _gold("FAIL"), TAIL: _gold()})
    baseline = _record(
        _obs(GATE, "FAIL"), _obs(TAIL, None, exit="SKIPPED", reason="GATE_STOPPED"),
        gate_off=[_obs(TAIL)],
    )
    candidate = copy.deepcopy(baseline)
    candidate["tracks"][1]["observations"] = [_obs(TAIL, "INCONCLUSIVE")]

    assert compare_scores(score([baseline], goldens), score([candidate], goldens))["passed"]


def test_date_mismatch_is_excluded_and_gate_refuses_different_scope():
    goldens = _goldens(**{TAIL: _gold()})
    baseline = _record(_obs(TAIL))
    candidate = copy.deepcopy(baseline)
    candidate["case"]["accepted_at"] = "2026-11-13"
    report = score([candidate], goldens)

    assert report["production"]["rules"] == []
    assert report["excluded"] == [{"case_id": CASE["case_id"], "reason": "accepted_at_mismatch"}]
    with pytest.raises(ValueError, match="计分范围"):
        compare_scores(score([baseline], goldens), report)


def test_subsets_and_unconfirmed_points_are_not_scored():
    goldens = _goldens(**{
        EARLY: _gold(),
        TAIL: _gold(annotation_status="needs_review", review_reason="业务口径待定"),
        DIAGNOSTIC: _gold(),
    })
    result = score([_record(_obs(EARLY), _obs(TAIL), plan=[EARLY, TAIL])], goldens)

    assert [r["rule_id"] for r in result["production"]["rules"]] == [EARLY]
    assert result["needs_review"] == [{"case_id": CASE["case_id"], "rule_id": TAIL}]


def test_reordering_records_and_observations_does_not_change_score_bytes():
    repeated = _record(_obs(EARLY), _obs(TAIL))
    other = copy.deepcopy(repeated)
    other["case"]["case_id"] = "case-unlabeled"
    goldens = _goldens(**{EARLY: _gold(), TAIL: _gold("FAIL")})
    before = dump_score(score([repeated, other], goldens))
    repeated["tracks"][0]["observations"] = list(reversed(repeated["tracks"][0]["observations"]))

    assert dump_score(score([other, repeated], goldens)) == before


def test_cli_reads_runner_layout_and_sets_exit_code(tmp_path, capsys):
    gold_dir = tmp_path / "goldens"
    gold_dir.mkdir()
    golden = _goldens(**{TAIL: _gold()})[CASE["case_id"]]
    (gold_dir / f"{golden.case_id}.json").write_text(golden.model_dump_json())
    for name, verdict in (("base", "PASS"), ("candidate", "INCONCLUSIVE")):
        directory = tmp_path / name
        directory.mkdir()
        record = _record(_obs(TAIL, verdict))
        record["case"]["label"] = "example"
        (directory / "_run.json").write_text(json.dumps({"rules": None, "cases": ["example"]}))
        (directory / f"{golden.case_id}.json").write_text(json.dumps(record))

    assert main([str(tmp_path / "candidate"), "--goldens", str(gold_dir), "--baseline", str(tmp_path / "base")]) == 1
    assert not json.loads(capsys.readouterr().out)["gate"]["passed"]
    (tmp_path / "candidate" / f"{golden.case_id}.json").unlink()
    assert main([str(tmp_path / "candidate"), "--goldens", str(gold_dir)]) == 2
    assert "记录不完整" in capsys.readouterr().err
