// REST & WebSocket client for ArenaChess API
const API_BASE = (() => {
  const params = new URLSearchParams(window.location.search);
  const fromQuery = params.get('api');
  if (fromQuery) {
    localStorage.setItem('arenachess_api_base', fromQuery.replace(/\/+$/, ''));
  }
  return window.ARENACHESS_API_BASE || localStorage.getItem('arenachess_api_base') || '';
})();

const ApiClient = {
  async request(path, options = {}) {
    const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) };
    const res = await fetch(`${API_BASE}${path}`, { ...options, headers });
    const text = await res.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = text;
    }
    if (!res.ok) {
      const msg = data && data.message ? `${data.code}: ${data.message}` : `HTTP ${res.status}`;
      throw new Error(msg);
    }
    return data;
  },

  listMatches() {
    return this.request('/api/matches?limit=50');
  },

  createMatch(payload) {
    return this.request('/api/matches', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  joinMatch(matchId, payload) {
    return this.request(`/api/matches/${encodeURIComponent(matchId)}/join`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  getMatch(matchId) {
    return this.request(`/api/matches/${encodeURIComponent(matchId)}`);
  },

  submitMove(matchId, token, move, expectedPly = null) {
    const body = { move };
    if (expectedPly !== null) body.expected_ply = expectedPly;
    return this.request(`/api/matches/${encodeURIComponent(matchId)}/moves`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
      body: JSON.stringify(body),
    });
  },

  resign(matchId, token) {
    return this.request(`/api/matches/${encodeURIComponent(matchId)}/resign`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
    });
  },

  offerOrAcceptDraw(matchId, token) {
    return this.request(`/api/matches/${encodeURIComponent(matchId)}/draw/offer`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
    });
  },

  claimDraw(matchId, token) {
    return this.request(`/api/matches/${encodeURIComponent(matchId)}/draw/claim`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
    });
  },

  connectMatchWS(matchId, onMessage, onStatus) {
    let wsUrl;
    if (API_BASE) {
      const u = new URL(API_BASE);
      const proto = u.protocol === 'https:' ? 'wss:' : 'ws:';
      wsUrl = `${proto}//${u.host}/ws/matches/${encodeURIComponent(matchId)}`;
    } else {
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      wsUrl = `${proto}//${window.location.host}/ws/matches/${encodeURIComponent(matchId)}`;
    }
    const ws = new WebSocket(wsUrl);
    ws.onopen = () => onStatus('connected');
    ws.onclose = () => onStatus('disconnected');
    ws.onerror = () => onStatus('error');
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        onMessage(msg);
      } catch {
        // ignore non-json pong
      }
    };
    return ws;
  },
};
