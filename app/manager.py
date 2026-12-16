"""Match session management, concurrency locks, timeout watchdogs, and WebSocket/long-poll notifications."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
from datetime import datetime, timezone
from typing import Any, Literal, Optional

import chess
from fastapi import WebSocket

from app.clock import ChessClock
from app.config import settings
from app.engine import ChessEngine, EngineError
from app.hf_sync import HFDatasetSync
from app.models import (
    AdminMatchCredential,
    ClockStartMode,
    CreateMatchRequest,
    CreateMatchResponse,
    JoinMatchRequest,
    JoinMatchResponse,
    KnockoutRequest,
    MatchStateResponse,
    MatchResultLogEntry,
    MatchStatus,
    MatchSummaryResponse,
    MoveRecord,
    PlayerSlot,
    RegisterTeamResponse,
    ScoringConfig,
    SeatType,
    StandingEntry,
    TeamPublicInfo,
    TerminationReason,
)
from app.storage import MatchStorage


def _hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _slugify_team(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:28] or f"team-{secrets.token_hex(3)}"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_token(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(18)}"


_WORDS = (
    "tiger", "eagle", "falcon", "knight", "rook", "bishop", "crown", "castle",
    "spark", "comet", "nova", "atlas", "orbit", "prism", "pulse", "zenith",
)


def _new_passcode(side: Literal["white", "black"]) -> str:
    prefix = "w" if side == "white" else "b"
    word = secrets.choice(_WORDS)
    num = secrets.randbelow(90) + 10
    return f"{prefix}-{word}-{num}"


class MatchSession:
    """Thread/async-safe state container for a single chess match."""

    def __init__(
        self,
        *,
        match_id: str,
        engine: ChessEngine,
        clock: ChessClock,
        clock_start_mode: ClockStartMode,
        auto_claim_draw: bool,
        white_name: Optional[str],
        black_name: Optional[str],
        white_team_id: Optional[str] = None,
        black_team_id: Optional[str] = None,
        white_type: SeatType = "agent",
        black_type: SeatType = "agent",
        white_joined: bool,
        black_joined: bool,
        white_token: Optional[str],
        black_token: Optional[str],
        white_passcode: Optional[str] = None,
        black_passcode: Optional[str] = None,
        is_public_join: bool = False,
        admin_token: str,
        status: MatchStatus,
        result: Literal["1-0", "0-1", "1/2-1/2", "*"] = "*",
        winner: Optional[Literal["white", "black", "draw"]] = None,
        termination: Optional[TerminationReason] = None,
        draw_offered_by: Optional[Literal["white", "black"]] = None,
        moves: Optional[list[MoveRecord]] = None,
        created_at_iso: Optional[str] = None,
        updated_at_iso: Optional[str] = None,
        deleted_at_iso: Optional[str] = None,
        metadata: Optional[dict] = None,
    ) -> None:
        self.match_id = match_id
        self.engine = engine
        self.clock = clock
        self.clock_start_mode = clock_start_mode
        self.auto_claim_draw = auto_claim_draw
        self.white_name = white_name
        self.black_name = black_name
        self.white_team_id = white_team_id
        self.black_team_id = black_team_id
        self.white_type: SeatType = white_type
        self.black_type: SeatType = black_type
        self.white_joined = white_joined
        self.black_joined = black_joined
        self.white_token = white_token
        self.black_token = black_token
        self.white_passcode = white_passcode
        self.black_passcode = black_passcode
        self.is_public_join = is_public_join
        self.admin_token = admin_token
        self.status = status
        self.result: Literal["1-0", "0-1", "1/2-1/2", "*"] = result
        self.winner = winner
        self.termination = termination
        self.draw_offered_by = draw_offered_by
        self.moves: list[MoveRecord] = moves or []
        self.created_at_iso = created_at_iso or utc_now_iso()
        self.updated_at_iso = updated_at_iso or self.created_at_iso
        self.deleted_at_iso = deleted_at_iso
        self.metadata = metadata

        self.lock = asyncio.Lock()
        self.condition = asyncio.Condition()
        self.websockets: set[WebSocket] = set()
        self.timeout_task: Optional[asyncio.Task] = None

    def resolve_side(
        self,
        token: Optional[str],
        team_id_lookup: Optional[str] = None,
    ) -> Optional[Literal["white", "black"]]:
        if team_id_lookup:
            if self.white_team_id and team_id_lookup == self.white_team_id:
                return "white"
            if self.black_team_id and team_id_lookup == self.black_team_id:
                return "black"
        if not token:
            return None
        if self.white_token and secrets.compare_digest(token, self.white_token):
            return "white"
        if self.white_passcode and secrets.compare_digest(token, self.white_passcode):
            return "white"
        if self.black_token and secrets.compare_digest(token, self.black_token):
            return "black"
        if self.black_passcode and secrets.compare_digest(token, self.black_passcode):
            return "black"
        return None

    def is_admin(self, token: Optional[str]) -> bool:
        if not token:
            return False
        return secrets.compare_digest(token, self.admin_token)

    def to_state_response(self, include_moves: bool = True) -> MatchStateResponse:
        clock_snap = self.clock.snapshot()
        is_finished = self.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED)
        return MatchStateResponse(
            match_id=self.match_id,
            status=self.status,
            result=self.result,
            winner=self.winner,
            termination=self.termination,
            turn=self.engine.turn,
            ply=self.engine.ply,
            fullmove_number=self.engine.fullmove_number,
            fen=self.engine.board.fen(),
            start_fen=self.engine.start_fen,
            in_check=self.engine.board.is_check(),
            is_checkmate=self.engine.board.is_checkmate(),
            is_stalemate=self.engine.board.is_stalemate(),
            can_claim_draw=self.engine.can_claim_draw() and not is_finished,
            draw_offered_by=self.draw_offered_by,
            clock_start_mode=self.clock_start_mode,
            auto_claim_draw=self.auto_claim_draw,
            white=PlayerSlot(
                team_id=self.white_team_id,
                name=self.white_name,
                joined=self.white_joined,
                seat_type=self.white_type,
                has_passcode=bool(self.white_passcode),
            ),
            black=PlayerSlot(
                team_id=self.black_team_id,
                name=self.black_name,
                joined=self.black_joined,
                seat_type=self.black_type,
                has_passcode=bool(self.black_passcode),
            ),
            clock=clock_snap,
            board_ascii=self.engine.board_ascii(),
            legal_moves_uci=[] if is_finished else self.engine.legal_moves_uci(),
            legal_moves_san=[] if is_finished else self.engine.legal_moves_san(),
            last_move=self.moves[-1] if self.moves else None,
            moves=list(self.moves) if include_moves else [],
            created_at_iso=self.created_at_iso,
            updated_at_iso=self.updated_at_iso,
            metadata=self.metadata,
        )

    def _resolve_winner_name(self) -> Optional[str]:
        if self.winner == "white":
            return self.white_name or "White"
        if self.winner == "black":
            return self.black_name or "Black"
        if self.winner == "draw":
            return "Draw"
        return None

    def to_summary_response(self) -> MatchSummaryResponse:
        clock_snap = self.clock.snapshot()
        return MatchSummaryResponse(
            match_id=self.match_id,
            status=self.status,
            result=self.result,
            winner=self.winner,
            winner_name=self._resolve_winner_name(),
            termination=self.termination,
            turn=self.engine.turn,
            ply=self.engine.ply,
            white=PlayerSlot(
                team_id=self.white_team_id,
                name=self.white_name,
                joined=self.white_joined,
                seat_type=self.white_type,
                has_passcode=bool(self.white_passcode),
            ),
            black=PlayerSlot(
                team_id=self.black_team_id,
                name=self.black_name,
                joined=self.black_joined,
                seat_type=self.black_type,
                has_passcode=bool(self.black_passcode),
            ),
            untimed=clock_snap.untimed,
            initial_ms=clock_snap.initial_ms,
            increment_ms=clock_snap.increment_ms,
            white_ms=clock_snap.white_ms,
            black_ms=clock_snap.black_ms,
            created_at_iso=self.created_at_iso,
            updated_at_iso=self.updated_at_iso,
            metadata=self.metadata,
        )


class MatchManager:
    """Coordinates all active and historical chess match sessions and team registry."""

    def __init__(
        self,
        storage: Optional[MatchStorage] = None,
        hf_sync: Optional[HFDatasetSync] = None,
    ) -> None:
        self.storage = storage or MatchStorage(settings.db_path)
        self.hf_sync = hf_sync or HFDatasetSync()
        self.sessions: dict[str, MatchSession] = {}
        self.teams: dict[str, dict] = {}
        self.teams_by_key_hash: dict[str, str] = {}
        self.historical_results: list[MatchResultLogEntry] = []
        saved_scoring = self.storage.load_setting("scoring")
        self.scoring = ScoringConfig(**saved_scoring) if saved_scoring else ScoringConfig()

    def _index_team(self, row: dict) -> None:
        self.teams[row["team_id"]] = row
        self.teams_by_key_hash[row["team_key_hash"]] = row["team_id"]

    def resolve_team_by_key(self, raw_key: Optional[str]) -> Optional[dict]:
        if not raw_key:
            return None
        tid = self.teams_by_key_hash.get(_hash_key(raw_key.strip()))
        team = self.teams.get(tid) if tid else None
        if team and team.get("deleted_at_iso"):
            return None
        return team

    async def register_team(self, team_name: str) -> RegisterTeamResponse:
        lower = team_name.lower()
        for t in self.teams.values():
            if t["team_name"].lower() == lower:
                raise EngineError("TEAM_EXISTS", f"Team name '{team_name}' is already registered.", status_code=409)

        base_slug = _slugify_team(team_name)
        team_id = base_slug
        suffix = 2
        while team_id in self.teams:
            team_id = f"{base_slug}-{suffix}"
            suffix += 1

        team_key = f"cp_{team_id.replace('-', '_')}_{secrets.token_hex(3)}"
        key_hash = _hash_key(team_key)
        created_at = utc_now_iso()

        row = {
            "team_id": team_id,
            "team_name": team_name,
            "team_name_lower": lower,
            "team_key_hash": key_hash,
            "created_at_iso": created_at,
        }
        self._index_team(row)
        self.storage.save_team(team_id, team_name, key_hash, created_at)

        if self.hf_sync.enabled:
            asyncio.create_task(self.hf_sync.upload_teams(list(self.teams.values())))

        return RegisterTeamResponse(
            team_id=team_id,
            team_name=team_name,
            team_key=team_key,
            created_at_iso=created_at,
        )

    def verify_team_key(self, team_key: str) -> TeamPublicInfo:
        team = self.resolve_team_by_key(team_key)
        if not team:
            raise EngineError("INVALID_TEAM_KEY", "Invalid team_key.", status_code=401)
        return TeamPublicInfo(
            team_id=team["team_id"],
            team_name=team["team_name"],
            created_at_iso=team["created_at_iso"],
        )

    def list_teams(self, include_deleted: bool = False) -> list[TeamPublicInfo]:
        return [
            TeamPublicInfo(
                team_id=t["team_id"],
                team_name=t["team_name"],
                created_at_iso=t["created_at_iso"],
                is_deleted=bool(t.get("deleted_at_iso")),
            )
            for t in self.teams.values()
            if include_deleted or not t.get("deleted_at_iso")
        ]

    async def rotate_team_key(self, team_id: str) -> RegisterTeamResponse:
        team = self.teams.get(team_id)
        if not team:
            raise EngineError("TEAM_NOT_FOUND", f"Team '{team_id}' not found.", status_code=404)
        old_hash = team["team_key_hash"]
        self.teams_by_key_hash.pop(old_hash, None)

        new_key = f"cp_{team_id.replace('-', '_')}_{secrets.token_hex(3)}"
        new_hash = _hash_key(new_key)
        team["team_key_hash"] = new_hash
        self.teams_by_key_hash[new_hash] = team_id
        self.storage.save_team(team_id, team["team_name"], new_hash, team["created_at_iso"])
        if self.hf_sync.enabled:
            asyncio.create_task(self.hf_sync.upload_teams(list(self.teams.values())))
        return RegisterTeamResponse(
            team_id=team_id,
            team_name=team["team_name"],
            team_key=new_key,
            created_at_iso=team["created_at_iso"],
        )

    def soft_delete_team(self, team_id: str) -> dict:
        team = self.teams.get(team_id)
        if not team:
            raise EngineError("TEAM_NOT_FOUND", f"Team '{team_id}' not found.", status_code=404)
        now = utc_now_iso()
        team["deleted_at_iso"] = now
        self.storage.soft_delete_team(team_id, now)
        return {"deleted": team_id, "soft": True}

    def restore_team(self, team_id: str) -> dict:
        team = self.teams.get(team_id)
        if not team:
            raise EngineError("TEAM_NOT_FOUND", f"Team '{team_id}' not found.", status_code=404)
        team["deleted_at_iso"] = None
        self.storage.restore_team(team_id)
        return {"restored": team_id}

    def update_scoring(self, cfg: ScoringConfig) -> ScoringConfig:
        self.scoring = cfg
        self.storage.save_setting("scoring", cfg.model_dump())
        return self.scoring

    def load_from_storage(self) -> None:
        for t in self.storage.load_all_teams():
            self._index_team(t)

        if not self.teams and self.hf_sync.repo_id:
            restored_teams = self.hf_sync.download_json_sync("teams.json")
            if isinstance(restored_teams, list):
                for t in restored_teams:
                    if "team_id" in t and "team_name" in t and "team_key_hash" in t:
                        self._index_team(t)
                        self.storage.save_team(
                            t["team_id"],
                            t["team_name"],
                            t["team_key_hash"],
                            t.get("created_at_iso", utc_now_iso()),
                        )

        rows = self.storage.load_all_matches()
        if not rows and self.hf_sync.repo_id:
            restored_results = self.hf_sync.download_json_sync("results.jsonl")
            if isinstance(restored_results, list):
                for r in restored_results:
                    try:
                        self.historical_results.append(MatchResultLogEntry(**r))
                    except Exception:
                        continue
        for row in rows:
            try:
                engine = ChessEngine(start_fen=row["start_fen"])
                moves: list[MoveRecord] = []
                for mv in row["moves"]:
                    engine.board.push(chess.Move.from_uci(mv["uci"]))
                    moves.append(
                        MoveRecord(
                            ply=mv["ply"],
                            move_number=mv["move_number"],
                            side=mv["side"],
                            uci=mv["uci"],
                            san=mv["san"],
                            fen_after=mv["fen_after"],
                            elapsed_ms=mv["elapsed_ms"],
                            clock_after_ms=mv["clock_after_ms"],
                            timestamp_iso=mv["timestamp_iso"],
                        )
                    )
                clock = ChessClock(
                    initial_ms=row["initial_ms"],
                    increment_ms=row["increment_ms"],
                    untimed=bool(row["untimed"]),
                )
                clock.white_ms = row["white_ms"]
                clock.black_ms = row["black_ms"]

                session = MatchSession(
                    match_id=row["match_id"],
                    engine=engine,
                    clock=clock,
                    clock_start_mode=ClockStartMode(row["clock_start_mode"]),
                    auto_claim_draw=bool(row["auto_claim_draw"]),
                    white_name=row["white_name"],
                    black_name=row["black_name"],
                    white_team_id=row.get("white_team_id"),
                    black_team_id=row.get("black_team_id"),
                    white_type=row.get("white_type") or "agent",
                    black_type=row.get("black_type") or "agent",
                    white_joined=bool(row["white_joined"]),
                    black_joined=bool(row["black_joined"]),
                    white_token=row["white_token"],
                    black_token=row["black_token"],
                    white_passcode=row.get("white_passcode"),
                    black_passcode=row.get("black_passcode"),
                    is_public_join=bool(row.get("is_public_join", 0)),
                    admin_token=row["admin_token"],
                    status=MatchStatus(row["status"]),
                    result=row["result"] or "*",
                    winner=row["winner"],
                    termination=TerminationReason(row["termination"]) if row["termination"] else None,
                    draw_offered_by=row["draw_offered_by"],
                    moves=moves,
                    created_at_iso=row["created_at_iso"],
                    updated_at_iso=row["updated_at_iso"],
                    deleted_at_iso=row.get("deleted_at_iso"),
                    metadata=json.loads(row["metadata_json"]) if row["metadata_json"] else None,
                )
                self.sessions[session.match_id] = session
            except Exception:
                # Skip corrupted historical rows rather than failing startup
                continue

    def shutdown(self) -> None:
        for session in self.sessions.values():
            if session.timeout_task and not session.timeout_task.done():
                session.timeout_task.cancel()

    async def delete_match(self, match_id: str, token: Optional[str]) -> dict:
        session = self.get_session(match_id)
        if settings.admin_api_key:
            is_server_admin = bool(token and secrets.compare_digest(token, settings.admin_api_key))
            if not (is_server_admin or session.is_admin(token)):
                raise EngineError("UNAUTHORIZED", "Valid admin token or ADMIN_API_KEY required.", status_code=401)
        elif token is not None and not session.is_admin(token):
            raise EngineError("UNAUTHORIZED", "Invalid admin token.", status_code=401)

        async with session.lock:
            self._cancel_timeout(session)
            session.clock.stop()
            session.deleted_at_iso = utc_now_iso()
            for ws in list(session.websockets):
                try:
                    await ws.close(code=1000, reason="Match archived")
                except Exception:
                    pass
            session.websockets.clear()

        self.storage.soft_delete_match(match_id, session.deleted_at_iso)
        return {"deleted": match_id, "soft": True}

    def restore_match(self, match_id: str) -> dict:
        session = self.get_session(match_id)
        session.deleted_at_iso = None
        self.storage.restore_match(match_id)
        return {"restored": match_id}

    async def clear_all_matches(self, token: Optional[str]) -> dict:
        if settings.admin_api_key:
            if not (token and secrets.compare_digest(token, settings.admin_api_key)):
                raise EngineError("UNAUTHORIZED", "Valid ADMIN_API_KEY required to clear all matches.", status_code=401)

        now = utc_now_iso()
        count = 0
        for session in list(self.sessions.values()):
            if session.deleted_at_iso:
                continue
            count += 1
            self._cancel_timeout(session)
            session.clock.stop()
            session.deleted_at_iso = now
            for ws in list(session.websockets):
                try:
                    await ws.close(code=1000, reason="Matches archived")
                except Exception:
                    pass
            session.websockets.clear()

        self.historical_results.clear()
        self.storage.soft_delete_all_matches(now)
        return {"cleared": count, "soft": True}

    def get_session(self, match_id: str) -> MatchSession:
        session = self.sessions.get(match_id)
        if not session:
            raise EngineError("MATCH_NOT_FOUND", f"Match '{match_id}' not found.", status_code=404)
        return session

    def get_team_profile(self, team_id: str) -> dict:
        team = self.teams.get(team_id)
        if not team:
            raise EngineError("TEAM_NOT_FOUND", f"Team '{team_id}' not found.", status_code=404)

        team_name = team["team_name"]
        # Collect active/waiting matches + completed results for this team
        active_matches = [
            s.to_summary_response().model_dump()
            for s in self.sessions.values()
            if not s.deleted_at_iso
            and s.status in (MatchStatus.ACTIVE, MatchStatus.WAITING)
            and (s.white_team_id == team_id or s.black_team_id == team_id)
        ]
        completed_matches = [
            r.model_dump()
            for r in self.get_results_log()
            if (r.white_team_id == team_id or r.black_team_id == team_id)
            or (not r.white_team_id and r.white_name.lower() == team_name.lower())
            or (not r.black_team_id and r.black_name.lower() == team_name.lower())
        ]

        wins = draws = losses = 0
        points = 0.0
        for r in completed_matches:
            is_white = (r.get("white_team_id") == team_id) or (r.get("white_name", "").lower() == team_name.lower())
            w = r.get("winner")
            if w == "draw":
                draws += 1
                points += self.scoring.draw_points
            elif (w == "white" and is_white) or (w == "black" and not is_white):
                wins += 1
                points += self.scoring.win_points
            elif w in ("white", "black"):
                losses += 1
                points += self.scoring.loss_points
        played = wins + draws + losses
        return {
            "team": TeamPublicInfo(
                team_id=team["team_id"],
                team_name=team_name,
                created_at_iso=team["created_at_iso"],
            ).model_dump(),
            "stats": {
                "played": played,
                "wins": wins,
                "draws": draws,
                "losses": losses,
                "points": points,
                "win_rate": round((points / played) * 100.0, 1) if played else 0.0,
            },
            "active_matches": active_matches,
            "completed_matches": completed_matches,
        }

    def list_matches(self, status: Optional[MatchStatus] = None, limit: int = 50) -> list[MatchSummaryResponse]:
        items = [s for s in self.sessions.values() if not s.deleted_at_iso]
        if status is not None:
            items = [s for s in items if s.status == status]
        items.sort(key=lambda s: s.updated_at_iso, reverse=True)
        return [s.to_summary_response() for s in items[:limit]]

    def get_results_log(self, round_filter: Optional[str] = None) -> list[MatchResultLogEntry]:
        completed = [s for s in self.sessions.values() if not s.deleted_at_iso and s.status == MatchStatus.COMPLETED]
        entries = [
            MatchResultLogEntry(
                match_id=s.match_id,
                round=str(s.metadata.get("round")) if s.metadata and s.metadata.get("round") else None,
                white_team_id=s.white_team_id,
                black_team_id=s.black_team_id,
                white_name=s.white_name or "White",
                black_name=s.black_name or "Black",
                winner=s.winner,
                winner_name=s._resolve_winner_name(),
                result=s.result or "*",
                termination=s.termination.value if s.termination else None,
                ply=s.engine.ply,
                created_at_iso=s.created_at_iso,
                updated_at_iso=s.updated_at_iso,
            )
            for s in completed
        ]
        seen_ids = {e.match_id for e in entries}
        for hist in self.historical_results:
            if hist.match_id not in seen_ids:
                entries.append(hist)
        if round_filter:
            entries = [e for e in entries if e.round and e.round.lower() == round_filter.lower()]
        entries.sort(key=lambda e: e.updated_at_iso, reverse=True)
        return entries

    def get_standings(self, round_filter: Optional[str] = None) -> list[StandingEntry]:
        logs = self.get_results_log(round_filter=round_filter)
        stats: dict[str, dict[str, float | int]] = {}

        def _ensure(name: str) -> dict[str, float | int]:
            if name not in stats:
                stats[name] = {"played": 0, "wins": 0, "draws": 0, "losses": 0, "points": 0.0}
            return stats[name]

        for row in logs:
            w = _ensure(row.white_name)
            b = _ensure(row.black_name)
            w["played"] += 1
            b["played"] += 1
            if row.winner == "white":
                w["wins"] += 1
                w["points"] += self.scoring.win_points
                b["losses"] += 1
                b["points"] += self.scoring.loss_points
            elif row.winner == "black":
                b["wins"] += 1
                b["points"] += self.scoring.win_points
                w["losses"] += 1
                w["points"] += self.scoring.loss_points
            elif row.winner == "draw":
                w["draws"] += 1
                b["draws"] += 1
                w["points"] += self.scoring.draw_points
                b["points"] += self.scoring.draw_points

        standings = [
            StandingEntry(
                player_name=name,
                played=int(d["played"]),
                wins=int(d["wins"]),
                draws=int(d["draws"]),
                losses=int(d["losses"]),
                points=float(d["points"]),
                win_rate=round((float(d["points"]) / int(d["played"])) * 100.0, 1) if d["played"] else 0.0,
            )
            for name, d in stats.items()
        ]
        standings.sort(key=lambda x: (-x.points, -x.wins, x.losses, x.player_name.lower()))
        return standings

    def _persist(self, session: MatchSession) -> None:
        self.storage.save_match(
            session.to_state_response(include_moves=False),
            admin_token=session.admin_token,
            white_token=session.white_token,
            black_token=session.black_token,
            white_passcode=session.white_passcode,
            black_passcode=session.black_passcode,
            is_public_join=session.is_public_join,
        )

    def list_admin_credentials(self, include_deleted: bool = True) -> list[AdminMatchCredential]:
        items = sorted(self.sessions.values(), key=lambda s: s.created_at_iso, reverse=True)
        return [
            AdminMatchCredential(
                match_id=s.match_id,
                round=str(s.metadata.get("round")) if s.metadata and s.metadata.get("round") else None,
                status=s.status,
                white_name=s.white_name,
                black_name=s.black_name,
                white_type=s.white_type,
                black_type=s.black_type,
                white_passcode=s.white_passcode,
                black_passcode=s.black_passcode,
                white_token=s.white_token,
                black_token=s.black_token,
                created_at_iso=s.created_at_iso,
                is_deleted=bool(s.deleted_at_iso),
            )
            for s in items
            if include_deleted or not s.deleted_at_iso
        ]

    async def create_knockout_round(self, req: KnockoutRequest) -> dict:
        valid_ids = [tid for tid in req.team_ids if tid in self.teams and not self.teams[tid].get("deleted_at_iso")]
        if len(valid_ids) < 2:
            raise EngineError("NOT_ENOUGH_TEAMS", "At least 2 active registered teams are required.", status_code=400)
        ordered = list(valid_ids)
        if req.shuffle:
            secrets.SystemRandom().shuffle(ordered)

        bye_team_id = ordered.pop() if len(ordered) % 2 == 1 else None
        created = []
        for i in range(0, len(ordered), 2):
            res = await self.create_match(
                CreateMatchRequest(
                    white_team_id=ordered[i],
                    black_team_id=ordered[i + 1],
                    initial_ms=req.initial_ms,
                    increment_ms=req.increment_ms,
                    untimed=req.untimed,
                    clock_start_mode=req.clock_start_mode,
                    metadata={"round": req.round_name, "format": "knockout"},
                )
            )
            created.append(res.match.match_id)

        return {
            "round_name": req.round_name,
            "matches_created": created,
            "bye_team_id": bye_team_id,
        }

    def lookup_code(self, code: str) -> dict:
        cleaned = code.strip()
        if cleaned in self.sessions:
            return {"type": "match", "match_id": cleaned, "side": None}
        for s in self.sessions.values():
            if s.white_passcode and secrets.compare_digest(cleaned, s.white_passcode):
                return {"type": "passcode", "match_id": s.match_id, "side": "white"}
            if s.black_passcode and secrets.compare_digest(cleaned, s.black_passcode):
                return {"type": "passcode", "match_id": s.match_id, "side": "black"}
        raise EngineError("NOT_FOUND", f"No match or passcode matching '{cleaned}'.", status_code=404)

    async def _notify(self, session: MatchSession, event_type: str, extra: Optional[dict[str, Any]] = None) -> None:
        async with session.condition:
            session.condition.notify_all()

        if not session.websockets:
            return

        payload = {
            "event": event_type,
            "match": session.to_state_response(include_moves=True).model_dump(),
        }
        if extra:
            payload.update(extra)

        dead: list[WebSocket] = []
        for ws in list(session.websockets):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            session.websockets.discard(ws)

    def _cancel_timeout(self, session: MatchSession) -> None:
        if session.timeout_task and not session.timeout_task.done():
            session.timeout_task.cancel()
            session.timeout_task = None

    def _schedule_timeout(self, session: MatchSession) -> None:
        self._cancel_timeout(session)
        if session.status != MatchStatus.ACTIVE:
            return
        rem_sec = session.clock.remaining_active_seconds()
        if rem_sec is None:
            return

        async def _watchdog() -> None:
            try:
                await asyncio.sleep(rem_sec + 0.015)
                async with session.lock:
                    if session.status != MatchStatus.ACTIVE:
                        return
                    flagged_side = session.clock.is_flagged()
                    if flagged_side is None:
                        # Clock might have been rescheduled; re-arm if still running
                        self._schedule_timeout(session)
                        return
                    self._apply_timeout_locked(session, flagged_side)
                await self._notify(session, "game_over", {"reason": session.termination.value if session.termination else "timeout"})
            except asyncio.CancelledError:
                return

        session.timeout_task = asyncio.create_task(_watchdog())

    def _resolve_actor_side(self, session: MatchSession, token: Optional[str]) -> Optional[Literal["white", "black"]]:
        team = self.resolve_team_by_key(token)
        team_id = team["team_id"] if team else None
        return session.resolve_side(token, team_id_lookup=team_id)

    def _schedule_hf_upload(self, session: MatchSession) -> None:
        if not self.hf_sync.enabled or session.status != MatchStatus.COMPLETED:
            return
        state_dict = session.to_state_response(include_moves=True).model_dump()
        tc = "-" if session.clock.untimed else f"{session.clock.initial_ms // 1000}+{session.clock.increment_ms // 1000}"
        date_str = session.created_at_iso[:10].replace("-", ".")
        pgn_str = session.engine.export_pgn(
            match_id=session.match_id,
            white_name=session.white_name or "White",
            black_name=session.black_name or "Black",
            result=session.result or "*",
            termination=session.termination,
            time_control=tc,
            date_str=date_str,
            moves=list(session.moves),
        )
        all_results = [r.model_dump() for r in self.get_results_log()]
        asyncio.create_task(
            self.hf_sync.upload_completed_match(
                match_id=session.match_id,
                match_state=state_dict,
                pgn_str=pgn_str,
                all_results=all_results,
            )
        )

    def _apply_timeout_locked(self, session: MatchSession, flagged_side: Literal["white", "black"]) -> None:
        session.clock.stop()
        if flagged_side == "white":
            session.clock.white_ms = 0
        else:
            session.clock.black_ms = 0

        opponent: Literal["white", "black"] = "black" if flagged_side == "white" else "white"
        if session.engine.has_insufficient_material_for(opponent):
            session.winner = "draw"
            session.result = "1/2-1/2"
            session.termination = TerminationReason.TIMEOUT_INSUFFICIENT_MATERIAL
        else:
            session.winner = opponent
            session.result = "1-0" if opponent == "white" else "0-1"
            session.termination = TerminationReason.TIMEOUT

        session.status = MatchStatus.COMPLETED
        session.draw_offered_by = None
        session.updated_at_iso = utc_now_iso()
        self._cancel_timeout(session)
        self._persist(session)
        self._schedule_hf_upload(session)

    def _check_live_flag_locked(self, session: MatchSession) -> bool:
        if session.status != MatchStatus.ACTIVE:
            return False
        flagged = session.clock.is_flagged()
        if flagged is not None:
            self._apply_timeout_locked(session, flagged)
            return True
        return False

    async def create_match(self, req: CreateMatchRequest) -> CreateMatchResponse:
        engine = ChessEngine(start_fen=req.start_fen)
        clock = ChessClock(
            initial_ms=req.initial_ms,
            increment_ms=req.increment_ms,
            untimed=req.untimed,
        )

        match_id = f"m_{secrets.token_hex(4)}"
        while match_id in self.sessions:
            match_id = f"m_{secrets.token_hex(4)}"

        admin_token = _new_token("adm")

        white_name = req.white_name
        black_name = req.black_name
        white_team_id = req.white_team_id
        black_team_id = req.black_team_id

        if white_team_id:
            t_w = self.teams.get(white_team_id)
            if not t_w:
                raise EngineError("TEAM_NOT_FOUND", f"White team '{white_team_id}' not found.", status_code=404)
            white_name = t_w["team_name"]
        if black_team_id:
            t_b = self.teams.get(black_team_id)
            if not t_b:
                raise EngineError("TEAM_NOT_FOUND", f"Black team '{black_team_id}' not found.", status_code=404)
            black_name = t_b["team_name"]

        white_joined = white_name is not None
        black_joined = black_name is not None
        white_type: SeatType = "open" if (not white_joined and not req.white_passcode) else req.white_type
        black_type: SeatType = "open" if (not black_joined and not req.black_passcode) else req.black_type

        white_token = _new_token("wht") if (white_joined or req.white_passcode) else None
        black_token = _new_token("blk") if (black_joined or req.black_passcode) else None
        white_passcode = req.white_passcode or (_new_passcode("white") if (white_joined and not req.is_public_join) else None)
        black_passcode = req.black_passcode or (_new_passcode("black") if (black_joined and not req.is_public_join) else None)

        both_joined = white_joined and black_joined
        status = MatchStatus.ACTIVE if both_joined else MatchStatus.WAITING

        session = MatchSession(
            match_id=match_id,
            engine=engine,
            clock=clock,
            clock_start_mode=req.clock_start_mode,
            auto_claim_draw=req.auto_claim_draw,
            white_name=white_name,
            black_name=black_name,
            white_team_id=white_team_id,
            black_team_id=black_team_id,
            white_type=white_type,
            black_type=black_type,
            white_joined=white_joined,
            black_joined=black_joined,
            white_token=white_token,
            black_token=black_token,
            white_passcode=white_passcode,
            black_passcode=black_passcode,
            is_public_join=req.is_public_join,
            admin_token=admin_token,
            status=status,
            metadata=req.metadata,
        )

        if both_joined and req.clock_start_mode == ClockStartMode.BOTH_JOINED:
            session.clock.start(session.engine.turn)
            self._schedule_timeout(session)

        self.sessions[match_id] = session
        self._persist(session)

        return CreateMatchResponse(
            match=session.to_state_response(include_moves=True),
            admin_token=admin_token,
            white_token=white_token,
            black_token=black_token,
            white_passcode=white_passcode,
            black_passcode=black_passcode,
        )

    async def join_match(self, match_id: str, req: JoinMatchRequest) -> JoinMatchResponse:
        session = self.get_session(match_id)
        async with session.lock:
            if session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED):
                raise EngineError("GAME_OVER", "Cannot join a finished match.", status_code=409)

            chosen_side: Optional[Literal["white", "black"]] = None
            unlocked_by_passcode = False
            team = self.resolve_team_by_key(req.team_key) if req.team_key else None
            if req.team_key and not team:
                raise EngineError("INVALID_TEAM_KEY", "Invalid team_key.", status_code=401)

            if req.passcode:
                if session.white_passcode and secrets.compare_digest(req.passcode, session.white_passcode):
                    chosen_side = "white"
                    unlocked_by_passcode = True
                elif session.black_passcode and secrets.compare_digest(req.passcode, session.black_passcode):
                    chosen_side = "black"
                    unlocked_by_passcode = True
                else:
                    raise EngineError("INVALID_PASSCODE", "Invalid passcode for this match.", status_code=401)
            elif team:
                # Team key can unlock its assigned seat OR claim an open seat
                if session.white_team_id == team["team_id"] and req.side in ("auto", "white"):
                    chosen_side = "white"
                    unlocked_by_passcode = True
                elif session.black_team_id == team["team_id"] and req.side in ("auto", "black"):
                    chosen_side = "black"
                    unlocked_by_passcode = True
                elif req.side == "white" and not session.white_joined and not session.white_team_id:
                    chosen_side = "white"
                elif req.side == "black" and not session.black_joined and not session.black_team_id:
                    chosen_side = "black"
                elif req.side in ("auto", "random"):
                    open_sides: list[Literal["white", "black"]] = []
                    if not session.white_joined and not session.white_team_id:
                        open_sides.append("white")
                    if not session.black_joined and not session.black_team_id:
                        open_sides.append("black")
                    if not open_sides:
                        raise EngineError("SEAT_TAKEN", "No open seats available for your team.", status_code=409)
                    chosen_side = open_sides[0] if req.side == "auto" else secrets.choice(open_sides)
                else:
                    raise EngineError("SEAT_TAKEN", "Requested seat is not available for your team.", status_code=409)
            else:
                if req.side == "white":
                    if session.white_joined:
                        raise EngineError("SEAT_TAKEN", "White seat is already occupied.", status_code=409)
                    if session.white_passcode and not session.is_public_join and session.white_type != "open":
                        raise EngineError("PASSCODE_REQUIRED", "White seat requires a passcode or team_key.", status_code=401)
                    chosen_side = "white"
                elif req.side == "black":
                    if session.black_joined:
                        raise EngineError("SEAT_TAKEN", "Black seat is already occupied.", status_code=409)
                    if session.black_passcode and not session.is_public_join and session.black_type != "open":
                        raise EngineError("PASSCODE_REQUIRED", "Black seat requires a passcode or team_key.", status_code=401)
                    chosen_side = "black"
                else:
                    open_sides = []
                    if not session.white_joined and (session.is_public_join or session.white_type == "open" or not session.white_passcode):
                        open_sides.append("white")
                    if not session.black_joined and (session.is_public_join or session.black_type == "open" or not session.black_passcode):
                        open_sides.append("black")
                    if not open_sides:
                        raise EngineError("PASSCODE_REQUIRED", "No public open seats available; passcode or team_key required.", status_code=401)
                    chosen_side = secrets.choice(open_sides)

            if chosen_side == "white":
                token = session.white_token or _new_token("wht")
                session.white_token = token
                if team:
                    session.white_team_id = team["team_id"]
                    session.white_name = team["team_name"]
                elif req.player_name and (not session.white_joined or not unlocked_by_passcode):
                    session.white_name = req.player_name
                elif not session.white_name:
                    session.white_name = req.player_name or "White"
                session.white_joined = True
            else:
                token = session.black_token or _new_token("blk")
                session.black_token = token
                if team:
                    session.black_team_id = team["team_id"]
                    session.black_name = team["team_name"]
                elif req.player_name and (not session.black_joined or not unlocked_by_passcode):
                    session.black_name = req.player_name
                elif not session.black_name:
                    session.black_name = req.player_name or "Black"
                session.black_joined = True

            if session.white_joined and session.black_joined:
                session.status = MatchStatus.ACTIVE
                if session.clock_start_mode == ClockStartMode.BOTH_JOINED and not session.clock.running:
                    session.clock.start(session.engine.turn)
                    self._schedule_timeout(session)

            session.updated_at_iso = utc_now_iso()
            self._persist(session)

        display_name = session.white_name if chosen_side == "white" else session.black_name
        await self._notify(session, "player_joined", {"side": chosen_side, "player_name": display_name})
        return JoinMatchResponse(
            match=session.to_state_response(include_moves=True),
            side=chosen_side,
            player_token=token,
        )

    async def get_state(self, match_id: str, include_moves: bool = True) -> MatchStateResponse:
        session = self.sessions.get(match_id)
        if not session:
            # Fallback to HF Dataset historical archive
            if self.hf_sync.repo_id:
                raw = self.hf_sync.download_json_sync(f"matches/{match_id}.json")
                if isinstance(raw, dict):
                    return MatchStateResponse(**raw)
            raise EngineError("MATCH_NOT_FOUND", f"Match '{match_id}' not found.", status_code=404)
        async with session.lock:
            timed_out = self._check_live_flag_locked(session)
            state = session.to_state_response(include_moves=include_moves)
        if timed_out:
            await self._notify(session, "game_over", {"reason": "timeout"})
        return state

    async def wait_for_update(self, match_id: str, since_ply: int, timeout: float) -> MatchStateResponse:
        session = self.get_session(match_id)
        clamped_timeout = max(0.5, min(timeout, settings.max_long_poll_timeout))

        async with session.lock:
            self._check_live_flag_locked(session)
            if session.engine.ply > since_ply or session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED):
                return session.to_state_response(include_moves=True)

        async with session.condition:
            try:
                await asyncio.wait_for(
                    session.condition.wait_for(
                        lambda: session.engine.ply > since_ply
                        or session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED)
                    ),
                    timeout=clamped_timeout,
                )
            except asyncio.TimeoutError:
                pass

        async with session.lock:
            self._check_live_flag_locked(session)
            return session.to_state_response(include_moves=True)

    async def submit_move(
        self,
        match_id: str,
        token: Optional[str],
        move_str: str,
        expected_ply: Optional[int] = None,
    ) -> MatchStateResponse:
        session = self.get_session(match_id)
        async with session.lock:
            if self._check_live_flag_locked(session):
                await self._notify(session, "game_over", {"reason": "timeout"})
                raise EngineError("GAME_OVER", "Match has already ended on time.", status_code=409)

            if session.status == MatchStatus.WAITING:
                raise EngineError("MATCH_NOT_STARTED", "Both players must join before moves can be played.", status_code=409)
            if session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED):
                raise EngineError("GAME_OVER", "Match is already finished.", status_code=409)

            actor_side = self._resolve_actor_side(session, token)
            if actor_side is None:
                raise EngineError("UNAUTHORIZED", "Valid player token or team_key is required to submit a move.", status_code=401)

            if actor_side != session.engine.turn:
                raise EngineError(
                    "NOT_YOUR_TURN",
                    f"It is currently {session.engine.turn}'s turn.",
                    status_code=409,
                )

            if expected_ply is not None and expected_ply != session.engine.ply:
                raise EngineError(
                    "PLY_MISMATCH",
                    f"Expected ply {expected_ply}, but current ply is {session.engine.ply}.",
                    status_code=409,
                )

            # Validate move before committing clock
            session.engine.parse_move(move_str)

            # Commit clock for moving side
            start_if_idle = session.clock_start_mode == ClockStartMode.FIRST_MOVE
            clk_res = session.clock.commit_move(actor_side, start_if_idle=start_if_idle)
            if clk_res.timed_out:
                self._apply_timeout_locked(session, actor_side)
                await self._notify(session, "game_over", {"reason": "timeout"})
                raise EngineError("TIMEOUT", f"{actor_side} ran out of time.", status_code=409)

            outcome = session.engine.push_move(move_str, auto_claim_draw=session.auto_claim_draw)
            now_iso = utc_now_iso()
            move_rec = MoveRecord(
                ply=outcome.ply,
                move_number=outcome.move_number,
                side=outcome.side,
                uci=outcome.uci,
                san=outcome.san,
                fen_after=outcome.fen_after,
                elapsed_ms=clk_res.elapsed_ms,
                clock_after_ms=clk_res.clock_after_ms,
                timestamp_iso=now_iso,
            )
            session.moves.append(move_rec)
            session.draw_offered_by = None
            session.updated_at_iso = now_iso

            if outcome.is_game_over:
                session.status = MatchStatus.COMPLETED
                session.result = outcome.result
                session.winner = outcome.winner
                session.termination = outcome.termination
                session.clock.stop()
                self._cancel_timeout(session)
            else:
                self._schedule_timeout(session)

            self.storage.save_move(session.match_id, move_rec)
            self._persist(session)
            if outcome.is_game_over:
                self._schedule_hf_upload(session)
            state = session.to_state_response(include_moves=True)
            event_name = "game_over" if outcome.is_game_over else "move_made"

        await self._notify(session, event_name, {"move": move_rec.model_dump()})
        return state

    async def resign(self, match_id: str, token: Optional[str]) -> MatchStateResponse:
        session = self.get_session(match_id)
        async with session.lock:
            if self._check_live_flag_locked(session):
                return session.to_state_response(include_moves=True)
            if session.status != MatchStatus.ACTIVE:
                raise EngineError("GAME_OVER", "Can only resign an active match.", status_code=409)

            actor_side = self._resolve_actor_side(session, token)
            if actor_side is None:
                raise EngineError("UNAUTHORIZED", "Valid player token or team_key is required to resign.", status_code=401)

            winner: Literal["white", "black"] = "black" if actor_side == "white" else "white"
            session.status = MatchStatus.COMPLETED
            session.winner = winner
            session.result = "1-0" if winner == "white" else "0-1"
            session.termination = TerminationReason.RESIGNATION
            session.draw_offered_by = None
            session.clock.stop()
            self._cancel_timeout(session)
            session.updated_at_iso = utc_now_iso()
            self._persist(session)
            self._schedule_hf_upload(session)
            state = session.to_state_response(include_moves=True)

        await self._notify(session, "game_over", {"reason": "resignation", "resigned_by": actor_side})
        return state

    async def offer_or_accept_draw(self, match_id: str, token: Optional[str]) -> MatchStateResponse:
        session = self.get_session(match_id)
        async with session.lock:
            if self._check_live_flag_locked(session):
                return session.to_state_response(include_moves=True)
            if session.status != MatchStatus.ACTIVE:
                raise EngineError("GAME_OVER", "Can only offer/accept a draw in an active match.", status_code=409)

            actor_side = self._resolve_actor_side(session, token)
            if actor_side is None:
                raise EngineError("UNAUTHORIZED", "Valid player token or team_key is required.", status_code=401)

            opponent: Literal["white", "black"] = "black" if actor_side == "white" else "white"
            if session.draw_offered_by == opponent:
                session.status = MatchStatus.COMPLETED
                session.winner = "draw"
                session.result = "1/2-1/2"
                session.termination = TerminationReason.AGREEMENT
                session.draw_offered_by = None
                session.clock.stop()
                self._cancel_timeout(session)
                event_name = "game_over"
            else:
                session.draw_offered_by = actor_side
                event_name = "draw_offered"

            session.updated_at_iso = utc_now_iso()
            self._persist(session)
            if event_name == "game_over":
                self._schedule_hf_upload(session)
            state = session.to_state_response(include_moves=True)

        await self._notify(session, event_name, {"by": actor_side})
        return state

    async def claim_draw(self, match_id: str, token: Optional[str]) -> MatchStateResponse:
        session = self.get_session(match_id)
        async with session.lock:
            if self._check_live_flag_locked(session):
                return session.to_state_response(include_moves=True)
            if session.status != MatchStatus.ACTIVE:
                raise EngineError("GAME_OVER", "Match is not active.", status_code=409)

            actor_side = self._resolve_actor_side(session, token)
            if actor_side is None:
                raise EngineError("UNAUTHORIZED", "Valid player token or team_key is required.", status_code=401)

            reason = session.engine.claim_draw_reason()
            if reason is None:
                raise EngineError(
                    "DRAW_NOT_AVAILABLE",
                    "Neither threefold repetition nor fifty-move rule applies.",
                    status_code=409,
                )

            session.status = MatchStatus.COMPLETED
            session.winner = "draw"
            session.result = "1/2-1/2"
            session.termination = reason
            session.draw_offered_by = None
            session.clock.stop()
            self._cancel_timeout(session)
            session.updated_at_iso = utc_now_iso()
            self._persist(session)
            self._schedule_hf_upload(session)
            state = session.to_state_response(include_moves=True)

        await self._notify(session, "game_over", {"reason": reason.value, "claimed_by": actor_side})
        return state

    async def abort_match(self, match_id: str, token: Optional[str]) -> MatchStateResponse:
        session = self.get_session(match_id)
        async with session.lock:
            if session.status in (MatchStatus.COMPLETED, MatchStatus.ABORTED):
                raise EngineError("GAME_OVER", "Match is already finished.", status_code=409)
            if not (session.is_admin(token) or session.resolve_side(token) is not None):
                raise EngineError("UNAUTHORIZED", "Admin or player token required to abort.", status_code=401)
            if session.engine.ply >= 2 and not session.is_admin(token):
                raise EngineError("CANNOT_ABORT", "Match has already started; resign instead.", status_code=409)

            session.status = MatchStatus.ABORTED
            session.result = "*"
            session.winner = None
            session.termination = TerminationReason.ABORTED
            session.draw_offered_by = None
            session.clock.stop()
            self._cancel_timeout(session)
            session.updated_at_iso = utc_now_iso()
            self._persist(session)
            state = session.to_state_response(include_moves=True)

        await self._notify(session, "game_over", {"reason": "aborted"})
        return state

    async def export_pgn(self, match_id: str) -> str:
        session = self.sessions.get(match_id)
        if not session:
            if self.hf_sync.repo_id:
                pgn_text = self.hf_sync.download_text_sync(f"pgn/{match_id}.pgn")
                if pgn_text:
                    return pgn_text + ("\n" if not pgn_text.endswith("\n") else "")
            raise EngineError("MATCH_NOT_FOUND", f"Match '{match_id}' not found.", status_code=404)
        async with session.lock:
            tc = "-" if session.clock.untimed else f"{session.clock.initial_ms // 1000}+{session.clock.increment_ms // 1000}"
            date_str = session.created_at_iso[:10].replace("-", ".")
            return session.engine.export_pgn(
                match_id=session.match_id,
                white_name=session.white_name or "White",
                black_name=session.black_name or "Black",
                result=session.result or "*",
                termination=session.termination,
                time_control=tc,
                date_str=date_str,
                moves=list(session.moves),
            )
