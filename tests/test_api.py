"""End-to-end API tests for Matchup session management, rules, and timers."""

import asyncio
from pathlib import Path

import httpx
import pytest
import pytest_asyncio

from app.main import app
from app.manager import MatchManager
from app.storage import MatchStorage


@pytest_asyncio.fixture
async def client(tmp_path: Path):
    storage = MatchStorage(tmp_path / "test_matches.db")
    manager = MatchManager(storage=storage)
    app.state.manager = manager
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    manager.shutdown()


@pytest.mark.asyncio
async def test_health_and_ui_routes(client: httpx.AsyncClient):
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    r_ui = await client.get("/")
    assert r_ui.status_code == 200
    assert "ChessPad" in r_ui.text

    r_admin = await client.get("/admin")
    assert r_admin.status_code == 200
    assert "Organizer Admin" in r_admin.text

    r_verify = await client.post("/api/admin/verify")
    assert r_verify.status_code == 200
    assert r_verify.json()["authorized"] is True

    r_skill = await client.get("/SKILL.md")
    assert r_skill.status_code == 200
    assert "chesspad-matchup" in r_skill.text

    r_llms = await client.get("/llms.txt")
    assert r_llms.status_code == 200
    assert "https://chesspad.onrender.com" in r_llms.text


@pytest.mark.asyncio
async def test_create_join_and_fools_mate_flow(client: httpx.AsyncClient):
    # Create match with open Black seat
    create_res = await client.post(
        "/api/matches",
        json={
            "white_name": "Bot-White",
            "initial_ms": 60_000,
            "increment_ms": 1_000,
            "clock_start_mode": "first_move",
        },
    )
    assert create_res.status_code == 201
    data = create_res.json()
    match_id = data["match"]["match_id"]
    w_tok = data["white_token"]
    assert data["black_token"] is None
    assert data["match"]["status"] == "waiting"

    # Join as Black
    join_res = await client.post(
        f"/api/matches/{match_id}/join",
        json={"player_name": "Bot-Black", "side": "black"},
    )
    assert join_res.status_code == 200
    b_tok = join_res.json()["player_token"]
    assert join_res.json()["match"]["status"] == "active"

    # Unauthorized move should fail with 401
    bad_auth = await client.post(f"/api/matches/{match_id}/moves", json={"move": "e2e4"})
    assert bad_auth.status_code == 401

    # Wrong turn should fail with 409 NOT_YOUR_TURN
    wrong_turn = await client.post(
        f"/api/matches/{match_id}/moves",
        headers={"Authorization": f"Bearer {b_tok}"},
        json={"move": "e7e5"},
    )
    assert wrong_turn.status_code == 409
    assert wrong_turn.json()["code"] == "NOT_YOUR_TURN"

    # Play Fool's Mate with expected_ply checks
    for ply, (tok, mv) in enumerate([(w_tok, "f2f3"), (b_tok, "e7e5"), (w_tok, "g2g4"), (b_tok, "Qh4")]):
        res = await client.post(
            f"/api/matches/{match_id}/moves",
            headers={"Authorization": f"Bearer {tok}"},
            json={"move": mv, "expected_ply": ply},
        )
        assert res.status_code == 200

    final = res.json()
    assert final["status"] == "completed"
    assert final["result"] == "0-1"
    assert final["termination"] == "checkmate"
    assert len(final["moves"]) == 4

    # PGN export
    pgn_res = await client.get(f"/api/matches/{match_id}/pgn")
    assert pgn_res.status_code == 200
    assert "Qh4#" in pgn_res.text


