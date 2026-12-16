// REST & WebSocket client supporting both Render (same-origin) and GitHub Pages (remote API)
const DEFAULT_RENDER_API = 'https://chesspad.onrender.com';

function resolveApiBase() {
  if (window.CHESSPAD_API_URL) return window.CHESSPAD_API_URL.replace(/\/$/, '');
  const host = window.location.hostname;
  if (host.endsWith('github.io') || window.location.protocol === 'file:') {
    return DEFAULT_RENDER_API;
  }
  return window.location.origin;
}

const API_BASE = resolveApiBase();

const ApiClient = {
  baseUrl: API_BASE,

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

  verifyAdmin(adminKey) {
    return this.request('/api/admin/verify', {
      method: 'POST',
      headers: adminKey ? { 'X-Admin-Key': adminKey } : {},
    });
  },

  listMatches() {
    return this.request('/api/matches?limit=100');
  },

  listAdminMatches(adminKey = '') {
    const headers = adminKey ? { 'X-Admin-Key': adminKey } : {};
    return this.request('/api/admin/matches', { headers });
  },

  rotateTeamKey(teamId, adminKey = '') {
    const headers = adminKey ? { 'X-Admin-Key': adminKey } : {};
    return this.request(`/api/admin/teams/${encodeURIComponent(teamId)}/rotate-key`, {
      method: 'POST',
      headers,
    });
  },

  createPairings(payload, adminKey = '') {
    const headers = adminKey ? { 'X-Admin-Key': adminKey } : {};
    return this.request('/api/admin/pairings', {
      method: 'POST',
      headers,
      body: JSON.stringify(payload),
    });
  },

  getSettings() {
    return this.request('/api/admin/settings');
  },

  updateSettings(payload, adminKey = '') {
    const headers = adminKey ? { 'X-Admin-Key': adminKey } : {};
    return this.request('/api/admin/settings', {
      method: 'POST',
      headers,
      body: JSON.stringify(payload),
    });
  },

  lookupCode(code) {
    return this.request(`/api/lookup?code=${encodeURIComponent(code)}`);
  },

  listTeams() {
    return this.request('/api/teams');
  },

  getTeamProfile(teamId) {
    return this.request(`/api/teams/${encodeURIComponent(teamId)}/matches`);
  },

  registerTeam(teamName) {
    return this.request('/api/teams/register', {
      method: 'POST',
      body: JSON.stringify({ team_name: teamName }),
    });
  },

  verifyTeam(teamKey) {
    return this.request('/api/teams/verify', {
      method: 'POST',
      body: JSON.stringify({ team_key: teamKey }),
    });
  },

  getResults(round = '') {
    const q = round ? `?round=${encodeURIComponent(round)}` : '';
    return this.request(`/api/results${q}`);
  },

  getStandings(round = '') {
    const q = round ? `?round=${encodeURIComponent(round)}` : '';
    return this.request(`/api/standings${q}`);
  },

  createMatch(payload, adminKey = '') {
    const headers = adminKey ? { 'X-Admin-Key': adminKey } : {};
    return this.request('/api/matches', {
      method: 'POST',
      headers,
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

  deleteMatch(matchId, adminKey = '') {
    const headers = adminKey ? { 'X-Admin-Key': adminKey } : {};
    return this.request(`/api/matches/${encodeURIComponent(matchId)}`, {
      method: 'DELETE',
      headers,
    });
  },

  clearAllMatches(adminKey = '') {
    const headers = adminKey ? { 'X-Admin-Key': adminKey } : {};
    return this.request('/api/matches?confirm=true', { method: 'DELETE', headers });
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
    const wsBase = API_BASE.replace(/^http/, 'ws');
    const ws = new WebSocket(`${wsBase}/ws/matches/${encodeURIComponent(matchId)}`);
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
