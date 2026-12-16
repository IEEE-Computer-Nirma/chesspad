"""Focused tests for main-game Capture Points tracking and isolation."""

import asyncio
from pathlib import Path

import chess
import httpx

from app.engine import CAPTURE_PIECE_VALUES, ChessEngine, EngineError, capture_points_for_move
from app.main import app
from app.manager import MatchManager
from app.storage import MatchStorage


def test_capture_piece_values_and_initial_zero_totals():
    assert CAPTURE_PIECE_VALUES == {
        chess.PAWN: 1,
        chess.KNIGHT: 3,
        chess.BISHOP: 3,
        chess.ROOK: 5,
        chess.QUEEN: 9,
        chess.KING: 0,
    }

    eng = ChessEngine()
    assert eng.white_capture_points == 0
    assert eng.black_capture_points == 0

    # Custom FEN with missing pieces still starts both sides at zero
    custom = ChessEngine(start_fen="4k3/8/8/8/8/8/4P3/4K3 w - - 0 1")
    assert custom.white_capture_points == 0
    assert custom.black_capture_points == 0

    # King capture value is 0
    synthetic_board = chess.Board("4k3/8/8/8/8/8/4R3/4K3 w - - 0 1")
    assert capture_points_for_move(synthetic_board, chess.Move.from_uci("e2e8")) == 0


def test_independent_capture_totals_for_white_and_black():
    # White: Kh1, Qc2, Re2, Bf3, Nc3, Pb4
    # Black: Kg8, Qe3, Rf4, Bd4, Ne5, Pc5
    eng = ChessEngine(start_fen="6k1/8/8/2p1n3/1P1b1r2/2N1qB2/2Q1R3/7K w - - 0 1")

    # 1. White pawn captures Black pawn (+1 White)
    out = eng.push_move("b4c5")
    assert out.capture_points == 1
    assert (eng.white_capture_points, eng.black_capture_points) == (1, 0)

    # 2. Black Queen captures White Rook (+5 Black)
    out = eng.push_move("e3e2")
    assert out.capture_points == 5
    assert (eng.white_capture_points, eng.black_capture_points) == (1, 5)

    # 3. White Queen captures Black Queen (+9 White)
    out = eng.push_move("c2e2")
    assert out.capture_points == 9
    assert (eng.white_capture_points, eng.black_capture_points) == (10, 5)

    # 4. Black Bishop captures White Knight (+3 Black)
    out = eng.push_move("d4c3")
    assert out.capture_points == 3
    assert (eng.white_capture_points, eng.black_capture_points) == (10, 8)

    # 5. White Queen captures Black Knight (+3 White)
    out = eng.push_move("e2e5")
    assert out.capture_points == 3
    assert (eng.white_capture_points, eng.black_capture_points) == (13, 8)

    # 6. Black Rook captures White Bishop (+3 Black)
    out = eng.push_move("f4f3")
    assert out.capture_points == 3
    assert (eng.white_capture_points, eng.black_capture_points) == (13, 11)

    # 7. Quiet moves then White Queen captures Black Rook on f3 (+5 White)
    out = eng.push_move("e5f5")
    assert out.capture_points == 0
    out = eng.push_move("g8h8")
    assert out.capture_points == 0
    out = eng.push_move("f5f3")
    assert out.capture_points == 5
    assert (eng.white_capture_points, eng.black_capture_points) == (18, 11)

    # 8. Non-capture king move awards 0, then White Queen captures Black Bishop on c3 (+3 White)
    out = eng.push_move("h8g8")
    assert out.capture_points == 0
    out = eng.push_move("f3c3")
    assert out.capture_points == 3
    assert (eng.white_capture_points, eng.black_capture_points) == (21, 11)


