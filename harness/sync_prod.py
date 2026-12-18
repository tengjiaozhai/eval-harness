"""从生产存储目录与历史库只读同步本地缺失 PDF 并按内容族分集（D26、D29–D31、D66）。

凭据绝不写入本仓库：SSH 密码通过环境变量 `SSHPASS`（配合 `sshpass -e`）或免密密钥提供，
数据库连接复用 `letter_auto.v2.history._db_config()` 并显式开启 `SET SESSION TRANSACTION READ ONLY`。

用法：
  .venv/bin/python -B -m harness.sync_prod           # 干跑：下载到 staging、去重、恢复文件名与分集预览
  .venv/bin/python -B -m harness.sync_prod --apply   # 拷贝去重后的新文档到 Regression/Holdout Set
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pymupdf

from harness.field_reports import FIELD_REPORT_CASE_SPECS, RETIRED_HOLDOUT_SPECS
from harness.identity import (
    PageFingerprint,
    cached_fingerprints,
    cluster_families,
    compare_documents,
    page_fingerprints,
)

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT.parent / "承认书智能检测-资料"
DEFAULT_HOST = "172.22.22.123"
DEFAULT_USER = "root"
DEFAULT_REMOTE_DIR = "/usr/local/src/letter-auto/.local/v2-storage"

_PART_NO_RE = re.compile(r"[A-Z]\d{3}-[A-Z0-9]{4,8}-[A-Z0-9]{3}")
_COVER_DATE_RE = re.compile(
    r"(?:DATE|日期)\s*[:：]?\s*(\d{4}[./-]\d{1,2}[./-]\d{1,2}|\d{8})",
    re.IGNORECASE,
)


def _ssh_prefix() -> list[str]:
    return ["sshpass", "-e"] if os.environ.get("SSHPASS") else []


def list_remote_pdfs(host: str, user: str, remote_dir: str) -> list[dict[str, Any]]:
    """通过只读 SSH 列出远程存储目录内全部 PDF 的文件名、SHA-256、大小与 mtime。"""
    remote_py = (
        "import hashlib, json, pathlib\n"
        f"root = pathlib.Path({remote_dir!r})\n"
        "rows = []\n"
        "for p in sorted(root.glob('*.pdf')):\n"
        "    st = p.stat()\n"
        "    h = hashlib.sha256(p.read_bytes()).hexdigest()\n"
        "    rows.append({'name': p.name, 'sha256': h, 'size': st.st_size, 'mtime': st.st_mtime})\n"
        "print(json.dumps(rows))\n"
    )
    cmd = [
        *_ssh_prefix(),
        "ssh",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "ConnectTimeout=10",
        f"{user}@{host}",
        "python3",
        "-",
    ]
    out = subprocess.run(cmd, input=remote_py, capture_output=True, text=True, timeout=60, check=True)
    return json.loads(out.stdout)


def stage_remote_pdfs(
    host: str, user: str, remote_dir: str, filenames: list[str], staging_dir: Path
) -> dict[str, Path]:
    """用单次只读 tar 流式拉取远程选定文件到本地 staging 目录。"""
    staging_dir.mkdir(parents=True, exist_ok=True)
    needed = [name for name in filenames if not (staging_dir / name).is_file()]
    if needed:
        cmd = [
            *_ssh_prefix(),
            "ssh",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "ConnectTimeout=10",
            f"{user}@{host}",
            "tar",
            "-cf",
            "-",
            "-C",
            remote_dir,
            "-T",
            "-",
        ]
        proc = subprocess.run(
            cmd,
            input="\n".join(needed).encode("utf-8"),
            capture_output=True,
            timeout=180,
            check=True,
        )
        tar_extract = subprocess.run(
            ["tar", "-xf", "-", "-C", str(staging_dir)],
            input=proc.stdout,
            capture_output=True,
            timeout=60,
            check=True,
        )
        _ = tar_extract
    return {name: staging_dir / name for name in filenames if (staging_dir / name).is_file()}


def _parse_iso_epoch(ts: Any) -> float | None:
    if ts is None:
        return None
    if isinstance(ts, datetime):
        dt = ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)
        return dt.timestamp()
    text = str(ts).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.timestamp()
    except ValueError:
        return None


def query_prod_history_readonly() -> list[dict[str, Any]]:
    """从生产 letter_inspections 只读拉取文件名、模板与起止时间（D30、D54）。"""
    import pymysql
    from letter_auto.v2.history import _db_config

    cfg = _db_config()
    if not cfg:
        return []
    conn = pymysql.connect(
        host=cfg["host"],
        port=cfg["port"],
        user=cfg["user"],
        password=cfg["password"],
        database=cfg["database"],
        connect_timeout=10,
        charset="utf8mb4",
        autocommit=True,
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION TRANSACTION READ ONLY")
            cur.execute(
                f"SELECT id, filename, template_id, started_at, status FROM `{cfg['table']}` ORDER BY id"
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return [
        {
            "id": int(r[0]),
            "filename": str(r[1]),
            "template_id": str(r[2]),
            "started_at": str(r[3]),
            "started_epoch": _parse_iso_epoch(r[3]),
            "status": str(r[4]),
        }
        for r in rows
    ]


def load_exposed_part_numbers(
    mining_path: Path | None = None, reports_dir: Path | None = None
) -> set[str]:
    """收集挖掘记录与现场问题记录中出现过的料号。"""
    exposed: set[str] = set()
    m_path = mining_path or (ROOT / "mining/merged.jsonl")
    if m_path.is_file():
        for line in m_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            for field in ("document", "_doc", "symptom"):
                exposed.update(_PART_NO_RE.findall(str(item.get(field) or "")))
    r_dir = reports_dir or (ROOT / "field-reports")
    if r_dir.is_dir():
        for md in r_dir.glob("20*.md"):
            exposed.update(_PART_NO_RE.findall(md.read_text(encoding="utf-8")))
    return exposed


def extract_cover_hints(pdf_bytes: bytes) -> tuple[str | None, str | None]:
    """从前 3 页提取 Tinno 料号与封面日期字符串。"""
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        pages_text = [doc[i].get_text() for i in range(min(3, len(doc)))]
    joined = "\n".join(pages_text)
    part_match = _PART_NO_RE.search(joined)
    date_match = _COVER_DATE_RE.search(pages_text[0] if pages_text else "")
    cover_date = None
    if date_match:
        raw = date_match.group(1).replace(".", "-").replace("/", "-")
        if len(raw) == 8 and raw.isdigit():
            cover_date = f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"
        else:
            parts = raw.split("-")
            if len(parts) == 3:
                cover_date = f"{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
    return (part_match.group(0) if part_match else None), cover_date


def recover_filename(
    part_no: str | None,
    sha256: str,
    mtimes: list[float],
    db_rows: list[dict[str, Any]],
) -> tuple[str, bool, str]:
    """按 D30 恢复原始文件名或生成合成文件名，返回 (filename, synthetic, match_reason)。"""
    if part_no:
        part_rows = [r for r in db_rows if part_no in r["filename"]]
        near_names = sorted(
            {
                r["filename"]
                for r in part_rows
                if r.get("started_epoch") is not None
                and any(abs(r["started_epoch"] - mt) <= 7200 for mt in mtimes)
            }
        )
        if len(near_names) == 1:
            return near_names[0], False, "part_no+mtime"
        all_names = sorted({r["filename"] for r in part_rows})
        if len(all_names) == 1:
            return all_names[0], False, "unique_part_no"
        return f"{part_no}_prod_{sha256[:8]}.pdf", True, "synthetic_part_no"

    near_scanned = sorted(
        {
            r["filename"]
            for r in db_rows
            if r.get("started_epoch") is not None
            and any(abs(r["started_epoch"] - mt) <= 60 for mt in mtimes)
        }
    )
    if len(near_scanned) == 1:
        return near_scanned[0], False, "scanned_mtime"
    return f"prod_{sha256[:8]}.pdf", True, "synthetic_scanned"


def known_local_families(data_dir: Path) -> dict[str, str]:
    """加载已知文档（P0 切片 + 现场问题 + 退役 Holdout）的 sha256 -> content_family_id 映射。"""
    known: dict[str, str] = {}
    slice_map = {
        "Regression Set/M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf": "fam-m109-cnq403-010",
        "Regression Set/M109-CNQ403-010 AE804A 光辉版前壳承认书(2).pdf": "fam-m109-cnq403-010",
        "Regression Set/M715-CQZ000-012.pdf": "fam-m715-cqz000-012",
        "Holdout Set/M715-CQZ000-012(1).pdf": "fam-m715-cqz000-012",
        "Regression Set/N706-CRJ000-000 U502BF  V1.0 当代.pdf": "fam-n706-crj000-000",
    }
    for rel, fam in slice_map.items():
        p = data_dir / rel
        if p.is_file():
            known[hashlib.sha256(p.read_bytes()).hexdigest()] = fam
    for spec in FIELD_REPORT_CASE_SPECS:
        p = data_dir / spec.rel_path
        if p.is_file():
            known[hashlib.sha256(p.read_bytes()).hexdigest()] = spec.content_family_id
    for spec, _ in RETIRED_HOLDOUT_SPECS:
        p = data_dir / spec.rel_path
        if p.is_file():
            known[hashlib.sha256(p.read_bytes()).hexdigest()] = spec.content_family_id
    return known


def _unique_dest(dest_dir: Path, filename: str, sha256: str) -> Path:
    candidate = dest_dir / filename
    if not candidate.exists():
        return candidate
    if hashlib.sha256(candidate.read_bytes()).hexdigest() == sha256:
        return candidate
    stem = candidate.stem
    return dest_dir / f"{stem}_{sha256[:8]}.pdf"


def plan_sync(
    *,
    local_paths: list[Path],
    staged_entries: list[dict[str, Any]],
    db_rows: list[dict[str, Any]],
    exposed_parts: set[str],
    known_families: dict[str, str],
    cache_path: Path | None = None,
) -> dict[str, Any]:
    """纯规划逻辑：指纹去重、原名恢复、内容族聚类与 Regression/Holdout 分集（不写资料目录）。"""
    local_by_sha: dict[str, Path] = {}
    local_set_by_sha: dict[str, str] = {}
    local_names_by_sha: dict[str, str] = {}
    for p in local_paths:
        sha = hashlib.sha256(p.read_bytes()).hexdigest()
        local_by_sha[sha] = p
        local_set_by_sha[sha] = "holdout" if p.parent.name == "Holdout Set" else "regression"
        local_names_by_sha[sha] = p.name

    all_paths_for_cache = dict(local_by_sha)
    staged_meta: list[dict[str, Any]] = []
    corrupt: list[dict[str, Any]] = []

    for entry in staged_entries:
        path = Path(entry["local_path"])
        raw = path.read_bytes()
        sha = entry["sha256"]
        try:
            part_no, cover_date = extract_cover_hints(raw)
            if cache_path is None:
                _ = page_fingerprints(raw)
        except Exception as exc:  # noqa: BLE001 — 损坏 PDF 只记录跳过
            corrupt.append({"sha256": sha, "remote_names": entry["remote_names"], "error": str(exc)})
            continue
        all_paths_for_cache[sha] = path
        staged_meta.append({**entry, "part_no": part_no, "cover_date": cover_date})

    all_cached = cached_fingerprints(all_paths_for_cache, cache_path)
    local_fps = {sha: all_cached[sha] for sha in local_by_sha}
    staged_valid: list[dict[str, Any]] = []
    for item in staged_meta:
        sha = item["sha256"]
        if sha not in all_cached:
            try:
                all_cached[sha] = page_fingerprints(Path(item["local_path"]).read_bytes())
            except Exception as exc:  # noqa: BLE001
                corrupt.append({"sha256": sha, "remote_names": item["remote_names"], "error": str(exc)})
                continue
        staged_valid.append({**item, "fp": all_cached[sha]})
    kept: list[dict[str, Any]] = []
    skipped_identical: list[dict[str, Any]] = []
    kept_fps: dict[str, list[PageFingerprint]] = {}

    for item in staged_valid:
        sha = item["sha256"]
        fp = item["fp"]
        identical_to = None
        for lsha, lfp in local_fps.items():
            if compare_documents(fp, lfp).relation == "identical":
                identical_to = local_names_by_sha[lsha]
                break
        if identical_to is None:
            for ksha, kfp in kept_fps.items():
                if compare_documents(fp, kfp).relation == "identical":
                    identical_to = f"staged:{ksha[:12]}"
                    break
        if identical_to is not None:
            skipped_identical.append(
                {"sha256": sha, "remote_names": item["remote_names"], "identical_to": identical_to}
            )
            continue
        kept.append(item)
        kept_fps[sha] = fp

    # 仅保留真实文件名用于命名 cluster
    recovered_names: dict[str, str] = {}
    for item in kept:
        fname, synthetic, reason = recover_filename(
            item["part_no"], item["sha256"], item["mtimes"], db_rows
        )
        item["recovered_filename"] = fname
        item["filename_synthetic"] = synthetic
        item["filename_match_reason"] = reason
        recovered_names[item["sha256"]] = fname

    all_fps = {**local_fps, **kept_fps}
    all_names = {**local_names_by_sha, **recovered_names}
    families = cluster_families(all_fps, known_families=known_families, filenames=all_names)

    # 统计每个 filename 在生产库中的检测次数
    prod_counts: dict[str, int] = {}
    for r in db_rows:
        prod_counts[r["filename"]] = prod_counts.get(r["filename"], 0) + 1

    # 同族暴露度聚合（D29、D66）
    family_members: dict[str, list[str]] = {}
    for sha, fam in families.items():
        family_members.setdefault(fam, []).append(sha)

    exposed_families: set[str] = set()
    for fam, members in family_members.items():
        for sha in members:
            name = all_names[sha]
            parts_in_name = set(_PART_NO_RE.findall(name))
            # 只对在 Regression Set 目录（且非已标记 Holdout）或生产/挖掘暴露的族标为 exposed
            if (
                (sha in local_set_by_sha and local_set_by_sha[sha] == "regression")
                or (
                    fam in set(known_families.values())
                    and any(local_set_by_sha.get(m) == "regression" for m in members)
                )
                or (parts_in_name & exposed_parts)
                or prod_counts.get(name, 0) > 3
            ):
                exposed_families.add(fam)

    for item in kept:
        fam = families[item["sha256"]]
        item["content_family_id"] = fam
        item["target_set"] = "regression" if fam in exposed_families else "holdout"
        item["prod_count"] = prod_counts.get(item["recovered_filename"], 0)
        item.pop("fp", None)

    return {
        "local_count": len(local_by_sha),
        "staged_valid_count": len(staged_valid),
        "corrupt": corrupt,
        "skipped_identical": skipped_identical,
        "kept": kept,
        "exposed_families_count": len(exposed_families),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--user", default=DEFAULT_USER)
    parser.add_argument("--remote-dir", default=DEFAULT_REMOTE_DIR)
    parser.add_argument("--data-dir", type=Path, default=DATA)
    parser.add_argument("--staging-dir", type=Path, default=ROOT / "mining/prod_staging")
    parser.add_argument("--report-out", type=Path, default=ROOT / "mining/prod_sync_report.json")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)

    local_paths = sorted(
        list((args.data_dir / "Regression Set").glob("*.pdf"))
        + list((args.data_dir / "Holdout Set").glob("*.pdf"))
    )
    local_shas = {hashlib.sha256(p.read_bytes()).hexdigest() for p in local_paths}

    remote_rows = list_remote_pdfs(args.host, args.user, args.remote_dir)
    by_sha: dict[str, dict[str, Any]] = {}
    for row in remote_rows:
        sha = row["sha256"]
        if sha in local_shas:
            continue
        bucket = by_sha.setdefault(
            sha, {"sha256": sha, "remote_names": [], "mtimes": [], "primary_name": row["name"]}
        )
        bucket["remote_names"].append(row["name"])
        bucket["mtimes"].append(float(row["mtime"]))

    needed_names = [v["primary_name"] for v in by_sha.values()]
    staged_map = stage_remote_pdfs(
        args.host, args.user, args.remote_dir, needed_names, args.staging_dir
    )
    staged_entries = [
        {**v, "local_path": str(staged_map[v["primary_name"]])}
        for v in by_sha.values()
        if v["primary_name"] in staged_map
    ]

    db_rows = query_prod_history_readonly()
    plan = plan_sync(
        local_paths=local_paths,
        staged_entries=staged_entries,
        db_rows=db_rows,
        exposed_parts=load_exposed_part_numbers(),
        known_families=known_local_families(args.data_dir),
        cache_path=ROOT / "mining/fp_cache.json",
    )
    plan["remote_total_files"] = len(remote_rows)
    plan["remote_unique_shas_not_in_local_bytes"] = len(by_sha)

    if args.apply:
        copied: list[dict[str, str]] = []
        for item in plan["kept"]:
            dest_dir = args.data_dir / (
                "Regression Set" if item["target_set"] == "regression" else "Holdout Set"
            )
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = _unique_dest(dest_dir, item["recovered_filename"], item["sha256"])
            shutil.copy2(item["local_path"], dest)
            item["copied_to"] = str(dest.relative_to(args.data_dir.parent))
            copied.append({"sha256": item["sha256"], "dest": item["copied_to"]})
        plan["applied_copies"] = copied

    args.report_out.parent.mkdir(parents=True, exist_ok=True)
    args.report_out.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    reg = sum(1 for k in plan["kept"] if k["target_set"] == "regression")
    hold = sum(1 for k in plan["kept"] if k["target_set"] == "holdout")
    print(
        f"远程 {plan['remote_total_files']} 份 -> 字节去重且本地无同 sha {len(by_sha)} 份 -> "
        f"损坏跳过 {len(plan['corrupt'])} 份 -> 视觉一致跳过 {len(plan['skipped_identical'])} 份 -> "
        f"净增 {len(plan['kept'])} 份（Regression {reg} / Holdout {hold}）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
