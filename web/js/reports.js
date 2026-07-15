/* ===== Reports Module (History) ===== */

const Reports = {
  selectedRun: null,

  async render() {
    const container = document.getElementById('reports-list');
    container.innerHTML = '<div class="empty-state">加载中...</div>';

    try {
      const history = await API.getHistory();
      App.state.history = history || [];
      this.renderList(history);
    } catch {
      container.innerHTML = `
        <div class="empty-state">
          <span class="icon">&#128196;</span>
          暂无运行记录<br>
          <span style="font-size:12px;color:var(--text-tertiary)">执行 python run.py 后会自动记录</span>
        </div>`;
    }
  },

  renderList(history) {
    const container = document.getElementById('reports-list');
    if (!history || !history.length) {
      container.innerHTML = `
        <div class="empty-state">
          <span class="icon">&#128196;</span>
          暂无运行记录<br>
          <span style="font-size:12px;color:var(--text-tertiary)">执行 python run.py 后会自动记录</span>
        </div>`;
      return;
    }

    let html = '';
    history.forEach((run, i) => {
      const passRate = run.total ? Math.round(run.supervisor_pass / run.total * 100) : 0;
      const score = (run.avg_score || 0).toFixed(1);
      const gate = run.supervisor_pass === run.total ? 'badge-pass' : 'badge-fail';
      const gateText = run.supervisor_pass === run.total ? 'PASS' : 'FAIL';
      const selected = this.selectedRun === i ? ' selected' : '';

      html += `<div class="report-card${selected}" data-idx="${i}">
        <div class="report-head">
          <span class="badge ${gate}">${gateText}</span>
          <span class="report-time">${esc(run.time || '')}</span>
          <span class="badge badge-neutral">${esc(run.agent || '')}</span>
        </div>
        <div class="report-summary">
          <div class="report-stat">
            <span class="val">${score}</span><span class="lbl">平均分</span>
          </div>
          <div class="report-stat">
            <span class="val">${run.supervisor_pass}/${run.total}</span><span class="lbl">裁判通过</span>
          </div>
          <div class="report-stat">
            <span class="val">${passRate}%</span><span class="lbl">通过率</span>
          </div>
          <div class="report-stat">
            <span class="val">${run.converged || 0}</span><span class="lbl">收敛</span>
          </div>
        </div>
      </div>`;
    });

    html += '<div id="report-detail" class="detail-panel"></div>';
    container.innerHTML = html;

    // Bind clicks
    container.querySelectorAll('.report-card').forEach(el => {
      el.addEventListener('click', async () => {
        const idx = parseInt(el.dataset.idx);
        this.selectedRun = idx;
        container.querySelectorAll('.report-card').forEach(c => c.classList.remove('selected'));
        el.classList.add('selected');
        await this.showDetail(idx);
      });
    });
  },

  async showDetail(idx) {
    const panel = document.getElementById('report-detail');
    if (!panel) return;
    const run = App.state.history[idx];
    if (!run) { panel.classList.remove('open'); return; }

    panel.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text-secondary)">加载详情...</div>';
    panel.classList.add('open');

    try {
      const detail = await API.getHistoryRun(run.run_id || run.time || String(idx));
      if (!detail || !detail.records) {
        panel.innerHTML = '<div style="padding:20px;color:var(--text-secondary)">无详情数据</div>';
        return;
      }

      const total = detail.summary.total || 0;
      const aPass = detail.summary.assert_pass || 0;
      const sPass = detail.summary.supervisor_pass || 0;
      const avg = (detail.summary.avg_score || 0).toFixed(1);

      let caseRows = '';
      (detail.records || []).forEach(r => {
        const sv = r.supervisor || {};
        const v = sv.verdict || '-';
        const badgeCls = v === 'PASS' ? 'badge-pass' : (v === 'FAIL' ? 'badge-fail' : 'badge-warn');
        const aCls = r.assert_pass ? 'badge-pass' : 'badge-fail';
        caseRows += `<tr>
          <td class="mono">${esc(r.case_id)}</td>
          <td>${esc(r.case_name)}</td>
          <td><span class="badge ${aCls}">${r.assert_pass ? 'PASS' : 'FAIL'}</span></td>
          <td><span class="badge ${badgeCls}">${v} ${sv.score || ''}</span></td>
        </tr>`;
      });

      panel.innerHTML = `
        <div class="detail-grid" style="margin-bottom:12px">
          <div class="detail-item"><div class="detail-label">运行时间</div><div class="detail-value">${esc(detail.meta?.time || run.time)}</div></div>
          <div class="detail-item"><div class="detail-label">Agent</div><div class="detail-value">${esc(detail.meta?.agent || run.agent)}</div></div>
          <div class="detail-item"><div class="detail-label">裁判类型</div><div class="detail-value">${esc(detail.meta?.supervisor || '')}</div></div>
          <div class="detail-item"><div class="detail-label">质量分</div><div class="detail-value" style="font-weight:600">${avg}</div></div>
        </div>
        <div class="kpi-grid" style="margin-bottom:12px">
          <div class="kpi-card"><div class="kpi-value">${total}</div><div class="kpi-label">用例</div></div>
          <div class="kpi-card"><div class="kpi-value">${aPass}/${total}</div><div class="kpi-label">断言通过</div></div>
          <div class="kpi-card"><div class="kpi-value">${sPass}/${total}</div><div class="kpi-label">裁判 PASS</div></div>
        </div>
        <table class="data-table" style="width:100%">
          <thead><tr><th>ID</th><th>名称</th><th>断言</th><th>裁判</th></tr></thead>
          <tbody>${caseRows}</tbody>
        </table>
      `;
    } catch {
      panel.innerHTML = '<div style="padding:20px;color:var(--danger-text)">加载失败</div>';
    }
  }
};
