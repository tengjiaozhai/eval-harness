"""在线评测第 1 步：生成单文件、零外部 CDN 的确定性在线质量仪表盘 HTML。

用法：
  .venv-geval/bin/python -m geval_lab.online.dashboard geval_lab/runs/online/last7d
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
from typing import Any


def _pct(val: float) -> str:
    return f"{val * 100:.1f}%"


def _safe_json_for_script(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def render_dashboard_html(summary: dict[str, Any], rules_clean: list[dict[str, Any]]) -> str:
    non_pass = [r for r in rules_clean if r["status"] in ("FAIL", "INCONCLUSIVE", "NOT_CHECKED")]
    payload = _safe_json_for_script({"summary": summary, "issues": non_pass[:500]})
    title = f"在线评测仪表盘 · {html.escape(str(summary.get('tag', 'online')))}"
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{title}</title>
<style>
  :root {{
    --bg: #f5f7fa; --surface: #fff; --surface-2: #f0f2f6; --border: #dde2ea;
    --text: #1b2230; --muted: #5d6a7e; --accent: #2563eb; --ok: #15803d;
    --warn: #b45309; --bad: #b91c1c; --mono: ui-monospace, SFMono-Regular, Menlo, monospace;
    --sans: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
  }}
  [data-theme="dark"] {{
    --bg: #10141c; --surface: #171d28; --surface-2: #1f2735; --border: #2d3748;
    --text: #e6ebf2; --muted: #98a4b8; --accent: #60a5fa; --ok: #4ade80;
    --warn: #fbbf24; --bad: #f87171;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: var(--sans); background: var(--bg); color: var(--text); line-height: 1.5; }}
  header {{
    position: sticky; top: 0; z-index: 5; background: var(--surface); border-bottom: 1px solid var(--border);
    padding: 12px 24px; display: flex; justify-content: space-between; align-items: center; gap: 12px;
  }}
  h1 {{ margin: 0; font-size: 16px; }}
  .sub {{ font-size: 12px; color: var(--muted); }}
  .container {{ max-width: 1280px; margin: 0 auto; padding: 20px 24px 60px; }}
  .grid-kpi {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin-bottom: 18px; }}
  .kpi {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px;
  }}
  .kpi .label {{ font-size: 12px; color: var(--muted); }}
  .kpi .val {{ font-size: 24px; font-weight: 700; margin: 4px 0 2px; font-variant-numeric: tabular-nums; }}
  .kpi .hint {{ font-size: 11.5px; color: var(--muted); }}
  section {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    padding: 16px 18px; margin-bottom: 16px;
  }}
  h2 {{ margin: 0 0 12px; font-size: 14px; display: flex; justify-content: space-between; align-items: center; }}
  .two-col {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
  @media (max-width: 900px) {{ .two-col {{ grid-template-columns: 1fr; }} }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }}
  th {{ color: var(--muted); font-weight: 600; background: var(--surface-2); position: sticky; top: 0; }}
  .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .tag {{
    display: inline-block; padding: 1px 6px; border-radius: 4px; font-size: 11px; font-weight: 600;
  }}
  .tag.ok {{ background: rgba(21,128,61,.14); color: var(--ok); }}
  .tag.warn {{ background: rgba(180,83,9,.14); color: var(--warn); }}
  .tag.bad {{ background: rgba(185,28,28,.14); color: var(--bad); }}
  .tag.info {{ background: rgba(37,99,235,.14); color: var(--accent); }}
  .bar-bg {{ height: 8px; background: var(--surface-2); border-radius: 99px; overflow: hidden; display: flex; min-width: 80px; }}
  .controls {{ display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }}
  input, select, button {{
    font-family: inherit; font-size: 12.5px; padding: 5px 10px; border-radius: 6px;
    border: 1px solid var(--border); background: var(--surface); color: var(--text);
  }}
  .mono {{ font-family: var(--mono); font-size: 11.5px; }}
  .scroll {{ max-height: 460px; overflow-y: auto; border: 1px solid var(--border); border-radius: 6px; }}
  .callout {{
    background: var(--surface-2); border-left: 3px solid var(--accent); padding: 10px 12px;
    border-radius: 6px; font-size: 12.5px; margin-bottom: 12px;
  }}
</style>
</head>
<body>
<header>
  <div>
    <h1>{title}</h1>
    <div class="sub" id="subtitle"></div>
  </div>
  <button id="btn-theme" type="button">明/暗主题</button>
</header>
<div class="container">
  <div class="callout">
    <strong>在线评测第 1 步（零 LLM 成本）：</strong>本页先建立「确定性观测仪表 + 四层数据清洗 + 分母准入率」。在把 LLM Judge 放上来之前，必须先看清：线上每天发生了什么、哪个版本在变好/变坏、以及哪些规则真的能拿到证据（拿不到证据的规则必须标 <code>N/A</code>，不能硬评）。
  </div>
  <div class="grid-kpi" id="kpis"></div>

  <div class="two-col">
    <section>
      <h2>按日趋势（弃判率 / FAIL 率 / 耗时）</h2>
      <div id="day-chart" style="margin-bottom:10px;"></div>
      <div style="overflow-x:auto;"><table><thead><tr>
        <th>日期</th><th class="num">文档</th><th class="num">Gate拦</th>
        <th class="num">FAIL%</th><th class="num">弃判%</th><th class="num">NC%</th><th class="num">P95(s)</th><th>版本</th>
      </tr></thead><tbody id="tbl-day"></tbody></table></div>
    </section>
    <section>
      <h2>按代码版本 (git_sha) 对比</h2>
      <div style="overflow-x:auto;"><table><thead><tr>
        <th>git_sha</th><th class="num">文档</th><th class="num">Gate拦</th>
        <th class="num">规则</th><th class="num">FAIL%</th><th class="num">弃判%</th><th class="num">NC%</th><th class="num">P50/P95(s)</th>
      </tr></thead><tbody id="tbl-sha"></tbody></table></div>
      <h2 style="margin-top:16px;">Langfuse 效率与契约健康度</h2>
      <div id="tel-box" class="sub" style="line-height:1.9;"></div>
    </section>
  </div>

  <section>
    <h2>四层清洗 &amp; 被测层准入率（分母体检）</h2>
    <div id="admission-box"></div>
  </section>

  <section>
    <h2>规则表现 &amp; 证据缺口清单（直接决定哪些字段值得补进 DB / Trace）</h2>
    <div class="scroll"><table><thead><tr>
      <th>规则 ID</th><th>预期来源</th><th class="num">总计</th><th class="num">PASS</th>
      <th class="num">FAIL</th><th class="num">弃判</th><th class="num">NC</th>
      <th class="num">非PASS有Langfuse证据</th><th>状态</th>
    </tr></thead><tbody id="tbl-gaps"></tbody></table></div>
  </section>

  <section>
    <h2>脱敏非 PASS 样本预览（供第 2 步 GEval 与第 3 步 15 条抽检）</h2>
    <div class="controls">
      <input id="f-q" type="text" placeholder="搜索规则/原因/说明…" />
      <select id="f-status">
        <option value="all">全部非 PASS</option>
        <option value="FAIL">FAIL</option>
        <option value="INCONCLUSIVE">INCONCLUSIVE</option>
        <option value="NOT_CHECKED">NOT_CHECKED</option>
      </select>
      <select id="f-ev">
        <option value="all">全部证据状态</option>
        <option value="yes">有 Langfuse 证据</option>
        <option value="no">无 Langfuse 证据 (N/A)</option>
      </select>
      <span id="f-count" class="sub" style="align-self:center;"></span>
    </div>
    <div class="scroll"><table><thead><tr>
      <th>日期/版本</th><th>规则 / 状态</th><th>说明（已脱敏）</th><th>Langfuse 证据预览</th>
    </tr></thead><tbody id="tbl-issues"></tbody></table></div>
  </section>
</div>
<script id="online-data" type="application/json">{payload}</script>
<script>
(function () {{
  const data = JSON.parse(document.getElementById('online-data').textContent);
  const S = data.summary;
  const esc = (x) => String(x == null ? '' : x).replace(/[&<>"']/g, (c) => ({{
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }}[c]));
  const pct = (v) => (Number(v || 0) * 100).toFixed(1) + '%';
  const sec = (ms) => (Number(ms || 0) / 1000).toFixed(0);
  const $ = (id) => document.getElementById(id);

  const curTheme = localStorage.getItem('online_eval_theme') || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  document.documentElement.setAttribute('data-theme', curTheme);
  $('btn-theme').addEventListener('click', () => {{
    const nxt = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', nxt);
    localStorage.setItem('online_eval_theme', nxt);
  }});

  $('subtitle').textContent = `数据范围: >= ${{S.since || '-'}} · 生成时间: ${{S.generated_at}} · 已脱敏掩蔽计数: ${{S.pii_patterns_redacted || 0}}`;

  const mc = S.langfuse_match_counts || {{}};
  const matched = (mc.exact_single_trace || 0) + (mc.matched_batch_subtree || 0);
  const kpis = [
    ['线上文档数', S.docs_total, `Gate 拦截 ${{S.gate_stopped_docs}} 份`],
    ['规则总判定', S.rules_total, `PASS ${{S.rule_status_counts.PASS}} / FAIL ${{S.rule_status_counts.FAIL}}`],
    ['弃判率 (INCONCLUSIVE)', pct(S.inc_rate), `${{S.rule_status_counts.INCONCLUSIVE}} 条`],
    ['故障未检率 (NOT_CHECKED)', pct(S.nc_rate), `${{S.rule_status_counts.NOT_CHECKED}} 条`],
    ['耗时 P50 / P95', `${{sec(S.elapsed_p50_ms)}}s / ${{sec(S.elapsed_p95_ms)}}s`, '端到端单份'],
    ['Langfuse 对齐率', `${{matched}}/${{S.docs_total}}`, `单跑精确 ${{mc.exact_single_trace || 0}} · 批量子树 ${{mc.matched_batch_subtree || 0}}`],
    ['Faithfulness 准入率', pct(S.admission.faithfulness_admission_rate), `${{S.admission.non_pass_with_langfuse_evidence}}/${{S.admission.non_pass_evaluable_for_actionability_clarity}} 非PASS有证据`],
  ];
  $('kpis').innerHTML = kpis.map(([l, v, h]) =>
    `<div class="kpi"><div class="label">${{esc(l)}}</div><div class="val">${{esc(v)}}</div><div class="hint">${{esc(h)}}</div></div>`
  ).join('');

  // 按日表格与 SVG 条形图
  const days = Object.entries(S.by_day || {{}});
  $('tbl-day').innerHTML = days.map(([d, v]) => `<tr>
    <td class="mono">${{esc(d)}}</td><td class="num">${{v.docs}}</td><td class="num">${{v.gate_stopped}}</td>
    <td class="num">${{pct(v.fail_rate)}}</td><td class="num">${{pct(v.inc_rate)}}</td><td class="num">${{pct(v.nc_rate)}}</td>
    <td class="num">${{sec(v.p95_ms)}}</td><td class="mono">${{esc(Object.keys(v.shas || {{}}).join(', '))}}</td>
  </tr>`).join('');

  if (days.length) {{
    const w = 520, h = 110, bw = Math.max(18, Math.floor((w - 40) / days.length) - 10);
    const maxR = Math.max(0.1, ...days.map(([, v]) => v.inc_rate + v.nc_rate));
    const bars = days.map(([d, v], i) => {{
      const x = 24 + i * (bw + 10);
      const hInc = Math.round((v.inc_rate / maxR) * 70);
      const hNc = Math.round((v.nc_rate / maxR) * 70);
      return `<rect x="${{x}}" y="${{85 - hInc}}" width="${{bw}}" height="${{hInc}}" fill="var(--warn)" rx="3"><title>${{d}} 弃判 ${{pct(v.inc_rate)}}</title></rect>` +
        `<rect x="${{x}}" y="${{85 - hInc - hNc}}" width="${{bw}}" height="${{hNc}}" fill="var(--bad)" rx="3"><title>${{d}} NC ${{pct(v.nc_rate)}}</title></rect>` +
        `<text x="${{x + bw/2}}" y="102" font-size="10" fill="var(--muted)" text-anchor="middle">${{d.slice(5)}}</text>`;
    }}).join('');
    $('day-chart').innerHTML = `<svg viewBox="0 0 ${{w}} ${{h}}" width="100%" style="max-width:560px;height:auto;">
      <line x1="18" y1="85" x2="${{w - 10}}" y2="85" stroke="var(--border)" />${{bars}}
    </svg><div class="sub">柱形：橙 = 弃判率 (INCONCLUSIVE)，红 = 未检率 (NOT_CHECKED)</div>`;
  }}

  // 按版本对比
  $('tbl-sha').innerHTML = Object.entries(S.by_git_sha || {{}}).map(([sha, v]) => `<tr>
    <td class="mono">${{esc(sha)}}</td><td class="num">${{v.docs}}</td><td class="num">${{v.gate_stopped}}</td>
    <td class="num">${{v.rules}}</td><td class="num">${{pct(v.fail_rate)}}</td><td class="num">${{pct(v.inc_rate)}}</td>
    <td class="num">${{pct(v.nc_rate)}}</td><td class="num">${{sec(v.p50_ms)}} / ${{sec(v.p95_ms)}}</td>
  </tr>`).join('');

  const tel = S.telemetry || {{}};
  $('tel-box').innerHTML = `
    已匹配文档数：<strong>${{tel.matched_docs || 0}}</strong>（共拉取 ${{S.langfuse_traces_fetched || 0}} 条 trace / 拆出 ${{S.langfuse_subtrees_extracted || 0}} 棵 run 子树）<br/>
    总 Input / Output Tokens：<strong>${{(tel.input_tokens || 0).toLocaleString()}}</strong> / <strong>${{(tel.output_tokens || 0).toLocaleString()}}</strong>（单份均值 ${{tel.avg_input_tokens_per_doc || 0}} / ${{tel.avg_output_tokens_per_doc || 0}}）<br/>
    LLM / Vision 调用数：<strong>${{tel.llm_calls || 0}}</strong> · HTTP 异常：<strong>${{tel.http_errors || 0}}</strong> ·
    SDK json_parse 失败：<strong>${{tel.sdk_json_parse_failures || 0}}</strong> · schema 不符：<strong>${{tel.sdk_schema_mismatch_failures || 0}}</strong>
  `;

  const adm = S.admission || {{}};
  $('admission-box').innerHTML = `<div style="font-size:13px;line-height:1.8;">
    • 可用于第 2 步 <code>actionability</code> / <code>clarity_redline</code> / <code>consistency</code> 的非 PASS 说明：<strong>${{adm.non_pass_evaluable_for_actionability_clarity}}</strong> 条（FAIL ${{S.rule_status_counts.FAIL}} + INCONCLUSIVE ${{S.rule_status_counts.INCONCLUSIVE}}）<br/>
    • 其中<strong>已关联到 Langfuse 证据（可评 <code>faithfulness</code>）</strong>：<strong>${{adm.non_pass_with_langfuse_evidence}}</strong> 条（准入率 <strong>${{pct(adm.faithfulness_admission_rate)}}</strong>）<br/>
    • 无 Langfuse 证据（<strong>必须标 <code>N/A</code>，不进 <code>faithfulness</code> 分母</strong>）：<strong>${{adm.non_pass_without_evidence_na}}</strong> 条（预期 LLM/Vision ${{adm.non_pass_llm_expected}} 条、纯 Python LocalProbe ${{adm.non_pass_python_expected}} 条）
  </div>`;

  // 证据缺口清单
  const gapTag = (g) => {{
    if (g.gap_reason === 'ok_partial_langfuse') return '<span class="tag ok">部分可用</span>';
    if (g.gap_reason === 'langfuse_missing_or_unmatched') return '<span class="tag warn">缺关联/未匹配</span>';
    return '<span class="tag bad">纯Python无输出</span>';
  }};
  $('tbl-gaps').innerHTML = (S.evidence_gaps || []).map((g) => `<tr>
    <td class="mono">${{esc(g.rule_id)}}</td>
    <td><span class="tag info">${{esc(g.source)}}</span></td>
    <td class="num">${{g.total}}</td><td class="num">${{g.pass}}</td>
    <td class="num">${{g.fail}}</td><td class="num">${{g.inconclusive}}</td><td class="num">${{g.not_checked}}</td>
    <td class="num">${{g.non_pass_with_lf}} / ${{g.non_pass_total}}</td>
    <td>${{gapTag(g)}}</td>
  </tr>`).join('');

  // 非 PASS 预览筛选
  function renderIssues() {{
    const q = $('f-q').value.trim().toLowerCase();
    const st = $('f-status').value;
    const ev = $('f-ev').value;
    const rows = (data.issues || []).filter((x) => {{
      if (st !== 'all' && x.status !== st) return false;
      if (ev === 'yes' && !x.has_langfuse_evidence) return false;
      if (ev === 'no' && x.has_langfuse_evidence) return false;
      if (q && !(`${{x.rule_id}} ${{x.reason_code}} ${{x.message}} ${{x.langfuse_evidence_summary}}`.toLowerCase().includes(q))) return false;
      return true;
    }});
    $('f-count').textContent = `显示 ${{rows.length}} / ${{data.issues.length}} 条`;
    $('tbl-issues').innerHTML = rows.slice(0, 200).map((x) => `<tr>
      <td class="mono">${{esc(x.day)}}<br/>${{esc(x.git_sha)}}<br/>${{esc(x.template_id)}}</td>
      <td><span class="mono">${{esc(x.rule_id)}}</span><br/><span class="tag ${{x.status==='FAIL'?'bad':'warn'}}">${{esc(x.status)}}</span><br/><span class="sub">${{esc(x.langfuse_match)}}</span></td>
      <td>${{esc(x.message)}}</td>
      <td class="mono">${{x.has_langfuse_evidence ? esc(x.langfuse_evidence_summary.slice(0, 240)) : '<span class="sub">N/A</span>'}}</td>
    </tr>`).join('');
  }}
  ['f-q', 'f-status', 'f-ev'].forEach((id) => $(id).addEventListener('input', renderIssues));
  renderIssues();
}})();
</script>
</body>
</html>
"""


def build_dashboard(run_dir: Path) -> Path:
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    rules_clean = [
        json.loads(line)
        for line in (run_dir / "rules_clean.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    out_path = run_dir / "dashboard.html"
    out_path.write_text(render_dashboard_html(summary, rules_clean), encoding="utf-8")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="生成在线评测第 1 步确定性 HTML 仪表盘")
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    out_path = build_dashboard(args.run_dir)
    print(f"Wrote online eval dashboard -> {out_path}")


if __name__ == "__main__":
    main()
