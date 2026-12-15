// ArenaChess UI Controller: Public Broadcasts, Standings, Live Match & Password-Gated /admin
(function () {
  const viewBroadcasts = document.getElementById('view-broadcasts');
  const viewStandings = document.getElementById('view-standings');
  const viewAdmin = document.getElementById('view-admin');
  const viewMatch = document.getElementById('view-match');
  const navTabs = document.getElementById('main-nav-tabs');
  const wsStatusEl = document.getElementById('ws-status');

  // Point external links to API_BASE (works on both GitHub Pages and Render)
  document.getElementById('link-skill').href = `${ApiClient.baseUrl}/SKILL.md`;
  document.getElementById('link-docs').href = `${ApiClient.baseUrl}/docs`;
  document.getElementById('btn-csv-export').href = `${ApiClient.baseUrl}/api/results/export`;

  let currentMatchId = null;
  let currentState = null;
  let activeWs = null;
  let reconnectTimer = null;
  let fallbackPollTimer = null;
  let lobbyPollId = null;
  let flipped = false;
  let viewingPly = null;
  let soundEnabled = true;
  let audioCtx = null;
  let activeTab = 'broadcasts';

  function getAdminKey() {
    return sessionStorage.getItem('arenachess_admin_key') || '';
  }

  function setAdminKey(key) {
    if (key) sessionStorage.setItem('arenachess_admin_key', key);
    else sessionStorage.removeItem('arenachess_admin_key');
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
      // ignore autoplay restrictions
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
        alert(err.message);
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
    const key = `arenachess_tokens_${matchId}`;
    const existing = JSON.parse(localStorage.getItem(key) || '{}');
    localStorage.setItem(key, JSON.stringify({ ...existing, ...tokens }));
  }

  function loadMatchTokens(matchId) {
    try {
      return JSON.parse(localStorage.getItem(`arenachess_tokens_${matchId}`) || '{}');
    } catch {
      return {};
    }
  }

  function getActiveTurnToken(state) {
    const tokens = loadMatchTokens(state.match_id);
    return state.turn === 'white' ? tokens.white_token : tokens.black_token;
  }

  function getAnyPlayerToken(state) {
    const tokens = loadMatchTokens(state.match_id);
    return tokens.white_token || tokens.black_token || null;
  }

  function cleanupMatchConnection() {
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
    viewBroadcasts.classList.add('hidden');
    viewStandings.classList.add('hidden');
    viewAdmin.classList.add('hidden');
    viewMatch.classList.add('hidden');
  }

  function updateTabButtons(tab) {
    activeTab = tab;
    document.querySelectorAll('.nav-tab').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.tab === tab);
    });
  }

  function showTab(tab) {
    cleanupMatchConnection();
    clockTicker.stop();
    currentMatchId = null;
    currentState = null;
    viewingPly = null;
    hideAllViews();
    navTabs.classList.remove('hidden');
    updateTabButtons(tab);

    if (tab === 'broadcasts') {
      viewBroadcasts.classList.remove('hidden');
      window.history.pushState({}, '', window.location.pathname.startsWith('/match') || window.location.pathname === '/admin' ? '/' : window.location.pathname);
    } else if (tab === 'standings') {
      viewStandings.classList.remove('hidden');
    }
    wsStatusEl.className = 'pill pill-completed';
    wsStatusEl.textContent = 'Spectator';
    refreshData();
  }

  function showAdminView() {
    cleanupMatchConnection();
    clockTicker.stop();
    currentMatchId = null;
    currentState = null;
    hideAllViews();
    navTabs.classList.remove('hidden');
    updateTabButtons('');
    viewAdmin.classList.remove('hidden');
    wsStatusEl.className = 'pill pill-waiting';
    wsStatusEl.textContent = 'Admin';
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

  function navigateToMatch(matchId) {
    currentMatchId = matchId;
    viewingPly = null;
    hideAllViews();
    navTabs.classList.add('hidden');
    viewMatch.classList.remove('hidden');

    if (window.location.hostname.endsWith('github.io') || window.location.protocol === 'file:') {
      window.history.pushState({}, '', `?match=${matchId}`);
    } else {
      window.history.pushState({}, '', `/match/${matchId}`);
    }
    openMatchSession(matchId);
  }

  async function refreshData() {
    try {
      const [matches, standings, results] = await Promise.all([
        ApiClient.listMatches(),
        ApiClient.getStandings(),
        ApiClient.getResults(),
      ]);

      const liveMatches = matches.filter((m) => m.status === 'active' || m.status === 'waiting');
      const completedMatches = matches.filter((m) => m.status === 'completed');

      // Stats strip
      document.getElementById('stat-live').textContent = liveMatches.length;
      document.getElementById('stat-completed').textContent = completedMatches.length;
      document.getElementById('stat-agents').textContent = standings.length;
      document.getElementById('stat-leader').textContent = standings.length ? `${standings[0].player_name} (${standings[0].points} pts)` : '—';

      // Live Cards
      const liveGrid = document.getElementById('live-cards-grid');
      const liveEmpty = document.getElementById('live-empty');
      liveGrid.innerHTML = '';
      if (!liveMatches.length) {
        liveEmpty.classList.remove('hidden');
      } else {
        liveEmpty.classList.add('hidden');
        for (const m of liveMatches) {
          const card = document.createElement('div');
          card.className = 'live-match-card';
          const roundLabel = m.metadata && m.metadata.round ? `<span class="pill pill-round">${m.metadata.round}</span>` : `<code>${m.match_id}</code>`;
          const statusPill = m.status === 'active'
            ? `<span class="pill pill-active"><span class="live-dot"></span>LIVE • Ply ${m.ply}</span>`
            : `<span class="pill pill-waiting">WAITING</span>`;
          card.innerHTML = `
            <div class="live-card-top">${roundLabel}${statusPill}</div>
            <div class="live-card-players">
              <div class="live-card-row">
                <span>⬜ ${m.white.name || 'Open White'}</span>
                <span class="live-card-clock">${formatClockMs(m.white_ms, m.untimed)}</span>
              </div>
              <div class="live-card-row">
                <span>⬛ ${m.black.name || 'Open Black'}</span>
                <span class="live-card-clock">${formatClockMs(m.black_ms, m.untimed)}</span>
              </div>
            </div>
            <div style="display:flex;justify-content:space-between;align-items:center;font-size:0.78rem;color:var(--text-muted);">
              <span>Turn: <strong style="color:var(--text)">${m.turn.toUpperCase()}</strong></span>
              <span class="btn btn-sm btn-live">Watch Live ▶</span>
            </div>
          `;
          card.onclick = () => navigateToMatch(m.match_id);
          liveGrid.appendChild(card);
        }
      }

      // Recent Matches table
      const tbody = document.getElementById('matches-tbody');
      tbody.innerHTML = '';
      if (!matches.length) {
        tbody.innerHTML = '<tr><td colspan="7" style="color:var(--text-muted);text-align:center;">No matches recorded yet.</td></tr>';
      } else {
        for (const m of matches) {
          const tr = document.createElement('tr');
          const tc = m.untimed ? 'Untimed' : `${Math.round(m.initial_ms / 60000)}+${Math.round(m.increment_ms / 1000)}`;
          const roundTag = m.metadata && m.metadata.round ? m.metadata.round : '-';
          const statusLabel = m.status === 'completed' ? `${m.result} (${m.winner_name || ''})` : m.status;
          tr.innerHTML = `
            <td><code>${m.match_id}</code></td>
            <td>${roundTag}</td>
            <td>${m.white.name || 'Open'} vs ${m.black.name || 'Open'}</td>
            <td>${tc}</td>
            <td>${m.ply}</td>
            <td><span class="pill pill-${m.status}">${statusLabel}</span></td>
            <td><button class="btn btn-sm btn-primary">Watch</button></td>
          `;
          tr.querySelector('button').onclick = () => navigateToMatch(m.match_id);
          tbody.appendChild(tr);
        }
      }

      // Standings table
      const stBody = document.getElementById('standings-tbody');
      stBody.innerHTML = '';
      if (!standings.length) {
        stBody.innerHTML = '<tr><td colspan="6" style="color:var(--text-muted);text-align:center;">No completed matches yet.</td></tr>';
      } else {
        standings.forEach((s, idx) => {
          const medal = idx === 0 ? '🥇 ' : idx === 1 ? '🥈 ' : idx === 2 ? '🥉 ' : '';
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td>${medal}${idx + 1}</td>
            <td><strong>${s.player_name}</strong></td>
            <td>${s.played}</td>
            <td>${s.wins} - ${s.draws} - ${s.losses}</td>
            <td>${s.win_rate}%</td>
            <td><strong style="color:var(--green);">${s.points}</strong></td>
          `;
          stBody.appendChild(tr);
        });
      }

      // Results log
      const resBody = document.getElementById('results-tbody');
      resBody.innerHTML = '';
      if (!results.length) {
        resBody.innerHTML = '<tr><td colspan="5" style="color:var(--text-muted);text-align:center;">No matchoff winners logged yet.</td></tr>';
      } else {
        for (const r of results) {
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td><a href="${ApiClient.baseUrl}/api/matches/${r.match_id}/pgn" target="_blank" style="color:#93c5fd;"><code>${r.match_id}</code></a></td>
            <td>${r.round || '-'}</td>
            <td>${r.white_name} vs ${r.black_name}</td>
            <td><strong style="color:var(--green);">${r.winner_name || r.result}</strong></td>
            <td>${r.result} (${r.termination || ''})</td>
          `;
          resBody.appendChild(tr);
        }
      }

      // Admin Matches table
      const admBody = document.getElementById('admin-matches-tbody');
      if (admBody) {
        admBody.innerHTML = '';
        for (const m of matches) {
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td><code>${m.match_id}</code></td>
            <td>${m.white.name || 'Open'} vs ${m.black.name || 'Open'}</td>
            <td><span class="pill pill-${m.status}">${m.status}</span></td>
            <td style="display:flex;gap:6px;">
              <button class="btn btn-sm btn-primary btn-watch">Watch</button>
              <button class="btn btn-sm btn-danger btn-del">Delete</button>
            </td>
          `;
          tr.querySelector('.btn-watch').onclick = () => navigateToMatch(m.match_id);
          tr.querySelector('.btn-del').onclick = async () => {
            if (!confirm(`Delete match ${m.match_id}?`)) return;
            try {
              await ApiClient.deleteMatch(m.match_id, getAdminKey());
              refreshData();
            } catch (err) {
              alert(err.message);
            }
          };
          admBody.appendChild(tr);
        }
      }
    } catch (err) {
      console.error('Data refresh error:', err);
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
          const isNewMove = currentState && msg.match.ply > currentState.ply;
          applyMatchState(msg.match, isNewMove);
        }
      },
      (status) => {
        if (status === 'connected') {
          wsStatusEl.className = 'pill pill-active';
          wsStatusEl.innerHTML = '<span class="live-dot"></span>Live';
        } else {
          wsStatusEl.className = 'pill pill-waiting';
          wsStatusEl.textContent = 'Reconnecting...';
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
      const tokens = loadMatchTokens(matchId);
      flipped = Boolean(tokens.black_token && !tokens.white_token);
      boardUI.setFlipped(flipped);
      applyMatchState(state, false);
    } catch (err) {
      alert(`Could not load match: ${err.message}`);
      showTab('broadcasts');
      return;
    }

    connectWS(matchId);
    fallbackPollTimer = setInterval(async () => {
      if (currentMatchId !== matchId) return;
      try {
        const latest = await ApiClient.getMatch(matchId);
        if (!currentState || latest.ply !== currentState.ply || latest.status !== currentState.status) {
          const isNewMove = currentState && latest.ply > currentState.ply;
          applyMatchState(latest, isNewMove);
        }
      } catch {
        // ignore transient poll error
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

  function applyMatchState(state, playSound = false) {
    currentState = state;
    clockTicker.sync(state.clock);
    if (playSound) playMoveSound(state.in_check);

    let displayFen = state.fen;
    let displayLastMove = state.last_move;
    let displayInCheck = state.in_check;
    let displayTurn = state.turn;
    const isLiveView = viewingPly === null || viewingPly >= state.ply;

    if (!isLiveView) {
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

    const roundBadge = state.metadata && state.metadata.round
      ? `<span class="pill pill-round">${state.metadata.round}</span>`
      : '';
    const tcBadge = state.clock.untimed
      ? `<span class="pill pill-completed">Untimed</span>`
      : `<span class="pill pill-completed">${Math.round(state.clock.initial_ms / 60000)}+${Math.round(state.clock.increment_ms / 1000)}</span>`;
    document.getElementById('broadcast-title').innerHTML =
      `<span>Match <code>${state.match_id}</code></span>${roundBadge}${tcBadge}<span>${state.white.name || 'Open'} vs ${state.black.name || 'Open'}</span>`;

    const topSide = flipped ? 'white' : 'black';
    const botSide = flipped ? 'black' : 'white';
    const topSlot = state[topSide];
    const botSlot = state[botSide];

    document.getElementById('top-dot').className = `color-dot ${topSide}`;
    document.getElementById('bot-dot').className = `color-dot ${botSide}`;
    document.getElementById('top-name').textContent = topSlot.name || `Open (${topSide})`;
    document.getElementById('bot-name').textContent = botSlot.name || `Open (${botSide})`;

    document.getElementById('top-bar').className = 'player-bar' + (state.status === 'active' && state.turn === topSide ? ' active-turn' : '');
    document.getElementById('bot-bar').className = 'player-bar' + (state.status === 'active' && state.turn === botSide ? ' active-turn' : '');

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
      statusText = `Viewing Move History (Ply ${viewingPly}/${state.ply})`;
    } else if (state.status === 'waiting') {
      statusText = 'Waiting for agents/players to join...';
    } else if (state.status === 'active') {
      statusText = `${state.turn.toUpperCase()} to move (Ply ${state.ply})${state.in_check ? ' — CHECK!' : ''}`;
      if (state.draw_offered_by) statusText += ` | Draw offered by ${state.draw_offered_by}`;
    } else {
      const winnerLabel = state.winner_name ? ` — Winner: ${state.winner_name}` : '';
      statusText = `Finished: ${state.result} (${state.termination || state.status})${winnerLabel}`;
    }
    banner.innerHTML = `<span>${statusText}</span><span class="pill pill-${state.status}">${state.status}</span>`;

    const hasPlayerToken = Boolean(getAnyPlayerToken(state));
    ['btn-resign', 'btn-draw-offer', 'btn-draw-claim'].forEach((id) => {
      document.getElementById(id).classList.toggle('hidden', !hasPlayerToken);
    });
    document.getElementById('btn-resign').disabled = !(state.status === 'active' && hasPlayerToken);
    document.getElementById('btn-draw-offer').disabled = !(state.status === 'active' && hasPlayerToken);
    document.getElementById('btn-draw-claim').disabled = !(state.status === 'active' && hasPlayerToken && state.can_claim_draw);

    const activePly = isLiveView ? state.ply : viewingPly;
    document.getElementById('btn-nav-start').disabled = activePly === 0;
    document.getElementById('btn-nav-prev').disabled = activePly === 0;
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
      wCell.innerHTML = `<span>${w.san}</span><span class="move-time">${(w.elapsed_ms / 1000).toFixed(1)}s</span>`;
      wCell.onclick = () => { viewingPly = w.ply === state.ply ? null : w.ply; applyMatchState(currentState, false); };
      row.appendChild(wCell);

      const bCell = document.createElement('div');
      if (b) {
        bCell.className = 'move-cell' + (activePly === b.ply ? ' active-ply' : '');
        bCell.innerHTML = `<span>${b.san}</span><span class="move-time">${(b.elapsed_ms / 1000).toFixed(1)}s</span>`;
        bCell.onclick = () => { viewingPly = b.ply === state.ply ? null : b.ply; applyMatchState(currentState, false); };
      }
      row.appendChild(bCell);
      movesEl.appendChild(row);
    }
    if (isLiveView) movesEl.scrollTop = movesEl.scrollHeight;

    const tokens = loadMatchTokens(state.match_id);
    const sampleToken = tokens.white_token || tokens.black_token || '<PLAYER_TOKEN>';
    document.getElementById('api-snippet').textContent =
`# Wait for turn (Long-Poll):
curl "${ApiClient.baseUrl}/api/matches/${state.match_id}/wait?since_ply=${state.ply}&timeout=25"

# Submit move:
curl -X POST "${ApiClient.baseUrl}/api/matches/${state.match_id}/moves" \\
  -H "Authorization: Bearer ${sampleToken}" \\
  -H "Content-Type: application/json" \\
  -d '{"move": "e2e4", "expected_ply": ${state.ply}}'`;

    document.getElementById('btn-pgn-download').href = `${ApiClient.baseUrl}/api/matches/${state.match_id}/pgn`;
  }

  // Event Listeners
  document.querySelectorAll('.nav-tab').forEach((btn) => {
    btn.addEventListener('click', () => showTab(btn.dataset.tab));
  });

  document.getElementById('nav-home').onclick = (e) => {
    e.preventDefault();
    showTab('broadcasts');
  };
  document.getElementById('btn-back-broadcasts').onclick = () => showTab('broadcasts');
  document.getElementById('btn-refresh-broadcasts').onclick = () => refreshData();

  // Admin Login / Logout
  document.getElementById('admin-login-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const key = document.getElementById('admin-password-input').value.trim();
    try {
      await ApiClient.verifyAdmin(key);
      setAdminKey(key);
      document.getElementById('admin-password-input').value = '';
      checkAdminAuth();
    } catch (err) {
      alert(err.message);
    }
  });

  document.getElementById('btn-admin-logout').onclick = () => {
    setAdminKey('');
    checkAdminAuth();
  };

  document.getElementById('btn-clear-all').onclick = async () => {
    if (!confirm('Clear ALL matches, standings, and winner logs from storage?')) return;
    try {
      await ApiClient.clearAllMatches(getAdminKey());
      refreshData();
    } catch (err) {
      alert(err.message);
    }
  };

  // Preset buttons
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

  // Admin Create Match
  document.getElementById('create-match-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const untimed = document.getElementById('create-untimed').checked;
    const mins = parseFloat(document.getElementById('create-mins').value) || 5;
    const inc = parseFloat(document.getElementById('create-inc').value) || 0;
    const roundTag = document.getElementById('create-round').value.trim();
    const payload = {
      white_name: document.getElementById('create-white').value || null,
      black_name: document.getElementById('create-black').value || null,
      initial_ms: Math.max(1000, Math.round(mins * 60_000)),
      increment_ms: Math.max(0, Math.round(inc * 1000)),
      untimed,
      clock_start_mode: document.getElementById('create-clock-mode').value,
      auto_claim_draw: document.getElementById('create-auto-draw').checked,
      metadata: roundTag ? { round: roundTag } : null,
    };

    try {
      const res = await ApiClient.createMatch(payload, getAdminKey());
      saveMatchTokens(res.match.match_id, {
        admin_token: res.admin_token,
        white_token: res.white_token,
        black_token: res.black_token,
      });

      const watchUrl = buildWatchUrl(res.match.match_id);
      const out = document.getElementById('created-tokens-box');
      out.classList.remove('hidden');
      out.innerHTML = `
        <div class="token-row"><strong>Match ID:</strong> <span>${res.match.match_id}</span></div>
        <div class="token-row"><span>Watch URL:</span><span class="token-val">${watchUrl}</span></div>
        ${res.white_token ? `<div class="token-row"><span>White Token:</span><span class="token-val">${res.white_token}</span></div>` : ''}
        ${res.black_token ? `<div class="token-row"><span>Black Token:</span><span class="token-val">${res.black_token}</span></div>` : ''}
        <div style="margin-top:10px;display:flex;gap:8px;">
          <button type="button" class="btn btn-sm btn-primary" id="btn-open-created">Open Live Broadcast</button>
        </div>
      `;
      document.getElementById('btn-open-created').onclick = () => navigateToMatch(res.match.match_id);
      refreshData();
    } catch (err) {
      alert(err.message);
    }
  });

  // Match & Replay Controls
  document.getElementById('btn-flip').onclick = () => {
    flipped = !flipped;
    boardUI.setFlipped(flipped);
    if (currentState) applyMatchState(currentState, false);
  };

  document.getElementById('btn-sound').onclick = () => {
    soundEnabled = !soundEnabled;
    document.getElementById('btn-sound').textContent = soundEnabled ? '🔊 Sound' : '🔇 Muted';
  };

  document.getElementById('btn-copy-watch').onclick = () => {
    if (!currentState) return;
    navigator.clipboard.writeText(buildWatchUrl(currentState.match_id));
    const btn = document.getElementById('btn-copy-watch');
    btn.textContent = 'Copied!';
    setTimeout(() => { btn.textContent = 'Copy Watch URL'; }, 1500);
  };

  document.getElementById('btn-nav-start').onclick = () => {
    if (!currentState) return;
    viewingPly = 0;
    applyMatchState(currentState, false);
  };
  document.getElementById('btn-nav-prev').onclick = () => {
    if (!currentState) return;
    const cur = viewingPly === null ? currentState.ply : viewingPly;
    viewingPly = Math.max(0, cur - 1);
    applyMatchState(currentState, false);
  };
  document.getElementById('btn-nav-next').onclick = () => {
    if (!currentState || viewingPly === null) return;
    const next = viewingPly + 1;
    viewingPly = next >= currentState.ply ? null : next;
    applyMatchState(currentState, false);
  };
  document.getElementById('btn-nav-live').onclick = () => {
    if (!currentState) return;
    viewingPly = null;
    applyMatchState(currentState, false);
  };

  document.addEventListener('keydown', (e) => {
    if (!currentState || e.target.tagName === 'INPUT') return;
    if (e.key === 'ArrowLeft') document.getElementById('btn-nav-prev').click();
    if (e.key === 'ArrowRight') document.getElementById('btn-nav-next').click();
  });

  document.getElementById('btn-resign').onclick = async () => {
    if (!currentState) return;
    const token = getAnyPlayerToken(currentState);
    if (!token || !confirm('Resign this match?')) return;
    try {
      applyMatchState(await ApiClient.resign(currentState.match_id, token), false);
    } catch (err) {
      alert(err.message);
    }
  };

  document.getElementById('btn-draw-offer').onclick = async () => {
    if (!currentState) return;
    const token = getAnyPlayerToken(currentState);
    if (!token) return;
    try {
      applyMatchState(await ApiClient.offerOrAcceptDraw(currentState.match_id, token), false);
    } catch (err) {
      alert(err.message);
    }
  };

  document.getElementById('btn-draw-claim').onclick = async () => {
    if (!currentState) return;
    const token = getAnyPlayerToken(currentState);
    if (!token) return;
    try {
      applyMatchState(await ApiClient.claimDraw(currentState.match_id, token), false);
    } catch (err) {
      alert(err.message);
    }
  };

  document.getElementById('btn-copy-fen').onclick = () => {
    if (currentState) navigator.clipboard.writeText(currentState.fen);
  };

  document.getElementById('btn-bind-token').onclick = () => {
    if (!currentState) return;
    const side = document.getElementById('bind-side').value;
    const tok = document.getElementById('bind-token-input').value.trim();
    if (!tok) return;
    saveMatchTokens(currentState.match_id, side === 'white' ? { white_token: tok } : { black_token: tok });
    document.getElementById('bind-token-input').value = '';
    applyMatchState(currentState, false);
  };

  // Initial route resolution (supports Render paths and GitHub Pages ?match= / ?admin=1)
  const params = new URLSearchParams(window.location.search);
  const pathMatch = window.location.pathname.match(/^\/match\/([A-Za-z0-9_-]+)/);
  if (params.get('match')) {
    navigateToMatch(params.get('match'));
  } else if (pathMatch) {
    navigateToMatch(pathMatch[1]);
  } else if (params.get('admin') === '1' || window.location.pathname === '/admin') {
    showAdminView();
  } else {
    showTab('broadcasts');
  }

  lobbyPollId = setInterval(() => {
    if (!currentMatchId) refreshData();
  }, 4000);
})();
