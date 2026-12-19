"""push_langfuse 测试：验证隐私边界、指标汇总、dry-run 与失败降级。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from harness.golden import CaseGolden, RuleGolden, dump_golden
from harness.push_langfuse import (
    assert_privacy_safe,
    build_push_payload,
    main,
    push_to_langfuse,
)


class _FakeLangfuse:
    def __init__(self, *, fail_score: bool = False) -> None:
        self.datasets: list[dict[str, Any]] = []
        self.items: list[dict[str, Any]] = []
        self.scores: list[dict[str, Any]] = []
        self.flushed = False
        self.fail_score = fail_score

    def create_dataset(self, **kwargs: Any) -> None:
        self.datasets.append(kwargs)

    def create_dataset_item(self, **kwargs: Any) -> None:
        self.items.append(kwargs)

    def create_trace_id(self, *, seed: str | None = None) -> str:
        return f"trace-{seed}"

    def create_score(self, **kwargs: Any) -> None:
        if self.fail_score:
            raise RuntimeError("langfuse down")
        self.scores.append(kwargs)

    def flush(self) -> None:
        self.flushed = True


def _seed_run(tmp_path: Path) -> tuple[Path, Path]:
    run_dir = tmp_path / "run-1"
    run_dir.mkdir()
    gold_dir = tmp_path / "goldens"
    gold_dir.mkdir()

    case = {
        "case_id": "case-111111111111",
        "label": "demo",
        "file_sha256": "a" * 64,
        "content_family_id": "fam-demo",
        "pdf_filename": "demo.pdf",
        "template_id": "FM-821",
        "accepted_at": "2026-12-01",
        "material_family": "壳料",
        "set": "regression",
        "confirmed": {"template_id": True, "accepted_at": True, "content_family": True},
    }
    (run_dir / "_run.json").write_text(
        json.dumps(
            {
                "run_id": "run-1",
                "config": {"letter_auto_sha": "69b0a93deadbeef", "letter_auto_dirty": False, "ruleset_version": "v2-foundation-20"},
                "rules": None,
                "cases": ["demo"],
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "case-111111111111.json").write_text(
        json.dumps(
            {
                "case": case,
                "tracks": [
                    {
                        "track": "production",
                        "expected_rule_ids": ["FILE_PART_NUMBER"],
                        "observations": [
                            {
                                "rule_id": "FILE_PART_NUMBER",
                                "exit": "JUDGED",
                                "reason": "OK",
                                "result": {"status": "PASS", "reason_code": "OK", "defects": []},
                                "evidence": {"type": "SecretEvidence", "data": {"secret": "MUST_NOT_UPLOAD"}},
                            }
                        ],
                        "probe_calls": [
                            {"first_pass": "D", "stage": "extract", "retries": 0, "sdk_rejected": 0, "terminal": "valid"},
                            {"first_pass": "W", "stage": "seal_fast", "retries": 0, "sdk_rejected": 0, "terminal": "valid"},
                        ],
                        "error": None,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    golden = CaseGolden(
        case_id="case-111111111111",
        file_sha256="a" * 64,
        content_family_id="fam-demo",
        pdf_filename="demo.pdf",
        filename_synthetic=False,
        template_id="FM-821",
        accepted_at="2026-12-01",
        accepted_at_source="cover_date",
        set="regression",
        rules={
            "FILE_PART_NUMBER": RuleGolden(
                annotation_status="confirmed",
                mode="blind",
                spec_basis="D13",
                applicable=True,
                verdict="PASS",
                readability="readable",
                confirmed_at="2026-12-01T00:00:00+08:00",
            )
        },
    )
    (gold_dir / "case-111111111111.json").write_text(dump_golden(golden), encoding="utf-8")
    return run_dir, gold_dir


def test_privacy_guard_and_push_payload(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run_dir, gold_dir = _seed_run(tmp_path)
    payload = build_push_payload(run_dir, gold_dir)
    dumped = json.dumps(payload, ensure_ascii=False)
    assert "MUST_NOT_UPLOAD" not in dumped
    assert "SecretEvidence" not in dumped
    assert payload["scores"]["production_accuracy"] == 1.0
    assert payload["scores"]["f16_first_pass_rate"] == 0.5
    assert payload["scores"]["f16_no_reopen_rate"] == 1.0
    assert payload["scores"]["f16_sdk_first_pass_rate"] == 1.0
    assert payload["scores"]["f16_sdk_no_reopen_rate"] == 1.0
    assert payload["scores"]["f16_direct_http_first_pass_rate"] == 0.0
    assert payload["scores"]["f16_direct_http_no_reopen_rate"] == 1.0

    fake = _FakeLangfuse()
    res = push_to_langfuse(payload, client=fake)
    assert fake.flushed is True
    assert res["items_upserted"] == 1
    assert res["scores_pushed"] == len(payload["scores"]) + 3

    assert main([str(run_dir), "--goldens", str(gold_dir), "--dry-run"]) == 0
    assert "production_accuracy" in capsys.readouterr().out


def test_privacy_guard_blocks_evidence_and_handles_push_failure(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="隐私拦截"):
        assert_privacy_safe({"nested": {"evidence": {"foo": 1}}})
    with pytest.raises(TypeError, match="隐私拦截"):
        assert_privacy_safe({"raw": b"%PDF-1.4"})

    run_dir, gold_dir = _seed_run(tmp_path)
    payload = build_push_payload(run_dir, gold_dir)
    with pytest.raises(RuntimeError, match="langfuse down"):
        push_to_langfuse(payload, client=_FakeLangfuse(fail_score=True))
