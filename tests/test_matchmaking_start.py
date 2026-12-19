"""Tests for starting matches only when both distinct players have joined."""

import asyncio
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from starlette.testclient import TestClient

from app.main import app
from app.manager import MatchManager
from app.storage import MatchStorage


@pytest_asyncio.fixture
async def client(tmp_path: Path):
    storage = MatchStorage(tmp_path / "test_matchmaking.db")
    manager = MatchManager(storage=storage)
    app.state.manager = manager
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    manager.shutdown()


@pytest.mark.asyncio
async def test_waiting_state_blocks_moves_and_clock_until_second_player_joins(client: httpx.AsyncClient):
    create_res = await client.post(
        "/api/matches",
        json={
            "initial_ms": 60_000,
            "increment_ms": 1_000,
            "clock_start_mode": "both_joined",
        },
    )
    assert create_res.status_code == 201
    match_id = create_res.json()["match"]["match_id"]
    assert create_res.json()["match"]["status"] == "waiting"

    # 1. First player joins -> game remains waiting
    join1 = await client.post(
        f"/api/matches/{match_id}/join",
        json={"player_name": "Alice", "side": "white"},
    )
    assert join1.status_code == 200
    j1_data = join1.json()
    p1_tok = j1_data["player_token"]
    assert j1_data["side"] == "white"
    assert j1_data["match"]["status"] == "waiting"
    assert j1_data["match"]["white"]["joined"] is True
    assert j1_data["match"]["black"]["joined"] is False

    # 2. First player cannot make moves while waiting
    move_while_waiting = await client.post(
        f"/api/matches/{match_id}/moves",
        headers={"Authorization": f"Bearer {p1_tok}"},
        json={"move": "e2e4", "expected_ply": 0},
    )
    assert move_while_waiting.status_code == 409
    assert move_while_waiting.json()["code"] == "MATCH_NOT_STARTED"

    # 3. First player's clock does not start
    assert j1_data["match"]["clock"]["running"] is False
    await asyncio.sleep(0.08)
    state_waiting = (await client.get(f"/api/matches/{match_id}")).json()
    assert state_waiting["status"] == "waiting"
    assert state_waiting["clock"]["running"] is False
    assert state_waiting["clock"]["white_ms"] == 60_000
    assert state_waiting["clock"]["black_ms"] == 60_000

    # 4 & 5. Second player joins -> match starts for both with identical initial state
    join2 = await client.post(
        f"/api/matches/{match_id}/join",
        json={"player_name": "Bob", "side": "black"},
    )
    assert join2.status_code == 200
    j2_data = join2.json()
    p2_tok = j2_data["player_token"]
    assert j2_data["side"] == "black"
    assert j2_data["match"]["status"] == "active"
    assert j2_data["match"]["white"]["joined"] is True
    assert j2_data["match"]["black"]["joined"] is True

    # 6. Clock starts according to both_joined mode
    assert j2_data["match"]["clock"]["running"] is True
    assert j2_data["match"]["clock"]["active_side"] == "white"

    # Both players see the same board and can now play moves
    final_state = (await client.get(f"/api/matches/{match_id}")).json()
    assert final_state["fen"] == j2_data["match"]["fen"]
    assert final_state["white"]["name"] == "Alice"
    assert final_state["black"]["name"] == "Bob"

    mv1 = await client.post(
        f"/api/matches/{match_id}/moves",
        headers={"Authorization": f"Bearer {p1_tok}"},
        json={"move": "e2e4", "expected_ply": 0},
    )
    assert mv1.status_code == 200
    mv2 = await client.post(
        f"/api/matches/{match_id}/moves",
        headers={"Authorization": f"Bearer {p2_tok}"},
        json={"move": "e7e5", "expected_ply": 1},
    )
    assert mv2.status_code == 200
    assert mv2.json()["ply"] == 2


