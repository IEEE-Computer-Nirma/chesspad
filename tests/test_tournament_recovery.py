"""Restart active games and carry knockout byes through the durable bracket."""

import asyncio
from pathlib import Path

import httpx
import pytest

from app.clock import ChessClock
from app.main import app
from app.manager import MatchManager
from app.models import ClockStartMode, CreateMatchRequest, MatchStatus
from app.storage import MatchStorage


def new_manager(path: Path) -> MatchManager:
    return MatchManager(storage=MatchStorage(path))


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [ClockStartMode.FIRST_MOVE, ClockStartMode.BOTH_JOINED])
async def test_running_clock_resumes_saved_balance_and_turn(tmp_path, monkeypatch, mode):
    now = [100.0]
    monkeypatch.setattr(ChessClock, "_now_sec", staticmethod(lambda: now[0]))
    path = tmp_path / "clock.db"
    manager = new_manager(path)
    created = await manager.create_match(CreateMatchRequest(
        white_name="White", black_name="Black", initial_ms=60_000,
        increment_ms=500, clock_start_mode=mode,
    ))
    mid = created.match.match_id
    now[0] += 1
    await manager.submit_move(mid, created.white_token, "e2e4", expected_ply=0)
    now[0] += 2
    before = manager.sessions[mid].clock.snapshot()
    assert before.running and before.active_side == "black"
    assert before.black_ms == 58_000
    manager.shutdown()

    # A graceful shutdown checkpoints the clock, even if no player moves before shutdown.
    now[0] += 120
    restored = new_manager(path)
    try:
        restored.load_from_storage()
        session = restored.sessions[mid]
        clock = session.clock.snapshot()
        assert session.engine.ply == 1
        assert clock.running and clock.active_side == "black" and session.timeout_task is not None
        assert (clock.white_ms, clock.black_ms) == (before.white_ms, before.black_ms)

        now[0] += 1
        moved = await restored.submit_move(mid, created.black_token, "e7e5", expected_ply=1)
        assert moved.clock.black_ms == 57_500
        assert moved.clock.active_side == "white"
        assert moved.clock.white_ms == before.white_ms
    finally:
        restored.shutdown()


@pytest.mark.asyncio
async def test_restored_waiting_idle_completed_archived_and_untimed_clocks(tmp_path):
    path = tmp_path / "idle.db"
    manager = new_manager(path)
    waiting = await manager.create_match(CreateMatchRequest(white_name="White", clock_start_mode="both_joined"))
    idle = await manager.create_match(CreateMatchRequest(
        white_name="White", black_name="Black", clock_start_mode="first_move",
        start_fen="rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 10",
    ))
    untimed = await manager.create_match(CreateMatchRequest(white_name="White", black_name="Black", untimed=True))
    completed = await manager.create_match(CreateMatchRequest(white_name="White", black_name="Black",
                                                               clock_start_mode="both_joined"))
    await manager.resign(completed.match.match_id, completed.black_token)
    archived = await manager.create_match(CreateMatchRequest(white_name="White", black_name="Black",
                                                              clock_start_mode="both_joined"))
    await manager.delete_match(archived.match.match_id, archived.admin_token)
    manager.shutdown()

    restored = new_manager(path)
    try:
        restored.load_from_storage()
        for match in (waiting, idle, untimed, completed, archived):
            session = restored.sessions[match.match.match_id]
            assert not session.clock.running
            assert session.timeout_task is None
        # A custom FEN can have a nonzero ply despite no played moves.
        resumed = await restored.submit_move(idle.match.match_id, idle.white_token, "e2e4",
                                            expected_ply=idle.match.ply)
        assert resumed.clock.running and resumed.clock.active_side == "black"
    finally:
        restored.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["first_move", "both_joined"])
async def test_only_linked_blitz_clock_can_resume(tmp_path, mode):
    path = tmp_path / "blitz.db"
    manager = new_manager(path)
    created = await manager.create_match(CreateMatchRequest(
        white_name="White", black_name="Black", clock_start_mode=mode,
        start_fen="7k/5Q2/6K1/8/8/8/8/8 w - - 0 1",
    ))
    mid = created.match.match_id
    drawn = await manager.submit_move(mid, created.white_token, "f7e6", expected_ply=0)
    child = drawn.tiebreak_match_id
    assert child is not None
    manager.shutdown()

    restored = new_manager(path)
    try:
        restored.load_from_storage()
        root = restored.sessions[mid]
        blitz = restored.sessions[child]
        assert root.status == MatchStatus.ACTIVE and not root.clock.running and root.timeout_task is None
        assert blitz.parent_match_id == mid and blitz.status == MatchStatus.ACTIVE
        assert blitz.clock.running == (mode == "both_joined")
        if mode == "first_move":
            first = await restored.submit_move(child, created.white_token, "e2e4", expected_ply=0)
            assert first.clock.running and first.clock.active_side == "black"
        else:
            assert blitz.clock.active_side == "white" and blitz.timeout_task is not None
    finally:
        restored.shutdown()


