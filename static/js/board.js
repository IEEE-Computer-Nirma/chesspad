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
          pWrap.innerHTML = PIECE_SVGS[fenCharToPieceKey(piece)];
          sqEl.appendChild(pWrap);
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
}
