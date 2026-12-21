"""Focused tests for head-to-head result determination with Capture Points and blitz tiebreaks."""

import asyncio
import csv
import io
from pathlib import Path

import httpx

from app.main import app
from app.manager import MatchManager
from app.storage import MatchStorage


def test_decisive_main_game_ignores_capture_points(tmp_path: Path):
    async def _run() -> None:
        storage = MatchStorage(tmp_path / "decisive_main.db")
        manager = MatchManager(storage=storage)
        app.state.manager = manager

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            created = (
                await client.post(
                    "/api/matches",
                    json={
                        "white_name": "WhiteBot",
                        "black_name": "BlackBot",
                        "untimed": True,
                        "start_fen": "4r1k1/8/8/8/3q4/8/5PPP/3Q3K w - - 0 1",
                    },
                )
            ).json()
            mid = created["match"]["match_id"]
            w_tok = created["white_token"]
            b_tok = created["black_token"]

            # White captures Black Queen (+9 White)
            r1 = await client.post(
                f"/api/matches/{mid}/moves",
                headers={"Authorization": f"Bearer {w_tok}"},
                json={"move": "d1d4"},
            )
            assert r1.status_code == 200
            assert r1.json()["capture_points"] == {"white": 9, "black": 0}

            # Black checkmates White immediately -> Black wins despite 0 vs 9 capture points
            r2 = await client.post(
                f"/api/matches/{mid}/moves",
                headers={"Authorization": f"Bearer {b_tok}"},
                json={"move": "e8e1"},
            )
            assert r2.status_code == 200
            data = r2.json()
            assert data["status"] == "completed"
            assert data["winner"] == "black"
            assert data["result"] == "0-1"
            assert data["termination"] == "checkmate"
            assert data["ply"] == 2
            assert data["tiebreak_match_id"] is None

            results = (await client.get("/api/results")).json()
            assert len(results) == 1
            assert results[0]["winner"] == "black"
            assert results[0]["winner_name"] == "BlackBot"
            assert results[0]["result"] == "0-1"
            assert results[0]["termination"] == "checkmate"
            assert results[0]["ply"] == 2

        manager.shutdown()

    asyncio.run(_run())


