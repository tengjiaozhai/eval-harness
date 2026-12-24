"""确定性脱敏器与 16 种 evidence.type 精简摘要提取器。

原则：
1. 同一条样本内，message 与 evidence_summary 共享同一映射表，保持一致性核对逻辑不变；
2. 不发送原始 PDF、完整 Evidence JSON、bbox 坐标、base64 或真实文件名；
3. find_pii_leaks() 供构建脚本与单测静态拦截漏网敏感信息。
"""

from __future__ import annotations

import re
from typing import Any

MAX_SUMMARY_LEN = 1200

# 按 rule_id 区分文档级与页级，供 actionability 负向约束使用。
DOC_LEVEL_RULES = frozenset({
    "FILE_PART_NUMBER",
    "TEMPLATE_SHEET_PAGE_PARITY",
    "CTQ_SECTION_PRESENT",
})

# 已知客户 / 供应商 / 机构名称（长词优先，避免部分替换留尾巴）。
_KNOWN_CLIENT_NAMES = (
    "Tinno",
    "tinno",
    "TINNO",
    "天珑",
)

_KNOWN_VENDOR_NAMES = (
    "深圳市友荣新材科技有限公司",
    "广东风华新能源股份有限公司",
    "友荣新材",
    "和鸣威",
    "意志强",
    "长讯",
    "康烨",
    "晨力",
    "松井",
    "广正",
    "中塑",
    "创泰",
    "风华",
    "国巨",
    "和润",
    "SGS",
)

# 已知内部项目代号（如 N280A / N280B / N290A / AE804A / T727A / N235A / V552 / X1103）。
_PROJECT_CODE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:N280[AB]?|N290[AB]?|N235A?|AE804A?|T727A?|V552|X1103)(?![A-Za-z0-9])"
)

# 标准 / 截断 / 非标料号（例如 M109-CNQ400-000、M411-CS7030-00、N205-CSA000-N280B）。
_PART_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9])[A-Z]\d{3}-[A-Z0-9]{4,8}(?:-[A-Z0-9]{1,6})?(?![A-Za-z0-9])"
)

# 泛化中文公司全称。
_COMPANY_RE = re.compile(
    r"[\u4e00-\u9fa5]{2,14}(?:股份有限公司|有限责任公司|科技有限公司|电子科技有限公司|新材科技有限公司|有限公司)"
)

# 报告编号（如 SHAEC25030900321）。
_REPORT_NO_RE = re.compile(r"(?<![A-Za-z0-9])[A-Z]{3,8}\d{9,14}(?![A-Za-z0-9])")

# 图纸标题编码（如 TN-FR-AE804- 或 TN-A77-XXXX）。
_DRAWING_CODE_RE = re.compile(r"\bTN-[A-Z0-9]+-[A-Z0-9]+")

# 文件名（.pdf）。
_PDF_FILENAME_RE = re.compile(r"[^\s；;，,：:=「」\"'（）()<>]+?\.pdf", re.IGNORECASE)

# 检测绝对路径与 base64 图片头。
_ABS_PATH_RE = re.compile(r"(?:/Users/|/Volumes/|/usr/|/tmp/|/var/)[A-Za-z0-9._/\-\u4e00-\u9fa5]+")

# 静态隐私检查里不允许残留的字面词。
_FORBIDDEN_LITERALS = (
    "天珑",
    "tinno",
    "长讯",
    "康烨",
    "和鸣威",
    "晨力",
    "松井",
    "广正",
    "中塑",
    "创泰",
    "友荣新材",
    "风华",
    "国巨",
    "和润",
    "意志强",
    "sgs",
    "n280a",
    "n280b",
    "n290a",
    "n235a",
    "ae804",
    "t727a",
    "v552",
    "x1103",
)

# 匹配非脱敏的 .pdf 文件名（允许 INVALID_FILE_01.pdf / SAMPLE_FILE_01.pdf）。
_ALLOWED_PDF_RE = re.compile(r"^(?:INVALID_FILE|SAMPLE_FILE)_\d{2}\.pdf$")