def test_en_passant_capture_points_both_sides():
    # White en passant: Black plays d7d5, White plays e5d6
    eng_w = ChessEngine(start_fen="4k3/3p4/8/4P3/8/8/8/4K3 b - - 0 1")
    assert eng_w.push_move("d7d5").capture_points == 0
    ep_w = eng_w.push_move("e5d6")
    assert ep_w.san == "exd6"
    assert ep_w.capture_points == 1
    assert eng_w.white_capture_points == 1
    assert eng_w.black_capture_points == 0

    # Black en passant: White plays e2e4, Black plays d4e3
    eng_b = ChessEngine(start_fen="4k3/8/8/8/3p4/8/4P3/4K3 w - - 0 1")
    assert eng_b.push_move("e2e4").capture_points == 0
    ep_b = eng_b.push_move("d4e3")
    assert ep_b.san == "dxe3"
    assert ep_b.capture_points == 1
    assert eng_b.white_capture_points == 0
    assert eng_b.black_capture_points == 1


def test_promoted_pieces_capture_points():
    # 1. Non-capture promotion awards 0; capturing that promoted Queen awards 9
    eng = ChessEngine(start_fen="r6k/4P3/8/8/8/8/8/4K3 w - - 0 1")
    promo = eng.push_move("e7e8q")
    assert promo.capture_points == 0
    assert (eng.white_capture_points, eng.black_capture_points) == (0, 0)

    cap_promo = eng.push_move("a8e8")  # Rook captures promoted Queen
    assert cap_promo.capture_points == 9
    assert (eng.white_capture_points, eng.black_capture_points) == (0, 9)

    # 2. Underpromotion to Knight, Rook, Bishop, then captured -> awards 3, 5, 3
    for promo_piece, expected_pts in [("n", 3), ("r", 5), ("b", 3)]:
        eng_u = ChessEngine(start_fen="r6k/4P3/8/8/8/8/8/4K3 w - - 0 1")
        assert eng_u.push_move(f"e7e8{promo_piece}").capture_points == 0
        assert eng_u.push_move("a8e8").capture_points == expected_pts
        assert (eng_u.white_capture_points, eng_u.black_capture_points) == (0, expected_pts)

    # 3. Capture WITH promotion: pawn on d7 captures Black Rook on c8 and promotes to Queen -> awards Rook (5), not 9
    eng_cap_promo = ChessEngine(start_fen="2r4k/3P4/8/8/8/8/8/4K3 w - - 0 1")
    out = eng_cap_promo.push_move("d7c8q")
    assert out.capture_points == 5
    assert (eng_cap_promo.white_capture_points, eng_cap_promo.black_capture_points) == (5, 0)


def test_illegal_moves_and_repeated_reads_do_not_corrupt_capture_points():
    eng = ChessEngine(start_fen="4k3/8/8/3p4/4P3/8/8/4K3 w - - 0 1")
    eng.push_move("e4d5")
    assert eng.white_capture_points == 1

    try:
        eng.push_move("e8e9")
    except EngineError:
        pass

    # Repeated property reads & PGN export must not double count
    for _ in range(5):
        assert eng.white_capture_points == 1
        assert eng.black_capture_points == 0
        eng.export_pgn(
            match_id="m_1",
            white_name="W",
            black_name="B",
            result="*",
            termination=None,
            time_control="-",
            date_str="2026.12.16",
            moves=[],
        )

    # Direct board pop/push resynchronizes cleanly
    eng.board.pop()
    assert eng.white_capture_points == 0
    eng.board.push(chess.Move.from_uci("e4d5"))
    assert eng.white_capture_points == 1


