// Interactive SVG Chessboard renderer + material/captured pieces helper
class ChessBoardUI {
  constructor(containerEl, promoModalEl, onMoveCallback) {
    this.containerEl = containerEl;
    this.promoModalEl = promoModalEl;
    this.onMoveCallback = onMoveCallback;
    this.flipped = false;
    this.selectedSquare = null;
    this.state = null;
    this.canInteract = false;
    this._activeDefeatKey = null;
    this._playedDefeatSoundKey = null;
    this._fxAudioCtx = null;
  }

  setFlipped(flipped) {
    this.flipped = flipped;
    if (this.state) {
      this.renderFen(this.displayFen || this.state.fen, this.lastMoveOverride, this.canInteract);
    }
  }

  parseFenBoard(fen) {
    const placement = fen.split(' ')[0];
    const rows = placement.split('/');
    const board = {};
    const files = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'];
    for (let r = 0; r < 8; r++) {
      let c = 0;
      for (const ch of rows[r]) {
        if (ch >= '1' && ch <= '8') {
          c += parseInt(ch, 10);
        } else {
          const sq = files[c] + (8 - r);
          board[sq] = ch;
          c++;
        }
      }
    }
    return board;
  }

  computeMaterial(fen) {
    const startCounts = { P: 8, N: 2, B: 2, R: 2, Q: 1, p: 8, n: 2, b: 2, r: 2, q: 1 };
    const values = { P: 1, N: 3, B: 3, R: 5, Q: 9 };
    const currentCounts = { P: 0, N: 0, B: 0, R: 0, Q: 0, p: 0, n: 0, b: 0, r: 0, q: 0 };
    const placement = fen.split(' ')[0];
    for (const ch of placement) {
      if (currentCounts[ch] !== undefined) currentCounts[ch]++;
    }
    let whiteScore = 0;
    let blackScore = 0;
    const capturedByWhite = []; // black pieces captured
    const capturedByBlack = []; // white pieces captured

    for (const p of ['Q', 'R', 'B', 'N', 'P']) {
      whiteScore += currentCounts[p] * values[p];
      blackScore += currentCounts[p.toLowerCase()] * values[p];
      const missingBlack = Math.max(0, startCounts[p.toLowerCase()] - currentCounts[p.toLowerCase()]);
      for (let i = 0; i < missingBlack; i++) capturedByWhite.push('b' + p);
      const missingWhite = Math.max(0, startCounts[p] - currentCounts[p]);
      for (let i = 0; i < missingWhite; i++) capturedByBlack.push('w' + p);
    }
    return {
      whiteAdv: whiteScore - blackScore,
      blackAdv: blackScore - whiteScore,
      capturedByWhite,
      capturedByBlack,
    };
  }

  getLegalTargetsFrom(square) {
    if (!this.state || !this.canInteract) return [];
    return (this.state.legal_moves_uci || []).filter((uci) => uci.startsWith(square));
  }

  handleSquareClick(sq, boardMap) {
    if (!this.canInteract || !this.state) return;

    if (this.selectedSquare) {
      const matchingMoves = this.getLegalTargetsFrom(this.selectedSquare).filter(
        (uci) => uci.slice(2, 4) === sq
      );
      if (matchingMoves.length > 0) {
        if (matchingMoves.length > 1) {
          this.showPromotionModal(this.selectedSquare, sq, this.state.turn);
        } else {
          this.selectedSquare = null;
          this.onMoveCallback(matchingMoves[0]);
        }
        return;
      }
    }

    const piece = boardMap[sq];
    const turnIsWhite = this.state.turn === 'white';
    const isOwnPiece =
      piece && (turnIsWhite ? piece === piece.toUpperCase() : piece === piece.toLowerCase());

    if (isOwnPiece && this.selectedSquare !== sq) {
      this.selectedSquare = sq;
    } else {
      this.selectedSquare = null;
    }
    this.render(this.state, this.canInteract);
  }