def test_drawn_main_game_awarded_by_capture_points(tmp_path: Path):
    async def _run() -> None:
        storage = MatchStorage(tmp_path / "cp_tiebreak.db")
        manager = MatchManager(storage=storage)
        app.state.manager = manager

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Stalemate with White ahead in capture points (+1 White)
            c1 = (
                await client.post(
                    "/api/matches",
                    json={
                        "white_name": "Alpha",
                        "black_name": "Beta",
                        "untimed": True,
                        "start_fen": "7k/5K2/6p1/6Q1/8/8/8/8 w - - 0 1",
                    },
                )
            ).json()
            m1 = c1["match"]["match_id"]
            r1 = await client.post(
                f"/api/matches/{m1}/moves",
                headers={"Authorization": f"Bearer {c1['white_token']}"},
                json={"move": "g5g6"},
            )
            assert r1.status_code == 200
            d1 = r1.json()
            assert d1["status"] == "completed"
            assert d1["winner"] == "white"
            assert d1["result"] == "1-0"
            assert d1["termination"] == "capture_points"
            assert d1["ply"] == 1
            assert d1["capture_points"] == {"white": 1, "black": 0}

            # 2. Draw agreement with Black ahead in capture points (+3 Black vs +1 White)
            c3 = (
                await client.post(
                    "/api/matches",
                    json={
                        "white_name": "Eta",
                        "black_name": "Theta",
                        "untimed": True,
                        "start_fen": "4k3/8/8/3p1r2/4P3/5N2/8/4K3 w - - 0 1",
                    },
                )
            ).json()
            m3 = c3["match"]["match_id"]
            await client.post(
                f"/api/matches/{m3}/moves",
                headers={"Authorization": f"Bearer {c3['white_token']}"},
                json={"move": "e4d5"},  # +1 White
            )
            await client.post(
                f"/api/matches/{m3}/moves",
                headers={"Authorization": f"Bearer {c3['black_token']}"},
                json={"move": "f5f3"},  # +3 Black
            )
            await client.post(
                f"/api/matches/{m3}/draw/offer",
                headers={"Authorization": f"Bearer {c3['white_token']}"},
            )
            accepted = (
                await client.post(
                    f"/api/matches/{m3}/draw/offer",
                    headers={"Authorization": f"Bearer {c3['black_token']}"},
                )
            ).json()
            assert accepted["status"] == "completed"
            assert accepted["winner"] == "black"
            assert accepted["result"] == "0-1"
            assert accepted["termination"] == "capture_points"
            assert accepted["ply"] == 2
            assert accepted["capture_points"] == {"white": 1, "black": 3}

            # 3. Timeout with insufficient material for opponent, decided by White's capture points (+1 White vs 0 Black)
            c4 = (
                await client.post(
                    "/api/matches",
                    json={
                        "white_name": "Iota",
                        "black_name": "Kappa",
                        "initial_ms": 5000,
                        "increment_ms": 0,
                        "clock_start_mode": "both_joined",
                        "start_fen": "4k3/8/8/3p4/5N2/8/8/4K3 w - - 0 1",
                    },
                )
            ).json()
            m4 = c4["match"]["match_id"]
            await client.post(
                f"/api/matches/{m4}/moves",
                headers={"Authorization": f"Bearer {c4['white_token']}"},
                json={"move": "f4d5"},  # +1 White; White now has only K+N (insufficient material)
            )
            manager.sessions[m4].clock.black_ms = 20
            await asyncio.sleep(0.06)
            d4 = (await client.get(f"/api/matches/{m4}")).json()
            assert d4["status"] == "completed"
            assert d4["winner"] == "white"
            assert d4["result"] == "1-0"
            assert d4["termination"] == "capture_points"
            assert d4["ply"] == 1

            # Verify m1, m3, m4 persisted cleanly in /api/results
            results = (await client.get("/api/results")).json()
            assert len(results) == 3
            by_id = {r["match_id"]: r for r in results}
            assert by_id[m1]["winner"] == "white"
            assert by_id[m1]["winner_name"] == "Alpha"
            assert by_id[m1]["termination"] == "capture_points"
            assert by_id[m1]["ply"] == 1
            assert by_id[m3]["winner"] == "black"
            assert by_id[m3]["winner_name"] == "Theta"
            assert by_id[m3]["termination"] == "capture_points"
            assert by_id[m3]["ply"] == 2
            assert by_id[m4]["winner"] == "white"
            assert by_id[m4]["winner_name"] == "Iota"
            assert by_id[m4]["termination"] == "capture_points"
            assert by_id[m4]["ply"] == 1

        manager.shutdown()

    asyncio.run(_run())


