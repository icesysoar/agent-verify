/* Chat v2.0 — 多Agent切换 + 记忆面板 + 会话管理
   吸收 openhanako 多Agent架构模式 */
var Chat = {
  messages: [], streaming: false,
  currentAgent: null, agents: [], sessions: [],

  focus: function() {
    var input = document.getElementById('chat-input');
    if (input) setTimeout(function() { input.focus(); }, 100);
  },

  init: function() {
    var self = this;
    document.getElementById('chat-send').addEventListener('click', function() { self.send(); });
    document.getElementById('chat-input').addEventListener('keydown', function(e) {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); self.send(); }
    });
    document.getElementById('memory-search').addEventListener('input', function(e) {
      self.searchMemory(e.target.value);
    });
    this.loadAgents();
  },

  /* ── Agent 列表 ── */
  loadAgents: function() {
    var self = this;
    fetch('/api/agents')
      .then(function(r) { return r.json(); })
      .then(function(data) {
        self.agents = data.agents || [];
        self.renderAgentList();
      });
    // 同时加载专家
    this.loadExperts();
  },

  /* ── 专家列表（ParityMind Consensus Loop 评审专家） ── */
  loadExperts: function() {
    var self = this;
    fetch('/api/experts')
      .then(function(r) { return r.json(); })
      .then(function(data) {
        self.experts = data.experts || [];
        self.renderExpertList();
      });
  },

  renderExpertList: function() {
    var el = document.getElementById('expert-list');
    if (!el) return;
    if (!this.experts || !this.experts.length) { el.innerHTML = '<div class="sidebar-loading">暂无评审专家</div>'; return; }
    var self = this;
    var html = '';
    this.experts.forEach(function(e) {
      var specIcon = {'architecture':'🏗️','methodology':'🔬','ml_evaluation':'📊','performance':'⚡'}[e.specialization] || '🧠';
      html += '<div class="agent-item" onclick="Chat.selectExpert(\'' + esc(e.key) + '\')">' +
        '<span class="agent-item-name">' + specIcon + ' ' + esc(e.name) + '</span>' +
        '<span class="agent-item-meta">' + e.memory_count + '条记忆</span></div>';
    });
    el.innerHTML = html;
  },

  selectExpert: function(key) {
    var self = this;
    fetch('/api/expert/' + key)
      .then(function(r) { return r.json(); })
      .then(function(data) {
        document.getElementById('chat-agent-name').textContent = '🧠 ' + data.name;
        document.getElementById('chat-agent-info').textContent =
          (data.specialization || '') + ' · ' + (data.memory_policy || '').substr(0, 40);

        // 画像
        var profileHtml = '<div class="chat-agent-profile">' +
          '<div class="profile-stat"><span class="profile-stat-val">' + (data.memories ? data.memories.length : 0) + '</span><span class="profile-stat-label">评审轮次</span></div>' +
          '<div class="profile-stat"><span class="profile-stat-val">' + (data.expertise ? data.expertise.length : 0) + '</span><span class="profile-stat-label">专长</span></div>' +
          '<div class="profile-stat"><span class="profile-stat-val">' + (data.rules ? data.rules.length : 0) + '</span><span class="profile-stat-label">规则</span></div>' +
          '</div>';
        var header = document.getElementById('chat-header');
        var existing = header.parentNode.querySelector('.chat-agent-profile');
        if (existing) existing.remove();
        header.insertAdjacentHTML('afterend', profileHtml);

        // 展示所有记忆
        var mems = data.memories || [];
        if (mems.length > 0) {
          var msg = '📋 **' + data.name + '** 评审历史 (' + mems.length + '轮):\n\n';
          mems.forEach(function(m) {
            var icon = m.verdict === 'PASS' ? '✅' : m.verdict === 'REJECTED' ? '🔴' : '⚠️';
            msg += '**Round ' + m.round + '** (' + m.date + ') ' + icon + ' ' + m.verdict + ' | 评分: ' + m.score + '/10\n';
            if (m.findings) {
              m.findings.forEach(function(f) { msg += '  • ' + f + '\n'; });
            }
            msg += '\n';
          });
          self.addMessage('assistant', msg);
        }
      });
  },

  renderAgentList: function() {
    var el = document.getElementById('agent-list');
    if (!this.agents.length) { el.innerHTML = '<div class="sidebar-loading">运行一次验证后出现</div>'; return; }
    var self = this;
    var html = '';
    this.agents.forEach(function(a) {
      var active = self.currentAgent === a.key ? ' active' : '';
      var score = a.avg_score ? Math.round(a.avg_score) : '?';
      html += '<div class="agent-item' + active + '" data-key="' + esc(a.key) + '" onclick="Chat.selectAgent(\'' + esc(a.key) + '\')">' +
        '<span class="agent-item-name">' + esc(a.spec.substr(0, 18)) + '</span>' +
        '<span class="agent-item-meta">' + score + '分</span></div>';
    });
    el.innerHTML = html;
  },

  selectAgent: function(key) {
    this.currentAgent = key;
    this.renderAgentList();
    this.loadAgentProfile(key);
    this.loadAgentMemory(key, '');
    this.focus();
  },

  /* ── Agent 画像 ── */
  loadAgentProfile: function(key) {
    var self = this;
    var agent = null;
    for (var i = 0; i < this.agents.length; i++) {
      if (this.agents[i].key === key) { agent = this.agents[i]; break; }
    }
    if (!agent) return;

    document.getElementById('chat-agent-name').textContent = agent.spec.substr(0, 30);
    document.getElementById('chat-agent-info').textContent =
      '运行' + agent.runs + '次 · ' + agent.cases + '用例 · streak=' + agent.streak;

    fetch('/api/agent_memory/' + key)
      .then(function(r) { return r.json(); })
      .then(function(data) {
        var p = data.profile || {};
        var profileHtml = '<div class="chat-agent-profile">' +
          '<div class="profile-stat"><span class="profile-stat-val">' + (p.runs || 0) + '</span><span class="profile-stat-label">运行</span></div>' +
          '<div class="profile-stat"><span class="profile-stat-val">' + (p.cases || 0) + '</span><span class="profile-stat-label">用例</span></div>' +
          '<div class="profile-stat"><span class="profile-stat-val">' + Math.round(p.avg_score || 0) + '</span><span class="profile-stat-label">均分</span></div>' +
          '<div class="profile-stat"><span class="profile-stat-val">' + (p.streak || 0) + '</span><span class="profile-stat-label">连续PASS</span></div>' +
          '<div class="profile-stat"><span class="profile-stat-val">' + (p.trend || '?') + '</span><span class="profile-stat-label">趋势</span></div>' +
          '</div>';
        var header = document.getElementById('chat-header');
        var existing = header.parentNode.querySelector('.chat-agent-profile');
        if (existing) existing.remove();
        header.insertAdjacentHTML('afterend', profileHtml);

        // 弱项
        var weak = data.weak_areas || [];
        if (weak.length > 0) {
          self.addMessage('assistant', '🔍 弱项检测:\n' + weak.map(function(w) {
            return '• ' + w.area_name + ' (' + Math.round(w.fail_rate * 100) + '%)';
          }).join('\n'));
        }
      });
  },

  /* ── 记忆搜索 ── */
  loadAgentMemory: function(key, search) {
    var self = this;
    var url = '/api/agent_memory/' + key;
    if (search) url += '?search=' + encodeURIComponent(search);

    fetch(url).then(function(r) { return r.json(); }).then(function(data) {
      var history = data.run_history || [];
      var results = data.search_results || [];
      var entries = search ? results : history;

      var html = '';
      var items = entries.slice(0, 10);
      if (!items.length) {
        html = '<div style="padding:4px 10px;font-size:10px;color:var(--text-tertiary)">' + (search ? '无匹配' : '暂无数据') + '</div>';
      } else {
        items.forEach(function(h) {
          var ts = (h.ts || h.timestamp || '').substr(0, 16);
          var gate = h.gate || '?';
          var color = gate === 'PASS' ? 'var(--pass)' : gate === 'REJECTED' ? 'var(--fail)' : 'var(--warn)';
          html += '<div class="memory-entry" onclick="Chat.addMessage(\'system\',\'' +
            esc('运行: ' + ts + ' | ' + gate + ' | ' + (h.pass||0) + '/' + (h.total||0) + ' | 均分' + Math.round(h.avg||0)) +
            '\')"><span class="memory-entry-time">' + ts + '</span><br>' +
            '<span style="color:' + color + '">' + gate + '</span> ' +
            (h.pass||0) + '/' + (h.total||0) + ' 均分' + Math.round(h.avg||0) +
            '</div>';
        });
      }
      document.getElementById('memory-results').innerHTML = html;
    });
  },

  searchMemory: function(query) {
    if (!query || query.length < 2) {
      document.getElementById('memory-results').innerHTML = '';
      return;
    }
    var self = this;
    var url = '/api/memory/search?q=' + encodeURIComponent(query);
    fetch(url)
      .then(function(r) { return r.json(); })
      .then(function(data) {
        var results = data.results || [];
        var html = '';
        if (!results.length) {
          html = '<div style="padding:4px 10px;font-size:10px;color:var(--text-tertiary)">无匹配</div>';
        } else {
          results.slice(0, 10).forEach(function(r) {
            var ts = (r.timestamp || '').substr(0, 16);
            var gate = r.gate || r.type || '?';
            var color = gate === 'PASS' ? 'var(--pass)' : 'var(--warn)';
            html += '<div class="memory-entry" style="cursor:pointer" onclick="Chat._showMemoryDetail(\'' + esc(JSON.stringify(r).substr(0,200)) + '\')">' +
              '<span class="memory-entry-time">' + esc(ts) + '</span> ' +
              '<span style="color:' + color + '">' + esc(gate) + '</span></div>';
          });
        }
        // 如果有编译结果，展示摘要按钮
        if (data.compiled_memory) {
          html += '<div style="padding:6px 10px;margin-top:4px;border-top:1px solid var(--border)">' +
            '<button onclick="Chat.addMessage(\'assistant\',\'' + esc(data.compiled_memory).replace(/'/g, "\\'") + '\')" ' +
            'style="font-size:10px;padding:3px 8px;cursor:pointer;border:1px solid var(--primary);border-radius:3px;color:var(--primary);background:var(--primary-light)">' +
            '📋 编译完整记忆</button></div>';
        }
        document.getElementById('memory-results').innerHTML = html;
      });
  },

  _showMemoryDetail: function(info) {
    try { var d = JSON.parse(info); this.addMessage('system', JSON.stringify(d, null, 2)); }
    catch(e) { this.addMessage('system', info); }
  },

  /* ── 消息 ── */
  addMessage: function(role, content) {
    this.messages.push({ role: role, content: content });
    this.renderMessages();
  },

  renderMessages: function() {
    var el = document.getElementById('chat-messages');
    var html = '';
    for (var i = 0; i < this.messages.length; i++) {
      var m = this.messages[i];
      var cls = 'chat-msg ' + (m.role === 'user' ? 'user' : m.role === 'system' ? 'system' : 'assistant');
      html += '<div class="' + cls + '">' + this._formatContent(m.content) + '</div>';
    }
    el.innerHTML = html;
    el.scrollTop = el.scrollHeight;
  },

  _formatContent: function(text) {
    return esc(text)
      .replace(/```([\s\S]*?)```/g, '<pre><code>$1</code></pre>')
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
      .replace(/\n/g, '<br>')
      .replace(/• /g, '• ');
  },

  /* ── 发送 ── */
  send: function() {
    var input = document.getElementById('chat-input');
    var text = input.value.trim();
    if (!text || this.streaming) return;
    input.value = '';
    this.addMessage('user', text);
    this.streaming = true;

    var self = this;
    var msgIdx = this.messages.length;
    this.addMessage('assistant', '思考中...');

    fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt: text, context: '', model: '' }),
    }).then(function(res) {
      return res.text();
    }).then(function(data) {
      self.messages[msgIdx].content = data || '(空响应)';
      self.renderMessages();
      self.streaming = false;
    }).catch(function(e) {
      self.messages[msgIdx].content = '错误: ' + e.message;
      self.renderMessages();
      self.streaming = false;
    });
  }
};
