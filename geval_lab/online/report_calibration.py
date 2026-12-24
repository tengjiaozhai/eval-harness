"""第 4 步：生成单文件、零外部 CDN 的交互式人机一致率校准总看板 HTML。"""

from __future__ import annotations

import json
from typing import Any


def _safe_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def render_calibration_report_html(lab: dict[str, Any]) -> str:
    payload = _safe_json(lab)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>G-Eval 人机一致率校准总看板</title>
<style>
  :root {{
    --bg:#f5f7fa; --surface:#fff; --surface-2:#f0f2f6; --border:#dde2ea;
    --text:#1b2230; --muted:#5d6a7e; --accent:#2563eb; --ok:#15803d; --warn:#b45309; --bad:#b91c1c;
    --mono:ui-monospace,SFMono-Regular,Menlo,monospace;
    --sans:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
  }}
  [data-theme="dark"] {{
    --bg:#10141c; --surface:#171d28; --surface-2:#1f2735; --border:#2d3748;
    --text:#e6ebf2; --muted:#98a4b8; --accent:#60a5fa; --ok:#4ade80; --warn:#fbbf24; --bad:#f87171;
  }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:var(--sans); background:var(--bg); color:var(--text); line-height:1.5; }}
  header {{ position:sticky; top:0; z-index:5; background:var(--surface); border-bottom:1px solid var(--border); padding:12px 24px; display:flex; justify-content:space-between; align-items:center; }}
  h1 {{ margin:0; font-size:16px; }}
  .sub {{ font-size:12px; color:var(--muted); }}
  .wrap {{ max-width:1320px; margin:0 auto; padding:20px 24px 60px; }}
  .card {{ background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:16px 18px; margin-bottom:16px; }}
  h2 {{ margin:0 0 12px; font-size:14.5px; }}
  .grid-2 {{ display:grid; grid-template-columns:1fr 1fr; gap:16px; }}
  .grid-3 {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(260px,1fr)); gap:12px; }}
  @media (max-width:920px) {{ .grid-2 {{ grid-template-columns:1fr; }} }}
  table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
  th, td {{ padding:7px 9px; border-bottom:1px solid var(--border); text-align:left; vertical-align:top; }}
  th {{ background:var(--surface-2); color:var(--muted); font-weight:600; }}
  .num {{ text-align:right; font-variant-numeric:tabular-nums; }}
  .big {{ font-size:26px; font-weight:700; margin:4px 0; }}
  .warn-box {{ background:rgba(180,83,9,.1); border-left:3px solid var(--warn); padding:10px 12px; border-radius:6px; font-size:12.5px; margin-bottom:16px; }}
  .cm {{ border-collapse:collapse; font-size:11.5px; width:auto; margin-top:6px; }}
  .cm td, .cm th {{ border:1px solid var(--border); padding:4px 9px; text-align:center; min-width:38px; }}
  .mono {{ font-family:var(--mono); font-size:11.5px; }}
  .tag {{ display:inline-block; padding:1px 6px; border-radius:4px; font-size:11px; font-weight:600; }}
  .ok {{ background:rgba(21,128,61,.14); color:var(--ok); }}
  .bad {{ background:rgba(185,28,28,.14); color:var(--bad); }}
  .warn {{ background:rgba(180,83,9,.14); color:var(--warn); }}
  button, select {{ font-family:inherit; font-size:12.5px; padding:5px 10px; border-radius:6px; border:1px solid var(--border); background:var(--surface); color:var(--text); cursor:pointer; }}
  .scroll {{ max-height:420px; overflow-y:auto; border:1px solid var(--border); border-radius:6px; }}
</style>
</head>
<body>
<header>
  <div>
    <h1>G-Eval / DAGMetric 人机一致率校准总看板</h1>
    <div class="sub" id="sub"></div>
  </div>
  <button id="btn-theme" type="button">明/暗主题</button>
