// Interactive SVG Chessboard renderer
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
    if (this.state) this.render(this.state, this.canInteract);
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
          // Pawn promotion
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
    this.canInteract = canInteract;
    const boardMap = this.parseFenBoard(state.fen);
    const files = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'];
    const ranks = ['8', '7', '6', '5', '4', '3', '2', '1'];

    const displayRanks = this.flipped ? [...ranks].reverse() : ranks;
    const displayFiles = this.flipped ? [...files].reverse() : files;

    const lastFrom = state.last_move ? state.last_move.uci.slice(0, 2) : null;
    const lastTo = state.last_move ? state.last_move.uci.slice(2, 4) : null;
    const legalFromSelected = this.selectedSquare ? this.getLegalTargetsFrom(this.selectedSquare) : [];
    const legalTargetSet = new Set(legalFromSelected.map((u) => u.slice(2, 4)));
    const kingChar = state.turn === 'white' ? 'K' : 'k';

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
        if (sq === this.selectedSquare) sqEl.classList.add('selected');

        const piece = boardMap[sq];
        if (state.in_check && piece === kingChar) {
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
