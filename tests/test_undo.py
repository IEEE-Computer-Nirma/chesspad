"""Tests for single-player and multiplayer chess move undo."""

from pathlib import Path

import chess
import httpx
import pytest
import pytest_asyncio
from starlette.testclient import TestClient

from app.main import app
from app.manager import MatchManager
from app.storage import MatchStorage


@pytest_asyncio.fixture
async def client(tmp_path: Path):
    storage = MatchStorage(tmp_path / "test_undo.db")
    manager = MatchManager(storage=storage)
    app.state.manager = manager
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    manager.shutdown()


@pytest.mark.asyncio
async def test_single_player_undo_captures_en_passant_castling_promotion_and_checkmate(client: httpx.AsyncClient):
    # 1. Standard game: test no-moves guard, capture, en passant, castling, and multiple consecutive undos
    created = (await client.post(
        "/api/matches",
        json={
            "white_name": "LocalW",
            "black_name": "LocalB",
            "initial_ms": 60_000,
            "increment_ms": 2_000,
            "clock_start_mode": "first_move",
        },
    )).json()
    mid = created["match"]["match_id"]
    w_tok = created["white_token"]
    b_tok = created["black_token"]
    start_fen = created["match"]["fen"]

    # Cannot undo at ply 0
    empty_undo = await client.post(
        f"/api/matches/{mid}/undo",
        headers={"Authorization": f"Bearer {w_tok}", "X-Opponent-Token": b_tok},
    )
    assert empty_undo.status_code == 409
    assert empty_undo.json()["code"] == "NO_MOVES_TO_UNDO"

    # Play moves leading to en passant and castling:
    # 1. e4 a6 2. e5 d5 (en passant available on d6) 3. exd6 e6 4. Nf3 Nf6 5. Bc4 Be7 6. O-O
    seq = [
        (w_tok, "e2e4"),
        (b_tok, "a7a6"),
        (w_tok, "e4e5"),
        (b_tok, "d7d5"),
        (w_tok, "e5d6"),  # en passant capture
        (b_tok, "e7e6"),
        (w_tok, "g1f3"),
        (b_tok, "g8f6"),
        (w_tok, "f1c4"),
        (b_tok, "f8e7"),
        (w_tok, "e1g1"),  # kingside castling
    ]
    states = []
    for tok, mv in seq:
        res = await client.post(
            f"/api/matches/{mid}/moves",
            headers={"Authorization": f"Bearer {tok}"},
            json={"move": mv},
        )
        assert res.status_code == 200
        states.append(res.json())

    assert states[-1]["ply"] == 11
    assert states[-1]["capture_points"]["white"] == 1

    # Undo castling -> restores castling rights and position before O-O
    u1 = (await client.post(
        f"/api/matches/{mid}/undo",
        headers={"Authorization": f"Bearer {w_tok}", "X-Opponent-Token": b_tok},
    )).json()
    assert u1["ply"] == 10
    assert u1["fen"] == states[9]["fen"]
    assert u1["turn"] == "white"
    assert chess.Board(u1["fen"]).has_kingside_castling_rights(chess.WHITE)

    # Undo consecutively back to before en passant capture (ply 4)
    for expected_ply in range(9, 3, -1):
        u = (await client.post(
            f"/api/matches/{mid}/undo",
            headers={"Authorization": f"Bearer {w_tok}", "X-Opponent-Token": b_tok},
        )).json()
        assert u["ply"] == expected_ply
        assert u["fen"] == states[expected_ply - 1]["fen"]
        if expected_ply == 4:
            # En passant target d6 and capture points restored
            assert u["capture_points"]["white"] == 0
            assert chess.Board(u["fen"]).ep_square == chess.D6

    # Undo remaining 4 moves back to start_fen -> clock should stop in first_move mode
    for expected_ply in range(3, -1, -1):
        u = (await client.post(
            f"/api/matches/{mid}/undo",
            headers={"Authorization": f"Bearer {w_tok}", "X-Opponent-Token": b_tok},
        )).json()
        assert u["ply"] == expected_ply

    assert u["fen"] == start_fen
    assert u["moves"] == []
    assert u["clock"]["running"] is False
    assert u["clock"]["white_ms"] == 60_000
    assert u["clock"]["black_ms"] == 60_000


