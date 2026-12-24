"""纯 Python 透明人机一致率与分歧分析引擎（零 sklearn/scipy 依赖）。

实现指标：
  - Raw Agreement (Po)
  - 3 档无权 Cohen's Kappa 与二元严格/宽松口径 Cohen's Kappa（含 Pe=1 退化告警）
  - Quadratic Weighted Kappa (QWK, K=3 档位 {0, 1, 2})
  - Spearman 秩相关 rho（含并列秩处理）
  - Bad Case Precision / Recall / F1（以 0/1 低分为阳性）
  - unknown / N/A 占比（显式报告，不静默踢出分母）
  - 3x3 混淆矩阵与逐条人机分歧清单
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

LABELS_3 = (0, 1, 2)


def _is_valid_band(val: Any) -> bool:
    return not isinstance(val, bool) and val in LABELS_3


def _raw_agreement(h: list[int], m: list[int]) -> float | None:
    if not h:
        return None
    return round(sum(1 for a, b in zip(h, m) if a == b) / len(h), 4)


def cohens_kappa(h: list[int], m: list[int], classes: tuple[int, ...] | None = None) -> tuple[float | None, str | None]:
    """计算 Cohen's Kappa。当 Pe == 1（单一类别退化）时返回 (None, 'DEGENERATE_MARGINALS')。"""
    n = len(h)
    if n == 0:
        return None, "EMPTY"
    if classes is None:
        classes = tuple(sorted(set(h) | set(m)))
    po = sum(1 for a, b in zip(h, m) if a == b) / n
    ch = Counter(h)
    cm = Counter(m)
    pe = sum((ch[c] / n) * (cm[c] / n) for c in classes)
    if abs(1.0 - pe) < 1e-12:
        return None, "DEGENERATE_MARGINALS"
    return round((po - pe) / (1.0 - pe), 4), None


def quadratic_weighted_kappa(h: list[int], m: list[int], k: int = 3) -> tuple[float | None, str | None]:
    """计算有序档位 {0..k-1} 的二次加权 Kappa (QWK)。"""
    n = len(h)
    if n == 0:
        return None, "EMPTY"
    obs = [[0] * k for _ in range(k)]
    ch = [0] * k
    cm = [0] * k
    for a, b in zip(h, m):
        obs[a][b] += 1
        ch[a] += 1
        cm[b] += 1
    denom_w = (k - 1) ** 2
    num = 0.0
    den = 0.0
    for i in range(k):
        for j in range(k):
            w = ((i - j) ** 2) / denom_w
            expected = (ch[i] * cm[j]) / n
            num += w * obs[i][j]
            den += w * expected
    if abs(den) < 1e-12:
        return None, "DEGENERATE_MARGINALS"
    return round(1.0 - (num / den), 4), None


def _average_ranks(values: list[float]) -> list[float]:
    n = len(values)
    order = sorted(range(n), key=lambda idx: values[idx])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        for p in range(i, j + 1):
            ranks[order[p]] = avg_rank
        i = j + 1
    return ranks


def spearman_rho(h: list[float], m: list[float]) -> float | None:
    """计算含并列秩修正的 Spearman 相关系数。"""
    n = len(h)
    if n < 2:
        return None
    rh = _average_ranks(h)
    rm = _average_ranks(m)
    mh = sum(rh) / n
    mm = sum(rm) / n
    cov = sum((a - mh) * (b - mm) for a, b in zip(rh, rm))
    vh = sum((a - mh) ** 2 for a in rh)
    vm = sum((b - mm) ** 2 for b in rm)
    if vh < 1e-12 or vm < 1e-12:
        return None
    return round(cov / math.sqrt(vh * vm), 4)


def _bad_case_prf(h: list[int], m: list[int], *, positive_max: int = 1) -> dict[str, Any]:
    """以低分（<= positive_max，默认 0/1）为阳性计算 P/R/F1。"""
    tp = sum(1 for a, b in zip(h, m) if a <= positive_max and b <= positive_max)
    fp = sum(1 for a, b in zip(h, m) if a > positive_max and b <= positive_max)
    fn = sum(1 for a, b in zip(h, m) if a <= positive_max and b > positive_max)
    tn = sum(1 for a, b in zip(h, m) if a > positive_max and b > positive_max)
    prec = round(tp / (tp + fp), 4) if (tp + fp) else None
    rec = round(tp / (tp + fn), 4) if (tp + fn) else None
    f1 = round(2 * prec * rec / (prec + rec), 4) if (prec is not None and rec is not None and (prec + rec) > 0) else None
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": prec, "recall": rec, "f1": f1}


def confusion_matrix_3x3(h: list[int], m: list[int]) -> list[list[int]]:
    mat = [[0, 0, 0], [0, 0, 0], [0, 0, 0]]
    for a, b in zip(h, m):
        mat[a][b] += 1
    return mat


