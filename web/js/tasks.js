/* Tasks v1 — 4阶段任务管线 + 14类标准任务 */
var Tasks = {
  phaseColors: { design: '#3b82f6', execute: '#f59e0b', judge: '#ef4444', consolidate: '#10b981' },
  phaseNames: { design: '设计', execute: '执行', judge: '评判', consolidate: '沉淀' },

  init: function() {
    this.fetch();
  },

  fetch: function() {
    var self = this;
    fetch('/api/tasks').then(function(r) { return r.json(); }).then(function(data) {
      self.render(data);
    }).catch(function() {
      var el = document.getElementById('tasks-content');
      if (el) el.innerHTML = '<div class="empty-state"><span class="icon">&#9888;</span>无法加载任务数据<br><span style="font-size:11px;color:var(--text-tertiary)">请确认 MCP task_create_pipeline 已创建任务</span></div>';
    });
  },

  render: function(data) {
    if (!data || !data.phases) {
      var el = document.getElementById('tasks-content');
      if (el) el.innerHTML = '<div class="empty-state"><span class="icon">&#9776;</span>暂无任务管线<br><span style="font-size:11px;color:var(--text-tertiary)">执行 MCP task_create_pipeline 创建任务</span></div>';
      return;
    }

    var phases = data.phases;
    var phaseOrder = data.phase_order || ['design', 'execute', 'judge', 'consolidate'];
    var self = this;
    var html = '';

    // Phase pipeline horizontal stepper
    html += '<div class="phase-stepper">';
    phaseOrder.forEach(function(phase, i) {
      var tasks = phases[phase] || [];
      var color = self.phaseColors[phase] || '#6b7280';
      var name = self.phaseNames[phase] || phase;
      html += '<div class="phase-step">';
      html += '<div class="phase-dot" style="background:' + color + '"></div>';
      if (i < phaseOrder.length - 1) {
        html += '<div class="phase-line" style="background:' + color + '"></div>';
      }
      html += '<div class="phase-label">' + name + '</div>';
      html += '<div class="phase-count">' + tasks.length + ' 任务</div>';
      html += '</div>';
    });
    html += '</div>';

    // Task cards by phase
    phaseOrder.forEach(function(phase) {
      var tasks = phases[phase] || [];
      if (!tasks.length) return;
      var color = self.phaseColors[phase] || '#6b7280';
      var name = self.phaseNames[phase] || phase;
      html += '<div class="phase-section">';
      html += '<h3 class="phase-title" style="border-left:3px solid ' + color + '">' + name + '阶段 (' + tasks.length + ')</h3>';
      html += '<div class="task-grid">';
      tasks.forEach(function(t, idx) {
        html += '<div class="task-card" onclick="Tasks.toggleTask(\'task-' + phase + '-' + idx + '\')">';
        html += '<div class="task-card-header">';
        html += '<span class="task-type">' + (t.id || '?') + '</span>';
        html += '<span class="task-status pending">pending</span>';
        html += '</div>';
        html += '<div class="task-name">' + (t.name || '?') + '</div>';
        html += '<div class="task-desc">' + (t.description || '') + '</div>';
        html += '<div class="task-meta"><span>order: ' + (t.order || '?') + '</span></div>';
        html += '<div id="task-' + phase + '-' + idx + '" class="task-detail" style="display:none">';
        html += '<div class="task-detail-inner">';
        html += '<div><strong>ID:</strong> ' + (t.id || '?') + '</div>';
        html += '<div><strong>Phase:</strong> ' + phase + '</div>';
        html += '<div><strong>Order:</strong> ' + (t.order || '?') + '</div>';
        html += '<div><strong>Status:</strong> pending (MCP task_create_pipeline 创建后更新)</div>';
        html += '<div style="margin-top:6px;font-size:11px;color:var(--text-tertiary)">使用 MCP tool task_claim/task_complete/task_judge 管理状态</div>';
        html += '</div></div>';
        html += '</div>';
      });
      html += '</div></div>';
    });

    var el = document.getElementById('tasks-content');
    if (el) el.innerHTML = html;
  },

  toggleTask: function(id) {
    var el = document.getElementById(id);
    if (el) el.style.display = el.style.display === 'none' ? 'block' : 'none';
  }
};
