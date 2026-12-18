"""sync_prod 纯逻辑测试：去重、原名恢复、内容族级暴露度分集与防覆盖拷贝。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pymupdf

from harness.sync_prod import _unique_dest, plan_sync, recover_filename


def _make_pdf(path: Path, pages: list[str], *, x_base: int = 70) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for idx, text in enumerate(pages):
        p = doc.new_page(width=595, height=842)
        y = 80 + (idx % 5) * 130
        p.draw_rect(pymupdf.Rect(x_base, y, x_base + 180, y + 90), color=(0, 0, 0), fill=(0.2, 0.2, 0.2))
        p.insert_text((72, 60), text, fontsize=16)
    doc.save(path)
    doc.close()
    return path


def test_recover_filename_priority() -> None:
    db_rows = [
        {"filename": "C100-ABCD01-000 test.pdf", "started_epoch": 1000.0},
        {"filename": "C100-ABCD01-000 other.pdf", "started_epoch": 50000.0},
        {"filename": "C200-EFGH02-000 unique.pdf", "started_epoch": 2000.0},
        {"filename": "scan_doc.pdf", "started_epoch": 3000.0},
    ]
    assert recover_filename("C100-ABCD01-000", "a" * 64, [1050.0], db_rows) == (
        "C100-ABCD01-000 test.pdf",
        False,
        "part_no+mtime",
    )
    assert recover_filename("C200-EFGH02-000", "b" * 64, [99999.0], db_rows) == (
        "C200-EFGH02-000 unique.pdf",
        False,
        "unique_part_no",
    )
    assert recover_filename("C999-XXXX00-000", "12345678" * 8, [99999.0], db_rows) == (
        "C999-XXXX00-000_prod_12345678.pdf",
        True,
        "synthetic_part_no",
    )
    assert recover_filename(None, "c" * 64, [3020.0], db_rows) == (
        "scan_doc.pdf",
        False,
        "scanned_mtime",
    )
    assert recover_filename(None, "deadbeef" * 8, [99999.0], db_rows) == (
        "prod_deadbeef.pdf",
        True,
        "synthetic_scanned",
    )


def test_plan_sync_dedup_exposure_and_collision(tmp_path: Path) -> None:
    data = tmp_path / "data"
    local_reg = _make_pdf(
        data / "Regression Set/M900-AAA001-000.pdf",
        ["M900-AAA001-000\nDATE: 2026/12/01", "Page 2", "Page 3", "Page 4"],
    )
    local_hold = _make_pdf(
        data / "Holdout Set/N800-BBB002-000.pdf",
        ["N800-BBB002-000\nDATE: 2026/11/01", "Hold 2", "Hold 3", "Hold 4"],
        x_base=220,
    )

    staging = tmp_path / "staging"
    # 与 local_reg 完全相同视觉内容 -> 应跳过
    dup_pdf = _make_pdf(
        staging / "doc_dup.pdf",
        ["M900-AAA001-000\nDATE: 2026/12/01", "Page 2", "Page 3", "Page 4"],
    )
    # 与 local_reg 仅第 4 页不同 -> revision -> 同族应入 regression
    rev_pdf = _make_pdf(
        staging / "doc_rev.pdf",
        ["M900-AAA001-000\nDATE: 2026/12/05", "Page 2", "Page 3", "DIFFERENT 4"],
    )
    # 暴露次数 <= 3 且不在挖掘中 -> holdout
    new_hold = _make_pdf(
        staging / "doc_hold.pdf",
        ["P900-CCC003-000\nDATE: 2026/12/09", "New H2", "New H3", "New H4"],
        x_base=360,
    )
    # 损坏 PDF
    bad_pdf = staging / "doc_bad.pdf"
    bad_pdf.write_bytes(b"not a pdf")

    staged_entries = [
        {
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "remote_names": [p.name],
            "mtimes": [1000.0],
            "local_path": str(p),
        }
        for p in (dup_pdf, rev_pdf, new_hold, bad_pdf)
    ]
    db_rows = [
        {"filename": "M900-AAA001-000_r2.pdf", "started_epoch": 1020.0},
        {"filename": "P900-CCC003-000.pdf", "started_epoch": 1030.0},
    ]

    plan = plan_sync(
        local_paths=[local_reg, local_hold],
        staged_entries=staged_entries,
        db_rows=db_rows,
        exposed_parts=set(),
        known_families={},
    )
    assert len(plan["corrupt"]) == 1
    assert len(plan["skipped_identical"]) == 1
    kept = {k["recovered_filename"]: k for k in plan["kept"]}
    assert kept["M900-AAA001-000_r2.pdf"]["target_set"] == "regression"
    assert kept["P900-CCC003-000.pdf"]["target_set"] == "holdout"

    # 同名不同 SHA 不覆盖原文件
    dest = _unique_dest(data / "Regression Set", "M900-AAA001-000.pdf", "99999999" * 8)
    assert dest.name == "M900-AAA001-000_99999999.pdf"