def evaluate_alignment(
    human_labels: dict[str, dict[str, Any]],
    machine_labels: dict[str, dict[str, Any]],
    dimensions: tuple[str, ...],
    *,
    messages: dict[str, str] | None = None,
) -> dict[str, Any]:
    """按维度计算完整人机一致率、混淆矩阵与逐条分歧清单。"""
    shared_ids = sorted(set(human_labels) & set(machine_labels))
    by_dim: dict[str, Any] = {}
    disagreements: list[dict[str, Any]] = []

    for dim in dimensions:
        h_valid: list[int] = []
        m_valid: list[int] = []
        h_unk = 0
        m_na = 0
        both_unk = 0
        pair_details: list[dict[str, Any]] = []

        for sid in shared_ids:
            h_entry = human_labels[sid].get(dim) or {}
            m_entry = machine_labels[sid].get(dim) or {}
            hs = h_entry.get("score")
            ms = m_entry.get("score")
            h_is_num = _is_valid_band(hs)
            m_is_num = _is_valid_band(ms)
            if not h_is_num and not m_is_num:
                both_unk += 1
                h_unk += 1
                m_na += 1
                continue
            if not h_is_num:
                h_unk += 1
                pair_details.append({"sample_id": sid, "dim": dim, "human": hs, "machine": ms, "kind": "human_unk_only", "h_note": h_entry.get("note", ""), "m_reason": m_entry.get("reason", "")})
                continue
            if not m_is_num:
                m_na += 1
                pair_details.append({"sample_id": sid, "dim": dim, "human": hs, "machine": ms, "kind": "machine_na_only", "h_note": h_entry.get("note", ""), "m_reason": m_entry.get("reason", "")})
                continue

            hi, mi = int(hs), int(ms)
            h_valid.append(hi)
            m_valid.append(mi)
            if hi != mi:
                kind = "judge_stricter" if mi < hi else "judge_looser"
                disagreements.append({
                    "sample_id": sid,
                    "dimension": dim,
                    "human": hi,
                    "machine": mi,
                    "kind": kind,
                    "message": (messages or {}).get(sid, ""),
                    "human_note": h_entry.get("note", ""),
                    "machine_reason": m_entry.get("reason", ""),
                })

        # 二元严格口径：2 -> 1 (PASS), {0, 1} -> 0 (NOT PASS)
        hb_strict = [1 if x == 2 else 0 for x in h_valid]
        mb_strict = [1 if x == 2 else 0 for x in m_valid]
        # 二元宽松口径：{1, 2} -> 1, 0 -> 0
        hb_loose = [1 if x >= 1 else 0 for x in h_valid]
        mb_loose = [1 if x >= 1 else 0 for x in m_valid]

        k3, k3_warn = cohens_kappa(h_valid, m_valid, LABELS_3)
        kb_s, kbs_warn = cohens_kappa(hb_strict, mb_strict, (0, 1))
        kb_l, kbl_warn = cohens_kappa(hb_loose, mb_loose, (0, 1))
        qwk, qwk_warn = quadratic_weighted_kappa(h_valid, m_valid, 3)

        by_dim[dim] = {
            "total_items": len(shared_ids),
            "paired_n": len(h_valid),
            "human_unknown_count": h_unk,
            "machine_na_count": m_na,
            "both_unknown_count": both_unk,
            "human_unknown_rate": round(h_unk / max(1, len(shared_ids)), 4),
            "machine_na_rate": round(m_na / max(1, len(shared_ids)), 4),
            "raw_agreement_3": _raw_agreement(h_valid, m_valid),
            "raw_agreement_binary_strict": _raw_agreement(hb_strict, mb_strict),
            "kappa_3": k3,
            "kappa_3_warn": k3_warn,
            "kappa_binary_strict": kb_s,
            "kappa_binary_strict_warn": kbs_warn,
            "kappa_binary_loose": kb_l,
            "kappa_binary_loose_warn": kbl_warn,
            "qwk": qwk,
            "qwk_warn": qwk_warn,
            "spearman_rho": spearman_rho([float(x) for x in h_valid], [float(x) for x in m_valid]),
            "bad_case_prf": _bad_case_prf(h_valid, m_valid, positive_max=1),
            "confusion_3x3": confusion_matrix_3x3(h_valid, m_valid),
            "unmatched_pairs": pair_details,
        }

    # 汇总均值（仅对有值的维度求平均）。
    def _mean_field(field: str) -> float | None:
        vals = [d[field] for d in by_dim.values() if d[field] is not None]
        return round(sum(vals) / len(vals), 4) if vals else None

    return {
        "shared_items": len(shared_ids),
        "dimensions": by_dim,
        "macro": {
            "raw_agreement_3": _mean_field("raw_agreement_3"),
            "kappa_binary_strict": _mean_field("kappa_binary_strict"),
            "qwk": _mean_field("qwk"),
            "spearman_rho": _mean_field("spearman_rho"),
        },
        "disagreements": disagreements,
    }
