// Main application controller: Lobby + Live Match Session
(function () {
  const lobbyView = document.getElementById('lobby-view');
  const matchView = document.getElementById('match-view');
  const wsStatusEl = document.getElementById('ws-status');

  let currentMatchId = null;
  let currentState = null;
  let activeWs = null;
  let lobbyPollId = null;
  let flipped = false;

  const boardUI = new ChessBoardUI(
    document.getElementById('chessboard'),
    document.getElementById('promo-modal'),
    async (uciMove) => {
      if (!currentMatchId || !currentState) return;
      const token = getActiveTurnToken(currentState);
      if (!token) return;
      try {
        const updated = await ApiClient.submitMove(currentMatchId, token, uciMove, currentState.ply);
        applyMatchState(updated);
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

  function navigateToLobby() {
    if (activeWs) {
      activeWs.close();
      activeWs = null;
    }
    clockTicker.stop();
    currentMatchId = null;
    currentState = null;
    window.history.pushState({}, '', '/');
    matchView.classList.add('hidden');
    lobbyView.classList.remove('hidden');
    wsStatusEl.textContent = 'Lobby';
    refreshLobby();
  }

  function navigateToMatch(matchId) {
    currentMatchId = matchId;
    window.history.pushState({}, '', `/match/${matchId}`);
    lobbyView.classList.add('hidden');
    matchView.classList.remove('hidden');
    openMatchSession(matchId);
  }

  async function refreshLobby() {
    try {
      const matches = await ApiClient.listMatches();
      const tbody = document.getElementById('matches-tbody');
      tbody.innerHTML = '';
      if (!matches.length) {
        tbody.innerHTML = '<tr><td colspan="6" style="color:var(--text-muted);text-align:center;">No matches yet. Create one above!</td></tr>';
        return;
      }
      for (const m of matches) {
        const tr = document.createElement('tr');
        const tc = m.untimed ? 'Untimed' : `${Math.round(m.initial_ms / 60000)}+${Math.round(m.increment_ms / 1000)}`;
        const wName = m.white.name || '<em>Open White</em>';
        const bName = m.black.name || '<em>Open Black</em>';
        const statusLabel = m.status === 'completed' ? `${m.result} (${m.termination || ''})` : m.status;
        tr.innerHTML = `
          <td><code>${m.match_id}</code></td>
          <td>${wName} vs ${bName}</td>
          <td>${tc}</td>
          <td>${m.ply}</td>
          <td><span class="pill pill-${m.status}">${statusLabel}</span></td>
          <td><button class="btn btn-sm btn-primary">Open</button></td>
        `;
        tr.querySelector('button').onclick = () => navigateToMatch(m.match_id);
        tbody.appendChild(tr);
      }
    } catch (err) {
      console.error('Lobby refresh error:', err);
    }
  }

  async function openMatchSession(matchId) {
    if (activeWs) activeWs.close();
    try {
      const state = await ApiClient.getMatch(matchId);
      const tokens = loadMatchTokens(matchId);
      if (tokens.black_token && !tokens.white_token) {
        flipped = true;
      } else {
        flipped = false;
      }
      boardUI.setFlipped(flipped);
      applyMatchState(state);
    } catch (err) {
      alert(`Could not load match: ${err.message}`);
      navigateToLobby();
      return;
    }

    activeWs = ApiClient.connectMatchWS(
      matchId,
      (msg) => {
        if (msg.match) applyMatchState(msg.match);
      },
      (status) => {
        wsStatusEl.textContent = status === 'connected' ? 'Live WS' : status;
      }
    );
  }

  function applyMatchState(state) {
    currentState = state;
    clockTicker.sync(state.clock);

    const tokens = loadMatchTokens(state.match_id);
    const isMyTurn = state.status === 'active' && Boolean(getActiveTurnToken(state));
    boardUI.render(state, isMyTurn);

    // Player bars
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

    // Status banner
    const banner = document.getElementById('match-status-banner');
    let statusText = '';
    if (state.status === 'waiting') {
      statusText = 'Waiting for players to join...';
    } else if (state.status === 'active') {
      statusText = `${state.turn.toUpperCase()} to move (Ply ${state.ply})${state.in_check ? ' — CHECK!' : ''}`;
      if (state.draw_offered_by) {
        statusText += ` | Draw offered by ${state.draw_offered_by}`;
      }
    } else {
      statusText = `Finished: ${state.result} (${state.termination || state.status})`;
    }
    banner.innerHTML = `<span>${statusText}</span><span class="pill pill-${state.status}">${state.status}</span>`;

    // Action buttons
    const hasPlayerToken = Boolean(getAnyPlayerToken(state));
    document.getElementById('btn-resign').disabled = !(state.status === 'active' && hasPlayerToken);
    document.getElementById('btn-draw-offer').disabled = !(state.status === 'active' && hasPlayerToken);
    document.getElementById('btn-draw-claim').disabled = !(state.status === 'active' && hasPlayerToken && state.can_claim_draw);

    // Moves list
    const movesEl = document.getElementById('moves-list');
    movesEl.innerHTML = '';
    for (let i = 0; i < state.moves.length; i += 2) {
      const w = state.moves[i];
      const b = state.moves[i + 1];
      const row = document.createElement('div');
      row.className = 'move-row';
      row.innerHTML = `
        <span class="move-num">${w.move_number}.</span>
        <span>${w.san} <small style="color:var(--text-muted)">(${(w.elapsed_ms / 1000).toFixed(1)}s)</small></span>
        <span>${b ? `${b.san} <small style="color:var(--text-muted)">(${(b.elapsed_ms / 1000).toFixed(1)}s)</small>` : ''}</span>
      `;
      movesEl.appendChild(row);
    }
    movesEl.scrollTop = movesEl.scrollHeight;

    // API Quickstart Snippet
    const origin = window.location.origin;
    const sampleToken = tokens.white_token || tokens.black_token || '<PLAYER_TOKEN>';
    document.getElementById('api-snippet').textContent =
`# 1. Poll / Wait for your turn:
curl "${origin}/api/matches/${state.match_id}/wait?since_ply=${state.ply}&timeout=25"

# 2. Submit a move (UCI or SAN):
curl -X POST "${origin}/api/matches/${state.match_id}/moves" \\
  -H "Authorization: Bearer ${sampleToken}" \\
  -H "Content-Type: application/json" \\
  -d '{"move": "e2e4", "expected_ply": ${state.ply}}'

# 3. WebSocket stream:
# ${origin.replace('http', 'ws')}/ws/matches/${state.match_id}`;

    document.getElementById('btn-pgn-download').href = `/api/matches/${state.match_id}/pgn`;
  }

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

  // Create Match form
  document.getElementById('create-match-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const untimed = document.getElementById('create-untimed').checked;
    const mins = parseFloat(document.getElementById('create-mins').value) || 5;
    const inc = parseFloat(document.getElementById('create-inc').value) || 0;
    const payload = {
      white_name: document.getElementById('create-white').value || null,
      black_name: document.getElementById('create-black').value || null,
      initial_ms: Math.max(1000, Math.round(mins * 60_000)),
      increment_ms: Math.max(0, Math.round(inc * 1000)),
      untimed,
      clock_start_mode: document.getElementById('create-clock-mode').value,
      auto_claim_draw: document.getElementById('create-auto-draw').checked,
    };

    try {
      const res = await ApiClient.createMatch(payload);
      saveMatchTokens(res.match.match_id, {
        admin_token: res.admin_token,
        white_token: res.white_token,
        black_token: res.black_token,
      });

      const out = document.getElementById('created-tokens-box');
      out.classList.remove('hidden');
      out.innerHTML = `
        <div class="token-row"><strong>Match ID:</strong> <span>${res.match.match_id}</span></div>
        ${res.white_token ? `<div class="token-row"><span>White Token:</span><span class="token-val">${res.white_token}</span></div>` : ''}
        ${res.black_token ? `<div class="token-row"><span>Black Token:</span><span class="token-val">${res.black_token}</span></div>` : ''}
        <div class="token-row"><span>Admin Token:</span><span class="token-val">${res.admin_token}</span></div>
        <div style="margin-top:10px;">
          <button type="button" class="btn btn-sm btn-primary" id="btn-open-created">Open Live Session</button>
        </div>
      `;
      document.getElementById('btn-open-created').onclick = () => navigateToMatch(res.match.match_id);
      refreshLobby();
    } catch (err) {
      alert(err.message);
    }
  });

  // Join Match form
  document.getElementById('join-match-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const matchId = document.getElementById('join-match-id').value.trim();
    const playerName = document.getElementById('join-player-name').value.trim();
    const side = document.getElementById('join-side').value;
    if (!matchId || !playerName) return;

    try {
      const res = await ApiClient.joinMatch(matchId, { player_name: playerName, side });
      const tokUpdate = res.side === 'white' ? { white_token: res.player_token } : { black_token: res.player_token };
      saveMatchTokens(matchId, tokUpdate);
      navigateToMatch(matchId);
    } catch (err) {
      alert(err.message);
    }
  });

  // Match Controls
  document.getElementById('btn-flip').onclick = () => {
    flipped = !flipped;
    boardUI.setFlipped(flipped);
    if (currentState) applyMatchState(currentState);
  };

  document.getElementById('btn-resign').onclick = async () => {
    if (!currentState) return;
    const token = getAnyPlayerToken(currentState);
    if (!token || !confirm('Resign this match?')) return;
    try {
      applyMatchState(await ApiClient.resign(currentState.match_id, token));
    } catch (err) {
      alert(err.message);
    }
  };

  document.getElementById('btn-draw-offer').onclick = async () => {
    if (!currentState) return;
    const token = getAnyPlayerToken(currentState);
    if (!token) return;
    try {
      applyMatchState(await ApiClient.offerOrAcceptDraw(currentState.match_id, token));
    } catch (err) {
      alert(err.message);
    }
  };

  document.getElementById('btn-draw-claim').onclick = async () => {
    if (!currentState) return;
    const token = getAnyPlayerToken(currentState);
    if (!token) return;
    try {
      applyMatchState(await ApiClient.claimDraw(currentState.match_id, token));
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
    applyMatchState(currentState);
  };

  document.getElementById('nav-home').onclick = (e) => {
    e.preventDefault();
    navigateToLobby();
  };
  document.getElementById('btn-lobby').onclick = () => navigateToLobby();
  document.getElementById('btn-refresh-lobby').onclick = () => refreshLobby();

  // Initial route check
  const pathMatch = window.location.pathname.match(/^\/match\/([A-Za-z0-9_-]+)/);
  if (pathMatch) {
    navigateToMatch(pathMatch[1]);
  } else {
    refreshLobby();
    lobbyPollId = setInterval(() => {
      if (!currentMatchId) refreshLobby();
    }, 5000);
  }
})();
