/* ===== App Core: Router, State, Theme ===== */

const App = {
  currentPage: 'dashboard',
  state: {
    status: null,
    history: [],
  },

  init() {
    this.bindNavigation();
    this.bindTheme();
    this.navigate('dashboard');
    this.startStatusPoll();
  },

  /* ---- Navigation ---- */
  bindNavigation() {
    document.querySelectorAll('.nav-item').forEach(el => {
      el.addEventListener('click', () => {
        const page = el.dataset.page;
        if (page) this.navigate(page);
      });
    });
  },

  navigate(page) {
    this.currentPage = page;
    document.querySelectorAll('.nav-item').forEach(el => {
      el.classList.toggle('active', el.dataset.page === page);
    });
    document.querySelectorAll('.page').forEach(el => {
      el.classList.toggle('active', el.id === 'page-' + page);
    });
    if (page === 'dashboard') Dashboard.render(this.state.status);
    if (page === 'reports') Reports.render();
    if (page === 'chat') Chat.focus();
  },

  /* ---- Theme ---- */
  bindTheme() {
    const toggle = document.getElementById('theme-toggle');
    const saved = localStorage.getItem('agent-verify-theme') || 'light';
    document.documentElement.setAttribute('data-theme', saved);
    toggle.addEventListener('click', () => {
      const current = document.documentElement.getAttribute('data-theme');
      const next = current === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      localStorage.setItem('agent-verify-theme', next);
    });
    // Keyboard shortcut: Ctrl+Shift+T
    document.addEventListener('keydown', e => {
      if (e.ctrlKey && e.shiftKey && e.key === 'T') {
        toggle.click();
      }
    });
  },

  /* ---- Status Polling ---- */
  startStatusPoll() {
    const poll = async () => {
      const data = await API.pollStatus();
      if (data && data.total) {
        const changed = JSON.stringify(data) !== JSON.stringify(this.state.status);
        this.state.status = data;
        if (changed && this.currentPage === 'dashboard') {
          Dashboard.render(data);
        }
        // Update status bar
        this.updateStatusBar(data);
      }
      setTimeout(poll, 1500);
    };
    poll();
  },

  updateStatusBar(data) {
    const bar = document.getElementById('status-bar');
    if (!data || !data.total) {
      bar.innerHTML = '<span class="status-dot"></span>等待测试启动...';
      return;
    }
    const running = data.running;
    const dotCls = running ? 'running' : '';
    const text = running ? '执行中' : '测试完成';
    bar.innerHTML = `<span class="status-dot ${dotCls}"></span>${text} &middot; 裁判: ${esc(data.supervisor_type || '')} &middot; 用例: ${data.progress}/${data.total}`;
  },
};

// Global escape helper
function esc(s) {
  return (s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

document.addEventListener('DOMContentLoaded', () => App.init());
