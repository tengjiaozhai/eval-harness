"""黄金标注的 schema 与读取（spec §6、D22、D23、D63）。

export_goldens 写入前校验，score 读取时再校验，两边共用这一份规则。

两种状态：
  confirmed     用户本人确认，参与计分。
  needs_review  标注与评测口径有待澄清的冲突，不计分，报告里单列（D21、D69b）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator

VerdictName = Literal["PASS", "FAIL", "INCONCLUSIVE"]
Readability = Literal["readable", "partial", "unreadable"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Defect(_Strict):
    object: str
    reason_code: str | None = None
    detail: str = ""

    @model_validator(mode="after")
    def _object_required(self) -> Defect:
        if not self.object.strip():
            raise ValueError("缺陷对象不能为空")
        return self


class Acceptable(_Strict):
    values: list[VerdictName]
    preferred: VerdictName


class RuleGolden(_Strict):
    annotation_status: Literal["confirmed", "needs_review"]
    mode: Literal["blind", "prefill"]
    spec_basis: str
    applicable: bool
    verdict: VerdictName | None
    acceptable: Acceptable | None = None
    readability: Readability | None
    evidence_conflict: bool = False
    abstain_reason: str | None = None
    defects: list[Defect] = []
    evidence: dict[str, Any] | None = None
    sources: list[str] = []
    notes: str = ""
    confirmed_at: str | None = None
    review_reason: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> RuleGolden:
        if self.annotation_status == "confirmed" and not self.confirmed_at:
            raise ValueError("confirmed 必须有 confirmed_at")
        if self.annotation_status == "needs_review" and not (self.review_reason or "").strip():
            raise ValueError("needs_review 必须写 review_reason")

        if not self.applicable:
            if self.verdict or self.readability or self.defects or self.acceptable or self.evidence_conflict:
                raise ValueError("不适用的规则不应有结论、可读性、缺陷、备选结论或证据冲突")
            return self

        if self.verdict is None or self.readability is None:
            raise ValueError("适用的规则必须有结论和可读性")
        if self.verdict == "FAIL" and not self.defects:
            raise ValueError("结论 FAIL 至少要有一条缺陷")
        if self.verdict != "FAIL" and self.defects:
            raise ValueError("只有 FAIL 才有缺陷清单")
        if self.evidence_conflict != bool((self.abstain_reason or "").strip()):
            raise ValueError("evidence_conflict 与 abstain_reason 必须同时出现")
        if self.verdict == "INCONCLUSIVE" and self.readability == "readable" and not self.evidence_conflict:
            raise ValueError("可读却无法判定，必须声明证据冲突并写明理由（D63）")
        if self.acceptable is not None:
            if self.readability != "partial":
                raise ValueError("备选结论只在可读性为 partial 时允许")
            if self.acceptable.preferred != self.verdict or self.verdict not in self.acceptable.values:
                raise ValueError("acceptable.preferred 必须等于 verdict，且 values 要包含它")
        return self


class CaseGolden(_Strict):
    case_id: str
    file_sha256: str
    content_family_id: str
    pdf_filename: str
    filename_synthetic: bool
    template_id: str
    accepted_at: str
    accepted_at_source: str
    set: str
    revision_of: str | None = None
    rules: dict[str, RuleGolden]


def load_golden(path: Path) -> CaseGolden:
    return CaseGolden.model_validate_json(path.read_text(encoding="utf-8"))


def load_goldens(directory: Path) -> dict[str, CaseGolden]:
    """按 case_id 返回目录下所有 golden；文件名必须等于 case_id。"""
    out: dict[str, CaseGolden] = {}
    for path in sorted(directory.glob("case-*.json")):
        golden = load_golden(path)
        if path.stem != golden.case_id:
            raise ValueError(f"{path.name}: 文件名与 case_id {golden.case_id} 不一致")
        out[golden.case_id] = golden
    return out


def dump_golden(golden: CaseGolden) -> str:
    return json.dumps(golden.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