def test_equal_capture_points_blitz_tiebreak_repeated_and_color_mapped(tmp_path: Path):
    async def _run() -> None:
        db_path = tmp_path / "blitz_tiebreak.db"
        storage = MatchStorage(db_path)
        manager = MatchManager(storage=storage)
        app.state.manager = manager

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            t1 = (await client.post("/api/teams/register", json={"team_name": "Team Alpha"})).json()
            t2 = (await client.post("/api/teams/register", json={"team_name": "Team Beta"})).json()

            created = (
                await client.post(
                    "/api/matches",
                    json={
                        "white_team_id": t1["team_id"],
                        "black_team_id": t2["team_id"],
                        "untimed": True,
                        "metadata": {"round": "Final"},
                    },
                )
            ).json()
            main_id = created["match"]["match_id"]
            alpha_key = t1["team_key"]
            beta_key = t2["team_key"]
            for side, key in (("white", alpha_key), ("black", beta_key)):
                joined = await client.post(f"/api/matches/{main_id}/join", json={"side": side, "team_key": key})
                assert joined.status_code == 200

            # Play 1. e4 d5 2. exd5 Qxd5 (equal capture points: 1 == 1), then agree to a draw
            for key, mv in [
                (alpha_key, "e2e4"),
                (beta_key, "d7d5"),
                (alpha_key, "e4d5"),
                (beta_key, "d8d5"),
            ]:
                r = await client.post(
                    f"/api/matches/{main_id}/moves",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"move": mv},
                )
                assert r.status_code == 200

            await client.post(
                f"/api/matches/{main_id}/draw/offer",
                headers={"Authorization": f"Bearer {alpha_key}"},
            )
            draw_res = (
                await client.post(
                    f"/api/matches/{main_id}/draw/offer",
                    headers={"Authorization": f"Bearer {beta_key}"},
                )
            ).json()

            # Main match MUST NOT finalize as a draw
            assert draw_res["status"] == "active"
            assert draw_res["winner"] is None
            assert draw_res["result"] == "*"
            assert draw_res["capture_points"] == {"white": 1, "black": 1}
            blitz1_id = draw_res["tiebreak_match_id"]
            assert blitz1_id is not None and blitz1_id != main_id
            assert (await client.get("/api/results")).json() == []
            assert (await client.get("/api/standings")).json() == []

            # Further moves on main match must be rejected while tiebreak is active
            blocked = await client.post(
                f"/api/matches/{main_id}/moves",
                headers={"Authorization": f"Bearer {alpha_key}"},
                json={"move": "g1f3"},
            )
            assert blocked.status_code == 409

            # Verify blitz #1 is 60s+0s, non-untimed, between same competitors
            b1 = (await client.get(f"/api/matches/{blitz1_id}")).json()
            assert b1["parent_match_id"] == main_id
            assert b1["clock"]["initial_ms"] == 60_000
            assert b1["clock"]["increment_ms"] == 0
            assert b1["clock"]["untimed"] is False
            assert b1["white"]["name"] == "Team Alpha"
            assert b1["black"]["name"] == "Team Beta"

            # Play a capture in blitz #1 (1. e4 d5 2. exd5), then draw blitz #1 by agreement
            for key, mv in [(alpha_key, "e2e4"), (beta_key, "d7d5"), (alpha_key, "e4d5")]:
                r = await client.post(
                    f"/api/matches/{blitz1_id}/moves",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"move": mv},
                )
                assert r.status_code == 200
            await client.post(
                f"/api/matches/{blitz1_id}/draw/offer",
                headers={"Authorization": f"Bearer {alpha_key}"},
            )
            b1_draw = (
                await client.post(
                    f"/api/matches/{blitz1_id}/draw/offer",
                    headers={"Authorization": f"Bearer {beta_key}"},
                )
            ).json()
            assert b1_draw["status"] == "completed"

            # Main match MUST STILL not be finalized, and blitz #2 must exist with swapped colours!
            main_mid = (await client.get(f"/api/matches/{main_id}")).json()
            assert main_mid["status"] == "active"
            assert main_mid["capture_points"] == {"white": 1, "black": 1}  # unaffected by blitz #1 captures!
            blitz2_id = main_mid["tiebreak_match_id"]
            assert blitz2_id is not None and blitz2_id not in (main_id, blitz1_id)
            assert (await client.get("/api/results")).json() == []

            b2 = (await client.get(f"/api/matches/{blitz2_id}")).json()
            assert b2["clock"]["initial_ms"] == 60_000
            assert b2["clock"]["increment_ms"] == 0
            assert b2["clock"]["untimed"] is False
            assert b2["white"]["name"] == "Team Beta"
            assert b2["black"]["name"] == "Team Alpha"

            # Draw blitz #2 as well (after a capture in blitz #2) -> triggers blitz #3 (back to Alpha=White, Beta=Black)
            for key, mv in [(beta_key, "e2e4"), (alpha_key, "d7d5"), (beta_key, "e4d5"), (alpha_key, "d8d5")]:
                r = await client.post(
                    f"/api/matches/{blitz2_id}/moves",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"move": mv},
                )
                assert r.status_code == 200
            await client.post(
                f"/api/matches/{blitz2_id}/draw/offer",
                headers={"Authorization": f"Bearer {beta_key}"},
            )
            b2_draw = (
                await client.post(
                    f"/api/matches/{blitz2_id}/draw/offer",
                    headers={"Authorization": f"Bearer {alpha_key}"},
                )
            ).json()
            assert b2_draw["status"] == "completed"

            # Still not finalized after 2 consecutive blitz draws; blitz #3 created (Alpha=White, Beta=Black)
            main_mid2 = (await client.get(f"/api/matches/{main_id}")).json()
            assert main_mid2["status"] == "active"
            assert main_mid2["capture_points"] == {"white": 1, "black": 1}
            blitz3_id = main_mid2["tiebreak_match_id"]
            assert blitz3_id is not None and blitz3_id not in (main_id, blitz1_id, blitz2_id)
            assert (await client.get("/api/results")).json() == []

            b3 = (await client.get(f"/api/matches/{blitz3_id}")).json()
            assert b3["clock"]["initial_ms"] == 60_000
            assert b3["clock"]["increment_ms"] == 0
            assert b3["clock"]["untimed"] is False
            assert b3["white"]["name"] == "Team Alpha"
            assert b3["black"]["name"] == "Team Beta"

            # Draw blitz #3 too (3rd consecutive blitz draw via threefold repetition claim!) -> blitz #4 (Beta=White, Alpha=Black)
            rep_cycle = [(alpha_key, "g1f3"), (beta_key, "g8f6"), (alpha_key, "f3g1"), (beta_key, "f6g8")]
            for _ in range(2):
                for key, mv in rep_cycle:
                    r = await client.post(
                        f"/api/matches/{blitz3_id}/moves",
                        headers={"Authorization": f"Bearer {key}"},
                        json={"move": mv},
                    )
                    assert r.status_code == 200
            b3_claim = (
                await client.post(
                    f"/api/matches/{blitz3_id}/draw/claim",
                    headers={"Authorization": f"Bearer {alpha_key}"},
                )
            ).json()
            assert b3_claim["status"] == "completed"

            main_mid3 = (await client.get(f"/api/matches/{main_id}")).json()
            assert main_mid3["status"] == "active"
            blitz4_id = main_mid3["tiebreak_match_id"]
            assert blitz4_id is not None and blitz4_id not in (main_id, blitz1_id, blitz2_id, blitz3_id)
            assert (await client.get("/api/results")).json() == []

            b4 = (await client.get(f"/api/matches/{blitz4_id}")).json()
            assert b4["white"]["name"] == "Team Beta"
            assert b4["black"]["name"] == "Team Alpha"

            # In blitz #4, Team Beta (now Blitz White, originally Main Black!) wins Scholar's Mate in 7 plies
            scholar = [
                (beta_key, "e2e4"),
                (alpha_key, "e7e5"),
                (beta_key, "d1h5"),
                (alpha_key, "b8c6"),
                (beta_key, "f1c4"),
                (alpha_key, "g8f6"),
                (beta_key, "h5f7"),  # Checkmate at ply 7 (also captures pawn on f7!)
            ]
            for key, mv in scholar:
                r = await client.post(
                    f"/api/matches/{blitz4_id}/moves",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"move": mv},
                )
                assert r.status_code == 200
            assert r.json()["termination"] == "checkmate"
            assert r.json()["ply"] == 7

            # Main match is now finalized with Team Beta mapped back to original main-game colour ("black")!
            final_main = (await client.get(f"/api/matches/{main_id}")).json()
            assert final_main["status"] == "completed"
            assert final_main["winner"] == "black"
            assert final_main["result"] == "0-1"
            assert final_main["termination"] == "blitz_tiebreak_checkmate"
            assert final_main["ply"] == 7
            assert final_main["capture_points"] == {"white": 1, "black": 1}

            # Only ONE final head-to-head outcome persisted in results, CSV, and standings
            results = (await client.get("/api/results")).json()
            assert len(results) == 1
            assert results[0]["match_id"] == main_id
            assert results[0]["round"] == "Final"
            assert results[0]["winner"] == "black"
            assert results[0]["winner_name"] == "Team Beta"
            assert results[0]["result"] == "0-1"
            assert results[0]["termination"] == "blitz_tiebreak_checkmate"
            assert results[0]["ply"] == 7

            csv_text = (await client.get("/api/results/export")).text
            csv_rows = list(csv.DictReader(io.StringIO(csv_text)))
            assert len(csv_rows) == 1
            assert csv_rows[0]["match_id"] == main_id
            assert csv_rows[0]["winner"] == "black"
            assert csv_rows[0]["winner_name"] == "Team Beta"
            assert csv_rows[0]["result"] == "0-1"
            assert csv_rows[0]["termination"] == "blitz_tiebreak_checkmate"
            assert csv_rows[0]["ply"] == "7"

            standings = (await client.get("/api/standings")).json()
            assert [s["player_name"] for s in standings] == ["Team Beta", "Team Alpha"]
            assert standings[0]["wins"] == 1 and standings[0]["points"] == 1.0
            assert standings[1]["losses"] == 1 and standings[1]["points"] == 0.0

        manager.shutdown()

        # Reload from SQLite and verify persisted head-to-head outcome remains exact
        reloaded = MatchManager(storage=MatchStorage(db_path))
        reloaded.load_from_storage()
        reloaded_results = reloaded.get_results_log()
        assert len(reloaded_results) == 1
        assert reloaded_results[0].match_id == main_id
        assert reloaded_results[0].winner == "black"
        assert reloaded_results[0].winner_name == "Team Beta"
        assert reloaded_results[0].result == "0-1"
        assert reloaded_results[0].termination == "blitz_tiebreak_checkmate"
        assert reloaded_results[0].ply == 7
        assert reloaded.sessions[main_id].capture_points.model_dump() == {"white": 1, "black": 1}
        reloaded.shutdown()

    asyncio.run(_run())


