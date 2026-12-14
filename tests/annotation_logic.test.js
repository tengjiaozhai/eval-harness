// 标注页校验与导出的契约测试。运行：node --test tests/annotation_logic.test.js
const test = require('node:test');
const assert = require('node:assert/strict');
const L = require('../harness/annotation_ui/logic.js');

const item = { item_id: 'c1__R', rule_id: 'R', mode: 'blind' };
const caseInfo = { case_id: 'c1' };
const fresh = (patch = {}) => Object.assign(L.blankAnno(item, caseInfo), patch);

test('重新打开的证据草稿可修改，保存后重读仍是新值', () => {
  const q = { ...item, kind: 'evidence' };
  const snapshot = Object.freeze({ answers: Object.freeze({ spec1: '38.40', 'sample1.1': 'value' }) });
  const reopen = (stored) => L.mergeStored(L.blankAnno(q, caseInfo), stored);
  const draft = reopen(snapshot);
  draft.answers.spec1 = '1.40';
  assert.deepEqual(reopen(JSON.parse(JSON.stringify(draft))).answers, { spec1: '1.40', 'sample1.1': 'value' });
  assert.equal(snapshot.answers.spec1, '38.40');
});

test('未选适用性不能确认，选了不适用则不再要求其他字段', () => {
  assert.equal(L.validate(fresh()).length, 1);
  assert.deepEqual(L.validate(fresh({ applicable: false })), []);
});

test('适用时必须有结论和可读性', () => {
  const problems = L.validate(fresh({ applicable: true }));
  assert.deepEqual(problems, ['请选择结论', '请选择可读性']);
});

test('PASS + 可读 可以确认，PASS 带缺陷行不行', () => {
  const ok = fresh({ applicable: true, verdict: 'PASS', readability: 'readable' });
  assert.deepEqual(L.validate(ok), []);
  ok.defects = [{ object: '第3页', reason_code: '', detail: 'x' }];
  assert.equal(L.validate(ok).length, 1);
});

test('FAIL 必须有填了对象的缺陷', () => {
  const a = fresh({ applicable: true, verdict: 'FAIL', readability: 'readable' });
  assert.equal(L.validate(a).length, 1);
  a.defects = [{ object: '', reason_code: '', detail: '只写了详情' }];
  assert.equal(L.validate(a).length, 2); // 缺缺陷 + 行不完整
  a.defects = [{ object: '第20页 NO.3', reason_code: '', detail: '已过期' }];
  assert.deepEqual(L.validate(a), []);
});

test('「可读」却选无法判定，必须有证据冲突和理由（D63）', () => {
  const a = fresh({ applicable: true, verdict: 'INCONCLUSIVE', readability: 'readable' });
  assert.equal(L.validate(a).length, 1);
  a.evidence_conflict = true;
  assert.equal(L.validate(a).length, 1); // 还缺理由
  a.abstain_reason = '封面与目录表单号不一致';
  assert.deepEqual(L.validate(a), []);
  const unreadable = fresh({ applicable: true, verdict: 'INCONCLUSIVE', readability: 'unreadable' });
  assert.deepEqual(L.validate(unreadable), []);
});

test('备选结论只在部分可读时允许，且不能与首选相同（D23）', () => {
  const base = { applicable: true, verdict: 'PASS', alt_verdict: 'INCONCLUSIVE' };
  assert.equal(L.validate(fresh({ ...base, readability: 'readable' })).length, 1);
  assert.deepEqual(L.validate(fresh({ ...base, readability: 'partial' })), []);
  assert.equal(L.validate(fresh({ ...base, alt_verdict: 'PASS', readability: 'partial' })).length, 1);
});

test('采用系统结论只填适用性和结论，不填可读性和缺陷', () => {
  const a = L.applyAdopt(fresh(), { applicable: true, verdict: 'FAIL' });
  assert.equal(a.verdict, 'FAIL');
  assert.equal(a.readability, null);
  assert.deepEqual(a.defects, []);
  assert.equal(a.prefill_adopted, true);
  assert.ok(L.validate(a).length > 0); // 采用后仍不能直接确认
});

test('进度统计：已确认 / 草稿 / 未动，盲标单独计', () => {
  const items = [
    { item_id: 'a', mode: 'blind' },
    { item_id: 'b', mode: 'prefill' },
    { item_id: 'c', mode: 'blind' },
  ];
  const annos = new Map([
    ['a', fresh({ item_id: 'a', status: 'confirmed', applicable: false })],
    ['b', fresh({ item_id: 'b', notes: '写了点东西' })],
  ]);
  assert.deepEqual(L.summarize(items, annos), {
    total: 3, confirmed: 1, draft: 1, todo: 1, blindTotal: 2, blindConfirmed: 1,
  });
});

