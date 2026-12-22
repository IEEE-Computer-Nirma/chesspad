import asyncio
from dataclasses import replace
import hashlib
import re
from unittest.mock import patch

import httpx
import pytest
from app import main, manager as manager_module
from app.main import AuthFailureLimiter, app
from app.manager import MatchManager
from app.storage import MatchStorage


def test_strong_keys_rotation_and_legacy_rejection(tmp_path):
    async def run():
        manager = MatchManager(storage=MatchStorage(tmp_path / "security.sqlite"))
        try:
            team = await manager.register_team("Security Team")
            assert re.fullmatch(r"cp_security_team_[a-f0-9]{32}", team.team_key)
            assert manager.verify_team_key(team.team_key).team_id == team.team_id
            rotated = await manager.rotate_team_key(team.team_id)
            assert re.fullmatch(r"cp_security_team_[a-f0-9]{32}", rotated.team_key)
            assert rotated.team_key != team.team_key
            assert manager.resolve_team_by_key(team.team_key) is None
            assert manager.verify_team_key(rotated.team_key).team_id == team.team_id
            # Simulate a previously-issued key still present in the credential index.
            legacy = "cp_security_team_123abc"
            manager.teams_by_key_hash[hashlib.sha256(legacy.encode()).hexdigest()] = team.team_id
            with patch.object(manager_module, "settings", replace(manager_module.settings, competition_security=False)):
                assert manager.verify_team_key(legacy).team_id == team.team_id
            with patch.object(manager_module, "settings", replace(manager_module.settings, competition_security=True)):
                assert manager.resolve_team_by_key(legacy) is None
                assert manager.verify_team_key(rotated.team_key).team_id == team.team_id
        finally:
            manager.shutdown()
    asyncio.run(run())


def test_competition_security_requires_admin_key():
    async def run():
        with patch.object(main, "settings", replace(main.settings, competition_security=True, admin_api_key="")):
            with pytest.raises(RuntimeError, match="ADMIN_API_KEY"):
                async with main.lifespan(app):
                    pass
    asyncio.run(run())


def test_auth_failure_limit_and_recovery(tmp_path):
    async def run():
        manager = MatchManager(storage=MatchStorage(tmp_path / "limit.sqlite"))
        app.state.manager = manager
        team = await manager.register_team("Limit Team")
        now = [100.0]
        limiter = AuthFailureLimiter(limit=3, window=10, clock=lambda: now[0])
        try:
            with patch.object(main, "auth_failures", limiter):
                transport = httpx.ASGITransport(app=app, client=("192.0.2.1", 1234))
                async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                    created = await client.post("/api/matches", json={"white_team_id": team.team_id,
                                                                      "black_name": "Other Bot"})
                    assert created.status_code == 201
                    match = created.json()
                    mid = match["match"]["match_id"]
                    joined = await client.post(f"/api/matches/{mid}/join",
                                               json={"side": "white", "team_key": team.team_key})
                    assert joined.status_code == 200
                    player_token = joined.json()["player_token"]
                    for _ in range(3):
                        res = await client.post("/api/teams/verify", json={"team_key": "invalid"})
                        assert res.status_code == 401
                    res = await client.post("/api/teams/verify", json={"team_key": team.team_key})
                    assert res.status_code == 429 and res.headers["Retry-After"] == "10"
                    assert (await client.get("/health")).status_code == 200
                    # A participant already connected on the same network can still play.
                    move = await client.post(f"/api/matches/{mid}/moves", json={"move": "e2e4", "expected_ply": 0},
                                             headers={"Authorization": f"Bearer {player_token}"})
                    assert move.status_code == 200
                    now[0] += 10
                    assert (await client.post("/api/teams/verify", json={"team_key": team.team_key})).status_code == 200
        finally:
            manager.shutdown()
    asyncio.run(run())