  showPromotionModal(fromSq, toSq, turn) {
    const colorPrefix = turn === 'white' ? 'w' : 'b';
    const choices = this.promoModalEl.querySelector('.promo-choices');
    choices.innerHTML = '';
    ['q', 'r', 'b', 'n'].forEach((promo) => {
      const btn = document.createElement('button');
      btn.className = 'promo-btn';
      btn.innerHTML = PIECE_SVGS[colorPrefix + promo.toUpperCase()];
      btn.onclick = () => {
        this.promoModalEl.classList.add('hidden');
        this.selectedSquare = null;
        this.onMoveCallback(`${fromSq}${toSq}${promo}`);
      };
      choices.appendChild(btn);
    });
    this.promoModalEl.classList.remove('hidden');
  }

  render(state, canInteract) {
    this.state = state;
    this.renderFen(state.fen, state.last_move, canInteract, state.in_check, state.turn);
  }

  renderFen(fen, lastMove, canInteract, inCheck = false, turn = 'white') {
    this.displayFen = fen;
    this.lastMoveOverride = lastMove;
    this.canInteract = canInteract;

    const boardMap = this.parseFenBoard(fen);
    const files = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'];
    const ranks = ['8', '7', '6', '5', '4', '3', '2', '1'];

    const displayRanks = this.flipped ? [...ranks].reverse() : ranks;
    const displayFiles = this.flipped ? [...files].reverse() : files;

    const lastFrom = lastMove ? lastMove.uci.slice(0, 2) : null;
    const lastTo = lastMove ? lastMove.uci.slice(2, 4) : null;
    const legalFromSelected = this.selectedSquare && canInteract ? this.getLegalTargetsFrom(this.selectedSquare) : [];
    const legalTargetSet = new Set(legalFromSelected.map((u) => u.slice(2, 4)));
    const kingChar = turn === 'white' ? 'K' : 'k';

    const defeatInfo = this._resolveLosingKingDefeat(boardMap, fen);

    if (defeatInfo && !defeatInfo.settled) {
      const soundKey = `${this.state.match_id || ''}:${this.state.ply}:${this.state.winner}:${defeatInfo.square}`;
      if (this._playedDefeatSoundKey !== soundKey) {
        this._playedDefeatSoundKey = soundKey;
        this._playDefeatSound();
      }
    } else if (!defeatInfo) {
      this._playedDefeatSoundKey = null;
    }

    this.containerEl.innerHTML = '';
    for (let rIdx = 0; rIdx < 8; rIdx++) {
      for (let fIdx = 0; fIdx < 8; fIdx++) {
        const rank = displayRanks[rIdx];
        const file = displayFiles[fIdx];
        const sq = file + rank;
        const fileNum = files.indexOf(file);
        const rankNum = parseInt(rank, 10);
        const isLight = (fileNum + rankNum) % 2 === 1;

        const sqEl = document.createElement('div');
        sqEl.className = `square ${isLight ? 'light' : 'dark'}`;
        if (defeatInfo && sq === defeatInfo.square) {
          sqEl.classList.add('has-checkmate-anim');
        }
        if (sq === lastFrom || sq === lastTo) sqEl.classList.add('last-move');
        if (sq === this.selectedSquare && canInteract) sqEl.classList.add('selected');

        const piece = boardMap[sq];
        if (inCheck && piece === kingChar) {
          sqEl.classList.add('in-check');
        }

        if (fIdx === 0) {
          const rLabel = document.createElement('span');
          rLabel.className = 'coord-rank';
          rLabel.textContent = rank;
          sqEl.appendChild(rLabel);
        }
        if (rIdx === 7) {
          const fLabel = document.createElement('span');
          fLabel.className = 'coord-file';
          fLabel.textContent = file;
          sqEl.appendChild(fLabel);
        }

        if (piece) {
          const pWrap = document.createElement('div');
          pWrap.className = 'piece-svg';
          if (defeatInfo && sq === defeatInfo.square) {
            pWrap.classList.add('defeated-king');
            if (defeatInfo.settled) pWrap.classList.add('is-settled');
          }
          pWrap.innerHTML = PIECE_SVGS[fenCharToPieceKey(piece)];
          sqEl.appendChild(pWrap);
        }

        if (defeatInfo && sq === defeatInfo.square) {
          sqEl.appendChild(this._createKingDefeatOverlay(defeatInfo.settled));
        }

        if (legalTargetSet.has(sq)) {
          const marker = document.createElement('div');
          marker.className = piece ? 'legal-ring' : 'legal-dot';
          sqEl.appendChild(marker);
        }

        sqEl.addEventListener('click', () => this.handleSquareClick(sq, boardMap));
        this.containerEl.appendChild(sqEl);
      }
    }
  }

