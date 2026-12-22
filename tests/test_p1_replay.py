"""P1 第 1 片的两轮回放和翻转归因。"""

import pytest

from harness.p1_replay import ROOT, main, report_flips


def test_replay_and_extraction_flips(capsys):
    if not all(
        (ROOT / "records" / name).is_dir() for name in ("s3-slice-05", "s3-slice-06")
    ):
        pytest.skip("需要本地保存的 s3-slice-05 和 s3-slice-06")
    main()
    report = capsys.readouterr().out
    for name in ("s3-slice-05", "s3-slice-06"):
        # 2026-12-20 落实印章豁免：s3-slice-05 n706、s3-slice-06 m715-1 的 DOCUMENT_QUALITY 按新口径翻转。
        assert f"| {name} | production | 71/72 | 4/4 | 3/4 | 4/4 |" in report
        # 2026-12-20 CPK 口径改为 ≥ 1.33，gate_off m109-2 DRAWING_CRITICAL_MARKS 按新口径翻转。
        assert f"| {name} | gate_off | 17/18 | 1/1 | 1/1 | 1/1 |" in report
        assert f"| {name} | 合计 | 88/90 | 5/5 | 4/5 | 5/5 |" in report
    assert "production 翻转 3/72" in report
    assert "gate_off 翻转 0/18" in report
    assert "**m109-1 DOCUMENT_QUALITY**  INCONCLUSIVE → PASS，取证层" in report
    assert (
        '`evidence.data.pages[0].text_description_state`  `"unclear"` → `"clear"`'
        in report
    )
    assert "**m715-1 DOCUMENT_QUALITY**  PASS → FAIL，取证层" in report
    assert "**n706 FAI_THROUGHPUT**  FAIL → PASS，取证层" in report


def test_identical_evidence_flip_is_judge_anomaly(capsys):
    key = ("production", "synthetic", "DOCUMENT_QUALITY")
    old = {"result": {"status": "PASS"}, "evidence": {"data": {"target_pages": [6]}}}
    new = {**old, "result": {"status": "FAIL"}}
    report_flips({key: old}, {key: new})
    assert "PASS → FAIL，Judge 层（Evidence 完全相同，异常）" in capsys.readouterr().out