# 匹配非脱敏的料号 / 路径 / 报告编号 / 公司名。
_RAW_PART_RE = re.compile(
    r"(?<![A-Za-z0-9])(?!PART_\d{2}\b|PROJ_\d{2}\b|REP_\d{2}\b)[A-Z]\d{3}-[A-Z0-9]{4,8}(?:-[A-Z0-9]{1,6})?(?![A-Za-z0-9])"
)
_RAW_STD_PN_HINT_RE = re.compile(r"\bPART_\d{2}\b")


def rule_scope(rule_id: str) -> str:
    return "doc_level" if rule_id in DOC_LEVEL_RULES else "page_level"


def _truncate(text: str, limit: int = MAX_SUMMARY_LEN) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    if len(cleaned) <= limit:
        return cleaned
    marker = " ...[truncated]"
    return cleaned[: max(0, limit - len(marker))].rstrip() + marker


class Sanitizer:
    """单条样本作用域内的确定性脱敏器。"""

    def __init__(self) -> None:
        self._parts: dict[str, str] = {}
        self._vendors: dict[str, str] = {}
        self._projects: dict[str, str] = {}
        self._files: dict[str, str] = {}
        self._reports: dict[str, str] = {}
        self._dwg_codes: dict[str, str] = {}

    def _map_token(self, table: dict[str, str], raw: str, prefix: str, suffix: str = "") -> str:
        key = raw.strip()
        if key not in table:
            table[key] = f"{prefix}_{len(table) + 1:02d}{suffix}"
        return table[key]

    def _replace_filename(self, match: re.Match[str]) -> str:
        raw = match.group(0)
        if _ALLOWED_PDF_RE.match(raw):
            return raw
        # 若原文件名符合标准料号形态，保留可区分前缀提示（供 FILE_PART_NUMBER 判断）。
        prefix = "SAMPLE_FILE" if re.search(r"[A-Z]\d{3}-[A-Z0-9]{4,8}-\d{3}", raw) else "INVALID_FILE"
        return self._map_token(self._files, raw, prefix, ".pdf")

    def sanitize_text(self, text: Any) -> str:
        if text is None:
            return ""
        s = str(text)
        if not s:
            return ""

        # 1. 先替换文件名（防止料号替换拆碎带空格/非标料号的文件名）。
        s = _PDF_FILENAME_RE.sub(self._replace_filename, s)
        # 兜底处理含单个空格的 .pdf 文件名（如 "PART 某中文承认书.pdf"）。
        s = re.sub(
            r"(?:[A-Z]\d{3}-[A-Z0-9-]+[\s_][^\s；;，,：:「」\"'（）()<>]+?\.pdf)",
            self._replace_filename,
            s,
        )

        # 2. 路径脱敏。
        s = _ABS_PATH_RE.sub("<LOCAL_PATH>", s)

        # 3. 报告号与图纸编码。
        s = _REPORT_NO_RE.sub(lambda m: self._map_token(self._reports, m.group(0), "REP"), s)
        s = _DRAWING_CODE_RE.sub(lambda m: self._map_token(self._dwg_codes, m.group(0), "DWG"), s)

        # 4. 料号（同条样本内保持一致占位符）。
        s = _PART_NUMBER_RE.sub(lambda m: self._map_token(self._parts, m.group(0), "PART"), s)

        # 5. 项目代号。
        s = _PROJECT_CODE_RE.sub(lambda m: self._map_token(self._projects, m.group(0), "PROJ"), s)

        # 6. 客户名称（统一替换为 CLIENT_A，保留「CLIENT_A料号」可读性）。
        for name in _KNOWN_CLIENT_NAMES:
            if name in s:
                s = s.replace(name, "CLIENT_A")

        # 7. 已知供应商与泛化公司全称。
        for name in _KNOWN_VENDOR_NAMES:
            if name in s:
                token = self._map_token(self._vendors, name, "VENDOR")
                s = s.replace(name, token)
        s = _COMPANY_RE.sub(lambda m: self._map_token(self._vendors, m.group(0), "VENDOR"), s)

        return s


