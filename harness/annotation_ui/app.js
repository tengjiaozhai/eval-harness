/* 标注页界面。纯逻辑在 logic.js。
 * 数据：items.json（条目，不含系统结论）、prefill.json（仅预填条目的系统结论）。
 * 存储：db 集合 annotations，文档 id = item_id；页面图片通过 files 能力从本机 annotation/img 按需读取。
 */
(async function () {
  'use strict';
  const L = window.AnnoLogic;
  const esc = L.esc;
  const $ = (selector, root = document) => root.querySelector(selector);
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const PAGE_LABEL = { 1: '封面', 2: '目录' };
  const TITLES = {
    REQUIRED_SEALS: '必备印章', DOCUMENT_QUALITY: '图纸质量', FULL_DIMENSION_REPORT: '全尺寸报告',
  };
  const DWELL_MS = 5000;
  const SAVE_DEBOUNCE_MS = 350;

  const S = {
    data: null,
    prefill: {},
    p1: false,
    collection: 'annotations',
    byId: new Map(),
    caseByLabel: new Map(),
    annos: new Map(),
    selected: null,
    filter: 'all',
    page: {},
    zoom: false,
    db: null,
    files: null,
    downloads: null,
    imgCache: new Map(),
    saveTimers: new Map(),
    dwell: null,
    loaded: false,
    lastSaved: null,
  };

  /* ---------- 启动 ---------- */

  async function fetchJson(path) {
    const response = await fetch(path);
    if (!response.ok) throw new Error(`${path}: HTTP ${response.status}`);
    return response.json();
  }

  async function capability(name) {
    try {
      return window.claude ? await window.claude.use(name) : null;
    } catch (error) {
      return null;
    }
  }

  function banner(text, kind) {
    const node = $('#banner');
    node.textContent = text;
    node.className = 'banner ' + (kind || 'warn');
    node.hidden = !text;
  }

  async function boot() {
    try {
      S.data = await fetchJson('items.json');
      S.p1 = S.data.meta.batch === 'p1';
      if (S.p1) {
        if (!S.data.items.every((i) => i.mode === 'blind' && ['rule', 'evidence'].includes(i.kind))) {
          throw new Error('P1 只接受盲标题目');
        }
        S.collection = 'p1_annotations';
        $('[data-act="filter"][data-val="prefill"]').hidden = true;
        $('[data-act="filter"][data-val="blind"]').hidden = true;
      } else {
        S.prefill = await fetchJson('prefill.json');
      }
    } catch (error) {
      banner('读不到标注条目：' + error.message, 'error');
      return;
    }
    S.data.items.forEach((item) => S.byId.set(item.item_id, item));
    S.data.cases.forEach((c) => S.caseByLabel.set(c.label, c));
    $('#run-info').textContent = S.p1 ? 'P1 · 盲标' : `${S.data.meta.run_id} · ${S.data.meta.ruleset_version}`;

    S.db = await capability('db');
    S.files = await capability('files');
    S.downloads = await capability('downloads');
    $('#btn-export').hidden = !S.downloads;

    if (!S.files) {
      banner(
        S.p1 ? '请授权读取 eval-harness/annotation 文件夹，或按文件名查看 PDF。'
          : '页面图片需要授权读取 eval-harness/annotation 文件夹。没授权时仍然可以标注，请在 PDF 里核对（路径见每条上方）。',
        'warn',
      );
    }
    if (!S.db) {
      banner('没有连接存储，标注只保存在本页内存里。关闭页面前请先「导出 JSON」。', 'error');
      S.loaded = true;
      startAt();
    } else {
      S.db.collection(S.collection).onSnapshot(
        (snapshot) => {
          snapshot.docs.forEach((doc) => {
            const item = S.byId.get(doc.id);
            if (!item) return;
            if (S.loaded && doc.id === S.selected) return; // 不覆盖正在编辑的条目
            const blank = L.blankAnno(item, S.caseByLabel.get(item.case_label));
            S.annos.set(doc.id, L.mergeStored(blank, doc.data()));
          });
          const first = !S.loaded;
          S.loaded = true;
          if (first) startAt();
          else {
            renderList();
            renderTop();
          }
        },
        (error) => banner('读取已保存的标注失败：' + error.message, 'error'),
      );
    }
    bindEvents();
  }

  function startAt() {
    renderTop();
    const target = S.data.items.find((item) => !isConfirmed(item.item_id)) || S.data.items[0];
    selectItem(target.item_id);
  }

  /* ---------- 数据 ---------- */

  function getAnno(id) {
    let anno = S.annos.get(id);
    if (!anno) {
      const item = S.byId.get(id);
      anno = L.blankAnno(item, S.caseByLabel.get(item.case_label));
      S.annos.set(id, anno);
    }
    return anno;
  }

  function isConfirmed(id) {
    const anno = S.annos.get(id);
    return !!anno && anno.status === 'confirmed';
  }

  const curItem = () => (S.selected ? S.byId.get(S.selected) : null);
  const caseOf = (item) => S.caseByLabel.get(item.case_label);

  function scheduleSave(id, immediate) {
    clearTimeout(S.saveTimers.get(id));
    if (immediate) {
      S.saveTimers.delete(id);
      persist(id);
      return;
    }
    S.saveTimers.set(id, setTimeout(() => {
      S.saveTimers.delete(id);
      persist(id);
    }, SAVE_DEBOUNCE_MS));
  }

  async function persist(id) {
    if (!S.db) return;
    const plain = JSON.parse(JSON.stringify(S.annos.get(id)));
    try {
      await S.db.doc(S.collection + '/' + id).set(plain);
      S.lastSaved = new Date();
      renderSaved();
    } catch (error) {
      banner('保存失败：' + (error.message || error.code), 'error');
    }
  }

  function flushSaves() {
    for (const id of Array.from(S.saveTimers.keys())) scheduleSave(id, true);
  }

  /* 改动标注内容：已确认的条目被改动后自动回到草稿。 */
  function edit(id, mutate) {
    const anno = getAnno(id);
    mutate(anno);
    if (anno.status === 'confirmed') {
      anno.status = 'draft';
      anno.confirmed_at = null;
    }
    anno.updated_at = new Date().toISOString();
    scheduleSave(id);
  }

  /* ---------- 渲染：顶栏与列表 ---------- */

  function renderTop() {
    const stats = L.summarize(S.data.items, S.annos);
    $('#progress-text').textContent =
      `已确认 ${stats.confirmed}/${stats.total} · 盲标 ${stats.blindConfirmed}/${stats.blindTotal} · 草稿 ${stats.draft}`;
    $('#bar-fill').style.width = `${(stats.confirmed / Math.max(1, stats.total)) * 100}%`;
    document.querySelectorAll('[data-act="filter"]').forEach((button) => {
      button.setAttribute('aria-pressed', String(button.dataset.val === S.filter));
    });
  }

  function renderSaved() {
    const node = $('#saved-at');
    if (node) node.textContent = S.lastSaved ? `已保存 ${S.lastSaved.toLocaleTimeString('zh-CN')}` : '';
  }

  function itemVisible(item) {
    if (S.filter === 'todo') return !isConfirmed(item.item_id);
    if (S.filter === 'blind') return item.mode === 'blind';
    if (S.filter === 'prefill') return item.mode === 'prefill';
    return true;
  }

  function rowHtml(item) {
    const anno = S.annos.get(item.item_id);
    const state = anno && anno.status === 'confirmed' ? 'done' : anno && L.touched(anno) ? 'draft' : 'todo';
    let badge = '';
    if (state === 'done') {
      badge = item.kind === 'evidence' ? '<span class="mini">已确认</span>' :
        anno.applicable === false
          ? '<span class="mini na">不适用</span>'
          : `<span class="mini ${esc(anno.verdict || '')}">${esc(L.VERDICT_LABEL[anno.verdict] || '')}</span>`;
    }
    const chip = S.p1 ? (item.kind === 'rule' ? '规则' : '证据') : (item.mode === 'blind' ? '盲' : '预填');
    const current = item.item_id === S.selected ? ' aria-current="true"' : '';
    return (
      `<button type="button" class="row" data-act="select" data-id="${esc(item.item_id)}"${current}>` +
      `<span class="dot ${state}" aria-hidden="true"></span>` +
      `<span class="row-rule">${(S.p1 ? TITLES[item.rule_id] : esc(item.rule_id)).replace(/_/g, '_<wbr>')}</span>` +
      `<span class="chip ${item.mode}">${chip}</span>${badge}</button>`
    );
  }

  function renderList() {
    let html = '';
    for (const c of S.data.cases) {
      const items = S.data.items.filter((i) => i.case_label === c.label && itemVisible(i));
      if (!items.length) continue;
      const meta = S.p1 ? `${c.pages} 页` : `${esc(c.template_id)} · ${esc(c.accepted_at)}`;
      html +=
        `<div class="case-head"><span class="case-label">${esc(c.label)}</span>` +
        `<span class="case-meta">${meta}</span></div>`;
      html += items.map(rowHtml).join('');
    }
    $('#list').innerHTML = html || '<p class="empty">没有符合筛选的条目</p>';
  }

  /* ---------- 渲染：页面查看 ---------- */

  function questionHeader(item, c) {
    const question = {
      DOCUMENT_QUALITY: '图纸主体、尺寸文字和关键符号是否清晰可用？请检查裁切和遮挡。',
      FULL_DIMENSION_REPORT: item.kind === 'rule'
        ? '对照图纸和首份报告（含续页），应测尺寸是否齐全、测量结果是否符合规格？'
        : '报告是否存在？若存在，请填首页页码，并按题目指定的三行核对规格和样本。',
      REQUIRED_SEALS: '请逐页查看整页，逐枚判断印章的颜色与可读性。没有印章时请明确选择「无章」。',
    };
    return `<div class="v-head"><div class="v-title"><strong>${esc(c.label)} · ${esc(TITLES[item.rule_id])}</strong>` +
      `<span class="chip blind">${item.kind === 'rule' ? '规则' : '证据'}</span></div>` +
      `<p class="rule-desc">${esc(question[item.rule_id])}</p>` +
      (item.note ? `<p class="note">${esc(item.note)}</p>` : '') +
      `<div class="muted">${esc(c.pdf_filename)}</div></div>`;
  }

  function renderViewer() {
    const item = curItem();
    const c = caseOf(item);
    const chips = pageChips(item);
    const modeChip = `<span class="chip ${item.mode}">${item.mode === 'blind' ? '盲标' : '预填'}</span>`;
    const trackNote =
      item.track === 'gate_off'
        ? '<p class="note">这份文档封面模板检查 FAIL，生产轨上这条规则没有执行。这里的系统行为来自关闭 gate 的诊断轨。</p>'
        : '';
    const caseNote = c.note ? `<p class="note">${esc(c.note)}</p>` : '';
    const chipHtml = (page, label, evidence) =>
      `<button type="button" class="pg${evidence ? ' ev' : ''}" data-act="goto" data-page="${page}" aria-pressed="false">` +
      `p${page}${label ? ' ' + esc(label) : ''}</button>`;
    $('#viewer').innerHTML =
      (S.p1 ? questionHeader(item, c) :
      `<div class="v-head">` +
      `<div class="v-title"><span class="rule">${esc(item.rule_id)}</span>` +
      `${item.is_gate ? '<span class="chip gate">gate</span>' : ''}${modeChip}</div>` +
      `<p class="rule-desc">${esc(item.rule_desc)}</p>` +
      `<dl class="facts">` +
      `<div><dt>文件</dt><dd class="mono">${esc(c.pdf_filename)}</dd></div>` +
      `<div><dt>应用模板</dt><dd>${esc(c.template_id)} <span class="muted">已确认</span></dd></div>` +
      `<div><dt>封面印刷</dt><dd>${esc(c.printed_form || '—')}</dd></div>` +
      `<div><dt>送检日期</dt><dd>${esc(c.accepted_at)}</dd></div>` +
      `<div><dt>总页数</dt><dd>${esc(c.pages)}</dd></div></dl>` +
      `${trackNote}${caseNote}` +
      `<div class="pdf-path"><code id="pdf-path">${esc(c.pdf_path)}</code>` +
      `<button type="button" class="ghost" data-act="copy-path">复制路径</button></div></div>`) +
      `<div class="v-tools"><div class="chips">` +
      (chips.ev.length ? `<span class="tools-label">系统看过的页</span>` : '') +
      chips.ev.map((p) => chipHtml(p, PAGE_LABEL[p], true)).join('') +
      (chips.more ? `<span class="muted">还有 ${chips.more} 页</span>` : '') +
      (chips.defaults.length ? `<span class="tools-label">导航</span>` : '') +
      chips.defaults.map((p) => chipHtml(p, PAGE_LABEL[p], false)).join('') +
      `</div><div class="pager">` +
      `<button type="button" class="ghost" data-act="prev" aria-label="上一页">‹</button>` +
      `<span id="page-pos" class="mono"></span>` +
      `<button type="button" class="ghost" data-act="next" aria-label="下一页">›</button>` +
      `<label class="jump">跳到 <input id="jump" type="number" min="1" max="${esc(c.pages)}" inputmode="numeric"></label>` +
      `<button type="button" class="ghost" data-act="jump">跳转</button>` +
      `<button type="button" class="ghost" data-act="zoom" id="zoom-btn">原图大小</button></div></div>` +
      `<div class="stage fit" id="stage"><p class="stage-msg" id="stage-msg">加载中…</p>` +
      `<img id="page-img" alt="" hidden></div>`;
  }

  function pageChips(item) {
    if (S.p1) return { ev: [], defaults: item.pages };
    const ev = item.evidence_pages.slice(0, 10);
    const defaults = item.default_pages.filter((p) => !ev.includes(p));
    return { ev, defaults, more: Math.max(0, item.evidence_pages.length - ev.length) };
  }

  function updateToolbar() {
    const item = curItem();
    if (!item) return;
    const page = S.page[item.item_id];
    document.querySelectorAll('#viewer [data-act="goto"]').forEach((button) => {
      button.setAttribute('aria-pressed', String(Number(button.dataset.page) === page));
    });
    $('#page-pos').textContent = `${page} / ${caseOf(item).pages}`;
    $('#jump').value = '';
    $('#zoom-btn').textContent = S.zoom ? '适应宽度' : '原图大小';
    $('#stage').className = 'stage ' + (S.zoom ? 'full' : 'fit');
  }

  async function readImage(label, page) {
    if (!S.files) throw Object.assign(new Error('files unavailable'), { code: 'unavailable' });
    const path = `img/${label}/${String(page).padStart(3, '0')}.jpg`;
    for (let attempt = 0; attempt < 3; attempt += 1) {
      try {
        const { bytes } = await S.files.read(path);
        return URL.createObjectURL(new Blob([bytes], { type: 'image/jpeg' }));
      } catch (error) {
        if (error.code !== 'rate_limited') throw error;
        await sleep(error.retryAfterMs || 500);
      }
    }
    throw Object.assign(new Error('rate limited'), { code: 'rate_limited' });
  }

  function imageUrl(label, page) {
    const key = `${label}/${page}`;
    if (!S.imgCache.has(key)) {
      const promise = readImage(label, page);
      promise.catch(() => S.imgCache.delete(key));
      S.imgCache.set(key, promise);
    }
    return S.imgCache.get(key);
  }

  function imageError(error, page) {
    if (S.p1) return `无法读取第 ${page} 页，请核对 annotation/img 下的原页图片。`;
    if (error.code === 'not_found') {
      return `第 ${page} 页的图片不存在，请重新运行 harness.propose 生成。`;
    }
    return `读不到第 ${page} 页的图片（${error.code || error.message}）。请在 PDF 里直接查看这一页，路径见上方。`;
  }

  async function showPage(requested, interactive) {
    const item = curItem();
    if (!item) return;
    const c = caseOf(item);
    const page = Math.max(1, Math.min(c.pages, requested));
    S.page[item.item_id] = page;
    updateToolbar();
    const image = $('#page-img');
    const message = $('#stage-msg');
    image.hidden = true;
    message.hidden = false;
    message.textContent = '加载中…';
    if (interactive) markViewed(item.item_id);
    try {
      const url = await imageUrl(c.label, page);
      if (S.selected !== item.item_id || S.page[item.item_id] !== page) return;
      image.src = url;
      image.alt = `${c.label} 第 ${page} 页`;
      image.hidden = false;
      message.hidden = true;
      $('#stage').scrollTop = 0;
      if (!S.p1) startDwell(item.item_id);
    } catch (error) {
      if (S.selected === item.item_id && S.page[item.item_id] === page) {
        message.textContent = imageError(error, page);
      }
    }
  }

  function startDwell(id) {
    clearTimeout(S.dwell);
    S.dwell = setTimeout(() => markViewed(id), DWELL_MS);
  }

  /* 「看过」：主动翻页 / 缩放，或图片显示满 5 秒。系统结论只在看过之后才能展开（D41）。 */
  function markViewed(id) {
    if (S.p1) return;
    const anno = getAnno(id);
    if (anno.viewed) return;
    anno.viewed = true;
    scheduleSave(id);
    const button = $('#sys-expand');
    if (button && S.selected === id) button.disabled = false;
  }

  /* ---------- 渲染：右侧表单 ---------- */

  function seg(anno, field, value, label, cls) {
    const pressed = String(anno[field]) === String(value);
    return (
      `<button type="button" class="seg ${cls || ''}" data-act="set" data-field="${field}" ` +
      `data-val="${esc(value)}" aria-pressed="${pressed}">${esc(label)}</button>`
    );
  }

  function systemCard(item, anno) {
    if (item.mode === 'blind') {
      const why = item.history_count
        ? `该料号、该规则在历史排障记录里有 ${item.history_count} 条故障`
        : esc(item.blind_reason || '');
      return (
        `<section class="card"><h3>盲标</h3>` +
        `<p class="muted">系统结论不显示。原因：${item.history_count ? why : esc(why)}。请只按文档本身判断。</p></section>`
      );
    }
    const sys = S.prefill[item.item_id];
    if (!anno.expanded_system) {
      return (
        `<section class="card"><h3>系统结论</h3>` +
        `<p class="muted">已折叠。先在左侧翻一页或看满 5 秒，再展开，避免被系统结论带着走。</p>` +
        `<button type="button" id="sys-expand" data-act="expand"${anno.viewed ? '' : ' disabled'}>展开系统结论</button></section>`
      );
    }
    const status = sys.status ? esc(L.VERDICT_LABEL[sys.status] || sys.status) : esc(sys.exit);
    const trackNote = sys.track === 'gate_off' ? '（诊断轨）' : '';
    return (
      `<section class="card"><h3>系统结论${trackNote}</h3>` +
      `<p><span class="mini ${esc(sys.status || '')}">${status}</span> ` +
      `<span class="mono muted">${esc(sys.reason_code || '')}</span></p>` +
      (sys.message ? `<p class="sys-msg">${esc(sys.message)}</p>` : '') +
      `<button type="button" class="ghost" data-act="adopt">采用为初值（只填适用性和结论）</button></section>`
    );
  }

  function defectRow(defect, index) {
    const input = (key, placeholder, cls) =>
      `<input type="text" class="${cls}" data-field="defect" data-idx="${index}" data-key="${key}" ` +
      `value="${esc(defect[key])}" placeholder="${esc(placeholder)}" aria-label="${esc(placeholder)}">`;
    return (
      `<div class="defect">${input('object', S.p1 ? '缺陷对象（必填，请写页码、行号或区域）' : '缺陷对象（必填）如 第20页 NO.3 行', 'obj')}` +
      `${input('detail', S.p1 ? '具体内容' : '具体内容，如 测定 2025.10.16 已过期', 'det')}` +
      `${input('reason_code', 'reason_code（可留空）', 'rc mono')}` +
      `<button type="button" class="ghost" data-act="del-defect" data-idx="${index}" aria-label="删除这条缺陷">删除</button></div>`
    );
  }

  function formHtml(item, anno) {
    let html = `<section class="card"><h3>1 这条规则对这份文档是否适用</h3><div class="segs">`;
    html += seg(anno, 'applicable', true, '适用') + seg(anno, 'applicable', false, '不适用');
    html += `</div>`;
    if (anno.applicable === false) {
      html += `<p class="hint">「不适用」是文档本来就不需要这条检查。读不出来、找不到不属于不适用，请选「适用」再选「无法判定」。</p>`;
    }
    html += `</section>`;

    if (anno.applicable !== false) {
      html += `<section class="card"><h3>2 应得结论</h3><div class="segs">`;
      html += seg(anno, 'verdict', 'PASS', '通过', 'pass');
      html += seg(anno, 'verdict', 'FAIL', '不通过', 'fail');
      html += seg(anno, 'verdict', 'INCONCLUSIVE', '无法判定', 'inc');
      html += `</div><h3 class="sub">3 可读性</h3><div class="segs">`;
      html += seg(anno, 'readability', 'readable', '可读');
      html += seg(anno, 'readability', 'partial', '部分可读');
      html += seg(anno, 'readability', 'unreadable', '不可读');
      html += `</div>`;

      if (anno.verdict === 'INCONCLUSIVE' && anno.readability === 'readable') {
        html +=
          `<label class="check"><input type="checkbox" data-field="evidence_conflict"${anno.evidence_conflict ? ' checked' : ''}> ` +
          `证据冲突（文字清楚，但文档内容互相矛盾）</label>`;
        if (anno.evidence_conflict) {
          html += `<input type="text" class="full" data-field="abstain_reason" value="${esc(anno.abstain_reason)}" placeholder="写明冲突在哪里" aria-label="证据冲突理由">`;
        }
      }
      if (anno.readability === 'partial') {
        html += `<h3 class="sub">可接受的备选结论（可选，首选是上面选的结论）</h3><div class="segs">`;
        html += seg(anno, 'alt_verdict', 'null', '无');
        for (const v of ['PASS', 'FAIL', 'INCONCLUSIVE']) {
          if (v !== anno.verdict) html += seg(anno, 'alt_verdict', v, L.VERDICT_LABEL[v]);
        }
        html += `</div>`;
      }
      html += `</section>`;

      if (anno.verdict === 'FAIL') {
        html += `<section class="card"><h3>4 缺陷清单</h3>`;
        html += anno.defects.map(defectRow).join('');
        html += `<button type="button" class="ghost" data-act="add-defect">＋ 添加缺陷</button></section>`;
      }
    }
    html +=
      `<section class="card"><h3>备注</h3>` +
      `<textarea data-field="notes" rows="3" placeholder="依据、疑点、和业务方确认过的口径" aria-label="备注">${esc(anno.notes)}</textarea></section>`;
    return html;
  }

  function evidenceHtml(item, a) {
    const select = (key, label, choices, structural = false) =>
      `<label style="display:flex;justify-content:space-between;gap:6px;margin:6px 0">${label}` +
      `<select style="font:inherit;max-width:65%" data-field="answer" data-key="${key}"` +
      (structural ? ' data-structural="true"' : '') + '><option value="">请选择</option>' +
      Object.entries(choices).map(([v, text]) =>
        `<option value="${v}"${a[key] === v ? ' selected' : ''}>${text}</option>`
      ).join('') + '</select></label>';
    const text = (key, label) =>
      `<label>${label}<input type="text" data-field="answer" data-key="${key}" value="${esc(a[key])}"></label>`;
    const card = (p, title, body) =>
      `<section class="card"><h3><button type="button" class="pg" data-act="goto" data-page="${p}">第 ${p} 页</button> ${title}</h3>${body}</section>`;

    if (item.rule_id === 'FULL_DIMENSION_REPORT') {
      let html = select('found', '找到全尺寸报告了吗？', { yes: '有', no: '无' }, true);
      if (a.found !== 'yes') return html;
      html += text('page', '报告首页的 PDF 页码');
      html += '<p class="muted">跨页取首、中、末行。以下行号从当页表头后的第一条数据起算，跳过空行，同编号分行分别计数。</p>';
      const states = { value: '可读', blank: '空白', unreadable: '看不清', absent: '无此栏' };
      item.rows.forEach(({ page_no, row }, i) => {
        let body = select('specState' + i, '规格栏', states, true);
        if (a['specState' + i] === 'value') body += text('spec' + i, '规格原文（含标出的公差）');
        for (let j = 1; j <= 5; j++) body += select(`sample${i}.${j}`, '样本 ' + j, states);
        html += card(page_no, `本页第 ${row} 条数据`, body);
      });
      return html;
    }
    return item.pages.map((p) => {
      if (item.rule_id === 'REQUIRED_SEALS') {
        const count = a['count' + p];
        const setCount = (n, label) =>
          `<button type="button" class="seg" data-act="count" data-page="${p}" data-val="${n}" aria-pressed="${n === 0 && count === 0}">${label}</button>`;
        let body = '<div class="segs">' + setCount(0, '无章') + setCount((count || 0) + 1, '＋ 一枚');
        if (count > 0) body += setCount(count - 1, '− 一枚');
        body += '</div>';
        for (let i = 0; i < count; i++) {
          body += select(`ink${p}.${i}`, `第 ${i + 1} 枚墨色`, { colored: '彩色', achromatic: '黑白', unknown: '无法确定' });
          body += select(`clear${p}.${i}`, `第 ${i + 1} 枚清晰可辨？`, { yes: '是', no: '否' });
        }
        return card(p, '整页印章', body);
      }
      const clarity = { clear: '清晰', unclear: '不清晰', unknown: '无法确定' };
      let body = '';
      for (const [key, label] of Object.entries(L.QUALITY_FIELDS)) {
        let choices = { ...clarity, not_observed: '未见该内容' };
        if (key === 'subject_state') choices = clarity;
        if (key === 'extent_state') choices = { complete: '完整', clipped: '裁切', unknown: '无法确定' };
        if (key === 'obstruction_state') choices = { none: '无遮挡', obstructed: '有遮挡', unknown: '无法确定' };
        body += select(p + key, label, choices);
      }
      body += select('issue' + p, '影响使用的问题', {
        none: '无', blur: '模糊', clipped: '裁切', obstructed: '遮挡', other: '其他或多项',
      }, true);
      if (a['issue' + p] && a['issue' + p] !== 'none') body += text('detail' + p, '位置和现象（请列全）');
      return card(p, '图纸质量', body);
    }).join('');
  }

  function renderPanel() {
    const item = curItem();
    const anno = getAnno(item.item_id);
    $('#panel-body').innerHTML = item.kind === 'evidence'
      ? evidenceHtml(item, anno.answers)
      : (S.p1 ? '' : systemCard(item, anno)) + formHtml(item, anno);
    renderConfirmBar();
  }

  function renderConfirmBar() {
    const item = curItem();
    if (!item) return;
    const anno = getAnno(item.item_id);
    const problems = L.validate(anno, item);
    let html = '';
    if (anno.status === 'confirmed') {
      html += `<span class="ok">已确认</span><button type="button" class="ghost" data-act="unconfirm">改回草稿</button>`;
    } else {
      if (problems.length) {
        html += `<ul class="problems">${problems.map((p) => `<li>${esc(p)}</li>`).join('')}</ul>`;
      }
      html += `<button type="button" class="primary" data-act="confirm"${problems.length ? ' disabled' : ''}>确认这一条，转下一条</button>`;
    }
    html += `<span id="saved-at" class="muted" aria-live="polite"></span>`;
    $('#confirm-bar').innerHTML = html;
    renderSaved();
  }

  /* ---------- 选择、确认、导出 ---------- */

  function selectItem(id) {
    flushSaves();
    clearTimeout(S.dwell);
    S.selected = id;
    S.zoom = false;
    const item = curItem();
    renderViewer();
    renderPanel();
    renderList();
    renderTop();
    if (S.p1) $('#panel-body').scrollTop = 0;
    showPage(S.page[id] || (S.p1 ? item.pages : item.evidence_pages)[0] || 1, false);
    const row = $('.row[aria-current="true"]');
    if (row) row.scrollIntoView({ block: 'nearest' });
  }

  function stepItem(delta) {
    const visible = S.data.items.filter(itemVisible);
    const index = visible.findIndex((i) => i.item_id === S.selected);
    const next = visible[index + delta];
    if (next) selectItem(next.item_id);
  }

  function goNextUnconfirmed() {
    const items = S.data.items;
    const start = items.findIndex((i) => i.item_id === S.selected);
    for (let step = 1; step <= items.length; step += 1) {
      const candidate = items[(start + step) % items.length];
      if (!isConfirmed(candidate.item_id)) {
        selectItem(candidate.item_id);
        return;
      }
    }
    banner('全部条目都已确认。点右上角「导出 JSON」，或直接告诉我已完成。', 'ok');
  }

  function confirmCurrent() {
    const id = S.selected;
    const anno = getAnno(id);
    if (L.validate(anno, curItem()).length) {
      renderConfirmBar();
      return;
    }
    anno.status = 'confirmed';
    anno.confirmed_at = new Date().toISOString();
    anno.updated_at = anno.confirmed_at;
    scheduleSave(id, true);
    renderList();
    renderTop();
    goNextUnconfirmed();
  }

  async function exportJson() {
    flushSaves();
    const payload = {
      meta: Object.assign({}, S.data.meta, { exported_at: new Date().toISOString() }),
      cases: S.data.cases,
      annotations: S.data.items.map((item) => {
        const anno = S.annos.get(item.item_id) || null;
        if (S.p1) return L.exportItem(item, anno);
        return {
          item_id: item.item_id,
          case_label: item.case_label,
          rule_id: item.rule_id,
          mode: item.mode,
          track: item.track,
          status: anno ? anno.status : 'draft',
          golden: anno && anno.status === 'confirmed' ? L.toGoldenRule(anno, S.data.meta.ruleset_version) : null,
          draft: anno && anno.status !== 'confirmed' && L.touched(anno) ? anno : null,
        };
      }),
    };
    try {
      await S.downloads.save({
        filename: S.p1 ? 'annotations-p1.json' : `annotations-${S.data.meta.run_id}.json`,
        data: JSON.stringify(payload, null, 1),
      });
      banner('已导出。', 'ok');
    } catch (error) {
      if (error.code !== 'declined') banner('导出失败：' + (error.message || error.code), 'error');
    }
  }

  async function copyPath() {
    const node = $('#pdf-path');
    try {
      await navigator.clipboard.writeText(node.textContent);
      banner('路径已复制（相对 lettter-of-acknowledgment 目录）。', 'ok');
    } catch (error) {
      const range = document.createRange();
      range.selectNodeContents(node);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      banner('浏览器不允许自动复制，路径已选中，请按 Cmd/Ctrl+C。', 'warn');
    }
  }

  /* ---------- 事件 ---------- */

  function afterStructuralEdit() {
    renderPanel();
    renderList();
    renderTop();
  }

  function onClick(event) {
    const target = event.target.closest('[data-act]');
    if (event.target.id === 'page-img') {
      S.zoom = !S.zoom;
      updateToolbar();
      markViewed(S.selected);
      return;
    }
    if (!target) return;
    const id = S.selected;
    const act = target.dataset.act;
    if (act === 'select') return selectItem(target.dataset.id);
    if (act === 'filter') {
      S.filter = target.dataset.val;
      renderTop();
      return renderList();
    }
    if (act === 'export') return exportJson();
    if (!id) return;
    const item = curItem();
    if (act === 'goto') return showPage(Number(target.dataset.page), true);
    if (act === 'prev') return showPage((S.page[id] || 1) - 1, true);
    if (act === 'next') return showPage((S.page[id] || 1) + 1, true);
    if (act === 'jump') {
      const value = Number($('#jump').value);
      return value ? showPage(value, true) : undefined;
    }
    if (act === 'zoom') {
      S.zoom = !S.zoom;
      markViewed(id);
      return updateToolbar();
    }
    if (act === 'copy-path') return copyPath();
    if (act === 'expand') {
      edit(id, (a) => { a.expanded_system = true; });
      return renderPanel();
    }
    if (act === 'adopt') {
      edit(id, (a) => L.applyAdopt(a, S.prefill[item.item_id].adopt));
      return afterStructuralEdit();
    }
    if (act === 'count') {
      edit(id, (a) => {
        const key = 'count' + target.dataset.page;
        const n = Number(target.dataset.val);
        for (let i = n; i < a.answers[key]; i++) {
          delete a.answers[`ink${target.dataset.page}.${i}`];
          delete a.answers[`clear${target.dataset.page}.${i}`];
        }
        a.answers[key] = n;
      });
      return afterStructuralEdit();
    }
    if (act === 'set') {
      const field = target.dataset.field;
      const raw = target.dataset.val;
      const value = raw === 'true' ? true : raw === 'false' ? false : raw === 'null' ? null : raw;
      edit(id, (a) => {
        a[field] = value;
        if (field === 'readability' && value !== 'partial') a.alt_verdict = null;
        if (field === 'verdict' && a.alt_verdict === value) a.alt_verdict = null;
        if (field === 'verdict' && value === 'FAIL' && a.defects.length === 0) {
          a.defects.push({ object: '', reason_code: '', detail: '' });
        }
      });
      return afterStructuralEdit();
    }
    if (act === 'add-defect') {
      edit(id, (a) => a.defects.push({ object: '', reason_code: '', detail: '' }));
      return afterStructuralEdit();
    }
    if (act === 'del-defect') {
      edit(id, (a) => a.defects.splice(Number(target.dataset.idx), 1));
      return afterStructuralEdit();
    }
    if (act === 'confirm') return confirmCurrent();
    if (act === 'unconfirm') {
      edit(id, () => {});
      renderConfirmBar();
      renderList();
      return renderTop();
    }
  }

  function onInput(event) {
    const target = event.target;
    const id = S.selected;
    const field = target.dataset && target.dataset.field;
    if (!id || !field) return;
    if (field === 'answer') {
      edit(id, (a) => { a.answers[target.dataset.key] = target.value; });
      if (target.dataset.structural) return afterStructuralEdit();
    } else if (field === 'notes') edit(id, (a) => { a.notes = target.value; });
    else if (field === 'abstain_reason') edit(id, (a) => { a.abstain_reason = target.value; });
    else if (field === 'defect') {
      edit(id, (a) => { a.defects[Number(target.dataset.idx)][target.dataset.key] = target.value; });
    } else return;
    renderConfirmBar();
    renderList();
    renderTop();
  }

  function onChange(event) {
    const target = event.target;
    if (target.dataset && target.dataset.field === 'evidence_conflict') {
      edit(S.selected, (a) => {
        a.evidence_conflict = target.checked;
        if (!target.checked) a.abstain_reason = '';
      });
      afterStructuralEdit();
    }
  }

  function onKey(event) {
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName)) return;
    if (event.metaKey || event.ctrlKey || event.altKey || !S.selected) return;
    if (event.key === 'ArrowLeft') showPage((S.page[S.selected] || 1) - 1, true);
    else if (event.key === 'ArrowRight') showPage((S.page[S.selected] || 1) + 1, true);
    else if (event.key === 'j') stepItem(1);
    else if (event.key === 'k') stepItem(-1);
  }

  function bindEvents() {
    const app = $('#app');
    app.addEventListener('click', onClick);
    app.addEventListener('input', onInput);
    app.addEventListener('change', onChange);
    document.addEventListener('keydown', onKey);
    window.addEventListener('pagehide', flushSaves);
  }

  await boot();
})();
