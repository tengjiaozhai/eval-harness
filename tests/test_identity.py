"""内容族指纹、旋转/修订检测与跨数据集泄漏检查测试。"""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from harness.identity import (
    check_holdout_leakage,
    cluster_families,
    compare_documents,
    load_pdf_fingerprints,
    page_fingerprints,
)


def _make_pdf_bytes(pages: list[tuple[str, int]]) -> bytes:
    """用唯一几何图形和文字构建测试 PDF；元组为 (文本, 旋转角度)。"""
    doc = pymupdf.open()
    for idx, (label, rot) in enumerate(pages):
        page = doc.new_page(width=595, height=842)
        # 用差异显著的填充块保证 16×16 缩略图能明显区分不同页内容。
        y_top = 80 + (idx % 5) * 130
        x_left = 60 + (idx % 3) * 150
        page.draw_rect(pymupdf.Rect(x_left, y_top, x_left + 180, y_top + 110), color=(0, 0, 0), fill=(0.15, 0.15, 0.15))
        page.insert_text((72, 60), f"{label}\nPage {idx + 1}", fontsize=18)
        if rot:
            page.set_rotation(rot)
    data = doc.tobytes()
    doc.close()
    return data


def test_identical_rotated_revision_and_unrelated() -> None:
    base_pages = [
        ("COVER FM-821 V2.3", 0),
        ("TOC", 0),
        ("DRAWING", 0),
        ("ROHS TABLE", 0),
    ]
    base_fp = page_fingerprints(_make_pdf_bytes(base_pages))
    same_fp = page_fingerprints(_make_pdf_bytes(base_pages))
    assert compare_documents(base_fp, same_fp).relation == "identical"

    # 第 4 页旋转 90°
    rot_pages = [*base_pages[:3], ("ROHS TABLE", 90)]
    rot_fp = page_fingerprints(_make_pdf_bytes(rot_pages))
    rot_cmp = compare_documents(base_fp, rot_fp)
    assert rot_cmp.relation == "rotated_variant"
    assert rot_cmp.rotated_pages == (4,)

    # 封面微改 FM-821 -> FM-822（16x16 几乎一致，100dpi fine_sha256 必须判 revision，F29）
    cover_edit_pages = [("COVER FM-822 V2.4", 0), *base_pages[1:]]
    cover_fp = page_fingerprints(_make_pdf_bytes(cover_edit_pages))
    cover_cmp = compare_documents(base_fp, cover_fp)
    assert cover_cmp.relation == "revision"
    assert 1 in cover_cmp.fine_diff_pages

    # 4 页中有 3 页相同、1 页完全替换（75% >= 70%）-> revision
    rev_pages = [*base_pages[:3], ("COMPLETELY DIFFERENT APPENDIX", 0)]
    # 故意改变第 4 页几何块位置确保不匹配
    doc = pymupdf.open(stream=_make_pdf_bytes(rev_pages[:3]), filetype="pdf")
    p4 = doc.new_page(width=595, height=842)
    p4.draw_rect(pymupdf.Rect(50, 50, 540, 790), color=(0, 0, 0), fill=(0.1, 0.1, 0.1))
    rev_fp = page_fingerprints(doc.tobytes())
    doc.close()
    rev_cmp = compare_documents(base_fp, rev_fp)
    assert rev_cmp.relation == "revision"
    assert rev_cmp.shared_ratio == 0.75

    # 完全不同文档
    other_doc = pymupdf.open()
    for i in range(4):
        p = other_doc.new_page(width=595, height=842)
        p.draw_rect(pymupdf.Rect(40, 40, 550, 800), color=(0, 0, 0), fill=(0.05, 0.05, 0.05))
    other_fp = page_fingerprints(other_doc.tobytes())
    other_doc.close()
    assert compare_documents(base_fp, other_fp).relation == "unrelated"