def _summarize_bom(data: dict[str, Any]) -> str:
    pages = data.get("pages") or []
    mat_page = data.get("material_page")
    parts = [
        f"BOM找到={data.get('found')}，BOM页={pages}，有厂商列={data.get('has_manufacturer_column')}，不可读={data.get('unreadable')}",
        f"材料表找到={data.get('material_found')}，材料表页={mat_page}，结构恢复={data.get('material_table_recovered')}",
    ]
    bom_items = []
    for item in (data.get("items") or [])[:12]:
        name = re.sub(r"\s+", " ", str(item.get("material_name") or "")).strip()
        mfr = str(item.get("manufacturer") or "").strip()
        page = item.get("page")
        if name:
            bom_items.append(f"p{page}:{name}" + (f"({mfr})" if mfr else ""))
    if bom_items:
        parts.append("BOM条目(部分)=" + "、".join(bom_items))
    mat_rows = []
    for row in (data.get("material_rows") or [])[:12]:
        name = re.sub(r"\s+", " ", str(row.get("material_name") or "")).strip()
        sup = str(row.get("supplier") or "").strip()
        rno = row.get("row_label") or row.get("row")
        page = row.get("page")
        if name or sup:
            mat_rows.append(f"第{page}页行{rno}:{name}" + (f"({sup})" if sup else ""))
    if mat_rows:
        parts.append("材料表行(部分)=" + "、".join(mat_rows))
    if data.get("uncertainty_reason"):
        parts.append(f"不确定原因={data['uncertainty_reason']}")
    return "；".join(parts)


def _summarize_color_drawing(data: dict[str, Any]) -> str:
    exp = [str(x.get("color") or "") for x in (data.get("expected_colors") or []) if x.get("color")]
    obs = [str(x) for x in (data.get("observed_colors") or []) if x]
    return (
        f"页={data.get('page_no')}；颜色列存在={data.get('color_column_present')}，"
        f"颜色值缺失={data.get('color_value_missing')}；"
        f"颜色列值={exp}；图纸标题={data.get('drawing_title')}；"
        f"标题栏颜色={data.get('title_color')}；视觉观察颜色={obs}"
    )


def _summarize_cover_identity(data: dict[str, Any]) -> str:
    return (
        f"封面页={data.get('cover_page')}；观察表单号={data.get('observed_form_id')}；"
        f"观察版本={data.get('observed_version')}；来源={data.get('producer')}；"
        f"不确定原因={data.get('uncertainty_reason')}"
    )


def _summarize_cpk_integrity(data: dict[str, Any]) -> str:
    issues = []
    for item in (data.get("issues") or [])[:10]:
        issues.append(
            f"第{item.get('page_no')}页({item.get('cavity')})尺寸{item.get('dimension_id')} "
            f"{item.get('row_label')}:{item.get('issue_kind')}={item.get('raw_value')!r}"
        )
    return (
        f"报告页={data.get('report_pages')}；检查列数={data.get('checked_column_count')}；"
        f"无表页={data.get('pages_without_table')}；无汇总页={data.get('pages_without_summary')}；"
        f"异常({len(data.get('issues') or [])})=" + "；".join(issues)
    )


def _summarize_cpk_validation(data: dict[str, Any]) -> str:
    unmatched = (data.get("unmatched_dimensions") or [])[:8]
    matched = (data.get("matched_dimensions") or [])[:8]
    return (
        f"重点标记检出={data.get('marks_found')}；标记尺寸={data.get('marked_dimensions')}；"
        f"CPK报告找到={data.get('cpk_report_found')}；CPK页={data.get('cpk_report_pages')}；"
        f"表格提取={data.get('cpk_table_extracted')}；阈值={data.get('threshold')}；"
        f"匹配={matched}；未匹配={unmatched}"
    )