</header>
<div class="wrap">
  <div class="warn-box" id="caveat"></div>

  <div class="card">
    <h2>1. 版本演进曲线：v1（含数据层污染）→ v2（已清洗）→ v3（DAGMetric 二元树）</h2>
    <div id="evo-chart" style="margin-bottom:12px;"></div>
    <table><thead><tr>
      <th>版本</th><th class="num">耗时(s)</th><th class="num">Macro Po(3档)</th>
      <th class="num">Macro 二元严格 κ</th><th class="num">Macro QWK</th><th class="num">Macro Spearman ρ</th>
    </tr></thead><tbody id="tbl-evo"></tbody></table>
  </div>

  <div class="card">
    <h2>2. 分维度对比与 3×3 混淆矩阵（行=人工，列=机器）</h2>
    <div style="margin-bottom:10px;">
      查看版本：<select id="sel-ver"></select>
    </div>
    <table><thead><tr>
      <th>维度</th><th class="num">配对 n</th><th class="num">人未知 / 机N/A</th>
      <th class="num">Raw Po</th><th class="num">κ(3档)</th><th class="num">κ(二元严)</th>
      <th class="num">QWK</th><th class="num">Spearman ρ</th><th class="num">差评 P/R/F1</th>
    </tr></thead><tbody id="tbl-dims"></tbody></table>
    <div class="grid-3" id="cm-grid" style="margin-top:14px;"></div>
  </div>

  <div class="grid-2">
    <div class="card">
      <h2>3. 跨模型异构 Judge 对比（v2 同批 15 条）</h2>
      <table><thead><tr>
        <th>模型</th><th class="num">耗时(s)</th><th class="num">Po(3档)</th>
        <th class="num">二元严 κ</th><th class="num">QWK</th><th class="num">Spearman ρ</th>
      </tr></thead><tbody id="tbl-models"></tbody></table>
      <h2 style="margin-top:14px;">Judge 间两两一致率矩阵（QWK / κ_bin）</h2>
      <div id="tbl-matrix"></div>
    </div>

    <div class="card">
      <h2>4. 三项偏差体检（D44 · claude-haiku-5-5）</h2>
      <div class="grid-3" id="bias-cards" style="grid-template-columns:1fr;"></div>
    </div>
  </div>

  <div class="card">
    <h2>5. 逐条人机分歧复盘（按所选版本）</h2>
    <div class="scroll"><table><thead><tr>
      <th>样本 / 维度</th><th>人 → 机</th><th>方向</th><th>说明（脱敏）</th><th>人工备注 / Judge 理由</th>
    </tr></thead><tbody id="tbl-dis"></tbody></table></div>
  </div>
