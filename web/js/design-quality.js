/* Design Quality v1.0 — darwin 9维rubric 渲染模块 */
var DesignQuality = {
  render: function() {
    fetch('/api/design_quality')
      .then(function(r) { return r.json(); })
      .then(function(data) { DesignQuality._render(data); })
      .catch(function(e) { DesignQuality._showError(e.message); });
  },

  _render: function(data) {
    var el = document.getElementById('design-quality-content');
    if (!el) return;
    if (data.error) { el.innerHTML = '<div class="empty-state"><span class="icon">&#9888;</span>' + esc(data.error) + '</div>'; return; }

    var html = '';
    var results = data.results || [];

    // Overall gate
    var gate = data.overall_gate || '?';
    var gateColor = gate === 'PASS' ? 'var(--pass)' : 'var(--fail)';
    var gateIcon = gate === 'PASS' ? '&#10003;' : '&#10007;';

    html += '<div style="display:flex;gap:16px;margin-bottom:20px">';
    html += '<div class="kpi-card" style="flex:1"><div class="kpi-label">设计门禁</div><div class="kpi-value" style="color:' + gateColor + '">' + gateIcon + ' ' + gate + '</div></div>';
    html += '<div class="kpi-card" style="flex:1"><div class="kpi-label">测试文件</div><div class="kpi-value">' + (data.total_files || 0) + '</div></div>';
    html += '<div class="kpi-card" style="flex:1"><div class="kpi-label">测试用例</div><div class="kpi-value">' + (data.total_cases || 0) + '</div></div>';

    // Ratchet summary
    var rs = data.ratchet_summary || {};
    var stag = (rs.stagnant || []).length;
    html += '<div class="kpi-card" style="flex:1"><div class="kpi-label">棘轮停滞</div><div class="kpi-value" style="color:' + (stag > 0 ? 'var(--warn)' : 'var(--pass)') + '">' + stag + '</div></div>';
    html += '</div>';

    // Per-case results
    html += '<h3 style="font-size:14px;font-weight:600;margin-bottom:10px">逐用例评估</h3>';
    results.forEach(function(r) {
      if (r.error) {
        html += '<div class="case-item"><span style="color:var(--fail)">[ERR] ' + esc(r.file) + ': ' + esc(r.error) + '</span></div>';
        return;
      }

      var score = r.design_score || 0;
      var scoreColor = score >= 90 ? 'var(--pass)' : score >= 60 ? 'var(--warn)' : 'var(--fail)';
      var gateLabel = r.gate || '?';
      var gateCls = gateLabel === 'PASS' ? 'pass' : 'fail';

      // 9维条形图 (简化: 用分数+标签)
      var dims = r.dimensions || {};
      var dimNames = {
        d1_frontmatter: '元信息', d2_workflow: '流程', d3_failure_encoding: '失败模式',
        d4_checkpoints: '检查点', d5_specificity: '断言具体性', d6_acceptance: '验收标准',
        d7_architecture: '架构', d8_effectiveness: '检测能力', d9_blacklist: '反例'
      };
      var dimBars = '';
      Object.keys(dimNames).forEach(function(k) {
        var v = dims[k] || 0;
        var color = v >= 7 ? '#10b981' : v >= 4 ? '#f59e0b' : '#ef4444';
        dimBars += '<div style="display:flex;align-items:center;gap:4px;font-size:10px;margin:2px 0">' +
          '<span style="width:60px;color:var(--text-tertiary)">' + dimNames[k] + '</span>' +
          '<div style="flex:1;height:6px;background:var(--border);border-radius:3px;overflow:hidden">' +
          '<div style="width:' + (v*10) + '%;height:100%;background:' + color + ';border-radius:3px"></div></div>' +
          '<span style="width:16px;text-align:right">' + v + '</span></div>';
      });

      // Anti-patterns
      var aps = r.anti_patterns || [];
      var apHtml = '';
      if (aps.length > 0) {
        apHtml = '<div style="margin-top:6px;color:var(--fail);font-size:11px">&#9888; 反例命中: ';
        aps.forEach(function(ap) { apHtml += '<span style="background:var(--fail-bg);padding:1px 6px;border-radius:8px;margin-right:4px">' + esc(ap.name) + '</span>'; });
        apHtml += '</div>';
      }

      // Ratchet
      var ratchet = r.ratchet || {};
      var ratchetIcon = ratchet.verdict === 'kept' ? '&#8593;' : '&#8617;';
      var ratchetColor = ratchet.verdict === 'kept' ? 'var(--pass)' : 'var(--warn)';

      html += '<div class="case-item" style="cursor:pointer" onclick="DesignQuality._toggleDetail(event)">' +
        '<div class="case-left">' +
          '<span class="case-badge ' + gateCls + '">' + gateLabel + '</span>' +
          '<span>' + esc(r.case_id) + '</span>' +
          '<span style="font-size:10px;color:var(--text-tertiary);margin-left:8px">? ' + esc(r.file) + '</span>' +
        '</div>' +
        '<div style="display:flex;gap:12px;align-items:center">' +
          '<span class="case-score" style="color:' + scoreColor + '">' + score + '</span>' +
          '<span style="font-size:10px;color:' + ratchetColor + '">' + ratchetIcon + ' ' + (ratchet.delta > 0 ? '+' + ratchet.delta : ratchet.delta || '') + '</span>' +
        '</div>' +
      '</div>' +
      '<div class="case-detail" style="display:none">' +
        '<div class="case-detail-inner">' + dimBars +
          apHtml +
          (ratchet.message ? '<div style="font-size:11px;margin-top:4px;color:var(--text-tertiary)">? ' + esc(ratchet.message) + '</div>' : '') +
        '</div>' +
      '</div>';
    });

    // Anti-pattern summary
    var totalAnti = 0;
    results.forEach(function(r) { totalAnti += (r.anti_patterns || []).length; });
    if (totalAnti > 0) {
      html += '<div style="margin-top:16px;padding:10px 14px;background:var(--fail-bg);border:1px solid var(--fail);border-radius:var(--radius-sm);font-size:12px">' +
        '<strong>&#9888; 反例黑名单命中: ' + totalAnti + '处</strong> (darwin 8条反模式)' +
        '<div style="margin-top:4px;color:var(--text-secondary)">' +
        'ap2真空测试 / ap5软断言 是最高频的反模式。每发现一处扣设计分。</div></div>';
    }

    // Legend
    html += '<div style="margin-top:20px;padding:10px 14px;background:var(--bg);border-radius:var(--radius-sm)">' +
      '<h4 style="font-size:12px;font-weight:600;margin-bottom:6px">darwin 棘轮机制 v2.0</h4>' +
      '<div style="font-size:11px;color:var(--text-tertiary);line-height:1.6">' +
      '&bull; <b>只保留改进</b>: 设计分必须严格高于旧分，否则自动回滚<br>' +
      '&bull; <b>早停</b>: 连续2轮涨幅&lt;2分 → 停手，避免过度优化<br>' +
      '&bull; <b>独立评分</b>: 评估者与被评估测试分离，禁止自评（LLM自评准确率仅46.4%）<br>' +
      '&bull; <b>双重评估</b>: 结构分(dim1-7) + 效果分(dim8实测) + 反例分(dim9)' +
      '</div></div>';

    el.innerHTML = html;
  },

  _toggleDetail: function(e) {
    var target = e.currentTarget;
    var detail = target.nextElementSibling;
    if (detail && detail.classList.contains('case-detail')) {
      detail.style.display = detail.style.display === 'none' ? 'block' : 'none';
    }
  },

  _showError: function(msg) {
    var el = document.getElementById('design-quality-content');
    if (el) el.innerHTML = '<div class="empty-state"><span class="icon">&#9888;</span>' + esc(msg) + '</div>';
  }
};