test('导出：不适用清空结论，FAIL 带缺陷，部分可读带可接受集合', () => {
  const na = L.toGoldenRule(fresh({ applicable: false, verdict: 'PASS', status: 'confirmed' }), 'v1');
  assert.equal(na.verdict, null);
  assert.equal(na.readability, null);
  assert.deepEqual(na.defects, []);

  const fail = L.toGoldenRule(
    fresh({
      applicable: true, verdict: 'FAIL', readability: 'readable', status: 'confirmed',
      defects: [{ object: ' p20 NO.3 ', reason_code: '', detail: '过期' }, { object: '', reason_code: '', detail: '' }],
    }),
    'v1',
  );
  assert.deepEqual(fail.defects, [{ object: 'p20 NO.3', reason_code: null, detail: '过期' }]);
  assert.equal(fail.acceptable, null);

  const partial = L.toGoldenRule(
    fresh({ applicable: true, verdict: 'PASS', alt_verdict: 'INCONCLUSIVE', readability: 'partial', status: 'confirmed' }),
    'v1',
  );
  assert.deepEqual(partial.acceptable, { values: ['PASS', 'INCONCLUSIVE'], preferred: 'PASS' });
  assert.equal(partial.spec_basis, 'v1');
});

test('esc 转义标记字符', () => {
  assert.equal(L.esc('<img src=x onerror="a">&\''), '&lt;img src=x onerror=&quot;a&quot;&gt;&amp;&#39;');
});

test('P1 未作答或未确认不导出黄金，不可采用预填', () => {
  for (const kind of ['rule', 'evidence']) {
    const q = { ...item, kind, rule_id: 'DOCUMENT_QUALITY', pages: [1] };
    const a = L.blankAnno(q, caseInfo);
    assert.throws(() => L.applyAdopt(a, { applicable: true }), /盲标/);
    assert.ok(L.validate(a, q).length);
    const draft = L.exportItem(q, a);
    assert.equal(draft.status, 'draft');
    assert.ok(!('golden' in draft || 'evidence' in draft));
    if (kind === 'rule') {
      a.applicable = false;
      assert.deepEqual(L.exportItem(q, a), draft);
      a.status = 'confirmed';
      a.confirmed_at = '2026-12-12T00:00:00Z';
      assert.equal(L.exportItem(q, a).golden.applicable, false);
    }
  }
});

test('P1 无章需要明确作答，多章分别记录，不传回结论', () => {
  const q = { ...item, kind: 'evidence', rule_id: 'REQUIRED_SEALS', pages: [1, 6] };
  const a = L.blankAnno(q, caseInfo);
  a.answers = { count1: 0, count6: 2, 'ink6.0': 'colored', 'clear6.0': 'yes', 'ink6.1': 'unknown' };
  assert.ok(L.validate(a, q).length);
  a.answers['clear6.1'] = 'no';
  a.status = 'confirmed';
  a.confirmed_at = '2026-12-12T00:00:00Z';
  const entry = L.exportItem(q, a);
  assert.ok(!('golden' in entry));
  assert.deepEqual(entry.evidence.pages, [{ page_no: 1, seals: [] }, { page_no: 6, seals: [
    { ink_class: 'colored', readable: true }, { ink_class: 'unknown', readable: false },
  ] }]);
});

test('P1 质量逐页作答，缺一页或缺问题描述不能确认', () => {
  const q = { ...item, kind: 'evidence', rule_id: 'DOCUMENT_QUALITY', pages: [7, 8] };
  const a = L.blankAnno(q, caseInfo);
  for (const p of q.pages) {
    assert.ok(L.validate(a, q).length);
    for (const key of Object.keys(L.QUALITY_FIELDS)) a.answers[p + key] = 'unknown';
    a.answers['issue' + p] = 'none';
  }
  a.answers.issue8 = 'other';
  assert.ok(L.validate(a, q).length);
  a.answers.detail8 = '合成问题';
  assert.deepEqual(L.validate(a, q), []);
  assert.deepEqual(L.toEvidence(q, a.answers).pages.map((p) => p.page_no), [7, 8]);
});

test('P1 全尺寸填写首页和抽中三行的规格、五个样本可读性', () => {
  const rows = [1, 3, 5].map((row) => ({ page_no: 2, row }));
  const q = { ...item, kind: 'evidence', rule_id: 'FULL_DIMENSION_REPORT', page_count: 4, rows };
  const a = L.blankAnno(q, caseInfo);
  a.answers = { found: 'yes', page: '2' };
  for (let i = 0; i < 3; i++) {
    a.answers['specState' + i] = 'value';
    a.answers['spec' + i] = '合成规格';
    assert.ok(L.validate(a, q).length);
    for (let j = 1; j <= 5; j++) a.answers[`sample${i}.${j}`] = 'value';
  }
  assert.deepEqual(L.validate(a, q), []);
  assert.deepEqual(L.toEvidence(q, a.answers).report_rows.map((r) => r.row), [1, 3, 5]);
  a.answers.page = '5';
  assert.ok(L.validate(a, q).length);
  a.answers.found = 'no';
  assert.deepEqual(L.toEvidence(q, a.answers), { report_found: false, report_page: null, report_rows: [] });
});
