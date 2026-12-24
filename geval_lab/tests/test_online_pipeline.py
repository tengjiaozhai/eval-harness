"""离线单测：在线评测子树拆分、保守对齐、四层清洗脱敏与 HTML 转义。"""

from __future__ import annotations

from types import SimpleNamespace

from geval_lab.online.collect import clean_and_aggregate, extract_run_subtrees
from geval_lab.online.dashboard import render_dashboard_html
from geval_lab.online.report_geval import render_geval_report_html
from geval_lab.online.score_online import _score_to_band, select_audit_15, summarize_geval_results
from geval_lab.sanitize import find_pii_leaks


def _fake_trace() -> SimpleNamespace:
    obs = [
        SimpleNamespace(
            id="run-1",
            parent_observation_id=None,
            name="inspection.run",
            start_time="2026-12-23T01:15:03+00:00",
            metadata={"attributes": {"template_id": "FM-821", "git.sha": "abc12345"}},
            usage_details={},
            output=None,
            input=None,
        ),
        SimpleNamespace(
            id="rule-1",
            parent_observation_id="run-1",
            name="inspection.rule",
            start_time="2026-12-23T01:15:10+00:00",
            metadata={"attributes": {"rule.id": "REQUIRED_SEALS", "rule.status": "FAIL", "rule.reason_code": "SEAL_MISSING"}},
            usage_details={},
            output=None,
            input=None,
        ),
        SimpleNamespace(
            id="rule-2",
            parent_observation_id="run-1",
            name="inspection.rule",
            start_time="2026-12-23T01:15:11+00:00",
            metadata={"attributes": {"rule.id": "FILE_PART_NUMBER", "rule.status": "PASS", "rule.reason_code": "PART_NUMBER_FOUND"}},
            usage_details={},
            output=None,
            input=None,
        ),
        SimpleNamespace(
            id="seal-1",
            parent_observation_id="run-1",
            name="VisionClient: seal_region",
            start_time="2026-12-23T01:15:08+00:00",
            metadata={},
            usage_details={"input": 100, "output": 20},
            output={"pages": [{"page_no": 4, "seals": []}]},
            input=None,
        ),
    ]
    return SimpleNamespace(id="trace-1", release="abc12345", observations=obs)


def test_subtree_match_sanitize_and_dashboard_escape() -> None:
    subtrees = extract_run_subtrees(_fake_trace())
    assert len(subtrees) == 1
    assert subtrees[0]["telemetry"]["input_tokens"] == 100

    db_rows = [
        {
            "id": 101,
            "filename": "M109-CNQ400-000_长讯.pdf",
            "template_id": "FM-821",
            "status": "CHECK_FAILED",
            "started_at": "2026-12-23T01:15:04+00:00",
            "elapsed_ms": 120000,
            "batch_id": "batch_abc",
            "git_sha": "abc123456789",
            "report": {
                "ruleset_version": "v2-foundation-20",
                "results": [
                    {"rule_id": "REQUIRED_SEALS", "status": "FAIL", "reason_code": "SEAL_MISSING", "message": "第 4 页未发现印章 </script>", "next_action": "supplier_rework"},
                    {"rule_id": "FILE_PART_NUMBER", "status": "PASS", "reason_code": "PART_NUMBER_FOUND", "message": "M109-CNQ400-000", "next_action": None},
                ],
            },
        }
    ]

    records, rules, summary = clean_and_aggregate(db_rows, subtrees)
    assert records[0]["langfuse_match"] == "exact_single_trace"
    assert summary["admission"]["non_pass_with_langfuse_evidence"] == 1
    assert summary["admission"]["faithfulness_admission_rate"] == 1.0
    for r in rules:
        assert find_pii_leaks(r["message"] + "\n" + r["langfuse_evidence_summary"]) == []

    html = render_dashboard_html(summary, rules)
    assert "<\\/script>" in html
    assert "M109-CNQ400-000" not in html


def test_geval_band_mapping_summary_and_audit15() -> None:
    assert _score_to_band(0.0) == 0
    assert _score_to_band(0.5) == 1
    assert _score_to_band(1.0) == 2
    assert _score_to_band(None) is None

    fake_rows = []
    for i in range(20):
        sc_f = "N/A" if i % 2 == 0 else (0 if i < 6 else 2)
        fake_rows.append({
            "sample_id": f"on-{i}",
            "rule_id": f"R{i % 5}",
            "status": "FAIL",
            "message": f"msg {i} </script>",
            "has_langfuse_evidence": i % 2 != 0,
            "git_sha": "abc",
            "scores": {
                "actionability": {"score": 0 if i < 4 else (1 if i < 10 else 2), "reason": "r"},
                "clarity_redline": {"score": 2, "reason": "r"},
                "consistency": {"score": 2, "reason": "r"},
                "faithfulness": {"score": sc_f, "reason": "r"},
            },
            "tokens": {"input": 10, "output": 5},
        })
    summary = summarize_geval_results(fake_rows, model_name="fake", rubric_version="online-v1")
    assert summary["dimensions"]["faithfulness"]["na_count"] == 10
    assert summary["dimensions"]["faithfulness"]["evaluable"] == 10
    picked = select_audit_15(fake_rows)
    assert len(picked) == 15
    assert len({x["sample_id"] for x in picked}) == 15
    html = render_geval_report_html(summary, fake_rows)
    assert "<\\/script>" in html