@pytest.mark.asyncio
async def test_draw_offer_and_long_poll(client: httpx.AsyncClient):
    create_res = await client.post(
        "/api/matches",
        json={"white_name": "A", "black_name": "B", "untimed": True},
    )
    data = create_res.json()
    match_id = data["match"]["match_id"]
    w_tok = data["white_token"]
    b_tok = data["black_token"]

    # Long-poll in background while White plays e2e4
    async def play_delayed():
        await asyncio.sleep(0.05)
        await client.post(
            f"/api/matches/{match_id}/moves",
            headers={"Authorization": f"Bearer {w_tok}"},
            json={"move": "e2e4"},
        )

    task = asyncio.create_task(play_delayed())
    wait_res = await client.get(f"/api/matches/{match_id}/wait?since_ply=0&timeout=2")
    await task
    assert wait_res.status_code == 200
    assert wait_res.json()["ply"] == 1

    # Offer and accept draw with equal capture points -> starts 60+0 blitz tiebreak (never finalizes a draw)
    offer = await client.post(f"/api/matches/{match_id}/draw/offer", headers={"Authorization": f"Bearer {w_tok}"})
    assert offer.json()["draw_offered_by"] == "white"

    accept = await client.post(f"/api/matches/{match_id}/draw/offer", headers={"Authorization": f"Bearer {b_tok}"})
    accept_data = accept.json()
    assert accept_data["status"] == "active"
    assert accept_data["result"] == "*"
    assert accept_data["tiebreak_match_id"] is not None

    tb_state = (await client.get(f"/api/matches/{accept_data['tiebreak_match_id']}")).json()
    assert tb_state["clock"]["initial_ms"] == 60_000
    assert tb_state["clock"]["increment_ms"] == 0
    assert tb_state["clock"]["untimed"] is False
    assert (await client.get("/api/results")).json() == []


@pytest.mark.asyncio
async def test_timeout_insufficient_material_is_draw(client: httpx.AsyncClient):
    # White has K+N, Black has K. White runs out of time -> FIDE draw!
    create_res = await client.post(
        "/api/matches",
        json={
            "white_name": "W",
            "black_name": "B",
            "initial_ms": 1000,
            "increment_ms": 0,
            "clock_start_mode": "both_joined",
            "start_fen": "4k3/8/8/8/8/8/8/4K1N1 w - - 0 1",
        },
    )
    data = create_res.json()
    match_id = data["match"]["match_id"]
    # Fast-forward clock in test to verify FIDE insufficient material rule on flag triggers blitz tiebreak when capture points tie
    session = app.state.manager.sessions[match_id]
    session.clock.white_ms = 20
    await asyncio.sleep(0.06)
    state = (await client.get(f"/api/matches/{match_id}")).json()
    assert state["status"] == "active"
    assert state["result"] == "*"
    assert state["tiebreak_match_id"] is not None
    tb_state = (await client.get(f"/api/matches/{state['tiebreak_match_id']}")).json()
    assert tb_state["clock"]["initial_ms"] == 60_000
    assert tb_state["clock"]["increment_ms"] == 0
    assert tb_state["clock"]["untimed"] is False
    assert (await client.get("/api/results")).json() == []


@pytest.mark.asyncio
async def test_competition_results_standings_and_csv(client: httpx.AsyncClient):
    c1 = (await client.post(
        "/api/matches",
        json={"white_name": "AlphaBot", "black_name": "BetaBot", "untimed": True, "metadata": {"round": "Final"}},
    )).json()
    mid = c1["match"]["match_id"]
    w_tok = c1["white_token"]
    b_tok = c1["black_token"]

    # BetaBot resigns -> AlphaBot wins
    await client.post(f"/api/matches/{mid}/resign", headers={"Authorization": f"Bearer {b_tok}"})

    results = (await client.get("/api/results?round=Final")).json()
    assert len(results) == 1
    assert results[0]["winner_name"] == "AlphaBot"
    assert results[0]["round"] == "Final"

    standings = (await client.get("/api/standings")).json()
    assert standings[0]["player_name"] == "AlphaBot"
    assert standings[0]["points"] == 1.0
    assert standings[1]["player_name"] == "BetaBot"
    assert standings[1]["points"] == 0.0

    csv_res = await client.get("/api/results/export")
    assert csv_res.status_code == 200
    assert "AlphaBot" in csv_res.text
    assert "matchoff_results.csv" in csv_res.headers.get("content-disposition", "")

    # Verify board_ascii and legal_moves_san for LLM agents
    state_res = (await client.get(f"/api/matches/{mid}")).json()
    assert "board_ascii" in state_res and "K" in state_res["board_ascii"]
    assert isinstance(state_res["legal_moves_san"], list)

    # Clear all test data
    bad_clear = await client.delete("/api/matches")
    assert bad_clear.status_code == 400
    clear_res = await client.delete("/api/matches?confirm=true")
    assert clear_res.status_code == 200
    assert clear_res.json()["cleared"] == 1
    assert (await client.get("/api/matches")).json() == []
    assert (await client.get("/api/standings")).json() == []


