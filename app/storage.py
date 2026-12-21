"""SQLite WAL-mode persistence for chess matches and move history."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Optional

from app.models import MatchStateResponse, MoveRecord


class MatchStorage:
    """Lightweight synchronous SQLite store (WAL mode) for match durability."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS matches (
                    match_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    result TEXT,
                    winner TEXT,
                    termination TEXT,
                    turn TEXT NOT NULL,
                    ply INTEGER NOT NULL,
                    fen TEXT NOT NULL,
                    start_fen TEXT NOT NULL,
                    white_name TEXT,
                    black_name TEXT,
                    white_team_id TEXT,
                    black_team_id TEXT,
                    white_type TEXT DEFAULT 'agent',
                    black_type TEXT DEFAULT 'agent',
                    white_joined INTEGER NOT NULL,
                    black_joined INTEGER NOT NULL,
                    white_token TEXT,
                    black_token TEXT,
                    white_passcode TEXT,
                    black_passcode TEXT,
                    is_public_join INTEGER DEFAULT 0,
                    admin_token TEXT NOT NULL,
                    untimed INTEGER NOT NULL,
                    initial_ms INTEGER NOT NULL,
                    increment_ms INTEGER NOT NULL,
                    white_ms INTEGER NOT NULL,
                    black_ms INTEGER NOT NULL,
                    clock_start_mode TEXT NOT NULL,
                    auto_claim_draw INTEGER NOT NULL,
                    draw_offered_by TEXT,
                    metadata_json TEXT,
                    created_at_iso TEXT NOT NULL,
                    updated_at_iso TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS moves (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    match_id TEXT NOT NULL,
                    ply INTEGER NOT NULL,
                    move_number INTEGER NOT NULL,
                    side TEXT NOT NULL,
                    uci TEXT NOT NULL,
                    san TEXT NOT NULL,
                    fen_after TEXT NOT NULL,
                    elapsed_ms INTEGER NOT NULL,
                    clock_after_ms INTEGER,
                    timestamp_iso TEXT NOT NULL,
                    UNIQUE(match_id, ply)
                );

                CREATE INDEX IF NOT EXISTS idx_matches_updated ON matches(updated_at_iso DESC);
                CREATE INDEX IF NOT EXISTS idx_moves_match ON moves(match_id, ply);

                CREATE TABLE IF NOT EXISTS teams (
                    team_id TEXT PRIMARY KEY,
                    team_name TEXT NOT NULL,
                    team_name_lower TEXT NOT NULL UNIQUE,
                    team_key_hash TEXT NOT NULL UNIQUE,
                    created_at_iso TEXT NOT NULL,
                    deleted_at_iso TEXT
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );
                """
            )
            # Safe schema migration for existing SQLite files
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(matches)").fetchall()
            }
            migrations = [
                ("white_team_id", "TEXT"),
                ("black_team_id", "TEXT"),
                ("white_type", "TEXT DEFAULT 'agent'"),
                ("black_type", "TEXT DEFAULT 'agent'"),
                ("white_passcode", "TEXT"),
                ("black_passcode", "TEXT"),
                ("is_public_join", "INTEGER DEFAULT 0"),
                ("deleted_at_iso", "TEXT"),
                ("tiebreak_json", "TEXT"),
            ]
            for col_name, col_def in migrations:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE matches ADD COLUMN {col_name} {col_def}")

            team_cols = {row["name"] for row in conn.execute("PRAGMA table_info(teams)").fetchall()}
            if "deleted_at_iso" not in team_cols:
                conn.execute("ALTER TABLE teams ADD COLUMN deleted_at_iso TEXT")

    def save_match(
        self,
        state: MatchStateResponse,
        *,
        admin_token: str,
        white_token: Optional[str],
        black_token: Optional[str],
        white_passcode: Optional[str] = None,
        black_passcode: Optional[str] = None,
        is_public_join: bool = False,
        tiebreak_info: Optional[dict] = None,
        move: Optional[MoveRecord] = None,
    ) -> None:
        termination_val = state.termination.value if hasattr(state.termination, "value") else state.termination
        tiebreak_json = json.dumps(tiebreak_info) if tiebreak_info is not None else None
        with self._connect() as conn:
            if move is not None:
                self._insert_move(conn, state.match_id, move)
            conn.execute(
                """
                INSERT INTO matches (
                    match_id, status, result, winner, termination, turn, ply, fen, start_fen,
                    white_name, black_name, white_team_id, black_team_id, white_type, black_type, white_joined, black_joined,
                    white_token, black_token, white_passcode, black_passcode, is_public_join, admin_token,
                    untimed, initial_ms, increment_ms, white_ms, black_ms,
                    clock_start_mode, auto_claim_draw, draw_offered_by, metadata_json, tiebreak_json,
                    created_at_iso, updated_at_iso
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    status=excluded.status,
                    result=excluded.result,
                    winner=excluded.winner,
                    termination=excluded.termination,
                    turn=excluded.turn,
                    ply=excluded.ply,
                    fen=excluded.fen,
                    white_name=excluded.white_name,
                    black_name=excluded.black_name,
                    white_team_id=excluded.white_team_id,
                    black_team_id=excluded.black_team_id,
                    white_type=excluded.white_type,
                    black_type=excluded.black_type,
                    white_joined=excluded.white_joined,
                    black_joined=excluded.black_joined,
                    white_token=excluded.white_token,
                    black_token=excluded.black_token,
                    white_passcode=excluded.white_passcode,
                    black_passcode=excluded.black_passcode,
                    is_public_join=excluded.is_public_join,
                    white_ms=excluded.white_ms,
                    black_ms=excluded.black_ms,
                    draw_offered_by=excluded.draw_offered_by,
                    tiebreak_json=excluded.tiebreak_json,
                    updated_at_iso=excluded.updated_at_iso
                """,
                (
                    state.match_id,
                    state.status.value,
                    state.result,
                    state.winner,
                    termination_val,
                    state.turn,
                    state.ply,
                    state.fen,
                    state.start_fen,
                    state.white.name,
                    state.black.name,
                    state.white.team_id,
                    state.black.team_id,
                    state.white.seat_type,
                    state.black.seat_type,
                    1 if state.white.joined else 0,
                    1 if state.black.joined else 0,
                    white_token,
                    black_token,
                    white_passcode,
                    black_passcode,
                    1 if is_public_join else 0,
                    admin_token,
                    1 if state.clock.untimed else 0,
                    state.clock.initial_ms,
                    state.clock.increment_ms,
                    state.clock.white_ms,
                    state.clock.black_ms,
                    state.clock_start_mode.value,
                    1 if state.auto_claim_draw else 0,
                    state.draw_offered_by,
                    json.dumps(state.metadata) if state.metadata is not None else None,
                    tiebreak_json,
                    state.created_at_iso,
                    state.updated_at_iso,
                ),
            )

    @staticmethod
    def _insert_move(conn: sqlite3.Connection, match_id: str, move: MoveRecord) -> None:
        conn.execute(
            """
            INSERT OR IGNORE INTO moves (
                match_id, ply, move_number, side, uci, san, fen_after,
                elapsed_ms, clock_after_ms, timestamp_iso
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                match_id,
                move.ply,
                move.move_number,
                move.side,
                move.uci,
                move.san,
                move.fen_after,
                move.elapsed_ms,
                move.clock_after_ms,
                move.timestamp_iso,
            ),
        )

    def save_move(self, match_id: str, move: MoveRecord) -> None:
        with self._connect() as conn:
            self._insert_move(conn, match_id, move)

    def delete_move(self, match_id: str, ply: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM moves WHERE match_id = ? AND ply = ?", (match_id, ply))

    def load_all_matches(self) -> list[dict]:
        with self._connect() as conn:
            # Restore every stored session. An arbitrary history limit can drop
            # active clocks or completed knockout rounds still needed for advancement.
            rows = conn.execute("SELECT * FROM matches ORDER BY updated_at_iso DESC").fetchall()
            result = []
            for row in rows:
                item = dict(row)
                mv_rows = conn.execute(
                    "SELECT * FROM moves WHERE match_id = ? ORDER BY ply ASC",
                    (item["match_id"],),
                ).fetchall()
                item["moves"] = [dict(m) for m in mv_rows]
                result.append(item)
            return result

    def soft_delete_match(self, match_id: str, deleted_at_iso: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE matches SET deleted_at_iso = ? WHERE match_id = ?", (deleted_at_iso, match_id))

    def restore_match(self, match_id: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE matches SET deleted_at_iso = NULL WHERE match_id = ?", (match_id,))

    def soft_delete_all_matches(self, deleted_at_iso: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE matches SET deleted_at_iso = ? WHERE deleted_at_iso IS NULL", (deleted_at_iso,))

    def soft_delete_team(self, team_id: str, deleted_at_iso: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE teams SET deleted_at_iso = ? WHERE team_id = ?", (deleted_at_iso, team_id))

    def restore_team(self, team_id: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE teams SET deleted_at_iso = NULL WHERE team_id = ?", (team_id,))

    def save_setting(self, key: str, value: dict) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value_json) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json
                """,
                (key, json.dumps(value)),
            )

    def load_setting(self, key: str) -> Optional[dict]:
        with self._connect() as conn:
            row = conn.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
            return json.loads(row["value_json"]) if row else None

    def save_team(self, team_id: str, team_name: str, team_key_hash: str, created_at_iso: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO teams (team_id, team_name, team_name_lower, team_key_hash, created_at_iso)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(team_id) DO UPDATE SET
                    team_name=excluded.team_name,
                    team_name_lower=excluded.team_name_lower,
                    team_key_hash=excluded.team_key_hash
                """,
                (team_id, team_name, team_name.lower(), team_key_hash, created_at_iso),
            )

    def load_all_teams(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM teams ORDER BY created_at_iso ASC").fetchall()
            return [dict(r) for r in rows]
