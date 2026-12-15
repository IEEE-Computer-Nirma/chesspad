// Main application controller: Live Broadcast Lobby + Spectator/Player Session
(function () {
  const lobbyView = document.getElementById('lobby-view');
  const matchView = document.getElementById('match-view');
  const wsStatusEl = document.getElementById('ws-status');

  let currentMatchId = null;
  let currentState = null;
  let activeWs = null;
  let reconnectTimer = null;
  let fallbackPollTimer = null;
  let lobbyPollId = null;
  let flipped = false;
  let viewingPly = null; // null = live, number = historical ply
  let soundEnabled = true;
  let audioCtx = null;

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
      // ignore audio autoplay restrictions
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

  function navigateToLobby() {
    cleanupMatchConnection();
    clockTicker.stop();
    currentMatchId = null;
    currentState = null;
    viewingPly = null;
    window.history.pushState({}, '', '/');
    matchView.classList.add('hidden');
    lobbyView.classList.remove('hidden');
    wsStatusEl.className = 'pill pill-completed';
    wsStatusEl.textContent = 'Lobby';
    refreshLobby();
  }

  function navigateToMatch(matchId) {
    currentMatchId = matchId;
    viewingPly = null;
    window.history.pushState({}, '', `/match/${matchId}`);
    lobbyView.classList.add('hidden');
    matchView.classList.remove('hidden');
    openMatchSession(matchId);
  }

  async function refreshLobby() {
    try {
      const [matches, standings, results] = await Promise.all([
        ApiClient.listMatches(),
        ApiClient.getStandings(),
        ApiClient.getResults(),
      ]);

      // Live Broadcast Hero Cards
      const liveMatches = matches.filter((m) => m.status === 'active' || m.status === 'waiting');
      const liveHero = document.getElementById('live-hero');
      const liveGrid = document.getElementById('live-cards-grid');
      liveGrid.innerHTML = '';
      if (!liveMatches.length) {
        liveHero.classList.add('hidden');
      } else {
        liveHero.classList.remove('hidden');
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

      // All Matches Table
      const tbody = document.getElementById('matches-tbody');
      tbody.innerHTML = '';
      if (!matches.length) {
        tbody.innerHTML = '<tr><td colspan="6" style="color:var(--text-muted);text-align:center;">No matches yet. Create one above!</td></tr>';
      } else {
        for (const m of matches) {
          const tr = document.createElement('tr');
          const tc = m.untimed ? 'Untimed' : `${Math.round(m.initial_ms / 60000)}+${Math.round(m.increment_ms / 1000)}`;
          const wName = m.white.name || '<em>Open White</em>';
          const bName = m.black.name || '<em>Open Black</em>';
          const statusLabel = m.status === 'completed' ? `${m.result} (${m.winner_name || ''})` : m.status;
          tr.innerHTML = `
            <td><code>${m.match_id}</code></td>
            <td>${wName} vs ${bName}</td>
            <td>${tc}</td>
            <td>${m.ply}</td>
            <td><span class="pill pill-${m.status}">${statusLabel}</span></td>
            <td><button class="btn btn-sm btn-primary">Watch</button></td>
          `;
          tr.querySelector('button').onclick = () => navigateToMatch(m.match_id);
          tbody.appendChild(tr);
        }
      }

      // Standings
      const stBody = document.getElementById('standings-tbody');
      stBody.innerHTML = '';
      if (!standings.length) {
        stBody.innerHTML = '<tr><td colspan="5" style="color:var(--text-muted);text-align:center;">No completed matches yet.</td></tr>';
      } else {
        standings.forEach((s, idx) => {
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td>${idx + 1}</td>
            <td><strong>${s.player_name}</strong></td>
            <td>${s.played}</td>
            <td>${s.wins}-${s.draws}-${s.losses}</td>
            <td><strong>${s.points}</strong></td>
          `;
          stBody.appendChild(tr);
        });
      }

      // Results Log
      const resBody = document.getElementById('results-tbody');
      resBody.innerHTML = '';
      if (!results.length) {
        resBody.innerHTML = '<tr><td colspan="5" style="color:var(--text-muted);text-align:center;">No matchoff winners logged yet.</td></tr>';
      } else {
        for (const r of results) {
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td><a href="/api/matches/${r.match_id}/pgn" target="_blank" style="color:#93c5fd;"><code>${r.match_id}</code></a></td>
            <td>${r.round || '-'}</td>
            <td>${r.white_name} vs ${r.black_name}</td>
            <td><strong style="color:var(--green);">${r.winner_name || r.result}</strong></td>
            <td>${r.result} (${r.termination || ''})</td>
          `;
          resBody.appendChild(tr);
        }
      }
    } catch (err) {
      console.error('Lobby refresh error:', err);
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
      navigateToLobby();
      return;
    }

    connectWS(matchId);
    // Lightweight fallback poll every 4s in case WebSocket proxies drop idle connections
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

    // Determine FEN to show (live vs replay scrubbing)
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

    const tokens = loadMatchTokens(state.match_id);
    const isMyTurn = isLiveView && state.status === 'active' && Boolean(getActiveTurnToken(state));
    boardUI.state = state;
    boardUI.renderFen(displayFen, displayLastMove, isMyTurn, displayInCheck, displayTurn);

    // Broadcast Header
    const roundBadge = state.metadata && state.metadata.round
      ? `<span class="pill pill-round">${state.metadata.round}</span>`
      : '';
    document.getElementById('broadcast-title').innerHTML =
      `<span>Match <code>${state.match_id}</code></span>${roundBadge}<span>${state.white.name || 'Open'} vs ${state.black.name || 'Open'}</span>`;

    // Player bars + Material / Captured pieces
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

    // Status banner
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

    // Action buttons
    const hasPlayerToken = Boolean(getAnyPlayerToken(state));
    document.getElementById('btn-resign').disabled = !(state.status === 'active' && hasPlayerToken);
    document.getElementById('btn-draw-offer').disabled = !(state.status === 'active' && hasPlayerToken);
    document.getElementById('btn-draw-claim').disabled = !(state.status === 'active' && hasPlayerToken && state.can_claim_draw);

    // Replay buttons
    const activePly = isLiveView ? state.ply : viewingPly;
    document.getElementById('btn-nav-start').disabled = activePly === 0;
    document.getElementById('btn-nav-prev').disabled = activePly === 0;
    document.getElementById('btn-nav-next').disabled = isLiveView;
    document.getElementById('btn-nav-live').disabled = isLiveView;

    // Moves list (clickable for replay)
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

    // API Quickstart Snippet
    const origin = window.location.origin;
    const sampleToken = tokens.white_token || tokens.black_token || '<PLAYER_TOKEN>';
    document.getElementById('api-snippet').textContent =
`# Wait for turn (Long-Poll):
curl "${origin}/api/matches/${state.match_id}/wait?since_ply=${state.ply}&timeout=25"

# Submit move:
curl -X POST "${origin}/api/matches/${state.match_id}/moves" \\
  -H "Authorization: Bearer ${sampleToken}" \\
  -H "Content-Type: application/json" \\
  -d '{"move": "e2e4", "expected_ply": ${state.ply}}'

# WebSocket: ${origin.replace('http', 'ws')}/ws/matches/${state.match_id}`;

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
        <div style="margin-top:10px;display:flex;gap:8px;">
          <button type="button" class="btn btn-sm btn-primary" id="btn-open-created">Open Live Broadcast</button>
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
    navigator.clipboard.writeText(window.location.href);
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
    }, 3000);
  }
})();
