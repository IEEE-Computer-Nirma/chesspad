"""Unit tests for FIDE-compliant ChessEngine."""

import pytest

from app.engine import ChessEngine, EngineError
from app.models import MoveRecord, TerminationReason


def test_fools_mate_checkmate():
    eng = ChessEngine()
    assert eng.push_move("f2f3").is_game_over is False
    assert eng.push_move("e7e5").is_game_over is False
    assert eng.push_move("g2g4").is_game_over is False
    outcome = eng.push_move("Qh4")  # SAN also supported
    assert outcome.is_game_over is True
    assert outcome.result == "0-1"
    assert outcome.winner == "black"
    assert outcome.termination == TerminationReason.CHECKMATE


def test_en_passant_and_promotion():
    # White pawn on e5, Black plays d7d5 -> White can capture exd6 en passant
    eng = ChessEngine(start_fen="4k3/3p4/8/4P3/8/8/8/4K3 b - - 0 1")
    eng.push_move("d7d5")
    outcome = eng.push_move("e5d6")
    assert outcome.san == "exd6"

    # Underpromotion to knight
    eng2 = ChessEngine(start_fen="k7/4P3/8/8/8/8/8/4K3 w - - 0 1")
    promo = eng2.push_move("e7e8n")
    assert promo.san == "e8=N"


def test_castling_and_illegal_move():
    eng = ChessEngine(start_fen="r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    out = eng.push_move("O-O")
    assert out.uci == "e1g1"
    assert out.san == "O-O"

    with pytest.raises(EngineError) as exc:
        eng.push_move("e8e9")
    assert exc.value.code == "ILLEGAL_MOVE"


def test_threefold_and_fivefold_repetition():
    eng = ChessEngine()
    cycle = ["g1f3", "g8f6", "f3g1", "f6g8"]
    for _ in range(2):
        for mv in cycle:
            out = eng.push_move(mv)
    assert out.can_claim_draw is True
    assert out.is_game_over is False

    # 2 more cycles => 5-fold automatic draw
    for _ in range(2):
        for mv in cycle:
            out = eng.push_move(mv)
    assert out.is_game_over is True
    assert out.termination == TerminationReason.FIVEFOLD_REPETITION
    assert out.result == "1/2-1/2"


def test_stalemate_and_pgn_export():
    # Black to move, stalemate after Qg6
    eng = ChessEngine(start_fen="7k/5K2/8/6Q1/8/8/8/8 w - - 0 1")
    out = eng.push_move("g5g6")
    assert out.is_game_over is True
    assert out.termination == TerminationReason.STALEMATE
    assert out.result == "1/2-1/2"

    pgn = eng.export_pgn(
        match_id="m_test",
        white_name="Alpha",
        black_name="Beta",
        result=out.result,
        termination=out.termination,
        time_control="300+3",
        date_str="2026.12.15",
        moves=[
            MoveRecord(
                ply=1,
                move_number=1,
                side="white",
                uci=out.uci,
                san=out.san,
                fen_after=out.fen_after,
                elapsed_ms=120,
                clock_after_ms=302880,
                timestamp_iso="2026-12-15T00:00:00Z",
            )
        ],
    )
    assert '[Result "1/2-1/2"]' in pgn
    assert "[%clk 0:05:02.8]" in pgn


def test_cached_notation_and_draw_claim_follow_position_and_history():
    engine = ChessEngine()
    moves = list(engine.board.legal_moves)
    uci, san = engine.legal_move_notation()
    assert uci == [move.uci() for move in moves]
    assert san == [engine.board.san(move) for move in moves]
    uci.clear()
    san.clear()
    assert engine.legal_move_notation()[0] == [move.uci() for move in moves]

    # Repeated positions become claimable because of the prior move history.
    cycle = ["g1f3", "g8f6", "f3g1", "f6g8"]
    for _ in range(2):
        for move in cycle:
            engine.push_move(move)
    assert engine.can_claim_draw()
    assert engine.claim_draw_reason() == TerminationReason.THREEFOLD_REPETITION
    current_fen = engine.position_fen()
    engine.board.set_fen(current_fen)
    assert engine.position_fen() == current_fen
    assert not engine.can_claim_draw()

    # An external board edit and undo must invalidate cached legal moves too.
    engine.board.push_uci("e2e4")
    assert engine.position_fen() == engine.board.fen()
    assert engine.legal_moves_uci() == [move.uci() for move in engine.board.legal_moves]
    engine.board.pop()
    assert engine.position_fen() == current_fen
    assert engine.legal_moves_san() == [engine.board.san(move) for move in engine.board.legal_moves]
