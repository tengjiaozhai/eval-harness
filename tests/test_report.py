"""harness.report 单元测试：评分汇总、隐私边界、旧记录兼容、基线对照与 script 转义。"""

from __future__ import annotations

import json
import re
import webbrowser
from pathlib import Path
from typing import Any

import pytest

from harness.golden import CaseGolden, Defect, RuleGolden, dump_golden
from harness.report import build_report_data, main, render_html


def _write_golden(gold_dir: Path, case_id: str, label: str, *, rules: dict[str, RuleGolden]) -> None:
    golden = CaseGolden(
        case_id=case_id,
        file_sha256="a" * 64,
        content_family_id=f"fam-{label}",
        pdf_filename=f"{label}.pdf",
        filename_synthetic=False,
        template_id="FM-821",
        accepted_at="2026-12-01",
        accepted_at_source="cover_date",
        set="regression",
        rules=rules,
    )
    (gold_dir / f"{case_id}.json").write_text(dump_golden(golden), encoding="utf-8")


def _make_record(
    case_id: str,
    label: str,
    *,
    prod_obs: list[dict[str, Any]],
    gate_off_obs: list[dict[str, Any]] | None = None,
    prod_calls: list[dict[str, Any]] | None = None,
    gate_calls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    tracks: list[dict[str, Any]] = [
        {
            "track": "production",
            "expected_rule_ids": [o["rule_id"] for o in prod_obs],
            "observations": prod_obs,
            "error": None,
            "elapsed_s": 12.3,
        }
    ]
    if prod_calls is not None:
        tracks[0]["probe_calls"] = prod_calls
    if gate_off_obs is not None:
        g_track: dict[str, Any] = {
            "track": "gate_off",
            "expected_rule_ids": [o["rule_id"] for o in gate_off_obs],
            "observations": gate_off_obs,
            "error": None,
            "elapsed_s": 8.4,
        }
        if gate_calls is not None:
            g_track["probe_calls"] = gate_calls
        tracks.append(g_track)
    return {
        "case": {
            "case_id": case_id,
            "label": label,
            "file_sha256": "a" * 64,
            "content_family_id": f"fam-{label}",
            "pdf_filename": f"{label}.pdf",
            "template_id": "FM-821",
            "accepted_at": "2026-12-01",
            "material_family": "壳料",
            "source": "field_report",
            "retired_from_holdout": False,
            "pages": 10,
            "confirmed": {"template_id": True, "accepted_at": True, "content_family": True},
        },
        "tracks": tracks,
    }


def _write_run(run_dir: Path, run_id: str, records: list[dict[str, Any]], *, rules: list[str] | None = None) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "run_id": run_id,
        "started_at": "2026-12-18T10:00:00",
        "config": {
            "letter_auto_sha": "cb7c771000000000",
            "letter_auto_dirty": False,
            "ruleset_version": "v2-foundation-20",
            "vision_model": "qwen3.7-plus",
            "env": {"MINERU_ENGINE": "local", "MINERU_OCR_MODE": "ocr", "MINERU_CLOUD_MODEL_VERSION": "vlm"},
        },
        "rules": rules,
        "cases": [r["case"]["label"] for r in records],
    }
    (run_dir / "_run.json").write_text(json.dumps(meta), encoding="utf-8")
    for rec in records:
        cid = rec["case"]["case_id"]
        (run_dir / f"{cid}.json").write_text(json.dumps(rec), encoding="utf-8")


def _extract_embedded_json(html: str) -> dict[str, Any]:
    match = re.search(r'<script id="report-data" type="application/json">(.*?)</script>', html, re.DOTALL)
    assert match is not None
    raw = match.group(1).replace("<\\/", "</")
    return json.loads(raw)


