"""FIDE-compliant chess rules engine built on python-chess."""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Literal, Optional, Union

import chess
import chess.pgn

from app.models import MoveRecord, TerminationReason


class EngineError(Exception):
    """Structured chess rule or move parsing error."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


CAPTURE_PIECE_VALUES: dict[chess.PieceType, int] = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
    chess.KING: 0,
}


def capture_points_for_move(board: chess.Board, move: chess.Move) -> int:
    """Return capture points earned by a legal move from ``board``'s pre-move state."""
    if not board.is_capture(move):
        return 0
    if board.is_en_passant(move):
        captured_sq = chess.square(
            chess.square_file(move.to_square),
            chess.square_rank(move.from_square),
        )
        captured_piece = board.piece_at(captured_sq)
    else:
        captured_piece = board.piece_at(move.to_square)
    if captured_piece is None:
        return 0
    return CAPTURE_PIECE_VALUES.get(captured_piece.piece_type, 0)


@dataclass(frozen=True)
class MoveOutcome:
    uci: str
    san: str
    fen_after: str
    ply: int
    move_number: int
    side: Literal["white", "black"]
    is_game_over: bool
    result: Literal["1-0", "0-1", "1/2-1/2", "*"]
    winner: Optional[Literal["white", "black", "draw"]]
    termination: Optional[TerminationReason]
    can_claim_draw: bool
    capture_points: int = 0
    white_capture_points: int = 0
    black_capture_points: int = 0


def format_pgn_clock(ms: Optional[int]) -> Optional[str]:
    """Format milliseconds into PGN [%clk H:MM:SS.d] string."""
    if ms is None:
        return None
    clamped = max(0, ms)
    total_tenths = clamped // 100
    tenths = total_tenths % 10
    total_seconds = total_tenths // 10
    seconds = total_seconds % 60
    total_minutes = total_seconds // 60
    minutes = total_minutes % 60
    hours = total_minutes // 60
    return f"{hours}:{minutes:02d}:{seconds:02d}.{tenths}"