def _summarize_ctq_parameter(data: dict[str, Any]) -> str:
    inconsistent = []
    for row in data.get("rows") or []:
        groups = row.get("groups") or []
        settings = {str(g.get("setting_text") or "").strip() for g in groups if g.get("setting_text")}
        label = f"{row.get('block_title') or ''}·{row.get('label') or ''}".strip("·")
        if len(settings) > 1:
            gtxt = "、".join(
                f"第{g.get('group_index')}组「{g.get('setting_text')}」/实测「{g.get('actual_text')}」"
                for g in groups
            )
            inconsistent.append(f"第{row.get('page_number')}页「{label}」{gtxt}")
        elif not row.get("actual_text") or not row.get("setting_text"):
            inconsistent.append(
                f"第{row.get('page_number')}页「{label}」设定={row.get('setting_text')!r} 实测={row.get('actual_text')!r}"
            )
    head = (
        f"CTQ页={data.get('section_page')}；原生表={data.get('native_table_present')}；"
        f"组数={data.get('block_count')}；总行数={len(data.get('rows') or [])}"
    )
    if inconsistent:
        return head + "；异常/不一致行=" + "；".join(inconsistent[:6])
    return head


def _summarize_doc_part_number(data: dict[str, Any]) -> str:
    expected = str(data.get("expected_part_number") or "")
    mismatches: dict[tuple[Any, str, str], int] = {}
    for occ in list(data.get("occurrences") or []) + list(data.get("image_text_occurrences") or []):
        norm = str(occ.get("normalized_value") or occ.get("raw_value") or "")
        if norm and norm != expected:
            key = (occ.get("page_no"), norm, str(occ.get("source") or ""))
            mismatches[key] = mismatches.get(key, 0) + 1
    mm_text = [f"第{p}页:{val}({src})" for (p, val, src) in sorted(mismatches)[:12]]
    return (
        f"期望料号={expected}；豁免页={data.get('exempt_pages') or []}；"
        f"扫描总出现={len(data.get('occurrences') or [])}；"
        f"不一致出现={mm_text or '无'}"
    )


def _summarize_document_quality(data: dict[str, Any]) -> str:
    bad_pages = []
    for pg in data.get("pages") or []:
        states = {
            k: pg.get(k)
            for k in (
                "subject_state",
                "dimension_state",
                "symbol_state",
                "table_state",
                "text_description_state",
                "extent_state",
                "obstruction_state",
            )
        }
        non_ok = {k: v for k, v in states.items() if v not in ("clear", "complete", "none", None)}
        issues = [
            f"{it.get('kind')}({it.get('severity')}):{it.get('description')}"
            for it in (pg.get("issues") or [])
        ]
        if non_ok or issues:
            bad_pages.append(f"第{pg.get('page_no')}页 状态={non_ok} 问题={issues[:3]}")
    return (
        f"目标章节={data.get('target_sections')}；目标页={data.get('target_pages')}；"
        f"未解析页={data.get('unresolved_pages')}；异常页={bad_pages or '无'}"
    )


def _summarize_fai_throughput(data: dict[str, Any]) -> str:
    stages = [
        f"{st.get('stage_name')}(目标={st.get('target')!r}/{st.get('target_readability')},实际={st.get('actual')!r}/{st.get('actual_readability')})"
        for st in (data.get("throughput_stages") or [])
    ]
    return (
        f"章节页={data.get('section_page')}；对齐={data.get('aligned')}；"
        f"FAI={data.get('fai_rate')!r}({data.get('fai_readability')})；"
        f"阶段={stages}；不确定原因={data.get('uncertainty_reason')}"
    )


