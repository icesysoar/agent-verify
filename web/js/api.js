/* ===== API Module ===== */
const API = {
  base: '',

  async get(endpoint) {
    const res = await fetch(this.base + endpoint);
    if (!res.ok) throw new Error(`API ${endpoint} returned ${res.status}`);
    return res.json();
  },

  /* SSE streaming for chat — use POST to avoid URL length limits */
  async chatStream(prompt, context, model, onChunk, onDone, onError) {
    try {
      const body = { prompt, context: context || '' };
      if (model) body.model = model;
      const res = await fetch(this.base + '/api/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error(`Chat API returned ${res.status}`);
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      while (true) {
        const { done, value } = await reader.read();
        if (done) { onDone(); break; }
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';
        for (const line of lines) {
          if (line.startsWith('data: ')) {
            const data = line.slice(6);
            if (data === '[DONE]') { onDone(); return; }
            try {
              const json = JSON.parse(data);
              if (json.error) { onError(json.error); return; }
              if (json.chunk) onChunk(json.chunk);
              if (json.done) { onDone(); return; }
            } catch {
              if (data) onChunk(data);
            }
          }
        }
      }
    } catch (e) {
      onError(e.message);
    }
  },

  /* Poll dashboard status */
  async pollStatus() {
    try {
      const data = await this.get('/api/status');
      return data;
    } catch {
      return null;
    }
  },

  /* History endpoints */
  async getHistory() {
    return this.get('/api/history');
  },

  async getHistoryRun(runId) {
    return this.get('/api/history/' + encodeURIComponent(runId));
  },

  /* Trends */
  async getTrends() {
    return this.get('/api/trends');
  }
};
