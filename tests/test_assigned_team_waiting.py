import httpx
import pytest

from app.main import app
from app.manager import MatchManager
from app.storage import MatchStorage


@pytest.mark.asyncio
@pytest.mark.parametrize("first_side", ["white", "black"])
@pytest.mark.parametrize("clock_start_mode", ["first_move", "both_joined"])
async def test_assigned_teams_wait_for_both_authenticated_joins(tmp_path, first_side, clock_start_mode):
    storage = MatchStorage(tmp_path / "waiting.db")
    manager = MatchManager(storage=storage)
    app.state.manager = manager
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            teams = {}
            for side in ("white", "black"):
                response = await client.post("/api/teams/register", json={"team_name": side + " Team"})
                assert response.status_code == 201
                teams[side] = response.json()

            response = await client.post("/api/matches", json={
                "white_team_id": teams["white"]["team_id"],
                "black_team_id": teams["black"]["team_id"],
                "is_public_join": True,
                "initial_ms": 60000,
                "clock_start_mode": clock_start_mode,
            })
            assert response.status_code == 201
            created = response.json()
            state = created["match"]
            mid = state["match_id"]
            assert state["status"] == "waiting"
            assert not state["clock"]["running"]
            for side in ("white", "black"):
                assert state[side]["team_id"] == teams[side]["team_id"]
                assert state[side]["seat_type"] == "agent"
                assert not state[side]["joined"]
                assert created[side + "_token"] is None
                assert (await client.post(f"/api/matches/{mid}/join", json={"side": side})).status_code == 401
            assert (await client.post(f"/api/matches/{mid}/join", json={"side": "auto"})).status_code == 401

            second_side = "black" if first_side == "white" else "white"
            first_key = teams[first_side]["team_key"]
            joined = await client.post(f"/api/matches/{mid}/join", json={"side": first_side, "team_key": first_key})
            assert joined.status_code == 200
            waiting = joined.json()["match"]
            assert waiting["status"] == "waiting"
            assert waiting[first_side]["joined"]
            assert not waiting[second_side]["joined"]
            assert not waiting["clock"]["running"]
            assert waiting["clock"]["white_ms"] == waiting["clock"]["black_ms"] == 60000

            repeat = await client.post(f"/api/matches/{mid}/join", json={"team_key": first_key})
            assert repeat.status_code == 200
            assert repeat.json()["player_token"] == joined.json()["player_token"]
            assert repeat.json()["match"]["status"] == "waiting"
            early_move = await client.post(f"/api/matches/{mid}/moves", json={"move": "e2e4"},
                                           headers={"Authorization": f"Bearer {teams['white']['team_key']}"})
            assert early_move.status_code == 409
            assert early_move.json()["code"] == "MATCH_NOT_STARTED"

            # The first team's connection survives a server restart.
            manager.shutdown()
            manager = MatchManager(storage=MatchStorage(tmp_path / "waiting.db"))
            manager.load_from_storage()
            app.state.manager = manager
            recovered = (await client.get(f"/api/matches/{mid}")).json()
            assert recovered["status"] == "waiting"
            assert recovered[first_side]["joined"]
            assert not recovered[second_side]["joined"]
            assert not recovered["clock"]["running"]

            second = await client.post(f"/api/matches/{mid}/join", json={
                "side": second_side, "team_key": teams[second_side]["team_key"]
            })
            assert second.status_code == 200
            active = second.json()["match"]
            assert active["status"] == "active"
            assert active["white"]["joined"] and active["black"]["joined"]
            assert active["clock"]["running"] is (clock_start_mode == "both_joined")
            move = await client.post(f"/api/matches/{mid}/moves",
                                     json={"move": "e2e4", "expected_ply": 0},
                                     headers={"Authorization": f"Bearer {teams['white']['team_key']}"})
            assert move.status_code == 200
            assert move.json()["ply"] == 1
            assert move.json()["clock"]["running"]
    finally:
        manager.shutdown()