def _summarize_filename(data: dict[str, Any]) -> str:
    return (
        f"原始文件名={data.get('original_filename')}；"
        f"校验文件名={data.get('checked_filename')}；解析料号={data.get('part_number')}"
    )


def _summarize_full_dimension(data: dict[str, Any]) -> str:
    issues = [str(it.get("message") or "") for it in (data.get("issues") or []) if it.get("message")]
    neg = data.get("negative_tolerance_issues") or []
    parts = [
        f"图纸页={data.get('drawing_pages')}；报告找到={data.get('report_found')}；报告页={data.get('report_page')}",
        f"覆盖完整={data.get('coverage_complete')}；尺寸数={len(data.get('dimensions') or [])}；报告行数={len(data.get('report_rows') or [])}",
    ]
    if neg:
        parts.append(f"负公差问题数={len(neg)}；样例={str(neg[0])[:160]}")
    if issues:
        dedup = list(dict.fromkeys(issues))
        parts.append(f"衍生问题({len(dedup)})=" + " | ".join(dedup[:5]))
    return "；".join(parts)


def _summarize_material_table(data: dict[str, Any]) -> str:
    parts = [
        f"页={data.get('page')}；结构恢复={data.get('table_recovered')}",
        f"料号字段={data.get('part_number')!r}({data.get('part_number_readability')})",
        f"品名字段={data.get('product_name')!r}({data.get('product_name_readability')})",
        f"型号字段={data.get('product_model')!r}({data.get('product_model_readability')})",
    ]
    if data.get("uncertainty_reason"):
        parts.append(f"不确定原因={data['uncertainty_reason']}")
    rows = data.get("rows") or []
    dated = []
    for r in rows:
        td = r.get("test_date") or r.get("rohs_date") or r.get("date")
        if td:
            dated.append(
                f"第{r.get('page') or data.get('page')}页行{r.get('row_label') or r.get('row')}:"
                f"「{r.get('material_name') or ''}」测定日={td}"
            )
    parts.append(f"总行数={len(rows)}")
    if dated:
        parts.append("含测定日期行(按早到晚)=" + "；".join(sorted(dated, key=lambda x: x.split("测定日=")[-1])[:6]))
    return "；".join(parts)


def _summarize_reliability_report(data: dict[str, Any]) -> str:
    rows = data.get("result_rows") or []
    non_pass = []
    for r in rows:
        txt = str(r.get("result_text") or "").strip()
        rd = r.get("readability")
        if rd != "value" or txt.lower() not in {"ok", "pass", "acc", "合格", "通过", "测试ok"}:
            non_pass.append(f"第{r.get('page_no')}页行{r.get('row')}:{txt!r}({rd})")
    return (
        f"报告找到={data.get('report_found')}；报告页={data.get('report_pages')}；"
        f"结果列找到={data.get('result_column_found')}；表头={data.get('result_header')!r}；"
        f"总行数={len(rows)}；非明显通过/空白行={non_pass[:10] or '无'}"
    )


def _summarize_revision_history(data: dict[str, Any]) -> str:
    non_empty = [
        f"行{r.get('row_no')}:{r.get('version')!r}(有其他内容={r.get('has_other_content')})"
        for r in (data.get("rows") or [])
        if r.get("version") or r.get("has_other_content")
    ]
    return (
        f"章节页={data.get('section_page')}；表格找到={data.get('table_found')}；"
        f"来源={data.get('table_source')}；有效行={non_empty[:10]}"
    )


def _summarize_seal_region(data: dict[str, Any]) -> str:
    pages = []
    for pg in data.get("pages") or []:
        seals = pg.get("seals") or []
        seal_desc = [
            f"{s.get('color') or s.get('ink_class')}(readable={s.get('readable')},edge_frag={s.get('is_edge_fragment', False)})"
            for s in seals
        ]
        pages.append(
            f"第{pg.get('page_no')}页(scope={pg.get('scope')},章数={len(seals)},详情={seal_desc or '无'},reason={pg.get('reason')!r})"
        )
    return "；".join(pages)