@pytest.mark.asyncio
async def test_memorable_passcodes_lookup_and_admin_sheet(client: httpx.AsyncClient):
    # Create Human vs Agent match with custom memorable passcodes
    created = (await client.post(
        "/api/matches",
        json={
            "white_name": "Agent-One",
            "white_type": "agent",
            "white_passcode": "alpha-101",
            "black_type": "human",
            "black_passcode": "human-202",
            "untimed": True,
            "metadata": {"round": "Semifinal"},
        },
    )).json()
    mid = created["match"]["match_id"]
    assert created["white_passcode"] == "alpha-101"
    assert created["black_passcode"] == "human-202"

    # Lookup by passcode
    lk = (await client.get("/api/lookup?code=human-202")).json()
    assert lk["match_id"] == mid
    assert lk["side"] == "black"

    # Joining without passcode fails on locked seat
    bad_join = await client.post(f"/api/matches/{mid}/join", json={"player_name": "Intruder", "side": "black"})
    assert bad_join.status_code == 401

    # Joining with passcode succeeds
    good_join = (await client.post(
        f"/api/matches/{mid}/join",
        json={"player_name": "DeepHuman", "passcode": "human-202", "side": "auto"},
    )).json()
    assert good_join["side"] == "black"
    assert good_join["match"]["status"] == "active"

    # Agent can use memorable passcode directly as Bearer token!
    mv = await client.post(
        f"/api/matches/{mid}/moves",
        headers={"Authorization": "Bearer alpha-101"},
        json={"move": "e2e4", "expected_ply": 0},
    )
    assert mv.status_code == 200
    assert mv.json()["ply"] == 1

    # Admin credentials sheet includes passcodes
    admin_list = (await client.get("/api/admin/matches")).json()
    assert len(admin_list) == 1
    assert admin_list[0]["white_passcode"] == "alpha-101"
    assert admin_list[0]["black_passcode"] == "human-202"


@pytest.mark.asyncio
async def test_team_registration_strict_auth_and_hf_sync(client: httpx.AsyncClient):
    # Track HF dataset uploads via a lightweight fake sync object
    uploads: list[tuple[str, str]] = []

    class FakeHFSync:
        enabled = True
        repo_id = "ieee-cs-nu/chesspad_dataset"

        async def upload_teams(self, teams):
            uploads.append(("teams", str(len(teams))))

        async def upload_completed_match(self, match_id, match_state, pgn_str, all_results):
            uploads.append(("match", match_id))

        def download_json_sync(self, filename):
            return None

    app.state.manager.hf_sync = FakeHFSync()

    # Register two teams
    t1 = (await client.post("/api/teams/register", json={"team_name": "Nirma Knights"})).json()
    t2 = (await client.post("/api/teams/register", json={"team_name": "Alpha Pawns"})).json()
    assert t1["team_id"] == "nirma-knights"
    assert t1["team_key"].startswith("cp_")

    # Duplicate team name rejected
    dup = await client.post("/api/teams/register", json={"team_name": "nirma knights"})
    assert dup.status_code == 409

    # Verify team_key
    ver = await client.post("/api/teams/verify", json={"team_key": t1["team_key"]})
    assert ver.status_code == 200
    assert ver.json()["team_id"] == "nirma-knights"

    # Create match assigning team 1 as White and leaving Black open
    created = (await client.post(
        "/api/matches",
        json={"white_team_id": t1["team_id"], "untimed": True},
    )).json()
    mid = created["match"]["match_id"]

    # Team 2 claims open Black seat using its team_key
    joined = await client.post(
        f"/api/matches/{mid}/join",
        json={"side": "black", "team_key": t2["team_key"]},
    )
    assert joined.status_code == 200
    assert joined.json()["match"]["black"]["name"] == "Alpha Pawns"
    assert joined.json()["match"]["status"] == "waiting"
    white_join = await client.post(
        f"/api/matches/{mid}/join", json={"side": "white", "team_key": t1["team_key"]}
    )
    assert white_join.status_code == 200
    assert white_join.json()["match"]["status"] == "active"

    # Team 2 CANNOT move on White's turn
    bad_mv = await client.post(
        f"/api/matches/{mid}/moves",
        headers={"Authorization": f"Bearer {t2['team_key']}"},
        json={"move": "e2e4"},
    )
    assert bad_mv.status_code == 409

    # Team 1 moves with its team_key
    ok_mv = await client.post(
        f"/api/matches/{mid}/moves",
        headers={"Authorization": f"Bearer {t1['team_key']}"},
        json={"move": "e2e4", "expected_ply": 0},
    )
    assert ok_mv.status_code == 200

    # Team 2 resigns -> triggers HF dataset upload
    resign = await client.post(
        f"/api/matches/{mid}/resign",
        headers={"Authorization": f"Bearer {t2['team_key']}"},
    )
    assert resign.status_code == 200
    assert resign.json()["winner"] == "white"
    results = (await client.get("/api/results")).json()
    assert results[0]["winner_name"] == "Nirma Knights"
    await asyncio.sleep(0.05)
    assert ("match", mid) in uploads

    # Team profile returns stats & match history
    prof = (await client.get(f"/api/teams/{t1['team_id']}/matches")).json()
    assert prof["stats"]["wins"] == 1
    assert len(prof["completed_matches"]) == 1
    assert prof["completed_matches"][0]["match_id"] == mid


