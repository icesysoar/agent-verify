/* ===== Dashboard Module ===== */

const Dashboard = {
  charts: {},
  selectedCase: null,

  render(data) {
    if (!data || !data.total) {
      document.getElementById('dash-content').innerHTML =
        '<div class="empty-state"><span class="icon">&#9881;</span>等待验证任务启动...<br><span style="font-size:12px;color:var(--text-tertiary)">执行 python run.py --dashboard 开始</span></div>';
      return;
    }
    this.renderKPIs(data);
    this.renderProgressZone(data);
    this.renderCharts(data);
    this.renderCaseTable(data);
    this.renderFlagMatrix(data);
  },

  /* ---- KPI Cards ---- */
  renderKPIs(data) {
    const total = data.total;
    const aPass = data.assert_pass;
    const sPass = data.supervisor_pass;
    const avg = (data.avg_score || 0).toFixed(1);
    const gatePass = sPass === total;
    const conv = data.converged || 0;

    document.getElementById('dash-content').innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card ${gatePass ? 'gate-pass' : 'gate-fail'}">
          <div class="kpi-value" style="color:${gatePass ? 'var(--success-text)' : 'var(--danger-text)'}">${gatePass ? 'PASS' : 'FAIL'}</div>
          <div class="kpi-label">门禁状态</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-value">${total}</div>
          <div class="kpi-label">用例总数</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-value">${aPass}/${total}</div>
          <div class="kpi-label">断言通过</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-value">${sPass}/${total}</div>
          <div class="kpi-label">裁判 PASS</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-value">${avg}</div>
          <div class="kpi-label">平均评分</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-value">${conv}</div>
          <div class="kpi-label">迭代收敛</div>
        </div>
      </div>
      <div id="dash-charts"></div>
      <div id="dash-matrix"></div>
      <div id="dash-table"></div>
      <div id="dash-detail" class="detail-panel"></div>
    `;
  },

  /* ---- Progress Zone（Hermes 三区流式模式）---- */
  renderProgressZone(data) {
    const container = document.getElementById('dash-progress');
    if (!container) return;
    const running = data.running || false;
    const phase = data.phase || 'idle';

    const steps = [
      { key: 'design', label: '用例设计' },
      { key: 'verify', label: '验证执行' },
      { key: 'judge', label: '专家评审' },
      { key: 'scorecard', label: '门禁输出' },
    ];
    const phaseIdx = { design: 0, verify: 1, judge: 2, scorecard: 3, idle: -1 }[phase];

    let html = '<div class="progress-zone">';
    html += '<div class="progress-header"><span class="progress-title">验证进度</span>';
    html += '<span class="progress-status" style="color:var(--verify-' + (running ? 'running' : 'pending') + ')">' + (running ? '执行中' : '就绪') + '</span></div>';

    html += '<div class="progress-steps">';
    steps.forEach((s, i) => {
      let cls = 'pending';
      if (i < phaseIdx) cls = 'pass';
      else if (i === phaseIdx && running) cls = 'running';
      else if (i === phaseIdx && !running && phase !== 'idle') cls = 'pass';
      html += '<div class="progress-step step-' + cls + '">';
      html += '<div class="step-dot" style="background:var(--verify-' + cls + ')"></div>';
      html += '<span class="step-label">' + s.label + '</span></div>';
    });
    html += '</div>';

    if (running && data.details) {
      const passed = data.details.filter(function(d) { return d.gate === 'PASS'; }).length;
      const failed = data.details.filter(function(d) { return d.gate !== 'PASS'; }).length;
      html += '<div class="progress-stats">';
      html += '<span style="color:var(--verify-pass)">通过 ' + passed + '</span>';
      html += '<span style="color:var(--verify-fail);margin-left:12px">失败 ' + failed + '</span>';
      if (data.expert_panel_used) html += '<span style="color:var(--verify-expert);margin-left:12px">专家评审中</span>';
      html += '</div>';
    } else if (!running && data.gate) {
      html += '<div class="progress-complete" style="color:var(--verify-' + (data.gate === 'PASS' ? 'pass' : 'fail') + ')">' + (data.gate === 'PASS' ? '全量通过' : '门禁拒绝') + '</div>';
    }
    html += '</div>';
    container.innerHTML = html;
  },

  /* ---- Charts using Chart.js ---- */
  renderCharts(data) {
    const container = document.getElementById('dash-charts');
    if (!container) return;

    // Destroy old charts
    Object.values(this.charts).forEach(c => c.destroy());
    this.charts = {};

    const records = data.records || [];
    if (!records.length) return;

    // Category distribution (PASS/FAIL/PARTIAL)
    const passCount = records.filter(r => r.supervisor && r.supervisor.verdict === 'PASS').length;
    const failCount = records.filter(r => r.supervisor && r.supervisor.verdict === 'FAIL').length;
    const partialCount = records.length - passCount - failCount;

    // Score distribution for bar chart
    const scores = records.map(r => r.supervisor ? r.supervisor.score : 0);
    const labels = records.map(r => (r.case_id || '').substring(0, 12));
    const barColors = scores.map(s => s >= 70 ? '#34c759' : (s >= 40 ? '#ff9500' : '#ff3b30'));

    container.innerHTML = `
      <div class="chart-row">
        <div class="chart-section">
          <div class="chart-title">评分分布</div>
          <div class="chart-box"><canvas id="chart-scores"></canvas></div>
        </div>
        <div class="chart-section">
          <div class="chart-title">裁判结果分布</div>
          <div class="chart-box"><canvas id="chart-verdict"></canvas></div>
        </div>
      </div>
    `;

    // Score bar chart
    const ctxScores = document.getElementById('chart-scores');
    if (ctxScores && typeof Chart !== 'undefined') {
      this.charts.scores = new Chart(ctxScores, {
        type: 'bar',
        data: {
          labels: labels,
          datasets: [{
            label: '评分',
            data: scores,
            backgroundColor: barColors,
            borderRadius: 4,
            borderSkipped: false,
          }]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { display: false } },
          scales: {
            y: { beginAtZero: true, max: 100, ticks: { stepSize: 20 } },
            x: { ticks: { font: { size: 10 } } }
          }
        }
      });
    }

    // Verdict donut
    const ctxVerdict = document.getElementById('chart-verdict');
    if (ctxVerdict && typeof Chart !== 'undefined') {
      this.charts.verdict = new Chart(ctxVerdict, {
        type: 'doughnut',
        data: {
          labels: ['PASS', 'FAIL', 'PARTIAL'],
          datasets: [{
            data: [passCount, failCount, partialCount],
            backgroundColor: ['#34c759', '#ff3b30', '#ff9500'],
            borderWidth: 0,
          }]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { position: 'bottom', labels: { padding: 16, usePointStyle: true } }
          }
        }
      });
    }
  },

  /* ---- Case Table ---- */
  renderCaseTable(data) {
    const container = document.getElementById('dash-table');
    if (!container) return;
    const records = data.records || [];
    if (!records.length) {
      container.innerHTML = '';
      return;
    }

    let rows = '';
    records.forEach((r, i) => {
      const sv = r.supervisor || {};
      const v = sv.verdict || '-';
      const badgeCls = v === 'PASS' ? 'badge-pass' : (v === 'FAIL' ? 'badge-fail' : 'badge-warn');
      const aPass = r.assert_pass ? 'badge-pass' : 'badge-fail';
      const selected = this.selectedCase === i ? ' selected' : '';
      rows += `<tr class="${selected}" data-idx="${i}">
        <td class="mono">${esc(r.case_id)}</td>
        <td>${esc(r.case_name)}</td>
        <td><span class="badge ${aPass}">${r.assert_pass ? 'PASS' : 'FAIL'}</span></td>
        <td><span class="badge ${badgeCls}">${v} ${sv.score || ''}</span></td>
        <td>${esc(sv.source || '')}</td>
        <td>${r.iterations || 0}</td>
      </tr>`;
    });

    container.innerHTML = `
      <div class="data-section">
        <div class="data-header">
          <div class="data-title">用例详情</div>
          <input class="search-box" id="case-search" placeholder="搜索用例..." oninput="Dashboard.filterCases()">
        </div>
        <table class="data-table" id="case-table">
          <thead><tr>
            <th>ID</th><th>名称</th><th>断言</th><th>裁判</th><th>来源</th><th>迭代</th>
          </tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    `;

    // Bind row clicks
    document.querySelectorAll('#case-table tbody tr').forEach(el => {
      el.addEventListener('click', () => {
        const idx = parseInt(el.dataset.idx);
        this.selectedCase = idx;
        this.renderCaseDetail(data, idx);
        // Highlight
        document.querySelectorAll('#case-table tbody tr').forEach(r => r.classList.remove('selected'));
        el.classList.add('selected');
      });
    });
  },

  filterCases() {
    const q = (document.getElementById('case-search')?.value || '').toLowerCase();
    document.querySelectorAll('#case-table tbody tr').forEach(el => {
      const text = el.textContent.toLowerCase();
      el.style.display = text.includes(q) ? '' : 'none';
    });
  },

  /* ---- Case Detail Panel ---- */
  renderCaseDetail(data, idx) {
    const panel = document.getElementById('dash-detail');
    if (!panel) return;
    const r = data.records[idx];
    if (!r) { panel.classList.remove('open'); return; }

    const sv = r.supervisor || {};
    const assertions = (r.assertions || []).map(a =>
      `<span class="badge ${a.passed ? 'badge-pass' : 'badge-fail'}">${esc(a.type)}: ${esc(a.detail)}</span>`
    ).join(' ');

    const iters = r.iteration_history || [];
    let iterHtml = '';
    if (iters.length || r.iterations > 1) {
      const all = [{ iteration: 0, supervisor: sv }].concat(iters);
      let dots = '';
      let lines = '';
      all.forEach((it, i) => {
        const isv = it.supervisor || {};
        const v = isv.verdict || 'FAIL';
        const cls = v === 'PASS' ? 'pass' : (v === 'PARTIAL' ? 'partial' : 'fail');
        dots += `<div class="iter-dot ${cls}" title="iter ${it.iteration}: ${v} ${isv.score || ''}">${it.iteration + 1}</div>`;
        if (i < all.length - 1) {
          const nv = (all[i + 1].supervisor || {}).verdict || 'FAIL';
          const ncls = nv === 'PASS' ? 'pass' : (nv === 'PARTIAL' ? 'partial' : 'fail');
          lines += `<div class="iter-line ${ncls}"></div>`;
        }
      });
      iterHtml = `<div class="detail-label">迭代历史</div><div class="iter-timeline">${dots + lines}</div>`;
    }

    panel.innerHTML = `
      <div class="detail-grid">
        <div class="detail-item">
          <div class="detail-label">用例 ID</div>
          <div class="detail-value mono">${esc(r.case_id)}</div>
        </div>
        <div class="detail-item">
          <div class="detail-label">名称</div>
          <div class="detail-value">${esc(r.case_name)}</div>
        </div>
        <div class="detail-item">
          <div class="detail-label">组合标签</div>
          <div class="detail-value">${esc(r.combo_label || '-')}</div>
        </div>
        <div class="detail-item">
          <div class="detail-label">Flag 状态</div>
          <div class="detail-value mono" style="font-size:11px">${esc(JSON.stringify(r.flag_state || {}))}</div>
        </div>
        <div class="detail-item">
          <div class="detail-label">断言结果</div>
          <div class="detail-value">${assertions || '-'}</div>
        </div>
        <div class="detail-item">
          <div class="detail-label">裁判评分 / 来源</div>
          <div class="detail-value"><span class="badge ${sv.verdict === 'PASS' ? 'badge-pass' : 'badge-fail'}">${sv.verdict} ${sv.score}</span> ${esc(sv.source || '')}</div>
        </div>
      </div>
      <div class="detail-reason"><strong>裁判理由：</strong>${esc(sv.reason || '无')}</div>
      ${iterHtml}
    `;
    panel.classList.add('open');
  },

  /* ---- Flag Matrix ---- */
  renderFlagMatrix(data) {
    const container = document.getElementById('dash-matrix');
    if (!container || !data.flag_matrix || !data.flag_names || !data.flag_names.length) {
      if (container) container.innerHTML = '';
      return;
    }
    const records = data.records || [];
    const names = data.flag_names;

    // Group by case
    const byCase = {};
    records.forEach(r => {
      const cid = r.case_id;
      if (!byCase[cid]) byCase[cid] = [];
      byCase[cid].push(r);
    });

    let rows = '';
    Object.keys(byCase).forEach(cid => {
      const recs = byCase[cid];
      recs.sort((a, b) => (a.combo_label || '') > (b.combo_label || '') ? 1 : -1);
      const scores = recs.map(r => (r.supervisor || {}).score || 0);
      const sMin = Math.min(...scores), sMax = Math.max(...scores);
      const caseName = recs[0].case_name;

      rows += `<tr class="case-row"><td colspan="${names.length + 3}">${esc(cid)} &mdash; ${esc(caseName)} (范围 ${Math.round(sMin)}-${Math.round(sMax)}, delta=${Math.round(sMax - sMin)})</td></tr>`;

      recs.forEach(r => {
        const sv = r.supervisor || {};
        const score = sv.score || 0;
        const cls = score === sMax ? 'matrix-hi' : (score === sMin ? 'matrix-lo' : 'matrix-mid');
        let flagCells = '';
        names.forEach(n => {
          flagCells += `<td>${r.flag_state && r.flag_state[n] ? 'ON' : 'off'}</td>`;
        });
        rows += `<tr>${flagCells}
          <td class="${r.assert_pass ? 'matrix-hi' : 'matrix-lo'}">${r.assert_pass ? 'PASS' : 'FAIL'}</td>
          <td class="${cls}">${score.toFixed(1)} ${sv.verdict || ''}</td>
          <td>${esc(sv.source || '')}</td>
        </tr>`;
      });
    });

    if (!rows) { container.innerHTML = ''; return; }

    let headerFlags = names.map(n => `<th>${esc(n)}</th>`).join('');
    container.innerHTML = `
      <div class="data-section">
        <div class="data-header"><div class="data-title">Flag 全排列对比矩阵</div></div>
        <table class="matrix-table">
          <thead><tr>${headerFlags}<th>断言</th><th>评分</th><th>来源</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    `;
  }
};
