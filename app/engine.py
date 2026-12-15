"""FIDE-compliant chess rules engine built on python-chess."""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Literal, Optional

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

    @property
    def turn(self) -> Literal["white", "black"]:
        return "white" if self.board.turn == chess.WHITE else "black"

    @property
    def ply(self) -> int:
        return self.board.ply()

    @property
    def fullmove_number(self) -> int:
        return self.board.fullmove_number

    def legal_moves_uci(self) -> list[str]:
        return [m.uci() for m in self.board.legal_moves]

    def legal_moves_san(self) -> list[str]:
        return [self.board.san(m) for m in self.board.legal_moves]

    def board_ascii(self) -> str:
        return str(self.board)

    def can_claim_draw(self) -> bool:
        return self.board.can_claim_threefold_repetition() or self.board.can_claim_fifty_moves()

    def claim_draw_reason(self) -> Optional[TerminationReason]:
        if self.board.can_claim_threefold_repetition():
            return TerminationReason.THREEFOLD_REPETITION
        if self.board.can_claim_fifty_moves():
            return TerminationReason.FIFTY_MOVES
        return None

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
        moving_side = self.turn
        move_number = self.board.fullmove_number
        move = self.parse_move(move_str)
        san = self.board.san(move)
        uci = move.uci()
        self.board.push(move)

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
            fen_after=self.board.fen(),
            ply=self.board.ply(),
            move_number=move_number,
            side=moving_side,
            is_game_over=is_game_over,
            result=result,
            winner=winner,
            termination=termination,
            can_claim_draw=self.can_claim_draw(),
        )

    def export_pgn(
        self,
        *,
        match_id: str,
        white_name: str,
        black_name: str,
        result: str,
        termination: Optional[TerminationReason],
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
            game.headers["Termination"] = termination.value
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