def test_blitz_tiebreak_resignation_and_timeout_reasons(tmp_path: Path):
    async def _run() -> None:
        storage = MatchStorage(tmp_path / "blitz_reasons.db")
        manager = MatchManager(storage=storage)
        app.state.manager = manager

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Blitz tiebreak decided by resignation (after 3 plies)
            c1 = (
                await client.post(
                    "/api/matches",
                    json={"white_name": "W1", "black_name": "B1", "untimed": True},
                )
            ).json()
            m1 = c1["match"]["match_id"]
            await client.post(f"/api/matches/{m1}/draw/offer", headers={"Authorization": f"Bearer {c1['white_token']}"})
            tb1_id = (
                await client.post(
                    f"/api/matches/{m1}/draw/offer",
                    headers={"Authorization": f"Bearer {c1['black_token']}"},
                )
            ).json()["tiebreak_match_id"]

            for tok, mv in [(c1["white_token"], "e2e4"), (c1["black_token"], "e7e5"), (c1["white_token"], "g1f3")]:
                await client.post(
                    f"/api/matches/{tb1_id}/moves",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={"move": mv},
                )
            # White resigns in blitz #1 -> Black wins via blitz_tiebreak_resignation at ply 3
            await client.post(
                f"/api/matches/{tb1_id}/resign",
                headers={"Authorization": f"Bearer {c1['white_token']}"},
            )
            s1 = (await client.get(f"/api/matches/{m1}")).json()
            assert s1["status"] == "completed"
            assert s1["winner"] == "black"
            assert s1["result"] == "0-1"
            assert s1["termination"] == "blitz_tiebreak_resignation"
            assert s1["ply"] == 3

            # 2. Blitz tiebreak decided by timeout
            c2 = (
                await client.post(
                    "/api/matches",
                    json={
                        "white_name": "W2",
                        "black_name": "B2",
                        "untimed": True,
                        "clock_start_mode": "both_joined",
                    },
                )
            ).json()
            m2 = c2["match"]["match_id"]
            await client.post(f"/api/matches/{m2}/draw/offer", headers={"Authorization": f"Bearer {c2['white_token']}"})
            tb2_id = (
                await client.post(
                    f"/api/matches/{m2}/draw/offer",
                    headers={"Authorization": f"Bearer {c2['black_token']}"},
                )
            ).json()["tiebreak_match_id"]

            tb2_session = manager.sessions[tb2_id]
            tb2_session.clock.white_ms = 20
            await asyncio.sleep(0.06)

            s2 = (await client.get(f"/api/matches/{m2}")).json()
            assert s2["status"] == "completed"
            assert s2["winner"] == "black"
            assert s2["result"] == "0-1"
            assert s2["termination"] == "blitz_tiebreak_timeout"
            assert s2["ply"] == 0

            results = (await client.get("/api/results")).json()
            assert len(results) == 2
            assert {r["match_id"] for r in results} == {m1, m2}

        manager.shutdown()

    asyncio.run(_run())
