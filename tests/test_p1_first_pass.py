"""F16 只使用合成记录和离线 HTTP 替身。"""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from harness.p1_first_pass import report, summarize


def test_rates_and_empty_denominator():
    calls = [
        {
            "first_pass": state,
            "retries": int(state == "I"),
            "terminal": "success",
            "sdk_rejected": False,
            "first_pass_reasons": ["fence"] if state == "W" else [],
        }
        for state in ("D", "W", "L", "I", "unknown", "transport")
    ]
    result = summarize(calls)
    assert "首次合法 1/4 (25.0%) 免重开 3/4 (75.0%)" in result
    assert "未知 1 传输故障 1 应用重试 1" in result
    assert "细因 {'fence': 1}" in result
    assert summarize(calls[-2:]).count("N/A") == 2
    assert summarize([]).count("N/A") == 2
    with pytest.raises(ValueError):
        summarize([{**calls[0], "first_pass": "bad"}])


async def test_two_tracks_observe_only_their_own_call(tmp_path, monkeypatch, capsys):
    from letter_auto.v2 import inspection, vision_client
    from letter_auto.v2.verdict import Report, ReportStatus, Verdict

    monkeypatch.setenv("LETTER_AUTO_DISABLED_RULES", "")
    from harness import run

    async def post(*args, **kwargs):
        await asyncio.sleep(0)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "{}"}]})

    async def inner(**kwargs):
        (rule_id,) = kwargs["rule_ids"]
        page = int(kwargs["pdf_bytes"])

        async def probe(*args):
            return await vision_client.call_vision_extraction(
                page, "report", b"mock", "image/png"
            )

        rule = SimpleNamespace(
            id=rule_id,
            probe=SimpleNamespace(run=probe, name="drawing_dimensions"),
            channels=(),
            requires_effective_document=False,
            evaluate=lambda *_: Verdict.of(rule_id, True, "OK"),
        )
        result = await inspection._run_rule(
            rule,
            None,
            {},
            kwargs["template_params"],
            None,
            on_rule_complete=kwargs["on_rule_complete"],
        )
        return Report(
            template_id="FM-821",
            ruleset_version="test",
            status=ReportStatus.PASSED,
            results=[result],
        )

    monkeypatch.setattr(inspection, "_run_inspection_inner", inner)
    monkeypatch.setattr(
        vision_client, "_get_auth_config", lambda: ("https://example.invalid", "")
    )
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    row = {
        "pdf_filename": "test.pdf",
        "template_id": "FM-821",
        "accepted_at": "2026-01-01",
    }
    tracks = await asyncio.gather(
        run._run_track(row, "production", ["FULL_DIMENSION_REPORT"], b"7"),
        run._run_track(row, "gate_off", ["DOCUMENT_QUALITY"], b"8"),
    )
    for track, page, rule in zip(
        tracks, (7, 8), ("FULL_DIMENSION_REPORT", "DOCUMENT_QUALITY"), strict=True
    ):
        assert track["error"] is None
        assert track["observations"][0]["result"]["status"] == "PASS"
        assert track["probe_calls"] == [
            {
                "rule_id": rule,
                "probe": "drawing_dimensions",
                "stage": "report",
                "page_no": page,
                "first_pass": "D",
                "retries": 0,
                "sdk_rejected": False,
                "terminal": "success",
                "channel": "direct_http",
                "first_pass_reasons": (),
            }
        ]
    (tmp_path / "_run.json").write_text(json.dumps({"run_id": "mock"}))
    path = tmp_path / "case-test.json"
    path.write_text(json.dumps({"case": {"label": "sample"}, "tracks": tracks}))
    report(tmp_path)
    output = capsys.readouterr().out
    assert (
        "production sample drawing_dimensions report 页7 FULL_DIMENSION_REPORT [direct_http] 首次合法 1/1"
        in output
    )
    assert (
        "gate_off sample drawing_dimensions report 页8 DOCUMENT_QUALITY [direct_http] 首次合法 1/1"
        in output
    )
    assert "通道 production direct_http 首次合法 1/1" in output
    assert "通道 gate_off direct_http 首次合法 1/1" in output
    assert output.count("合计") == 2
    for track in tracks:
        del track["probe_calls"]
    path.write_text(json.dumps({"case": {"label": "legacy"}, "tracks": tracks}))
    report(tmp_path)
    old = capsys.readouterr().out
    assert old.count("未采集") == 2 and "首次合法" not in old