@pytest.mark.asyncio
async def test_soft_delete_knockout_scoring_and_key_rotation(client: httpx.AsyncClient):
    # Register 3 teams via Admin
    t1 = (await client.post("/api/admin/teams", json={"team_name": "Team One"})).json()
    t2 = (await client.post("/api/admin/teams", json={"team_name": "Team Two"})).json()
    t3 = (await client.post("/api/admin/teams", json={"team_name": "Team Three"})).json()

    # Rotate key for Team One -> old key invalid, new key valid
    rot = (await client.post(f"/api/admin/teams/{t1['team_id']}/rotate-key")).json()
    assert rot["team_key"] != t1["team_key"]
    assert (await client.post("/api/teams/verify", json={"team_key": t1["team_key"]})).status_code == 401
    assert (await client.post("/api/teams/verify", json={"team_key": rot["team_key"]})).status_code == 200

    # Custom pointing scheme (3 / 1 / 0)
    sc = await client.put("/api/admin/scoring", json={"win_points": 3.0, "draw_points": 1.0, "loss_points": 0.0})
    assert sc.status_code == 200
    assert sc.json()["win_points"] == 3.0

    # Knockout round with 3 teams -> 1 match + 1 bye
    ko = (await client.post(
        "/api/admin/knockout",
        json={"team_ids": [t1["team_id"], t2["team_id"], t3["team_id"]], "round_name": "SF", "shuffle": False},
    )).json()
    assert len(ko["matches_created"]) == 1
    assert ko["bye_team_id"] == t3["team_id"]

    mid = ko["matches_created"][0]
    for team_key in (rot["team_key"], t2["team_key"]):
        joined = await client.post(f"/api/matches/{mid}/join", json={"team_key": team_key})
        assert joined.status_code == 200
    # Team Two resigns -> Team One gets 3.0 points
    resigned = await client.post(f"/api/matches/{mid}/resign", headers={"Authorization": f"Bearer {t2['team_key']}"})
    assert resigned.status_code == 200
    standings = (await client.get("/api/standings")).json()
    assert standings[0]["player_name"] == "Team One"
    assert standings[0]["points"] == 3.0
    assert standings[0]["win_rate"] == 100.0

    # Soft delete match -> hidden from public, visible in admin, restorable
    await client.delete(f"/api/matches/{mid}")
    assert (await client.get("/api/matches")).json() == []
    admin_list = (await client.get("/api/admin/matches?include_deleted=true")).json()
    assert any(m["match_id"] == mid and m["is_deleted"] is True for m in admin_list)

    await client.post(f"/api/admin/matches/{mid}/restore")
    assert len((await client.get("/api/matches")).json()) == 1