  _resolveLosingKingDefeat(boardMap, fen) {
    const state = this.state;
    const isConfirmedCheckmate = Boolean(
      state &&
      state.status === 'completed' &&
      state.is_checkmate === true &&
      (state.winner === 'white' || state.winner === 'black') &&
      fen === state.fen
    );

    if (!isConfirmedCheckmate) {
      this._activeDefeatKey = null;
      return null;
    }

    const losingKingChar = state.winner === 'white' ? 'k' : 'K';
    let targetSquare = null;
    for (const [sq, ch] of Object.entries(boardMap)) {
      if (ch === losingKingChar) {
        targetSquare = sq;
        break;
      }
    }

    if (!targetSquare) {
      this._activeDefeatKey = null;
      return null;
    }

    const defeatKey = `${state.match_id || ''}:${state.ply}:${state.winner}:${targetSquare}`;
    const settled = this._activeDefeatKey === defeatKey;
    this._activeDefeatKey = defeatKey;

    return { square: targetSquare, settled };
  }

  _createKingDefeatOverlay(settled) {
    const overlay = document.createElement('div');
    overlay.className = settled ? 'king-defeat-overlay is-settled' : 'king-defeat-overlay';
    overlay.setAttribute('aria-hidden', 'true');

    const bladeGradId = `defeat-blade-grad-${Math.random().toString(36).slice(2, 8)}`;
    const goldGradId = `defeat-gold-grad-${Math.random().toString(36).slice(2, 8)}`;
    const particleOffsets = [
      [-26, -22], [24, -20], [-30, 8], [28, 6],
      [-14, -30], [16, 22], [-18, 20], [20, -6],
    ];
    const particlesHtml = particleOffsets
      .map(([px, py]) => `<span class="defeat-particle" style="--px:${px}px;--py:${py}px;"></span>`)
      .join('');

    overlay.innerHTML = `
      <div class="defeat-impact-flash"></div>
      <div class="defeat-particles">${particlesHtml}</div>
      <div class="defeat-sword">
        <svg viewBox="0 0 36 140" fill="none" xmlns="http://www.w3.org/2000/svg">
          <defs>
            <linearGradient id="${bladeGradId}" x1="0%" y1="0%" x2="100%" y2="0%">
              <stop offset="0%" stop-color="#8d96a3" />
              <stop offset="42%" stop-color="#eef3f8" />
              <stop offset="52%" stop-color="#cfd6df" />
              <stop offset="100%" stop-color="#6e7784" />
            </linearGradient>
            <linearGradient id="${goldGradId}" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#f7e29a" />
              <stop offset="48%" stop-color="#d4a63f" />
              <stop offset="100%" stop-color="#9e7322" />
            </linearGradient>
          </defs>
          <!-- Pommel -->
          <circle cx="18" cy="11" r="4.6" fill="url(#${goldGradId})" stroke="#5e4312" stroke-width="0.9" />
          <!-- Grip -->
          <rect x="15.3" y="15" width="5.4" height="22" rx="1.6" fill="#2d261e" stroke="#6d5426" stroke-width="0.9" />
          <path d="M15.4 20h5.2M15.4 25h5.2M15.4 30h5.2" stroke="#d4a63f" stroke-width="0.8" stroke-opacity="0.7" />
          <!-- Crossguard -->
          <path d="M4 38.5C9.5 36.6 13.5 36 18 36c4.5 0 8.5.6 14 2.5l-1.5 4.2c-4.5-1.2-8.2-1.4-12.5-1.4s-8 .2-12.5 1.4L4 38.5z" fill="url(#${goldGradId})" stroke="#5e4312" stroke-width="0.9" stroke-linejoin="round" />
          <!-- Blade -->
          <path d="M13.5 41.2h9l-.8 76.5L18 134l-3.7-16.3-.8-76.5z" fill="url(#${bladeGradId})" stroke="#3c434d" stroke-width="0.9" stroke-linejoin="round" />
          <!-- Center Fuller -->
          <line x1="18" y1="44" x2="18" y2="112" stroke="#68717d" stroke-width="1" stroke-opacity="0.55" />
          <line x1="17.2" y1="44" x2="17.2" y2="108" stroke="#ffffff" stroke-width="0.6" stroke-opacity="0.75" />
        </svg>
      </div>
    `;
    return overlay;
  }

