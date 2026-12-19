"""build_manifest 与 run 筛选参数测试：保留已确认 case_id、D66 整族转 Regression、防泄漏与 run 门禁过滤。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pymupdf
import pytest

from harness import build_manifest
from harness import run as run_mod
from harness.field_reports import FIELD_REPORT_CASE_SPECS, RETIRED_HOLDOUT_SPECS
from harness.golden import load_goldens


def _make_pdf(path: Path, text: str, *, seed: int = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for idx in range(4):
        p = doc.new_page(width=595, height=842)
        x = 30 + ((seed * 37 + idx * 91) % 400)
        y = 40 + ((seed * 73 + idx * 131) % 620)
        w = 110 + ((seed * 19 + idx * 29) % 120)
        h = 90 + ((seed * 23 + idx * 41) % 110)
        p.draw_rect(pymupdf.Rect(x, y, x + w, y + h), color=(0, 0, 0), fill=(0.15, 0.15, 0.15))
        p.insert_text((72, 60), f"{text}\nP{idx + 1}", fontsize=16)
    doc.save(path)
    doc.close()
    return path


def test_build_all_preserves_confirmed_and_promotes_exposed_holdout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = tmp_path / "data"
    # 创建 SLICE 与 FIELD_REPORT_CASE_SPECS 所需最小文件
    seed = 1
    for idx, item in enumerate(build_manifest.SLICE):
        _make_pdf(data / item["path"], f"SLICE {idx}", seed=seed)
        seed += 1
    for idx, spec in enumerate(FIELD_REPORT_CASE_SPECS):
        _make_pdf(data / spec.rel_path, f"FR {idx}", seed=seed)
        seed += 1
    for idx, (spec, _) in enumerate(RETIRED_HOLDOUT_SPECS):
        _make_pdf(data / spec.rel_path, f"RET {idx}", seed=seed)
        seed += 1

    # 新增一个在 Holdout 目录但生产库跑了 5 次（>3）的样本 -> 按 D29/D66 必须转 regression
    _make_pdf(data / "Holdout Set/M111-CNQ400-000.pdf", "M111-CNQ400-000\nDATE: 2026/10/01", seed=seed)
    seed += 1
    # 新增一个低暴露 Holdout 样本 -> 保持 holdout
    _make_pdf(data / "Holdout Set/N999-LOW001-000.pdf", "N999-LOW001-000\nDATE: 2026/12/01", seed=seed)

    reports_dir = tmp_path / "field-reports"
    reports_dir.mkdir()
    for idx, spec in enumerate(FIELD_REPORT_CASE_SPECS):
        fname = Path(spec.rel_path).name
        (reports_dir / f"2026-12-14-test-{idx}.md").write_text(
            f"---\npdf_filename: \"{fname}\"\ntemplate_id: \"{spec.template_id}\"\n"
            f"reported_at: \"2026-12-14\"\nrules:\n  - rule_id: \"REQUIRED_SEALS\"\n"
            f"    expected: \"PASS\"\n    readability: \"readable\"\n    defects: []\n---\n",
            encoding="utf-8",
        )
    monkeypatch.setattr(build_manifest, "SLICE", build_manifest.SLICE)
    db_rows = [
        {"filename": "M111-CNQ400-000.pdf", "template_id": "FM-821", "started_at": "2026-11-01T00:00:00+00:00"}
        for _ in range(5)
    ] + [
        {"filename": "N999-LOW001-000.pdf", "template_id": "FM-821", "started_at": "2026-12-02T00:00:00+00:00"}
    ]

    rows = build_manifest.build_all(
        data_dir=data,
        reports_dir=reports_dir,
        db_rows=db_rows,
        use_db=False,
    )
    by_name = {r["pdf_filename"]: r for r in rows}
    assert sum(all(r["confirmed"].values()) for r in rows) == 13
    assert by_name["M111-CNQ400-000.pdf"]["set"] == "regression"
    assert by_name["M111-CNQ400-000.pdf"]["retired_from_holdout"] is True
    assert by_name["N999-LOW001-000.pdf"]["set"] == "holdout"
    assert by_name["N999-LOW001-000.pdf"]["confirmed"]["template_id"] is False


def test_real_manifest_and_goldens_match_confirmed_cases() -> None:
    if not build_manifest.MANIFEST.exists():
        pytest.skip("manifest.jsonl 不存在")
    rows = [json.loads(line) for line in build_manifest.MANIFEST.read_text(encoding="utf-8").splitlines() if line]
    confirmed = [r for r in rows if all(r["confirmed"].values())]
    confirmed_by_id = {r["case_id"]: r for r in confirmed}
    goldens = load_goldens(Path("goldens"))
    assert set(goldens) <= set(confirmed_by_id)
    for case_id, g in goldens.items():
        row = confirmed_by_id[case_id]
        assert (row["file_sha256"], row["pdf_filename"], row["template_id"], row["accepted_at"]) == (
            g.file_sha256,
            g.pdf_filename,
            g.template_id,
            g.accepted_at,
        )


def test_run_rejects_unconfirmed_unless_confirmed_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manifest = tmp_path / "manifest.jsonl"
    confirmed_row = {
        "case_id": "case-111111111111",
        "label": "c1",
        "set": "regression",
        "confirmed": {"template_id": True, "accepted_at": True, "content_family": True},
    }
    unconfirmed_row = {
        "case_id": "case-222222222222",
        "label": "u1",
        "set": "holdout",
        "confirmed": {"template_id": False, "accepted_at": False, "content_family": False},
    }
    manifest.write_text("\n".join(map(json.dumps, (confirmed_row, unconfirmed_row))) + "\n", encoding="utf-8")
    monkeypatch.setattr(run_mod, "lock_mismatches", list)
    monkeypatch.setattr(run_mod, "ROOT", tmp_path)
    monkeypatch.setattr(run_mod, "config_snapshot", lambda: {"letter_auto_sha": "deadbeef", "letter_auto_dirty": False, "env": {}})

    ran: list[str] = []

    async def fake_run_case(row: dict, rules: list[str] | None) -> dict:
        ran.append(row["label"])
        return {"case": row, "tracks": [{"track": "production", "expected_rule_ids": [], "observations": [], "error": None}]}

    monkeypatch.setattr(run_mod, "run_case", fake_run_case)

    # 未传 --confirmed-only 且含未确认行 -> 必须退出 2
    assert asyncio.run(run_mod.main(["--manifest", str(manifest)])) == 2
    assert ran == []

    # 传 --confirmed-only --set holdout -> 0 行匹配 -> 退出 2
    assert asyncio.run(run_mod.main(["--manifest", str(manifest), "--confirmed-only", "--set", "holdout"])) == 2

    # 传 --confirmed-only --set regression -> 只跑 c1
    assert asyncio.run(run_mod.main(["--manifest", str(manifest), "--confirmed-only", "--set", "regression"])) == 0
    assert ran == ["c1"]