@pytest.mark.asyncio
async def test_repeated_join_requests_cannot_self_start_or_duplicate(client: httpx.AsyncClient):
    t1 = (await client.post("/api/teams/register", json={"team_name": "SoloTeam"})).json()
    create_res = await client.post("/api/matches", json={"untimed": True})
    match_id = create_res.json()["match"]["match_id"]

    # First join with team_key
    j1 = (await client.post(
        f"/api/matches/{match_id}/join",
        json={"team_key": t1["team_key"], "side": "auto"},
    )).json()
    assert j1["match"]["status"] == "waiting"
    first_side = j1["side"]

    # Repeated join with same team_key and side="random" must NOT claim the second seat
    j_repeat = (await client.post(
        f"/api/matches/{match_id}/join",
        json={"team_key": t1["team_key"], "side": "random"},
    )).json()
    assert j_repeat["side"] == first_side
    assert j_repeat["player_token"] == j1["player_token"]
    assert j_repeat["match"]["status"] == "waiting"

    # Explicit opposite side with same team_key must be rejected
    opposite = "black" if first_side == "white" else "white"
    j_opp = await client.post(
        f"/api/matches/{match_id}/join",
        json={"team_key": t1["team_key"], "side": opposite},
    )
    assert j_opp.status_code == 409
    assert j_opp.json()["code"] == "ALREADY_JOINED"

    # Repeated join using existing player_token in Authorization header must be idempotent
    create_open = (await client.post("/api/matches", json={"untimed": True})).json()
    open_id = create_open["match"]["match_id"]
    anon1 = (await client.post(f"/api/matches/{open_id}/join", json={"player_name": "P1", "side": "white"})).json()
    anon_repeat = (await client.post(
        f"/api/matches/{open_id}/join",
        headers={"Authorization": f"Bearer {anon1['player_token']}"},
        json={"player_name": "P1", "side": "auto"},
    )).json()
    assert anon_repeat["side"] == "white"
    assert anon_repeat["player_token"] == anon1["player_token"]
    assert anon_repeat["match"]["status"] == "waiting"


@pytest.mark.asyncio
async def test_simultaneous_join_requests_handled_safely(client: httpx.AsyncClient):
    create_res = await client.post("/api/matches", json={"clock_start_mode": "first_move"})
    match_id = create_res.json()["match"]["match_id"]

    r1, r2 = await asyncio.gather(
        client.post(f"/api/matches/{match_id}/join", json={"player_name": "P1", "side": "auto"}),
        client.post(f"/api/matches/{match_id}/join", json={"player_name": "P2", "side": "auto"}),
    )
    assert r1.status_code == 200
    assert r2.status_code == 200
    d1, d2 = r1.json(), r2.json()
    assert {d1["side"], d2["side"]} == {"white", "black"}
    final = (await client.get(f"/api/matches/{match_id}")).json()
    assert final["status"] == "active"
    assert final["clock"]["running"] is False  # first_move mode waits for White's first move


def test_websocket_disconnect_before_join_keeps_waiting_and_notifies_both_on_start(tmp_path: Path):
    storage = MatchStorage(tmp_path / "ws_matchmaking.db")
    manager = MatchManager(storage=storage)
    app.state.manager = manager

    try:
        with TestClient(app) as tc:
            created = tc.post("/api/matches", json={"clock_start_mode": "both_joined"}).json()
            match_id = created["match"]["match_id"]

            with tc.websocket_connect(f"/ws/matches/{match_id}") as ws1:
                init1 = ws1.receive_json()
                assert init1["event"] == "match_state"
                assert init1["match"]["status"] == "waiting"

                # Player 1 joins
                j1 = tc.post(f"/api/matches/{match_id}/join", json={"player_name": "P1", "side": "white"}).json()
                assert j1["match"]["status"] == "waiting"
                ev_p1 = ws1.receive_json()
                assert ev_p1["event"] == "player_joined"
                assert ev_p1["match"]["status"] == "waiting"

                # Second client connects and disconnects before joining -> still waiting
                with tc.websocket_connect(f"/ws/matches/{match_id}") as ws_temp:
                    init_temp = ws_temp.receive_json()
                    assert init_temp["match"]["status"] == "waiting"

                state_after_disc = tc.get(f"/api/matches/{match_id}").json()
                assert state_after_disc["status"] == "waiting"
                assert state_after_disc["clock"]["running"] is False

                # Second player connects and joins -> both receive synchronized match_started
                with tc.websocket_connect(f"/ws/matches/{match_id}") as ws2:
                    ws2.receive_json()  # initial match_state
                    j2 = tc.post(f"/api/matches/{match_id}/join", json={"player_name": "P2", "side": "black"}).json()
                    assert j2["match"]["status"] == "active"

                    ws1_join = ws1.receive_json()
                    ws1_start = ws1.receive_json()
                    ws2_join = ws2.receive_json()
                    ws2_start = ws2.receive_json()

                    assert ws1_join["event"] == "player_joined"
                    assert ws2_join["event"] == "player_joined"
                    assert ws1_start["event"] == "match_started"
                    assert ws2_start["event"] == "match_started"
                    assert ws1_start["match"]["status"] == "active"
                    assert ws2_start["match"]["status"] == "active"
                    assert ws1_start["match"]["fen"] == ws2_start["match"]["fen"]
                    assert ws1_start["match"]["white"]["name"] == "P1"
                    assert ws2_start["match"]["black"]["name"] == "P2"
    finally:
        manager.shutdown()