  _getFxAudioContext() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return null;
      if (!this._fxAudioCtx) this._fxAudioCtx = new AudioCtx();
      if (this._fxAudioCtx.state === 'suspended') {
        this._fxAudioCtx.resume().catch(() => {});
      }
      return this._fxAudioCtx;
    } catch {
      return null;
    }
  }

  _playDefeatSound() {
    const ctx = this._getFxAudioContext();
    if (!ctx) return;
    try {
      const now = ctx.currentTime;

      // Subtle rising lift hum (king pop-up)
      const liftOsc = ctx.createOscillator();
      const liftGain = ctx.createGain();
      liftOsc.type = 'sine';
      liftOsc.frequency.setValueAtTime(140, now);
      liftOsc.frequency.exponentialRampToValueAtTime(280, now + 0.36);
      liftGain.gain.setValueAtTime(0.001, now);
      liftGain.gain.linearRampToValueAtTime(0.05, now + 0.14);
      liftGain.gain.exponentialRampToValueAtTime(0.001, now + 0.42);
      liftOsc.connect(liftGain);
      liftGain.connect(ctx.destination);
      liftOsc.start(now);
      liftOsc.stop(now + 0.45);

      // Blade whoosh descending (synced to sword drop ~0.50s - 0.78s)
      const whooshStart = now + 0.50;
      const whooshDur = 0.28;
      const bufferSize = Math.floor(ctx.sampleRate * whooshDur);
      const noiseBuf = ctx.createBuffer(1, bufferSize, ctx.sampleRate);
      const data = noiseBuf.getChannelData(0);
      for (let i = 0; i < bufferSize; i++) data[i] = Math.random() * 2 - 1;
      const noise = ctx.createBufferSource();
      noise.buffer = noiseBuf;
      const filter = ctx.createBiquadFilter();
      filter.type = 'bandpass';
      filter.frequency.setValueAtTime(2400, whooshStart);
      filter.frequency.exponentialRampToValueAtTime(420, whooshStart + whooshDur);
      filter.Q.value = 1.6;
      const wGain = ctx.createGain();
      wGain.gain.setValueAtTime(0.001, whooshStart);
      wGain.gain.linearRampToValueAtTime(0.08, whooshStart + 0.18);
      wGain.gain.exponentialRampToValueAtTime(0.001, whooshStart + whooshDur);
      noise.connect(filter);
      filter.connect(wGain);
      wGain.connect(ctx.destination);
      noise.start(whooshStart);
      noise.stop(whooshStart + whooshDur + 0.02);

      // Metallic strike & thump (synced to impact ~0.78s)
      const hitAt = now + 0.78;
      const thump = ctx.createOscillator();
      const thumpGain = ctx.createGain();
      thump.type = 'triangle';
      thump.frequency.setValueAtTime(135, hitAt);
      thump.frequency.exponentialRampToValueAtTime(44, hitAt + 0.26);
      thumpGain.gain.setValueAtTime(0.16, hitAt);
      thumpGain.gain.exponentialRampToValueAtTime(0.001, hitAt + 0.3);
      thump.connect(thumpGain);
      thumpGain.connect(ctx.destination);
      thump.start(hitAt);
      thump.stop(hitAt + 0.32);

      [880, 1340, 2110].forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = idx === 0 ? 'triangle' : 'sine';
        osc.frequency.setValueAtTime(freq, hitAt);
        osc.frequency.exponentialRampToValueAtTime(freq * 0.96, hitAt + 0.55);
        gain.gain.setValueAtTime(0.055 / (idx + 1), hitAt);
        gain.gain.exponentialRampToValueAtTime(0.001, hitAt + 0.55 - idx * 0.08);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(hitAt);
        osc.stop(hitAt + 0.6);
      });
    } catch {
      // ignore audio errors
    }
  }
}
