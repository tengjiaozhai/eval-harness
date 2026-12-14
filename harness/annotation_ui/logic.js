/* 标注页的纯逻辑：空白标注、校验、进度统计、导出格式。
 * 不碰 DOM，可以在 node 里直接测（tests/annotation_logic.test.js）。
 * 校验规则对应 spec 的 D22（四层标注）、D23（可接受集合）、D63（适用性与弃判口径）。
 */
(function (root) {
  'use strict';

  const VERDICT_LABEL = { PASS: '通过', FAIL: '不通过', INCONCLUSIVE: '无法判定' };
  const READ_LABEL = { readable: '可读', partial: '部分可读', unreadable: '不可读' };

  function esc(value) {
    const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
    return String(value == null ? '' : value).replace(/[&<>"']/g, (c) => map[c]);
  }

  function blankAnno(item, caseInfo) {
    return {
      item_id: item.item_id,
      ...(item.kind ? { kind: item.kind, answers: {} } : {}),
      case_id: caseInfo.case_id,
      rule_id: item.rule_id,
      mode: item.mode,
      applicable: null,
      verdict: null,
      alt_verdict: null,
      readability: null,
      evidence_conflict: false,
      abstain_reason: '',
      defects: [],
      notes: '',
      status: 'draft',
      prefill_adopted: false,
      expanded_system: false,
      viewed: false,
      updated_at: null,
      confirmed_at: null,
    };
  }

  function mergeStored(blank, stored) {
    const merged = Object.assign({}, blank, stored || {});
    // 数据库快照只读。证据答案为扁平字段，编辑时使用自己的副本。
    if (merged.kind === 'evidence') merged.answers = { ...merged.answers };
    merged.defects = Array.isArray(merged.defects)
      ? merged.defects.map((d) => ({
          object: d.object || '',
          reason_code: d.reason_code || '',
          detail: d.detail || '',
        }))
      : [];
    return merged;
  }

  function filledDefects(a) {
    return a.defects.filter((d) => d.object.trim());
  }

  /* 返回一组阻止确认的问题；空数组表示可以确认。 */
  function validate(a, item) {
    if (a.kind === 'evidence') {
      return toEvidence(item, a.answers) ? [] : ['请完成每页的问题，未选择的选项不会自动作答'];
    }
    const problems = [];
    if (a.applicable === null || a.applicable === undefined) {
      problems.push('请选择这条规则对这份文档是否适用');
      return problems;
    }
    if (a.applicable === false) return problems; // 不适用：不需要结论和可读性

    if (!a.verdict) problems.push('请选择结论');
    if (!a.readability) problems.push('请选择可读性');

    if (a.verdict === 'INCONCLUSIVE' && a.readability === 'readable') {
      if (!a.evidence_conflict) {
        problems.push('结论是「无法判定」但可读性是「可读」：请改可读性，或勾选「证据冲突」并写明理由');
      } else if (!a.abstain_reason.trim()) {
        problems.push('勾选了「证据冲突」，请写明理由');
      }
    }

    const hasHalfFilled = a.defects.some(
      (d) => !d.object.trim() && (d.detail.trim() || d.reason_code.trim()),
    );
    if (a.verdict === 'FAIL') {
      if (filledDefects(a).length === 0) problems.push('结论是「不通过」：至少写一条缺陷，并填写缺陷对象');
      if (hasHalfFilled) problems.push('有缺陷行没填缺陷对象');
    }
    if (a.verdict === 'PASS' && a.defects.some((d) => d.object.trim() || d.detail.trim())) {
      problems.push('结论是「通过」，不应有缺陷行：请清空，或改结论');
    }

    if (a.alt_verdict) {
      if (a.readability !== 'partial') problems.push('备选结论只在可读性为「部分可读」时允许');
      if (a.alt_verdict === a.verdict) problems.push('备选结论不能与首选结论相同');
    }
    return problems;
  }

  function touched(a) {
    return (
      (a.answers && Object.keys(a.answers).length > 0) ||
      a.applicable !== null ||
      !!a.verdict ||
      !!a.readability ||
      a.defects.some((d) => d.object.trim() || d.detail.trim()) ||
      !!a.notes.trim()
    );
  }

  /* items：全部条目；annos：Map(item_id -> anno)。 */
  function summarize(items, annos) {
    const out = { total: items.length, confirmed: 0, draft: 0, todo: 0, blindTotal: 0, blindConfirmed: 0 };
    for (const item of items) {
      const a = annos.get(item.item_id);
      const confirmed = !!a && a.status === 'confirmed';
      if (item.mode === 'blind') out.blindTotal += 1;
      if (confirmed) {
        out.confirmed += 1;
        if (item.mode === 'blind') out.blindConfirmed += 1;
      } else if (a && touched(a)) out.draft += 1;
      else out.todo += 1;
    }
    return out;
  }

  /* 「采用系统结论」：只填适用性和结论，可读性和缺陷仍由人填。 */
  function applyAdopt(a, adopt) {
    if (a.kind) throw new Error('P1 仅允许盲标');
    a.applicable = adopt.applicable;
    a.verdict = adopt.verdict;
    a.prefill_adopted = true;
    if (a.alt_verdict === a.verdict) a.alt_verdict = null;
    return a;
  }

  /* 导出到 goldens 的单条规则记录（spec §6 的黄金标注格式）。 */
  function toGoldenRule(a, specBasis) {
    const applicable = a.applicable === true;
    const verdict = applicable ? a.verdict : null;
    return {
      annotation_status: a.status,
      mode: a.mode,
      spec_basis: specBasis,
      applicable: a.applicable,
      verdict: verdict,
      acceptable:
        applicable && a.alt_verdict && a.readability === 'partial'
          ? { values: [verdict, a.alt_verdict], preferred: verdict }
          : null,
      readability: applicable ? a.readability : null,
      evidence_conflict: applicable ? !!a.evidence_conflict : false,
      abstain_reason: applicable && a.evidence_conflict ? a.abstain_reason.trim() : null,
      defects: applicable && verdict === 'FAIL'
        ? filledDefects(a).map((d) => ({
            object: d.object.trim(),
            reason_code: d.reason_code.trim() || null,
            detail: d.detail.trim(),
          }))
        : [],
      evidence: null,
      sources: [],
      notes: a.notes.trim(),
      confirmed_at: a.confirmed_at,
    };
  }

  const QUALITY_FIELDS = {
    subject_state: '图纸主体', dimension_state: '尺寸文字', symbol_state: '关键符号',
    table_state: '表格', text_description_state: '文字说明', extent_state: '完整性',
    obstruction_state: '遮挡',
  };

  // 页、行坐标来自题目。只有题目作答完整、本人确认之后才导出。
  function toEvidence(item, answers) {
    if (item.rule_id === 'FULL_DIMENSION_REPORT') {
      if (answers.found === 'no') return { report_found: false, report_page: null, report_rows: [] };
      const page = Number(answers.page);
      if (answers.found !== 'yes' || !Number.isInteger(page) || page < 1 || page > item.page_count) return null;
      const rows = [];
      for (const [i, pos] of item.rows.entries()) {
        const state = answers['specState' + i];
        const spec = (answers['spec' + i] || '').trim();
        if (!state || (state === 'value' && !spec)) return null;
        const samples = [];
        for (let j = 1; j <= 5; j++) {
          const readability = answers[`sample${i}.${j}`];
          if (!readability) return null;
          samples.push({ readability });
        }
        rows.push({ ...pos, spec_readability: state, spec_text: state === 'value' ? spec : '', samples });
      }
      return { report_found: true, report_page: page, report_rows: rows };
    }
    const pages = [];
    for (const page_no of item.pages) {
      if (item.rule_id === 'REQUIRED_SEALS') {
        const count = answers['count' + page_no];
        if (!Number.isInteger(count) || count < 0) return null;
        const seals = [];
        for (let i = 0; i < count; i++) {
          const ink_class = answers[`ink${page_no}.${i}`];
          const clear = answers[`clear${page_no}.${i}`];
          if (!ink_class || !clear) return null;
          seals.push({ ink_class, readable: clear === 'yes' });
        }
        pages.push({ page_no, seals });
      } else {
        const page = { page_no };
        for (const key of Object.keys(QUALITY_FIELDS)) {
          page[key] = answers[page_no + key];
          if (!page[key]) return null;
        }
        const kind = answers['issue' + page_no];
        if (!kind) return null;
        const description = (answers['detail' + page_no] || '').trim();
        if (kind !== 'none' && !description) return null;
        page.issues = kind === 'none' ? [] : [{ kind, description }];
        pages.push(page);
      }
    }
    return { pages };
  }

  function exportItem(item, anno) {
    const { item_id, rule_id, mode, kind } = item;
    const entry = { item_id, rule_id, mode, kind, status: 'draft' };
    if (!anno || anno.status !== 'confirmed' || !anno.confirmed_at || validate(anno, item).length) return entry;
    entry.status = 'confirmed';
    entry.confirmed_at = anno.confirmed_at;
    if (kind === 'rule') entry.golden = toGoldenRule(anno, 'spec.md P1 第 2 片');
    else entry.evidence = toEvidence(item, anno.answers);
    return entry;
  }

  const api = {
    QUALITY_FIELDS,
    exportItem,
    toEvidence,
    VERDICT_LABEL,
    READ_LABEL,
    esc,
    blankAnno,
    mergeStored,
    validate,
    touched,
    summarize,
    applyAdopt,
    toGoldenRule,
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  root.AnnoLogic = api;
})(typeof window !== 'undefined' ? window : globalThis);