@pytest.mark.asyncio
async def test_undo_pawn_promotion_and_checkmate(client: httpx.AsyncClient):
    # Custom FEN: White pawn on a7 ready to promote, and Fool's mate checkmate undo
    promo_fen = "4k3/P7/8/8/8/8/8/4K3 w - - 0 1"
    created = (await client.post(
        "/api/matches",
        json={"white_name": "W", "black_name": "B", "start_fen": promo_fen, "untimed": True},
    )).json()
    mid = created["match"]["match_id"]
    w_tok = created["white_token"]
    b_tok = created["black_token"]

    mv = (await client.post(
        f"/api/matches/{mid}/moves",
        headers={"Authorization": f"Bearer {w_tok}"},
        json={"move": "a7a8q"},
    )).json()
    assert mv["ply"] == 1
    assert "Q" in mv["fen"].split(" ")[0]

    undone = (await client.post(
        f"/api/matches/{mid}/undo",
        headers={"Authorization": f"Bearer {w_tok}", "X-Opponent-Token": b_tok},
    )).json()
    assert undone["ply"] == 0
    assert undone["fen"] == promo_fen
    assert undone["turn"] == "white"

    # Checkmate undo (Fool's mate)
    mate_match = (await client.post(
        "/api/matches",
        json={"white_name": "W", "black_name": "B", "untimed": True},
    )).json()
    m2 = mate_match["match"]["match_id"]
    wt2, bt2 = mate_match["white_token"], mate_match["black_token"]
    for tok, m in [(wt2, "f2f3"), (bt2, "e7e5"), (wt2, "g2g4"), (bt2, "Qh4")]:
        res = (await client.post(
            f"/api/matches/{m2}/moves",
            headers={"Authorization": f"Bearer {tok}"},
            json={"move": m},
        )).json()
    assert res["status"] == "completed"
    assert res["is_checkmate"] is True

    reverted = (await client.post(
        f"/api/matches/{m2}/undo",
        headers={"Authorization": f"Bearer {wt2}", "X-Opponent-Token": bt2},
    )).json()
    assert reverted["status"] == "active"
    assert reverted["result"] == "*"
    assert reverted["winner"] is None
    assert reverted["is_checkmate"] is False
    assert reverted["ply"] == 3
    assert reverted["turn"] == "black"


def test_multiplayer_undo_requires_opponent_approval_and_syncs_ws(tmp_path: Path):
    storage = MatchStorage(tmp_path / "ws_undo.db")
    manager = MatchManager(storage=storage)
    app.state.manager = manager

    try:
        with TestClient(app) as tc:
            created = tc.post(
                "/api/matches",
                json={"white_name": "P1", "black_name": "P2", "clock_start_mode": "both_joined"},
            ).json()
            mid = created["match"]["match_id"]
            w_tok = created["white_token"]
            b_tok = created["black_token"]

            # Unauthorized undo rejected
            bad = tc.post(f"/api/matches/{mid}/undo")
            assert bad.status_code == 401

            with tc.websocket_connect(f"/ws/matches/{mid}") as ws1, tc.websocket_connect(f"/ws/matches/{mid}") as ws2:
                ws1.receive_json()
                ws2.receive_json()

                mv = tc.post(
                    f"/api/matches/{mid}/moves",
                    headers={"Authorization": f"Bearer {w_tok}"},
                    json={"move": "e2e4"},
                ).json()
                assert mv["ply"] == 1
                ws1.receive_json()
                ws2.receive_json()

                # White requests undo -> does NOT revert board yet
                req_res = tc.post(
                    f"/api/matches/{mid}/undo",
                    headers={"Authorization": f"Bearer {w_tok}"},
                ).json()
                assert req_res["ply"] == 1
                assert req_res["undo_requested_by"] == "white"

                ev1 = ws1.receive_json()
                ev2 = ws2.receive_json()
                assert ev1["event"] == "undo_requested"
                assert ev2["event"] == "undo_requested"
                assert ev2["match"]["ply"] == 1

                # Black approves undo -> board reverts for both
                acc_res = tc.post(
                    f"/api/matches/{mid}/undo",
                    headers={"Authorization": f"Bearer {b_tok}"},
                ).json()
                assert acc_res["ply"] == 0
                assert acc_res["undo_requested_by"] is None
                assert acc_res["turn"] == "white"

                u1 = ws1.receive_json()
                u2 = ws2.receive_json()
                assert u1["event"] == "move_undone"
                assert u2["event"] == "move_undone"
                assert u1["match"]["fen"] == u2["match"]["fen"]
                assert u1["match"]["ply"] == 0
                assert u1["match"]["clock"]["running"] is True
    finally:
        manager.shutdown()
