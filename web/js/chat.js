/* ===== Chat Module (AI Assistant) ===== */

const Chat = {
  messages: [],
  streaming: false,
  currentModel: '',

  focus() {
    const input = document.getElementById('chat-input');
    if (input) setTimeout(() => input.focus(), 100);
  },

  init() {
    const input = document.getElementById('chat-input');
    const sendBtn = document.getElementById('chat-send');

    sendBtn.addEventListener('click', () => this.send());
    input.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        this.send();
      }
    });

    // Load available models
    this.loadModels();
  },

  async loadModels() {
    const sel = document.getElementById('model-selector');
    try {
      const res = await fetch('/api/models');
      const data = await res.json();
      const models = data.models || [];
      const current = data.current || '';

      if (!models.length) {
        sel.innerHTML = '<option value="">无可用模型</option>';
        sel.style.display = 'inline-block';
        return;
      }

      sel.innerHTML = models.map(m => {
        const label = `${m.name} (${m.size_gb}GB)`;
        const sel = m.name === current ? ' selected' : '';
        return `<option value="${esc(m.name)}"${sel}>${esc(label)}</option>`;
      }).join('');
      sel.style.display = 'inline-block';
      this.currentModel = sel.value;

      sel.addEventListener('change', () => {
        this.currentModel = sel.value;
      });
    } catch {
      sel.innerHTML = '<option value="">加载失败</option>';
      sel.style.display = 'inline-block';
    }
  },

  send() {
    const input = document.getElementById('chat-input');
    const prompt = input.value.trim();
    if (!prompt || this.streaming) return;

    input.value = '';
    this.addMessage('user', prompt);
    this.streaming = true;
    this.setSending(true);

    const context = this.buildContext();
    const msgEl = this.addMessage('assistant', '');

    API.chatStream(
      prompt,
      context,
      this.currentModel,
      /* onChunk */
      (chunk) => { this.appendChunk(msgEl, chunk); },
      /* onDone */
      () => {
        this.streaming = false;
        this.setSending(false);
        if (!msgEl.textContent.trim()) {
          msgEl.innerHTML = '<em style="color:var(--text-tertiary)">无响应</em>';
        }
      },
      /* onError */
      (err) => {
        this.streaming = false;
        this.setSending(false);
        msgEl.innerHTML = '<span style="color:var(--danger-text)">错误: ' + esc(err) + '</span>';
      }
    );
  },

  buildContext() {
    const status = App.state.status;
    if (!status || !status.records) return '';
    const records = status.records || [];
    const failures = records.filter(r => (r.supervisor || {}).verdict !== 'PASS');
    const summary = {
      gate: status.supervisor_pass === status.total ? 'PASS' : 'REJECTED',
      total: status.total,
      assert_pass: status.assert_pass,
      supervisor_pass: status.supervisor_pass,
      avg_score: status.avg_score,
      failed_cases: failures.map(r => ({
        id: r.case_id,
        name: r.case_name,
        verdict: (r.supervisor || {}).verdict,
        score: (r.supervisor || {}).score,
      })).slice(0, 5),
    };
    return JSON.stringify(summary);
  },

  addMessage(role, content) {
    const container = document.getElementById('chat-messages');
    const el = document.createElement('div');
    el.className = 'chat-msg ' + role;
    if (content) el.textContent = content;
    container.appendChild(el);
    container.scrollTop = container.scrollHeight;
    this.messages.push({ role, content, el });
    return el;
  },

  appendChunk(el, chunk) {
    el.textContent += chunk;
    const container = document.getElementById('chat-messages');
    container.scrollTop = container.scrollHeight;
  },

  setSending(sending) {
    const btn = document.getElementById('chat-send');
    btn.disabled = sending;
    btn.textContent = sending ? '...' : '发送';
  }
};

document.addEventListener('DOMContentLoaded', () => Chat.init());