def test_full_run_with_gate_off_f16_and_privacy_guard(tmp_path: Path) -> None:
    gold_dir = tmp_path / "goldens"
    gold_dir.mkdir()
    _write_golden(
        gold_dir,
        "case-111111111111",
        "c1",
        rules={
            "COVER_TEMPLATE_IDENTITY": RuleGolden(
                annotation_status="confirmed",
                mode="blind",
                spec_basis="D50",
                applicable=True,
                verdict="FAIL",
                readability="readable",
                defects=[Defect(object="第1页FM-848", reason_code="FORM_IDENTITY_MISMATCH", detail="模板不符")],
                confirmed_at="2026-12-18T00:00:00+08:00",
            ),
            "REQUIRED_SEALS": RuleGolden(
                annotation_status="confirmed",
                mode="blind",
                spec_basis="EV-046",
                applicable=True,
                verdict="PASS",
                readability="readable",
                confirmed_at="2026-12-18T00:00:00+08:00",
            ),
        },
    )

    rec = _make_record(
        "case-111111111111",
        "c1",
        prod_obs=[
            {
                "rule_id": "COVER_TEMPLATE_IDENTITY",
                "exit": "JUDGED",
                "reason": "FORM_IDENTITY_MISMATCH",
                "message": "封面模板不符",
                "result": {"status": "FAIL", "reason_code": "FORM_IDENTITY_MISMATCH", "message": "封面模板不符", "defects": None},
                "evidence": {"type": "SecretEvidence", "data": {"raw_pdf_secret": "SHOULD_NEVER_APPEAR"}},
            },
            {
                "rule_id": "REQUIRED_SEALS",
                "exit": "SKIPPED",
                "reason": "GATE_STOPPED",
                "message": None,
                "result": None,
                "evidence": None,
            },
        ],
        gate_off_obs=[
            {
                "rule_id": "REQUIRED_SEALS",
                "exit": "JUDGED",
                "reason": "REQUIRED_SEALS_PRESENT",
                "message": "印章清晰",
                "result": {"status": "PASS", "reason_code": "REQUIRED_SEALS_PRESENT", "message": "印章清晰", "defects": []},
                "evidence": {"type": "SecretSeal", "data": {"secret_crop": "HIDDEN_SEAL_DATA"}},
            }
        ],
        prod_calls=[
            {"rule_id": "COVER_TEMPLATE_IDENTITY", "probe": "cover_identity", "stage": "extract", "page_no": 1, "first_pass": "D", "retries": 0, "sdk_rejected": False, "terminal": "success", "channel": "sdk_extract", "first_pass_reasons": []}
        ],
        gate_calls=[
            {"rule_id": "REQUIRED_SEALS", "probe": "seal_region", "stage": "seal_fast", "page_no": 1, "first_pass": "W", "retries": 0, "sdk_rejected": False, "terminal": "success", "first_pass_reasons": ["fence"]},
            {"rule_id": "REQUIRED_SEALS", "probe": "seal_region", "stage": "seal_fast", "page_no": 6, "first_pass": "I", "retries": 1, "sdk_rejected": False, "terminal": "success", "first_pass_reasons": ["fence", "envelope"]},
        ],
    )
    run_dir = tmp_path / "run-full"
    _write_run(run_dir, "run-full", [rec])

    data = build_report_data(run_dir, gold_dir)
    assert data["production_metrics"]["accuracy"] == {"count": 1, "n": 1}
    assert data["gate_off_metrics"]["accuracy"] == {"count": 1, "n": 1}
    assert data["f16_collected"] is True
    assert data["f16_summary"]["production"]["D"] == 1
    assert data["f16_summary"]["production"]["by_channel"]["sdk_extract"]["D"] == 1
    assert data["f16_summary"]["gate_off"]["W"] == 1
    assert data["f16_summary"]["gate_off"]["I"] == 1
    assert data["f16_summary"]["gate_off"]["by_channel"]["direct_http"]["reasons"] == {
        "envelope": 1,
        "fence": 2,
    }
    assert data["cases"][0]["probe_calls"][1]["channel"] == "direct_http"
    assert data["cases"][0]["prod_rules"][0]["expected_defects"][0]["object"] == "第1页FM-848"
    assert data["cases"][0]["prod_rules"][0]["defects_unavailable"] is True

    html = render_html(data)
    assert "SHOULD_NEVER_APPEAR" not in html
    assert "HIDDEN_SEAL_DATA" not in html
    assert _extract_embedded_json(html)["meta"]["run_id"] == "run-full"


