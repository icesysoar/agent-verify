import html
import json
from typing import Dict, List, Any


def _esc(s: Any) -> str:
    return html.escape(str(s))


def build_summary(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(records)
    return {
        "total": total,
        "assert_pass": sum(1 for r in records if r["assert_pass"]),
        "supervisor_pass": sum(1 for r in records if r["supervisor"].verdict == "PASS"),
        "avg_score": round(sum(r["supervisor"].score for r in records) / total, 1) if total else 0,
    }


CSS = """
body{font-family:-apple-system,Segoe UI,Roboto,'Microsoft YaHei',sans-serif;background:#f6f7f9;color:#1f2329;margin:0;padding:24px;}
h1{font-size:20px;margin:0 0 8px}
h2{font-size:16px;font-weight:500;margin:24px 0 10px;color:#374151}
.meta{color:#6b7280;font-size:13px;margin-bottom:16px}
.kpi{display:flex;gap:12px;margin-bottom:20px;flex-wrap:wrap}
.k{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:12px 18px;min-width:90px;text-align:center}
.kv{font-size:22px;font-weight:700;color:#2563eb}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:14px 16px;margin-bottom:12px}
.chead{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.cid{font-weight:700;color:#2563eb}
.cname{font-weight:600}
.badge{padding:2px 8px;border-radius:999px;font-size:12px}
.b-ok{background:#dcfce7;color:#166534}
.b-bad{background:#fee2e2;color:#991b1b}
.b-sv{background:#e0e7ff;color:#3730a3}
.ctask{color:#374151;font-size:13px;margin:6px 0}
.flags{color:#6b7280;font-size:12px;margin-bottom:6px}
.alist{margin:6px 0;padding-left:18px;font-size:13px}
.alist .ok{color:#166534}.alist .bad{color:#991b1b}
.sv{font-size:13px;color:#374151;background:#f3f4f6;border-radius:6px;padding:6px 8px;margin:6px 0}
.out{font-size:12px;color:#4b5563;white-space:pre-wrap;background:#fafafa;border-left:3px solid #cbd5e1;padding:6px 8px}
.matrix-table{width:100%;border-collapse:collapse;font-size:13px;margin-bottom:16px}
.matrix-table th,.matrix-table td{padding:6px 10px;text-align:center;border-bottom:1px solid #e5e7eb}
.matrix-table th{font-weight:500;color:#6b7280;font-size:12px}
.matrix-table .hi{background:#dcfce7;color:#166534;font-weight:500}
.matrix-table .lo{background:#fee2e2;color:#991b1b;font-weight:500}
.matrix-table .mid{background:#fef3c7;color:#92400e}
.matrix-case{font-weight:500;text-align:left;color:#1f2329;font-size:14px;padding-top:10px;border-top:2px solid #e5e7eb}
.iter-badge{background:#fef3c7;color:#92400e;padding:1px 6px;border-radius:999px;font-size:11px;margin-left:6px}
.iter-row{font-size:12px;color:#6b7280;padding:2px 0;border-left:2px solid #e5e7eb;margin:4px 0 4px 12px;padding-left:10px}
"""


def _build_matrix_table(records, flag_names):
    """为 Flag 矩阵模式生成对比表格 HTML。"""
    by_case = {}
    for r in records:
        cid = r["case"].id
        by_case.setdefault(cid, []).append(r)

    rows = []
    for cid, recs in by_case.items():
        recs.sort(key=lambda r: r.get("combo_label", ""))
        scores = [r["supervisor"].score for r in recs]
        s_min, s_max = min(scores), max(scores)
        case_name = recs[0]["case"].name
        rows.append(f'<tr><td colspan="{len(flag_names)+4}" class="matrix-case">'
                    f'{_esc(cid)} — {_esc(case_name)} '
                    f'(评分范围 {s_min:.0f}-{s_max:.0f}, delta={s_max-s_min:.0f})</td></tr>')
        for r in recs:
            sv = r["supervisor"]
            score = sv.score
            cls = "hi" if score == s_max else ("lo" if score == s_min else "mid")
            score_cell = f'<td class="{cls}">{score:.1f} {sv.verdict}</td>'
            flags_cells = "".join(
                f'<td>{"ON" if r["flag_state"].get(n) else "off"}</td>'
                for n in flag_names)
            a = "PASS" if r["assert_pass"] else "FAIL"
            a_cls = 'class="hi"' if r["assert_pass"] else 'class="lo"'
            rows.append(
                f"<tr>{flags_cells}<td {a_cls}>{a}</td>{score_cell}"
                f"<td>{_esc(sv.source)}</td></tr>")

    if not rows:
        return ""
    header_flags = "".join(f"<th>{n}</th>" for n in flag_names)
    return f"""<h2>Flag 全排列对比矩阵</h2>
    <table class="matrix-table"><thead><tr>{
    header_flags}<th>断言</th><th>评分</th><th>裁判来源</th></tr></thead><tbody>{
    "".join(rows)}</tbody></table>"""


def write_html(records: List[Dict[str, Any]], meta: Dict[str, Any], path: str) -> str:
    summary = build_summary(records)

    # 矩阵表格
    matrix_html = ""
    if meta.get("flag_matrix"):
        flag_names = sorted(set().union(*(r["flag_state"].keys() for r in records)))
        matrix_html = _build_matrix_table(records, flag_names)

    # 用例卡片
    rows = []
    for r in records:
        c = r["case"]
        a_items = "".join(
            f'<li class="{"ok" if a.passed else "bad"}">{_esc(a.type)} — {_esc(a.detail)}</li>'
            for a in r["assertions"])
        sv = r["supervisor"]
        label = ""
        if r.get("combo_label"):
            label = f'<span class="badge" style="background:#f3f4f6;color:#6b7280">[{r["combo_label"]}]</span>'
        it_badge = ""
        if r.get("iterations", 0) > 1:
            it_badge = f'<span class="iter-badge">iter x{r["iterations"]}</span>'

        # 迭代历史
        it_hist = ""
        for hist in r.get("iteration_history", []):
            hsv = hist["supervisor"]
            it_hist += (f'<div class="iter-row">iter {hist["iteration"]}: '
                        f'{hsv.verdict} {hsv.score:.1f} — {_esc(hsv.reason[:80])}</div>')

        rows.append(f"""
        <div class="card">
          <div class="chead">
            <span class="cid">{_esc(c.id)}</span>{label}
            <span class="cname">{_esc(c.name)}</span>{it_badge}
            <span class="badge {"b-ok" if r["assert_pass"] else "b-bad"}">断言 {"通过" if r["assert_pass"] else "失败"}</span>
            <span class="badge b-sv">{_esc(sv.verdict)} · {sv.score}</span>
            <span class="badge" style="background:#f3f4f6;color:#6b7280">{_esc(sv.source)}</span>
          </div>
          <div class="ctask">任务：{_esc(c.task)}</div>
          <div class="flags">Flag：{_esc(json.dumps(r["flag_state"], ensure_ascii=False))}</div>
          <ul class="alist">{a_items}</ul>
          <div class="sv">裁判：{_esc(sv.reason)}</div>
          <div class="out">输出：{_esc(r["agent_result"]["final_output"])}</div>
          {it_hist}
        </div>""")

    conv_extra = ""
    if meta.get("max_iterations", 0) > 0:
        conv_extra = f' · 迭代收敛 {summary.get("converged", 0)}'

    doc = f"""<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<title>Agent 验证报告</title><style>{CSS}</style></head>
<body>
<h1>AI Agent 自动化验证报告</h1>
<div class="meta">生成时间：{meta["time"]} · 用例数：{summary["total"]} · 裁判：{_esc(meta["supervisor"])} · Agent：{_esc(meta["agent"])}{conv_extra}</div>
<div class="kpi">
  <div class="k"><div class="kv">{summary["total"]}</div><div>用例</div></div>
  <div class="k"><div class="kv">{summary["assert_pass"]}/{summary["total"]}</div><div>断言通过</div></div>
  <div class="k"><div class="kv">{summary["supervisor_pass"]}/{summary["total"]}</div><div>裁判PASS</div></div>
  <div class="k"><div class="kv">{summary["avg_score"]}</div><div>平均评分</div></div>
</div>
{matrix_html}
{''.join(rows)}
</body></html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)
    return path


def write_json(records: List[Dict[str, Any]], meta: Dict[str, Any], path: str) -> str:
    out = {
        "meta": meta,
        "summary": build_summary(records),
        "records": [
            {
                "case_id": r["case"].id,
                "case_name": r["case"].name,
                "combo_label": r.get("combo_label", ""),
                "flag_state": r["flag_state"],
                "assert_pass": r["assert_pass"],
                "assertions": [{"type": a.type, "passed": a.passed, "detail": a.detail}
                               for a in r["assertions"]],
                "supervisor": {"score": r["supervisor"].score,
                               "verdict": r["supervisor"].verdict,
                               "reason": r["supervisor"].reason,
                               "source": r["supervisor"].source},
                "iterations": r.get("iterations", 0),
                "iteration_history": [
                    {"iteration": h["iteration"],
                     "assert_pass": h["assert_pass"],
                     "supervisor": {"score": h["supervisor"].score,
                                    "verdict": h["supervisor"].verdict,
                                    "reason": h["supervisor"].reason,
                                    "source": h["supervisor"].source},
                     "hook_results": h.get("hook_results", [])}
                    for h in r.get("iteration_history", [])
                ],
                "hook_results": r.get("hook_results", []),
                "initial_hook_results": r.get("initial_hook_results", []),
                "agent": r["agent_result"],
            } for r in records
        ],
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    return path
