import sqlite3

import chess
import pytest

from app.manager import MatchManager
from app.models import CreateMatchRequest, MoveRecord
from app.storage import MatchStorage


@pytest.mark.asyncio
async def test_move_and_snapshot_commit_or_roll_back_together(tmp_path):
    storage = MatchStorage(tmp_path / "atomic.db")
    manager = MatchManager(storage=storage)
    try:
        created = await manager.create_match(CreateMatchRequest(white_name="White", black_name="Black", untimed=True))
        state = created.match
        board = chess.Board(state.fen)
        board.push_uci("e2e4")
        move = MoveRecord(ply=1, move_number=1, side="white", uci="e2e4", san="e4",
                          fen_after=board.fen(), elapsed_ms=0, clock_after_ms=None, timestamp_iso=state.updated_at_iso)
        after = state.model_copy(update={"ply": 1, "turn": "black", "fen": board.fen()})
        # Force the match upsert to fail after the move insert.
        with pytest.raises(sqlite3.IntegrityError):
            storage.save_match(after, admin_token=None, white_token=created.white_token,
                               black_token=created.black_token, move=move)
        stored = storage.load_all_matches()[0]
        assert stored["ply"] == 0 and stored["moves"] == []
        storage.save_match(after, admin_token=created.admin_token, white_token=created.white_token,
                           black_token=created.black_token, move=move)
        stored = storage.load_all_matches()[0]
        assert stored["ply"] == 1 and stored["moves"][0]["uci"] == "e2e4"
    finally:
        manager.shutdown()