@pytest.mark.asyncio
async def test_restored_clock_can_flag_without_another_request(tmp_path):
    path = tmp_path / "flag.db"
    manager = new_manager(path)
    created = await manager.create_match(CreateMatchRequest(white_name="White", black_name="Black"))
    mid = created.match.match_id
    await manager.submit_move(mid, created.white_token, "e2e4", expected_ply=0)
    manager.sessions[mid].clock.black_ms = 30
    manager.shutdown()

    restored = new_manager(path)
    try:
        restored.load_from_storage()
        session = restored.sessions[mid]
        async def wait_for_flag():
            while session.status == MatchStatus.ACTIVE:
                await asyncio.sleep(0.01)
        await asyncio.wait_for(wait_for_flag(), timeout=1)
        assert session.status == MatchStatus.COMPLETED and session.winner == "white"
        assert session.termination.value == "timeout"
        assert session.clock.black_ms == 0 and not session.clock.running
        assert session.timeout_task is None
    finally:
        restored.shutdown()


@pytest.mark.asyncio
async def test_older_active_match_is_restored_beyond_recent_history(tmp_path):
    path = tmp_path / "history.db"
    manager = new_manager(path)
    oldest = await manager.create_match(CreateMatchRequest(white_name="White", black_name="Black",
                                                             clock_start_mode="both_joined"))
    for _ in range(201):
        await manager.create_match(CreateMatchRequest(untimed=True))
    manager.shutdown()

    restored = new_manager(path)
    try:
        restored.load_from_storage()
        assert len(restored.sessions) == 202
        assert restored.sessions[oldest.match.match_id].clock.running
    finally:
        restored.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("team_count", [3, 5, 6, 8])
async def test_knockout_byes_survive_restart_and_all_rounds(tmp_path, team_count):
    path = tmp_path / "bracket.db"
    manager = new_manager(path)
    app.state.manager = manager
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        teams = {}
        for i in range(team_count):
            response = await client.post("/api/teams/register", json={"team_name": f"Team {i}"})
            assert response.status_code == 201
            team = response.json()
            teams[team["team_id"]] = team["team_key"]
        expected = set(teams)
        response = await client.post("/api/admin/knockout", json={
            "team_ids": list(teams), "round_name": "R1", "shuffle": False, "untimed": True,
        })
        assert response.status_code == 200
        current = response.json()
        round_no = 1
        previous_bye = None
        completed_count = 0
        try:
            while True:
                participants = []
                winners = []
                for mid in current["matches_created"]:
                    state = (await client.get(f"/api/matches/{mid}")).json()
                    assert state["metadata"]["bye_team_id"] == current["bye_team_id"]
                    participants.extend((state["white"]["team_id"], state["black"]["team_id"]))
                bye = current["bye_team_id"]
                assert (bye is not None) == (len(expected) % 2 == 1)
                if previous_bye:
                    assert previous_bye in participants
                if bye:
                    participants.append(bye)
                    winners.append(bye)
                assert len(participants) == len(set(participants))
                assert set(participants) == expected
                payload = {"from_round": f"R{round_no}", "to_round": f"R{round_no+1}", "untimed": True}
                premature = await client.post("/api/admin/knockout/advance", json=payload)
                assert premature.status_code == 409 and premature.json()["code"] == "ROUND_INCOMPLETE"
                for mid in current["matches_created"]:
                    session = manager.sessions[mid]
                    for side, team_id in (("white", session.white_team_id), ("black", session.black_team_id)):
                        joined = await client.post(f"/api/matches/{mid}/join", json={"side": side, "team_key": teams[team_id]})
                        assert joined.status_code == 200
                    winner = await client.post(f"/api/matches/{mid}/resign",
                                               headers={"Authorization": f"Bearer {teams[session.black_team_id]}"})
                    assert winner.status_code == 200
                    winners.append(session.white_team_id)
                    completed_count += 1
                assert len((await client.get("/api/results")).json()) == completed_count
                if len(winners) == 1:
                    assert completed_count == team_count - 1
                    break
                # Reload the SQLite-backed manager before advancing every round.
                manager.shutdown()
                manager = new_manager(path)
                manager.load_from_storage()
                app.state.manager = manager
                response = await client.post("/api/admin/knockout/advance", json=payload)
                assert response.status_code == 200, response.text
                current = response.json()
                duplicate = await client.post("/api/admin/knockout/advance", json=payload)
                assert duplicate.status_code == 409 and duplicate.json()["code"] == "ROUND_EXISTS"
                expected = set(winners)
                previous_bye = bye
                round_no += 1
        finally:
            manager.shutdown()
