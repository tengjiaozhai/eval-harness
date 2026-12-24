"""路线 A 第 2 步：将 DeepEval GEval 线上评分汇总为单文件交互式 HTML 报告。

用法：
  .venv-geval/bin/python -m geval_lab.online.report_geval geval_lab/runs/online/last7d
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
from typing import Any

DIMENSIONS = ("actionability", "clarity_redline", "consistency", "faithfulness")
DIM_LABELS = {
    "actionability": "定位可执行性",
    "clarity_redline": "清晰度与红线",
    "consistency": "结论动作自洽",
    "faithfulness": "证据忠实度（CTX门控）",
}


def _safe_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def render_geval_report_html(summary: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    payload = _safe_json({"summary": summary, "rows": rows, "labels": DIM_LABELS})
    title = f"在线 GEval 评分报告 · {html.escape(str(summary.get('rubric_version', '')))}"
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{title}</title>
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
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:12px; margin-bottom:16px; }}
  .card {{ background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:14px 16px; margin-bottom:16px; }}
  .kpi-title {{ font-size:13px; font-weight:600; display:flex; justify-content:space-between; }}
  .kpi-big {{ font-size:26px; font-weight:700; margin:6px 0 4px; font-variant-numeric:tabular-nums; }}
  .bar {{ height:10px; border-radius:99px; overflow:hidden; display:flex; background:var(--surface-2); margin:8px 0 6px; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
  th, td {{ padding:8px 10px; border-bottom:1px solid var(--border); text-align:left; vertical-align:top; }}
  th {{ background:var(--surface-2); color:var(--muted); position:sticky; top:0; }}
  .num {{ text-align:right; font-variant-numeric:tabular-nums; }}
  .tag {{ display:inline-block; padding:1px 6px; border-radius:4px; font-size:11px; font-weight:700; }}
  .s2 {{ background:rgba(21,128,61,.15); color:var(--ok); }}
  .s1 {{ background:rgba(180,83,9,.15); color:var(--warn); }}
  .s0 {{ background:rgba(185,28,28,.15); color:var(--bad); }}
  .sna {{ background:var(--surface-2); color:var(--muted); }}
  .scroll {{ max-height:540px; overflow-y:auto; border:1px solid var(--border); border-radius:6px; }}
  input, select, button {{ font-family:inherit; font-size:12.5px; padding:5px 10px; border-radius:6px; border:1px solid var(--border); background:var(--surface); color:var(--text); }}
  .mono {{ font-family:var(--mono); font-size:11.5px; }}
  details summary {{ cursor:pointer; color:var(--accent); font-size:12px; }}
</style>
</head>
<body>
<header>
  <div>
    <h1>{title}</h1>
    <div class="sub" id="sub"></div>
  </div>
  <button id="btn-theme" type="button">明/暗主题</button>
</header>
<div class="wrap">
  <div class="kpis" id="dim-cards"></div>
  <div class="card">
    <h2 style="margin:0 0 10px;font-size:14px;">按规则解释质量排行（按低分 0/1 数降序）</h2>
    <div style="overflow-x:auto;"><table><thead><tr>
      <th>规则 ID</th><th class="num">评测次数</th><th class="num">0/1低分项</th>
      <th class="num">可执行</th><th class="num">清晰红线</th><th class="num">自洽</th><th class="num">忠实度</th>
    </tr></thead><tbody id="tbl-rules"></tbody></table></div>
  </div>
  <div class="card">
    <h2 style="margin:0 0 10px;font-size:14px;">逐条 GEval 评分与 CoT 理由（第 3 步人工抽检前先看机器分布）</h2>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
      <input id="q" placeholder="搜索规则/说明/理由…" />
      <select id="f-dim"><option value="all">任意维度</option><option value="low">含 0 分</option><option value="partial">含 1 分</option><option value="na">faithfulness=N/A</option></select>
      <span id="cnt" class="sub" style="align-self:center;"></span>
    </div>
    <div class="scroll"><table><thead><tr>
      <th>ID / 规则 / 状态</th><th>说明（脱敏）</th>
      <th>可执行</th><th>清晰红线</th><th>自洽</th><th>忠实度</th>
    </tr></thead><tbody id="tbl-rows"></tbody></table></div>
  </div>
</div>
<script id="geval-data" type="application/json">{payload}</script>
<script>
(function () {{
  const D = JSON.parse(document.getElementById('geval-data').textContent);
  const S = D.summary;
  const DIMS = ['actionability', 'clarity_redline', 'consistency', 'faithfulness'];
  const esc = (x) => String(x == null ? '' : x).replace(/[&<>"']/g, (c) => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
  const pct = (v) => v == null ? '—' : (Number(v) * 100).toFixed(1) + '%';
  const $ = (id) => document.getElementById(id);

  document.documentElement.setAttribute('data-theme', localStorage.getItem('online_eval_theme') || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'));
  $('btn-theme').onclick = () => {{
    const nxt = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', nxt);
    localStorage.setItem('online_eval_theme', nxt);
  }};

  $('sub').textContent = `模型: ${{S.model}} · 样本: ${{S.items_total}} 条真实线上非 PASS · Tokens: ${{(S.tokens.input || 0).toLocaleString()}} in / ${{(S.tokens.output || 0).toLocaleString()}} out · 尚未经过人工一致率校准（勿直接当真理）`;

  $('dim-cards').innerHTML = DIMS.map((k) => {{
    const st = S.dimensions[k] || {{}};
    const d = st.dist || {{}};
    const tot = st.total || 1;
    const seg = (n, col) => `<span style="width:${{((n || 0) / tot * 100).toFixed(1)}}%;background:${{col}};"></span>`;
    return `<div class="card" style="margin:0;">
      <div class="kpi-title"><span>${{esc(D.labels[k])}}</span><span class="sub">可评 ${{st.evaluable}}/${{st.total}}</span></div>
      <div class="kpi-big">${{st.mean_score == null ? '—' : st.mean_score.toFixed(2)}} <span class="sub" style="font-size:13px;">/ 2.00 · 2分率 ${{pct(st.pass_rate_strict)}}</span></div>
      <div class="bar">${{seg(d['2'], 'var(--ok)')}}${{seg(d['1'], 'var(--warn)')}}${{seg(d['0'], 'var(--bad)')}}${{seg(d['N/A'], 'var(--border)')}}</div>
      <div class="sub">2:${{d['2']||0}} · 1:${{d['1']||0}} · 0:${{d['0']||0}} · N/A:${{d['N/A']||0}} (${{pct(st.na_rate)}}) · ERR:${{d['ERROR']||0}}</div>
    </div>`;
  }}).join('');

  $('tbl-rules').innerHTML = (S.by_rule || []).map((r) => `<tr>
    <td class="mono">${{esc(r.rule_id)}}</td><td class="num">${{r.evals}}</td><td class="num">${{r.low_0_or_1}}</td>
    <td class="num">${{r.means.actionability ?? '—'}}</td><td class="num">${{r.means.clarity_redline ?? '—'}}</td>
    <td class="num">${{r.means.consistency ?? '—'}}</td><td class="num">${{r.means.faithfulness ?? 'N/A'}}</td>
  </tr>`).join('');

  const cell = (obj) => {{
    if (!obj) return '';
    const s = obj.score;
    const cls = s === 2 ? 's2' : (s === 1 ? 's1' : (s === 0 ? 's0' : 'sna'));
    const txt = s === 'N/A' ? 'N/A' : (s === 'ERROR' ? 'ERR' : String(s));
    const reason = obj.reason || obj.error || '';
    return `<span class="tag ${{cls}}">${{esc(txt)}}</span>` + (reason ? `<details><summary>理由</summary><div class="sub">${{esc(reason)}}</div></details>` : '');
  }};

  function renderRows() {{
    const q = $('q').value.trim().toLowerCase();
    const f = $('f-dim').value;
    const list = (D.rows || []).filter((r) => {{
      const sc = DIMS.map((k) => r.scores[k].score);
      if (f === 'low' && !sc.includes(0)) return false;
      if (f === 'partial' && !sc.includes(1)) return false;
      if (f === 'na' && r.scores.faithfulness.score !== 'N/A') return false;
      if (q) {{
        const hay = [r.sample_id, r.rule_id, r.message, ...DIMS.map((k) => r.scores[k].reason || '')].join(' ').toLowerCase();
        if (!hay.includes(q)) return false;
      }}
      return true;
    }});
    $('cnt').textContent = `显示 ${{list.length}} / ${{D.rows.length}} 条`;
    $('tbl-rows').innerHTML = list.map((r) => `<tr>
      <td class="mono">${{esc(r.sample_id)}}<br/>${{esc(r.rule_id)}}<br/><span class="sub">${{esc(r.status)}} · ${{esc(r.git_sha)}}</span></td>
      <td>${{esc(r.message)}}</td>
      ${{DIMS.map((k) => `<td>${{cell(r.scores[k])}}</td>`).join('')}}
    </tr>`).join('');
  }}
  ['q', 'f-dim'].forEach((id) => $(id).addEventListener('input', renderRows));
  renderRows();
}})();
</script>
</body>
</html>
"""


def build_geval_report(run_dir: Path, version: str = "online-v1") -> Path:
    summary = json.loads((run_dir / f"geval_summary_{version}.json").read_text(encoding="utf-8"))
    rows = [
        json.loads(line)
        for line in (run_dir / f"geval_scores_{version}.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    out = run_dir / f"geval_report_{version}.html"
    out.write_text(render_geval_report_html(summary, rows), encoding="utf-8")
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--version", default="online-v1")
    args = parser.parse_args()
    out = build_geval_report(args.run_dir, args.version)
    print(f"Wrote GEval report -> {out}")


if __name__ == "__main__":
    main()
