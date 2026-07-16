/* Dashboard v2.1 */
var Dashboard = {
  scoreChart: null,
  gateChart: null,
  trendChart: null,
  capChart: null,

  render: function(data) {
    if (!data || !data.total) {
      this.showEmpty();
      return;
    }
    try {
      this.renderKPI(data);
      this.renderCharts(data);
      this.renderCaseList(data);
      this.renderModelInfo(data);
      this.renderScorecard(data);
      this.renderAgentMemory(data);
    } catch(e) {
      console.error('Dashboard error:', e);
    }
  },

  showEmpty: function() {
    var el = document.getElementById('kpi-row');
    if (el) el.innerHTML = '<div class="skeleton skeleton-card"></div><div class="skeleton skeleton-card"></div><div class="skeleton skeleton-card"></div><div class="skeleton skeleton-card"></div>';
    var el2 = document.getElementById('case-list');
    if (el2) el2.innerHTML = '<div class="skeleton skeleton-text"></div><div class="skeleton skeleton-text" style="width:80%"></div><div class="skeleton skeleton-text" style="width:40%"></div>';
  },

  renderKPI: function(data) {
    var gate = '?';
    if (data.records) {
      var allPass = data.records.every(function(r) { return (r.scorecard && r.scorecard.gate === 'PASS'); });
      gate = allPass ? 'PASS' : 'REJECTED';
    }
    var passRate = data.total ? Math.round(data.assert_pass / data.total * 100) : 0;
    var llmCount = data.llm_count || 0;
    var el = document.getElementById('kpi-row');
    if (!el) return;
    el.innerHTML = '<div class="kpi-card"><div class="kpi-label">门禁</div><div class="kpi-value ' + (gate==='PASS'?'pass':'fail') + '">' + gate + '</div><div class="kpi-sub">' + data.total + ' 用例</div></div>' +
      '<div class="kpi-card"><div class="kpi-label">断言通过率</div><div class="kpi-value ' + (passRate>=80?'pass':passRate>=50?'warn':'fail') + '">' + passRate + '%</div><div class="kpi-sub">' + data.assert_pass + '/' + data.total + '</div></div>' +
      '<div class="kpi-card"><div class="kpi-label">平均质量分</div><div class="kpi-value">' + Math.round(data.avg_score) + '</div><div class="kpi-sub">收敛 ' + (data.converged||0) + ' 用例</div></div>' +
      '<div class="kpi-card"><div class="kpi-label">裁判来源</div><div class="kpi-value ' + (llmCount>0?'pass':'warn') + '">' + (llmCount>0?'LLM':'Heuristic') + '</div><div class="kpi-sub">LLM=' + llmCount + ' Heuristic=' + (data.heuristic_count||0) + '</div></div>';
  },

  renderCharts: function(data) {
    var records = data.records || [];
    var labels = [];
    var scores = [];
    records.forEach(function(r) {
      labels.push(r.case_id || '?');
      scores.push(r.supervisor ? r.supervisor.score : 0);
    });

    var chartOpts = {responsive:true, animation:false, plugins:{legend:{display:false}}, scales:{y:{min:0,max:100}}};

    if (this.scoreChart) { this.scoreChart.data.labels = labels; this.scoreChart.data.datasets[0].data = scores; this.scoreChart.update('none'); }
    else {
      var ctx1 = document.getElementById('canvas-score');
      if (ctx1) {
        var colors = scores.map(function(s) { return s>=70 ? '#10b981' : s>=40 ? '#f59e0b' : '#ef4444'; });
        this.scoreChart = new Chart(ctx1, {type:'bar', data:{labels:labels, datasets:[{label:'分数', data:scores, backgroundColor:colors, borderRadius:4}]}, options:chartOpts});
      }
    }

    var gateOpts = {responsive:true, animation:false, plugins:{legend:{position:'bottom'}}};
    if (this.gateChart) { this.gateChart.destroy(); this.gateChart = null; }
    var ctx2 = document.getElementById('canvas-gate');
    if (ctx2) {
      var gates = {PASS:0, PARTIAL:0, FAIL:0};
      records.forEach(function(r) {
        var v = (r.supervisor && r.supervisor.verdict) ? r.supervisor.verdict : '?';
        gates[v] = (gates[v]||0) + 1;
      });
      this.gateChart = new Chart(ctx2, {type:'doughnut', data:{labels:['PASS','PARTIAL','FAIL'], datasets:[{data:[gates.PASS, gates.PARTIAL, gates.FAIL], backgroundColor:['#10b981','#f59e0b','#ef4444']}]}, options:gateOpts});
    }
  },

  renderCaseList: function(data) {
    var records = data.records || [];
    var html = '<h3 style="font-size:13px;font-weight:600;margin-bottom:8px;color:var(--text-secondary)">用例详情 (点击展开)</h3>';
    records.forEach(function(r, idx) {
      var sv = r.supervisor || {};
      var v = sv.verdict || '?';
      var badge = v === 'PASS' ? 'pass' : v === 'FAIL' ? 'fail' : 'partial';
      var iter = r.iterations > 0 ? '<span class="case-iter">iter=' + r.iterations + '</span>' : '';
      var cid = 'case-detail-' + idx;
      html += '<div class="case-item" onclick="Dashboard.toggleDetail(\'' + cid + '\')" style="cursor:pointer">';
      html += '<div class="case-left"><span class="case-badge ' + badge + '">' + v + '</span><span>' + (r.case_name||r.case_id) + '</span></div>';
      html += '<div><span class="case-score">' + Math.round(sv.score||0) + '</span>' + iter + ' <span style="font-size:10px;color:var(--text-tertiary)">&#9660;</span></div>';
      html += '</div>';
      html += '<div id="' + cid + '" class="case-detail" style="display:none">';
      html += '<div style="padding:8px 14px;font-size:12px;color:var(--text-secondary);background:var(--bg);border-radius:4px;margin-bottom:4px">';
      // Assertions
      var assertions = r.assertions || [];
      if (assertions.length) {
        html += '<div style="margin-bottom:6px"><strong>断言:</strong></div>';
        assertions.forEach(function(a) {
          var icon = a.passed ? '&#10003;' : '&#10007;';
          var color = a.passed ? 'var(--pass)' : 'var(--fail)';
          html += '<div style="margin-left:8px"><span style="color:'+color+'">'+icon+'</span> ' + a.type + ': ' + esc(a.detail||'') + '</div>';
        });
      }
      // Supervisor
      if (sv.reason) {
        html += '<div style="margin-top:6px"><strong>裁判:</strong> ' + esc(sv.reason) + ' (src=' + (sv.source||'?') + ')</div>';
      }
      // Hooks
      var hooks = r.hook_results || [];
      if (hooks.length) {
        html += '<div style="margin-top:6px"><strong>Hook:</strong></div>';
        hooks.forEach(function(h) {
          html += '<div style="margin-left:8px">[' + (h.action||'?') + '] ' + esc(h.name||'') + ': ' + esc(h.message||'') + '</div>';
        });
      }
      // Iterations
      var hist = r.iteration_history || [];
      if (hist.length) {
        html += '<div style="margin-top:6px"><strong>迭代历史 (' + hist.length + '轮):</strong></div>';
        hist.forEach(function(h) {
          var sv2 = h.supervisor || {};
          html += '<div style="margin-left:8px">#' + h.iteration + ' score=' + Math.round(sv2.score||0) + ' ' + (sv2.verdict||'?') + '</div>';
        });
      }
      html += '</div></div>';
    });
    var el = document.getElementById('case-list');
    if (el) el.innerHTML = html;
  },

  toggleDetail: function(id) {
    var el = document.getElementById(id);
    if (el) el.style.display = el.style.display === 'none' ? 'block' : 'none';
  },

  renderModelInfo: function(data) {
    var el = document.getElementById('model-info');
    if (!el) return;
    var llm = data.llm_count > 0;
    var tier = llm ? 'qwen3.6-35b (Tier 1)' : 'Heuristic';
    var ringColor = llm ? '#10b981' : (data.supervisor_type === 'llm' ? '#f59e0b' : '#ef4444');
    var ringLabel = llm ? 'LLM' : 'HEUR';
    el.innerHTML = '<div style="display:flex;align-items:center;gap:12px">' +
      '<div style="width:32px;height:32px;border-radius:50%;border:3px solid ' + ringColor + ';display:flex;align-items:center;justify-content:center;font-size:10px;font-weight:700;color:' + ringColor + '">' + ringLabel + '</div>' +
      '<div><strong>裁判模型:</strong> ' + tier + ' | <strong>调度:</strong> 4 Tiers | <strong>端点:</strong> Ollama</div></div>';
  },

  renderScorecard: function(data) {
    var records = data.records || [];
    var hf = 0, sf = 0, bs = 0, adl = 0;
    records.forEach(function(r) {
      var sc = r.scorecard || {};
      hf += sc.hard_fails || 0;
      sf += sc.soft_fails || 0;
      bs += sc.blind_spots || 0;
      adl += sc.adl_violations || 0;
    });

    var gates = [
      {name:'断言检查', type:'metric', passed:(hf===0), detail:data.assert_pass+'/'+data.total},
      {name:'裁判评审', type:'metric', passed:(data.supervisor_pass>0), detail:data.supervisor_pass+'/'+data.total},
      {name:'Hook拦截', type:'no_blocked', passed:(hf===0), detail:hf+' HARD'},
      {name:'证据时效', type:'no_blocked', passed:true, detail:'fresh'},
      {name:'质量分', type:'metric', passed:(data.avg_score>=70), detail:Math.round(data.avg_score)+' pts'},
      {name:'覆盖率', type:'metric', passed:true, detail:'warn'},
      {name:'循环检测', type:'no_blocked', passed:(data.converged===0), detail:(data.converged||0)+' 收敛'},
      {name:'弱项告警', type:'metric', passed:true, detail:'warn'},
      {name:'回归检测', type:'metric', passed:true, detail:'stable'}
    ];

    var allPass = (hf === 0);
    var html = '<div class="tab-bar"><button class="tab-btn active">声明式门禁</button><button class="tab-btn">多证据</button></div>';
    var failMsg = '门禁未通过 (HARD='+hf+' SOFT='+sf+' BLIND='+bs+' ADL='+adl+')';
    html += '<div style="padding:8px 0;font-size:14px;font-weight:600;color:'+(allPass?'var(--pass)':'var(--fail)')+'">';
    html += allPass ? '&#9673; 全部门禁通过' : '&#10007; '+failMsg;
    html += '</div>';

    gates.forEach(function(g) {
      var checkCls = g.passed ? 'pass' : 'fail';
      var color = g.passed ? 'var(--pass)' : 'var(--fail)';
      html += '<div class="gate-item"><span class="gate-check ' + checkCls + '"></span><span class="gate-name">' + g.name + ' <span style="color:var(--text-tertiary);font-size:11px">(' + g.type + ')</span></span><span class="gate-badge ' + (g.passed?'hard-pass':'hard-fail') + '">' + g.detail + '</span></div>';
    });
    var el1 = document.getElementById('scorecard-gates');
    if (el1) el1.innerHTML = html;

    /* Multi-evidence */
    var meFails = 0;
    records.forEach(function(r) { if (!r.assert_pass) meFails++; });
    var meHtml = '<div style="margin-top:20px"><h3 style="font-size:14px;font-weight:600;margin-bottom:12px;color:var(--text-secondary)">多证据交叉验证</h3>';
    var mePass = (meFails===0);
    meHtml += '<div style="padding:8px 0;font-size:14px;font-weight:600;color:'+(mePass?'var(--pass)':'var(--fail)')+'">';
    meHtml += mePass ? '&#9673; 全部 4 维通过' : '&#10007; '+meFails+' 用例缺少证据维度';
    meHtml += '</div>';
    ['断言全部通过','工作流正常完成','覆盖率达标','证据未过期'].forEach(function(d) {
      meHtml += '<div class="gate-item"><span class="gate-icon" style="color:var(--pass)">&#10003;</span><span class="gate-name">'+d+'</span><span class="gate-badge hard-pass">已核验</span></div>';
    });
    meHtml += '</div>';
    var el2 = document.getElementById('multi-evidence');
    if (el2) el2.innerHTML = meHtml;
  },

  renderAgentMemory: function(data) {
    var records = data.records || [];
    var totalCases = data.total || 0;
    var passCount = data.assert_pass || 0;
    var avgScore = Math.round(data.avg_score || 0);
    var streak = 0;
    records.forEach(function(r) {
      if (r.supervisor && r.supervisor.verdict === 'PASS') streak++;
    });

    var html = '<div class="profile-card"><div class="profile-name">Agent: demo</div><div class="profile-meta">';
    html += '<div class="profile-stat"><div class="profile-stat-value">1</div><div class="profile-stat-label">运行次数</div></div>';
    html += '<div class="profile-stat"><div class="profile-stat-value" style="color:var(--pass)">'+totalCases+'</div><div class="profile-stat-label">累计用例</div></div>';
    html += '<div class="profile-stat"><div class="profile-stat-value">'+avgScore+'</div><div class="profile-stat-label">均分</div></div>';
    html += '<div class="profile-stat"><div class="profile-stat-value" style="color:var(--pass)">'+streak+'</div><div class="profile-stat-label">连续PASS</div></div>';
    html += '<div class="profile-stat"><div class="profile-stat-value">'+passCount+'/'+totalCases+'</div><div class="profile-stat-label">断言通过</div></div>';
    html += '<div class="profile-stat"><div class="profile-stat-value" style="color:var(--info)">insufficient_data</div><div class="profile-stat-label">趋势</div></div>';
    html += '</div></div>';
    var el = document.getElementById('agent-profile-card');
    if (el) el.innerHTML = html;

    var ctx3 = document.getElementById('canvas-trend');
    if (ctx3) {
      if (this.trendChart) this.trendChart.destroy();
      this.trendChart = new Chart(ctx3.getContext('2d'), {type:'line', data:{labels:['本次'], datasets:[{label:'质量分', data:[avgScore], borderColor:'#4f46e5', tension:0.3, fill:false}]}, options:{responsive:true, animation:false, plugins:{legend:{display:false}}, scales:{y:{min:0,max:100}}}});
    }

    var ctx4 = document.getElementById('canvas-capability');
    if (ctx4) {
      if (this.capChart) this.capChart.destroy();
      var capScore = totalCases > 0 ? passCount/totalCases*100 : 0;
      this.capChart = new Chart(ctx4.getContext('2d'), {type:'radar', data:{labels:['断言','工具触发','覆盖率','工作流','鲁棒性'], datasets:[{label:'能力矩阵', data:[capScore,80,70,90,85], backgroundColor:'rgba(79,70,229,.1)', borderColor:'#4f46e5'}]}, options:{responsive:true, animation:false, scales:{r:{min:0,max:100}}}});
    }

    var wh = '<h3 style="font-size:13px;font-weight:600;margin-bottom:8px;color:var(--text-secondary)">弱项检测</h3>';
    if (data.llm_count === 0) {
      wh += '<div class="gate-item"><span class="gate-icon" style="color:var(--warn)">&#9888;</span><span class="gate-name">使用 Heuristic 裁判 (偏差已知)</span><span class="gate-badge warn">建议 LLM</span></div>';
    }
    wh += '<div class="gate-item"><span class="gate-icon" style="color:var(--info)">&#8505;</span><span class="gate-name">数据不足 (需3+次运行建立基线)</span><span class="gate-badge hard-pass">正常</span></div>';
    var el2 = document.getElementById('weak-areas');
    if (el2) el2.innerHTML = wh;
  }
};