def _summarize_section_index(data: dict[str, Any]) -> str:
    return (
        f"检查项={data.get('section_name')}；找到页={data.get('found_page')}；"
        f"目录页={data.get('toc_page')}；未解析页={data.get('unresolved_pages') or []}；"
        f"缺失章节={data.get('missing_sections') or []}"
    )


def _summarize_generic(data: dict[str, Any]) -> str:
    skip = {"evidence_id", "payload", "bbox", "table_bbox", "drawing_bbox", "box_bbox", "affected_bboxes"}
    kv = []
    for k, v in data.items():
        if k in skip or v is None or v == "" or v == []:
            continue
        kv.append(f"{k}={str(v)[:120]}")
    return "；".join(kv)


_SUMMARIZERS = {
    "BomEvidence": _summarize_bom,
    "ColorDrawingEvidence": _summarize_color_drawing,
    "CoverIdentityEvidence": _summarize_cover_identity,
    "CpkIntegrityEvidence": _summarize_cpk_integrity,
    "CpkValidationEvidence": _summarize_cpk_validation,
    "CtqParameterEvidence": _summarize_ctq_parameter,
    "DocumentPartNumberEvidence": _summarize_doc_part_number,
    "DocumentQualityEvidence": _summarize_document_quality,
    "FaiThroughputEvidence": _summarize_fai_throughput,
    "FilenameEvidence": _summarize_filename,
    "FullDimensionReportEvidence": _summarize_full_dimension,
    "MaterialTableEvidence": _summarize_material_table,
    "ReliabilityReportEvidence": _summarize_reliability_report,
    "RevisionHistoryVersionEvidence": _summarize_revision_history,
    "SealRegionEvidence": _summarize_seal_region,
    "SectionIndexEvidence": _summarize_section_index,
}


def summarize_evidence(evidence: dict[str, Any] | None) -> str:
    """将单条 Evidence 转为紧凑中文摘要，不含 bbox/base64/完整原始 JSON。"""
    if not evidence:
        return "无 Evidence"
    ev_type = str(evidence.get("type") or "")
    data = evidence.get("data") or {}
    fn = _SUMMARIZERS.get(ev_type, _summarize_generic)
    body = fn(data)
    return _truncate(f"[{ev_type or 'Unknown'}] {body}")


def sanitize_record(
    rule_id: str,
    message: str,
    evidence: dict[str, Any] | None,
) -> tuple[str, str]:
    """同时脱敏 message 与 evidence_summary，确保两端占位符一致。"""
    san = Sanitizer()
    raw_summary = summarize_evidence(evidence)
    # 先处理证据再处理 message，或先处理期望料号，两者共用同一映射表保证一致。
    clean_summary = san.sanitize_text(raw_summary)
    clean_message = san.sanitize_text(message)
    return clean_message, _truncate(clean_summary)


def find_pii_leaks(text: str) -> list[str]:
    """检查脱敏结果中是否残留料号、公司名、原始文件名或本机路径。"""
    leaks: list[str] = []
    lower = text.lower()
    for word in _FORBIDDEN_LITERALS:
        if word in lower:
            leaks.append(f"literal:{word}")
    for m in _RAW_PART_RE.findall(text):
        leaks.append(f"part:{m}")
    for m in _REPORT_NO_RE.findall(text):
        leaks.append(f"report_no:{m}")
    for m in _COMPANY_RE.findall(text):
        leaks.append(f"company:{m}")
    for m in _PDF_FILENAME_RE.findall(text):
        if not _ALLOWED_PDF_RE.match(m):
            leaks.append(f"pdf:{m}")
    for m in _ABS_PATH_RE.findall(text):
        leaks.append(f"path:{m}")
    for m in _PROJECT_CODE_RE.findall(text):
        leaks.append(f"project:{m}")
    return list(dict.fromkeys(leaks))