def test_reload_replay_and_repeated_processing_prevent_double_counting(tmp_path: Path):
    async def _run() -> None:
        db_path = tmp_path / "capture_reload.db"
        storage = MatchStorage(db_path)
        manager = MatchManager(storage=storage)
        app.state.manager = manager

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            created = (
                await client.post(
                    "/api/matches",
                    json={
                        "white_name": "Alpha",
                        "black_name": "Beta",
                        "untimed": True,
                        "start_fen": "2r5/3P3k/8/4P3/3p4/8/8/4K3 b - - 0 1",
                    },
                )
            ).json()
            mid = created["match"]["match_id"]
            w_tok = created["white_token"]
            b_tok = created["black_token"]
            assert created["match"]["capture_points"] == {"white": 0, "black": 0}

            # Black pushes f-pawn? No, Black moves King or Rook, wait: Black has c8 Rook and d4 Pawn
            # Let's play: 1... d4d3, 2. d7c8q (captures Rook=5 + promotes), 2... d3d2+, 3. Ke1d1
            moves = [
                (b_tok, "d4d3", 1),
                (w_tok, "d7c8q", 2),
                (b_tok, "d3d2", 3),
            ]
            for tok, mv, exp_ply in moves:
                res = await client.post(
                    f"/api/matches/{mid}/moves",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={"move": mv, "expected_ply": exp_ply},
                )
                assert res.status_code == 200

            # Stale expected_ply retry must fail and not double-count
            stale = await client.post(
                f"/api/matches/{mid}/moves",
                headers={"Authorization": f"Bearer {w_tok}"},
                json={"move": "d7c8q", "expected_ply": 2},
            )
            assert stale.status_code == 409

            # Repeated GET state / summary reads must keep capture_points == {white: 5, black: 0}
            for _ in range(3):
                st = (await client.get(f"/api/matches/{mid}")).json()
                assert st["capture_points"] == {"white": 5, "black": 0}

            # Repeated save_move with same ply must be ignored by DB
            session = manager.sessions[mid]
            storage.save_move(mid, session.moves[1])

        manager.shutdown()

        # Reload into a fresh MatchManager from same SQLite DB, twice
        reloaded = MatchManager(storage=MatchStorage(db_path))
        reloaded.load_from_storage()
        assert reloaded.sessions[mid].capture_points.model_dump() == {"white": 5, "black": 0}

        reloaded.load_from_storage()
        assert reloaded.sessions[mid].capture_points.model_dump() == {"white": 5, "black": 0}
        reloaded.shutdown()

    asyncio.run(_run())


def test_capture_points_isolated_from_standings_scoring_and_result(tmp_path: Path):
    async def _run() -> None:
        storage = MatchStorage(tmp_path / "capture_isolation.db")
        manager = MatchManager(storage=storage)
        app.state.manager = manager

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            created = (
                await client.post(
                    "/api/matches",
                    json={
                        "white_name": "Capturer",
                        "black_name": "Winner",
                        "untimed": True,
                        "start_fen": "3qk3/8/8/8/8/8/3Q4/4K3 w - - 0 1",
                    },
                )
            ).json()
            mid = created["match"]["match_id"]
            w_tok = created["white_token"]
            b_tok = created["black_token"]

            # White captures Black's Queen (9 points), then resigns -> Black must still win 0-1
            mv = await client.post(
                f"/api/matches/{mid}/moves",
                headers={"Authorization": f"Bearer {w_tok}"},
                json={"move": "d2d8"},
            )
            assert mv.status_code == 200
            assert mv.json()["capture_points"] == {"white": 9, "black": 0}

            resign = await client.post(
                f"/api/matches/{mid}/resign",
                headers={"Authorization": f"Bearer {w_tok}"},
            )
            assert resign.status_code == 200
            resign_data = resign.json()
            assert resign_data["result"] == "0-1"
            assert resign_data["winner"] == "black"
            assert resign_data["termination"] == "resignation"
            assert resign_data["capture_points"] == {"white": 9, "black": 0}

            standings = (await client.get("/api/standings")).json()
            assert [s["player_name"] for s in standings] == ["Winner", "Capturer"]
            assert standings[0]["points"] == 1.0
            assert standings[1]["points"] == 0.0
            assert "capture_points" not in standings[0]

            results = (await client.get("/api/results")).json()
            assert results[0]["winner"] == "black"
            assert results[0]["winner_name"] == "Winner"
            assert "capture_points" not in results[0]

        manager.shutdown()

    asyncio.run(_run())