def test_old_run_without_probe_calls_and_script_escaping(tmp_path: Path) -> None:
    gold_dir = tmp_path / "goldens"
    gold_dir.mkdir()
    _write_golden(
        gold_dir,
        "case-222222222222",
        "old-doc",
        rules={
            "FILE_PART_NUMBER": RuleGolden(
                annotation_status="confirmed",
                mode="prefill",
                spec_basis="v2-foundation-20",
                applicable=True,
                verdict="PASS",
                readability="readable",
                confirmed_at="2026-12-11T00:00:00Z",
            )
        },
    )
    xss_msg = "包含 </script><script>alert(1)</script> 片段"
    rec = _make_record(
        "case-222222222222",
        "old-doc",
        prod_obs=[
            {
                "rule_id": "FILE_PART_NUMBER",
                "exit": "JUDGED",
                "reason": "PART_NUMBER_FOUND",
                "message": xss_msg,
                "result": {"status": "PASS", "reason_code": "PART_NUMBER_FOUND", "message": xss_msg, "defects": []},
                "evidence": None,
            }
        ],
        prod_calls=None,
    )
    run_dir = tmp_path / "run-old"
    _write_run(run_dir, "run-old", [rec])

    data = build_report_data(run_dir, gold_dir)
    assert data["f16_collected"] is False
    assert data["f16_summary"] == {}

    html = render_html(data)
    assert "</script><script>alert(1)" not in html
    assert "<\\/script>" in html
    parsed = _extract_embedded_json(html)
    assert parsed["cases"][0]["prod_rules"][0]["message"] == xss_msg


def test_baseline_compare_subset_and_cli_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gold_dir = tmp_path / "goldens"
    gold_dir.mkdir()
    rule_pass = RuleGolden(
        annotation_status="confirmed",
        mode="blind",
        spec_basis="D1",
        applicable=True,
        verdict="PASS",
        readability="readable",
        confirmed_at="2026-12-18T00:00:00+08:00",
    )
    _write_golden(gold_dir, "case-111111111111", "c1", rules={"FILE_PART_NUMBER": rule_pass})
    _write_golden(gold_dir, "case-222222222222", "c2", rules={"FILE_PART_NUMBER": rule_pass})

    obs_pass = {
        "rule_id": "FILE_PART_NUMBER",
        "exit": "JUDGED",
        "reason": "OK",
        "message": "ok",
        "result": {"status": "PASS", "reason_code": "OK", "message": "ok", "defects": []},
        "evidence": None,
    }
    obs_fail = {
        "rule_id": "FILE_PART_NUMBER",
        "exit": "JUDGED",
        "reason": "BAD",
        "message": "bad",
        "result": {"status": "FAIL", "reason_code": "BAD", "message": "bad", "defects": []},
        "evidence": None,
    }

    base_dir = tmp_path / "base"
    cand_dir = tmp_path / "cand"
    disjoint_dir = tmp_path / "disjoint"
    _write_run(base_dir, "base", [_make_record("case-111111111111", "c1", prod_obs=[obs_pass])])
    _write_run(
        cand_dir,
        "cand",
        [
            _make_record("case-111111111111", "c1", prod_obs=[obs_fail]),
            _make_record("case-222222222222", "c2", prod_obs=[obs_pass]),
        ],
    )
    _write_run(disjoint_dir, "disjoint", [_make_record("case-222222222222", "c2", prod_obs=[obs_pass])])

    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)

    # 默认输出到 <run>/scorecard.html，部分重合基线照常比较并触发 false_alarms
    assert main([str(cand_dir), "--baseline", str(base_dir), "--goldens", str(gold_dir), "--open"]) == 0
    default_out = cand_dir / "scorecard.html"
    assert default_out.is_file()
    assert opened == [default_out.resolve().as_uri()]
    parsed = _extract_embedded_json(default_out.read_text(encoding="utf-8"))
    assert parsed["baseline_compare"]["shared_cases"] == 1
    assert parsed["baseline_compare"]["gate"] == {"passed": False, "regressions": ["false_alarms"]}

    # 自定义 --out
    custom = tmp_path / "out/custom.html"
    assert main([str(cand_dir), "--goldens", str(gold_dir), "--out", str(custom)]) == 0
    assert custom.is_file()

    # 零重合基线或缺失目录 -> 退出码 2
    assert main([str(base_dir), "--baseline", str(disjoint_dir), "--goldens", str(gold_dir)]) == 2
    assert "没有重合" in capsys.readouterr().err
    assert main([str(tmp_path / "missing-run"), "--goldens", str(gold_dir)]) == 2
