// ChessPad UI Controller — Clean Lichess-style layout with Team Accounts & HF Sync
(function () {
  // Escape untrusted API values before interpolating into HTML templates.
  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (character) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    })[character]);
  }

  const viewLive = document.getElementById('view-live');
  const viewStandings = document.getElementById('view-standings');
  const viewTeams = document.getElementById('view-teams');
  const viewApi = document.getElementById('view-api');
  const viewAdmin = document.getElementById('view-admin');
  const viewMatch = document.getElementById('view-match');
  const navTabs = document.getElementById('main-nav-tabs');
  const wsStatusEl = document.getElementById('ws-status');

  document.getElementById('guide-skill-btn').href = `${ApiClient.baseUrl}/SKILL.md`;
  document.getElementById('guide-docs-btn').href = `${ApiClient.baseUrl}/docs`;
  document.getElementById('btn-csv-export').href = `${ApiClient.baseUrl}/api/results/export`;

  document.getElementById('guide-python-snippet').textContent =
`import httpx

BASE = "${ApiClient.baseUrl}"
MATCH_ID = "m_xxxxxxxx"
TEAM_KEY = "cp_your_team_key"

ply = -1
headers = {"Authorization": f"Bearer {TEAM_KEY}"}
with httpx.Client(timeout=35.0) as client:
    while True:
        state = client.get(
            f"{BASE}/api/matches/{MATCH_ID}/wait",
            params={"since_ply": max(0, ply), "timeout": 25},
        ).json()
        if state["status"] != "active":
            print("Finished:", state["result"], state["termination"])
            break
        ply = state["ply"]
        # Play only on your assigned side
        move = state["legal_moves_uci"][0]
        res = client.post(
            f"{BASE}/api/matches/{MATCH_ID}/moves",
            headers=headers,
            json={"move": move, "expected_ply": ply},
        )
        if res.status_code == 200:
            ply = res.json()["ply"]`;

  let currentMatchId = null;

  const pageState = {
    live: 1,
    recent: 1,
    standings: 1,
    results: 1,
    teams: 1,
    adminMatches: 1,
    adminTeams: 1,
  };

  function paginate(items, key, pageSize) {
    const total = items.length;
    const totalPages = Math.max(1, Math.ceil(total / pageSize));
    if (!pageState[key] || pageState[key] < 1) pageState[key] = 1;
    if (pageState[key] > totalPages) pageState[key] = totalPages;
    const page = pageState[key];
    const startIdx = (page - 1) * pageSize;
    return {
      slice: items.slice(startIdx, startIdx + pageSize),
      page,
      totalPages,
      total,
      startIdx,
    };
  }

  function renderPagination(containerId, key, info) {
    const el = document.getElementById(containerId);
    if (!el) return;
    if (info.totalPages <= 1) {
      el.classList.add('hidden');
      el.innerHTML = '';
      return;
    }
    el.classList.remove('hidden');
    const from = info.startIdx + 1;
    const to = Math.min(info.startIdx + info.slice.length, info.total);
    el.innerHTML = `
      <span>Showing ${from}&ndash;${to} of ${info.total}</span>
      <div class="pagination-controls">
        <button type="button" class="btn btn-sm pg-prev" ${info.page <= 1 ? 'disabled' : ''}>Prev</button>
        <span class="pagination-info">Page ${info.page} / ${info.totalPages}</span>
        <button type="button" class="btn btn-sm pg-next" ${info.page >= info.totalPages ? 'disabled' : ''}>Next</button>
      </div>
    `;
    el.querySelector('.pg-prev').onclick = () => {
      if (pageState[key] > 1) {
        pageState[key] -= 1;
        refreshData();
      }
    };
    el.querySelector('.pg-next').onclick = () => {
      if (pageState[key] < info.totalPages) {
        pageState[key] += 1;
        refreshData();
      }
    };
  }
  let currentState = null;
  let activeWs = null;
  let reconnectTimer = null;
  let fallbackPollTimer = null;
  let flipped = false;
  let viewingPly = null;
  let replayTimer = null;
  let soundEnabled = true;
  let audioCtx = null;
  let pendingSeatJoin = null;

  function showToast(message, type = 'info') {
    const container = document.getElementById('toast-container');
    const el = document.createElement('div');
    el.className = `toast ${type === 'success' ? 'toast-success' : type === 'error' ? 'toast-error' : ''}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => {
      el.style.opacity = '0';
      setTimeout(() => el.remove(), 220);
    }, 3200);
  }

  function copyText(text, label = 'Copied') {
    navigator.clipboard.writeText(text);
    showToast(label, 'success');
  }

  function showConfirm(title, message) {
    return new Promise((resolve) => {
      const modal = document.getElementById('confirm-modal');
      document.getElementById('confirm-modal-title').textContent = title;
      document.getElementById('confirm-modal-msg').textContent = message;
      modal.classList.remove('hidden');

      const cleanup = (val) => {
        modal.classList.add('hidden');
        document.getElementById('confirm-modal-yes').onclick = null;
        document.getElementById('confirm-modal-no').onclick = null;
        resolve(val);
      };
      document.getElementById('confirm-modal-yes').onclick = () => cleanup(true);
      document.getElementById('confirm-modal-no').onclick = () => cleanup(false);
    });
  }

  function getAdminKey() {
    return sessionStorage.getItem('chesspad_admin_key') || '';
  }

  function setAdminKey(key) {
    if (key) sessionStorage.setItem('chesspad_admin_key', key);
    else sessionStorage.removeItem('chesspad_admin_key');
  }

  function getSavedTeam() {
    try {
      return JSON.parse(localStorage.getItem('chesspad_team') || 'null');
    } catch {
      return null;
    }
  }

  function setSavedTeam(teamObj) {
    if (teamObj) localStorage.setItem('chesspad_team', JSON.stringify(teamObj));
    else localStorage.removeItem('chesspad_team');
    renderTeamHeader();
  }

  function renderTeamHeader() {
    const team = getSavedTeam();
    const lbl = document.getElementById('header-team-label');
    const btnIn = document.getElementById('btn-header-signin');
    const btnOut = document.getElementById('btn-header-signout');
    const homeBox = document.getElementById('home-team-box');

    if (team) {
      lbl.textContent = `${team.team_name} (${team.team_id})`;
      btnIn.classList.add('hidden');
      btnOut.classList.remove('hidden');
      homeBox.innerHTML = `
        <div style="color:var(--text-strong);font-weight:600;margin-bottom:4px;">${escapeHtml(team.team_name)}</div>
        <div class="mono" style="font-size:0.8rem;margin-bottom:10px;">ID: ${escapeHtml(team.team_id)}</div>
        <div style="display:flex;gap:6px;">
          <button id="btn-home-copy-key" class="btn btn-sm">Copy Team Key</button>
          <button id="btn-home-teams-tab" class="btn btn-sm">Teams</button>
        </div>
      `;
      document.getElementById('btn-home-copy-key').onclick = () => copyText(team.team_key, 'Team Key copied');
      document.getElementById('btn-home-teams-tab').onclick = () => showTab('teams');
    } else {
      lbl.textContent = '';
      btnIn.classList.remove('hidden');
      btnOut.classList.add('hidden');
      homeBox.innerHTML = `
        <p style="margin-bottom:10px;">Not signed in. Register a team to get a <code>team_id</code> and <code>team_key</code> for your agent or browser play.</p>
        <button id="btn-home-reg-team" class="btn btn-sm btn-primary">Register / Sign In</button>
      `;
      document.getElementById('btn-home-reg-team').onclick = () => showTab('teams');
    }
  }

  function playMoveSound(isCheck = false) {
    if (!soundEnabled) return;
    try {
      if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = isCheck ? 'triangle' : 'sine';
      osc.frequency.setValueAtTime(isCheck ? 520 : 280, audioCtx.currentTime);
      osc.frequency.exponentialRampToValueAtTime(isCheck ? 320 : 120, audioCtx.currentTime + 0.06);
      gain.gain.setValueAtTime(0.08, audioCtx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + 0.07);
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start();
      osc.stop(audioCtx.currentTime + 0.075);
    } catch {
      // ignore audio restriction
    }
  }

  const boardUI = new ChessBoardUI(
    document.getElementById('chessboard'),
    document.getElementById('promo-modal'),
    async (uciMove) => {
      if (!currentMatchId || !currentState) return;
      const token = getActiveTurnToken(currentState);
      if (!token) return;
      try {
        const updated = await ApiClient.submitMove(currentMatchId, token, uciMove, currentState.ply);
        viewingPly = null;
        applyMatchState(updated, true);
      } catch (err) {
        showToast(err.message, 'error');
      }
    }
  );

  const clockTicker = new ClockTicker(({ untimed, running, active_side, whiteMs, blackMs }) => {
    const topIsWhite = flipped;
    const topMs = topIsWhite ? whiteMs : blackMs;
    const botMs = topIsWhite ? blackMs : whiteMs;
    const topSide = topIsWhite ? 'white' : 'black';
    const botSide = topIsWhite ? 'black' : 'white';

    const topClock = document.getElementById('top-clock');
    const botClock = document.getElementById('bot-clock');
    topClock.textContent = formatClockMs(topMs, untimed);
    botClock.textContent = formatClockMs(botMs, untimed);

    topClock.className = 'clock-box' + (running && active_side === topSide ? ' running' : '') + (!untimed && topMs < 10000 && topMs > 0 ? ' low-time' : '');
    botClock.className = 'clock-box' + (running && active_side === botSide ? ' running' : '') + (!untimed && botMs < 10000 && botMs > 0 ? ' low-time' : '');
  });

  function saveMatchTokens(matchId, tokens) {
    const key = `chesspad_tokens_${matchId}`;
    const existing = JSON.parse(localStorage.getItem(key) || '{}');
    localStorage.setItem(key, JSON.stringify({ ...existing, ...tokens }));
  }

  function loadMatchTokens(matchId) {
    try {
      return JSON.parse(localStorage.getItem(`chesspad_tokens_${matchId}`) || '{}');
    } catch {
      return {};
    }
  }

  function getTokenForSide(state, side) {
    if (!state[side].joined) return null;
    const tokens = loadMatchTokens(state.match_id);
    if (side === 'white' && tokens.white_token) return tokens.white_token;
    if (side === 'black' && tokens.black_token) return tokens.black_token;
    const team = getSavedTeam();
    if (team) {
      if (side === 'white' && state.white.team_id === team.team_id) return team.team_key;
      if (side === 'black' && state.black.team_id === team.team_id) return team.team_key;
    }
    return null;
  }

  function getActiveTurnToken(state) {
    return getTokenForSide(state, state.turn);
  }

  function getAnyPlayerToken(state) {
    return getTokenForSide(state, 'white') || getTokenForSide(state, 'black');
  }

  function stopReplay() {
    if (replayTimer) {
      clearInterval(replayTimer);
      replayTimer = null;
      const playBtn = document.getElementById('btn-nav-play');
      if (playBtn) playBtn.textContent = 'Play';
    }
  }

  function cleanupMatchConnection() {
    stopReplay();
    if (activeWs) {
      activeWs.onclose = null;
      activeWs.close();
      activeWs = null;
    }
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (fallbackPollTimer) {
      clearInterval(fallbackPollTimer);
      fallbackPollTimer = null;
    }
  }

  function hideAllViews() {
    viewLive.classList.add('hidden');
    viewStandings.classList.add('hidden');
    viewTeams.classList.add('hidden');
    viewApi.classList.add('hidden');
    viewAdmin.classList.add('hidden');
    viewMatch.classList.add('hidden');
  }

  function updateTabButtons(tab) {
    document.querySelectorAll('.nav-tab').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.tab === tab);
    });
  }

  function buildBaseUrl(tab = 'live') {
    const base = window.location.hostname.endsWith('github.io') ? window.location.pathname : '/';
    if (!tab || tab === 'live') return base;
    return `${base}?tab=${encodeURIComponent(tab)}`;
  }

  function showTab(tab, pushHistory = true) {
    document.body.classList.remove('arena-mode');
    cleanupMatchConnection();
    clockTicker.stop();
    currentMatchId = null;
    currentState = null;
    viewingPly = null;
    hideAllViews();
    navTabs.classList.remove('hidden');
    updateTabButtons(tab);

    if (tab === 'live') viewLive.classList.remove('hidden');
    else if (tab === 'standings') viewStandings.classList.remove('hidden');
    else if (tab === 'teams') viewTeams.classList.remove('hidden');
    else if (tab === 'api') viewApi.classList.remove('hidden');

    if (pushHistory) {
      window.history.pushState({ view: 'tab', tab, canGoBack: true }, '', buildBaseUrl(tab));
    }

    wsStatusEl.classList.add('hidden');
    refreshData();
  }

  function showAdminView(pushHistory = true) {
    document.body.classList.remove('arena-mode');
    cleanupMatchConnection();
    clockTicker.stop();
    currentMatchId = null;
    currentState = null;
    hideAllViews();
    navTabs.classList.remove('hidden');
    updateTabButtons('');
    viewAdmin.classList.remove('hidden');
    if (pushHistory) {
      const base = window.location.hostname.endsWith('github.io') ? `${window.location.pathname}?admin=1` : '/admin';
      window.history.pushState({ view: 'admin', canGoBack: true }, '', base);
    }
    wsStatusEl.classList.add('hidden');
    checkAdminAuth();
  }

  async function checkAdminAuth() {
    const loginBox = document.getElementById('admin-login-box');
    const panel = document.getElementById('admin-panel');
    const saved = getAdminKey();
    try {
      const res = await ApiClient.verifyAdmin(saved);
      if (res.authorized) {
        loginBox.classList.add('hidden');
        panel.classList.remove('hidden');
        refreshData();
        return;
      }
    } catch {
      setAdminKey('');
    }
    loginBox.classList.remove('hidden');
    panel.classList.add('hidden');
  }

  function buildWatchUrl(matchId) {
    if (window.location.hostname.endsWith('github.io') || window.location.protocol === 'file:') {
      return `${window.location.origin}${window.location.pathname}?match=${matchId}`;
    }
    return `${window.location.origin}/match/${matchId}`;
  }

  function navigateToMatch(matchId, pushHistory = true) {
    document.body.classList.add('arena-mode');
    currentMatchId = matchId;
    viewingPly = null;
    hideAllViews();
    navTabs.classList.add('hidden');
    viewMatch.classList.remove('hidden');

    if (pushHistory) {
      if (window.location.hostname.endsWith('github.io') || window.location.protocol === 'file:') {
        window.history.pushState({ view: 'match', matchId, canGoBack: true }, '', `?match=${matchId}`);
      } else {
        window.history.pushState({ view: 'match', matchId, canGoBack: true }, '', `/match/${matchId}`);
      }
    }
    openMatchSession(matchId);
  }

  async function refreshData() {
    try {
      const [matches, standings, results, teams] = await Promise.all([
        ApiClient.listMatches(),
        ApiClient.getStandings(),
        ApiClient.getResults(),
        ApiClient.listTeams(),
      ]);

      const liveMatches = matches.filter((m) => m.status === 'active' || m.status === 'waiting');
      const completedMatches = matches.filter((m) => m.status === 'completed');

      const statActive = document.getElementById('stat-active-matches');
      const statComp = document.getElementById('stat-completed-matches');
      const statTeams = document.getElementById('stat-teams-count');
      if (statActive) statActive.textContent = String(liveMatches.length);
      if (statComp) statComp.textContent = String(completedMatches.length);
      if (statTeams) statTeams.textContent = String(teams.length);

      // Your Assigned Match Rooms (for signed-in team)
      const myRoomsPanel = document.getElementById('my-rooms-panel');
      const myRoomsBody = document.getElementById('my-rooms-tbody');
      const savedTeam = getSavedTeam();
      const myRooms = savedTeam
        ? liveMatches.filter((m) => m.white.team_id === savedTeam.team_id || m.black.team_id === savedTeam.team_id)
        : [];
      if (myRooms.length) {
        myRoomsPanel.classList.remove('hidden');
        myRoomsBody.innerHTML = '';
        for (const m of myRooms) {
          const isWhite = m.white.team_id === savedTeam.team_id;
          const opp = isWhite ? (m.black.name || 'Open') : (m.white.name || 'Open');
          const roundTag = m.metadata && m.metadata.round ? m.metadata.round : '-';
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td class="mono">${m.match_id}</td>
            <td>${escapeHtml(roundTag)}</td>
            <td><strong>${isWhite ? 'White' : 'Black'}</strong></td>
            <td>${escapeHtml(opp)}</td>
            <td><span class="tag tag-live">${m.status}</span></td>
            <td style="display:flex;gap:6px;">
              <button class="btn btn-sm btn-primary btn-enter">Enter Room</button>
              <button class="btn btn-sm btn-copy-agent">Copy Agent Config</button>
            </td>
          `;
          tr.querySelector('.btn-enter').onclick = () => navigateToMatch(m.match_id);
          tr.querySelector('.btn-copy-agent').onclick = () => copyText(
            `BASE_URL=${ApiClient.baseUrl}\nMATCH_ID=${m.match_id}\nTEAM_KEY=${savedTeam.team_key}`,
            'Agent config copied'
          );
          myRoomsBody.appendChild(tr);
        }
      } else {
        myRoomsPanel.classList.add('hidden');
      }

      // Active & Open Matches Table
      const liveBody = document.getElementById('live-matches-tbody');
      liveBody.innerHTML = '';
      const livePage = paginate(liveMatches, 'live', 6);
      if (!liveMatches.length) {
        liveBody.innerHTML = '<tr><td colspan="7" style="color:var(--text-muted);text-align:center;">No active matches right now.</td></tr>';
      } else {
        for (const m of livePage.slice) {
          const tr = document.createElement('tr');
          tr.className = 'clickable-row';
          const tc = m.untimed ? 'Untimed' : `${Math.round(m.initial_ms / 60000)}+${Math.round(m.increment_ms / 1000)}`;
          const roundTag = m.metadata && m.metadata.round ? m.metadata.round : '-';
          const tagCls = m.status === 'active' ? 'tag-live' : 'tag-wait';
          tr.innerHTML = `
            <td class="mono">${m.match_id}</td>
            <td>${escapeHtml(roundTag)}</td>
            <td>${m.white.name ? escapeHtml(m.white.name) : '<em>Open</em>'}</td>
            <td>${m.black.name ? escapeHtml(m.black.name) : '<em>Open</em>'}</td>
            <td>${tc}</td>
            <td>${m.ply}</td>
            <td><span class="tag ${tagCls}">${m.status}</span></td>
          `;
          tr.onclick = () => navigateToMatch(m.match_id);
          liveBody.appendChild(tr);
        }
      }
      renderPagination('live-matches-pagination', 'live', livePage);

      // Recent Results Table (Home)
      const recBody = document.getElementById('recent-matches-tbody');
      recBody.innerHTML = '';
      const recPage = paginate(completedMatches, 'recent', 6);
      if (!completedMatches.length) {
        recBody.innerHTML = '<tr><td colspan="6" style="color:var(--text-muted);text-align:center;">No completed matches yet.</td></tr>';
      } else {
        for (const m of recPage.slice) {
          const tr = document.createElement('tr');
          tr.className = 'clickable-row';
          const roundTag = m.metadata && m.metadata.round ? m.metadata.round : '-';
          tr.innerHTML = `
            <td class="mono">${m.match_id}</td>
            <td>${escapeHtml(roundTag)}</td>
            <td>${escapeHtml(m.white.name || 'White')}</td>
            <td>${escapeHtml(m.black.name || 'Black')}</td>
            <td>${m.result}</td>
            <td style="color:var(--text-strong);font-weight:600;">${escapeHtml(m.winner_name || '-')}</td>
          `;
          tr.onclick = () => navigateToMatch(m.match_id);
          recBody.appendChild(tr);
        }
      }
      renderPagination('recent-matches-pagination', 'recent', recPage);

      // Home Top Standings
      const homeSt = document.getElementById('home-standings-tbody');
      homeSt.innerHTML = '';
      if (!standings.length) {
        homeSt.innerHTML = '<tr><td colspan="4" style="color:var(--text-muted);text-align:center;">No standings yet.</td></tr>';
      } else {
        standings.slice(0, 5).forEach((s, idx) => {
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td>${idx + 1}</td>
            <td><strong>${escapeHtml(s.player_name)}</strong></td>
            <td>${s.wins}-${s.draws}-${s.losses}</td>
            <td><strong>${s.points}</strong></td>
          `;
          homeSt.appendChild(tr);
        });
      }

      // Full Standings
      const stBody = document.getElementById('standings-tbody');
      stBody.innerHTML = '';
      const stPage = paginate(standings, 'standings', 10);
      if (!standings.length) {
        stBody.innerHTML = '<tr><td colspan="8" style="color:var(--text-muted);text-align:center;">No completed matches yet.</td></tr>';
      } else {
        stPage.slice.forEach((s, idx) => {
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td>${stPage.startIdx + idx + 1}</td>
            <td><strong>${escapeHtml(s.player_name)}</strong></td>
            <td>${s.played}</td>
            <td>${s.wins}</td>
            <td>${s.draws}</td>
            <td>${s.losses}</td>
            <td>${s.win_rate}%</td>
            <td><strong>${s.points}</strong></td>
          `;
          stBody.appendChild(tr);
        });
      }
      renderPagination('standings-pagination', 'standings', stPage);

      // Results Log
      const resBody = document.getElementById('results-tbody');
      resBody.innerHTML = '';
      const resPage = paginate(results, 'results', 10);
      if (!results.length) {
        resBody.innerHTML = '<tr><td colspan="6" style="color:var(--text-muted);text-align:center;">No results logged yet.</td></tr>';
      } else {
        for (const r of resPage.slice) {
          const tr = document.createElement('tr');
          tr.className = 'clickable-row';
          tr.onclick = () => navigateToMatch(r.match_id);
          tr.innerHTML = `
            <td class="mono">${r.match_id}</td>
            <td>${escapeHtml(r.round || '-')}</td>
            <td>${escapeHtml(r.white_name)} vs ${escapeHtml(r.black_name)}</td>
            <td><strong>${escapeHtml(r.winner_name || r.result)}</strong></td>
            <td>${r.result} (${escapeHtml(r.termination || '')})</td>
            <td>
              <button type="button" class="btn btn-sm btn-primary" data-replay="${r.match_id}">Replay</button>
              <a href="${ApiClient.baseUrl}/api/matches/${r.match_id}/pgn" target="_blank" class="btn btn-sm" onclick="event.stopPropagation()">PGN</a>
            </td>
          `;
          resBody.appendChild(tr);
        }
      }
      renderPagination('results-pagination', 'results', resPage);

      // Registered Teams Table (clickable to view team matches)
      const teamsBody = document.getElementById('teams-tbody');
      teamsBody.innerHTML = '';
      const teamsPage = paginate(teams, 'teams', 10);
      if (!teams.length) {
        teamsBody.innerHTML = '<tr><td colspan="2" style="color:var(--text-muted);text-align:center;">No teams registered yet.</td></tr>';
      } else {
        for (const t of teamsPage.slice) {
          const tr = document.createElement('tr');
          tr.className = 'clickable-row';
          tr.innerHTML = `
            <td><strong>${escapeHtml(t.team_name)}</strong></td>
            <td class="mono">${escapeHtml(t.team_id)}</td>
          `;
          tr.onclick = () => openTeamProfile(t.team_id);
          teamsBody.appendChild(tr);
        }
      }
      renderPagination('teams-pagination', 'teams', teamsPage);

      // Admin Dropdowns & Credentials Sheet
      if (!document.getElementById('admin-panel').classList.contains('hidden')) {
        const wSel = document.getElementById('create-white-team');
        const bSel = document.getElementById('create-black-team');
        const prevW = wSel.value;
        const prevB = bSel.value;
        const optsHtml = `<option value="">-- Open / Custom --</option>` +
          teams.map((t) => `<option value="${escapeHtml(t.team_id)}">${escapeHtml(t.team_name)} (${escapeHtml(t.team_id)})</option>`).join('');
        wSel.innerHTML = optsHtml;
        bSel.innerHTML = optsHtml;
        if (prevW) wSel.value = prevW;
        if (prevB) bSel.value = prevB;

        const admBody = document.getElementById('admin-matches-tbody');
        try {
          const creds = await ApiClient.listAdminMatches(getAdminKey());
          const searchQ = (document.getElementById('admin-match-search')?.value || '').trim().toLowerCase();
          const statusFilter = document.getElementById('admin-match-filter')?.value || 'all';
          const filteredCreds = creds.filter((c) => {
            if (statusFilter === 'archived' && !c.is_deleted) return false;
            if (statusFilter !== 'all' && statusFilter !== 'archived' && (c.is_deleted || c.status !== statusFilter)) return false;
            if (searchQ) {
              const hay = `${c.match_id} ${c.round || ''} ${c.white_name || ''} ${c.black_name || ''}`.toLowerCase();
              if (!hay.includes(searchQ)) return false;
            }
            return true;
          });
          const admPage = paginate(filteredCreds, 'adminMatches', 8);
          admBody.innerHTML = '';
          if (!filteredCreds.length) {
            admBody.innerHTML = '<tr><td colspan="5" style="color:var(--text-muted);text-align:center;">No matches match this filter.</td></tr>';
          } else {
            for (const c of admPage.slice) {
              const tr = document.createElement('tr');
              const wPass = c.white_passcode ? `<span class="code-chip" data-copy="${escapeHtml(c.white_passcode)}">${escapeHtml(c.white_passcode)}</span>` : '<small style="color:var(--text-muted);">Open</small>';
              const bPass = c.black_passcode ? `<span class="code-chip" data-copy="${escapeHtml(c.black_passcode)}">${escapeHtml(c.black_passcode)}</span>` : '<small style="color:var(--text-muted);">Open</small>';
              const statusTag = c.is_deleted ? '<span class="tag">archived</span>' : `<span class="tag ${c.status === 'active' ? 'tag-live' : c.status === 'waiting' ? 'tag-wait' : ''}">${c.status}</span>`;
              const actionBtn = c.is_deleted
                ? '<button class="btn btn-sm btn-restore">Restore</button>'
                : '<button class="btn btn-sm btn-danger btn-del">Archive</button>';
              tr.innerHTML = `
                <td><span class="mono">${c.match_id}</span><br/><small style="color:var(--text-muted)">${escapeHtml(c.round || '-')}</small></td>
                <td><strong>${escapeHtml(c.white_name || 'Open')}</strong><br/>${wPass}</td>
                <td><strong>${escapeHtml(c.black_name || 'Open')}</strong><br/>${bPass}</td>
                <td>${statusTag}</td>
                <td style="display:flex;gap:6px;flex-wrap:wrap;">
                  <button class="btn btn-sm btn-primary btn-watch">Watch</button>
                  ${actionBtn}
                </td>
              `;
              tr.querySelectorAll('.code-chip').forEach((chip) => {
                chip.onclick = () => copyText(chip.dataset.copy, `Copied ${chip.dataset.copy}`);
              });
              tr.querySelector('.btn-watch').onclick = () => navigateToMatch(c.match_id);
              if (c.is_deleted) {
                tr.querySelector('.btn-restore').onclick = async () => {
                  try {
                    await ApiClient.restoreMatch(c.match_id, getAdminKey());
                    showToast(`Restored ${c.match_id}`, 'success');
                    refreshData();
                  } catch (err) {
                    showToast(err.message, 'error');
                  }
                };
              } else {
                tr.querySelector('.btn-del').onclick = async () => {
                  const ok = await showConfirm('Archive Match', `Soft-delete match ${c.match_id}? (You can restore it later.)`);
                  if (!ok) return;
                  try {
                    await ApiClient.deleteMatch(c.match_id, getAdminKey());
                    showToast(`Archived ${c.match_id}`, 'success');
                    refreshData();
                  } catch (err) {
                    showToast(err.message, 'error');
                  }
                };
              }
              admBody.appendChild(tr);
            }
          }
          renderPagination('admin-matches-pagination', 'adminMatches', admPage);
        } catch (adminErr) {
          admBody.innerHTML = `<tr><td colspan="5" style="color:var(--danger);text-align:center;">Failed to load credentials: ${escapeHtml(adminErr.message)}</td></tr>`;
          renderPagination('admin-matches-pagination', 'adminMatches', { totalPages: 1 });
        }

        // Admin Team Management & Knockout Checkboxes
        const [allTeams, scoringCfg] = await Promise.all([
          ApiClient.listAdminTeams(getAdminKey()),
          ApiClient.getScoring(),
        ]);
        if (document.activeElement !== document.getElementById('score-win') &&
            document.activeElement !== document.getElementById('score-draw') &&
            document.activeElement !== document.getElementById('score-loss')) {
          document.getElementById('score-win').value = scoringCfg.win_points;
          document.getElementById('score-draw').value = scoringCfg.draw_points;
          document.getElementById('score-loss').value = scoringCfg.loss_points;
        }

        const admTeamsBody = document.getElementById('admin-teams-tbody');
        admTeamsBody.innerHTML = '';
        const koList = document.getElementById('ko-teams-list');
        const prevChecked = new Set(Array.from(koList.querySelectorAll('input:checked')).map((el) => el.value));
        koList.innerHTML = '';

        for (const t of allTeams) {
          if (!t.is_deleted) {
            const lbl = document.createElement('label');
            lbl.className = 'checkbox-row';
            lbl.style.margin = '0';
            lbl.innerHTML = `<input type="checkbox" value="${escapeHtml(t.team_id)}" ${prevChecked.has(t.team_id) ? 'checked' : ''} /> <span>${escapeHtml(t.team_name)} (${escapeHtml(t.team_id)})</span>`;
            koList.appendChild(lbl);
          }
        }

        const admTeamsPage = paginate(allTeams, 'adminTeams', 8);
        if (!allTeams.length) {
          admTeamsBody.innerHTML = '<tr><td colspan="4" style="color:var(--text-muted);text-align:center;">No teams registered yet.</td></tr>';
        } else {
          for (const t of admTeamsPage.slice) {
            const tr = document.createElement('tr');
            const stTag = t.is_deleted ? '<span class="tag">archived</span>' : '<span class="tag tag-live">active</span>';
            const toggleBtn = t.is_deleted
              ? '<button class="btn btn-sm btn-restore-team">Restore</button>'
              : '<button class="btn btn-sm btn-danger btn-del-team">Archive</button>';
            tr.innerHTML = `
              <td><strong>${escapeHtml(t.team_name)}</strong></td>
              <td class="mono">${escapeHtml(t.team_id)}</td>
              <td>${stTag}</td>
              <td style="display:flex;gap:6px;">
                <button class="btn btn-sm btn-rot">Regen Key</button>
                ${toggleBtn}
              </td>
            `;
            tr.querySelector('.btn-rot').onclick = async () => {
              const ok = await showConfirm('Regenerate Team Key', `Invalidate old key and issue a new team_key for ${t.team_name}?`);
              if (!ok) return;
              try {
                const res = await ApiClient.rotateTeamKey(t.team_id, getAdminKey());
                const box = document.getElementById('admin-team-key-box');
                box.classList.remove('hidden');
                box.innerHTML = `New key for <strong>${escapeHtml(res.team_name)}</strong>: <span class="code-chip" id="cp-rot-key">${escapeHtml(res.team_key)}</span>`;
                document.getElementById('cp-rot-key').onclick = () => copyText(res.team_key, 'New Team Key copied');
                showToast(`Key regenerated for ${t.team_name}`, 'success');
              } catch (err) {
                showToast(err.message, 'error');
              }
            };
            if (t.is_deleted) {
              tr.querySelector('.btn-restore-team').onclick = async () => {
                await ApiClient.restoreTeam(t.team_id, getAdminKey());
                showToast(`Restored ${t.team_name}`, 'success');
                refreshData();
              };
            } else {
              tr.querySelector('.btn-del-team').onclick = async () => {
                const ok = await showConfirm('Archive Team', `Disable and archive ${t.team_name}?`);
                if (!ok) return;
                await ApiClient.softDeleteTeam(t.team_id, getAdminKey());
                showToast(`Archived ${t.team_name}`, 'success');
                refreshData();
              };
            }
            admTeamsBody.appendChild(tr);
          }
        }
        renderPagination('admin-teams-pagination', 'adminTeams', admTeamsPage);
      }
    } catch (err) {
      console.error('Data refresh error:', err);
    }
  }

  async function openTeamProfile(teamId) {
    try {
      const data = await ApiClient.getTeamProfile(teamId);
      const panel = document.getElementById('team-profile-panel');
      panel.classList.remove('hidden');
      document.getElementById('team-profile-title').textContent = `${data.team.team_name} (${data.team.team_id})`;
      const s = data.stats;
      document.getElementById('team-profile-stats').textContent =
        `Played: ${s.played} | W: ${s.wins} D: ${s.draws} L: ${s.losses} | Points: ${s.points} (${s.win_rate}%)`;

      const tbody = document.getElementById('team-profile-tbody');
      tbody.innerHTML = '';
      const all = [
        ...data.active_matches.map((m) => ({
          match_id: m.match_id,
          round: m.metadata && m.metadata.round ? m.metadata.round : '-',
          opponent: m.white.team_id === teamId ? (m.black.name || 'Open') : (m.white.name || 'Open'),
          result: `${m.status} (ply ${m.ply})`,
        })),
        ...data.completed_matches.map((r) => ({
          match_id: r.match_id,
          round: r.round || '-',
          opponent: (r.white_team_id === teamId || r.white_name === data.team.team_name) ? r.black_name : r.white_name,
          result: `${r.result} (${r.winner_name || r.termination || ''})`,
        })),
      ];

      if (!all.length) {
        tbody.innerHTML = '<tr><td colspan="4" style="color:var(--text-muted);text-align:center;">No matches played by this team yet.</td></tr>';
      } else {
        for (const row of all) {
          const tr = document.createElement('tr');
          tr.className = 'clickable-row';
          tr.innerHTML = `
            <td class="mono">${row.match_id}</td>
            <td>${escapeHtml(row.round)}</td>
            <td>${escapeHtml(row.opponent)}</td>
            <td>${escapeHtml(row.result)}</td>
          `;
          tr.onclick = () => navigateToMatch(row.match_id);
          tbody.appendChild(tr);
        }
      }
    } catch (err) {
      showToast(err.message, 'error');
    }
  }

  function connectWS(matchId) {
    if (activeWs) {
      activeWs.onclose = null;
      activeWs.close();
    }
    activeWs = ApiClient.connectMatchWS(
      matchId,
      (msg) => {
        if (msg.match) {
          if (msg.event === 'move_undone') {
            viewingPly = null;
          }
          const isNewMove = currentState && msg.match.ply > currentState.ply;
          applyMatchState(msg.match, isNewMove);
          if (msg.event === 'match_started') {
            showToast('Opponent joined — match started!', 'success');
          } else if (msg.event === 'move_undone') {
            showToast('Move undone', 'info');
          } else if (msg.event === 'undo_requested') {
            const wTok = getTokenForSide(msg.match, 'white');
            const bTok = getTokenForSide(msg.match, 'black');
            const mySide = wTok && !bTok ? 'white' : (bTok && !wTok ? 'black' : null);
            if (mySide && msg.by && msg.by !== mySide) {
              showToast('Opponent requested to undo the last move', 'info');
            }
          }
        }
      },
      (status) => {
        wsStatusEl.classList.remove('hidden');
        if (status === 'connected') {
          wsStatusEl.className = 'tag tag-live';
          wsStatusEl.textContent = 'Live';
        } else {
          wsStatusEl.className = 'tag tag-wait';
          wsStatusEl.textContent = 'Reconnecting';
          if (currentMatchId === matchId && !reconnectTimer) {
            reconnectTimer = setTimeout(() => {
              reconnectTimer = null;
              if (currentMatchId === matchId) connectWS(matchId);
            }, 2000);
          }
        }
      }
    );
  }

  async function openMatchSession(matchId) {
    cleanupMatchConnection();
    try {
      const state = await ApiClient.getMatch(matchId);
      const savedTeam = getSavedTeam();
      const tokens = loadMatchTokens(matchId);
      flipped = Boolean(
        (tokens.black_token && !tokens.white_token) ||
        (savedTeam && state.black.team_id === savedTeam.team_id && state.white.team_id !== savedTeam.team_id)
      );
      boardUI.setFlipped(flipped);
      applyMatchState(state, false);
    } catch (err) {
      showToast(`Could not load match: ${err.message}`, 'error');
      showTab('live');
      return;
    }

    connectWS(matchId);
    fallbackPollTimer = setInterval(async () => {
      if (currentMatchId !== matchId) return;
      try {
        const latest = await ApiClient.getMatch(matchId);
        if (!currentState || latest.ply !== currentState.ply || latest.status !== currentState.status ||
            latest.white.joined !== currentState.white.joined || latest.black.joined !== currentState.black.joined) {
          const isNewMove = currentState && latest.ply > currentState.ply;
          applyMatchState(latest, isNewMove);
        }
      } catch {
        // ignore transient error
      }
    }, 4000);
  }

  function renderCaptured(containerEl, piecesList, advantage) {
    containerEl.innerHTML = '';
    piecesList.forEach((pk) => {
      const span = document.createElement('span');
      span.className = 'captured-icon';
      span.innerHTML = PIECE_SVGS[pk];
      containerEl.appendChild(span);
    });
    if (advantage > 0) {
      const adv = document.createElement('span');
      adv.className = 'material-adv';
      adv.textContent = `+${advantage}`;
      containerEl.appendChild(adv);
    }
  }

  function openSeatModal(side, slot) {
    const team = getSavedTeam();
    if (!slot.joined && team && !slot.has_passcode) {
      // Signed-in team can join open seat in 1 click!
      ApiClient.joinMatch(currentState.match_id, {
        side,
        team_key: team.team_key,
      }).then((res) => {
        const tokUpdate = res.side === 'white' ? { white_token: res.player_token } : { black_token: res.player_token };
        saveMatchTokens(currentState.match_id, tokUpdate);
        showToast(`Joined ${res.side} as ${team.team_name}`, 'success');
        applyMatchState(res.match, false);
      }).catch((err) => showToast(err.message, 'error'));
      return;
    }

    pendingSeatJoin = { side, slot };
    const modal = document.getElementById('seat-modal');
    document.getElementById('seat-modal-title').textContent = slot.joined
      ? `Unlock ${side.toUpperCase()} Seat`
      : `Sit as ${side.toUpperCase()}`;
    document.getElementById('seat-team-notice').textContent = team
      ? `Signed in as ${team.team_name}.`
      : 'Tip: Sign in with a Team Key on the Teams tab to play under your team account.';
    document.getElementById('seat-name-group').classList.toggle('hidden', slot.joined || Boolean(team));
    document.getElementById('seat-pass-group').classList.toggle('hidden', !slot.has_passcode && Boolean(team));
    document.getElementById('seat-name-input').value = '';
    document.getElementById('seat-pass-input').value = '';
    modal.classList.remove('hidden');
  }

  function updateSeatBarControls(side, slot, btnEl, state) {
    const alreadyHolding = Boolean(getTokenForSide(state, side));
    const team = getSavedTeam();
    const canClaimSeat = !slot.team_id || team?.team_id === slot.team_id;
    const canOfferJoin = canClaimSeat && !alreadyHolding && state.status !== 'completed' && state.status !== 'aborted' && (!slot.joined || slot.has_passcode);

    if (canOfferJoin) {
      btnEl.classList.remove('hidden');
      btnEl.textContent = slot.joined ? 'Unlock' : slot.team_id ? 'Join Match' : 'Sit & Play';
      btnEl.onclick = () => openSeatModal(side, slot);
    } else {
      btnEl.classList.add('hidden');
      btnEl.onclick = null;
    }
  }

  function getHistoricalClocks(state, ply) {
    let wMs = state.clock.initial_ms;
    let bMs = state.clock.initial_ms;
    for (let i = 0; i < ply && i < state.moves.length; i++) {
      const m = state.moves[i];
      if (m.clock_after_ms !== null && m.clock_after_ms !== undefined) {
        if (m.side === 'white') wMs = m.clock_after_ms;
        else bMs = m.clock_after_ms;
      }
    }
    return { wMs, bMs };
  }

  // ---- 3D arena bridge (static/js/arena3d.js) ----
  function syncArena3D(state, fen, lastMove, inCheck, turn, isLiveView) {
    window.__arena3dArgs = [state, fen, lastMove, inCheck, turn, isLiveView];
    if (!window.Arena3D) return;
    const sel = boardUI.selectedSquare;
    const atLatest = fen === state.fen;
    window.Arena3D.update({
      matchId: state.match_id,
      ply: isLiveView ? state.ply : viewingPly,
      fen,
      lastUci: lastMove ? lastMove.uci : null,
      inCheck,
      turn,
      flipped,
      selected: boardUI.canInteract ? sel : null,
      targets: sel && boardUI.canInteract ? boardUI.getLegalTargetsFrom(sel).map((u) => u.slice(2, 4)) : [],
      defeat: state.status === 'completed' && state.is_checkmate === true && atLatest &&
        (state.winner === 'white' || state.winner === 'black') ? { winner: state.winner } : null,
    });
  }
  window.addEventListener('arena3d-ready', () => {
    if (window.__arena3dArgs) syncArena3D(...window.__arena3dArgs);
  });
  window.addEventListener('arena3d-square', (e) => {
    if (!currentState || !boardUI.displayFen) return;
    boardUI.handleSquareClick(e.detail, boardUI.parseFenBoard(boardUI.displayFen));
    if (window.__arena3dArgs) syncArena3D(...window.__arena3dArgs);
  });

  function applyMatchState(state, playSound = false) {
    currentState = state;
    const maxPly = state.moves ? state.moves.length : 0;
    if (viewingPly !== null && viewingPly > maxPly) {
      viewingPly = maxPly;
    }
    const isLiveView = viewingPly === null || viewingPly >= maxPly;
    if (playSound && isLiveView) playMoveSound(state.in_check);

    let displayFen = state.fen;
    let displayLastMove = state.last_move;
    let displayInCheck = state.in_check;
    let displayTurn = state.turn;

    if (isLiveView) {
      clockTicker.sync(state.clock);
    } else {
      clockTicker.stop();
      const { wMs, bMs } = getHistoricalClocks(state, viewingPly);
      const topIsWhite = flipped;
      document.getElementById('top-clock').textContent = formatClockMs(topIsWhite ? wMs : bMs, state.clock.untimed);
      document.getElementById('bot-clock').textContent = formatClockMs(topIsWhite ? bMs : wMs, state.clock.untimed);
      document.getElementById('top-clock').className = 'clock-box';
      document.getElementById('bot-clock').className = 'clock-box';

      if (viewingPly === 0) {
        displayFen = state.start_fen;
        displayLastMove = null;
        displayInCheck = false;
        displayTurn = state.start_fen.split(' ')[1] === 'b' ? 'black' : 'white';
      } else {
        const mv = state.moves[viewingPly - 1];
        if (mv) {
          displayFen = mv.fen_after;
          displayLastMove = mv;
          displayInCheck = mv.san.includes('+') || mv.san.includes('#');
          displayTurn = mv.side === 'white' ? 'black' : 'white';
        }
      }
    }

    const isMyTurn = isLiveView && state.status === 'active' && Boolean(getActiveTurnToken(state));
    boardUI.state = state;
    boardUI.renderFen(displayFen, displayLastMove, isMyTurn, displayInCheck, displayTurn);
    syncArena3D(state, displayFen, displayLastMove, displayInCheck, displayTurn, isLiveView);

    const roundBadge = state.metadata && state.metadata.round
      ? `<span class="tag">${escapeHtml(state.metadata.round)}</span>`
      : '';
    const tcBadge = state.clock.untimed
      ? `<span class="tag">Untimed</span>`
      : `<span class="tag">${Math.round(state.clock.initial_ms / 60000)}+${Math.round(state.clock.increment_ms / 1000)}</span>`;
    document.getElementById('broadcast-title').innerHTML =
      `<span class="mono">${state.match_id}</span>${roundBadge}${tcBadge}<span>${escapeHtml(state.white.name || 'Open')} vs ${escapeHtml(state.black.name || 'Open')}</span>`;

    const topSide = flipped ? 'white' : 'black';
    const botSide = flipped ? 'black' : 'white';
    const topSlot = state[topSide];
    const botSlot = state[botSide];

    document.getElementById('top-dot').className = `color-dot ${topSide}`;
    document.getElementById('bot-dot').className = `color-dot ${botSide}`;
    document.getElementById('top-name').textContent = topSlot.name || `Open (${topSide})`;
    document.getElementById('bot-name').textContent = botSlot.name || `Open (${botSide})`;

    updateSeatBarControls(topSide, topSlot, document.getElementById('top-seat-btn'), state);
    updateSeatBarControls(botSide, botSlot, document.getElementById('bot-seat-btn'), state);

    const topWinner = state.status === 'completed' && state.winner === topSide ? ' winner' : '';
    const botWinner = state.status === 'completed' && state.winner === botSide ? ' winner' : '';
    document.getElementById('top-bar').className = 'player-bar' + (state.status === 'active' && state.turn === topSide ? ' active-turn' : '') + topWinner;
    document.getElementById('bot-bar').className = 'player-bar' + (state.status === 'active' && state.turn === botSide ? ' active-turn' : '') + botWinner;

    const mat = boardUI.computeMaterial(displayFen);
    renderCaptured(
      document.getElementById('top-captured'),
      topSide === 'white' ? mat.capturedByWhite : mat.capturedByBlack,
      topSide === 'white' ? mat.whiteAdv : mat.blackAdv
    );
    renderCaptured(
      document.getElementById('bot-captured'),
      botSide === 'white' ? mat.capturedByWhite : mat.capturedByBlack,
      botSide === 'white' ? mat.whiteAdv : mat.blackAdv
    );

    const banner = document.getElementById('match-status-banner');
    let statusText = '';
    if (!isLiveView) {
      statusText = `History Ply ${viewingPly}/${maxPly}`;
    } else if (state.status === 'waiting') {
      const oneJoined = Boolean(state.white.joined) !== Boolean(state.black.joined);
      statusText = oneJoined ? 'Waiting for opponent...' : 'Waiting for players';
    } else if (state.status === 'active') {
      statusText = `${state.turn.toUpperCase()} to move${state.in_check ? ' (Check)' : ''}`;
      if (state.draw_offered_by) statusText += ` — Draw offered by ${state.draw_offered_by}`;
      if (state.undo_requested_by) statusText += ` — Undo requested by ${state.undo_requested_by}`;
    } else {
      const winnerLabel = state.winner_name ? ` — ${state.winner_name}` : '';
      statusText = `${state.result} (${state.termination || state.status})${winnerLabel}`;
    }
    banner.innerHTML = `<span>${escapeHtml(statusText)}</span><span class="tag">${state.status}</span>`;

    const hasPlayerToken = Boolean(getAnyPlayerToken(state));
    ['btn-undo', 'btn-resign', 'btn-draw-offer', 'btn-draw-claim'].forEach((id) => {
      document.getElementById(id).classList.toggle('hidden', !hasPlayerToken);
    });
    const wTok = getTokenForSide(state, 'white');
    const bTok = getTokenForSide(state, 'black');
    const controlsBoth = Boolean(wTok && bTok);
    const mySide = wTok && !bTok ? 'white' : (bTok && !wTok ? 'black' : null);
    const canUndoStatus = state.status === 'active' || (state.status === 'completed' && !state.tiebreak_match_id);
    const undoBtn = document.getElementById('btn-undo');
    if (!controlsBoth && mySide && state.undo_requested_by && state.undo_requested_by !== mySide) {
      undoBtn.textContent = 'Accept Undo';
      undoBtn.disabled = !(hasPlayerToken && canUndoStatus && state.ply > 0);
    } else if (!controlsBoth && mySide && state.undo_requested_by === mySide) {
      undoBtn.textContent = 'Undo Requested';
      undoBtn.disabled = true;
    } else {
      undoBtn.textContent = 'Undo';
      undoBtn.disabled = !(hasPlayerToken && canUndoStatus && state.ply > 0);
    }
    document.getElementById('btn-resign').disabled = !(state.status === 'active' && hasPlayerToken);
    document.getElementById('btn-draw-offer').disabled = !(state.status === 'active' && hasPlayerToken);
    document.getElementById('btn-draw-claim').disabled = !(state.status === 'active' && Boolean(getTokenForSide(state, state.turn)) && state.can_claim_draw);

    const activePly = isLiveView ? maxPly : viewingPly;
    document.getElementById('btn-nav-start').disabled = activePly === 0;
    document.getElementById('btn-nav-prev').disabled = activePly === 0;
    document.getElementById('btn-nav-play').disabled = maxPly === 0;
    document.getElementById('btn-nav-next').disabled = isLiveView;
    document.getElementById('btn-nav-live').disabled = isLiveView;

    const movesEl = document.getElementById('moves-list');
    movesEl.innerHTML = '';
    for (let i = 0; i < state.moves.length; i += 2) {
      const w = state.moves[i];
      const b = state.moves[i + 1];
      const row = document.createElement('div');
      row.className = 'move-row';
      row.innerHTML = `<span class="move-num">${w.move_number}.</span>`;

      const wCell = document.createElement('div');
      wCell.className = 'move-cell' + (activePly === w.ply ? ' active-ply' : '');
      wCell.innerHTML = `<span>${escapeHtml(w.san)}</span><span class="move-time">${(w.elapsed_ms / 1000).toFixed(1)}s</span>`;
      wCell.onclick = () => { stopReplay(); viewingPly = w.ply >= maxPly ? null : w.ply; applyMatchState(currentState, false); };
      row.appendChild(wCell);

      const bCell = document.createElement('div');
      if (b) {
        bCell.className = 'move-cell' + (activePly === b.ply ? ' active-ply' : '');
        bCell.innerHTML = `<span>${escapeHtml(b.san)}</span><span class="move-time">${(b.elapsed_ms / 1000).toFixed(1)}s</span>`;
        bCell.onclick = () => { stopReplay(); viewingPly = b.ply >= maxPly ? null : b.ply; applyMatchState(currentState, false); };
      }
      row.appendChild(bCell);
      movesEl.appendChild(row);
    }
    const activeCell = movesEl.querySelector('.active-ply');
    if (activeCell) activeCell.scrollIntoView({ block: 'nearest' });
    else if (isLiveView) movesEl.scrollTop = movesEl.scrollHeight;

    document.getElementById('api-snippet').textContent =
`curl "${ApiClient.baseUrl}/api/matches/${state.match_id}/wait?since_ply=${state.ply}&timeout=25"

curl -X POST "${ApiClient.baseUrl}/api/matches/${state.match_id}/moves" \\
  -H "Authorization: Bearer <TEAM_KEY_OR_PASSCODE>" \\
  -H "Content-Type: application/json" \\
  -d '{"move": "e2e4", "expected_ply": ${state.ply}}'`;

    document.getElementById('btn-pgn-download').href = `${ApiClient.baseUrl}/api/matches/${state.match_id}/pgn`;
  }

  // Team Registration & Sign In
  document.getElementById('register-team-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const name = document.getElementById('reg-team-name').value.trim();
    if (!name) return;
    try {
      const res = await ApiClient.registerTeam(name);
      setSavedTeam(res);
      document.getElementById('reg-team-name').value = '';
      const box = document.getElementById('reg-team-result');
      box.classList.remove('hidden');
      box.innerHTML = `
        <div style="font-weight:600;color:var(--text-strong);margin-bottom:6px;">Team Created: ${escapeHtml(res.team_name)}</div>
        <div style="margin-bottom:4px;">Team ID: <span class="code-chip" id="cp-tid">${escapeHtml(res.team_id)}</span></div>
        <div style="margin-bottom:8px;">Team Key: <span class="code-chip" id="cp-tkey">${escapeHtml(res.team_key)}</span></div>
        <div style="font-size:0.78rem;color:var(--text-muted);">Save your Team Key! Give it to your agent or use it to sign in.</div>
      `;
      document.getElementById('cp-tid').onclick = () => copyText(res.team_id, 'Team ID copied');
      document.getElementById('cp-tkey').onclick = () => copyText(res.team_key, 'Team Key copied');
      showToast(`Registered ${res.team_name}`, 'success');
      refreshData();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  document.getElementById('signin-team-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const key = document.getElementById('signin-team-key').value.trim();
    if (!key) return;
    try {
      const info = await ApiClient.verifyTeam(key);
      setSavedTeam({ ...info, team_key: key });
      document.getElementById('signin-team-key').value = '';
      showToast(`Signed in as ${info.team_name}`, 'success');
      refreshData();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  document.getElementById('btn-header-signin').onclick = () => showTab('teams');
  const btnHeaderAdmin = document.getElementById('btn-header-admin');
  if (btnHeaderAdmin) btnHeaderAdmin.onclick = () => showAdminView();
  document.getElementById('btn-header-signout').onclick = () => {
    setSavedTeam(null);
    showToast('Signed out', 'info');
    if (currentState) applyMatchState(currentState, false);
    else refreshData();
  };

  // Quick Lookup
  document.getElementById('quick-lookup-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const code = document.getElementById('quick-lookup-input').value.trim();
    if (!code) return;
    try {
      const res = await ApiClient.lookupCode(code);
      if (res.type === 'passcode') {
        const joined = await ApiClient.joinMatch(res.match_id, { passcode: code, side: 'auto' });
        const tokUpdate = joined.side === 'white' ? { white_token: joined.player_token } : { black_token: joined.player_token };
        saveMatchTokens(res.match_id, tokUpdate);
        showToast(`Unlocked ${joined.side} seat`, 'success');
      }
      navigateToMatch(res.match_id);
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  // Seat Modal submit
  document.getElementById('seat-modal-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!pendingSeatJoin || !currentState) return;
    const team = getSavedTeam();
    const name = document.getElementById('seat-name-input').value.trim();
    const rawPass = document.getElementById('seat-pass-input').value.trim();

    const payload = { side: pendingSeatJoin.side };
    if (rawPass.startsWith('cp_')) {
      payload.team_key = rawPass;
    } else if (rawPass) {
      payload.passcode = rawPass;
    } else if (team) {
      payload.team_key = team.team_key;
    }
    if (name) payload.player_name = name;

    try {
      const res = await ApiClient.joinMatch(currentState.match_id, payload);
      const tokUpdate = res.side === 'white' ? { white_token: res.player_token } : { black_token: res.player_token };
      saveMatchTokens(currentState.match_id, tokUpdate);
      document.getElementById('seat-modal').classList.add('hidden');
      showToast(`Joined as ${res.side}`, 'success');
      applyMatchState(res.match, false);
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
  document.getElementById('seat-modal-close').onclick = () => document.getElementById('seat-modal').classList.add('hidden');
  document.getElementById('seat-modal-cancel').onclick = () => document.getElementById('seat-modal').classList.add('hidden');

  // Navigation
  document.querySelectorAll('.nav-tab').forEach((btn) => {
    btn.addEventListener('click', () => showTab(btn.dataset.tab));
  });
  document.getElementById('nav-home').onclick = (e) => { e.preventDefault(); showTab('live'); };
  document.getElementById('btn-goto-standings').onclick = () => showTab('standings');
  document.getElementById('btn-back-live').onclick = () => {
    if (window.history.state && window.history.state.canGoBack && window.history.length > 1) {
      window.history.back();
    } else {
      showTab('live');
    }
  };
  document.getElementById('btn-refresh-live').onclick = () => refreshData();
  document.getElementById('btn-refresh-teams').onclick = () => refreshData();
  const btnHeroTeams = document.getElementById('btn-hero-teams');
  if (btnHeroTeams) btnHeroTeams.onclick = () => showTab('teams');
  const btnHeroApi = document.getElementById('btn-hero-api');
  if (btnHeroApi) btnHeroApi.onclick = () => showTab('api');

  const heroGrid = document.getElementById('hero-mini-grid');
  if (heroGrid && typeof PIECE_SVGS !== 'undefined') {
    const showcaseLayout = [
      'bR', null, 'bK', null,
      null, 'bN', 'bP', 'wQ',
      'wB', 'wN', null, null,
      null, 'wP', null, 'wK'
    ];
    heroGrid.innerHTML = '';
    showcaseLayout.forEach((pk, idx) => {
      const sq = document.createElement('div');
      const row = Math.floor(idx / 4);
      const col = idx % 4;
      const isAccent = idx === 5 || idx === 9;
      sq.className = 'hero-sq ' + (isAccent ? 'accent' : (row + col) % 2 === 0 ? 'light' : 'dark');
      if (pk && PIECE_SVGS[pk]) sq.innerHTML = PIECE_SVGS[pk];
      heroGrid.appendChild(sq);
    });
  }

  // Admin
  document.getElementById('admin-login-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const key = document.getElementById('admin-password-input').value.trim();
    try {
      await ApiClient.verifyAdmin(key);
      setAdminKey(key);
      document.getElementById('admin-password-input').value = '';
      showToast('Admin unlocked', 'success');
      checkAdminAuth();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  document.getElementById('btn-admin-logout').onclick = () => {
    setAdminKey('');
    checkAdminAuth();
  };

  // Admin sub-tabs & filters
  document.querySelectorAll('.admin-subtab').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.admin-subtab').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      const target = btn.dataset.adminTab;
      document.querySelectorAll('.admin-tab-pane').forEach((pane) => pane.classList.add('hidden'));
      const activePane = document.getElementById(`admin-tab-${target}`);
      if (activePane) activePane.classList.remove('hidden');
      refreshData();
    });
  });

  const btnRefreshAdm = document.getElementById('btn-refresh-admin-matches');
  if (btnRefreshAdm) btnRefreshAdm.onclick = () => refreshData();

  const admSearchEl = document.getElementById('admin-match-search');
  if (admSearchEl) {
    admSearchEl.addEventListener('input', () => {
      pageState.adminMatches = 1;
      refreshData();
    });
  }

  const admFilterEl = document.getElementById('admin-match-filter');
  if (admFilterEl) {
    admFilterEl.addEventListener('change', () => {
      pageState.adminMatches = 1;
      refreshData();
    });
  }

  const btnKoSelectAll = document.getElementById('btn-ko-select-all');
  if (btnKoSelectAll) {
    btnKoSelectAll.onclick = () => {
      document.querySelectorAll('#ko-teams-list input[type="checkbox"]').forEach((cb) => { cb.checked = true; });
    };
  }
  const btnKoClearAll = document.getElementById('btn-ko-clear-all');
  if (btnKoClearAll) {
    btnKoClearAll.onclick = () => {
      document.querySelectorAll('#ko-teams-list input[type="checkbox"]').forEach((cb) => { cb.checked = false; });
    };
  }

  document.getElementById('btn-clear-all').onclick = async () => {
    const ok = await showConfirm('Clear All Data', 'Delete all matches, standings, and winner logs from local storage?');
    if (!ok) return;
    try {
      await ApiClient.clearAllMatches(getAdminKey());
      showToast('Data cleared', 'success');
      refreshData();
    } catch (err) {
      showToast(err.message, 'error');
    }
  };

  document.querySelectorAll('.preset-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.preset-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      const mins = parseInt(btn.dataset.mins, 10);
      const inc = parseInt(btn.dataset.inc, 10);
      const untimed = btn.dataset.untimed === 'true';
      document.getElementById('create-untimed').checked = untimed;
      if (!untimed) {
        document.getElementById('create-mins').value = mins;
        document.getElementById('create-inc').value = inc;
      }
    });
  });

  document.getElementById('create-match-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const untimed = document.getElementById('create-untimed').checked;
    const mins = parseFloat(document.getElementById('create-mins').value) || 5;
    const inc = parseFloat(document.getElementById('create-inc').value) || 0;
    const roundTag = document.getElementById('create-round').value.trim();
    const wTeam = document.getElementById('create-white-team').value || null;
    const bTeam = document.getElementById('create-black-team').value || null;
    const payload = {
      white_team_id: wTeam,
      black_team_id: bTeam,
      white_name: wTeam ? null : (document.getElementById('create-white').value || null),
      black_name: bTeam ? null : (document.getElementById('create-black').value || null),
      white_passcode: document.getElementById('create-white-pass').value || null,
      black_passcode: document.getElementById('create-black-pass').value || null,
      is_public_join: document.getElementById('create-public-join').checked,
      initial_ms: Math.max(1000, Math.round(mins * 60_000)),
      increment_ms: Math.max(0, Math.round(inc * 1000)),
      untimed,
      clock_start_mode: document.getElementById('create-clock-mode').value,
      auto_claim_draw: document.getElementById('create-auto-draw').checked,
      metadata: roundTag ? { round: roundTag } : null,
    };

    try {
      const res = await ApiClient.createMatch(payload, getAdminKey());
      const watchUrl = buildWatchUrl(res.match.match_id);
      const out = document.getElementById('created-tokens-box');
      out.classList.remove('hidden');
      out.innerHTML = `
        <div>Match: <span class="mono">${res.match.match_id}</span></div>
        <div style="margin:4px 0;">Watch: <a href="${escapeHtml(watchUrl)}" target="_blank">${escapeHtml(watchUrl)}</a></div>
        ${res.white_passcode ? `<div>White Passcode: <span class="code-chip" id="cp-w">${escapeHtml(res.white_passcode)}</span></div>` : ''}
        ${res.black_passcode ? `<div>Black Passcode: <span class="code-chip" id="cp-b">${escapeHtml(res.black_passcode)}</span></div>` : ''}
        <div style="margin-top:8px;"><button type="button" class="btn btn-sm btn-primary" id="btn-open-created">Open Match</button></div>
      `;
      if (res.white_passcode) document.getElementById('cp-w').onclick = () => copyText(res.white_passcode, 'White passcode copied');
      if (res.black_passcode) document.getElementById('cp-b').onclick = () => copyText(res.black_passcode, 'Black passcode copied');
      document.getElementById('btn-open-created').onclick = () => navigateToMatch(res.match.match_id);
      showToast(`Created ${res.match.match_id}`, 'success');
      refreshData();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  // Match & Replay Controls
  document.getElementById('btn-flip').onclick = () => {
    flipped = !flipped;
    boardUI.setFlipped(flipped);
    if (currentState) applyMatchState(currentState, false);
  };

  const btnSound = document.getElementById('btn-sound');
  if (btnSound) {
    btnSound.onclick = () => {
      soundEnabled = !soundEnabled;
      btnSound.textContent = soundEnabled ? 'Sound: On' : 'Sound: Off';
    };
  }

  document.getElementById('btn-copy-watch').onclick = () => {
    if (currentState) copyText(buildWatchUrl(currentState.match_id), 'URL copied');
  };

  document.getElementById('btn-nav-start').onclick = () => { stopReplay(); if (currentState) { viewingPly = 0; applyMatchState(currentState, false); } };
  document.getElementById('btn-nav-prev').onclick = () => {
    stopReplay();
    if (!currentState) return;
    const maxPly = currentState.moves ? currentState.moves.length : 0;
    const cur = viewingPly === null ? maxPly : viewingPly;
    viewingPly = Math.max(0, cur - 1);
    applyMatchState(currentState, false);
  };
  document.getElementById('btn-nav-next').onclick = () => {
    stopReplay();
    if (!currentState || viewingPly === null) return;
    const maxPly = currentState.moves ? currentState.moves.length : 0;
    const next = viewingPly + 1;
    viewingPly = next >= maxPly ? null : next;
    applyMatchState(currentState, false);
  };
  document.getElementById('btn-nav-live').onclick = () => { stopReplay(); if (currentState) { viewingPly = null; applyMatchState(currentState, false); } };
  document.getElementById('btn-nav-play').onclick = () => {
    if (!currentState || !currentState.moves.length) return;
    if (replayTimer) {
      stopReplay();
      return;
    }
    const maxPly = currentState.moves.length;
    if (viewingPly === null || viewingPly >= maxPly) {
      viewingPly = 0;
      applyMatchState(currentState, false);
    }
    document.getElementById('btn-nav-play').textContent = 'Pause';
    replayTimer = setInterval(() => {
      if (!currentState) { stopReplay(); return; }
      const latestMax = currentState.moves.length;
      const next = (viewingPly === null ? latestMax : viewingPly) + 1;
      if (next >= latestMax) {
        viewingPly = null;
        applyMatchState(currentState, true);
        stopReplay();
      } else {
        viewingPly = next;
        applyMatchState(currentState, true);
      }
    }, 850);
  };

  document.addEventListener('keydown', (e) => {
    if (!currentState || viewMatch.classList.contains('hidden')) return;
    const tag = e.target && e.target.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (e.key === 'ArrowLeft') { e.preventDefault(); document.getElementById('btn-nav-prev').click(); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); document.getElementById('btn-nav-next').click(); }
    else if (e.key === 'Home') { e.preventDefault(); document.getElementById('btn-nav-start').click(); }
    else if (e.key === 'End') { e.preventDefault(); document.getElementById('btn-nav-live').click(); }
  });

  // Admin Team Add, Knockout & Scoring forms
  document.getElementById('admin-reg-team-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const name = document.getElementById('admin-reg-team-name').value.trim();
    if (!name) return;
    try {
      const res = await ApiClient.adminRegisterTeam(name, getAdminKey());
      document.getElementById('admin-reg-team-name').value = '';
      const box = document.getElementById('admin-team-key-box');
      box.classList.remove('hidden');
      box.innerHTML = `Created <strong>${escapeHtml(res.team_name)}</strong> (${escapeHtml(res.team_id)}) — Key: <span class="code-chip" id="cp-adm-tkey">${escapeHtml(res.team_key)}</span>`;
      document.getElementById('cp-adm-tkey').onclick = () => copyText(res.team_key, 'Team Key copied');
      showToast(`Added team ${res.team_name}`, 'success');
      refreshData();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  document.getElementById('ko-format').addEventListener('change', (e) => {
    const fmt = e.target.value;
    document.getElementById('ko-from-group').style.display = fmt === 'advance' ? 'flex' : 'none';
    document.getElementById('ko-teams-group').style.display = fmt === 'advance' ? 'none' : 'flex';
    document.getElementById('ko-shuffle-row').style.display = fmt === 'knockout' ? 'flex' : 'none';
    document.getElementById('ko-round-label').textContent = fmt === 'round_robin' ? 'Round Prefix' : fmt === 'advance' ? 'Next Round Name' : 'Round Name';
  });

  document.getElementById('admin-knockout-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fmt = document.getElementById('ko-format').value;
    const mins = parseFloat(document.getElementById('ko-mins').value) || 5;
    const inc = parseFloat(document.getElementById('ko-inc').value) || 0;
    const initial_ms = Math.max(1000, Math.round(mins * 60_000));
    const increment_ms = Math.max(0, Math.round(inc * 1000));
    const roundVal = document.getElementById('ko-round').value.trim() || 'Round 1';

    try {
      let res;
      if (fmt === 'advance') {
        const fromRound = document.getElementById('ko-from-round').value.trim();
        if (!fromRound) {
          showToast('Enter the completed round name to advance from', 'error');
          return;
        }
        res = await ApiClient.advanceKnockout({
          from_round: fromRound,
          to_round: roundVal,
          initial_ms,
          increment_ms,
        }, getAdminKey());
      } else {
        const checked = Array.from(document.querySelectorAll('#ko-teams-list input:checked')).map((el) => el.value);
        if (checked.length < 2) {
          showToast('Select at least 2 teams', 'error');
          return;
        }
        if (fmt === 'knockout') {
          res = await ApiClient.createKnockout({
            team_ids: checked,
            round_name: roundVal,
            initial_ms,
            increment_ms,
            shuffle: document.getElementById('ko-shuffle').checked,
          }, getAdminKey());
        } else if (fmt === 'round_robin') {
          res = await ApiClient.createRoundRobin({
            team_ids: checked,
            round_prefix: roundVal,
            initial_ms,
            increment_ms,
          }, getAdminKey());
        } else {
          res = await ApiClient.createSwiss({
            team_ids: checked,
            round_name: roundVal,
            initial_ms,
            increment_ms,
          }, getAdminKey());
        }
      }
      const byeMsg = res.bye_team_id ? ` (Bye: ${res.bye_team_id})` : '';
      showToast(`Created ${res.matches_created.length} matches${byeMsg}`, 'success');
      refreshData();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  document.getElementById('admin-scoring-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      await ApiClient.updateScoring({
        win_points: parseFloat(document.getElementById('score-win').value) || 0,
        draw_points: parseFloat(document.getElementById('score-draw').value) || 0,
        loss_points: parseFloat(document.getElementById('score-loss').value) || 0,
      }, getAdminKey());
      showToast('Pointing scheme updated', 'success');
      refreshData();
    } catch (err) {
      showToast(err.message, 'error');
    }
  });

  document.addEventListener('keydown', (e) => {
    if (!currentState || e.target.tagName === 'INPUT') return;
    if (e.key === 'ArrowLeft') document.getElementById('btn-nav-prev').click();
    if (e.key === 'ArrowRight') document.getElementById('btn-nav-next').click();
  });

  document.getElementById('btn-resign').onclick = async () => {
    if (!currentState) return;
    const token = getAnyPlayerToken(currentState);
    if (!token) return;
    const ok = await showConfirm('Resign Match', 'Are you sure you want to resign?');
    if (!ok) return;
    try {
      applyMatchState(await ApiClient.resign(currentState.match_id, token), false);
    } catch (err) {
      showToast(err.message, 'error');
    }
  };

  document.getElementById('btn-draw-offer').onclick = async () => {
    if (!currentState) return;
    const token = getAnyPlayerToken(currentState);
    if (!token) return;
    try {
      applyMatchState(await ApiClient.offerOrAcceptDraw(currentState.match_id, token), false);
      showToast('Draw action sent', 'success');
    } catch (err) {
      showToast(err.message, 'error');
    }
  };

  document.getElementById('btn-draw-claim').onclick = async () => {
    if (!currentState) return;
    const token = getTokenForSide(currentState, currentState.turn);
    if (!token) return;
    try {
      applyMatchState(await ApiClient.claimDraw(currentState.match_id, token), false);
    } catch (err) {
      showToast(err.message, 'error');
    }
  };

  document.getElementById('btn-undo').onclick = async () => {
    if (!currentState) return;
    const wTok = getTokenForSide(currentState, 'white');
    const bTok = getTokenForSide(currentState, 'black');
    const primaryTok = wTok || bTok || getAnyPlayerToken(currentState);
    if (!primaryTok) return;
    const opponentTok = wTok && bTok ? bTok : null;
    try {
      const updated = await ApiClient.undoMove(currentState.match_id, primaryTok, opponentTok);
      if (updated.ply < currentState.ply) {
        viewingPly = null;
      } else if (updated.undo_requested_by) {
        showToast('Undo request sent to opponent', 'info');
      }
      applyMatchState(updated, false);
    } catch (err) {
      showToast(err.message, 'error');
    }
  };

  document.getElementById('btn-copy-fen').onclick = () => {
    if (currentState) copyText(currentState.fen, 'FEN copied');
  };

  renderTeamHeader();

  function routeFromLocation(pushHistory = false) {
    const params = new URLSearchParams(window.location.search);
    const pathMatch = window.location.pathname.match(/^\/match\/([A-Za-z0-9_-]+)/);
    if (params.get('match')) {
      navigateToMatch(params.get('match'), pushHistory);
      return { view: 'match', matchId: params.get('match') };
    }
    if (pathMatch) {
      navigateToMatch(pathMatch[1], pushHistory);
      return { view: 'match', matchId: pathMatch[1] };
    }
    if (params.get('admin') === '1' || window.location.pathname === '/admin') {
      showAdminView(pushHistory);
      return { view: 'admin' };
    }
    const tab = params.get('tab') || 'live';
    showTab(tab, pushHistory);
    return { view: 'tab', tab };
  }

  window.addEventListener('popstate', (e) => {
    const st = e.state;
    if (st && st.view === 'match' && st.matchId) {
      navigateToMatch(st.matchId, false);
    } else if (st && st.view === 'admin') {
      showAdminView(false);
    } else if (st && st.view === 'tab') {
      showTab(st.tab || 'live', false);
    } else {
      routeFromLocation(false);
    }
  });

  // Initial route
  const initialRoute = routeFromLocation(false);
  window.history.replaceState({ ...initialRoute, canGoBack: false }, '', window.location.href);

  setInterval(() => {
    if (!currentMatchId) refreshData();
  }, 4000);
})();
