"""基于逐页渲染指纹的文档内容身份、修订对识别与内容族聚类（D5、D61、D66、F10、F19、F29）。"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pymupdf

Relation = Literal["identical", "rotated_variant", "revision", "unrelated"]

_PART_NO_RE = re.compile(r"[A-Z]\d{3}-[A-Z0-9]{4,8}-[A-Z0-9]{3}")


@dataclass(frozen=True)
class PageFingerprint:
    """单页的双层视觉指纹：16×16 灰度缩略图 + 100dpi 精确灰度哈希。"""

    page_no: int
    thumb: bytes
    fine_sha256: str


@dataclass(frozen=True)
class DocComparison:
    """两份文档的逐页比对结果。"""

    relation: Relation
    matched_pages: int
    total_pages: int
    shared_ratio: float
    rotated_pages: tuple[int, ...]
    fine_diff_pages: tuple[int, ...]


def _downsample_16x16(samples: bytes, width: int, height: int) -> bytes:
    """把灰度像素矩阵按网格均值下采样到 16×16（256 字节）。"""
    thumb = bytearray(256)
    for gy in range(16):
        y0 = (gy * height) // 16
        y1 = max(y0 + 1, ((gy + 1) * height) // 16)
        for gx in range(16):
            x0 = (gx * width) // 16
            x1 = max(x0 + 1, ((gx + 1) * width) // 16)
            total = 0
            for y in range(y0, y1):
                row_start = y * width + x0
                total += sum(samples[row_start : row_start + (x1 - x0)])
            thumb[gy * 16 + gx] = total // ((y1 - y0) * (x1 - x0))
    return bytes(thumb)


def _rot90(thumb: bytes) -> bytes:
    return bytes(thumb[(15 - x) * 16 + y] for y in range(16) for x in range(16))


def _rotations(thumb: bytes) -> tuple[tuple[int, bytes], ...]:
    r90 = _rot90(thumb)
    r180 = _rot90(r90)
    r270 = _rot90(r180)
    return ((0, thumb), (90, r90), (180, r180), (270, r270))


def _mad(a: bytes, b: bytes) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / 256.0


def page_fingerprints(pdf_bytes: bytes) -> list[PageFingerprint]:
    """提取 PDF 每页的 16×16 灰度指纹与 100dpi 精确像素 SHA-256。"""
    fps: list[PageFingerprint] = []
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        for idx, page in enumerate(doc, start=1):
            pix = page.get_pixmap(dpi=100, colorspace=pymupdf.csGRAY, alpha=False)
            fine = hashlib.sha256(f"{pix.width}x{pix.height}:".encode() + pix.samples).hexdigest()
            thumb = _downsample_16x16(pix.samples, pix.width, pix.height)
            fps.append(PageFingerprint(page_no=idx, thumb=thumb, fine_sha256=fine))
    return fps


def _best_page_match(
    a: PageFingerprint, b: PageFingerprint, tol: float, sum_a: int, sum_b: int
) -> tuple[bool, int, float]:
    """返回 (是否匹配, 最佳旋转角, 缩略图 MAD)。优先 0° 无旋转；利用均值差下界快速剪枝。"""
    if abs(sum_a - sum_b) > tol * 256.0:
        return False, 0, abs(sum_a - sum_b) / 256.0
    mad0 = _mad(a.thumb, b.thumb)
    if mad0 <= tol:
        return True, 0, mad0
    best_deg, best_mad = 0, mad0
    for deg, rot_thumb in _rotations(b.thumb)[1:]:
        mad = _mad(a.thumb, rot_thumb)
        if mad < best_mad:
            best_deg, best_mad = deg, mad
    return best_mad <= tol, best_deg, best_mad


def compare_documents(
    fp_a: list[PageFingerprint],
    fp_b: list[PageFingerprint],
    *,
    tol: float = 2.5,
    min_shared_ratio: float = 0.70,
) -> DocComparison:
    """按逐页双层指纹比较两份文档的关系（identical / rotated_variant / revision / unrelated）。"""
    total = max(len(fp_a), len(fp_b))
    if not fp_a or not fp_b:
        return DocComparison("unrelated", 0, total, 0.0, (), ())

    sums_a = [sum(p.thumb) for p in fp_a]
    sums_b = [sum(p.thumb) for p in fp_b]

    if len(fp_a) == len(fp_b):
        matched_pos = 0
        rotated_pages: list[int] = []
        fine_diff_pages: list[int] = []
        for idx, (a, b) in enumerate(zip(fp_a, fp_b)):
            fine_same = a.fine_sha256 == b.fine_sha256
            if fine_same:
                matched_pos += 1
                continue
            fine_diff_pages.append(a.page_no)
            ok, deg, _ = _best_page_match(a, b, tol, sums_a[idx], sums_b[idx])
            if ok:
                matched_pos += 1
                if deg != 0:
                    rotated_pages.append(a.page_no)

        if matched_pos == len(fp_a):
            if rotated_pages:
                return DocComparison(
                    "rotated_variant", matched_pos, total, 1.0, tuple(rotated_pages), tuple(fine_diff_pages)
                )
            if not fine_diff_pages:
                return DocComparison("identical", matched_pos, total, 1.0, (), ())
            return DocComparison(
                "revision", matched_pos, total, 1.0, (), tuple(fine_diff_pages)
            )

    # 非同页数或存在插页/删页时，按最优页面集合匹配计算重合度。
    used_b: set[int] = set()
    matched = 0
    rotated_set: list[int] = []
    fine_diffs: list[int] = []
    for idx_a, a in enumerate(fp_a):
        best_idx = -1
        best_deg = 0
        best_mad = tol + 1.0
        best_fine_same = False
        for j, b in enumerate(fp_b):
            if j in used_b:
                continue
            if a.fine_sha256 == b.fine_sha256:
                best_idx, best_deg, best_mad, best_fine_same = j, 0, 0.0, True
                break
            ok, deg, mad = _best_page_match(a, b, tol, sums_a[idx_a], sums_b[j])
            if ok and mad < best_mad:
                best_idx, best_deg, best_mad, best_fine_same = j, deg, mad, False
        if best_idx >= 0:
            used_b.add(best_idx)
            matched += 1
            if best_deg != 0:
                rotated_set.append(a.page_no)
            if not best_fine_same:
                fine_diffs.append(a.page_no)

    shared_ratio = matched / total
    if shared_ratio >= min_shared_ratio:
        return DocComparison(
            "revision", matched, total, shared_ratio, tuple(rotated_set), tuple(fine_diffs)
        )
    return DocComparison(
        "unrelated", matched, total, shared_ratio, tuple(rotated_set), tuple(fine_diffs)
    )


def _extract_part_no(text: str) -> str | None:
    match = _PART_NO_RE.search(text)
    return match.group(0).lower() if match else None


def cluster_families(
    docs: dict[str, list[PageFingerprint]],
    *,
    known_families: dict[str, str] | None = None,
    filenames: dict[str, str] | None = None,
    tol: float = 2.5,
    min_shared_ratio: float = 0.70,
) -> dict[str, str]:
    """按文档指纹聚出 content_family_id，保留已知家族 ID（D5、D61、D66）。"""
    keys = sorted(docs)
    parent = {k: k for k in keys}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for i, ka in enumerate(keys):
        for kb in keys[i + 1 :]:
            cmp = compare_documents(
                docs[ka], docs[kb], tol=tol, min_shared_ratio=min_shared_ratio
            )
            if cmp.relation != "unrelated":
                union(ka, kb)

    groups: dict[str, list[str]] = {}
    for k in keys:
        groups.setdefault(find(k), []).append(k)

    known = known_families or {}
    names = filenames or {}
    family_by_key: dict[str, str] = {}
    used_ids: set[str] = set()

    for members in groups.values():
        existing = sorted({known[m] for m in members if m in known})
        if len(existing) > 1:
            raise ValueError(f"不同已知内容族被聚到同一组：{existing} ({members})")
        if existing:
            fam_id = existing[0]
        else:
            part_nos = [p for m in members if (p := _extract_part_no(names.get(m, "")))]
            if part_nos:
                candidate = f"fam-{part_nos[0]}"
            else:
                digest = hashlib.sha256("|".join(sorted(members)).encode()).hexdigest()[:8]
                candidate = f"fam-{digest}"
            fam_id = candidate
            suffix = 2
            while fam_id in used_ids:
                fam_id = f"{candidate}-{suffix}"
                suffix += 1
        used_ids.add(fam_id)
        for m in members:
            family_by_key[m] = fam_id

    return family_by_key


def check_holdout_leakage(manifest_rows: list[dict]) -> list[str]:
    """检查是否有同一 content_family_id 同时出现在 regression 与 holdout（D66）。"""
    sets_by_family: dict[str, dict[str, list[str]]] = {}
    for row in manifest_rows:
        fam = row["content_family_id"]
        bucket = sets_by_family.setdefault(fam, {})
        bucket.setdefault(row["set"], []).append(row.get("label") or row["case_id"])
    errors: list[str] = []
    for fam, by_set in sorted(sets_by_family.items()):
        if "regression" in by_set and "holdout" in by_set:
            errors.append(
                f"{fam}: 同时出现在 regression ({by_set['regression']}) 与 holdout ({by_set['holdout']})"
            )
    return errors


def load_pdf_fingerprints(path: Path) -> list[PageFingerprint]:
    return page_fingerprints(path.read_bytes())


def cached_fingerprints(
    paths_by_sha: dict[str, Path], cache_path: Path | None = None
) -> dict[str, list[PageFingerprint]]:
    """按文件 SHA-256 读取或更新本地指纹缓存，避免重复渲染。"""
    cache: dict[str, list[dict]] = {}
    if cache_path and cache_path.is_file():
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    out: dict[str, list[PageFingerprint]] = {}
    dirty = False
    for sha, path in paths_by_sha.items():
        if sha in cache:
            out[sha] = [
                PageFingerprint(p["page_no"], bytes.fromhex(p["thumb"]), p["fine_sha256"])
                for p in cache[sha]
            ]
        else:
            fps = load_pdf_fingerprints(path)
            out[sha] = fps
            cache[sha] = [
                {"page_no": fp.page_no, "thumb": fp.thumb.hex(), "fine_sha256": fp.fine_sha256}
                for fp in fps
            ]
            dirty = True
    if dirty and cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return out