def test_cluster_families_preserves_known_and_detects_leakage() -> None:
    base_fp = page_fingerprints(_make_pdf_bytes([("A1", 0), ("A2", 0), ("A3", 0), ("A4", 0)]))
    rot_fp = page_fingerprints(_make_pdf_bytes([("A1", 0), ("A2", 0), ("A3", 0), ("A4", 90)]))

    other_doc = pymupdf.open()
    for _ in range(4):
        p = other_doc.new_page(width=595, height=842)
        p.draw_rect(pymupdf.Rect(40, 40, 550, 800), color=(0, 0, 0), fill=(0.05, 0.05, 0.05))
    other_fp = page_fingerprints(other_doc.tobytes())
    other_doc.close()

    clustered = cluster_families(
        {"doc-a": base_fp, "doc-a-rot": rot_fp, "doc-b": other_fp},
        known_families={"doc-a": "fam-known-a"},
        filenames={"doc-b": "M999-TEST01-000.pdf"},
    )
    assert clustered["doc-a"] == "fam-known-a"
    assert clustered["doc-a-rot"] == "fam-known-a"
    assert clustered["doc-b"] == "fam-m999-test01-000"

    leaks = check_holdout_leakage(
        [
            {"case_id": "c1", "label": "a", "content_family_id": "fam-known-a", "set": "regression"},
            {"case_id": "c2", "label": "a-rot", "content_family_id": "fam-known-a", "set": "holdout"},
            {"case_id": "c3", "label": "b", "content_family_id": "fam-m999-test01-000", "set": "holdout"},
        ]
    )
    assert len(leaks) == 1
    assert "fam-known-a" in leaks[0]


def test_real_slice_pairs_cluster_accurately() -> None:
    base = Path("../承认书智能检测-资料")
    if not (base / "Regression Set/M715-CQZ000-012.pdf").exists():
        pytest.skip("本地 PDF 资料目录不存在")
    fps = {
        "m109-1": load_pdf_fingerprints(base / "Regression Set/M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf"),
        "m109-2": load_pdf_fingerprints(base / "Regression Set/M109-CNQ403-010 AE804A 光辉版前壳承认书(2).pdf"),
        "m715": load_pdf_fingerprints(base / "Regression Set/M715-CQZ000-012.pdf"),
        "m715-1": load_pdf_fingerprints(base / "Holdout Set/M715-CQZ000-012(1).pdf"),
        "n706": load_pdf_fingerprints(base / "Regression Set/N706-CRJ000-000 U502BF  V1.0 当代.pdf"),
    }
    m109_cmp = compare_documents(fps["m109-1"], fps["m109-2"])
    assert m109_cmp.relation == "revision"
    assert 1 in m109_cmp.fine_diff_pages

    m715_cmp = compare_documents(fps["m715"], fps["m715-1"])
    assert m715_cmp.relation == "rotated_variant"
    assert m715_cmp.rotated_pages == (17,)

    families = cluster_families(
        fps,
        known_families={
            "m109-1": "fam-m109-cnq403-010",
            "m715": "fam-m715-cqz000-012",
            "n706": "fam-n706-crj000-000",
        },
    )
    assert families["m109-1"] == families["m109-2"] == "fam-m109-cnq403-010"
    assert families["m715"] == families["m715-1"] == "fam-m715-cqz000-012"
    assert families["n706"] == "fam-n706-crj000-000"
    assert len(set(families.values())) == 3


def test_real_same_supplier_different_parts_do_not_merge() -> None:
    base = Path("../承认书智能检测-资料")
    p_a = base / "Regression Set/M109-CN5040-010 N280A前壳-灰色承认书.pdf"
    p_b = base / "Regression Set/M111-CN5030-010 N280A后壳-白色承认书.pdf"
    p_c = base / "Regression Set/M411-CN5027-010 N280A喇叭支架-承认书.pdf"
    if not (p_a.exists() and p_b.exists() and p_c.exists()):
        pytest.skip("本地 PDF 资料目录不存在")
    fps = {
        "m109": load_pdf_fingerprints(p_a),
        "m111": load_pdf_fingerprints(p_b),
        "m411": load_pdf_fingerprints(p_c),
    }
    fams = cluster_families(
        fps,
        known_families={
            "m109": "fam-m109-cn5040-010",
            "m111": "fam-m111-cn5030-010",
            "m411": "fam-m411-cn5027-010",
        },
    )
    assert len(set(fams.values())) == 3