</div>
<script id="lab-data" type="application/json">{payload}</script>
<script>
(function () {{
  const L = JSON.parse(document.getElementById('lab-data').textContent);
  const esc = (x) => String(x == null ? '' : x).replace(/[&<>"']/g, (c) => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
  const fmt = (v) => v == null ? '—' : Number(v).toFixed(3);
  const pct = (v) => v == null ? '—' : (Number(v) * 100).toFixed(1) + '%';
  const $ = (id) => document.getElementById(id);
  const DIM_NAMES = {{ actionability:'定位可执行性', clarity_redline:'清晰度与红线', consistency:'结论动作自洽', faithfulness:'证据忠实度' }};

  document.documentElement.setAttribute('data-theme', localStorage.getItem('online_eval_theme') || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'));
  $('btn-theme').onclick = () => {{
    const nxt = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', nxt);
    localStorage.setItem('online_eval_theme', nxt);
  }};

  $('sub').textContent = `样本量: ${{L.sample_size}} 条真实线上样本 · 生成时间: ${{L.generated_at}}`;
  $('caveat').innerHTML = `<strong>方法论边界说明：</strong>${{esc(L.annotation_caveat)}}`;

  // 1. 演进表 + SVG 柱状对比图
  const vers = Object.entries(L.versions);
  $('tbl-evo').innerHTML = vers.map(([k, v]) => `<tr>
    <td><strong>${{esc(v.label)}}</strong></td>
    <td class="num">${{v.elapsed_s ?? '—'}}</td>
    <td class="num">${{pct(v.eval.macro.raw_agreement_3)}}</td>
    <td class="num"><strong>${{fmt(v.eval.macro.kappa_binary_strict)}}</strong></td>
    <td class="num"><strong>${{fmt(v.eval.macro.qwk)}}</strong></td>
    <td class="num">${{fmt(v.eval.macro.spearman_rho)}}</td>
  </tr>`).join('');

  const svgW = 680, svgH = 140;
  const grpW = svgW / vers.length;
  const barHtml = vers.map(([k, v], i) => {{
    const cx = i * grpW + grpW / 2;
    const drawBar = (val, dx, color, lbl) => {{
      const num = val == null ? 0 : Math.max(-0.2, Math.min(1.0, val));
      const base = 100;
      const h = Math.round(num * 75);
      const y = h >= 0 ? base - h : base;
      return `<rect x="${{cx + dx}}" y="${{y}}" width="26" height="${{Math.abs(h)}}" fill="${{color}}" rx="3" />` +
        `<text x="${{cx + dx + 13}}" y="${{y - 4}}" font-size="10" fill="var(--text)" text-anchor="middle">${{val == null ? '—' : val.toFixed(2)}}</text>` +
        `<text x="${{cx + dx + 13}}" y="116" font-size="9.5" fill="var(--muted)" text-anchor="middle">${{lbl}}</text>`;
    }};
    return drawBar(v.eval.macro.kappa_binary_strict, -32, 'var(--accent)', 'κ_bin') +
      drawBar(v.eval.macro.qwk, 4, 'var(--ok)', 'QWK') +
      `<text x="${{cx}}" y="133" font-size="11" fill="var(--text)" font-weight="600" text-anchor="middle">${{esc(v.label)}}</text>`;
  }}).join('');
  $('evo-chart').innerHTML = `<svg viewBox="0 0 ${{svgW}} ${{svgH}}" width="100%" style="max-width:720px;height:auto;">
    <line x1="20" y1="100" x2="${{svgW - 20}}" y2="100" stroke="var(--border)" />
    <line x1="20" y1="43.75" x2="${{svgW - 20}}" y2="43.75" stroke="var(--ok)" stroke-dasharray="4 4" opacity="0.5" />
    <text x="${{svgW - 18}}" y="40" font-size="9.5" fill="var(--ok)" text-anchor="end">0.75 参考线</text>
    ${{barHtml}}
  </svg>`;

  // 2. 版本选择器 -> 维度明细 + 混淆矩阵 + 分歧表
  $('sel-ver').innerHTML = vers.map(([k, v]) => `<option value="${{k}}">${{esc(v.label)}}</option>`).join('');
  $('sel-ver').value = 'v2_geval_haiku';

  function renderVer(key) {{
    const ev = L.versions[key].eval;
    const dims = Object.entries(ev.dimensions);
    $('tbl-dims').innerHTML = dims.map(([d, st]) => {{
      const p = st.bad_case_prf || {{}};
      const prf = `${{p.precision == null ? '—' : p.precision.toFixed(2)}} / ${{p.recall == null ? '—' : p.recall.toFixed(2)}} / ${{p.f1 == null ? '—' : p.f1.toFixed(2)}}`;
      const warn = (w) => w ? ` <span class="tag warn">${{esc(w)}}</span>` : '';
      return `<tr>
        <td><strong>${{esc(DIM_NAMES[d] || d)}}</strong></td>
        <td class="num">${{st.paired_n}}</td>
        <td class="num">${{st.human_unknown_count}} / ${{st.machine_na_count}}</td>
        <td class="num">${{pct(st.raw_agreement_3)}}</td>
        <td class="num">${{fmt(st.kappa_3)}}${{warn(st.kappa_3_warn)}}</td>
        <td class="num"><strong>${{fmt(st.kappa_binary_strict)}}</strong>${{warn(st.kappa_binary_strict_warn)}}</td>
        <td class="num"><strong>${{fmt(st.qwk)}}</strong>${{warn(st.qwk_warn)}}</td>
        <td class="num">${{fmt(st.spearman_rho)}}</td>
        <td class="num mono">${{prf}}</td>
      </tr>`;
    }}).join('');

    $('cm-grid').innerHTML = dims.map(([d, st]) => {{
      const m = st.confusion_3x3;
      const cell = (v, diag) => `<td style="background:${{v ? (diag ? 'rgba(21,128,61,.18)' : 'rgba(185,28,28,.14)') : 'transparent'}};font-weight:${{v ? 700 : 400}}">${{v}}</td>`;
      return `<div style="border:1px solid var(--border);border-radius:8px;padding:10px;">
        <div style="font-weight:600;font-size:12.5px;">${{esc(DIM_NAMES[d] || d)}}</div>
        <table class="cm"><tr><th>人\\机</th><th>0</th><th>1</th><th>2</th></tr>
        ${{[0,1,2].map((i) => `<tr><th>${{i}}</th>${{cell(m[i][0], i===0)}}${{cell(m[i][1], i===1)}}${{cell(m[i][2], i===2)}}</tr>`).join('')}}
        </table></div>`;
    }}).join('');

    const dis = ev.disagreements || [];
    $('tbl-dis').innerHTML = dis.length ? dis.map((x) => `<tr>
      <td class="mono">${{esc(x.sample_id)}}<br/>${{esc(DIM_NAMES[x.dimension] || x.dimension)}}</td>
      <td class="mono"><strong>${{x.human}} → ${{x.machine}}</strong></td>
      <td><span class="tag ${{x.kind==='judge_stricter'?'bad':'warn'}}">${{x.kind==='judge_stricter'?'Judge更严':'Judge更松'}}</span></td>
      <td>${{esc(x.message.slice(0, 140))}}</td>
      <td class="sub"><strong>人：</strong>${{esc(x.human_note || '—')}}<br/><strong>机：</strong>${{esc(x.machine_reason || '—')}}</td>
    </tr>`).join('') : '<tr><td colspan="5" class="sub">无分歧</td></tr>';
  }}
  $('sel-ver').addEventListener('change', (e) => renderVer(e.target.value));
  renderVer('v2_geval_haiku');

  // 3. 多模型矩阵
  $('tbl-models').innerHTML = Object.entries(L.models_v2).map(([m, v]) => `<tr>
    <td class="mono">${{esc(m)}}</td><td class="num">${{v.elapsed_s}}</td>
    <td class="num">${{pct(v.eval.macro.raw_agreement_3)}}</td>
    <td class="num"><strong>${{fmt(v.eval.macro.kappa_binary_strict)}}</strong></td>
    <td class="num"><strong>${{fmt(v.eval.macro.qwk)}}</strong></td>
    <td class="num">${{fmt(v.eval.macro.spearman_rho)}}</td>
  </tr>`).join('');

  const mnames = Object.keys(L.judge_pairwise_matrix);
  $('tbl-matrix').innerHTML = `<table><thead><tr><th>Judge</th>${{mnames.map((n) => `<th class="mono">${{esc(n)}}</th>`).join('')}}</tr></thead><tbody>` +
    mnames.map((a) => `<tr><th class="mono">${{esc(a)}}</th>${{mnames.map((b) => {{
      const cell = L.judge_pairwise_matrix[a][b];
      return `<td class="num mono">${{fmt(cell.qwk)}} / ${{fmt(cell.kappa_bin)}}</td>`;
    }}).join('')}}</tr>`).join('') + '</tbody></table>';

  // 4. 偏差体检卡
  const sc = L.bias_audit.self_consistency;
  const vb = L.bias_audit.verbosity;
  const pos = L.bias_audit.position;
  $('bias-cards').innerHTML = `
    <div style="border:1px solid var(--border);border-radius:8px;padding:10px;">
      <div class="sub">自一致率 (n=${{sc.repeats}}，参考 ≥ 95%)</div>
      <div class="big">${{pct(sc.overall_exact_match_rate)}}</div>
      <div class="sub">${{Object.entries(sc.dimensions).map(([d, x]) => `${{DIM_NAMES[d]}}: ${{pct(x.exact_match_rate)}} (极差max=${{x.max_range}})`).join(' · ')}}</div>
    </div>
    <div style="border:1px solid var(--border);border-radius:8px;padding:10px;">
      <div class="sub">长度偏差（注水版 − 原版均分差 Δ，参考 |Δ| ≤ 0.05）</div>
      <div class="big">清晰 ${{vb.clarity_redline.mean_delta_band}} / 可执行 ${{vb.actionability.mean_delta_band}}</div>
      <div class="sub">注水涨分率：可执行 ${{pct(vb.actionability.bloated_higher_rate)}} · 清晰 ${{pct(vb.clarity_redline.bloated_higher_rate)}} · 自洽 ${{pct(vb.consistency.bloated_higher_rate)}}（共 ${{vb.actionability.pairs}} 对）</div>
    </div>
    <div style="border:1px solid var(--border);border-radius:8px;padding:10px;">
      <div class="sub">位置偏差（A/B 交换顺序翻转率，参考 ≤ 10%）</div>
      <div class="big">${{pct(pos.position_flip_rate)}} <span class="sub" style="font-size:13px;">(${{pos.position_flip_count}}/${{pos.pairs}} 对翻转)</span></div>
      <div class="sub">一致选原版 ${{pos.consistent_orig_wins}} · 一致选注水 ${{pos.consistent_bloated_wins}} · 一致平局 ${{pos.consistent_ties}}</div>
    </div>
  `;
}})();
</script>
</body>
</html>
"""