class ChessEngine:
    """Encapsulates a single game board and FIDE rule evaluation."""

    def __init__(self, start_fen: Optional[str] = None) -> None:
        if start_fen:
            try:
                self.board = chess.Board(start_fen)
            except ValueError as exc:
                raise EngineError("INVALID_FEN", f"Invalid starting FEN: {exc}", status_code=422) from exc
            if not self.board.is_valid():
                raise EngineError("INVALID_FEN", "Starting FEN represents an illegal chess position.", status_code=422)
        else:
            self.board = chess.Board()
        self.start_fen = self.board.fen()
        self._white_capture_points: int = 0
        self._black_capture_points: int = 0
        self._capture_synced_moves: list[chess.Move] = []
        self._position_key: Optional[tuple] = None
        self._position_fen = self.start_fen
        self._legal_notation: Optional[tuple[tuple[str, ...], tuple[str, ...]]] = None
        self._draw_reason: Optional[TerminationReason] = None
        self._draw_reason_cached = False

    def _record_capture(self, moving_side: Literal["white", "black"], points: int, move: chess.Move) -> None:
        if points:
            if moving_side == "white":
                self._white_capture_points += points
            else:
                self._black_capture_points += points
        self._capture_synced_moves.append(move)

    def _sync_capture_points(self) -> None:
        if self._capture_synced_moves == self.board.move_stack:
            return
        self._white_capture_points = 0
        self._black_capture_points = 0
        self._capture_synced_moves = []
        replay_board = chess.Board(self.start_fen)
        for mv in self.board.move_stack:
            if not replay_board.is_legal(mv):
                raise EngineError("ILLEGAL_MOVE", f"Illegal move '{mv.uci()}' in move history.", status_code=400)
            moving_side: Literal["white", "black"] = "white" if replay_board.turn == chess.WHITE else "black"
            points = capture_points_for_move(replay_board, mv)
            replay_board.push(mv)
            self._record_capture(moving_side, points, mv)

    @property
    def white_capture_points(self) -> int:
        self._sync_capture_points()
        return self._white_capture_points

    @property
    def black_capture_points(self) -> int:
        self._sync_capture_points()
        return self._black_capture_points

    def pop_move(self) -> chess.Move:
        """Undo the most recent move and resynchronize capture points."""
        if not self.board.move_stack:
            raise EngineError("NO_MOVES_TO_UNDO", "There are no moves to undo.", status_code=409)
        move = self.board.pop()
        self._sync_capture_points()
        return move

    def replay_uci_move(self, uci_str: str) -> int:
        """Replay a persisted legal UCI move and update capture points."""
        self._sync_capture_points()
        move = chess.Move.from_uci(uci_str)
        if not self.board.is_legal(move):
            raise EngineError("ILLEGAL_MOVE", f"Illegal persisted move '{uci_str}'.", status_code=400)
        moving_side: Literal["white", "black"] = self.turn
        points = capture_points_for_move(self.board, move)
        self.board.push(move)
        self._record_capture(moving_side, points, move)
        return points

    @property
    def turn(self) -> Literal["white", "black"]:
        return "white" if self.board.turn == chess.WHITE else "black"

    @property
    def ply(self) -> int:
        return self.board.ply()

    @property
    def fullmove_number(self) -> int:
        return self.board.fullmove_number

    def _refresh_position_cache(self) -> None:
        # Draw claims depend on the complete move history, not just the FEN.
        # A position key also handles direct board edits and undo/replay.
        board = self.board
        key = (
            board.pawns, board.knights, board.bishops, board.rooks, board.queens, board.kings,
            board.occupied_co[chess.WHITE], board.occupied_co[chess.BLACK], board.promoted,
            board.turn, board.castling_rights, board.ep_square, board.halfmove_clock,
            board.fullmove_number, board.chess960, tuple(board.move_stack),
        )
        if key != self._position_key:
            self._position_key = key
            self._position_fen = board.fen()
            self._legal_notation = None
            self._draw_reason = None
            self._draw_reason_cached = False

    def position_fen(self) -> str:
        self._refresh_position_cache()
        return self._position_fen

    def legal_move_notation(self) -> tuple[list[str], list[str]]:
        self._refresh_position_cache()
        if self._legal_notation is None:
            moves = list(self.board.legal_moves)
            self._legal_notation = (
                tuple(move.uci() for move in moves),
                tuple(self.board.san(move) for move in moves),
            )
        uci, san = self._legal_notation
        # A response consumer must not be able to mutate the cache.
        return list(uci), list(san)

    def legal_moves_uci(self) -> list[str]:
        return self.legal_move_notation()[0]

    def legal_moves_san(self) -> list[str]:
        return self.legal_move_notation()[1]

    def board_ascii(self) -> str:
        return str(self.board)

    def can_claim_draw(self) -> bool:
        return self.claim_draw_reason() is not None

    def claim_draw_reason(self) -> Optional[TerminationReason]:
        self._refresh_position_cache()
        if not self._draw_reason_cached:
            if self.board.can_claim_threefold_repetition():
                self._draw_reason = TerminationReason.THREEFOLD_REPETITION
            elif self.board.can_claim_fifty_moves():
                self._draw_reason = TerminationReason.FIFTY_MOVES
            self._draw_reason_cached = True
        return self._draw_reason

    def has_insufficient_material_for(self, side: Literal["white", "black"]) -> bool:
        color = chess.WHITE if side == "white" else chess.BLACK
        return self.board.has_insufficient_material(color)

    def parse_move(self, move_str: str) -> chess.Move:
        cleaned = move_str.strip()
        if not cleaned:
            raise EngineError("ILLEGAL_MOVE", "Move string cannot be empty.")

        # Try UCI first (e.g. e2e4, e7e8q)
        try:
            uci_move = chess.Move.from_uci(cleaned.lower())
            if uci_move in self.board.legal_moves:
                return uci_move
        except ValueError:
            pass

        # Fallback to SAN (e.g. Nf3, O-O, e8=Q)
        try:
            san_move = self.board.parse_san(cleaned)
            if san_move in self.board.legal_moves:
                return san_move
        except chess.AmbiguousMoveError as exc:
            raise EngineError("AMBIGUOUS_MOVE", f"Ambiguous move '{cleaned}'.", status_code=400) from exc
        except (chess.IllegalMoveError, chess.InvalidMoveError, ValueError):
            pass

        raise EngineError("ILLEGAL_MOVE", f"Illegal or invalid move '{cleaned}' for current position.", status_code=400)

    def push_move(self, move_str: str, auto_claim_draw: bool = False) -> MoveOutcome:
        self._sync_capture_points()
        moving_side = self.turn
        move_number = self.board.fullmove_number
        move = self.parse_move(move_str)
        san = self.board.san(move)
        uci = move.uci()
        capture_pts = capture_points_for_move(self.board, move)
        self.board.push(move)
        self._record_capture(moving_side, capture_pts, move)

        result: Literal["1-0", "0-1", "1/2-1/2", "*"] = "*"
        winner: Optional[Literal["white", "black", "draw"]] = None
        termination: Optional[TerminationReason] = None
        is_game_over = False

        if self.board.is_checkmate():
            is_game_over = True
            winner = moving_side
            result = "1-0" if moving_side == "white" else "0-1"
            termination = TerminationReason.CHECKMATE
        elif self.board.is_stalemate():
            is_game_over = True
            winner = "draw"
            result = "1/2-1/2"
            termination = TerminationReason.STALEMATE
        elif self.board.is_insufficient_material():
            is_game_over = True
            winner = "draw"
            result = "1/2-1/2"
            termination = TerminationReason.INSUFFICIENT_MATERIAL
        elif self.board.is_fivefold_repetition():
            is_game_over = True
            winner = "draw"
            result = "1/2-1/2"
            termination = TerminationReason.FIVEFOLD_REPETITION
        elif self.board.is_seventyfive_moves():
            is_game_over = True
            winner = "draw"
            result = "1/2-1/2"
            termination = TerminationReason.SEVENTYFIVE_MOVES
        elif auto_claim_draw and self.can_claim_draw():
            is_game_over = True
            winner = "draw"
            result = "1/2-1/2"
            termination = self.claim_draw_reason()

        return MoveOutcome(
            uci=uci,
            san=san,
            fen_after=self.position_fen(),
            ply=self.board.ply(),
            move_number=move_number,
            side=moving_side,
            is_game_over=is_game_over,
            result=result,
            winner=winner,
            termination=termination,
            can_claim_draw=self.can_claim_draw(),
            capture_points=capture_pts,
            white_capture_points=self._white_capture_points,
            black_capture_points=self._black_capture_points,
        )

    def export_pgn(
        self,
        *,
        match_id: str,
        white_name: str,
        black_name: str,
        result: str,
        termination: Optional[Union[TerminationReason, str]],
        time_control: str,
        date_str: str,
        moves: list[MoveRecord],
    ) -> str:
        game = chess.pgn.Game()
        game.headers["Event"] = f"ArenaChess Match {match_id}"
        game.headers["Site"] = "ArenaChess API"
        game.headers["Date"] = date_str
        game.headers["White"] = white_name
        game.headers["Black"] = black_name
        game.headers["Result"] = result
        game.headers["TimeControl"] = time_control
        if termination is not None:
            game.headers["Termination"] = termination.value if hasattr(termination, "value") else str(termination)
        if self.start_fen != chess.STARTING_FEN:
            game.headers["SetUp"] = "1"
            game.headers["FEN"] = self.start_fen

        node: chess.pgn.GameNode = game
        replay_board = chess.Board(self.start_fen)
        for rec in moves:
            mv = chess.Move.from_uci(rec.uci)
            node = node.add_variation(mv)
            clk = format_pgn_clock(rec.clock_after_ms)
            if clk is not None:
                node.comment = f"[%clk {clk}]"
            replay_board.push(mv)

        exporter = chess.pgn.StringExporter(headers=True, variations=False, comments=True)
        return game.accept(exporter) + "\n"
