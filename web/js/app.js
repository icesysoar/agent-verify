/* App Core v2.1 — Router, State, Theme, Polling */
var App = {
  currentPage: 'dashboard',
  state: { status: null, history: [] },
  lastDataHash: '',

  init: function() {
    this.bindNavigation();
    this.bindTheme();
    this.navigate('dashboard');
    this.startStatusPoll();
  },

  bindNavigation: function() {
    var self = this;
    document.querySelectorAll('.nav-item').forEach(function(el) {
      el.addEventListener('click', function() {
        var page = el.dataset.page;
        if (page) self.navigate(page);
      });
    });
  },

  navigate: function(page) {
    this.currentPage = page;
    document.querySelectorAll('.nav-item').forEach(function(el) {
      el.classList.toggle('active', el.dataset.page === page);
    });
    document.querySelectorAll('.page').forEach(function(el) {
      el.classList.toggle('active', el.id === 'page-' + page);
    });
    if (this.state.status && this.state.status.total) {
      if (['dashboard','scorecard','agent-memory'].indexOf(page) >= 0) {
        Dashboard.render(this.state.status);
      }
    }
    if (page === 'tasks') Tasks.fetch();
    if (page === 'design-quality') DesignQuality.render();
    if (page === 'reports') Reports.render();
    if (page === 'chat') {
      if (!this._chatInitialized) { Chat.init(); this._chatInitialized = true; }
      Chat.focus();
    }
  },

  bindTheme: function() {
    var toggle = document.getElementById('theme-toggle');
    var saved = localStorage.getItem('agent-verify-theme') || 'light';
    document.documentElement.setAttribute('data-theme', saved);
    toggle.addEventListener('click', function() {
      var cur = document.documentElement.getAttribute('data-theme');
      var next = cur === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      localStorage.setItem('agent-verify-theme', next);
    });
  },

  startStatusPoll: function() {
    var self = this;
    var poll = function() {
      API.pollStatus().then(function(data) {
        if (data && data.total) {
          var hash = JSON.stringify(data.assert_pass) + ':' + JSON.stringify(data.avg_score);
          var changed = (hash !== self.lastDataHash);
          self.state.status = data;
          if (changed && ['dashboard','scorecard','agent-memory'].indexOf(self.currentPage) >= 0) {
            Dashboard.render(data);
            if (!data.running && self.lastDataHash) {
              self.showToast('验证完成: ' + (data.assert_pass||0) + '/' + (data.total||0) + ' 通过');
            }
          }
          self.lastDataHash = hash;
          self.updateStatusBar(data);
        }
      }).catch(function(){});
      setTimeout(poll, 3000);
    };
    poll();
  },

  showToast: function(msg) {
    var t = document.getElementById('app-toast');
    if (!t) { t = document.createElement('div'); t.id = 'app-toast'; t.className = 'toast'; document.body.appendChild(t); }
    t.textContent = msg; t.className = 'toast show';
    setTimeout(function() { t.className = 'toast'; }, 3000);
  },

  updateStatusBar: function(data) {
    var bar = document.getElementById('status-bar');
    if (!data || !data.total) {
      bar.innerHTML = '<span class="status-dot"></span>等待测试启动... <span style="font-size:11px;color:var(--text-tertiary);margin-left:8px">python run.py --dashboard 启动</span>';
      bar.className = 'status-bar';
      return;
    }
    var running = data.running;
    var cls = running ? 'running' : 'complete';
    var text = running ? '执行中...' : '验证完成';
    var gate = '?';
    if (data.records) {
      var allP = data.records.every(function(r) { return r.scorecard && r.scorecard.gate === 'PASS'; });
      gate = allP ? 'PASS' : 'REJECTED';
    }
    var gateColor = gate === 'PASS' ? 'var(--pass)' : 'var(--fail)';
    bar.className = 'status-bar ' + cls;
    bar.innerHTML = '<span class="status-dot"></span>' + text + ' &middot; <span style="color:' + gateColor + ';font-weight:600">' + gate + '</span> &middot; ' + esc(data.supervisor_type||'heuristic') + ' &middot; ' + (data.assert_pass||0) + '/' + (data.total||0) + ' 通过';
  }
};

function esc(s) {
  return (s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

document.addEventListener('DOMContentLoaded', function() { App.init(); });
